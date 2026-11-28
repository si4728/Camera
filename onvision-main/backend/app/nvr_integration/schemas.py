"""엠스톤(Emstone) NVR Live API 연동에 필요한 Pydantic 스키마

참고: https://www.emstone.com/docs/dvr/http/video.html
"""

from enum import StrEnum

from pydantic import BaseModel, Field


class NvrAuthType(StrEnum):
    """엠스톤 NVR HTTP API가 요구하는 인증 방식"""

    BASIC = "basic"
    DIGEST = "digest"


class LiveStreamFormat(StrEnum):
    """Live API가 제공하는 스트림 포맷(구역 설정 화면 참고 영상 표시용, 브라우저 재생 가능)."""

    MJPEG = "mjpeg"
    HLS = "hls"


class HlsContainerFormat(StrEnum):
    """HLS(.m3u8) 세그먼트 컨테이너 포맷. 엠스톤 기본값은 mpegts."""

    MPEGTS = "mpegts"
    FMP4 = "fmp4"


class StreamProfile(StrEnum):
    """화질/비트레이트 프로파일. 엠스톤 기본값은 high."""

    HIGH = "high"
    NORMAL = "normal"
    LOW = "low"


class NvrConnectionInfo(BaseModel):
    """Live API 호출에 필요한 NVR 접속정보"""

    ip_address: str
    port: int = Field(gt=0, le=65535)
    account_id: str
    account_password: str
    api_base_url: str


class LiveStreamRequest(BaseModel):
    """단일 채널 Live 스트림 요청 파라미터"""

    channel_no: int = Field(ge=1, description="NVR 채널 번호(1부터 시작)")
    format: LiveStreamFormat = LiveStreamFormat.MJPEG
    hls_format: HlsContainerFormat = HlsContainerFormat.MPEGTS
    profile: StreamProfile = StreamProfile.HIGH


class LiveStreamEndpoint(BaseModel):
    """Live 스트림 접속에 필요한 절대 URL과 응답 Content-Type"""

    url: str
    content_type: str
