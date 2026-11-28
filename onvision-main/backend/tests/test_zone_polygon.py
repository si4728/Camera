"""`app/services/zone/polygon.py`(구역 폴리곤 등록/수정/삭제 서비스) 동작 확인"""

from collections.abc import Generator
from datetime import datetime
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import BusinessRuleViolationError, ConflictError, NotFoundError
from app.db.models import Camera, Event, EventType, NvrInfo, ThresholdSetting, Zone
from app.schemas.geometry import Point
from app.services.zone.polygon import (
    MIN_POLYGON_POINTS,
    create_zone,
    delete_zone,
    get_zone,
    list_zones,
    load_polygon_points,
    update_zone,
    validate_polygon,
)
from tests.conftest import autoincrement_pk, create_sqlite_engine

SQUARE = [{"x": 0, "y": 0}, {"x": 100, "y": 0}, {"x": 100, "y": 100}, {"x": 0, "y": 100}]


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Generator[Session, None, None]:
    engine = create_sqlite_engine(
        NvrInfo.__table__,
        Camera.__table__,
        Zone.__table__,
        EventType.__table__,
        ThresholdSetting.__table__,
        Event.__table__,
    )
    listeners = [
        (NvrInfo, autoincrement_pk(NvrInfo, "nvr_id")),
        (Camera, autoincrement_pk(Camera, "camera_id")),
        (Zone, autoincrement_pk(Zone, "zone_id")),
        (Event, autoincrement_pk(Event, "event_id")),
    ]
    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    try:
        yield session
    finally:
        session.close()
        for model, listener in listeners:
            event.remove(model, "before_insert", listener)
        engine.dispose()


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
        "camera_name": "정문 게이트 카메라",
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


# --- validate_polygon: 순수 검증 로직 ---------------------------------------


def test_validate_polygon_returns_json_ready_points() -> None:
    result = validate_polygon([Point(x=0, y=0), Point(x=10, y=0), Point(x=0, y=10)], 100, 100)

    assert result == [{"x": 0, "y": 0}, {"x": 10, "y": 0}, {"x": 0, "y": 10}]


def test_validate_polygon_rejects_fewer_than_three_points() -> None:
    with pytest.raises(BusinessRuleViolationError) as exc:
        validate_polygon([{"x": 0, "y": 0}, {"x": 10, "y": 10}], 100, 100)

    assert str(MIN_POLYGON_POINTS) in exc.value.message


def test_validate_polygon_rejects_duplicate_vertices() -> None:
    points = [{"x": 0, "y": 0}, {"x": 10, "y": 0}, {"x": 0, "y": 0}, {"x": 10, "y": 10}]

    with pytest.raises(BusinessRuleViolationError, match="중복"):
        validate_polygon(points, 100, 100)


@pytest.mark.parametrize(
    "bad_point",
    [{"x": -1, "y": 5}, {"x": 5, "y": -1}, {"x": 101, "y": 5}, {"x": 5, "y": 101}],
)
def test_validate_polygon_rejects_points_outside_screen(bad_point: dict[str, int]) -> None:
    points = [{"x": 0, "y": 0}, {"x": 10, "y": 0}, bad_point]

    with pytest.raises(BusinessRuleViolationError, match="화면 크기"):
        validate_polygon(points, 100, 100)


def test_validate_polygon_allows_points_on_the_screen_edge() -> None:
    points = [{"x": 0, "y": 0}, {"x": 100, "y": 0}, {"x": 100, "y": 100}]

    assert len(validate_polygon(points, 100, 100)) == 3


def test_validate_polygon_rejects_self_intersecting_polygon() -> None:
    # 꼭짓점 순서가 꼬여 모래시계 모양이 되는 경우
    bowtie = [{"x": 0, "y": 0}, {"x": 100, "y": 100}, {"x": 100, "y": 0}, {"x": 0, "y": 100}]

    with pytest.raises(BusinessRuleViolationError, match="교차"):
        validate_polygon(bowtie, 200, 200)


def test_validate_polygon_accepts_concave_polygon() -> None:
    # ㄱ자 형태의 오목 다각형은 자기교차가 아니므로 허용되어야 한다.
    concave = [
        {"x": 0, "y": 0},
        {"x": 100, "y": 0},
        {"x": 100, "y": 40},
        {"x": 40, "y": 40},
        {"x": 40, "y": 100},
        {"x": 0, "y": 100},
    ]

    assert len(validate_polygon(concave, 200, 200)) == 6


def test_validate_polygon_rejects_collinear_points() -> None:
    line = [{"x": 0, "y": 0}, {"x": 10, "y": 10}, {"x": 20, "y": 20}]

    with pytest.raises(BusinessRuleViolationError, match="면적이 0"):
        validate_polygon(line, 100, 100)


def test_validate_polygon_rejects_malformed_point() -> None:
    with pytest.raises(BusinessRuleViolationError, match="정수"):
        validate_polygon([{"x": 0}, {"x": 10, "y": 0}, {"x": 0, "y": 10}], 100, 100)


# --- 등록 -------------------------------------------------------------------


def test_create_zone_persists_polygon(db: Session) -> None:
    camera = _seed_camera(db)

    zone = create_zone(
        db, camera_id=camera.camera_id, zone_name="크레인 하부 위험구역", polygon_points=SQUARE
    )

    assert zone.zone_id is not None
    assert zone.polygon_points == SQUARE
    assert zone.is_active is True
    assert load_polygon_points(zone) == [Point(**p) for p in SQUARE]


def test_create_zone_defaults_screen_size_to_camera(db: Session) -> None:
    camera = _seed_camera(db, screen_width=1280, screen_height=720)

    zone = create_zone(db, camera_id=camera.camera_id, zone_name="구역", polygon_points=SQUARE)

    assert (zone.screen_width, zone.screen_height) == (1280, 720)


def test_create_zone_accepts_explicit_screen_size(db: Session) -> None:
    camera = _seed_camera(db)

    zone = create_zone(
        db,
        camera_id=camera.camera_id,
        zone_name="구역",
        polygon_points=SQUARE,
        screen_width=640,
        screen_height=480,
    )

    assert (zone.screen_width, zone.screen_height) == (640, 480)


def test_create_zone_allows_multiple_polygons_per_camera(db: Session) -> None:
    camera = _seed_camera(db)
    create_zone(db, camera_id=camera.camera_id, zone_name="구역1", polygon_points=SQUARE)
    create_zone(
        db,
        camera_id=camera.camera_id,
        zone_name="구역2",
        polygon_points=[{"x": 200, "y": 200}, {"x": 300, "y": 200}, {"x": 300, "y": 300}],
    )

    assert len(list_zones(db, camera_id=camera.camera_id)) == 2


def test_create_zone_raises_404_for_unknown_camera(db: Session) -> None:
    with pytest.raises(NotFoundError):
        create_zone(db, camera_id=999, zone_name="구역", polygon_points=SQUARE)


def test_create_zone_rejects_polygon_outside_camera_screen(db: Session) -> None:
    camera = _seed_camera(db, screen_width=640, screen_height=480)

    with pytest.raises(BusinessRuleViolationError, match="화면 크기"):
        create_zone(
            db,
            camera_id=camera.camera_id,
            zone_name="구역",
            polygon_points=[{"x": 0, "y": 0}, {"x": 700, "y": 0}, {"x": 700, "y": 400}],
        )


def test_create_zone_rejects_two_point_polygon_before_hitting_db(db: Session) -> None:
    camera = _seed_camera(db)

    with pytest.raises(BusinessRuleViolationError):
        create_zone(
            db,
            camera_id=camera.camera_id,
            zone_name="구역",
            polygon_points=[{"x": 0, "y": 0}, {"x": 10, "y": 10}],
        )
    assert list_zones(db) == []


def test_db_check_constraint_also_rejects_two_point_polygon(db: Session) -> None:
    """서비스 검증을 우회해도 DB의 chk_zone_polygon_min_points가 막는지 확인한다."""
    camera = _seed_camera(db)
    db.add(
        Zone(
            camera_id=camera.camera_id,
            zone_name="구역",
            polygon_points=[{"x": 0, "y": 0}, {"x": 10, "y": 10}],
            screen_width=1920,
            screen_height=1080,
        )
    )

    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


# --- 조회 -------------------------------------------------------------------


def test_get_zone_raises_404_for_unknown_id(db: Session) -> None:
    with pytest.raises(NotFoundError):
        get_zone(db, 999)


def test_list_zones_filters_by_camera_and_active(db: Session) -> None:
    camera1 = _seed_camera(db)
    camera2 = _seed_camera(db, channel_no=2, camera_name="후문 카메라")
    create_zone(db, camera_id=camera1.camera_id, zone_name="A", polygon_points=SQUARE)
    create_zone(
        db, camera_id=camera1.camera_id, zone_name="B", polygon_points=SQUARE, is_active=False
    )
    create_zone(db, camera_id=camera2.camera_id, zone_name="C", polygon_points=SQUARE)

    assert [z.zone_name for z in list_zones(db, camera_id=camera1.camera_id)] == ["A", "B"]
    assert [z.zone_name for z in list_zones(db, is_active=True)] == ["A", "C"]


# --- 수정 -------------------------------------------------------------------


def test_update_zone_only_changes_provided_fields(db: Session) -> None:
    camera = _seed_camera(db)
    zone = create_zone(db, camera_id=camera.camera_id, zone_name="이전 이름", polygon_points=SQUARE)

    updated = update_zone(db, zone.zone_id, zone_name="새 이름")

    assert updated.zone_name == "새 이름"
    assert updated.polygon_points == SQUARE
    assert updated.is_active is True


def test_update_zone_replaces_polygon(db: Session) -> None:
    camera = _seed_camera(db)
    zone = create_zone(db, camera_id=camera.camera_id, zone_name="구역", polygon_points=SQUARE)
    triangle = [{"x": 10, "y": 10}, {"x": 50, "y": 10}, {"x": 50, "y": 50}]

    updated = update_zone(db, zone.zone_id, polygon_points=triangle)

    assert updated.polygon_points == triangle


def test_update_zone_can_deactivate(db: Session) -> None:
    camera = _seed_camera(db)
    zone = create_zone(db, camera_id=camera.camera_id, zone_name="구역", polygon_points=SQUARE)

    assert update_zone(db, zone.zone_id, is_active=False).is_active is False


def test_update_zone_rejects_invalid_new_polygon(db: Session) -> None:
    camera = _seed_camera(db)
    zone = create_zone(db, camera_id=camera.camera_id, zone_name="구역", polygon_points=SQUARE)

    with pytest.raises(BusinessRuleViolationError):
        update_zone(db, zone.zone_id, polygon_points=[{"x": 0, "y": 0}, {"x": 5, "y": 5}])

    db.rollback()
    assert get_zone(db, zone.zone_id).polygon_points == SQUARE


def test_update_zone_revalidates_existing_polygon_against_smaller_screen(db: Session) -> None:
    camera = _seed_camera(db)
    zone = create_zone(db, camera_id=camera.camera_id, zone_name="구역", polygon_points=SQUARE)

    with pytest.raises(BusinessRuleViolationError, match="화면 크기"):
        update_zone(db, zone.zone_id, screen_width=50, screen_height=50)


def test_update_zone_rejects_non_positive_screen_size(db: Session) -> None:
    camera = _seed_camera(db)
    zone = create_zone(db, camera_id=camera.camera_id, zone_name="구역", polygon_points=SQUARE)

    with pytest.raises(BusinessRuleViolationError, match="0보다"):
        update_zone(db, zone.zone_id, screen_width=0)


def test_update_zone_raises_404_for_unknown_id(db: Session) -> None:
    with pytest.raises(NotFoundError):
        update_zone(db, 999, zone_name="x")


# --- 삭제 -------------------------------------------------------------------


def test_delete_zone_removes_row(db: Session) -> None:
    camera = _seed_camera(db)
    zone = create_zone(db, camera_id=camera.camera_id, zone_name="구역", polygon_points=SQUARE)

    delete_zone(db, zone.zone_id)

    with pytest.raises(NotFoundError):
        get_zone(db, zone.zone_id)


def test_delete_zone_raises_404_for_unknown_id(db: Session) -> None:
    with pytest.raises(NotFoundError):
        delete_zone(db, 999)


def test_delete_zone_raises_409_when_events_reference_it(db: Session) -> None:
    camera = _seed_camera(db)
    zone = create_zone(db, camera_id=camera.camera_id, zone_name="구역", polygon_points=SQUARE)
    db.add(EventType(event_type_code="VIRTUAL_FENCE", event_type_name="가상펜스 침입"))
    db.flush()
    db.add(
        Event(
            camera_id=camera.camera_id,
            zone_id=zone.zone_id,
            event_type_code="VIRTUAL_FENCE",
            risk_level="DANGER",
            event_status="ONGOING",
            started_at=datetime(2026, 8, 7, 9, 0, 0),
            last_detected_at=datetime(2026, 8, 7, 9, 0, 5),
            last_notified_at=datetime(2026, 8, 7, 9, 0, 0),
        )
    )
    db.commit()

    with pytest.raises(ConflictError, match="삭제할 수 없습니다"):
        delete_zone(db, zone.zone_id)
