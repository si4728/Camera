"""`app/services/pipeline_config/watermark.py`(카메라 설정 변경 시점 워터마크) 동작
확인.

각 행의 `updated_at`을 명시적으로 지정해(= `server_default`를 우회) 시간 순서를
결정적으로 통제한다 — 실제 벽시계 시간차에 의존하면 SQLite `CURRENT_TIMESTAMP`의 초
단위 해상도 때문에 플레이키해질 수 있다."""

from collections.abc import Generator
from datetime import datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import event as sa_event
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import NotFoundError
from app.db.models import Camera, EventType, NvrInfo, ThresholdSetting, Zone, ZoneEventType
from app.services.pipeline_config.watermark import get_camera_config_watermark
from tests.conftest import autoincrement_pk, create_sqlite_engine

SQUARE = [{"x": 0, "y": 0}, {"x": 100, "y": 0}, {"x": 100, "y": 100}, {"x": 0, "y": 100}]

_T0 = datetime(2026, 8, 9, 10, 0, 0)
_T1 = datetime(2026, 8, 9, 10, 0, 10)
_T2 = datetime(2026, 8, 9, 10, 0, 20)
_T3 = datetime(2026, 8, 9, 10, 0, 30)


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


def _seed_camera(db: Session, *, updated_at: datetime, **overrides: Any) -> Camera:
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
        "camera_name": "카메라",
        "camera_type": "GENERAL",
        "screen_width": 1920,
        "screen_height": 1080,
        "updated_at": updated_at,
    }
    base.update(overrides)
    camera = Camera(**base)
    db.add(camera)
    db.commit()
    db.refresh(camera)
    return camera


def test_raises_not_found_for_unknown_camera(db: Session) -> None:
    with pytest.raises(NotFoundError):
        get_camera_config_watermark(db, 9999)


def test_watermark_is_camera_updated_at_when_nothing_else_exists(db: Session) -> None:
    camera = _seed_camera(db, updated_at=_T0)

    assert get_camera_config_watermark(db, camera.camera_id) == _T0


def test_watermark_picks_max_across_zone_mapping_and_threshold(db: Session) -> None:
    camera = _seed_camera(db, updated_at=_T0)
    zone = Zone(
        camera_id=camera.camera_id,
        zone_name="구역",
        polygon_points=SQUARE,
        screen_width=1920,
        screen_height=1080,
        updated_at=_T1,
    )
    db.add(zone)
    db.add(EventType(event_type_code="VIRTUAL_FENCE", event_type_name="가상펜스"))
    db.flush()

    mapping = ZoneEventType(
        zone_id=zone.zone_id,
        event_type_code="VIRTUAL_FENCE",
        updated_at=_T2,
    )
    db.add(mapping)

    threshold = ThresholdSetting(
        camera_id=camera.camera_id,
        zone_id=zone.zone_id,
        min_threshold_value=None,
        max_threshold_value=Decimal("90.00"),
        unit="℃",
        updated_at=_T3,
    )
    db.add(threshold)
    db.commit()

    assert get_camera_config_watermark(db, camera.camera_id) == _T3


def test_watermark_ignores_other_cameras(db: Session) -> None:
    camera_a = _seed_camera(db, updated_at=_T0)
    camera_b = _seed_camera(db, updated_at=_T0, channel_no=2)
    zone_b = Zone(
        camera_id=camera_b.camera_id,
        zone_name="구역 B",
        polygon_points=SQUARE,
        screen_width=1920,
        screen_height=1080,
        updated_at=_T3,
    )
    db.add(zone_b)
    db.commit()

    assert get_camera_config_watermark(db, camera_a.camera_id) == _T0


def test_watermark_includes_camera_wide_threshold_without_zone(db: Session) -> None:
    """zone_id 없이 camera_id만 있는(카메라 전체 적용) threshold_setting도 포함한다."""
    camera = _seed_camera(db, updated_at=_T0)
    threshold = ThresholdSetting(
        camera_id=camera.camera_id,
        zone_id=None,
        min_threshold_value=None,
        max_threshold_value=Decimal("90.00"),
        unit="℃",
        updated_at=_T3,
    )
    db.add(threshold)
    db.commit()

    assert get_camera_config_watermark(db, camera.camera_id) == _T3
