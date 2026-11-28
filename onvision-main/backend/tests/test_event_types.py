"""`app/services/event/event_types.py`(이벤트 유형별 고정값 코드 상수) 동작 확인."""

from app.services.event.event_types import (
    EVENT_TYPE_CODES,
    STANDARD_EVENT_TYPE_CODES,
    THERMAL_EVENT_TYPE_CODES,
    ZONE_REQUIRED_EVENT_TYPE_CODES,
    is_thermal_event,
    min_object_slots,
    requires_zone,
)


def test_event_type_codes_has_nine_types() -> None:
    assert len(EVENT_TYPE_CODES) == 9


def test_zone_required_event_types_are_virtual_fence_and_high_temp() -> None:
    assert ZONE_REQUIRED_EVENT_TYPE_CODES == {"VIRTUAL_FENCE", "HIGH_TEMP"}


def test_thermal_event_types_is_high_temp_only() -> None:
    assert THERMAL_EVENT_TYPE_CODES == {"HIGH_TEMP"}


def test_standard_event_types_excludes_high_temp() -> None:
    assert "HIGH_TEMP" not in STANDARD_EVENT_TYPE_CODES
    assert len(STANDARD_EVENT_TYPE_CODES) == 8


def test_min_object_slots_collision_risk_requires_two() -> None:
    assert min_object_slots("COLLISION_RISK") == 2


def test_min_object_slots_defaults_to_one() -> None:
    assert min_object_slots("FALL_DOWN") == 1
    assert min_object_slots("VIRTUAL_FENCE") == 1
    assert min_object_slots("UNKNOWN_TYPE") == 1


def test_requires_zone() -> None:
    assert requires_zone("VIRTUAL_FENCE") is True
    assert requires_zone("HIGH_TEMP") is True
    assert requires_zone("FALL_DOWN") is False
    assert requires_zone("COLLISION_RISK") is False


def test_is_thermal_event() -> None:
    assert is_thermal_event("HIGH_TEMP") is True
    assert is_thermal_event("VIRTUAL_FENCE") is False
