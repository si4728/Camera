"""좌표·도형 공용 스키마.

구역(zone) 폴리곤, 감지 슬롯 위치(event_object_position) 등 여러 도메인에서 반복되는
좌표 표현을 공용으로 정의한다.
"""

from pydantic import BaseModel, Field


class Point(BaseModel):
    """폴리곤 꼭짓점 좌표(px). `zone.polygon_points` JSON 배열 원소의 형태."""

    x: int
    y: int


class Polygon(BaseModel):
    """구역 폴리곤"""

    points: list[Point] = Field(min_length=3)


class ScreenSize(BaseModel):
    """좌표의 기준이 되는 화면 크기(px)"""

    width: int = Field(gt=0)
    height: int = Field(gt=0)


class BoundingBox(BaseModel):
    """감지된 객체의 위치·크기(px)"""

    pos_x: int
    pos_y: int
    width: int = Field(gt=0)
    height: int = Field(gt=0)
