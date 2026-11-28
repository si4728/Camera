"""`app/services/pipeline_config/general_camera.py`(가상펜스/충돌위험/문 개폐 판정용
DB 설정 조립) 동작 확인."""

import json
from collections.abc import Generator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import event as sa_event
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Camera, EventType, NvrInfo, Zone, ZoneEventType
from app.services.pipeline_config import general_camera
from app.services.pipeline_config.general_camera import (
    COLLISION_RISK_CLASS_PAIRS,
    VIRTUAL_FENCE_TARGET_CLASSES,
    build_general_camera_config,
)
from app.services.zone.margin import create_zone_event_type
from app.services.zone.polygon import create_zone
from app.vision_ai.pipelines.general_camera.door_state import (
    DoorCalibration,
    LeafCalibration,
    calibration_to_dict,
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


def _seed_event_type(db: Session, event_type_code: str, *, is_active: bool = True) -> EventType:
    event_type = EventType(
        event_type_code=event_type_code, event_type_name=event_type_code, is_active=is_active
    )
    db.add(event_type)
    db.commit()
    return event_type


# build_general_camera_config()는 VIRTUAL_FENCE/COLLISION_RISK와 무관하게 PPE 4종 +
# FALL_DOWN의 is_event_type_enabled()도 항상 확인한다(is_event_type_enabled은 행이
# 없으면 NotFoundError를 낸다 - 실제 운영에서는 마이그레이션이 8종을 항상 미리
# 시딩해두므로 문제가 안 되지만, 테스트에서는 이 함수를 부르는 모든 테스트가 이
# 행들을 시딩해둬야 한다). 기본은 전부 비활성 - 이 파일의 테스트들은 VIRTUAL_FENCE/
# COLLISION_RISK 시나리오만 검증하므로 나머지는 꺼진 상태가 기본 전제와 맞다.
_OTHER_EVENT_TYPE_CODES = (
    "PPE_HELMET_MISSING",
    "PPE_BELT_MISSING",
    "PPE_HOOK_MISSING",
    "PPE_SHOES_MISSING",
    "FALL_DOWN",
    "DOOR_OPEN",
)


def _activate_event_type(db: Session, event_type_code: str) -> None:
    """`_seed_other_event_types`가 기본으로 비활성 시딩해둔 행을 활성으로 덮어쓴다
    (이미 시딩된 행이라 `_seed_event_type()`로 다시 넣으면 PK 충돌이 난다)."""
    db.query(EventType).filter_by(event_type_code=event_type_code).update({"is_active": True})
    db.commit()


@pytest.fixture(autouse=True)
def _seed_other_event_types(db: Session) -> None:
    for code in _OTHER_EVENT_TYPE_CODES:
        _seed_event_type(db, code, is_active=False)


def test_build_general_camera_config_rejects_thermal_camera(db: Session) -> None:
    camera = _seed_camera(db, camera_type="THERMAL")

    with pytest.raises(ValueError):
        build_general_camera_config(db, camera)


def test_includes_zone_when_virtual_fence_enabled_end_to_end(db: Session) -> None:
    camera = _seed_camera(db)
    zone = create_zone(db, camera_id=camera.camera_id, zone_name="정문", polygon_points=SQUARE)
    _seed_event_type(db, "VIRTUAL_FENCE")
    _seed_event_type(db, "COLLISION_RISK")
    create_zone_event_type(
        db, zone_id=zone.zone_id, event_type_code="VIRTUAL_FENCE", warning_margin_px=30
    )

    config = build_general_camera_config(db, camera)

    assert len(config.zones) == 1
    zone_config = config.zones[0]
    assert zone_config["zone_id"] == zone.zone_id
    assert zone_config["polygon_points"] == SQUARE
    assert zone_config["target_classes"] == list(VIRTUAL_FENCE_TARGET_CLASSES)
    assert zone_config["warning_margin_px"] == 30
    assert zone_config["screen_width"] == zone.screen_width
    assert zone_config["screen_height"] == zone.screen_height
    assert config.collision_pairs == list(COLLISION_RISK_CLASS_PAIRS)


def test_excludes_zone_when_mapping_missing(db: Session) -> None:
    """구역은 있어도 zone_event_type 매핑이 없으면 포함하지 않는다."""
    camera = _seed_camera(db)
    create_zone(db, camera_id=camera.camera_id, zone_name="정문", polygon_points=SQUARE)
    _seed_event_type(db, "VIRTUAL_FENCE")
    _seed_event_type(db, "COLLISION_RISK")

    config = build_general_camera_config(db, camera)

    assert config.zones == []


def test_excludes_zone_when_mapping_inactive(db: Session) -> None:
    camera = _seed_camera(db)
    zone = create_zone(db, camera_id=camera.camera_id, zone_name="정문", polygon_points=SQUARE)
    _seed_event_type(db, "VIRTUAL_FENCE")
    _seed_event_type(db, "COLLISION_RISK")
    create_zone_event_type(
        db, zone_id=zone.zone_id, event_type_code="VIRTUAL_FENCE", is_active=False
    )

    config = build_general_camera_config(db, camera)

    assert config.zones == []


def test_excludes_zone_when_event_type_globally_disabled(db: Session) -> None:
    camera = _seed_camera(db)
    zone = create_zone(db, camera_id=camera.camera_id, zone_name="정문", polygon_points=SQUARE)
    _seed_event_type(db, "VIRTUAL_FENCE", is_active=False)
    _seed_event_type(db, "COLLISION_RISK")
    create_zone_event_type(db, zone_id=zone.zone_id, event_type_code="VIRTUAL_FENCE")

    config = build_general_camera_config(db, camera)

    assert config.zones == []


def test_excludes_inactive_zone_even_with_active_mapping(db: Session) -> None:
    camera = _seed_camera(db)
    zone = create_zone(db, camera_id=camera.camera_id, zone_name="정문", polygon_points=SQUARE)
    _seed_event_type(db, "VIRTUAL_FENCE")
    _seed_event_type(db, "COLLISION_RISK")
    create_zone_event_type(db, zone_id=zone.zone_id, event_type_code="VIRTUAL_FENCE")
    zone.is_active = False
    db.commit()

    config = build_general_camera_config(db, camera)

    assert config.zones == []


def test_collision_pairs_empty_when_collision_risk_disabled(db: Session) -> None:
    """COLLISION_RISK는 마이그레이션이 항상 미리 시딩해두는 event_type이라(초기값
    is_active=False), 이 "비활성" 상태가 실제로 마주치는 시나리오다."""
    camera = _seed_camera(db)
    _seed_event_type(db, "COLLISION_RISK", is_active=False)

    config = build_general_camera_config(db, camera)

    assert config.collision_pairs == []


def test_fall_enabled_true_when_fall_down_active(db: Session) -> None:
    """FALL_DOWN도 COLLISION_RISK/PPE와 마찬가지로 zone이 필요 없어(requires_zone()이
    False) 전역 is_active만 확인한다. `_seed_other_event_types`가 기본으로 심어둔
    비활성 FALL_DOWN 행을 여기서만 활성으로 덮어써서 확인한다."""
    camera = _seed_camera(db)
    _seed_event_type(db, "COLLISION_RISK", is_active=False)
    _activate_event_type(db, "FALL_DOWN")

    config = build_general_camera_config(db, camera)

    assert config.fall_enabled is True


def test_fall_enabled_false_when_fall_down_inactive(db: Session) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "COLLISION_RISK", is_active=False)
    # `_seed_other_event_types`가 기본으로 FALL_DOWN을 비활성으로 심어둔다.

    config = build_general_camera_config(db, camera)

    assert config.fall_enabled is False


# --- 문 개폐 캘리브레이션 로딩 --------------------------------------------------

_DOOR_CALIBRATION = DoorCalibration(
    leaves=(
        LeafCalibration(
            marker_id=1,
            closed_center_x=150.0,
            closed_center_y=200.0,
            closed_area=6400.0,
            max_position_shift_px=15.0,
            max_area_ratio_diff=0.2,
        ),
    )
)


def _write_calibration_file(directory: Path, channel_no: int) -> None:
    path = directory / f"door_ch{channel_no}.json"
    path.write_text(json.dumps(calibration_to_dict(_DOOR_CALIBRATION)), encoding="utf-8")


def test_door_calibration_none_when_event_type_disabled(
    db: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "COLLISION_RISK", is_active=False)
    # `_seed_other_event_types`가 기본으로 DOOR_OPEN을 비활성으로 심어둔다.
    _write_calibration_file(tmp_path, camera.channel_no)
    monkeypatch.setattr(
        general_camera, "get_settings", lambda: SimpleNamespace(door_calibration_dir=str(tmp_path))
    )

    config = build_general_camera_config(db, camera)

    assert config.door_calibration is None


def test_door_calibration_none_when_dir_unset(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "COLLISION_RISK", is_active=False)
    _activate_event_type(db, "DOOR_OPEN")
    monkeypatch.setattr(
        general_camera, "get_settings", lambda: SimpleNamespace(door_calibration_dir="")
    )

    config = build_general_camera_config(db, camera)

    assert config.door_calibration is None


def test_door_calibration_none_when_file_missing(
    db: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "COLLISION_RISK", is_active=False)
    _activate_event_type(db, "DOOR_OPEN")
    monkeypatch.setattr(
        general_camera, "get_settings", lambda: SimpleNamespace(door_calibration_dir=str(tmp_path))
    )

    config = build_general_camera_config(db, camera)

    assert config.door_calibration is None


def test_door_calibration_loaded_when_event_type_enabled_and_file_present(
    db: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    camera = _seed_camera(db, channel_no=5)
    _seed_event_type(db, "COLLISION_RISK", is_active=False)
    _activate_event_type(db, "DOOR_OPEN")
    _write_calibration_file(tmp_path, channel_no=5)
    monkeypatch.setattr(
        general_camera, "get_settings", lambda: SimpleNamespace(door_calibration_dir=str(tmp_path))
    )

    config = build_general_camera_config(db, camera)

    assert config.door_calibration is not None
    assert config.door_calibration.leaves[0].marker_id == 1
    assert config.door_calibration.leaves[0].closed_center_x == pytest.approx(150.0)
