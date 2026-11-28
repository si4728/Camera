"""이벤트 유형(`event_type`)별 고정값 코드 상수."""

EVENT_TYPE_CODES = frozenset(
    {
        "VIRTUAL_FENCE",
        "FALL_DOWN",
        "PPE_HELMET_MISSING",
        "PPE_BELT_MISSING",
        "PPE_HOOK_MISSING",
        "PPE_SHOES_MISSING",
        "COLLISION_RISK",
        "DOOR_OPEN",
        "HIGH_TEMP",
    }
)

#: 구역(zone) 등록이 필요한 이벤트 유형. 이 목록에 없는 유형은 zone_event_type 매핑
#: 자체가 없으므로 `zone_id` 없이 감지·이벤트 생성이 이루어진다.
ZONE_REQUIRED_EVENT_TYPE_CODES = frozenset({"VIRTUAL_FENCE", "HIGH_TEMP"})

#: HIGH_TEMP는 표준 이벤트 API를 쓰지 않고 마크로버 온도 전용 API로 별도 전송한다.
THERMAL_EVENT_TYPE_CODES = frozenset({"HIGH_TEMP"})

#: 표준 이벤트 API(START/ONGOING/END)로 전송하는 나머지 8종.
STANDARD_EVENT_TYPE_CODES = EVENT_TYPE_CODES - THERMAL_EVENT_TYPE_CODES

#: event_id당 최소 감지 슬롯(event_object) 수. 충돌위험만 2건 이상(작업자·지게차 각
#: 1슬롯), 그 외는 1건이 원칙이다(db/models.py의 EventObject 주석과 동일한 고정값).
_MIN_OBJECT_SLOTS_OVERRIDES = {"COLLISION_RISK": 2}
_DEFAULT_MIN_OBJECT_SLOTS = 1


def min_object_slots(event_type_code: str) -> int:
    """해당 이벤트 유형이 요구하는 최소 감지 슬롯(event_object) 수를 반환한다."""
    return _MIN_OBJECT_SLOTS_OVERRIDES.get(event_type_code, _DEFAULT_MIN_OBJECT_SLOTS)


def requires_zone(event_type_code: str) -> bool:
    """해당 이벤트 유형이 구역(zone) 등록을 필요로 하는지 반환한다."""
    return event_type_code in ZONE_REQUIRED_EVENT_TYPE_CODES


def is_thermal_event(event_type_code: str) -> bool:
    """마크로버 온도 전용 API로 전송해야 하는 이벤트 유형인지 반환한다(HIGH_TEMP만 True)."""
    return event_type_code in THERMAL_EVENT_TYPE_CODES
