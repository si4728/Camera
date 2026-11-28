"""`app/api/nvr.py`(NVR 접속정보 등록 API) 동작 확인"""

import itertools
from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.core.security as security_module
from app.core.security import decrypt_secret
from app.db.models import Camera, NvrInfo
from app.db.session import get_db
from app.main import app


@pytest.fixture(autouse=True)
def _configure_encryption_key(monkeypatch: pytest.MonkeyPatch) -> Generator[None, None, None]:
    """`app.core.security`가 유효한 Fernet 키를 쓰도록 설정(.env 유무와 무관하게 테스트)."""
    from cryptography.fernet import Fernet

    class _FakeSettings:
        credential_encryption_key = Fernet.generate_key().decode()

    monkeypatch.setattr(security_module, "get_settings", lambda: _FakeSettings())
    security_module._get_fernet.cache_clear()
    yield
    security_module._get_fernet.cache_clear()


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

    def _assign_nvr_pk(mapper: object, connection: object, target: NvrInfo) -> None:
        if target.nvr_id is None:
            target.nvr_id = next(nvr_id_counter)

    event.listen(NvrInfo, "before_insert", _assign_nvr_pk)

    TestingSession = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()
        event.remove(NvrInfo, "before_insert", _assign_nvr_pk)
        engine.dispose()


@pytest.fixture
def nvr_client(db_session: Session) -> Generator[TestClient, None, None]:
    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _payload(**overrides: object) -> dict:
    base = {
        "nvr_name": "엠스톤 DVR 1호기",
        "ip_address": "192.168.0.10",
        "port": 8080,
        "account_id": "onbranding",
        "account_password": "s3cret!",
        "api_base_url": "http://192.168.0.10:8080",
    }
    base.update(overrides)
    return base


# --- 생성 -----------------------------------------------------------------


def test_create_nvr_returns_201_without_password(nvr_client: TestClient) -> None:
    response = nvr_client.post("/api/nvr", json=_payload())

    assert response.status_code == 201
    body = response.json()
    assert body["nvr_name"] == "엠스톤 DVR 1호기"
    assert body["account_id"] == "onbranding"
    assert "account_password" not in body


def test_create_nvr_stores_password_encrypted(nvr_client: TestClient, db_session: Session) -> None:
    response = nvr_client.post("/api/nvr", json=_payload(account_password="s3cret!"))
    nvr_id = response.json()["nvr_id"]

    stored = db_session.get(NvrInfo, nvr_id)

    assert stored is not None
    assert stored.account_password != "s3cret!"
    assert decrypt_secret(stored.account_password) == "s3cret!"


# --- 조회 -----------------------------------------------------------------


def test_list_nvrs_returns_all_registered(nvr_client: TestClient) -> None:
    nvr_client.post("/api/nvr", json=_payload(nvr_name="NVR-1"))
    nvr_client.post("/api/nvr", json=_payload(nvr_name="NVR-2"))

    response = nvr_client.get("/api/nvr")

    assert response.status_code == 200
    names = [row["nvr_name"] for row in response.json()]
    assert names == ["NVR-1", "NVR-2"]


def test_get_nvr_returns_404_for_unknown_id(nvr_client: TestClient) -> None:
    response = nvr_client.get("/api/nvr/999")

    assert response.status_code == 404
    assert response.json()["error_code"] == "NOT_FOUND"


# --- 수정 -----------------------------------------------------------------


def test_update_nvr_only_changes_provided_fields(nvr_client: TestClient) -> None:
    created = nvr_client.post("/api/nvr", json=_payload()).json()

    response = nvr_client.patch(f"/api/nvr/{created['nvr_id']}", json={"port": 9090})

    assert response.status_code == 200
    body = response.json()
    assert body["port"] == 9090
    assert body["ip_address"] == created["ip_address"]
    assert body["account_id"] == created["account_id"]


def test_update_nvr_password_is_reencrypted(nvr_client: TestClient, db_session: Session) -> None:
    created = nvr_client.post("/api/nvr", json=_payload(account_password="old-pw")).json()
    before = db_session.get(NvrInfo, created["nvr_id"]).account_password

    nvr_client.patch(f"/api/nvr/{created['nvr_id']}", json={"account_password": "new-pw"})
    db_session.expire_all()
    after = db_session.get(NvrInfo, created["nvr_id"]).account_password

    assert after != before
    assert decrypt_secret(after) == "new-pw"


def test_update_nvr_returns_404_for_unknown_id(nvr_client: TestClient) -> None:
    response = nvr_client.patch("/api/nvr/999", json={"port": 9090})

    assert response.status_code == 404


# --- 삭제 -----------------------------------------------------------------


def test_delete_nvr_removes_row(nvr_client: TestClient) -> None:
    created = nvr_client.post("/api/nvr", json=_payload()).json()

    response = nvr_client.delete(f"/api/nvr/{created['nvr_id']}")

    assert response.status_code == 204
    assert nvr_client.get(f"/api/nvr/{created['nvr_id']}").status_code == 404


def test_delete_nvr_returns_404_for_unknown_id(nvr_client: TestClient) -> None:
    response = nvr_client.delete("/api/nvr/999")

    assert response.status_code == 404


def test_delete_nvr_returns_409_when_referenced_by_camera(
    nvr_client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = nvr_client.post("/api/nvr", json=_payload()).json()

    def _raise_integrity_error() -> None:
        raise IntegrityError("DELETE FROM nvr_info", {}, Exception("FK violation"))

    monkeypatch.setattr(db_session, "commit", _raise_integrity_error)

    response = nvr_client.delete(f"/api/nvr/{created['nvr_id']}")

    assert response.status_code == 409
    assert response.json()["error_code"] == "CONFLICT"
