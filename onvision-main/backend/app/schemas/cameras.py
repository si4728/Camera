"""카메라 마스터(`camera`) 등록·NVR 채널 매핑 API 요청/응답 스키마."""

from enum import StrEnum

from pydantic import BaseModel, Field

from app.schemas.base import ORMModel, TimestampMixin


class CameraType(StrEnum):
    """카메라 유형. DB의 `camera_type_enum`(GENERAL/THERMAL)과 값이 동일해야 한다."""

    GENERAL = "GENERAL"
    THERMAL = "THERMAL"


#: 마크로버 설비번호(EQ_ID) 설명. 등록/수정/조회 스키마가 같은 문구를 쓰도록 상수로 둔다.
_EQ_ID_DESCRIPTION = (
    "마크로버 이벤트 API의 EQ_ID(설비번호). 마크로버가 부여한 값을 그대로 입력한다"
    "(일반 카메라 CCNO-001~, 열화상 카메라 CCTM-001~). camera_id와 달리 DB를 다시 "
    "만들어도 바뀌지 않아야 하는 값이라 사람이 직접 입력한다"
)


class CameraCreate(BaseModel):
    """카메라 신규 등록 요청(= NVR 채널 매핑 등록).

    `nvr_id`는 이미 등록된 NVR을 가리켜야 하며(존재하지 않으면 404), `nvr_id`+
    `channel_no` 조합은 유일해야 한다(중복 시 409 — `camera.uq_camera_channel`).
    `eq_id`도 카메라 간 중복될 수 없다(409 — `camera.uq_camera_eq_id`).
    """

    nvr_id: int
    channel_no: int = Field(ge=1, description="NVR 채널 번호(1부터 시작)")
    camera_name: str = Field(max_length=100)
    camera_type: CameraType
    eq_id: str = Field(min_length=1, max_length=20, description=_EQ_ID_DESCRIPTION)
    install_location: str | None = Field(default=None, max_length=255)
    screen_width: int = Field(gt=0, description="기준 화면 가로 크기(px)")
    screen_height: int = Field(gt=0, description="기준 화면 세로 크기(px)")
    is_active: bool = True


class CameraUpdate(BaseModel):
    """카메라 부분 수정 요청. 전달하지 않은 필드는 기존 값을 유지한다.

    `eq_id`는 DB에서 NOT NULL이므로, 전달할 경우 빈 문자열이 아니어야 한다
    (생략하면 기존 값이 유지된다).
    """

    nvr_id: int | None = None
    channel_no: int | None = Field(default=None, ge=1)
    camera_name: str | None = Field(default=None, max_length=100)
    camera_type: CameraType | None = None
    eq_id: str | None = Field(
        default=None, min_length=1, max_length=20, description=_EQ_ID_DESCRIPTION
    )
    install_location: str | None = Field(default=None, max_length=255)
    screen_width: int | None = Field(default=None, gt=0)
    screen_height: int | None = Field(default=None, gt=0)
    is_active: bool | None = None


class CameraRead(ORMModel, TimestampMixin):
    """카메라 조회 응답."""

    camera_id: int
    nvr_id: int
    channel_no: int
    camera_name: str
    camera_type: CameraType
    eq_id: str
    install_location: str | None
    screen_width: int
    screen_height: int
    is_active: bool
