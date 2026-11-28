"""`app/api/cameras.py`(카메라 등록·NVR 채널 매핑 API) 동작 확인"""

import itertools
from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import Camera, NvrInfo
from app.db.session import get_db
from app.main import app


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    with engine.connect() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
    NvrInfo.__table__.create(bind=engine)
    Camera.__table__.create(bind=engine)

    nvr_id_counter = itertools.count(1)
    camera_id_counter = itertools.count(1)

    def _assign_nvr_pk(mapper: object, connection: object, target: NvrInfo) -> None:
        if target.nvr_id is None:
            target.nvr_id = next(nvr_id_counter)

    def _assign_camera_pk(mapper: object, connection: object, target: Camera) -> None:
        if target.camera_id is None:
            target.camera_id = next(camera_id_counter)

    event.listen(NvrInfo, "before_insert", _assign_nvr_pk)
    event.listen(Camera, "before_insert", _assign_camera_pk)

    TestingSession = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()
        event.remove(NvrInfo, "before_insert", _assign_nvr_pk)
        event.remove(Camera, "before_insert", _assign_camera_pk)
        engine.dispose()


@pytest.fixture
def cameras_client(db_session: Session) -> Generator[TestClient, None, None]:
    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _seed_nvr(db_session: Session, **overrides: object) -> NvrInfo:
    base = {
        "nvr_name": "엠스톤 DVR 1호기",
        "ip_address": "192.168.0.10",
        "port": 8080,
        "account_id": "onbranding",
        "account_password": "encrypted-or-not-irrelevant-here",
        "api_base_url": "http://192.168.0.10:8080",
    }
    base.update(overrides)
    nvr = NvrInfo(**base)
    db_session.add(nvr)
    db_session.commit()
    db_session.refresh(nvr)
    return nvr


def _payload(nvr_id: int, **overrides: object) -> dict:
    base = {
        "nvr_id": nvr_id,
        "channel_no": 1,
        "camera_name": "정문 게이트 카메라",
        "camera_type": "GENERAL",
        "install_location": "정문",
        "screen_width": 1920,
        "screen_height": 1080,
    }
    base.update(overrides)
    return base


# --- 생성 -----------------------------------------------------------------


def test_create_camera_returns_201(cameras_client: TestClient, db_session: Session) -> None:
    nvr = _seed_nvr(db_session)

    response = cameras_client.post("/api/cameras", json=_payload(nvr.nvr_id))

    assert response.status_code == 201
    body = response.json()
    assert body["camera_name"] == "정문 게이트 카메라"
    assert body["camera_type"] == "GENERAL"
    assert body["is_active"] is True


def test_create_camera_returns_404_when_nvr_does_not_exist(cameras_client: TestClient) -> None:
    response = cameras_client.post("/api/cameras", json=_payload(nvr_id=999))

    assert response.status_code == 404
    assert response.json()["error_code"] == "NOT_FOUND"


def test_create_camera_returns_409_on_duplicate_channel(
    cameras_client: TestClient, db_session: Session
) -> None:
    nvr = _seed_nvr(db_session)
    cameras_client.post("/api/cameras", json=_payload(nvr.nvr_id, channel_no=1))

    response = cameras_client.post("/api/cameras", json=_payload(nvr.nvr_id, channel_no=1))

    assert response.status_code == 409
    assert response.json()["error_code"] == "CONFLICT"


def test_create_camera_returns_422_for_invalid_camera_type(
    cameras_client: TestClient, db_session: Session
) -> None:
    nvr = _seed_nvr(db_session)

    response = cameras_client.post(
        "/api/cameras", json=_payload(nvr.nvr_id, camera_type="INFRARED")
    )

    assert response.status_code == 422


# --- 조회 -----------------------------------------------------------------


def test_list_cameras_filters_by_nvr_id(cameras_client: TestClient, db_session: Session) -> None:
    nvr1 = _seed_nvr(db_session, nvr_name="NVR-1")
    nvr2 = _seed_nvr(db_session, nvr_name="NVR-2", ip_address="192.168.0.11")
    cameras_client.post("/api/cameras", json=_payload(nvr1.nvr_id, channel_no=1))
    cameras_client.post("/api/cameras", json=_payload(nvr2.nvr_id, channel_no=1))

    response = cameras_client.get("/api/cameras", params={"nvr_id": nvr1.nvr_id})

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["nvr_id"] == nvr1.nvr_id


def test_get_camera_returns_404_for_unknown_id(cameras_client: TestClient) -> None:
    response = cameras_client.get("/api/cameras/999")

    assert response.status_code == 404


# --- 수정 -----------------------------------------------------------------


def test_update_camera_only_changes_provided_fields(
    cameras_client: TestClient, db_session: Session
) -> None:
    nvr = _seed_nvr(db_session)
    created = cameras_client.post("/api/cameras", json=_payload(nvr.nvr_id)).json()

    response = cameras_client.patch(
        f"/api/cameras/{created['camera_id']}", json={"camera_name": "정문 게이트 카메라(교체)"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["camera_name"] == "정문 게이트 카메라(교체)"
    assert body["camera_type"] == created["camera_type"]
    assert body["channel_no"] == created["channel_no"]


def test_update_camera_camera_type_is_persisted(
    cameras_client: TestClient, db_session: Session
) -> None:
    nvr = _seed_nvr(db_session)
    created = cameras_client.post(
        "/api/cameras", json=_payload(nvr.nvr_id, camera_type="GENERAL")
    ).json()

    response = cameras_client.patch(
        f"/api/cameras/{created['camera_id']}", json={"camera_type": "THERMAL"}
    )

    assert response.status_code == 200
    assert response.json()["camera_type"] == "THERMAL"


def test_update_camera_returns_404_when_new_nvr_id_does_not_exist(
    cameras_client: TestClient, db_session: Session
) -> None:
    nvr = _seed_nvr(db_session)
    created = cameras_client.post("/api/cameras", json=_payload(nvr.nvr_id)).json()

    response = cameras_client.patch(f"/api/cameras/{created['camera_id']}", json={"nvr_id": 999})

    assert response.status_code == 404


def test_update_camera_returns_409_when_new_channel_conflicts(
    cameras_client: TestClient, db_session: Session
) -> None:
    nvr = _seed_nvr(db_session)
    cameras_client.post("/api/cameras", json=_payload(nvr.nvr_id, channel_no=1))
    camera2 = cameras_client.post("/api/cameras", json=_payload(nvr.nvr_id, channel_no=2)).json()

    response = cameras_client.patch(f"/api/cameras/{camera2['camera_id']}", json={"channel_no": 1})

    assert response.status_code == 409


def test_update_camera_returns_404_for_unknown_id(cameras_client: TestClient) -> None:
    response = cameras_client.patch("/api/cameras/999", json={"camera_name": "x"})

    assert response.status_code == 404


# --- 삭제 -----------------------------------------------------------------


def test_delete_camera_removes_row(cameras_client: TestClient, db_session: Session) -> None:
    nvr = _seed_nvr(db_session)
    created = cameras_client.post("/api/cameras", json=_payload(nvr.nvr_id)).json()

    response = cameras_client.delete(f"/api/cameras/{created['camera_id']}")

    assert response.status_code == 204
    assert cameras_client.get(f"/api/cameras/{created['camera_id']}").status_code == 404


def test_delete_camera_returns_404_for_unknown_id(cameras_client: TestClient) -> None:
    response = cameras_client.delete("/api/cameras/999")

    assert response.status_code == 404
