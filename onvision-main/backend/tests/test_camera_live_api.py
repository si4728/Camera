"""`app/api/cameras.py`의 `/{camera_id}/live/*` Live 스트림 프록시 동작 확인."""

import itertools
from collections.abc import Generator

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_nvr_client_factory
from app.db.models import Camera, NvrInfo
from app.db.session import get_db
from app.main import app
from app.nvr_integration.client import EmstoneNvrClient
from app.nvr_integration.schemas import NvrConnectionInfo


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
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


def _seed_camera(db_session: Session, channel_no: int = 3) -> Camera:
    nvr = NvrInfo(
        nvr_name="엠스톤 DVR 1호기",
        ip_address="192.168.0.10",
        port=8080,
        account_id="onbranding",
        account_password="ciphertext-not-used-because-factory-is-overridden",
        api_base_url="http://192.168.0.10:8080",
    )
    db_session.add(nvr)
    db_session.commit()
    db_session.refresh(nvr)

    camera = Camera(
        nvr_id=nvr.nvr_id,
        channel_no=channel_no,
        camera_name="정문 게이트 카메라",
        camera_type="GENERAL",
        screen_width=1920,
        screen_height=1080,
    )
    db_session.add(camera)
    db_session.commit()
    db_session.refresh(camera)
    return camera


# --- MJPEG -----------------------------------------------------------------


class _AsyncIterStream(httpx2.AsyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self):
        for chunk in self._chunks:
            yield chunk


def test_stream_camera_mjpeg_proxies_bytes_and_origin_content_type(
    db_session: Session,
) -> None:
    camera = _seed_camera(db_session, channel_no=1)
    raw_chunks = [b"--frame\r\n", b"Content-Type: image/jpeg\r\n\r\n", b"\xff\xd8\xff...\r\n"]

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path == "/live/video1.mjpg"
        return httpx2.Response(
            200,
            headers={"content-type": "multipart/x-mixed-replace; boundary=--emstoneboundary"},
            stream=_AsyncIterStream(raw_chunks),
        )

    def _run(client: TestClient) -> None:
        response = client.get(f"/api/cameras/{camera.camera_id}/live/mjpeg")

        assert response.status_code == 200
        assert (
            response.headers["content-type"]
            == "multipart/x-mixed-replace; boundary=--emstoneboundary"
        )
        assert response.content == b"".join(raw_chunks)

    _override_and_run(db_session, handler, _run)


def test_stream_camera_mjpeg_returns_404_for_unknown_camera(db_session: Session) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:  # pragma: no cover - not called
        raise AssertionError("NVR should not be called for an unknown camera")

    _override_and_run(
        db_session,
        handler,
        lambda client: _assert_404(client.get("/api/cameras/999/live/mjpeg")),
    )


def _assert_404(response) -> None:
    assert response.status_code == 404
    assert response.json()["error_code"] == "NOT_FOUND"


def test_stream_camera_mjpeg_returns_502_when_nvr_unreachable(db_session: Session) -> None:
    camera = _seed_camera(db_session, channel_no=1)

    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused", request=request)

    def _run(client: TestClient) -> None:
        response = client.get(f"/api/cameras/{camera.camera_id}/live/mjpeg")
        assert response.status_code == 502
        assert response.json()["error_code"] == "EXTERNAL_SERVICE_ERROR"

    _override_and_run(db_session, handler, _run)


# --- HLS ---------------------------------------------------------------


def test_get_camera_hls_playlist_returns_body_as_is(db_session: Session) -> None:
    camera = _seed_camera(db_session, channel_no=2)
    playlist_body = "#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:2.0,\nvideo2_0.ts\n"

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path == "/live/video2.m3u8"
        return httpx2.Response(200, text=playlist_body)

    def _run(client: TestClient) -> None:
        response = client.get(f"/api/cameras/{camera.camera_id}/live/hls")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/vnd.apple.mpegurl")
        assert response.text == playlist_body

    _override_and_run(db_session, handler, _run)


# --- 스냅샷 -----------------------------------------------------------------


def test_get_camera_snapshot_returns_jpeg_bytes(db_session: Session) -> None:
    camera = _seed_camera(db_session, channel_no=3)
    jpeg_bytes = b"\xff\xd8\xff\xe0fake-jpeg-bytes"

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path == "/live/video3.jpg"
        return httpx2.Response(200, content=jpeg_bytes)

    def _run(client: TestClient) -> None:
        response = client.get(f"/api/cameras/{camera.camera_id}/live/snapshot")
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/jpeg"
        assert response.content == jpeg_bytes

    _override_and_run(db_session, handler, _run)


def test_get_camera_snapshot_returns_404_for_unknown_camera(db_session: Session) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:  # pragma: no cover - not called
        raise AssertionError("NVR should not be called for an unknown camera")

    _override_and_run(
        db_session,
        handler,
        lambda client: _assert_404(client.get("/api/cameras/999/live/snapshot")),
    )


# --- 오버라이드 헬퍼 ----------------------------------------------------------


def _override_and_run(db_session: Session, handler, run) -> None:
    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    def _override_get_nvr_client_factory():
        def _build(nvr: NvrInfo) -> EmstoneNvrClient:
            connection = NvrConnectionInfo(
                ip_address=nvr.ip_address,
                port=nvr.port,
                account_id=nvr.account_id,
                account_password="irrelevant-mocked-below",
                api_base_url=nvr.api_base_url,
            )
            return EmstoneNvrClient(connection, transport=httpx2.MockTransport(handler))

        return _build

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_nvr_client_factory] = _override_get_nvr_client_factory
    try:
        with TestClient(app) as test_client:
            run(test_client)
    finally:
        app.dependency_overrides.clear()
