"""`app/services/threshold/settings.py`(임계값 설정, is_active 이력 보존 패턴) 동작 확인"""

from collections.abc import Generator
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import BusinessRuleViolationError, NotFoundError
from app.db.models import Camera, NvrInfo, ThresholdSetting, Zone
from app.services.threshold.settings import (
    CAMERA_MEASURABLE_MAX_TEMPERATURE,
    CAMERA_MEASURABLE_MIN_TEMPERATURE,
    create_threshold_setting,
    deactivate_threshold_setting,
    get_threshold_setting,
    list_threshold_settings,
    validate_camera_zone_consistency,
    validate_threshold_camera_range,
    validate_threshold_range,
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
        "camera_name": "설비 열화상 카메라",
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


def _seed_zone(db: Session, camera: Camera, **overrides: Any) -> Zone:
    return create_zone(
        db,
        camera_id=camera.camera_id,
        zone_name="설비 A 감시구역",
        polygon_points=SQUARE,
        **overrides,
    )


# --- validate_threshold_range: 순수 검증 로직 ---------------------------------


def test_validate_threshold_range_requires_min_or_max() -> None:
    with pytest.raises(BusinessRuleViolationError, match="최소 하나"):
        validate_threshold_range(None, None)


def test_validate_threshold_range_allows_min_only() -> None:
    validate_threshold_range(Decimal("10.00"), None)


def test_validate_threshold_range_allows_max_only() -> None:
    validate_threshold_range(None, Decimal("80.00"))


def test_validate_threshold_range_allows_min_equal_to_max() -> None:
    validate_threshold_range(Decimal("50.00"), Decimal("50.00"))


def test_validate_threshold_range_rejects_min_greater_than_max() -> None:
    with pytest.raises(BusinessRuleViolationError, match="클 수 없습니다"):
        validate_threshold_range(Decimal("90.00"), Decimal("80.00"))


# --- validate_threshold_camera_range: 카메라 측정 가능 범위(-20~150℃) ------------


def test_camera_measurable_temperature_range_is_minus_20_to_150() -> None:
    assert CAMERA_MEASURABLE_MIN_TEMPERATURE == Decimal("-20")
    assert CAMERA_MEASURABLE_MAX_TEMPERATURE == Decimal("150")


def test_validate_threshold_camera_range_allows_none() -> None:
    validate_threshold_camera_range(None, None)


def test_validate_threshold_camera_range_allows_boundary_values() -> None:
    validate_threshold_camera_range(Decimal("-20"), Decimal("150"))


@pytest.mark.parametrize("bad_value", [Decimal("-20.01"), Decimal("-100")])
def test_validate_threshold_camera_range_rejects_min_below_range(bad_value: Decimal) -> None:
    with pytest.raises(BusinessRuleViolationError, match="측정 가능 범위"):
        validate_threshold_camera_range(bad_value, None)


@pytest.mark.parametrize("bad_value", [Decimal("150.01"), Decimal("200")])
def test_validate_threshold_camera_range_rejects_max_above_range(bad_value: Decimal) -> None:
    with pytest.raises(BusinessRuleViolationError, match="측정 가능 범위"):
        validate_threshold_camera_range(None, bad_value)


# --- validate_camera_zone_consistency ------------------------------------------


def test_validate_camera_zone_consistency_allows_both_none(db: Session) -> None:
    assert validate_camera_zone_consistency(db, None, None) == (None, None)


def test_validate_camera_zone_consistency_raises_404_for_unknown_camera(db: Session) -> None:
    with pytest.raises(NotFoundError):
        validate_camera_zone_consistency(db, 999, None)


def test_validate_camera_zone_consistency_raises_404_for_unknown_zone(db: Session) -> None:
    with pytest.raises(NotFoundError):
        validate_camera_zone_consistency(db, None, 999)


def test_validate_camera_zone_consistency_allows_matching_pair(db: Session) -> None:
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera)

    result_camera, result_zone = validate_camera_zone_consistency(
        db, camera.camera_id, zone.zone_id
    )

    assert result_camera is not None and result_camera.camera_id == camera.camera_id
    assert result_zone is not None and result_zone.zone_id == zone.zone_id


def test_validate_camera_zone_consistency_rejects_mismatched_pair(db: Session) -> None:
    camera1 = _seed_camera(db)
    camera2 = _seed_camera(db, channel_no=2, camera_name="다른 카메라")
    zone = _seed_zone(db, camera1)

    with pytest.raises(BusinessRuleViolationError, match="일치하지 않습니다"):
        validate_camera_zone_consistency(db, camera2.camera_id, zone.zone_id)


# --- create_threshold_setting: 등록 ---------------------------------------------


def test_create_threshold_setting_with_camera_only(db: Session) -> None:
    camera = _seed_camera(db)

    threshold = create_threshold_setting(
        db,
        camera_id=camera.camera_id,
        zone_id=None,
        min_threshold_value=None,
        max_threshold_value=Decimal("80.00"),
        unit="℃",
    )

    assert threshold.camera_id == camera.camera_id
    assert threshold.zone_id is None
    assert threshold.max_threshold_value == Decimal("80.00")
    assert threshold.unit == "℃"
    assert threshold.is_active is True


def test_create_threshold_setting_with_matching_camera_and_zone(db: Session) -> None:
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera)

    threshold = create_threshold_setting(
        db,
        camera_id=camera.camera_id,
        zone_id=zone.zone_id,
        min_threshold_value=Decimal("10.00"),
        max_threshold_value=Decimal("80.00"),
        unit="℃",
    )

    assert threshold.camera_id == camera.camera_id
    assert threshold.zone_id == zone.zone_id


def test_create_threshold_setting_raises_404_for_unknown_camera(db: Session) -> None:
    with pytest.raises(NotFoundError):
        create_threshold_setting(
            db,
            camera_id=999,
            zone_id=None,
            min_threshold_value=None,
            max_threshold_value=Decimal("80.00"),
            unit="℃",
        )


def test_create_threshold_setting_raises_422_for_mismatched_camera_zone(db: Session) -> None:
    camera1 = _seed_camera(db)
    camera2 = _seed_camera(db, channel_no=2, camera_name="다른 카메라")
    zone = _seed_zone(db, camera1)

    with pytest.raises(BusinessRuleViolationError, match="일치하지 않습니다"):
        create_threshold_setting(
            db,
            camera_id=camera2.camera_id,
            zone_id=zone.zone_id,
            min_threshold_value=None,
            max_threshold_value=Decimal("80.00"),
            unit="℃",
        )


def test_create_threshold_setting_raises_422_when_both_min_max_missing(db: Session) -> None:
    camera = _seed_camera(db)

    with pytest.raises(BusinessRuleViolationError, match="최소 하나"):
        create_threshold_setting(
            db,
            camera_id=camera.camera_id,
            zone_id=None,
            min_threshold_value=None,
            max_threshold_value=None,
            unit="℃",
        )


def test_create_threshold_setting_raises_422_when_min_greater_than_max(db: Session) -> None:
    camera = _seed_camera(db)

    with pytest.raises(BusinessRuleViolationError, match="클 수 없습니다"):
        create_threshold_setting(
            db,
            camera_id=camera.camera_id,
            zone_id=None,
            min_threshold_value=Decimal("90.00"),
            max_threshold_value=Decimal("80.00"),
            unit="℃",
        )


def test_create_threshold_setting_raises_422_when_max_above_camera_range(db: Session) -> None:
    camera = _seed_camera(db)

    with pytest.raises(BusinessRuleViolationError, match="측정 가능 범위"):
        create_threshold_setting(
            db,
            camera_id=camera.camera_id,
            zone_id=None,
            min_threshold_value=None,
            max_threshold_value=Decimal("151"),
            unit="℃",
        )


def test_create_threshold_setting_raises_422_when_min_below_camera_range(db: Session) -> None:
    camera = _seed_camera(db)

    with pytest.raises(BusinessRuleViolationError, match="측정 가능 범위"):
        create_threshold_setting(
            db,
            camera_id=camera.camera_id,
            zone_id=None,
            min_threshold_value=Decimal("-21"),
            max_threshold_value=None,
            unit="℃",
        )


def test_create_threshold_setting_allows_camera_range_boundary_values(db: Session) -> None:
    camera = _seed_camera(db)

    threshold = create_threshold_setting(
        db,
        camera_id=camera.camera_id,
        zone_id=None,
        min_threshold_value=Decimal("-20"),
        max_threshold_value=Decimal("150"),
        unit="℃",
    )

    assert threshold.min_threshold_value == Decimal("-20")
    assert threshold.max_threshold_value == Decimal("150")


def test_db_check_constraint_also_rejects_out_of_range_value(db: Session) -> None:
    """서비스 검증을 우회해도 DB의 chk_threshold_setting_max_within_camera_range가 막는지 확인."""
    camera = _seed_camera(db)
    db.add(
        ThresholdSetting(
            camera_id=camera.camera_id,
            max_threshold_value=Decimal("200"),
            unit="℃",
        )
    )

    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


# --- create_threshold_setting: 이력 보존(대체) 패턴 -----------------------------


def test_create_threshold_setting_deactivates_previous_active_same_scope(db: Session) -> None:
    camera = _seed_camera(db)

    first = create_threshold_setting(
        db,
        camera_id=camera.camera_id,
        zone_id=None,
        min_threshold_value=None,
        max_threshold_value=Decimal("70.00"),
        unit="℃",
    )
    second = create_threshold_setting(
        db,
        camera_id=camera.camera_id,
        zone_id=None,
        min_threshold_value=None,
        max_threshold_value=Decimal("80.00"),
        unit="℃",
    )

    db.refresh(first)
    assert first.is_active is False
    assert second.is_active is True
    assert second.max_threshold_value == Decimal("80.00")


def test_create_threshold_setting_does_not_affect_different_scope(db: Session) -> None:
    camera1 = _seed_camera(db)
    camera2 = _seed_camera(db, channel_no=2, camera_name="다른 카메라")

    unrelated = create_threshold_setting(
        db,
        camera_id=camera1.camera_id,
        zone_id=None,
        min_threshold_value=None,
        max_threshold_value=Decimal("70.00"),
        unit="℃",
    )
    create_threshold_setting(
        db,
        camera_id=camera2.camera_id,
        zone_id=None,
        min_threshold_value=None,
        max_threshold_value=Decimal("80.00"),
        unit="℃",
    )

    db.refresh(unrelated)
    assert unrelated.is_active is True


def test_create_threshold_setting_scope_distinguishes_camera_only_from_camera_and_zone(
    db: Session,
) -> None:
    """camera_id만 있는 설정과 (camera_id, zone_id)가 함께 있는 설정은 다른 적용 범위다."""
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera)

    camera_wide = create_threshold_setting(
        db,
        camera_id=camera.camera_id,
        zone_id=None,
        min_threshold_value=None,
        max_threshold_value=Decimal("70.00"),
        unit="℃",
    )
    create_threshold_setting(
        db,
        camera_id=camera.camera_id,
        zone_id=zone.zone_id,
        min_threshold_value=None,
        max_threshold_value=Decimal("60.00"),
        unit="℃",
    )

    db.refresh(camera_wide)
    assert camera_wide.is_active is True


def test_create_threshold_setting_with_is_active_false_does_not_supersede(db: Session) -> None:
    camera = _seed_camera(db)
    active = create_threshold_setting(
        db,
        camera_id=camera.camera_id,
        zone_id=None,
        min_threshold_value=None,
        max_threshold_value=Decimal("70.00"),
        unit="℃",
    )

    create_threshold_setting(
        db,
        camera_id=camera.camera_id,
        zone_id=None,
        min_threshold_value=None,
        max_threshold_value=Decimal("120.00"),
        unit="℃",
        is_active=False,
    )

    db.refresh(active)
    assert active.is_active is True


# --- 조회 ----------------------------------------------------------------------


def test_get_threshold_setting_raises_404_for_unknown_id(db: Session) -> None:
    with pytest.raises(NotFoundError):
        get_threshold_setting(db, 999)


def test_list_threshold_settings_filters(db: Session) -> None:
    camera1 = _seed_camera(db)
    camera2 = _seed_camera(db, channel_no=2, camera_name="다른 카메라")
    zone = _seed_zone(db, camera1)
    create_threshold_setting(
        db,
        camera_id=camera1.camera_id,
        zone_id=None,
        min_threshold_value=None,
        max_threshold_value=Decimal("70.00"),
        unit="℃",
    )
    create_threshold_setting(
        db,
        camera_id=camera1.camera_id,
        zone_id=zone.zone_id,
        min_threshold_value=None,
        max_threshold_value=Decimal("60.00"),
        unit="℃",
    )
    create_threshold_setting(
        db,
        camera_id=camera2.camera_id,
        zone_id=None,
        min_threshold_value=None,
        max_threshold_value=Decimal("80.00"),
        unit="℃",
    )

    by_camera = list_threshold_settings(db, camera_id=camera1.camera_id)
    assert len(by_camera) == 2

    by_zone = list_threshold_settings(db, zone_id=zone.zone_id)
    assert len(by_zone) == 1
    assert by_zone[0].zone_id == zone.zone_id

    all_active = list_threshold_settings(db, is_active=True)
    assert len(all_active) == 3


def test_list_threshold_settings_orders_latest_first(db: Session) -> None:
    camera = _seed_camera(db)
    first = create_threshold_setting(
        db,
        camera_id=camera.camera_id,
        zone_id=None,
        min_threshold_value=None,
        max_threshold_value=Decimal("70.00"),
        unit="℃",
    )
    second = create_threshold_setting(
        db,
        camera_id=camera.camera_id,
        zone_id=None,
        min_threshold_value=None,
        max_threshold_value=Decimal("80.00"),
        unit="℃",
    )

    results = list_threshold_settings(db, camera_id=camera.camera_id)

    assert [t.threshold_id for t in results] == [second.threshold_id, first.threshold_id]


# --- deactivate_threshold_setting ------------------------------------------------


def test_deactivate_threshold_setting_turns_off_without_new_row(db: Session) -> None:
    camera = _seed_camera(db)
    threshold = create_threshold_setting(
        db,
        camera_id=camera.camera_id,
        zone_id=None,
        min_threshold_value=None,
        max_threshold_value=Decimal("70.00"),
        unit="℃",
    )

    deactivated = deactivate_threshold_setting(db, threshold.threshold_id)

    assert deactivated.is_active is False
    assert deactivated.max_threshold_value == Decimal("70.00")
    assert len(list_threshold_settings(db, camera_id=camera.camera_id)) == 1


def test_deactivate_threshold_setting_is_idempotent(db: Session) -> None:
    camera = _seed_camera(db)
    threshold = create_threshold_setting(
        db,
        camera_id=camera.camera_id,
        zone_id=None,
        min_threshold_value=None,
        max_threshold_value=Decimal("70.00"),
        unit="℃",
    )

    deactivate_threshold_setting(db, threshold.threshold_id)
    twice = deactivate_threshold_setting(db, threshold.threshold_id)

    assert twice.is_active is False


def test_deactivate_threshold_setting_raises_404_for_unknown_id(db: Session) -> None:
    with pytest.raises(NotFoundError):
        deactivate_threshold_setting(db, 999)
