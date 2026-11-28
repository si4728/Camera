"""테스트용 랜덤 이벤트 발생기."""

from __future__ import annotations

import asyncio
import random
from datetime import datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.exceptions import BusinessRuleViolationError, NotFoundError
from app.core.logging import get_logger
from app.db.models import Camera, EventType, ThresholdSetting, Zone
from app.db.session import SessionLocal
from app.services.event.event_types import (
    EVENT_TYPE_CODES,
    STANDARD_EVENT_TYPE_CODES,
    THERMAL_EVENT_TYPE_CODES,
    is_thermal_event,
    requires_zone,
)
from app.services.event.lifecycle import (
    EventObjectInput,
    create_or_update_event,
    mark_notified,
    should_send_notification,
)
from app.services.event.markrover_client import send_event, send_thermal_event
from app.services.event.position import POSITION_OPTIONAL_OBJECT_TYPE_CODES
from app.services.threshold.settings import list_threshold_settings
from app.services.zone.polygon import list_zones

logger = get_logger(__name__)

#: 이벤트 유형별로 만들 감지 슬롯(event_object)의 object_type_code 목록. COLLISION_RISK만
#: 2슬롯(작업자·지게차 각 1), 그 외는 1슬롯이다(event_types.min_object_slots()와 동일한
#: 고정값).
EVENT_TYPE_OBJECT_TYPES: dict[str, tuple[str, ...]] = {
    "VIRTUAL_FENCE": ("PERSON",),
    "FALL_DOWN": ("PERSON",),
    "PPE_HELMET_MISSING": ("PERSON",),
    "PPE_BELT_MISSING": ("PERSON",),
    "PPE_HOOK_MISSING": ("PERSON",),
    "PPE_SHOES_MISSING": ("PERSON",),
    "COLLISION_RISK": ("PERSON", "FORKLIFT"),
    "DOOR_OPEN": ("DOOR",),
    "HIGH_TEMP": ("EQUIPMENT",),
}
assert set(EVENT_TYPE_OBJECT_TYPES) == EVENT_TYPE_CODES

#: 카메라 타입(GENERAL/THERMAL)별로 발생시킬 수 있는 이벤트 유형. GENERAL 카메라는
#: 표준 이벤트 API로 보내는 8종, THERMAL 카메라는 온도 전용 API로 보내는 HIGH_TEMP
#: 하나뿐이다.
CAMERA_TYPE_EVENT_TYPE_CODES: dict[str, frozenset[str]] = {
    "GENERAL": STANDARD_EVENT_TYPE_CODES,
    "THERMAL": THERMAL_EVENT_TYPE_CODES,
}

#: 카메라(열화상) 측정 가능 범위.
_CAMERA_RANGE_MIN_TEMP = -20.0
_CAMERA_RANGE_MAX_TEMP = 150.0

#: 랜덤 바운딩박스 크기를 화면 크기 대비 비율로 무작위 생성할 범위.
_BOX_SIZE_RATIO_RANGE = (0.06, 0.16)

#: 요청 가능한 이벤트 지속 시간(초) 범위. 상한은 테스트 도구가 무한정 돌지 않도록 두는
#: 안전장치다.
MIN_DURATION_SEC = 1
MAX_DURATION_SEC = 600


def allowed_event_type_codes(camera_type: str) -> frozenset[str]:
    """카메라 타입(GENERAL/THERMAL)에서 발생시킬 수 있는 이벤트 유형 목록을 반환한다."""
    try:
        return CAMERA_TYPE_EVENT_TYPE_CODES[camera_type]
    except KeyError as exc:
        raise ValueError(f"알 수 없는 camera_type={camera_type!r}") from exc


# --- 요청 검증 + 대상(카메라/구역/임계값) 결정 -------------------------------------


def resolve_random_event_target(
    db: Session, camera_id: int, event_type_code: str
) -> tuple[Camera, Zone | None, ThresholdSetting | None]:
    """랜덤 이벤트 발생 요청을 검증하고, 실제 발생시킬 카메라/구역/임계값을 정한다."""
    camera = db.get(Camera, camera_id)
    if camera is None:
        raise NotFoundError(f"camera_id={camera_id} not found")

    if event_type_code not in EVENT_TYPE_CODES:
        raise BusinessRuleViolationError(f"알 수 없는 event_type_code={event_type_code!r}입니다.")

    allowed = allowed_event_type_codes(camera.camera_type)
    if event_type_code not in allowed:
        raise BusinessRuleViolationError(
            f"camera_type={camera.camera_type} 카메라(camera_id={camera_id})에서는 "
            f"{event_type_code}를 발생시킬 수 없습니다(이 카메라에서 가능한 유형: "
            f"{sorted(allowed)})."
        )

    if not requires_zone(event_type_code):
        return camera, None, None

    zones = list_zones(db, camera_id=camera_id, is_active=True)

    if is_thermal_event(event_type_code):
        candidates: list[tuple[Zone, ThresholdSetting]] = []
        for zone in zones:
            active_thresholds = list_threshold_settings(db, zone_id=zone.zone_id, is_active=True)
            if not active_thresholds:
                continue
            latest = max(active_thresholds, key=lambda t: t.threshold_id)
            candidates.append((zone, latest))
        if not candidates:
            raise BusinessRuleViolationError(
                f"camera_id={camera_id}에 활성 구역+활성 임계값 설정을 모두 갖춘 구역이 "
                f"없어 {event_type_code} 랜덤 이벤트를 만들 수 없습니다(먼저 구역과 임계값을 "
                "등록하세요)."
            )
        zone, threshold = random.choice(candidates)
        return camera, zone, threshold

    if not zones:
        raise BusinessRuleViolationError(
            f"camera_id={camera_id}에 활성 구역이 없어 {event_type_code} 랜덤 이벤트를 "
            "만들 수 없습니다(먼저 구역을 등록하세요)."
        )
    return camera, random.choice(zones), None


# --- 감지 1회(무작위 위치/온도) 생성 -----------------------------------------------


def _random_bounding_box(screen_width: int, screen_height: int) -> tuple[int, int, int, int]:
    """화면 크기 대비 임의 비율의 바운딩박스를 화면 안쪽 임의 위치에 생성한다."""
    width = max(1, int(screen_width * random.uniform(*_BOX_SIZE_RATIO_RANGE)))
    height = max(1, int(screen_height * random.uniform(*_BOX_SIZE_RATIO_RANGE)))
    pos_x = random.randint(0, max(0, screen_width - width))
    pos_y = random.randint(0, max(0, screen_height - height))
    return pos_x, pos_y, width, height


def _random_measured_value(threshold: ThresholdSetting) -> Decimal:
    """온도값을 무작위로 생성한다. 임계값을 넘도록 만들어 실제 초과 상황과 비슷하게
    흉내낸다(알람 처리까지 함께 확인할 수 있도록).

    HIGH_TEMP는 항상 활성 임계값이 있는 구역에서만 발생시키므로
    (resolve_random_event_target 참고) 이 함수는 임계값이 반드시 있다고 가정한다.
    """
    if threshold.max_threshold_value is not None:
        base = float(threshold.max_threshold_value)
        upper = min(_CAMERA_RANGE_MAX_TEMP, base + 20)
        value = random.uniform(min(base + 0.1, upper), upper)
    elif threshold.min_threshold_value is not None:
        base = float(threshold.min_threshold_value)
        lower = max(_CAMERA_RANGE_MIN_TEMP, base - 20)
        value = random.uniform(lower, max(base - 0.1, lower))
    else:
        value = random.uniform(_CAMERA_RANGE_MIN_TEMP, _CAMERA_RANGE_MAX_TEMP)
    return Decimal(str(round(value, 2)))


def _build_objects(
    event_type_code: str,
    *,
    screen_width: int,
    screen_height: int,
    measured_value: Decimal | None,
) -> list[EventObjectInput]:
    objects: list[EventObjectInput] = []
    for object_type_code in EVENT_TYPE_OBJECT_TYPES[event_type_code]:
        if object_type_code in POSITION_OPTIONAL_OBJECT_TYPE_CODES:
            objects.append(
                EventObjectInput(
                    object_type_code=object_type_code,
                    pos_x=None,
                    pos_y=None,
                    width=None,
                    height=None,
                    screen_width=screen_width,
                    screen_height=screen_height,
                    measured_value=measured_value,
                )
            )
            continue

        pos_x, pos_y, width, height = _random_bounding_box(screen_width, screen_height)
        objects.append(
            EventObjectInput(
                object_type_code=object_type_code,
                pos_x=pos_x,
                pos_y=pos_y,
                width=width,
                height=height,
                screen_width=screen_width,
                screen_height=screen_height,
            )
        )
    return objects


def _emit_detection(
    camera_id: int, event_type_code: str, zone_id: int | None, threshold_id: int | None
) -> None:
    """감지 1회를 흉내낸다: event 생성/갱신 + (간격이 지났으면) 전송(START/ONGOING).

    다른 오케스트레이션 루프(`*_loop.py`)와 동일하게, 호출마다 새 DB 세션을 열고
    끝나면 닫는다 - 이 함수는 별도 스레드(`asyncio.to_thread`)에서 반복 호출된다.
    실제 전송 여부는 `general_camera_processing.py`/`thermal_camera_processing.py`와
    동일하게 `lifecycle.should_send_notification()`으로 `event_type.notify_interval_sec`
    간격을 지켜 판단한다 - 재감지(폴링)마다 무조건 보내지 않는다.
    """
    db = SessionLocal()
    try:
        camera = db.get(Camera, camera_id)
        if camera is None:
            logger.warning("랜덤 이벤트 중단: camera_id=%s를 찾을 수 없음", camera_id)
            return

        threshold = db.get(ThresholdSetting, threshold_id) if threshold_id is not None else None
        thermal = is_thermal_event(event_type_code)
        if thermal:
            assert threshold is not None, (
                "HIGH_TEMP 랜덤 이벤트는 항상 임계값이 있어야 함"
                "(resolve_random_event_target에서 보장)"
            )
            measured_value = _random_measured_value(threshold)
        else:
            measured_value = None
        risk_level = (
            random.choice(["WARNING", "DANGER"]) if event_type_code == "VIRTUAL_FENCE" else None
        )

        objects = _build_objects(
            event_type_code,
            screen_width=camera.screen_width,
            screen_height=camera.screen_height,
            measured_value=measured_value,
        )

        detected_at = datetime.now()
        event, is_new = create_or_update_event(
            db,
            event_type_code=event_type_code,
            camera_id=camera_id,
            zone_id=zone_id,
            threshold_id=threshold_id,
            detected_at=detected_at,
            objects=objects,
            risk_level=risk_level,
        )

        if not should_send_notification(event, at=detected_at, is_new=is_new):
            logger.debug(
                "랜덤 이벤트 알림 간격 미도래로 전송 건너뜀: event_id=%s, event_type_code=%s",
                event.event_id,
                event_type_code,
            )
            return

        send_type = "START" if is_new else "ONGOING"
        if thermal:
            result = send_thermal_event(db, event, send_type, event_val=measured_value)
        else:
            result = send_event(db, event, send_type)
        if result is not None:
            mark_notified(db, event, detected_at)

        logger.info(
            "랜덤 이벤트 감지 발생: event_id=%s, event_type_code=%s, camera_id=%s, "
            "zone_id=%s, send_type=%s",
            event.event_id,
            event_type_code,
            camera_id,
            zone_id,
            send_type,
        )
    except Exception:  # noqa: BLE001 - 한 번의 감지 실패가 반복 루프 전체를 죽이면 안 됨
        db.rollback()
        logger.exception(
            "랜덤 이벤트 감지 처리 실패: camera_id=%s, event_type_code=%s",
            camera_id,
            event_type_code,
        )
    finally:
        db.close()


#: 재감지 간격의 상한(초). detection_timeout_sec/notify_interval_sec가 아무리 크더라도
#: 테스트 도구가 너무 뜸하게 재감지하지 않도록 둔 안전장치다.
_MAX_POLL_INTERVAL_SEC = 5.0


def _load_event_type_timing(event_type_code: str) -> tuple[float, float]:
    db = SessionLocal()
    try:
        event_type = db.get(EventType, event_type_code)
        if event_type is None:
            raise NotFoundError(f"event_type_code={event_type_code} not found")
        return float(event_type.detection_timeout_sec), float(event_type.notify_interval_sec)
    finally:
        db.close()


def _resolve_poll_interval_sec(detection_timeout_sec: float, notify_interval_sec: float) -> float:
    """재감지(= 이 함수가 반복 호출하는 간격) 주기를 정한다."""
    return max(0.5, min(detection_timeout_sec / 2, notify_interval_sec, _MAX_POLL_INTERVAL_SEC))


# --- 발생 루프(백그라운드 태스크로 실행됨) ------------------------------------------


async def run_random_event(
    *,
    camera_id: int,
    event_type_code: str,
    zone_id: int | None,
    threshold_id: int | None,
    duration_sec: int,
) -> None:
    """`duration_sec` 동안 반복해서 랜덤 감지를 발생시킨다."""
    detection_timeout_sec, notify_interval_sec = await asyncio.to_thread(
        _load_event_type_timing, event_type_code
    )
    poll_interval_sec = _resolve_poll_interval_sec(detection_timeout_sec, notify_interval_sec)

    loop = asyncio.get_event_loop()
    deadline = loop.time() + duration_sec

    await asyncio.to_thread(_emit_detection, camera_id, event_type_code, zone_id, threshold_id)
    while loop.time() < deadline:
        await asyncio.sleep(min(poll_interval_sec, max(0.0, deadline - loop.time())))
        if loop.time() >= deadline:
            break
        await asyncio.to_thread(_emit_detection, camera_id, event_type_code, zone_id, threshold_id)

    logger.info(
        "랜덤 이벤트 발생 종료(재감지 중단, 이후 종료 처리는 타임아웃 스윕이 담당): "
        "camera_id=%s, event_type_code=%s, zone_id=%s, duration_sec=%s",
        camera_id,
        event_type_code,
        zone_id,
        duration_sec,
    )
