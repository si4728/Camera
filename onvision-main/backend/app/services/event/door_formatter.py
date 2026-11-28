"""문 개폐 감지 판정 결과(`DoorStateResult`) → event_object 입력 변환."""

from __future__ import annotations

from app.services.event.lifecycle import EventObjectInput
from app.vision_ai.pipelines.general_camera.door_state import DoorStateResult

DOOR_OBJECT_TYPE_CODE = "DOOR"


def build_event_objects(
    result: DoorStateResult, *, screen_width: int, screen_height: int
) -> list[EventObjectInput]:
    """문짝(마커)마다 슬롯 하나씩 만든다.

    캘리브레이션을 DB에 저장하지 않고(현장 로컬 파일로만 관리) 좌표 추적도 하지
    않기로 했다 — 문 상태(OPEN/CLOSED) 이벤트만 남기면 충분하다는 결정에 따라
    좌표는 항상 비운다. 마커 미검출로 fail-open OPEN 판정된 경우도 있어 좌표가
    항상 있다고 보장할 수 없다는 점과도 맞물린다(`position.py`가 DOOR를 EQUIPMENT와
    같은 위치-선택 타입으로 허용).
    """
    return [
        EventObjectInput(
            object_type_code=DOOR_OBJECT_TYPE_CODE,
            pos_x=None,
            pos_y=None,
            width=None,
            height=None,
            screen_width=screen_width,
            screen_height=screen_height,
        )
        for _ in result.leaves
    ]
