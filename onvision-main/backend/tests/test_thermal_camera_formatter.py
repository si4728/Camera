"""`app/services/event/thermal_camera_formatter.py`(임계값 판정 결과 → event 구조 변환)
동작 확인."""

from datetime import datetime
from decimal import Decimal

import pytest

from app.db.models import Event, EventObject, EventObjectPosition
from app.services.event.thermal_camera_formatter import (
    EQUIPMENT_OBJECT_TYPE_CODE,
    HIGH_TEMP_EVENT_TYPE_CODE,
    ONGOING_EVENT_STATUS,
    ThermalEventResult,
    build_event_objects,
    build_event_result,
    latest_measured_value,
)
from app.vision_ai.pipelines.thermal_camera.temperature_event import TemperatureResult

_CAMERA_ID = 1
_DETECTED_AT = datetime(2026, 8, 9, 12, 0, 0)
_SCREEN_WIDTH = 1920
_SCREEN_HEIGHT = 1080


def _result(**overrides: object) -> TemperatureResult:
    base = {
        "zone_id": 10,
        "threshold_id": 20,
        "measured_max": 95.0,
        "measured_min": 80.0,
        "exceeded": True,
        "exceeded_bound": "MAX",
    }
    base.update(overrides)
    return TemperatureResult(**base)


def test_returns_none_when_not_exceeded() -> None:
    result = _result(exceeded=False, exceeded_bound=None)

    event_result = build_event_result(_CAMERA_ID, result, _DETECTED_AT)

    assert event_result is None


def test_builds_event_result_when_max_exceeded() -> None:
    result = _result(exceeded=True, exceeded_bound="MAX", measured_max=95.0, measured_min=80.0)

    event_result = build_event_result(_CAMERA_ID, result, _DETECTED_AT)

    assert event_result is not None
    assert event_result.event_type_code == HIGH_TEMP_EVENT_TYPE_CODE
    assert event_result.camera_id == _CAMERA_ID
    assert event_result.zone_id == result.zone_id
    assert event_result.threshold_id == result.threshold_id
    assert event_result.event_status == ONGOING_EVENT_STATUS
    assert event_result.risk_level is None
    assert event_result.object_type_code == EQUIPMENT_OBJECT_TYPE_CODE
    assert event_result.measured_value == 95.0
    assert event_result.detected_at == _DETECTED_AT


def test_measured_value_is_always_measured_max_even_when_min_exceeded() -> None:
    """MIN 위반이어도(설비가 너무 차가운 경우) measured_value는 항상 measured_max를 쓴다."""
    result = _result(exceeded=True, exceeded_bound="MIN", measured_max=40.0, measured_min=5.0)

    event_result = build_event_result(_CAMERA_ID, result, _DETECTED_AT)

    assert event_result is not None
    assert event_result.measured_value == 40.0


def test_build_event_objects_has_single_equipment_slot_without_position() -> None:
    """열화상은 바운딩박스가 없어 pos_x/pos_y/width/height가 전부 None이어야 하고,
    measured_value는 Decimal로 옮겨져야 한다."""
    result = build_event_result(
        _CAMERA_ID, _result(exceeded=True, exceeded_bound="MAX", measured_max=95.0), _DETECTED_AT
    )
    assert result is not None

    objects = build_event_objects(result, screen_width=_SCREEN_WIDTH, screen_height=_SCREEN_HEIGHT)

    assert len(objects) == 1
    obj = objects[0]
    assert obj.object_type_code == EQUIPMENT_OBJECT_TYPE_CODE
    assert obj.pos_x is None
    assert obj.pos_y is None
    assert obj.width is None
    assert obj.height is None
    assert obj.screen_width == _SCREEN_WIDTH
    assert obj.screen_height == _SCREEN_HEIGHT
    assert obj.measured_value == Decimal("95.0")


def _event_with_equipment_positions(*positions: EventObjectPosition) -> Event:
    event = Event(
        event_type_code=HIGH_TEMP_EVENT_TYPE_CODE,
        camera_id=_CAMERA_ID,
        started_at=_DETECTED_AT,
        last_detected_at=_DETECTED_AT,
        event_status=ONGOING_EVENT_STATUS,
    )
    equipment = EventObject(object_type_code=EQUIPMENT_OBJECT_TYPE_CODE)
    equipment.positions = list(positions)
    event.event_objects = [equipment]
    return event


def test_latest_measured_value_returns_most_recent_snapshot() -> None:
    older = EventObjectPosition(
        captured_at=datetime(2026, 8, 9, 11, 0, 0),
        screen_width=_SCREEN_WIDTH,
        screen_height=_SCREEN_HEIGHT,
        measured_value=Decimal("90.00"),
    )
    newer = EventObjectPosition(
        captured_at=datetime(2026, 8, 9, 12, 0, 0),
        screen_width=_SCREEN_WIDTH,
        screen_height=_SCREEN_HEIGHT,
        measured_value=Decimal("95.00"),
    )
    event = _event_with_equipment_positions(older, newer)

    assert latest_measured_value(event) == Decimal("95.00")


def test_latest_measured_value_none_when_no_equipment_slot() -> None:
    event = Event(
        event_type_code="VIRTUAL_FENCE",
        camera_id=_CAMERA_ID,
        started_at=_DETECTED_AT,
        last_detected_at=_DETECTED_AT,
        event_status=ONGOING_EVENT_STATUS,
    )
    event.event_objects = [EventObject(object_type_code="PERSON")]

    assert latest_measured_value(event) is None


def test_latest_measured_value_none_when_no_positions() -> None:
    event = _event_with_equipment_positions()

    assert latest_measured_value(event) is None


def test_measured_value_none_is_rejected_at_construction() -> None:
    """DB가 아니라 이 계층에서 measured_value NOT NULL을 강제한다."""
    with pytest.raises(ValueError):
        ThermalEventResult(
            event_type_code=HIGH_TEMP_EVENT_TYPE_CODE,
            camera_id=_CAMERA_ID,
            zone_id=10,
            threshold_id=20,
            event_status=ONGOING_EVENT_STATUS,
            risk_level=None,
            object_type_code=EQUIPMENT_OBJECT_TYPE_CODE,
            measured_value=None,  # type: ignore[arg-type]
            detected_at=_DETECTED_AT,
        )
