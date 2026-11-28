"""`app/api/zones.py`(구역 CRUD API, zone_event_type 매핑 API) 동작 확인"""

from collections.abc import Generator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Camera, EventType, NvrInfo, Zone, ZoneEventType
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


@pytest.fixture
def zones_client(db_session: Session) -> Generator[TestClient, None, None]:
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
        "camera_name": "정문 게이트 카메라",
        "camera_type": "GENERAL",
        "screen_width": 1920,
        "screen_height": 1080,
    }
    base.update(overrides)
    camera = Camera(**base)
    db_session.add(camera)
    db_session.commit()
    db_session.refresh(camera)
    return camera


def _seed_event_types(db_session: Session) -> None:
    db_session.add_all(
        [
            EventType(event_type_code="VIRTUAL_FENCE", event_type_name="가상펜스 침입"),
            EventType(event_type_code="HIGH_TEMP", event_type_name="이상고온"),
        ]
    )
    db_session.commit()


def _zone_payload(camera_id: int, **overrides: Any) -> dict:
    base: dict[str, Any] = {
        "camera_id": camera_id,
        "zone_name": "위험구역",
        "polygon_points": SQUARE,
    }
    base.update(overrides)
    return base


# --- 구역(zone) CRUD ----------------------------------------------------------


def test_create_zone_returns_201(zones_client: TestClient, db_session: Session) -> None:
    camera = _seed_camera(db_session)

    response = zones_client.post("/api/zones", json=_zone_payload(camera.camera_id))

    assert response.status_code == 201
    body = response.json()
    assert body["zone_name"] == "위험구역"
    assert body["polygon_points"] == SQUARE
    assert (body["screen_width"], body["screen_height"]) == (1920, 1080)
    assert body["is_active"] is True


def test_create_zone_returns_404_for_unknown_camera(zones_client: TestClient) -> None:
    response = zones_client.post("/api/zones", json=_zone_payload(camera_id=999))

    assert response.status_code == 404
    assert response.json()["error_code"] == "NOT_FOUND"


def test_create_zone_returns_422_for_invalid_polygon(
    zones_client: TestClient, db_session: Session
) -> None:
    """자기교차하는 폴리곤은 서비스 계층의 `validate_polygon()`이 422로 거부한다."""
    camera = _seed_camera(db_session)
    bowtie = [{"x": 0, "y": 0}, {"x": 100, "y": 100}, {"x": 100, "y": 0}, {"x": 0, "y": 100}]

    response = zones_client.post(
        "/api/zones", json=_zone_payload(camera.camera_id, polygon_points=bowtie)
    )

    assert response.status_code == 422
    assert response.json()["error_code"] == "BUSINESS_RULE_VIOLATION"


def test_create_zone_returns_422_for_fewer_than_three_points(zones_client: TestClient) -> None:
    """`ZoneCreate.polygon_points`의 `min_length=3`이 요청 단계에서 먼저 걸러낸다."""
    response = zones_client.post(
        "/api/zones",
        json={
            "camera_id": 1,
            "zone_name": "구역",
            "polygon_points": [{"x": 0, "y": 0}, {"x": 10, "y": 10}],
        },
    )

    assert response.status_code == 422


def test_list_zones_filters_by_camera_id(zones_client: TestClient, db_session: Session) -> None:
    camera1 = _seed_camera(db_session)
    camera2 = _seed_camera(db_session, channel_no=2, camera_name="후문 카메라")
    zones_client.post("/api/zones", json=_zone_payload(camera1.camera_id, zone_name="A"))
    zones_client.post("/api/zones", json=_zone_payload(camera2.camera_id, zone_name="B"))

    response = zones_client.get("/api/zones", params={"camera_id": camera1.camera_id})

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["zone_name"] == "A"


def test_get_zone_returns_404_for_unknown_id(zones_client: TestClient) -> None:
    response = zones_client.get("/api/zones/999")

    assert response.status_code == 404


def test_update_zone_only_changes_provided_fields(
    zones_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)
    created = zones_client.post("/api/zones", json=_zone_payload(camera.camera_id)).json()

    response = zones_client.patch(
        f"/api/zones/{created['zone_id']}", json={"zone_name": "위험구역(교체)"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["zone_name"] == "위험구역(교체)"
    assert body["polygon_points"] == SQUARE


def test_update_zone_returns_404_for_unknown_id(zones_client: TestClient) -> None:
    response = zones_client.patch("/api/zones/999", json={"zone_name": "x"})

    assert response.status_code == 404


def test_delete_zone_removes_row(zones_client: TestClient, db_session: Session) -> None:
    camera = _seed_camera(db_session)
    created = zones_client.post("/api/zones", json=_zone_payload(camera.camera_id)).json()

    response = zones_client.delete(f"/api/zones/{created['zone_id']}")

    assert response.status_code == 204
    assert zones_client.get(f"/api/zones/{created['zone_id']}").status_code == 404


def test_delete_zone_returns_404_for_unknown_id(zones_client: TestClient) -> None:
    response = zones_client.delete("/api/zones/999")

    assert response.status_code == 404


# --- 구역-감지기능 매핑(zone_event_type) --------------------------------------


def test_create_zone_event_type_returns_201_with_margin(
    zones_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)
    _seed_event_types(db_session)
    zone = zones_client.post("/api/zones", json=_zone_payload(camera.camera_id)).json()

    response = zones_client.post(
        f"/api/zones/{zone['zone_id']}/event-types",
        json={"event_type_code": "VIRTUAL_FENCE", "warning_margin_px": 50},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["event_type_code"] == "VIRTUAL_FENCE"
    assert body["warning_margin_px"] == 50
    assert body["is_active"] is True


def test_create_zone_event_type_returns_422_when_margin_on_non_virtual_fence(
    zones_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)
    _seed_event_types(db_session)
    zone = zones_client.post("/api/zones", json=_zone_payload(camera.camera_id)).json()

    response = zones_client.post(
        f"/api/zones/{zone['zone_id']}/event-types",
        json={"event_type_code": "HIGH_TEMP", "warning_margin_px": 30},
    )

    assert response.status_code == 422
    assert response.json()["error_code"] == "BUSINESS_RULE_VIOLATION"


def test_create_zone_event_type_returns_404_for_unknown_zone(zones_client: TestClient) -> None:
    response = zones_client.post(
        "/api/zones/999/event-types", json={"event_type_code": "VIRTUAL_FENCE"}
    )

    assert response.status_code == 404


def test_create_zone_event_type_returns_409_on_duplicate(
    zones_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)
    _seed_event_types(db_session)
    zone = zones_client.post("/api/zones", json=_zone_payload(camera.camera_id)).json()
    zones_client.post(
        f"/api/zones/{zone['zone_id']}/event-types", json={"event_type_code": "VIRTUAL_FENCE"}
    )

    response = zones_client.post(
        f"/api/zones/{zone['zone_id']}/event-types", json={"event_type_code": "VIRTUAL_FENCE"}
    )

    assert response.status_code == 409


def test_list_zone_event_types_returns_404_for_unknown_zone(zones_client: TestClient) -> None:
    response = zones_client.get("/api/zones/999/event-types")

    assert response.status_code == 404


def test_list_zone_event_types_filters_by_active(
    zones_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)
    _seed_event_types(db_session)
    zone = zones_client.post("/api/zones", json=_zone_payload(camera.camera_id)).json()
    zones_client.post(
        f"/api/zones/{zone['zone_id']}/event-types", json={"event_type_code": "VIRTUAL_FENCE"}
    )
    zones_client.post(
        f"/api/zones/{zone['zone_id']}/event-types",
        json={"event_type_code": "HIGH_TEMP", "is_active": False},
    )

    response = zones_client.get(
        f"/api/zones/{zone['zone_id']}/event-types", params={"is_active": True}
    )

    assert response.status_code == 200
    body = response.json()
    assert [m["event_type_code"] for m in body] == ["VIRTUAL_FENCE"]


def test_get_zone_event_type_returns_404_for_unknown_mapping(
    zones_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)
    zone = zones_client.post("/api/zones", json=_zone_payload(camera.camera_id)).json()

    response = zones_client.get(f"/api/zones/{zone['zone_id']}/event-types/VIRTUAL_FENCE")

    assert response.status_code == 404


def test_update_zone_event_type_changes_margin(
    zones_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)
    _seed_event_types(db_session)
    zone = zones_client.post("/api/zones", json=_zone_payload(camera.camera_id)).json()
    zones_client.post(
        f"/api/zones/{zone['zone_id']}/event-types",
        json={"event_type_code": "VIRTUAL_FENCE", "warning_margin_px": 30},
    )

    response = zones_client.patch(
        f"/api/zones/{zone['zone_id']}/event-types/VIRTUAL_FENCE",
        json={"warning_margin_px": 80},
    )

    assert response.status_code == 200
    assert response.json()["warning_margin_px"] == 80


def test_update_zone_event_type_can_clear_margin_with_explicit_null(
    zones_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)
    _seed_event_types(db_session)
    zone = zones_client.post("/api/zones", json=_zone_payload(camera.camera_id)).json()
    zones_client.post(
        f"/api/zones/{zone['zone_id']}/event-types",
        json={"event_type_code": "VIRTUAL_FENCE", "warning_margin_px": 30},
    )

    response = zones_client.patch(
        f"/api/zones/{zone['zone_id']}/event-types/VIRTUAL_FENCE",
        json={"warning_margin_px": None},
    )

    assert response.status_code == 200
    assert response.json()["warning_margin_px"] is None


def test_update_zone_event_type_omitting_margin_field_leaves_it_unchanged(
    zones_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)
    _seed_event_types(db_session)
    zone = zones_client.post("/api/zones", json=_zone_payload(camera.camera_id)).json()
    zones_client.post(
        f"/api/zones/{zone['zone_id']}/event-types",
        json={"event_type_code": "VIRTUAL_FENCE", "warning_margin_px": 30},
    )

    response = zones_client.patch(
        f"/api/zones/{zone['zone_id']}/event-types/VIRTUAL_FENCE",
        json={"is_active": False},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["warning_margin_px"] == 30
    assert body["is_active"] is False


def test_update_zone_event_type_returns_404_for_unknown_mapping(
    zones_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)
    zone = zones_client.post("/api/zones", json=_zone_payload(camera.camera_id)).json()

    response = zones_client.patch(
        f"/api/zones/{zone['zone_id']}/event-types/VIRTUAL_FENCE", json={"is_active": False}
    )

    assert response.status_code == 404


def test_delete_zone_event_type_removes_row(zones_client: TestClient, db_session: Session) -> None:
    camera = _seed_camera(db_session)
    _seed_event_types(db_session)
    zone = zones_client.post("/api/zones", json=_zone_payload(camera.camera_id)).json()
    zones_client.post(
        f"/api/zones/{zone['zone_id']}/event-types", json={"event_type_code": "VIRTUAL_FENCE"}
    )

    response = zones_client.delete(f"/api/zones/{zone['zone_id']}/event-types/VIRTUAL_FENCE")

    assert response.status_code == 204
    assert (
        zones_client.get(f"/api/zones/{zone['zone_id']}/event-types/VIRTUAL_FENCE").status_code
        == 404
    )


def test_delete_zone_event_type_returns_404_for_unknown_mapping(
    zones_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)
    zone = zones_client.post("/api/zones", json=_zone_payload(camera.camera_id)).json()

    response = zones_client.delete(f"/api/zones/{zone['zone_id']}/event-types/VIRTUAL_FENCE")

    assert response.status_code == 404
