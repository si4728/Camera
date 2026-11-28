"""엠스톤(Emstone) NVR Live API(MJPEG/HLS) 클라이언트"""

from collections.abc import AsyncIterator
from types import TracebackType

import httpx2

from app.core.exceptions import ExternalServiceError
from app.nvr_integration.schemas import (
    HlsContainerFormat,
    LiveStreamEndpoint,
    NvrAuthType,
    NvrConnectionInfo,
    StreamProfile,
)

_DEFAULT_CHUNK_SIZE = 64 * 1024


def _build_auth(connection: NvrConnectionInfo, auth_type: NvrAuthType) -> httpx2.Auth:
    if auth_type is NvrAuthType.DIGEST:
        return httpx2.DigestAuth(connection.account_id, connection.account_password)
    return httpx2.BasicAuth(connection.account_id, connection.account_password)


class MjpegStream:
    """열려 있는 MJPEG 응답 스트림."""

    def __init__(self, response: httpx2.Response) -> None:
        self._response = response

    @property
    def content_type(self) -> str:
        return self._response.headers.get("content-type", "multipart/x-mixed-replace")

    def aiter_bytes(self, chunk_size: int = _DEFAULT_CHUNK_SIZE) -> AsyncIterator[bytes]:
        return self._response.aiter_bytes(chunk_size)

    async def aclose(self) -> None:
        await self._response.aclose()


class EmstoneNvrClient:
    """단일 NVR(엠스톤 DVR) 인스턴스에 대한 Live API 클라이언트"""

    def __init__(
        self,
        connection: NvrConnectionInfo,
        *,
        connect_timeout_sec: float = 5.0,
        stream_read_timeout_sec: float = 30.0,
        auth_type: NvrAuthType = NvrAuthType.DIGEST,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._connection = connection
        self._client = httpx2.AsyncClient(
            base_url=connection.api_base_url,
            auth=_build_auth(connection, auth_type),
            timeout=httpx2.Timeout(
                connect=connect_timeout_sec,
                read=stream_read_timeout_sec,
                write=stream_read_timeout_sec,
                pool=connect_timeout_sec,
            ),
            transport=transport,
        )

    async def __aenter__(self) -> "EmstoneNvrClient":
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    # --- 엔드포인트 URL 계산 -------------------------------------------------
    # 인증정보(계정/비밀번호)는 URL에 포함하지 않는다. 프론트엔드가 이 URL로 직접
    # 접속하는 용도가 아니라, 백엔드가 프록시할 때 어느 경로를 호출할지 계산하는 용도다.

    def mjpeg_endpoint(self, channel_no: int) -> LiveStreamEndpoint:
        """MJPEG(multipart/x-mixed-replace) Live 스트림 엔드포인트."""
        url = self._client.base_url.join(f"/live/video{channel_no}.mjpg")
        return LiveStreamEndpoint(url=str(url), content_type="multipart/x-mixed-replace")

    def hls_endpoint(
        self,
        channel_no: int,
        *,
        hls_format: HlsContainerFormat = HlsContainerFormat.MPEGTS,
        profile: StreamProfile = StreamProfile.HIGH,
    ) -> LiveStreamEndpoint:
        """HLS(.m3u8) Live 재생목록 엔드포인트."""
        url = self._client.base_url.join(f"/live/video{channel_no}.m3u8").copy_merge_params(
            {"format": hls_format.value, "profile": profile.value}
        )
        return LiveStreamEndpoint(url=str(url), content_type="application/vnd.apple.mpegurl")

    def snapshot_endpoint(self, channel_no: int) -> LiveStreamEndpoint:
        """JPEG 스냅샷 엔드포인트."""
        url = self._client.base_url.join(f"/live/video{channel_no}.jpg")
        return LiveStreamEndpoint(url=str(url), content_type="image/jpeg")

    # --- 실제 호출 -------------------------------------------------------

    async def open_mjpeg_stream(self, channel_no: int) -> MjpegStream:
        """MJPEG 스트림을 연다."""
        path = f"/live/video{channel_no}.mjpg"
        request = self._client.build_request("GET", path)
        try:
            response = await self._client.send(request, stream=True)
        except httpx2.HTTPError as exc:
            raise ExternalServiceError(
                f"엠스톤 NVR MJPEG 스트림 호출 실패(channel={channel_no}): {exc}"
            ) from exc
        try:
            response.raise_for_status()
        except httpx2.HTTPError as exc:
            await response.aclose()
            raise ExternalServiceError(
                f"엠스톤 NVR MJPEG 스트림 호출 실패(channel={channel_no}): {exc}"
            ) from exc
        return MjpegStream(response)

    async def fetch_hls_playlist(
        self,
        channel_no: int,
        *,
        hls_format: HlsContainerFormat = HlsContainerFormat.MPEGTS,
        profile: StreamProfile = StreamProfile.HIGH,
    ) -> str:
        """HLS 재생목록(.m3u8) 본문을 텍스트로 가져온다."""
        path = f"/live/video{channel_no}.m3u8"
        params = {"format": hls_format.value, "profile": profile.value}
        try:
            response = await self._client.get(path, params=params)
            response.raise_for_status()
        except httpx2.HTTPError as exc:
            raise ExternalServiceError(
                f"엠스톤 NVR HLS 재생목록 호출 실패(channel={channel_no}): {exc}"
            ) from exc
        return response.text

    async def get_snapshot(self, channel_no: int) -> bytes:
        """JPEG 스냅샷 1장을 바이트로 가져온다."""
        path = f"/live/video{channel_no}.jpg"
        try:
            response = await self._client.get(path)
            response.raise_for_status()
        except httpx2.HTTPError as exc:
            raise ExternalServiceError(
                f"엠스톤 NVR 스냅샷 호출 실패(channel={channel_no}): {exc}"
            ) from exc
        return response.content
