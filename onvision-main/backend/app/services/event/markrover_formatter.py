"""마크로버 표준 이벤트 포맷 변환(HIGH_TEMP 제외 8종) + 온도 전용 이벤트 포맷 변환(HIGH_TEMP)."""

from datetime import datetime
from decimal import Decimal
from typing import Any

from app.db.models import Event, EventObject, EventObjectPosition
from app.services.event.event_types import is_thermal_event

#: event_send_log.send_type과 동일한 값 집합(START: 최초 감지, ONGOING: 진행중 반복
#: 알림, END: 종료).
SEND_TYPES = frozenset({"START", "ONGOING", "END"})

_TIMESTAMP_FORMAT = "%Y%m%d%H%M%S"  # YYYYMMDDHH24MISS(String14), 온도 전용 API 스펙과 동일 관례


def _validate_send_type(send_type: str) -> None:
    if send_type not in SEND_TYPES:
        raise ValueError(f"send_type은 {sorted(SEND_TYPES)} 중 하나여야 합니다(입력: {send_type}).")


def _format_timestamp(timestamp: datetime | None) -> str:
    return (timestamp or datetime.now()).strftime(_TIMESTAMP_FORMAT)


def _latest_position(event_object: EventObject) -> EventObjectPosition | None:
    """감지 슬롯의 위치 이력 중 가장 최근 스냅샷을 반환한다(없으면 None)."""
    if not event_object.positions:
        return None
    return max(event_object.positions, key=lambda position: position.captured_at)


def _format_objects(event: Event) -> list[dict[str, Any]]:
    """각 감지 슬롯(event_object)의 최신 위치를 OBJECTS[] 원소 하나로 변환한다.

    좌표의 기준 화면 크기(SCREEN_WIDTH/SCREEN_HEIGHT)는 정의서 ver1.3에서 원소별이
    아니라 최상위 필드라 여기서는 내보내지 않는다 — `format_markrover_event()`가
    `event.camera`에서 한 번만 읽어 최상위에 넣는다. DB(`event_object_position`)는
    카메라 해상도가 바뀌어도 과거 좌표를 해석할 수 있도록 좌표와 같은 행에 기준 화면
    크기를 계속 보관한다.
    """
    formatted: list[dict[str, Any]] = []
    for event_object in event.event_objects:
        position = _latest_position(event_object)
        if position is None:
            continue
        formatted.append(
            {
                "OBJECT_TYPE": event_object.object_type_code,
                "POS_X": position.pos_x,
                "POS_Y": position.pos_y,
                "WIDTH": position.width,
                "HEIGHT": position.height,
                # 현재 FALL_DOWN만 신뢰도를 기록하므로(general_camera_formatter 참고)
                # 나머지 유형은 정의서의 "null (연동 후 예: 0.87)"대로 null이 나간다.
                "CONFIDENCE": (
                    float(position.confidence_score)
                    if position.confidence_score is not None
                    else None
                ),
            }
        )
    return formatted


# END(종료): S/SAFE, 그 외(감지 중): event.risk_level 기준.
# 온도 API(_THERMAL_MSG_*_BY_SEND_TYPE)와 같은 규칙이되, 위험도를 판정하는 VIRTUAL_FENCE만
# WARNING을 구분한다. 나머지 7종은 risk_level이 NULL이라 DANGER로 본다.
_MSG_BY_RISK_LEVEL = {
    "WARNING": ("W", "WARNING"),
    "DANGER": ("D", "DANGER"),
}
_END_MSG = ("S", "SAFE")
_DEFAULT_RISK_LEVEL = "DANGER"


def _msg_code_and_desc(event: Event, send_type: str) -> tuple[str, str]:
    """(MSG_CODE, MSG_DESC)를 반환한다."""
    if send_type == "END":
        return _END_MSG
    return _MSG_BY_RISK_LEVEL[event.risk_level or _DEFAULT_RISK_LEVEL]


def format_markrover_event(
    event: Event, send_type: str, *, timestamp: datetime | None = None
) -> dict[str, Any]:
    """표준 이벤트 API(HIGH_TEMP 제외 8종) 요청 페이로드를 만든다.

    필드 구성과 키 순서는 정의서 ver1.3 "01.이벤트메시지" Request Sample 기준이다.
    `EVENT_TYPE_CODE`는 별도 매핑 없이 `event_type_code`를 그대로 사용한다(DB 설계서
    원칙). ver1.2에 있던 `EVENT_DESC`/`DETECT_TYPE_DESC`는 ver1.3에서 삭제되었다.

    `SCREEN_WIDTH`/`SCREEN_HEIGHT`는 `event.camera`(NOT NULL 컬럼)에서 읽는다 —
    OBJECTS[]가 비어 있어도 필수 필드가 비지 않도록 하기 위함이다.
    """
    if is_thermal_event(event.event_type_code):
        raise ValueError(
            f"{event.event_type_code}는 표준 이벤트 API가 아니라 "
            "format_thermal_event()로 전송해야 합니다."
        )
    _validate_send_type(send_type)

    msg_code, msg_desc = _msg_code_and_desc(event, send_type)
    return {
        "EQ_ID": event.camera.eq_id,
        "EVENT_ID": str(event.event_id),
        "EVENT_TYPE_CODE": event.event_type_code,
        "EVENT_TIMESTAMP": _format_timestamp(timestamp),
        # 구역 ID(String 20, 필수 N). zone을 요구하는 유형은 VIRTUAL_FENCE뿐이고
        # (event_types.ZONE_REQUIRED_EVENT_TYPE_CODES) 그 외 7종은 감지 시 zone_id를
        # 넘기지 않으므로 자연스럽게 null이 나간다 — 정의서의 "VIRTUAL_FENCE 외 유형은
        # null"과 동일하다.
        "ZONE_ID": str(event.zone_id) if event.zone_id is not None else None,
        "SEND_TYPE": send_type,
        "SCREEN_WIDTH": event.camera.screen_width,
        "SCREEN_HEIGHT": event.camera.screen_height,
        "MSG_CODE": msg_code,
        "MSG_DESC": msg_desc,
        "OBJECTS": _format_objects(event),
    }


# START/ONGOING(감지 중): D/DANGER, END(종료): S/SAFE
_THERMAL_MSG_CODE_BY_SEND_TYPE = {
    "START": "D",
    "ONGOING": "D",
    "END": "S",
}
_THERMAL_MSG_DESC_BY_SEND_TYPE = {
    "START": "DANGER",
    "ONGOING": "DANGER",
    "END": "SAFE",
}


def format_thermal_event(
    event: Event,
    send_type: str,
    *,
    event_val: Decimal,
    timestamp: datetime | None = None,
) -> dict[str, Any]:
    """HIGH_TEMP 전용 온도 API 요청 페이로드를 만든다."""
    if not is_thermal_event(event.event_type_code):
        raise ValueError(
            f"{event.event_type_code}는 온도 전용 API 대상이 아닙니다"
            f"(HIGH_TEMP만 해당, format_markrover_event()를 사용하세요)."
        )
    _validate_send_type(send_type)

    return {
        "EQ_ID": event.camera.eq_id,
        "EVENT_ID": str(event.event_id),
        "EVENT_TYPE_CODE": event.event_type_code,
        "EVENT_TIMESTAMP": _format_timestamp(timestamp),
        "ZONE_ID": str(event.zone_id) if event.zone_id is not None else None,
        "SEND_TYPE": send_type,
        "EVENT_VAL": float(event_val),
        "MSG_CODE": _THERMAL_MSG_CODE_BY_SEND_TYPE[send_type],
        "MSG_DESC": _THERMAL_MSG_DESC_BY_SEND_TYPE[send_type],
    }
