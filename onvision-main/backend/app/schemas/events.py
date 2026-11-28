"""이벤트 이력 조회(`event`/`event_object`/`event_object_position`/`event_send_log`)
API 응답 스키마 + 이벤트 유형 on/off 스키마 + 랜덤 이벤트 발생 요청/응답 스키마."""

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from app.schemas.base import ORMModel


class EventObjectPositionRead(ORMModel):
    """감지 슬롯의 위치 이력 스냅샷 1건."""

    position_id: int
    captured_at: datetime
    # EQUIPMENT(열화상)/DOOR(문 개폐)는 추적된 바운딩박스가 없어 None일 수 있다
    # (app.services.event.position.POSITION_OPTIONAL_OBJECT_TYPE_CODES 참고).
    pos_x: int | None
    pos_y: int | None
    width: int | None
    height: int | None
    screen_width: int
    screen_height: int
    confidence_score: Decimal | None
    created_at: datetime


class EventObjectRead(ORMModel):
    """이벤트 내 감지 슬롯 1건(위치 이력 포함)."""

    event_object_id: int
    object_type_code: str
    created_at: datetime
    positions: list[EventObjectPositionRead] = []


class EventSendLogRead(ORMModel):
    """이벤트 생명주기별 마크로버 전송 이력 1건."""

    send_log_id: int
    send_type: str
    send_status: str
    risk_level: str | None
    sent_at: datetime
    http_status_code: int | None
    response_body: str | None
    created_at: datetime


class EventRead(ORMModel):
    """이벤트 목록 조회 응답(감지 슬롯·전송 이력 제외)."""

    event_id: int
    event_type_code: str
    camera_id: int
    zone_id: int | None
    threshold_id: int | None
    started_at: datetime
    last_detected_at: datetime
    ended_at: datetime | None
    event_status: str
    risk_level: str | None
    created_at: datetime


class EventDetailRead(EventRead):
    """이벤트 단건 조회 응답(감지 슬롯·전송 이력 포함)."""

    event_objects: list[EventObjectRead] = []
    send_logs: list[EventSendLogRead] = []


class EventTypeUpdate(BaseModel):
    """이벤트 유형 전역 on/off 수정 요청. is_active만 변경 가능하다.

    event_type.is_active는 카메라/구역별 개별 제어가 아니라 전역 스위치다
    (평소 false, 현장 점검/검증 시에만 담당자가 true로 전환). 감지 로직,
    타임아웃 등 나머지 값은 DB 시드 데이터로 관리하고 API로는 노출하지 않는다.
    """

    is_active: bool = Field(description="평소 false, 현장 점검/검증 시에만 true로 전환")


class EventTypeRead(ORMModel):
    """이벤트 유형 조회 응답."""

    event_type_code: str
    event_type_name: str
    is_active: bool
    detection_timeout_sec: int
    notify_interval_sec: int
    description: str | None


class RandomEventCreate(BaseModel):
    """테스트용 랜덤 이벤트 발생 요청.

    발생 위치(pos_x/y, width/height)와 온도값(HIGH_TEMP)은 서버가 매 감지마다
    무작위로 생성한다. 구역이 필요한 유형(VIRTUAL_FENCE/HIGH_TEMP)은 이 요청에 zone_id
    를 받지 않고, 해당 카메라의 활성 구역 중 하나를 서버가 무작위로 골라 붙인다.
    """

    camera_id: int
    event_type_code: str = Field(max_length=30, description="발생시킬 이벤트 유형 코드")
    duration_sec: int = Field(
        ge=1,
        le=600,
        description=(
            "이벤트를 지속시킬 시간(초). 최대 600초(10분) "
            "- 테스트 도구가 무한정 돌지 않도록 두는 상한"
        ),
    )


class RandomEventAccepted(BaseModel):
    """랜덤 이벤트 발생 요청이 접수되었음을 알리는 응답(202 Accepted).

    실제 발생은 백그라운드에서 `duration_sec` 동안 진행된다.
    """

    camera_id: int
    event_type_code: str
    zone_id: int | None
    duration_sec: int
