"""`app/services/pipeline_config/thermal_camera.py`(HIGH_TEMP 판정용 DB 설정 조립)
동작 확인."""

from collections.abc import Generator
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import event as sa_event
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Camera, EventType, NvrInfo, ThresholdSetting, Zone, ZoneEventType
from app.services.pipeline_config.thermal_camera import build_thermal_camera_config
from app.services.threshold.settings import create_threshold_setting
from app.services.zone.margin import create_zone_event_type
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
    )
    listeners = [
        (NvrInfo, autoincrement_pk(NvrInfo, "nvr_id")),
        (Camera, autoincrement_pk(Camera, "camera_id")),
        (Zone, autoincrement_pk(Zone, "zone_id")),
        (ThresholdSetting, autoincrement_pk(ThresholdSetting, "threshold_id")),
    ]
    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    try:
        yield session
    finally:
        session.close()
        for model, listener in listeners:
            sa_event.remove(model, "before_insert", listener)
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
        "camera_name": "열화상 카메라",
        "camera_type": "THERMAL",
        "screen_width": 640,
        "screen_height": 480,
    }
    base.update(overrides)
    camera = Camera(**base)
    db.add(camera)
    db.commit()
    db.refresh(camera)
    return camera


def _seed_event_type(db: Session, event_type_code: str, *, is_active: bool = True) -> EventType:
    event_type = EventType(
        event_type_code=event_type_code, event_type_name=event_type_code, is_active=is_active
    )
    db.add(event_type)
    db.commit()
    return event_type


def test_build_thermal_camera_config_rejects_general_camera(db: Session) -> None:
    camera = _seed_camera(db, camera_type="GENERAL")

    with pytest.raises(ValueError):
        build_thermal_camera_config(db, camera)


def test_includes_zone_with_active_threshold_end_to_end(db: Session) -> None:
    camera = _seed_camera(db)
    zone = create_zone(db, camera_id=camera.camera_id, zone_name="설비 A", polygon_points=SQUARE)
    _seed_event_type(db, "HIGH_TEMP")
    create_zone_event_type(db, zone_id=zone.zone_id, event_type_code="HIGH_TEMP")
    create_threshold_setting(
        db,
        camera_id=camera.camera_id,
        zone_id=zone.zone_id,
        min_threshold_value=None,
        max_threshold_value=Decimal("90.00"),
        unit="℃",
    )

    configs = build_thermal_camera_config(db, camera)

    assert len(configs) == 1
    zone_config = configs[0]
    assert zone_config.zone_id == zone.zone_id
    assert zone_config.polygon_points == SQUARE
    assert zone_config.screen_width == zone.screen_width
    assert zone_config.screen_height == zone.screen_height
    assert zone_config.threshold.max_threshold_value == Decimal("90.00")
    assert zone_config.threshold.min_threshold_value is None


def test_excludes_zone_when_high_temp_mapping_missing(db: Session) -> None:
    camera = _seed_camera(db)
    zone = create_zone(db, camera_id=camera.camera_id, zone_name="설비 A", polygon_points=SQUARE)
    _seed_event_type(db, "HIGH_TEMP")
    create_threshold_setting(
        db,
        camera_id=camera.camera_id,
        zone_id=zone.zone_id,
        min_threshold_value=None,
        max_threshold_value=Decimal("90.00"),
        unit="℃",
    )

    configs = build_thermal_camera_config(db, camera)

    assert configs == []


def test_excludes_zone_when_no_active_threshold(db: Session) -> None:
    """구역·감지기능은 켜져 있어도 임계값 설정이 없으면 판정을 못 하므로 뺀다."""
    camera = _seed_camera(db)
    zone = create_zone(db, camera_id=camera.camera_id, zone_name="설비 A", polygon_points=SQUARE)
    _seed_event_type(db, "HIGH_TEMP")
    create_zone_event_type(db, zone_id=zone.zone_id, event_type_code="HIGH_TEMP")

    configs = build_thermal_camera_config(db, camera)

    assert configs == []


def test_uses_most_recent_active_threshold_when_multiple_exist(db: Session) -> None:
    """create_threshold_setting의 '대체' 패턴상 동일 범위에 활성 설정이 2개 이상 남는
    건 비정상이지만, 방어적으로 threshold_id가 가장 큰 것을 쓴다."""
    camera = _seed_camera(db)
    zone = create_zone(db, camera_id=camera.camera_id, zone_name="설비 A", polygon_points=SQUARE)
    _seed_event_type(db, "HIGH_TEMP")
    create_zone_event_type(db, zone_id=zone.zone_id, event_type_code="HIGH_TEMP")

    create_threshold_setting(
        db,
        camera_id=camera.camera_id,
        zone_id=zone.zone_id,
        min_threshold_value=None,
        max_threshold_value=Decimal("80.00"),
        unit="℃",
    )
    # camera_id를 다르게 줘서(None) '대체' 로직(같은 camera_id/zone_id 비활성화)을
    # 건너뛰고 인위적으로 활성 설정 2개를 동시에 남긴다.
    newer = create_threshold_setting(
        db,
        camera_id=None,
        zone_id=zone.zone_id,
        min_threshold_value=None,
        max_threshold_value=Decimal("95.00"),
        unit="℃",
    )

    configs = build_thermal_camera_config(db, camera)

    assert len(configs) == 1
    assert configs[0].threshold.threshold_id == newer.threshold_id
    assert configs[0].threshold.max_threshold_value == Decimal("95.00")


def test_ignores_threshold_scoped_to_different_zone(db: Session) -> None:
    camera = _seed_camera(db)
    zone_a = create_zone(db, camera_id=camera.camera_id, zone_name="설비 A", polygon_points=SQUARE)
    zone_b = create_zone(db, camera_id=camera.camera_id, zone_name="설비 B", polygon_points=SQUARE)
    _seed_event_type(db, "HIGH_TEMP")
    create_zone_event_type(db, zone_id=zone_a.zone_id, event_type_code="HIGH_TEMP")
    create_zone_event_type(db, zone_id=zone_b.zone_id, event_type_code="HIGH_TEMP")
    create_threshold_setting(
        db,
        camera_id=camera.camera_id,
        zone_id=zone_b.zone_id,
        min_threshold_value=None,
        max_threshold_value=Decimal("90.00"),
        unit="℃",
    )

    configs = build_thermal_camera_config(db, camera)

    assert [c.zone_id for c in configs] == [zone_b.zone_id]
