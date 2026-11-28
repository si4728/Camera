"""`app/services/event/markrover_formatter.py`(마크로버 이벤트 포맷 변환) 동작 확인."""

from datetime import datetime
from decimal import Decimal

import pytest

from app.db.models import Camera, Event, EventObject, EventObjectPosition
from app.services.event.markrover_formatter import format_markrover_event, format_thermal_event


def _make_event(**overrides: object) -> Event:
    base: dict[str, object] = {
        "event_id": 123,
        "event_type_code": "VIRTUAL_FENCE",
        "camera_id": 7,
        "zone_id": 3,
        "started_at": datetime(2026, 8, 9, 10, 0, 0),
        "last_detected_at": datetime(2026, 8, 9, 10, 0, 0),
        "event_status": "ONGOING",
        "risk_level": "WARNING",
    }
    base.update(overrides)
    event = Event(**base)
    event.event_objects = []
    event.camera = Camera(
        camera_id=event.camera_id,
        nvr_id=1,
        channel_no=1,
        camera_name="카메라",
        camera_type="GENERAL",
        screen_width=1920,
        screen_height=1080,
    )
    return event


def _add_object(
    event: Event, *, object_type_code: str = "PERSON", **position_overrides: object
) -> None:
    position_base: dict[str, object] = {
        "captured_at": datetime(2026, 8, 9, 10, 0, 0),
        "pos_x": 10,
        "pos_y": 20,
        "width": 30,
        "height": 60,
        "screen_width": 1920,
        "screen_height": 1080,
    }
    position_base.update(position_overrides)
    event_object = EventObject(object_type_code=object_type_code)
    event_object.positions = [EventObjectPosition(**position_base)]
    event.event_objects.append(event_object)


# --- format_markrover_event(표준, HIGH_TEMP 제외) ---------------------------------


def test_format_markrover_event_maps_core_fields() -> None:
    event = _make_event()
    _add_object(event)

    payload = format_markrover_event(event, "START", timestamp=datetime(2026, 8, 9, 10, 0, 5))

    assert payload["EVENT_ID"] == "123"
    assert payload["EQ_ID"] == "7"
    assert payload["ZONE_ID"] == "3"
    assert payload["EVENT_TYPE_CODE"] == "VIRTUAL_FENCE"
    assert payload["SEND_TYPE"] == "START"
    assert payload["SCREEN_WIDTH"] == 1920
    assert payload["SCREEN_HEIGHT"] == 1080
    assert payload["MSG_CODE"] == "W"
    assert payload["MSG_DESC"] == "WARNING"
    assert payload["EVENT_TIMESTAMP"] == "20260809100005"


def test_format_markrover_event_zone_id_none_when_event_has_no_zone() -> None:
    event = _make_event(zone_id=None, event_type_code="FALL_DOWN", risk_level=None)
    _add_object(event)

    payload = format_markrover_event(event, "END")

    assert payload["ZONE_ID"] is None
    # END는 risk_level과 무관하게 항상 SAFE
    assert payload["MSG_CODE"] == "S"
    assert payload["MSG_DESC"] == "SAFE"


def test_format_markrover_event_defaults_to_danger_when_risk_level_missing() -> None:
    """risk_level이 NULL인 7종(VIRTUAL_FENCE 외)은 DANGER로 취급한다."""
    event = _make_event(event_type_code="FALL_DOWN", risk_level=None)
    _add_object(event)

    payload = format_markrover_event(event, "START")

    assert payload["MSG_CODE"] == "D"
    assert payload["MSG_DESC"] == "DANGER"


def test_format_markrover_event_objects_include_confidence() -> None:
    event = _make_event()
    _add_object(event, confidence_score=Decimal("0.87"))

    payload = format_markrover_event(event, "START")

    obj = payload["OBJECTS"][0]
    assert obj["OBJECT_TYPE"] == "PERSON"
    assert obj["POS_X"] == 10
    assert obj["POS_Y"] == 20
    assert obj["WIDTH"] == 30
    assert obj["HEIGHT"] == 60
    assert obj["CONFIDENCE"] == 0.87


def test_format_markrover_event_objects_confidence_null_when_not_recorded() -> None:
    event = _make_event()
    _add_object(event)

    payload = format_markrover_event(event, "START")

    assert payload["OBJECTS"][0]["CONFIDENCE"] is None


def test_format_markrover_event_includes_latest_position_per_object() -> None:
    event = _make_event()
    _add_object(event, pos_x=1)
    event.event_objects[0].positions.append(
        EventObjectPosition(
            captured_at=datetime(2026, 8, 9, 10, 0, 10),
            pos_x=99,
            pos_y=99,
            width=30,
            height=60,
            screen_width=1920,
            screen_height=1080,
        )
    )

    payload = format_markrover_event(event, "ONGOING")

    assert len(payload["OBJECTS"]) == 1
    assert payload["OBJECTS"][0]["POS_X"] == 99  # 가장 최근(captured_at) 위치


def test_format_markrover_event_rejects_high_temp() -> None:
    event = _make_event(event_type_code="HIGH_TEMP")
    with pytest.raises(ValueError, match="format_thermal_event"):
        format_markrover_event(event, "START")


def test_format_markrover_event_rejects_invalid_send_type() -> None:
    event = _make_event()
    with pytest.raises(ValueError, match="send_type"):
        format_markrover_event(event, "BOGUS")


# --- format_thermal_event(HIGH_TEMP 전용) -----------------------------------------


def test_format_thermal_event_maps_confirmed_spec_fields() -> None:
    event = _make_event(event_id=456, camera_id=9, zone_id=2, event_type_code="HIGH_TEMP")

    payload = format_thermal_event(
        event, "START", event_val=Decimal("87.50"), timestamp=datetime(2026, 8, 9, 10, 0, 0)
    )

    assert payload == {
        "EQ_ID": "9",
        "EVENT_ID": "456",
        "EVENT_TYPE_CODE": "HIGH_TEMP",
        "EVENT_TIMESTAMP": "20260809100000",
        "ZONE_ID": "2",
        "SEND_TYPE": "START",
        "EVENT_VAL": 87.5,
        "MSG_CODE": "D",
        "MSG_DESC": "DANGER",
    }


def test_format_thermal_event_ongoing_maps_to_danger() -> None:
    event = _make_event(event_id=456, camera_id=9, zone_id=2, event_type_code="HIGH_TEMP")

    payload = format_thermal_event(event, "ONGOING", event_val=Decimal("90"))

    assert payload["SEND_TYPE"] == "ONGOING"
    assert payload["MSG_CODE"] == "D"
    assert payload["MSG_DESC"] == "DANGER"


def test_format_thermal_event_end_maps_to_safe() -> None:
    event = _make_event(event_id=456, camera_id=9, zone_id=2, event_type_code="HIGH_TEMP")

    payload = format_thermal_event(event, "END", event_val=Decimal("70"))

    assert payload["SEND_TYPE"] == "END"
    assert payload["MSG_CODE"] == "S"
    assert payload["MSG_DESC"] == "SAFE"


def test_format_thermal_event_rejects_non_thermal_event_type() -> None:
    event = _make_event(event_type_code="VIRTUAL_FENCE")
    with pytest.raises(ValueError, match="HIGH_TEMP"):
        format_thermal_event(event, "START", event_val=Decimal("50"))


def test_format_thermal_event_rejects_invalid_send_type() -> None:
    event = _make_event(event_type_code="HIGH_TEMP")
    with pytest.raises(ValueError, match="send_type"):
        format_thermal_event(event, "BOGUS", event_val=Decimal("50"))
