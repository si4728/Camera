"""일반 카메라(가상펜스/충돌위험/PPE/전도/문 개폐) 1대에 대해 NVR MJPEG 스트림을 계속
소비하며 프레임 판정 루프를 돈다.

카메라 1대당 이 코루틴 하나가 독립된 asyncio Task로 돈다(`manager.py`가 기동
시점에 활성 GENERAL 카메라마다 하나씩 띄운다). 프레임 디코딩·onnx 추론·DB
기록은 전부 동기(blocking) 코드라, asyncio 이벤트 루프를 막지 않도록
`asyncio.to_thread()`로 스레드에 위임한다.

가상펜스/충돌위험(0.5초 간격), 전도(포즈 추정, 기본 0.5초 간격), PPE(1초 간격)는
추론 간격이 서로 다르다 - onnx 모델 여러 개가 같은 GPU를 나눠 쓰므로, 안전에 더
직결되는 것부터 자주 보고 PPE는 상대적으로 느슨하게 본다(전도는 순간적으로
발생해 놓치면 안 돼 가상펜스/충돌위험과 동일하게 촘촘히 봄)
(config.general_camera_inference_interval_sec, config.ppe_inference_interval_sec,
settings.fall_inference_interval_sec). NVR 연결/프레임 수신은 하나만 유지하고,
"이번 프레임에서 어느 모델을 돌릴 차례인지"만 각자의 타이머로 판단한다.

문 개폐는 onnx 추론이 아니라(ArUco 마커) `process_general_camera_frame()`(bbox
탐지 onnx 모델)과 완전히 독립된 `process_door_frame()`으로 따로 호출한다 —
같이 묶으면 문 개폐만 켜진 카메라도 매번 그 onnx 모델을 돌리게 돼 GPU를
낭비한다. 호출 간격 자체는 가상펜스/충돌위험과 동일하게
general_camera_inference_interval_sec를 그대로 쓴다(문 상태도 순간적으로 바뀌면
안 되므로 촘촘히 봐야 함 - 별도 설정값을 둘 만큼 다른 특성은 아니라고 판단).

`config`(zones/collision_pairs/ppe_enabled_cls_names/fall_enabled/door_calibration)는
매 프레임 다시 조립하지 않는다 — DB에 실제 변경이 있었는지를 워터마크
(`pipeline_config.watermark`)로 몇 초에 한 번만 확인해서, 바뀐 경우에만
`build_general_camera_config()`를 다시 호출한다. `EventType.is_active`(감지 기능
전역 on/off)는 `updated_at`을 추적하지 않아 이 워터마크로는 변경을 감지할 수
없다(watermark.py 참고) — 이 값을 바꾼 뒤에는 백엔드를 재시작해야 반영된다(PPE
4종, 전도, DOOR_OPEN의 on/off도 마찬가지). 문 개폐 캘리브레이션 JSON 파일(DB 밖의
로컬 파일)도 같은 이유로 워터마크 대상이 아니다 — 현장에서 재캘리브레이션한
뒤에는 백엔드를 재시작해야 새 파일이 반영된다.

문 개폐 디바운스 상태(`DoorStabilizer`)는 config와 별개로 카메라 1대당 하나만
만들어 루프가 도는 동안 계속 재사용한다(config가 재조립돼도 유지) — 자세한 배경은
`general_camera_processing.process_door_frame()` docstring 참고.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

import cv2
import numpy as np

from app.api.deps import NvrClientFactory
from app.core.config import get_settings
from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.db.models import Camera
from app.db.session import SessionLocal
from app.nvr_integration.frame_stream import open_frame_stream
from app.services.orchestration.general_camera_processing import (
    process_door_frame,
    process_fall_frame,
    process_general_camera_frame,
    process_ppe_frame,
)
from app.services.pipeline_config.general_camera import (
    GeneralCameraRuntimeConfig,
    build_general_camera_config,
)
from app.services.pipeline_config.watermark import get_camera_config_watermark
from app.vision_ai.pipelines.general_camera.collision import CollisionDetector
from app.vision_ai.pipelines.general_camera.detector import (
    GeneralCameraDetector,
    PoseDetector,
    PPEDetector,
)
from app.vision_ai.pipelines.general_camera.door_state import DoorStabilizer
from app.vision_ai.pipelines.general_camera.fall import FallDetector
from app.vision_ai.pipelines.general_camera.intrusion import IntrusionDetector

logger = get_logger(__name__)

#: 워터마크 자체를 확인하는 주기. 매 프레임 DB를 조회하지 않도록 최소 이 간격은 둔다.
_WATERMARK_CHECK_INTERVAL_SEC = 5.0

#: 스트림이 끊기거나 처리 중 알 수 없는 오류가 나면 이 시간만큼 쉬었다가 재연결한다.
_RECONNECT_BACKOFF_SEC = 5.0


def _decode_frame(frame_bytes: bytes) -> np.ndarray | None:
    array = np.frombuffer(frame_bytes, dtype=np.uint8)
    return cv2.imdecode(array, cv2.IMREAD_COLOR)


def _open_nvr_connection(
    camera_id: int, nvr_client_factory: NvrClientFactory
) -> tuple[int, str, object]:
    """카메라의 NVR 연결 정보를 조회해 클라이언트를 만든다(채널 번호·카메라명도 함께 반환)."""
    db = SessionLocal()
    try:
        camera = db.get(Camera, camera_id)
        if camera is None:
            raise NotFoundError(f"camera_id={camera_id} not found")
        channel_no = camera.channel_no
        camera_name = camera.camera_name
        nvr = camera.nvr  # 세션이 열려 있는 동안 lazy load
        logger.info(
            "NVR 연결 완료: camera_id=%s, camera_name=%s, nvr=%s, channel=%s",
            camera_id,
            camera_name,
            nvr.nvr_name,
            channel_no,
        )
        return channel_no, camera_name, nvr_client_factory(nvr)
    finally:
        db.close()


def _refresh_config(
    camera_id: int,
    current_watermark: datetime | None,
    current_config: GeneralCameraRuntimeConfig | None,
) -> tuple[datetime | None, GeneralCameraRuntimeConfig | None]:
    """카메라가 삭제/비활성화됐으면 `(watermark, None)`을 돌려줘 루프 종료 신호로 쓴다.

    워터마크가 그대로면 기존 config를 그대로 재사용한다.
    """
    db = SessionLocal()
    try:
        camera = db.get(Camera, camera_id)
        if camera is None or not camera.is_active:
            return current_watermark, None

        watermark = get_camera_config_watermark(db, camera_id)
        if current_config is not None and watermark == current_watermark:
            return current_watermark, current_config

        return watermark, build_general_camera_config(db, camera)
    finally:
        db.close()


def _process_frame(
    camera_id: int,
    frame: np.ndarray,
    detector: GeneralCameraDetector,
    intrusion_detector: IntrusionDetector,
    collision_detector: CollisionDetector,
    config: GeneralCameraRuntimeConfig,
) -> None:
    db = SessionLocal()
    try:
        camera = db.get(Camera, camera_id)
        if camera is None:
            return
        process_general_camera_frame(
            db,
            camera=camera,
            frame=frame,
            detector=detector,
            intrusion_detector=intrusion_detector,
            collision_detector=collision_detector,
            config=config,
            detected_at=datetime.now(),
        )
    finally:
        db.close()


def _process_door(
    camera_id: int,
    frame: np.ndarray,
    door_stabilizer: DoorStabilizer,
    config: GeneralCameraRuntimeConfig,
) -> None:
    db = SessionLocal()
    try:
        camera = db.get(Camera, camera_id)
        if camera is None:
            return
        process_door_frame(
            db,
            camera=camera,
            frame=frame,
            door_stabilizer=door_stabilizer,
            config=config,
            detected_at=datetime.now(),
        )
    finally:
        db.close()


def _process_ppe(
    camera_id: int,
    frame: np.ndarray,
    ppe_detector: PPEDetector,
    config: GeneralCameraRuntimeConfig,
) -> None:
    db = SessionLocal()
    try:
        camera = db.get(Camera, camera_id)
        if camera is None:
            return
        process_ppe_frame(
            db,
            camera=camera,
            frame=frame,
            ppe_detector=ppe_detector,
            config=config,
            detected_at=datetime.now(),
        )
    finally:
        db.close()


def _process_fall(
    camera_id: int,
    frame: np.ndarray,
    pose_detector: PoseDetector,
    fall_detector: FallDetector,
) -> None:
    db = SessionLocal()
    try:
        camera = db.get(Camera, camera_id)
        if camera is None:
            return
        process_fall_frame(
            db,
            camera=camera,
            frame=frame,
            pose_detector=pose_detector,
            fall_detector=fall_detector,
            detected_at=datetime.now(),
        )
    finally:
        db.close()


async def _sleep_or_stop(stop_event: asyncio.Event, seconds: float) -> None:
    """대기 도중 `stop_event`가 set되면 즉시 깨어나 종료 지연을 줄인다."""
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=seconds)
    except (TimeoutError, asyncio.TimeoutError):  # noqa: UP041 - 3.10/3.11+ 둘 다 안전하게
        pass


async def run_general_camera_loop(
    camera_id: int,
    *,
    nvr_client_factory: NvrClientFactory,
    detector: GeneralCameraDetector,
    intrusion_detector: IntrusionDetector,
    collision_detector: CollisionDetector,
    ppe_detector: PPEDetector | None,
    pose_detector: PoseDetector | None,
    fall_detector: FallDetector | None,
    stop_event: asyncio.Event,
) -> None:
    """카메라 1대의 감지 루프. `stop_event`가 set되면 현재 프레임 처리 후 종료한다.

    `ppe_detector`가 None이면(PPE 모델 경로 미설정) PPE 처리 자체를 건너뛴다
    (manager.py가 general_camera_model_path와 별개로 ppe_model_path 설정 여부를
    확인해서 넘겨준다). `pose_detector`/`fall_detector`도 같은 이유로 None이면
    전도 처리를 건너뛴다(fall_model_path 미설정).
    """
    settings = get_settings()
    general_interval_sec = settings.general_camera_inference_interval_sec
    ppe_interval_sec = settings.ppe_inference_interval_sec
    fall_interval_sec = settings.fall_inference_interval_sec

    while not stop_event.is_set():
        try:
            channel_no, camera_name, nvr_client = await asyncio.to_thread(
                _open_nvr_connection, camera_id, nvr_client_factory
            )
        except Exception:  # noqa: BLE001 - 연결 실패는 재시도로 복구
            logger.exception("NVR 연결 실패, 재시도 예정: camera_id=%s", camera_id)
            await _sleep_or_stop(stop_event, _RECONNECT_BACKOFF_SEC)
            continue

        watermark: datetime | None = None
        config: GeneralCameraRuntimeConfig | None = None
        last_watermark_check = 0.0
        last_general_processed = 0.0
        last_ppe_processed = 0.0
        last_fall_processed = 0.0
        last_door_processed = 0.0
        # 카메라 1대당 하나만 두고 재사용한다 — config는 워터마크 확인 주기마다
        # 다시 조립되지만(캘리브레이션이 다시 로드되어도) 디바운스 상태(직전 상태/
        # 미검출 시작 시각)는 그와 무관하게 루프가 도는 동안 계속 유지돼야 한다.
        door_stabilizer = DoorStabilizer()

        try:
            async with await open_frame_stream(nvr_client, channel_no) as stream:
                logger.info(
                    "카메라 연결 완료: camera_id=%s, camera_name=%s, channel=%s",
                    camera_id,
                    camera_name,
                    channel_no,
                )
                async for frame_bytes in stream.aiter_frames():
                    if stop_event.is_set():
                        break

                    now = time.monotonic()
                    if (
                        config is None
                        or now - last_watermark_check >= _WATERMARK_CHECK_INTERVAL_SEC
                    ):
                        watermark, config = await asyncio.to_thread(
                            _refresh_config, camera_id, watermark, config
                        )
                        last_watermark_check = now

                    if config is None:
                        logger.info("카메라 비활성화/삭제로 루프 종료: camera_id=%s", camera_id)
                        return

                    should_process_general = bool(
                        config.zones or config.collision_pairs
                    ) and now - last_general_processed >= general_interval_sec
                    should_process_door = (
                        config.door_calibration is not None
                        and now - last_door_processed >= general_interval_sec
                    )
                    should_process_ppe = (
                        ppe_detector is not None
                        and config.ppe_enabled_cls_names
                        and now - last_ppe_processed >= ppe_interval_sec
                    )
                    should_process_fall = (
                        pose_detector is not None
                        and fall_detector is not None
                        and config.fall_enabled
                        and now - last_fall_processed >= fall_interval_sec
                    )

                    if (
                        not should_process_general
                        and not should_process_door
                        and not should_process_ppe
                        and not should_process_fall
                    ):
                        continue  # 이번 프레임엔 아무 모델도 돌릴 차례가 아님

                    frame = await asyncio.to_thread(_decode_frame, frame_bytes)
                    if frame is None:
                        logger.warning("프레임 디코딩 실패, 건너뜀: camera_id=%s", camera_id)
                        continue

                    if should_process_general:
                        await asyncio.to_thread(
                            _process_frame,
                            camera_id,
                            frame,
                            detector,
                            intrusion_detector,
                            collision_detector,
                            config,
                        )
                        last_general_processed = now

                    if should_process_door:
                        await asyncio.to_thread(
                            _process_door, camera_id, frame, door_stabilizer, config
                        )
                        last_door_processed = now

                    if should_process_ppe:
                        await asyncio.to_thread(
                            _process_ppe, camera_id, frame, ppe_detector, config
                        )
                        last_ppe_processed = now

                    if should_process_fall:
                        await asyncio.to_thread(
                            _process_fall, camera_id, frame, pose_detector, fall_detector
                        )
                        last_fall_processed = now
        except Exception:  # noqa: BLE001 - 스트림 단절/미상 오류도 재연결로 복구
            logger.exception("일반 카메라 루프 오류, 재연결 시도: camera_id=%s", camera_id)
        finally:
            await nvr_client.aclose()
            logger.info("NVR 연결 종료: camera_id=%s, camera_name=%s", camera_id, camera_name)

        if not stop_event.is_set():
            await _sleep_or_stop(stop_event, _RECONNECT_BACKOFF_SEC)
