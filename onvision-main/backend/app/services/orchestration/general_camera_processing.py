"""일반 카메라(가상펜스/충돌위험/PPE/전도/문 개폐) 프레임 1장을 판정 → 저장 → 전송까지 처리한다.

`vision_ai.pipelines.general_camera.detector.GeneralCameraDetector.process_frame()`이
돌려주는 `intrusion_results`/`collision_results`, `PPEDetector.detect_all()`이
돌려주는 위반 목록, `PoseDetector`+`FallDetector`가 돌려주는 전도 판정 결과를 받아서:

1. `general_camera_formatter.build_event_objects()`로 `EventObjectInput` 리스트로 변환
2. `lifecycle.create_or_update_event()`로 저장(신규/갱신 여부는 `is_new`로 판단)
3. `lifecycle.should_send_notification()`으로 `event_type.notify_interval_sec` 간격을
   확인해, 신규(START)거나 간격이 지난 재감지(ONGOING)일 때만
   `markrover_client.send_event()`로 전송하고 `lifecycle.mark_notified()`로 마지막
   알림 시각을 갱신한다 — 매 프레임마다 무조건 보내지 않는다.

PPE는 가상펜스/충돌위험과 추론 간격이 달라(config.ppe_inference_interval_sec)
`process_general_camera_frame()`과는 별개로 `process_ppe_frame()`을 독립적으로
호출한다. 전도는 별도 onnx 세션(포즈 추정)을 쓰는 판정이라 마찬가지로
`process_fall_frame()`을 독립 호출하지만, 추론 간격 자체는 가상펜스/충돌위험과
동일하게 0.5초로 촘촘히 본다(settings.fall_inference_interval_sec). 호출 빈도를
다르게 가져가는 것은 general_camera_loop.py의 책임이다.

문 개폐(door_state)는 트래킹 모델과 무관한 별도 판정(ArUco 마커)이라
`process_general_camera_frame()` 안에서 `config.door_calibration`이 있을 때만
`detect_markers`/`detect_door_state_from_readings`를 호출해 함께 처리한다.
디바운스(`DoorStabilizer`)로 안정화된 상태가 OPEN일 때만 이벤트를 기록한다 —
CLOSED로 돌아가면 더 이상 갱신하지 않고, 그 이후로는 `timeout_sweep`이 타임아웃으로
자동 종료(ENDED) 처리한다.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime

import numpy as np
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.models import Camera, Event
from app.services.event.door_formatter import build_event_objects as build_door_event_objects
from app.services.event.general_camera_formatter import build_event_objects, ppe_event_type_code
from app.services.event.lifecycle import (
    create_or_update_event,
    mark_notified,
    should_send_notification,
)
from app.services.event.markrover_client import send_event
from app.services.pipeline_config.general_camera import (
    DOOR_OPEN_EVENT_TYPE_CODE,
    GeneralCameraRuntimeConfig,
)
from app.vision_ai.pipelines.general_camera.collision import CollisionDetector, CollisionResult
from app.vision_ai.pipelines.general_camera.detector import (
    GeneralCameraDetector,
    PoseDetector,
    PPEDetection,
    PPEDetector,
)
from app.vision_ai.pipelines.general_camera.door_state import (
    DoorStabilizer,
    DoorState,
    DoorStateResult,
    detect_door_state_from_readings,
    detect_markers,
)
from app.vision_ai.pipelines.general_camera.fall import FallDetector, FallResult
from app.vision_ai.pipelines.general_camera.intrusion import IntrusionDetector, IntrusionResult

VIRTUAL_FENCE_EVENT_TYPE_CODE = "VIRTUAL_FENCE"
COLLISION_RISK_EVENT_TYPE_CODE = "COLLISION_RISK"
FALL_DOWN_EVENT_TYPE_CODE = "FALL_DOWN"

logger = get_logger(__name__)


# --- 프레임 단위 진단 로그 ---------------------------------------------------
# 판정 결과는 이벤트(DB)로만 남아서, "지금 무엇이 몇 개 잡히고 있는지"를 볼 방법이
# 없었다. 임계값(신뢰도)을 조정할 때 이 정보가 필요하므로 DEBUG 레벨로만 남긴다 -
# 운영은 LOG_LEVEL=INFO 그대로 두면 아무 영향이 없고(로그 호출 자체를
# isEnabledFor로 걸러 문자열 조립도 하지 않는다), 개발 PC에서 LOG_LEVEL=DEBUG로
# 켜서 본다. 판정 로직에는 관여하지 않는다.


def _debug_on() -> bool:
    return logger.isEnabledFor(logging.DEBUG)


def _log_general_frame(
    camera: Camera,
    result: dict,
    config: GeneralCameraRuntimeConfig,
    elapsed_ms: float,
) -> None:
    tracks = result["tracks_by_class"]
    tracked = ", ".join(f"{cls}={len(objs)}" for cls, objs in sorted(tracks.items())) or "없음"
    logger.debug(
        "일반 프레임: camera_id=%s, %.0fms, 추적[%s], 구역 %d개 -> 침입 %d건, 충돌위험 %d건",
        camera.camera_id,
        elapsed_ms,
        tracked,
        len(config.zones),
        len(result["intrusion_results"]),
        len(result["collision_results"]),
    )
    for objs in tracks.values():
        for obj in objs:
            logger.debug("    추적: %s track_id=%s conf=%.3f", obj.cls_name, obj.track_id, obj.conf)
    for intrusion in result["intrusion_results"]:
        logger.debug(
            "    침입: zone_id=%s %s track_id=%s risk=%s conf=%.3f",
            intrusion.zone_id,
            intrusion.cls_name,
            intrusion.track_id,
            intrusion.risk_level,
            intrusion.conf,
        )
    for collision in result["collision_results"]:
        logger.debug(
            "    충돌위험: %s(track=%s, conf=%.3f) vs %s(track=%s, conf=%.3f)",
            collision.object_a[1],
            collision.object_a[0],
            collision.conf_a,
            collision.object_b[1],
            collision.object_b[0],
            collision.conf_b,
        )


def _zone_screen_dims(config: GeneralCameraRuntimeConfig, zone_id: int) -> tuple[int, int]:
    for zone in config.zones:
        if zone["zone_id"] == zone_id:
            return zone["screen_width"], zone["screen_height"]
    raise ValueError(f"zone_id={zone_id}에 대한 zone 설정을 config에서 찾을 수 없습니다.")


def _send_and_mark_notified(db: Session, event: Event, is_new: bool, detected_at: datetime) -> None:
    """알림 간격(`notify_interval_sec`)을 확인해 필요할 때만 전송하고 마지막 알림 시각을
    갱신한다."""
    if should_send_notification(event, at=detected_at, is_new=is_new):
        send_result = send_event(db, event, "START" if is_new else "ONGOING")
        if send_result is not None:
            mark_notified(db, event, detected_at)


def _handle_intrusion_result(
    db: Session,
    camera: Camera,
    config: GeneralCameraRuntimeConfig,
    result: IntrusionResult,
    detected_at: datetime,
) -> None:
    screen_width, screen_height = _zone_screen_dims(config, result.zone_id)
    objects = build_event_objects(result, screen_width=screen_width, screen_height=screen_height)

    event, is_new = create_or_update_event(
        db,
        event_type_code=VIRTUAL_FENCE_EVENT_TYPE_CODE,
        camera_id=camera.camera_id,
        zone_id=result.zone_id,
        detected_at=detected_at,
        risk_level=result.risk_level,
        track_id=result.track_id,
        objects=objects,
    )
    _send_and_mark_notified(db, event, is_new, detected_at)


def _handle_collision_result(
    db: Session, camera: Camera, result: CollisionResult, detected_at: datetime
) -> None:
    # COLLISION_RISK는 zone이 없어(requires_zone()이 False) 좌표의 기준 화면 크기를
    # 카메라 자체의 screen_width/height에서 가져온다(zone별 screen 크기와는 무관).
    objects = build_event_objects(
        result, screen_width=camera.screen_width, screen_height=camera.screen_height
    )

    event, is_new = create_or_update_event(
        db,
        event_type_code=COLLISION_RISK_EVENT_TYPE_CODE,
        camera_id=camera.camera_id,
        detected_at=detected_at,
        objects=objects,
    )
    _send_and_mark_notified(db, event, is_new, detected_at)


def _handle_ppe_detection(
    db: Session, camera: Camera, detection: PPEDetection, detected_at: datetime
) -> None:
    # PPE도 COLLISION_RISK와 마찬가지로 zone이 없어(requires_zone()이 False)
    # 카메라 자체의 screen_width/height를 기준 화면 크기로 쓴다.
    objects = build_event_objects(
        detection, screen_width=camera.screen_width, screen_height=camera.screen_height
    )

    event, is_new = create_or_update_event(
        db,
        event_type_code=ppe_event_type_code(detection.cls_name),
        camera_id=camera.camera_id,
        detected_at=detected_at,
        track_id=detection.track_id,
        objects=objects,
    )
    _send_and_mark_notified(db, event, is_new, detected_at)


def _handle_fall_result(
    db: Session, camera: Camera, result: FallResult, detected_at: datetime
) -> None:
    # FALL_DOWN도 PPE/COLLISION_RISK와 마찬가지로 zone이 없어(requires_zone()이
    # False) 카메라 자체의 screen_width/height를 기준 화면 크기로 쓴다.
    objects = build_event_objects(
        result, screen_width=camera.screen_width, screen_height=camera.screen_height
    )

    event, is_new = create_or_update_event(
        db,
        event_type_code=FALL_DOWN_EVENT_TYPE_CODE,
        camera_id=camera.camera_id,
        detected_at=detected_at,
        track_id=result.track_id,
        objects=objects,
    )
    _send_and_mark_notified(db, event, is_new, detected_at)


def _handle_door_result(
    db: Session, camera: Camera, result: DoorStateResult, detected_at: datetime
) -> None:
    objects = build_door_event_objects(
        result, screen_width=camera.screen_width, screen_height=camera.screen_height
    )

    event, is_new = create_or_update_event(
        db,
        event_type_code=DOOR_OPEN_EVENT_TYPE_CODE,
        camera_id=camera.camera_id,
        detected_at=detected_at,
        objects=objects,
    )
    _send_and_mark_notified(db, event, is_new, detected_at)


def process_general_camera_frame(
    db: Session,
    *,
    camera: Camera,
    frame: np.ndarray,
    detector: GeneralCameraDetector,
    intrusion_detector: IntrusionDetector,
    collision_detector: CollisionDetector,
    config: GeneralCameraRuntimeConfig,
    detected_at: datetime,
) -> None:
    """프레임 1장을 추론·판정하고(가상펜스/충돌위험), 나온 결과를 전부 저장·전송까지
    처리한다.

    `config.zones`/`config.collision_pairs`가 비어 있으면(감지 기능이 꺼져 있거나
    구역이 없음) `process_frame()`은 추론만 하고 판정 결과 없이 빈 리스트를 돌려준다
    — 이 경우 이 함수는 아무것도 저장/전송하지 않는다.

    PPE/전도/문 개폐는 이 함수가 쓰는 onnx 모델(bbox 탐지)과 무관해 각자
    `process_ppe_frame()`/`process_fall_frame()`/`process_door_frame()`이 따로
    처리한다 — 문 개폐만 켜진 카메라에서 이 함수(및 onnx 추론)까지 매번 같이 돌면
    안 되기 때문이다(호출 여부는 general_camera_loop.py가 판단).
    """
    started = time.perf_counter() if _debug_on() else None

    result = detector.process_frame(
        str(camera.camera_id),
        frame,
        zones=config.zones,
        collision_pairs=config.collision_pairs,
        intrusion_detector=intrusion_detector,
        collision_detector=collision_detector,
    )

    if started is not None:
        _log_general_frame(camera, result, config, (time.perf_counter() - started) * 1000)

    for intrusion_result in result["intrusion_results"]:
        try:
            _handle_intrusion_result(db, camera, config, intrusion_result, detected_at)
        except Exception:  # noqa: BLE001 - 한 건 실패가 나머지 판정 처리까지 막으면 안 됨
            db.rollback()  # 실패한 flush로 세션이 rollback 상태가 되면 이후 쿼리가 전부 막힘
            logger.exception(
                "가상펜스 이벤트 처리 실패: camera_id=%s, zone_id=%s",
                camera.camera_id,
                intrusion_result.zone_id,
            )

    for collision_result in result["collision_results"]:
        try:
            _handle_collision_result(db, camera, collision_result, detected_at)
        except Exception:  # noqa: BLE001
            db.rollback()
            logger.exception("충돌위험 이벤트 처리 실패: camera_id=%s", camera.camera_id)


def process_door_frame(
    db: Session,
    *,
    camera: Camera,
    frame: np.ndarray,
    door_stabilizer: DoorStabilizer,
    config: GeneralCameraRuntimeConfig,
    detected_at: datetime,
) -> None:
    """프레임 1장을 ArUco 마커로 문 개폐 판정하고, 확정된 것만 저장·전송까지 처리한다.

    intrusion/collision(onnx bbox 탐지)과 완전히 무관한 판정이라 별도 함수로 분리돼
    있다 — `process_general_camera_frame()`과 같이 묶으면 문 개폐만 켜진 카메라도
    매번 그 onnx 모델을 돌리게 돼 GPU를 낭비한다(general_camera_loop.py가 이 함수를
    독립적으로 호출하는 이유).

    `door_stabilizer`는 호출자가 카메라 1대당 하나씩 만들어 매 호출마다 같은
    인스턴스를 넘겨야 한다(디바운스 상태를 프레임 간에 유지해야 하므로).
    """
    try:
        readings = detect_markers(frame, config.door_calibration)
        door_result = detect_door_state_from_readings(
            readings, camera.camera_id, config.door_calibration
        )
        stabilized_state = door_stabilizer.stabilize(door_result)
        if stabilized_state is DoorState.OPEN:
            _handle_door_result(db, camera, door_result, detected_at)
    except Exception:  # noqa: BLE001 - 한 건 실패가 다음 프레임 판정까지 막으면 안 됨
        db.rollback()
        logger.exception("문 개폐 이벤트 처리 실패: camera_id=%s", camera.camera_id)


def process_ppe_frame(
    db: Session,
    *,
    camera: Camera,
    frame: np.ndarray,
    ppe_detector: PPEDetector,
    config: GeneralCameraRuntimeConfig,
    detected_at: datetime,
) -> None:
    """프레임 1장을 PPE 추론·판정하고, 켜진 위반 클래스만 저장·전송까지 처리한다.

    intrusion/collision과 별개로 호출되는 이유는 추론 간격이 다르기 때문이다
    (config.ppe_inference_interval_sec, general_camera_loop.py 참고) - 매 프레임
    같이 부르면 무거운 PPE onnx 모델까지 매번 돌게 되어 GPU 부하가 커진다.

    `config.ppe_enabled_cls_names`가 비어 있으면(4종 모두 꺼져 있음) 추론
    자체를 생략한다(호출하는 쪽, 즉 general_camera_loop.py가 확인해야 함).
    """
    started = time.perf_counter() if _debug_on() else None

    detections = ppe_detector.detect_all(str(camera.camera_id), frame)

    if started is not None:
        violations = [d for d in detections if d.is_violation]
        logger.debug(
            "PPE 프레임: camera_id=%s, %.0fms, 탐지 %d건(위반 %d건), 켜진 위반 클래스=%s",
            camera.camera_id,
            (time.perf_counter() - started) * 1000,
            len(detections),
            len(violations),
            sorted(config.ppe_enabled_cls_names) or "없음",
        )
        for detection in detections:
            logger.debug(
                "    %s conf=%.3f track_id=%s%s",
                detection.cls_name,
                detection.conf,
                detection.track_id,
                ""
                if not detection.is_violation
                else (
                    " [위반]"
                    if detection.cls_name in config.ppe_enabled_cls_names
                    else " [위반이지만 감지기능 꺼짐]"
                ),
            )

    for detection in detections:
        if not detection.is_violation or detection.cls_name not in config.ppe_enabled_cls_names:
            continue
        try:
            _handle_ppe_detection(db, camera, detection, detected_at)
        except Exception:  # noqa: BLE001 - 한 건 실패가 나머지 판정 처리까지 막으면 안 됨
            db.rollback()
            logger.exception(
                "PPE 이벤트 처리 실패: camera_id=%s, cls_name=%s",
                camera.camera_id,
                detection.cls_name,
            )


def process_fall_frame(
    db: Session,
    *,
    camera: Camera,
    frame: np.ndarray,
    pose_detector: PoseDetector,
    fall_detector: FallDetector,
    detected_at: datetime,
) -> None:
    """프레임 1장을 포즈 추정 + 전도 판정하고, 확정된 것만 저장·전송까지 처리한다.

    intrusion/collision/PPE와 별개로 호출되는 이유는 추론 간격이 다르기 때문이다
    (settings.fall_inference_interval_sec, general_camera_loop.py 참고) - bbox 탐지
    모델과 별도 onnx 세션(포즈 추정)이라 같이 부르면 GPU 부하가 커진다.

    호출 여부(`config.fall_enabled`, pose/fall 감지기 존재 여부) 판단은 호출하는
    쪽(general_camera_loop.py)의 책임이다 - 여기서는 항상 추론한다.
    """
    cam_id = str(camera.camera_id)
    started = time.perf_counter() if _debug_on() else None

    poses = pose_detector.detect_and_track(cam_id, frame)
    fall_results = fall_detector.check(cam_id, poses)

    if started is not None:
        # 사람 수는 POSE_CONF_THRESHOLD가, 각도 계산에 쓰이는 키포인트 수는
        # FALL_CONF_THRESHOLD(kp_conf_min)가 좌우한다 - 둘을 나눠 볼 수 있게 함께 찍는다.
        logger.debug(
            "전도 프레임: camera_id=%s, %.0fms, 사람 %d명 -> 전도 %d건 (kp_conf_min=%s)",
            camera.camera_id,
            (time.perf_counter() - started) * 1000,
            len(poses),
            len(fall_results),
            fall_detector.kp_conf_min,
        )
        fallen_ids = {r.track_id for r in fall_results}
        for pose in poses:
            usable = int((pose.keypoints_conf >= fall_detector.kp_conf_min).sum())
            logger.debug(
                "    사람 track_id=%s conf=%.3f, 임계값 통과 키포인트 %d/%d%s",
                pose.track_id,
                pose.conf,
                usable,
                len(pose.keypoints_conf),
                " [전도]" if pose.track_id in fallen_ids else "",
            )

    for fall_result in fall_results:
        try:
            _handle_fall_result(db, camera, fall_result, detected_at)
        except Exception:  # noqa: BLE001 - 한 건 실패가 나머지 판정 처리까지 막으면 안 됨
            db.rollback()
            logger.exception("전도 이벤트 처리 실패: camera_id=%s", camera.camera_id)
