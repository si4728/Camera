"""`app/services/event/lifecycle.py`(이벤트 생성/갱신, 활성화 검증, 타임아웃 종료) 동작 확인."""

from collections.abc import Generator
from datetime import datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import event as sa_event
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import BusinessRuleViolationError, NotFoundError
from app.db.models import (
    Camera,
    Event,
    EventObject,
    EventObjectPosition,
    EventType,
    NvrInfo,
    ThresholdSetting,
    Zone,
    ZoneEventType,
)
from app.services.event.lifecycle import (
    EventObjectInput,
    close_timed_out_events,
    create_or_update_event,
    get_event,
    is_event_type_enabled,
    list_events,
    mark_notified,
    should_send_notification,
)
from app.services.event.tracking import EventTrackRegistry
from app.services.zone.polygon import create_zone
from tests.conftest import autoincrement_pk, create_sqlite_engine

SQUARE = [{"x": 0, "y": 0}, {"x": 100, "y": 0}, {"x": 100, "y": 100}, {"x": 0, "y": 100}]


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Generator[Session, None, None]:
    engine = create_sqlite_engine(
        NvrInfo.__table__,
        Camera.__table__,
        Zone.__table__,
        EventType.__table__,
        ZoneEventType.__table__,
        ThresholdSetting.__table__,
        Event.__table__,
        EventObject.__table__,
        EventObjectPosition.__table__,
    )
    listeners = [
        (NvrInfo, autoincrement_pk(NvrInfo, "nvr_id")),
        (Camera, autoincrement_pk(Camera, "camera_id")),
        (Zone, autoincrement_pk(Zone, "zone_id")),
        (Event, autoincrement_pk(Event, "event_id")),
        (EventObject, autoincrement_pk(EventObject, "event_object_id")),
        (EventObjectPosition, autoincrement_pk(EventObjectPosition, "position_id")),
    ]
    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    try:
        yield session
    finally:
        session.close()
        for model, listener in listeners:
            sa_event.remove(model, "before_insert", listener)
        engine.dispose()


@pytest.fixture
def registry() -> EventTrackRegistry:
    """테스트마다 독립된 레지스트리를 써서 `default_registry`(프로세스 전역)를 오염시키지 않는다."""
    return EventTrackRegistry()


def _seed_camera(db: Session, **overrides: Any) -> Camera:
    nvr = NvrInfo(
        nvr_name="엠스톤 NVR 1호기",
        ip_address="192.168.0.10",
        port=8080,
        account_id="onbranding",
        account_password="encrypted",
        api_base_url="http://192.168.0.10:8080",
    )
    db.add(nvr)
    db.flush()

    base: dict[str, Any] = {
        "nvr_id": nvr.nvr_id,
        "channel_no": 1,
        "camera_name": "일반 카메라",
        "camera_type": "GENERAL",
        "screen_width": 1920,
        "screen_height": 1080,
    }
    base.update(overrides)
    camera = Camera(**base)
    db.add(camera)
    db.commit()
    db.refresh(camera)
    return camera


def _seed_zone(db: Session, camera: Camera, **overrides: Any) -> Zone:
    return create_zone(
        db,
        camera_id=camera.camera_id,
        zone_name="가상펜스 구역",
        polygon_points=SQUARE,
        **overrides,
    )


def _seed_event_type(db: Session, event_type_code: str, **overrides: Any) -> EventType:
    base: dict[str, Any] = {
        "event_type_code": event_type_code,
        "event_type_name": event_type_code,
        "is_active": True,
        "detection_timeout_sec": 5,
        "notify_interval_sec": 3,
    }
    base.update(overrides)
    event_type = EventType(**base)
    db.add(event_type)
    db.commit()
    db.refresh(event_type)
    return event_type


def _person_object(**overrides: Any) -> EventObjectInput:
    base: dict[str, Any] = {
        "object_type_code": "PERSON",
        "pos_x": 10,
        "pos_y": 20,
        "width": 30,
        "height": 60,
        "screen_width": 1920,
        "screen_height": 1080,
    }
    base.update(overrides)
    return EventObjectInput(**base)


def _door_object(**overrides: Any) -> EventObjectInput:
    base: dict[str, Any] = {
        "object_type_code": "DOOR",
        "pos_x": 0,
        "pos_y": 0,
        "width": 50,
        "height": 100,
        "screen_width": 1920,
        "screen_height": 1080,
    }
    base.update(overrides)
    return EventObjectInput(**base)


def _equipment_object(**overrides: Any) -> EventObjectInput:
    """열화상(HIGH_TEMP) 감지 슬롯: 바운딩박스가 없어 pos_x/pos_y/width/height는 None."""
    base: dict[str, Any] = {
        "object_type_code": "EQUIPMENT",
        "pos_x": None,
        "pos_y": None,
        "width": None,
        "height": None,
        "screen_width": 1920,
        "screen_height": 1080,
        "measured_value": Decimal("95.00"),
    }
    base.update(overrides)
    return EventObjectInput(**base)


# --- is_event_type_enabled: AND 조건 검증 -----------------------------------------


def test_is_event_type_enabled_raises_not_found_for_unknown_event_type(db: Session) -> None:
    with pytest.raises(NotFoundError):
        is_event_type_enabled(db, "UNKNOWN", zone_id=None)


def test_is_event_type_enabled_false_when_globally_disabled(db: Session) -> None:
    _seed_event_type(db, "FALL_DOWN", is_active=False)
    assert is_event_type_enabled(db, "FALL_DOWN", zone_id=None) is False


def test_is_event_type_enabled_true_when_zone_not_required(db: Session) -> None:
    """FALL_DOWN은 구역이 필요 없는 유형이라 zone_id 없이도 전역 스위치만 확인한다."""
    _seed_event_type(db, "FALL_DOWN", is_active=True)
    assert is_event_type_enabled(db, "FALL_DOWN", zone_id=None) is True


def test_is_event_type_enabled_false_when_zone_required_but_missing(db: Session) -> None:
    _seed_event_type(db, "VIRTUAL_FENCE", is_active=True)
    assert is_event_type_enabled(db, "VIRTUAL_FENCE", zone_id=None) is False


def test_is_event_type_enabled_false_when_zone_mapping_missing(db: Session) -> None:
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera)
    _seed_event_type(db, "VIRTUAL_FENCE", is_active=True)

    assert is_event_type_enabled(db, "VIRTUAL_FENCE", zone_id=zone.zone_id) is False


def test_is_event_type_enabled_false_when_zone_mapping_inactive(db: Session) -> None:
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera)
    _seed_event_type(db, "VIRTUAL_FENCE", is_active=True)
    db.add(ZoneEventType(zone_id=zone.zone_id, event_type_code="VIRTUAL_FENCE", is_active=False))
    db.commit()

    assert is_event_type_enabled(db, "VIRTUAL_FENCE", zone_id=zone.zone_id) is False


def test_is_event_type_enabled_true_when_both_active(db: Session) -> None:
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera)
    _seed_event_type(db, "VIRTUAL_FENCE", is_active=True)
    db.add(ZoneEventType(zone_id=zone.zone_id, event_type_code="VIRTUAL_FENCE", is_active=True))
    db.commit()

    assert is_event_type_enabled(db, "VIRTUAL_FENCE", zone_id=zone.zone_id) is True


# --- create_or_update_event: 최소 슬롯 수 검증 -------------------------------------


def test_create_or_update_event_rejects_collision_risk_with_single_object(
    db: Session, registry: EventTrackRegistry
) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "COLLISION_RISK")

    with pytest.raises(BusinessRuleViolationError, match="최소 2개"):
        create_or_update_event(
            db,
            event_type_code="COLLISION_RISK",
            camera_id=camera.camera_id,
            detected_at=datetime.now(),
            objects=[_person_object()],
            registry=registry,
        )


# --- create_or_update_event: 생성/갱신(track_id 기반) -----------------------------


def test_create_or_update_event_creates_new_ongoing_event(
    db: Session, registry: EventTrackRegistry
) -> None:
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera)
    _seed_event_type(db, "VIRTUAL_FENCE")
    detected_at = datetime(2026, 8, 9, 10, 0, 0)

    event, is_new = create_or_update_event(
        db,
        event_type_code="VIRTUAL_FENCE",
        camera_id=camera.camera_id,
        zone_id=zone.zone_id,
        detected_at=detected_at,
        risk_level="WARNING",
        track_id=1,
        objects=[_person_object()],
        registry=registry,
    )

    assert is_new is True
    assert event.event_status == "ONGOING"
    assert event.risk_level == "WARNING"
    assert event.started_at == detected_at
    assert event.last_detected_at == detected_at
    assert len(event.event_objects) == 1
    assert len(event.event_objects[0].positions) == 1


def test_create_or_update_event_with_same_track_id_updates_existing_event(
    db: Session, registry: EventTrackRegistry
) -> None:
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera)
    _seed_event_type(db, "VIRTUAL_FENCE")

    first, first_is_new = create_or_update_event(
        db,
        event_type_code="VIRTUAL_FENCE",
        camera_id=camera.camera_id,
        zone_id=zone.zone_id,
        detected_at=datetime(2026, 8, 9, 10, 0, 0),
        risk_level="WARNING",
        track_id=1,
        objects=[_person_object()],
        registry=registry,
    )

    second, second_is_new = create_or_update_event(
        db,
        event_type_code="VIRTUAL_FENCE",
        camera_id=camera.camera_id,
        zone_id=zone.zone_id,
        detected_at=datetime(2026, 8, 9, 10, 0, 3),
        risk_level="DANGER",
        track_id=1,
        objects=[_person_object(pos_x=15)],
        registry=registry,
    )

    assert first_is_new is True
    assert second_is_new is False
    assert second.event_id == first.event_id
    assert second.last_detected_at == datetime(2026, 8, 9, 10, 0, 3)
    # 2026-08-08 확정: 위험도 변경 시 이벤트를 분리하지 않고 등급만 갱신한다.
    assert second.risk_level == "DANGER"
    # 슬롯을 새로 만들지 않고 기존 슬롯에 위치 스냅샷만 추가한다.
    assert len(second.event_objects) == 1
    assert len(second.event_objects[0].positions) == 2


def test_create_or_update_event_with_different_track_id_creates_separate_event(
    db: Session, registry: EventTrackRegistry
) -> None:
    """같은 폴리곤에 동시에 두 명이 들어오면 track_id별로 별개 이벤트가 생긴다."""
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera)
    _seed_event_type(db, "VIRTUAL_FENCE")

    first, first_is_new = create_or_update_event(
        db,
        event_type_code="VIRTUAL_FENCE",
        camera_id=camera.camera_id,
        zone_id=zone.zone_id,
        detected_at=datetime.now(),
        risk_level="WARNING",
        track_id=1,
        objects=[_person_object()],
        registry=registry,
    )
    second, second_is_new = create_or_update_event(
        db,
        event_type_code="VIRTUAL_FENCE",
        camera_id=camera.camera_id,
        zone_id=zone.zone_id,
        detected_at=datetime.now(),
        risk_level="WARNING",
        track_id=2,
        objects=[_person_object()],
        registry=registry,
    )

    assert first_is_new is True
    assert second_is_new is True
    assert first.event_id != second.event_id
    assert len(list_events(db, camera_id=camera.camera_id)) == 2


def test_create_or_update_event_without_track_id_dedups_by_camera_zone_type(
    db: Session, registry: EventTrackRegistry
) -> None:
    """track_id가 없는 유형(예: DOOR_OPEN)은 camera/zone/event_type 조합으로
    진행중 이벤트를 찾는다."""
    camera = _seed_camera(db)
    _seed_event_type(db, "DOOR_OPEN")

    first, first_is_new = create_or_update_event(
        db,
        event_type_code="DOOR_OPEN",
        camera_id=camera.camera_id,
        detected_at=datetime.now(),
        objects=[_door_object()],
        registry=registry,
    )
    second, second_is_new = create_or_update_event(
        db,
        event_type_code="DOOR_OPEN",
        camera_id=camera.camera_id,
        detected_at=datetime.now(),
        objects=[_door_object()],
        registry=registry,
    )

    assert first_is_new is True
    assert second_is_new is False
    assert first.event_id == second.event_id


# --- create_or_update_event: EQUIPMENT(열화상)은 위치 없이, measured_value와 함께 ----


def test_create_or_update_event_stores_measured_value_without_position_for_equipment(
    db: Session, registry: EventTrackRegistry
) -> None:
    """열화상(HIGH_TEMP)은 바운딩박스가 없어 pos_x/pos_y/width/height가 전부 None이어도
    되고, 대신 measured_value(설비 표면온도)가 저장돼야 한다."""
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera)
    _seed_event_type(db, "HIGH_TEMP")

    event, is_new = create_or_update_event(
        db,
        event_type_code="HIGH_TEMP",
        camera_id=camera.camera_id,
        zone_id=zone.zone_id,
        detected_at=datetime(2026, 8, 9, 10, 0, 0),
        objects=[_equipment_object(measured_value=Decimal("95.00"))],
        registry=registry,
    )

    assert is_new is True
    position = event.event_objects[0].positions[0]
    assert position.pos_x is None
    assert position.pos_y is None
    assert position.width is None
    assert position.height is None
    assert position.measured_value == Decimal("95.00")


def test_create_or_update_event_rejects_missing_position_for_non_equipment(
    db: Session, registry: EventTrackRegistry
) -> None:
    """EQUIPMENT가 아닌 object_type_code(예: PERSON)는 위치가 없으면 저장할 수 없다."""
    camera = _seed_camera(db)
    _seed_event_type(db, "FALL_DOWN")

    with pytest.raises(BusinessRuleViolationError):
        create_or_update_event(
            db,
            event_type_code="FALL_DOWN",
            camera_id=camera.camera_id,
            detected_at=datetime.now(),
            track_id=1,
            objects=[_person_object(pos_x=None)],
            registry=registry,
        )


# --- close_timed_out_events -------------------------------------------------------


def test_close_timed_out_events_ends_event_past_timeout(
    db: Session, registry: EventTrackRegistry
) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "FALL_DOWN", detection_timeout_sec=5)

    event, _ = create_or_update_event(
        db,
        event_type_code="FALL_DOWN",
        camera_id=camera.camera_id,
        detected_at=datetime(2026, 8, 9, 10, 0, 0),
        track_id=1,
        objects=[_person_object()],
        registry=registry,
    )

    closed = close_timed_out_events(db, now=datetime(2026, 8, 9, 10, 0, 6), registry=registry)

    assert [e.event_id for e in closed] == [event.event_id]
    refreshed = get_event(db, event.event_id)
    assert refreshed.event_status == "ENDED"
    assert refreshed.ended_at == datetime(2026, 8, 9, 10, 0, 6)


def test_close_timed_out_events_keeps_recently_detected_event_ongoing(
    db: Session, registry: EventTrackRegistry
) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "FALL_DOWN", detection_timeout_sec=5)

    event, _ = create_or_update_event(
        db,
        event_type_code="FALL_DOWN",
        camera_id=camera.camera_id,
        detected_at=datetime(2026, 8, 9, 10, 0, 0),
        track_id=1,
        objects=[_person_object()],
        registry=registry,
    )

    closed = close_timed_out_events(db, now=datetime(2026, 8, 9, 10, 0, 3), registry=registry)

    assert closed == []
    assert get_event(db, event.event_id).event_status == "ONGOING"


def test_close_timed_out_events_clears_registry_so_next_detection_starts_new_event(
    db: Session, registry: EventTrackRegistry
) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "FALL_DOWN", detection_timeout_sec=5)

    first, first_is_new = create_or_update_event(
        db,
        event_type_code="FALL_DOWN",
        camera_id=camera.camera_id,
        detected_at=datetime(2026, 8, 9, 10, 0, 0),
        track_id=1,
        objects=[_person_object()],
        registry=registry,
    )
    close_timed_out_events(db, now=datetime(2026, 8, 9, 10, 0, 10), registry=registry)

    second, second_is_new = create_or_update_event(
        db,
        event_type_code="FALL_DOWN",
        camera_id=camera.camera_id,
        detected_at=datetime(2026, 8, 9, 10, 0, 11),
        track_id=1,
        objects=[_person_object()],
        registry=registry,
    )

    assert first_is_new is True
    assert second_is_new is True
    assert second.event_id != first.event_id


# --- 알림 주기(notify_interval_sec) 제어 -----------------------------------------


def test_create_or_update_event_sets_last_notified_at_on_creation(
    db: Session, registry: EventTrackRegistry
) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "FALL_DOWN")
    detected_at = datetime(2026, 8, 9, 10, 0, 0)

    event, _ = create_or_update_event(
        db,
        event_type_code="FALL_DOWN",
        camera_id=camera.camera_id,
        detected_at=detected_at,
        track_id=1,
        objects=[_person_object()],
        registry=registry,
    )

    assert event.last_notified_at == detected_at


def test_should_send_notification_always_true_for_new_event(
    db: Session, registry: EventTrackRegistry
) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "FALL_DOWN", notify_interval_sec=3)

    event, is_new = create_or_update_event(
        db,
        event_type_code="FALL_DOWN",
        camera_id=camera.camera_id,
        detected_at=datetime(2026, 8, 9, 10, 0, 0),
        track_id=1,
        objects=[_person_object()],
        registry=registry,
    )

    assert should_send_notification(event, at=datetime(2026, 8, 9, 10, 0, 0), is_new=is_new) is True


def test_should_send_notification_false_before_interval_elapsed(
    db: Session, registry: EventTrackRegistry
) -> None:
    """마지막 알림(START) 이후 notify_interval_sec(3초)가 아직 안 지났으면 ONGOING을
    또 보내면 안 된다 — 매 프레임(재감지)마다 무조건 전송하던 버그의 재발 방지용."""
    camera = _seed_camera(db)
    _seed_event_type(db, "FALL_DOWN", notify_interval_sec=3)

    event, _ = create_or_update_event(
        db,
        event_type_code="FALL_DOWN",
        camera_id=camera.camera_id,
        detected_at=datetime(2026, 8, 9, 10, 0, 0),
        track_id=1,
        objects=[_person_object()],
        registry=registry,
    )

    assert should_send_notification(event, at=datetime(2026, 8, 9, 10, 0, 2), is_new=False) is False


def test_should_send_notification_true_after_interval_elapsed(
    db: Session, registry: EventTrackRegistry
) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "FALL_DOWN", notify_interval_sec=3)

    event, _ = create_or_update_event(
        db,
        event_type_code="FALL_DOWN",
        camera_id=camera.camera_id,
        detected_at=datetime(2026, 8, 9, 10, 0, 0),
        track_id=1,
        objects=[_person_object()],
        registry=registry,
    )

    assert should_send_notification(event, at=datetime(2026, 8, 9, 10, 0, 3), is_new=False) is True


def test_mark_notified_updates_last_notified_at(db: Session, registry: EventTrackRegistry) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "FALL_DOWN", notify_interval_sec=3)

    event, _ = create_or_update_event(
        db,
        event_type_code="FALL_DOWN",
        camera_id=camera.camera_id,
        detected_at=datetime(2026, 8, 9, 10, 0, 0),
        track_id=1,
        objects=[_person_object()],
        registry=registry,
    )

    mark_notified(db, event, datetime(2026, 8, 9, 10, 0, 5))

    assert get_event(db, event.event_id).last_notified_at == datetime(2026, 8, 9, 10, 0, 5)


# --- 조회 --------------------------------------------------------------------------


def test_get_event_raises_not_found(db: Session) -> None:
    with pytest.raises(NotFoundError):
        get_event(db, 9999)


def test_list_events_filters_by_status(db: Session, registry: EventTrackRegistry) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "FALL_DOWN", detection_timeout_sec=5)

    create_or_update_event(
        db,
        event_type_code="FALL_DOWN",
        camera_id=camera.camera_id,
        detected_at=datetime(2026, 8, 9, 10, 0, 0),
        track_id=1,
        objects=[_person_object()],
        registry=registry,
    )
    close_timed_out_events(db, now=datetime(2026, 8, 9, 10, 0, 10), registry=registry)
    create_or_update_event(
        db,
        event_type_code="FALL_DOWN",
        camera_id=camera.camera_id,
        detected_at=datetime(2026, 8, 9, 10, 0, 11),
        track_id=2,
        objects=[_person_object()],
        registry=registry,
    )

    ongoing = list_events(db, camera_id=camera.camera_id, event_status="ONGOING")
    ended = list_events(db, camera_id=camera.camera_id, event_status="ENDED")

    assert len(ongoing) == 1
    assert len(ended) == 1
