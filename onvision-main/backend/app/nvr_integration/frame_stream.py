"""엠스톤 NVR MJPEG(multipart/x-mixed-replace) 스트림에서 개별 JPEG 프레임을 분리한다.

`EmstoneNvrClient.open_mjpeg_stream()`이 돌려주는 `MjpegStream`은 여러 프레임이 섞인
멀티파트 원본 바이트를 그대로 노출한다. `app.api.cameras`의 Live 프록시(구역 설정
화면 참고 영상 표시용)는 이 바이트를 트랜스코딩 없이 그대로 브라우저에 흘려보내면
충분하지만, 프레임 하나하나가 필요한 곳 — 예: 비전 AI 파이프라인의 가상펜스 침입
판정(`vision_ai/pipelines/general_camera/intrusion.py`) — 은 완전한 JPEG 바이트 단위로
잘라 받아야 한다. 이 모듈은 그 경계를 나누는 역할만 하며, JPEG 디코딩(픽셀 배열 변환)은
하지 않는다 — 디코딩은 그것이 필요한 지점(비전 AI 엔진)에서 수행한다.
"""

from collections.abc import AsyncIterable, AsyncIterator
from types import TracebackType

from app.nvr_integration.client import EmstoneNvrClient, MjpegStream

_JPEG_SOI = b"\xff\xd8"  # JPEG Start Of Image marker
_JPEG_EOI = b"\xff\xd9"  # JPEG End Of Image marker

#: 프레임 하나가 이 크기를 넘도록 SOI를 못 찾으면 스트림이 손상된 것으로 보고
#: 버퍼를 비운다. 무한정 쌓이는 것을 막기 위한 안전장치일 뿐, 정상 프레임 크기와는
#: 무관하다(1080p 고화질 JPEG 한 장도 이보다 훨씬 작다).
_MAX_BUFFER_BYTES = 4 * 1024 * 1024


async def iter_jpeg_frames(chunks: AsyncIterable[bytes]) -> AsyncIterator[bytes]:
    """바이트 청크 스트림에서 완전한 JPEG 프레임(SOI~EOI)만 잘라 순서대로 내보낸다.

    멀티파트 경계(`--boundary`, `Content-Type`, `Content-Length` 등) 파싱에 기대지
    않고 JPEG 자체의 시작(SOI, 0xFFD8)·끝(EOI, 0xFFD9) 마커로 프레임을 확정한다.
    NVR 벤더마다(그리고 같은 벤더 안에서도 펌웨어 버전마다) 멀티파트 헤더 표기가
    조금씩 달라 이를 신뢰하기보다, 텍스트 헤더 안에는 사실상 나타나지 않는 이 두
    바이트열을 기준으로 삼는 편이 안정적이다.

    청크 경계와 무관하게 동작하도록 내부 버퍼에 누적하며, SOI/EOI가 청크 사이에
    걸쳐 나뉘어 들어와도 다음 청크를 받아 이어붙인 뒤 다시 탐색한다.
    """
    buffer = bytearray()
    async for chunk in chunks:
        buffer.extend(chunk)

        while True:
            start = buffer.find(_JPEG_SOI)
            if start == -1:
                # SOI가 통째로 없으면 버퍼 전체가 쓸모없는 헤더/쓰레기다. 다만 마지막
                # 바이트가 0xFF라면 다음 청크의 0xD8과 합쳐 SOI가 될 수 있으니 남긴다.
                if buffer and buffer[-1:] == b"\xff":
                    del buffer[:-1]
                else:
                    buffer.clear()
                break

            if start > 0:
                del buffer[:start]
                start = 0

            if len(buffer) > _MAX_BUFFER_BYTES:
                # SOI는 찾았지만 EOI가 한없이 안 나오는 손상된 스트림. 이 SOI는 버리고
                # 다음 SOI부터 다시 시도한다.
                del buffer[: len(_JPEG_SOI)]
                continue

            end = buffer.find(_JPEG_EOI, len(_JPEG_SOI))
            if end == -1:
                # 프레임이 아직 덜 도착함. 다음 청크를 기다린다.
                break

            frame_end = end + len(_JPEG_EOI)
            yield bytes(buffer[:frame_end])
            del buffer[:frame_end]


class FrameStream:
    """열려 있는 MJPEG 스트림을 개별 JPEG 프레임 단위로 소비할 수 있게 감싼다."""

    def __init__(self, mjpeg: MjpegStream) -> None:
        self._mjpeg = mjpeg

    def aiter_frames(self) -> AsyncIterator[bytes]:
        """완전한 JPEG 프레임 바이트를 순서대로 내보낸다(디코딩은 하지 않음)."""
        return iter_jpeg_frames(self._mjpeg.aiter_bytes())

    async def aclose(self) -> None:
        await self._mjpeg.aclose()

    async def __aenter__(self) -> "FrameStream":
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()


async def open_frame_stream(client: EmstoneNvrClient, channel_no: int) -> FrameStream:
    """지정 채널의 MJPEG Live 스트림을 열어 프레임 단위로 소비할 수 있게 감싼다."""
    mjpeg = await client.open_mjpeg_stream(channel_no)
    return FrameStream(mjpeg)
