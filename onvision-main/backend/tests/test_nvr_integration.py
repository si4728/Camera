"""`app.nvr_integration`(엠스톤 NVR Live API 클라이언트) 동작 확인."""

from collections.abc import AsyncIterator

import httpx2
import pytest

from app.core.exceptions import ExternalServiceError
from app.nvr_integration.client import EmstoneNvrClient
from app.nvr_integration.schemas import (
    HlsContainerFormat,
    NvrAuthType,
    NvrConnectionInfo,
    StreamProfile,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


_CONNECTION = NvrConnectionInfo(
    ip_address="192.168.0.10",
    port=8080,
    account_id="onbranding",
    account_password="secret",
    api_base_url="http://192.168.0.10:8080",
)


def _client_with_handler(
    handler, *, auth_type: NvrAuthType = NvrAuthType.BASIC
) -> EmstoneNvrClient:
    return EmstoneNvrClient(
        _CONNECTION,
        auth_type=auth_type,
        transport=httpx2.MockTransport(handler),
    )


# --- 엔드포인트 URL 계산 (인증정보 미포함) -----------------------------------


def test_mjpeg_endpoint_builds_expected_url_and_content_type() -> None:
    client = _client_with_handler(lambda request: httpx2.Response(200))

    endpoint = client.mjpeg_endpoint(channel_no=1)

    assert endpoint.url == "http://192.168.0.10:8080/live/video1.mjpg"
    assert endpoint.content_type == "multipart/x-mixed-replace"


def test_hls_endpoint_includes_format_and_profile_query_params() -> None:
    client = _client_with_handler(lambda request: httpx2.Response(200))

    endpoint = client.hls_endpoint(
        channel_no=2, hls_format=HlsContainerFormat.FMP4, profile=StreamProfile.LOW
    )

    assert endpoint.url == "http://192.168.0.10:8080/live/video2.m3u8?format=fmp4&profile=low"
    assert endpoint.content_type == "application/vnd.apple.mpegurl"


def test_snapshot_endpoint_builds_expected_url_and_content_type() -> None:
    client = _client_with_handler(lambda request: httpx2.Response(200))

    endpoint = client.snapshot_endpoint(channel_no=3)

    assert endpoint.url == "http://192.168.0.10:8080/live/video3.jpg"
    assert endpoint.content_type == "image/jpeg"


# --- 인증 헤더 -----------------------------------------------------------


async def test_requests_include_basic_auth_header_when_configured() -> None:
    captured: dict[str, str] = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        captured["authorization"] = request.headers.get("authorization", "")
        return httpx2.Response(200, content=b"ok")

    client = _client_with_handler(handler, auth_type=NvrAuthType.BASIC)

    await client.get_snapshot(channel_no=1)

    assert captured["authorization"].startswith("Basic ")


# --- 스트리밍 전달 --------------------------------------------------------


class _AsyncIterStream(httpx2.AsyncByteStream):
    """`httpx2.Response(stream=...)`에 넘길 수 있는 최소한의 async iterable 바디."""

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk


async def test_open_mjpeg_stream_yields_chunks_without_transforming_them() -> None:
    raw_chunks = [b"--frame\r\n", b"Content-Type: image/jpeg\r\n\r\n", b"\xff\xd8\xff...\r\n"]

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            headers={"content-type": "multipart/x-mixed-replace; boundary=frame"},
            stream=_AsyncIterStream(raw_chunks),
        )

    client = _client_with_handler(handler)

    mjpeg = await client.open_mjpeg_stream(channel_no=1)
    try:
        received = [chunk async for chunk in mjpeg.aiter_bytes()]
    finally:
        await mjpeg.aclose()

    assert b"".join(received) == b"".join(raw_chunks)


async def test_open_mjpeg_stream_exposes_origin_content_type() -> None:
    """boundary를 포함한 실제 Content-Type을 그대로 노출해야 브라우저가 렌더링할 수 있다."""

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            headers={"content-type": "multipart/x-mixed-replace; boundary=--emstoneboundary"},
            stream=_AsyncIterStream([b"data"]),
        )

    client = _client_with_handler(handler)

    mjpeg = await client.open_mjpeg_stream(channel_no=1)
    try:
        assert mjpeg.content_type == "multipart/x-mixed-replace; boundary=--emstoneboundary"
    finally:
        await mjpeg.aclose()


# --- 일반 호출 및 에러 매핑 -------------------------------------------------


async def test_fetch_hls_playlist_returns_response_body_as_text() -> None:
    playlist_body = "#EXTM3U\n#EXT-X-VERSION:3\n"

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.url.params["format"] == "mpegts"
        assert request.url.params["profile"] == "high"
        return httpx2.Response(200, text=playlist_body)

    client = _client_with_handler(handler)

    playlist = await client.fetch_hls_playlist(channel_no=1)

    assert playlist == playlist_body


async def test_get_snapshot_returns_response_bytes() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, content=b"\xff\xd8\xff\xe0jpeg-bytes")

    client = _client_with_handler(handler)

    content = await client.get_snapshot(channel_no=1)

    assert content == b"\xff\xd8\xff\xe0jpeg-bytes"


@pytest.mark.parametrize(
    "method_call",
    [
        lambda client: client.get_snapshot(channel_no=1),
        lambda client: client.fetch_hls_playlist(channel_no=1),
    ],
)
async def test_http_error_responses_are_wrapped_as_external_service_error(method_call) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(500, text="internal error")

    client = _client_with_handler(handler)

    with pytest.raises(ExternalServiceError):
        await method_call(client)


async def test_open_mjpeg_stream_error_response_is_wrapped_as_external_service_error() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(404, text="not found")

    client = _client_with_handler(handler)

    with pytest.raises(ExternalServiceError):
        await client.open_mjpeg_stream(channel_no=1)
