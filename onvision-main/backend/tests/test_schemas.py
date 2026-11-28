"""`app.schemas.base`/`app.schemas.geometry`의 검증 규칙 확인."""

from datetime import datetime

import pytest
from pydantic import ValidationError

from app.schemas.base import ErrorResponse, ORMModel, TimestampMixin
from app.schemas.geometry import BoundingBox, Point, Polygon, ScreenSize


class _FakeRow:
    def __init__(self, **kwargs: object) -> None:
        for key, value in kwargs.items():
            setattr(self, key, value)


class _CameraOut(ORMModel):
    camera_id: int
    camera_name: str


class _ZoneOut(ORMModel, TimestampMixin):
    zone_id: int


def test_orm_model_validates_from_attributes() -> None:
    row = _FakeRow(camera_id=1, camera_name="CAM-1")

    out = _CameraOut.model_validate(row)

    assert out.camera_id == 1
    assert out.camera_name == "CAM-1"


def test_timestamp_mixin_combines_with_orm_model() -> None:
    now = datetime.now()

    out = _ZoneOut(zone_id=1, created_at=now, updated_at=now)

    assert out.created_at == now
    assert out.updated_at == now


def test_error_response_shape() -> None:
    body = ErrorResponse(error_code="NOT_FOUND", message="camera_id=999 not found")

    assert body.model_dump() == {
        "error_code": "NOT_FOUND",
        "message": "camera_id=999 not found",
    }


def test_polygon_accepts_three_or_more_points() -> None:
    polygon = Polygon(points=[Point(x=0, y=0), Point(x=10, y=0), Point(x=10, y=10)])

    assert len(polygon.points) == 3


def test_polygon_rejects_fewer_than_three_points() -> None:
    with pytest.raises(ValidationError):
        Polygon(points=[Point(x=0, y=0), Point(x=10, y=0)])


@pytest.mark.parametrize("field", ["width", "height"])
def test_bounding_box_rejects_non_positive_size(field: str) -> None:
    kwargs: dict[str, int] = {"pos_x": 0, "pos_y": 0, "width": 10, "height": 10}
    kwargs[field] = 0

    with pytest.raises(ValidationError):
        BoundingBox(**kwargs)


def test_screen_size_rejects_non_positive_values() -> None:
    with pytest.raises(ValidationError):
        ScreenSize(width=0, height=1080)
