"""`app/services/event/general_camera_formatter.py`(가상펜스/충돌위험 판정 결과 →
event_object 입력 변환) 동작 확인."""

import pytest

from app.services.event.general_camera_formatter import (
    FORKLIFT_OBJECT_TYPE_CODE,
    PERSON_OBJECT_TYPE_CODE,
    build_event_objects,
)
from app.services.event.lifecycle import EventObjectInput
from app.vision_ai.pipelines.general_camera.collision import CollisionResult
from app.vision_ai.pipelines.general_camera.intrusion import IntrusionResult

_SCREEN_WIDTH = 1920
_SCREEN_HEIGHT = 1080


def test_intrusion_result_becomes_single_object_slot() -> None:
    """IntrusionResult.xyxy는 CollisionResult와 동일하게 정규화(0~1) 좌표라 screen_width/
    height를 곱해 픽셀로 바꾼 뒤 산술해야 한다."""
    result = IntrusionResult(
        track_id=1,
        cls_name="person",
        zone_id=10,
        risk_level="DANGER",
        xyxy=[0.1, 0.2, 0.2, 0.3],
    )

    objects = build_event_objects(result, screen_width=_SCREEN_WIDTH, screen_height=_SCREEN_HEIGHT)

    assert objects == [
        EventObjectInput(
            object_type_code=PERSON_OBJECT_TYPE_CODE,
            pos_x=192,  # 0.1 * 1920
            pos_y=216,  # 0.2 * 1080
            width=192,  # (0.2 - 0.1) * 1920
            height=108,  # (0.3 - 0.2) * 1080
            screen_width=_SCREEN_WIDTH,
            screen_height=_SCREEN_HEIGHT,
        )
    ]


def test_collision_result_becomes_two_object_slots_scaled_to_pixels() -> None:
    """CollisionResult의 xyxy_a/xyxy_b는 정규화(0~1) 좌표라 screen_width/height를
    곱해 픽셀로 바꾼 뒤 산술해야 한다."""
    result = CollisionResult(
        object_a=(1, "person"),
        object_b=(2, "forklift"),
        xyxy_a=[0.1, 0.2, 0.2, 0.3],
        xyxy_b=[0.3, 0.4, 0.5, 0.6],
    )

    objects = build_event_objects(result, screen_width=_SCREEN_WIDTH, screen_height=_SCREEN_HEIGHT)

    assert objects == [
        EventObjectInput(
            object_type_code=PERSON_OBJECT_TYPE_CODE,
            pos_x=192,  # 0.1 * 1920
            pos_y=216,  # 0.2 * 1080
            width=192,  # (0.2 - 0.1) * 1920
            height=108,  # (0.3 - 0.2) * 1080
            screen_width=_SCREEN_WIDTH,
            screen_height=_SCREEN_HEIGHT,
        ),
        EventObjectInput(
            object_type_code=FORKLIFT_OBJECT_TYPE_CODE,
            pos_x=576,  # 0.3 * 1920
            pos_y=432,  # 0.4 * 1080
            width=384,  # (0.5 - 0.3) * 1920
            height=216,  # (0.6 - 0.4) * 1080
            screen_width=_SCREEN_WIDTH,
            screen_height=_SCREEN_HEIGHT,
        ),
    ]


def test_unmapped_cls_name_raises_value_error() -> None:
    """object_type_enum에 대응 값이 없는 cls_name(예: "truck")은 조용히 잘못 저장되지
    않고 명시적으로 실패해야 한다."""
    result = IntrusionResult(
        track_id=1,
        cls_name="truck",
        zone_id=10,
        risk_level="DANGER",
        xyxy=[0.0, 0.0, 10.0, 10.0],
    )

    with pytest.raises(ValueError):
        build_event_objects(result, screen_width=_SCREEN_WIDTH, screen_height=_SCREEN_HEIGHT)


def test_unsupported_result_type_raises_type_error() -> None:
    with pytest.raises(TypeError):
        build_event_objects(object(), screen_width=_SCREEN_WIDTH, screen_height=_SCREEN_HEIGHT)  # type: ignore[arg-type]
