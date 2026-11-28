"""`app/api/thresholds.py`(임계값 설정 API) 동작 확인"""

from collections.abc import Generator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Camera, NvrInfo, ThresholdSetting, Zone
from app.db.session import get_db
from app.main import app
from tests.conftest import autoincrement_pk, create_sqlite_engine

SQUARE = [{"x": 0, "y": 0}, {"x": 100, "y": 0}, {"x": 100, "y": 100}, {"x": 0, "y": 100}]


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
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


@pytest.fixture
def thresholds_client(db_session: Session) -> Generator[TestClient, None, None]:
    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _seed_camera(db_session: Session, **overrides: Any) -> Camera:
    nvr = NvrInfo(
        nvr_name="엠스톤 NVR 1호기",
        ip_address="192.168.0.10",
        port=8080,
        account_id="onbranding",
        account_password="encrypted",
        api_base_url="http://192.168.0.10:8080",
    )
    db_session.add(nvr)
    db_session.flush()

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
    db_session.add(camera)
    db_session.commit()
    db_session.refresh(camera)
    return camera


def _seed_zone(db_session: Session, camera_id: int, **overrides: Any) -> Zone:
    base: dict[str, Any] = {
        "camera_id": camera_id,
        "zone_name": "설비 A 감시구역",
        "polygon_points": SQUARE,
        "screen_width": 640,
        "screen_height": 480,
        "is_active": True,
    }
    base.update(overrides)
    zone = Zone(**base)
    db_session.add(zone)
    db_session.commit()
    db_session.refresh(zone)
    return zone


def _threshold_payload(**overrides: Any) -> dict:
    base: dict[str, Any] = {"max_threshold_value": "80.00", "unit": "℃"}
    base.update(overrides)
    return base


# --- 등록 ----------------------------------------------------------------------


def test_create_threshold_setting_returns_201(
    thresholds_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)

    response = thresholds_client.post(
        "/api/thresholds", json=_threshold_payload(camera_id=camera.camera_id)
    )

    assert response.status_code == 201
    body = response.json()
    assert body["camera_id"] == camera.camera_id
    assert body["zone_id"] is None
    assert body["max_threshold_value"] == "80.00"
    assert body["unit"] == "℃"
    assert body["is_active"] is True


def test_create_threshold_setting_returns_404_for_unknown_camera(
    thresholds_client: TestClient,
) -> None:
    response = thresholds_client.post("/api/thresholds", json=_threshold_payload(camera_id=999))

    assert response.status_code == 404
    assert response.json()["error_code"] == "NOT_FOUND"


def test_create_threshold_setting_returns_422_for_mismatched_camera_zone(
    thresholds_client: TestClient, db_session: Session
) -> None:
    camera1 = _seed_camera(db_session)
    camera2 = _seed_camera(db_session, channel_no=2, camera_name="다른 카메라")
    zone = _seed_zone(db_session, camera1.camera_id)

    response = thresholds_client.post(
        "/api/thresholds",
        json=_threshold_payload(camera_id=camera2.camera_id, zone_id=zone.zone_id),
    )

    assert response.status_code == 422
    assert response.json()["error_code"] == "BUSINESS_RULE_VIOLATION"


def test_create_threshold_setting_returns_422_when_min_and_max_missing(
    thresholds_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)

    response = thresholds_client.post(
        "/api/thresholds",
        json={"camera_id": camera.camera_id, "unit": "℃"},
    )

    assert response.status_code == 422
    assert response.json()["error_code"] == "BUSINESS_RULE_VIOLATION"


def test_create_threshold_setting_returns_422_when_min_greater_than_max(
    thresholds_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)

    response = thresholds_client.post(
        "/api/thresholds",
        json=_threshold_payload(
            camera_id=camera.camera_id,
            min_threshold_value="90.00",
            max_threshold_value="80.00",
        ),
    )

    assert response.status_code == 422
    assert response.json()["error_code"] == "BUSINESS_RULE_VIOLATION"


def test_create_threshold_setting_returns_422_when_above_camera_measurable_range(
    thresholds_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)

    response = thresholds_client.post(
        "/api/thresholds",
        json=_threshold_payload(camera_id=camera.camera_id, max_threshold_value="151"),
    )

    assert response.status_code == 422
    assert response.json()["error_code"] == "BUSINESS_RULE_VIOLATION"


def test_create_threshold_setting_returns_422_when_below_camera_measurable_range(
    thresholds_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)

    response = thresholds_client.post(
        "/api/thresholds",
        json=_threshold_payload(
            camera_id=camera.camera_id, min_threshold_value="-21", max_threshold_value=None
        ),
    )

    assert response.status_code == 422
    assert response.json()["error_code"] == "BUSINESS_RULE_VIOLATION"


def test_create_threshold_setting_allows_camera_range_boundary_values(
    thresholds_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)

    response = thresholds_client.post(
        "/api/thresholds",
        json=_threshold_payload(
            camera_id=camera.camera_id, min_threshold_value="-20", max_threshold_value="150"
        ),
    )

    assert response.status_code == 201
    body = response.json()
    assert body["min_threshold_value"] == "-20.00"
    assert body["max_threshold_value"] == "150.00"


def test_create_threshold_setting_supersedes_previous_active_same_scope(
    thresholds_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)
    first = thresholds_client.post(
        "/api/thresholds", json=_threshold_payload(camera_id=camera.camera_id)
    ).json()

    second = thresholds_client.post(
        "/api/thresholds",
        json=_threshold_payload(camera_id=camera.camera_id, max_threshold_value="90.00"),
    ).json()

    assert second["is_active"] is True
    previous = thresholds_client.get(f"/api/thresholds/{first['threshold_id']}").json()
    assert previous["is_active"] is False


# --- 조회 ----------------------------------------------------------------------


def test_get_threshold_setting_returns_404_for_unknown_id(thresholds_client: TestClient) -> None:
    response = thresholds_client.get("/api/thresholds/999")

    assert response.status_code == 404


def test_list_threshold_settings_filters_by_camera_id(
    thresholds_client: TestClient, db_session: Session
) -> None:
    camera1 = _seed_camera(db_session)
    camera2 = _seed_camera(db_session, channel_no=2, camera_name="다른 카메라")
    thresholds_client.post("/api/thresholds", json=_threshold_payload(camera_id=camera1.camera_id))
    thresholds_client.post("/api/thresholds", json=_threshold_payload(camera_id=camera2.camera_id))

    response = thresholds_client.get("/api/thresholds", params={"camera_id": camera1.camera_id})

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["camera_id"] == camera1.camera_id


def test_list_threshold_settings_filters_by_is_active(
    thresholds_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)
    thresholds_client.post("/api/thresholds", json=_threshold_payload(camera_id=camera.camera_id))
    thresholds_client.post(
        "/api/thresholds",
        json=_threshold_payload(camera_id=camera.camera_id, max_threshold_value="90.00"),
    )

    active_only = thresholds_client.get(
        "/api/thresholds", params={"camera_id": camera.camera_id, "is_active": True}
    ).json()

    assert len(active_only) == 1
    assert active_only[0]["max_threshold_value"] == "90.00"


# --- 비활성화 --------------------------------------------------------------------


def test_deactivate_threshold_setting_returns_200_and_turns_off(
    thresholds_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)
    created = thresholds_client.post(
        "/api/thresholds", json=_threshold_payload(camera_id=camera.camera_id)
    ).json()

    response = thresholds_client.post(f"/api/thresholds/{created['threshold_id']}/deactivate")

    assert response.status_code == 200
    body = response.json()
    assert body["is_active"] is False
    assert body["max_threshold_value"] == "80.00"


def test_deactivate_threshold_setting_returns_404_for_unknown_id(
    thresholds_client: TestClient,
) -> None:
    response = thresholds_client.post("/api/thresholds/999/deactivate")

    assert response.status_code == 404
