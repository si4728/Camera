"""열화상 카메라(HIGH_TEMP) 1대에 대해 NVR MJPEG 스트림을 계속 소비하며 프레임 판정
루프를 돈다.

`general_camera_loop.py`와 동일한 구조다(워터마크 기반 config 갱신, 재연결 백오프,
블로킹 작업의 스레드 위임).

`EventType.is_active`(감지 기능 전역 on/off)를 바꾼 뒤에는 백엔드를 재시작해야
반영된다
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

import cv2
import numpy as np

from app.api.deps import NvrClientFactory
from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.db.models import Camera
from app.db.session import SessionLocal
from app.nvr_integration.frame_stream import open_frame_stream
from app.services.orchestration.thermal_camera_processing import process_thermal_camera_frame
from app.services.pipeline_config.thermal_camera import (
    ThermalZoneConfig,
    build_thermal_camera_config,
)
from app.services.pipeline_config.watermark import get_camera_config_watermark
from app.vision_ai.pipelines.thermal_camera.color_analysis import ColorTemperatureEstimator
from app.vision_ai.pipelines.thermal_camera.colorbar_range import ColorbarRangeReader
from app.vision_ai.pipelines.thermal_camera.temperature_event import TemperatureEventChecker

logger = get_logger(__name__)

_WATERMARK_CHECK_INTERVAL_SEC = 5.0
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
        nvr = camera.nvr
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
    current_config: list[ThermalZoneConfig] | None,
) -> tuple[datetime | None, list[ThermalZoneConfig] | None]:
    """카메라가 삭제/비활성화됐으면 `(watermark, None)`을 돌려줘 루프 종료 신호로 쓴다."""
    db = SessionLocal()
    try:
        camera = db.get(Camera, camera_id)
        if camera is None or not camera.is_active:
            return current_watermark, None

        watermark = get_camera_config_watermark(db, camera_id)
        if current_config is not None and watermark == current_watermark:
            return current_watermark, current_config

        return watermark, build_thermal_camera_config(db, camera)
    finally:
        db.close()


def _process_frame(
    camera_id: int,
    frame: np.ndarray,
    estimator: ColorTemperatureEstimator,
    colorbar_reader: ColorbarRangeReader,
    checker: TemperatureEventChecker,
    zone_configs: list[ThermalZoneConfig],
) -> None:
    db = SessionLocal()
    try:
        camera = db.get(Camera, camera_id)
        if camera is None:
            return
        process_thermal_camera_frame(
            db,
            camera=camera,
            frame=frame,
            zone_configs=zone_configs,
            estimator=estimator,
            colorbar_reader=colorbar_reader,
            checker=checker,
            detected_at=datetime.now(),
        )
    finally:
        db.close()


async def _sleep_or_stop(stop_event: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=seconds)
    except (TimeoutError, asyncio.TimeoutError):  # noqa: UP041 - 3.10/3.11+ 둘 다 안전하게
        pass


async def run_thermal_camera_loop(
    camera_id: int,
    *,
    nvr_client_factory: NvrClientFactory,
    estimator: ColorTemperatureEstimator,
    colorbar_reader: ColorbarRangeReader,
    checker: TemperatureEventChecker,
    stop_event: asyncio.Event,
) -> None:
    """카메라 1대의 감지 루프. `stop_event`가 set되면 현재 프레임 처리 후 종료한다.

    `estimator`/`colorbar_reader`/`checker`는 모든 THERMAL 카메라가 공유하는
    인스턴스를 이 함수를 시작하는 쪽(`manager.py`)이 넘겨준다 — 둘 다 프레임/구역
    설정을 인자로만 받는 상태 없는 객체라 공유해도 안전하다.
    """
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
        zone_configs: list[ThermalZoneConfig] | None = None
        last_watermark_check = 0.0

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
                        zone_configs is None
                        or now - last_watermark_check >= _WATERMARK_CHECK_INTERVAL_SEC
                    ):
                        watermark, zone_configs = await asyncio.to_thread(
                            _refresh_config, camera_id, watermark, zone_configs
                        )
                        last_watermark_check = now

                    if zone_configs is None:
                        logger.info("카메라 비활성화/삭제로 루프 종료: camera_id=%s", camera_id)
                        return

                    if not zone_configs:
                        continue  # 활성 구역이 없으면 OCR/추정 자체를 건너뜀

                    frame = await asyncio.to_thread(_decode_frame, frame_bytes)
                    if frame is None:
                        logger.warning("프레임 디코딩 실패, 건너뜀: camera_id=%s", camera_id)
                        continue

                    await asyncio.to_thread(
                        _process_frame,
                        camera_id,
                        frame,
                        estimator,
                        colorbar_reader,
                        checker,
                        zone_configs,
                    )
        except Exception:  # noqa: BLE001 - 스트림 단절/미상 오류도 재연결로 복구
            logger.exception("열화상 카메라 루프 오류, 재연결 시도: camera_id=%s", camera_id)
        finally:
            await nvr_client.aclose()
            logger.info("NVR 연결 종료: camera_id=%s, camera_name=%s", camera_id, camera_name)

        if not stop_event.is_set():
            await _sleep_or_stop(stop_event, _RECONNECT_BACKOFF_SEC)
