"""구역(`zone`) CRUD, `zone_event_type`(구역-감지기능 매핑) API 요청/응답 스키마."""

from pydantic import BaseModel, Field

from app.schemas.base import ORMModel, TimestampMixin
from app.schemas.geometry import Point


class ZoneCreate(BaseModel):
    """구역(폴리곤) 신규 등록 요청."""

    camera_id: int
    zone_name: str = Field(max_length=100)
    polygon_points: list[Point] = Field(min_length=3)
    screen_width: int | None = Field(default=None, gt=0)
    screen_height: int | None = Field(default=None, gt=0)
    is_active: bool = True


class ZoneUpdate(BaseModel):
    """구역 부분 수정 요청. 전달하지 않은 필드는 기존 값을 유지한다."""

    zone_name: str | None = Field(default=None, max_length=100)
    polygon_points: list[Point] | None = Field(default=None, min_length=3)
    screen_width: int | None = Field(default=None, gt=0)
    screen_height: int | None = Field(default=None, gt=0)
    is_active: bool | None = None


class ZoneRead(ORMModel, TimestampMixin):
    """구역 조회 응답."""

    zone_id: int
    camera_id: int
    zone_name: str
    polygon_points: list[Point]
    screen_width: int
    screen_height: int
    is_active: bool


class ZoneEventTypeCreate(BaseModel):
    """구역에 감지기능을 매핑하는 요청."""

    event_type_code: str = Field(max_length=30)
    warning_margin_px: int | None = Field(default=None, gt=0)
    is_active: bool = True


class ZoneEventTypeUpdate(BaseModel):
    """구역-감지기능 매핑 부분 수정 요청(경고 마진 변경, 구역별 개별 on/off)."""

    warning_margin_px: int | None = Field(default=None, gt=0)
    is_active: bool | None = None


class ZoneEventTypeRead(ORMModel, TimestampMixin):
    """구역-감지기능 매핑 조회 응답."""

    zone_id: int
    event_type_code: str
    warning_margin_px: int | None
    is_active: bool
