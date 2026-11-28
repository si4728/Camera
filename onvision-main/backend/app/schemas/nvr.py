"""NVR 접속정보(`nvr_info`) 등록 API 요청/응답 스키마."""

from pydantic import BaseModel, Field

from app.schemas.base import ORMModel, TimestampMixin


class NvrCreate(BaseModel):
    """NVR 접속정보 신규 등록 요청."""

    nvr_name: str = Field(max_length=100, description="NVR 명칭(예: 엠스톤 DVR)")
    ip_address: str = Field(max_length=45, description="NVR IP 주소")
    port: int = Field(gt=0, le=65535, description="NVR 포트")
    account_id: str = Field(max_length=100, description="접속 계정 ID")
    account_password: str = Field(
        min_length=1, description="접속 비밀번호(평문, DB에는 암호화 저장)"
    )
    api_base_url: str = Field(
        max_length=255, description="HTTP API Base URL(Live/Playback/Download)"
    )


class NvrUpdate(BaseModel):
    """NVR 접속정보 부분 수정 요청."""

    nvr_name: str | None = Field(default=None, max_length=100)
    ip_address: str | None = Field(default=None, max_length=45)
    port: int | None = Field(default=None, gt=0, le=65535)
    account_id: str | None = Field(default=None, max_length=100)
    account_password: str | None = Field(default=None, min_length=1)
    api_base_url: str | None = Field(default=None, max_length=255)


class NvrRead(ORMModel, TimestampMixin):
    """NVR 접속정보 조회 응답. `account_password`는 응답에 포함하지 않는다."""

    nvr_id: int
    nvr_name: str
    ip_address: str
    port: int
    account_id: str
    api_base_url: str
