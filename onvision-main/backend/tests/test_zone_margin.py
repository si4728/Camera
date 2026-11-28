"""`app/services/zone/margin.py`(구역-감지기능 매핑, 가상펜스 경고 마진 설정) 동작 확인"""

from collections.abc import Generator
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import BusinessRuleViolationError, ConflictError, NotFoundError
from app.db.models import Camera, EventType, NvrInfo, Zone, ZoneEventType
from app.services.zone.margin import (
    MARGIN_ELIGIBLE_EVENT_TYPE_CODES,
    create_zone_event_type,
    delete_zone_event_type,
    get_zone_event_type,
    list_zone_event_types,
    update_zone_event_type,
    validate_warning_margin_px,
)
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
    )
    listeners = [
        (NvrInfo, autoincrement_pk(NvrInfo, "nvr_id")),
        (Camera, autoincrement_pk(Camera, "camera_id")),
        (Zone, autoincrement_pk(Zone, "zone_id")),
    ]
    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    try:
        yield session
    finally:
        session.close()
        for model, listener in listeners:
            event.remove(model, "before_insert", listener)
        engine.dispose()


def _seed_zone(db: Session, **overrides: Any) -> Zone:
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

    camera = Camera(
        nvr_id=nvr.nvr_id,
        channel_no=1,
        camera_name="정문 게이트 카메라",
        camera_type="GENERAL",
        screen_width=1920,
        screen_height=1080,
    )
    db.add(camera)
    db.commit()
    db.refresh(camera)

    return create_zone(
        db, camera_id=camera.camera_id, zone_name="위험구역", polygon_points=SQUARE, **overrides
    )


def _seed_event_types(db: Session) -> None:
    db.add_all(
        [
            EventType(event_type_code="VIRTUAL_FENCE", event_type_name="가상펜스 침입"),
            EventType(event_type_code="HIGH_TEMP", event_type_name="이상고온"),
        ]
    )
    db.commit()


# --- validate_warning_margin_px: 순수 검증 로직 ------------------------------


def test_validate_warning_margin_px_allows_none_for_any_event_type() -> None:
    assert validate_warning_margin_px("HIGH_TEMP", None) is None
    assert validate_warning_margin_px("VIRTUAL_FENCE", None) is None


def test_validate_warning_margin_px_accepts_positive_value_for_virtual_fence() -> None:
    assert validate_warning_margin_px("VIRTUAL_FENCE", 50) == 50


def test_validate_warning_margin_px_rejects_non_virtual_fence_event_type() -> None:
    with pytest.raises(BusinessRuleViolationError, match="VIRTUAL_FENCE"):
        validate_warning_margin_px("HIGH_TEMP", 50)


@pytest.mark.parametrize("bad_value", [0, -1, -50])
def test_validate_warning_margin_px_rejects_non_positive_value(bad_value: int) -> None:
    with pytest.raises(BusinessRuleViolationError, match="0보다"):
        validate_warning_margin_px("VIRTUAL_FENCE", bad_value)


def test_margin_eligible_event_type_codes_is_virtual_fence_only() -> None:
    assert MARGIN_ELIGIBLE_EVENT_TYPE_CODES == frozenset({"VIRTUAL_FENCE"})


# --- 등록 ----------------------------------------------------------------------


def test_create_zone_event_type_with_margin(db: Session) -> None:
    zone = _seed_zone(db)
    _seed_event_types(db)

    mapping = create_zone_event_type(
        db, zone_id=zone.zone_id, event_type_code="VIRTUAL_FENCE", warning_margin_px=50
    )

    assert (mapping.zone_id, mapping.event_type_code) == (zone.zone_id, "VIRTUAL_FENCE")
    assert mapping.warning_margin_px == 50
    assert mapping.is_active is True


def test_create_zone_event_type_without_margin_for_non_virtual_fence(db: Session) -> None:
    zone = _seed_zone(db)
    _seed_event_types(db)

    mapping = create_zone_event_type(db, zone_id=zone.zone_id, event_type_code="HIGH_TEMP")

    assert mapping.warning_margin_px is None


def test_create_zone_event_type_rejects_margin_on_non_virtual_fence(db: Session) -> None:
    zone = _seed_zone(db)
    _seed_event_types(db)

    with pytest.raises(BusinessRuleViolationError, match="VIRTUAL_FENCE"):
        create_zone_event_type(
            db, zone_id=zone.zone_id, event_type_code="HIGH_TEMP", warning_margin_px=30
        )
    assert list_zone_event_types(db, zone_id=zone.zone_id) == []


def test_create_zone_event_type_raises_404_for_unknown_zone(db: Session) -> None:
    _seed_event_types(db)

    with pytest.raises(NotFoundError):
        create_zone_event_type(db, zone_id=999, event_type_code="VIRTUAL_FENCE")


def test_create_zone_event_type_raises_404_for_unknown_event_type(db: Session) -> None:
    zone = _seed_zone(db)

    with pytest.raises(NotFoundError):
        create_zone_event_type(db, zone_id=zone.zone_id, event_type_code="NOT_A_TYPE")


def test_create_zone_event_type_raises_409_on_duplicate_mapping(db: Session) -> None:
    zone = _seed_zone(db)
    _seed_event_types(db)
    create_zone_event_type(db, zone_id=zone.zone_id, event_type_code="VIRTUAL_FENCE")

    with pytest.raises(ConflictError):
        create_zone_event_type(db, zone_id=zone.zone_id, event_type_code="VIRTUAL_FENCE")


def test_db_check_constraint_also_rejects_non_positive_margin(db: Session) -> None:
    """서비스 검증을 우회해도 DB의 chk_zone_event_type_margin_positive가 막는지 확인한다."""
    zone = _seed_zone(db)
    _seed_event_types(db)
    db.add(
        ZoneEventType(zone_id=zone.zone_id, event_type_code="VIRTUAL_FENCE", warning_margin_px=0)
    )

    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


# --- 조회 ----------------------------------------------------------------------


def test_get_zone_event_type_raises_404_for_unknown_mapping(db: Session) -> None:
    zone = _seed_zone(db)

    with pytest.raises(NotFoundError):
        get_zone_event_type(db, zone.zone_id, "VIRTUAL_FENCE")


def test_list_zone_event_types_filters(db: Session) -> None:
    zone = _seed_zone(db)
    _seed_event_types(db)
    create_zone_event_type(
        db, zone_id=zone.zone_id, event_type_code="VIRTUAL_FENCE", warning_margin_px=50
    )
    create_zone_event_type(db, zone_id=zone.zone_id, event_type_code="HIGH_TEMP", is_active=False)

    assert [m.event_type_code for m in list_zone_event_types(db, zone_id=zone.zone_id)] == [
        "HIGH_TEMP",
        "VIRTUAL_FENCE",
    ]
    assert [m.event_type_code for m in list_zone_event_types(db, is_active=True)] == [
        "VIRTUAL_FENCE"
    ]


# --- 수정 ----------------------------------------------------------------------


def test_update_zone_event_type_changes_margin(db: Session) -> None:
    zone = _seed_zone(db)
    _seed_event_types(db)
    create_zone_event_type(
        db, zone_id=zone.zone_id, event_type_code="VIRTUAL_FENCE", warning_margin_px=30
    )

    updated = update_zone_event_type(db, zone.zone_id, "VIRTUAL_FENCE", warning_margin_px=80)

    assert updated.warning_margin_px == 80


def test_update_zone_event_type_can_clear_margin_with_explicit_none(db: Session) -> None:
    zone = _seed_zone(db)
    _seed_event_types(db)
    create_zone_event_type(
        db, zone_id=zone.zone_id, event_type_code="VIRTUAL_FENCE", warning_margin_px=30
    )

    updated = update_zone_event_type(db, zone.zone_id, "VIRTUAL_FENCE", warning_margin_px=None)

    assert updated.warning_margin_px is None


def test_update_zone_event_type_without_margin_kwarg_leaves_it_unchanged(db: Session) -> None:
    zone = _seed_zone(db)
    _seed_event_types(db)
    create_zone_event_type(
        db, zone_id=zone.zone_id, event_type_code="VIRTUAL_FENCE", warning_margin_px=30
    )

    updated = update_zone_event_type(db, zone.zone_id, "VIRTUAL_FENCE", is_active=False)

    assert updated.warning_margin_px == 30
    assert updated.is_active is False


def test_update_zone_event_type_rejects_margin_on_non_virtual_fence(db: Session) -> None:
    zone = _seed_zone(db)
    _seed_event_types(db)
    create_zone_event_type(db, zone_id=zone.zone_id, event_type_code="HIGH_TEMP")

    with pytest.raises(BusinessRuleViolationError, match="VIRTUAL_FENCE"):
        update_zone_event_type(db, zone.zone_id, "HIGH_TEMP", warning_margin_px=10)


def test_update_zone_event_type_raises_404_for_unknown_mapping(db: Session) -> None:
    zone = _seed_zone(db)

    with pytest.raises(NotFoundError):
        update_zone_event_type(db, zone.zone_id, "VIRTUAL_FENCE", is_active=False)


# --- 삭제 ----------------------------------------------------------------------


def test_delete_zone_event_type_removes_row(db: Session) -> None:
    zone = _seed_zone(db)
    _seed_event_types(db)
    create_zone_event_type(db, zone_id=zone.zone_id, event_type_code="VIRTUAL_FENCE")

    delete_zone_event_type(db, zone.zone_id, "VIRTUAL_FENCE")

    with pytest.raises(NotFoundError):
        get_zone_event_type(db, zone.zone_id, "VIRTUAL_FENCE")


def test_delete_zone_event_type_raises_404_for_unknown_mapping(db: Session) -> None:
    zone = _seed_zone(db)

    with pytest.raises(NotFoundError):
        delete_zone_event_type(db, zone.zone_id, "VIRTUAL_FENCE")
