"""`app.nvr_integration.frame_stream` 동작 확인."""

from collections.abc import AsyncIterator

import httpx2
import pytest

from app.nvr_integration.client import EmstoneNvrClient, MjpegStream
from app.nvr_integration.frame_stream import FrameStream, iter_jpeg_frames, open_frame_stream
from app.nvr_integration.schemas import NvrConnectionInfo

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def _aiter(chunks: list[bytes]) -> AsyncIterator[bytes]:
    for chunk in chunks:
        yield chunk


_FRAME_A = b"\xff\xd8" + b"payload-a" + b"\xff\xd9"
_FRAME_B = b"\xff\xd8" + b"payload-b" + b"\xff\xd9"


# --- iter_jpeg_frames: 순수 파싱 로직 ----------------------------------------


async def test_extracts_single_frame_wrapped_in_multipart_headers() -> None:
    chunks = [b"--boundary\r\nContent-Type: image/jpeg\r\n\r\n", _FRAME_A, b"\r\n--boundary--\r\n"]

    frames = [frame async for frame in iter_jpeg_frames(_aiter(chunks))]

    assert frames == [_FRAME_A]


async def test_extracts_multiple_sequential_frames() -> None:
    chunks = [
        b"--boundary\r\n\r\n",
        _FRAME_A,
        b"\r\n--boundary\r\n\r\n",
        _FRAME_B,
        b"\r\n--boundary--\r\n",
    ]

    frames = [frame async for frame in iter_jpeg_frames(_aiter(chunks))]

    assert frames == [_FRAME_A, _FRAME_B]


async def test_reassembles_frame_split_across_many_small_chunks() -> None:
    whole = b"--boundary\r\n\r\n" + _FRAME_A + b"\r\n--boundary\r\n\r\n" + _FRAME_B
    chunks = [whole[i : i + 3] for i in range(0, len(whole), 3)]  # 3바이트씩 잘게 쪼갬

    frames = [frame async for frame in iter_jpeg_frames(_aiter(chunks))]

    assert frames == [_FRAME_A, _FRAME_B]


async def test_reassembles_soi_marker_split_exactly_across_chunk_boundary() -> None:
    # 첫 청크가 SOI의 첫 바이트(0xFF)에서 끊기는 최악의 경우
    chunks = [b"junk\xff", b"\xd8" + b"payload" + b"\xff\xd9tail"]

    frames = [frame async for frame in iter_jpeg_frames(_aiter(chunks))]

    assert frames == [b"\xff\xd8payload\xff\xd9"]


async def test_ignores_non_jpeg_bytes_between_frames() -> None:
    chunks = [b"garbage-no-markers-here", _FRAME_A]

    frames = [frame async for frame in iter_jpeg_frames(_aiter(chunks))]

    assert frames == [_FRAME_A]


async def test_incomplete_trailing_frame_yields_nothing() -> None:
    chunks = [b"--boundary\r\n\r\n\xff\xd8incomplete-no-eoi"]

    frames = [frame async for frame in iter_jpeg_frames(_aiter(chunks))]

    assert frames == []


# --- FrameStream / open_frame_stream: MjpegStream 연동 ------------------------


class _AsyncIterStream(httpx2.AsyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk


async def test_frame_stream_yields_frames_from_open_mjpeg_stream() -> None:
    response = httpx2.Response(
        200,
        headers={"content-type": "multipart/x-mixed-replace; boundary=--emstoneboundary"},
        stream=_AsyncIterStream([b"--emstoneboundary\r\n\r\n", _FRAME_A, b"\r\n"]),
    )
    mjpeg = MjpegStream(response)
    frame_stream = FrameStream(mjpeg)

    frames = [frame async for frame in frame_stream.aiter_frames()]

    assert frames == [_FRAME_A]


_CONNECTION = NvrConnectionInfo(
    ip_address="192.168.0.10",
    port=8080,
    account_id="onbranding",
    account_password="secret",
    api_base_url="http://192.168.0.10:8080",
)


async def test_open_frame_stream_opens_requested_channel_and_yields_frames() -> None:
    requested_paths: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requested_paths.append(request.url.path)
        return httpx2.Response(
            200,
            headers={"content-type": "multipart/x-mixed-replace; boundary=frame"},
            stream=_AsyncIterStream([b"--frame\r\n\r\n", _FRAME_A, b"\r\n--frame--\r\n"]),
        )

    client = EmstoneNvrClient(_CONNECTION, transport=httpx2.MockTransport(handler))

    frame_stream = await open_frame_stream(client, channel_no=2)
    try:
        frames = [frame async for frame in frame_stream.aiter_frames()]
    finally:
        await frame_stream.aclose()
        await client.aclose()

    assert requested_paths == ["/live/video2.mjpg"]
    assert frames == [_FRAME_A]
