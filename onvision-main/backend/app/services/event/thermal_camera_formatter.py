"""열화상 카메라(HIGH_TEMP) 판정 결과 → event/event_object/event_object_position
구조 변환.

vision_ai/pipelines(temperature_event.py 등)는 임계값 초과 여부까지만 순수하게
판정하고 DB 스키마를 모른다. 이벤트 형식으로 조립하는 책임은 vision_ai가 아니라
이 모듈(서비스 계층)이 맡는다 — 단, DB 접근(session, commit)은 하지 않고 값
변환만 한다(호출자가 저장).

우선순위 낮은 값(pos_x/y, width, height 등 event_object_position의 위치 필드)은
열화상에 해당사항이 없어 `ThermalEventResult` 자체에는 포함하지 않는다 — 대신
`build_event_objects()`가 이 필드들을 명시적으로 None으로 채워
`lifecycle.EventObjectInput`을 만든다(`position.validate_position_required()`가
EQUIPMENT는 위치 없이도 허용한다).

event_object_position.measured_value 컬럼은 다른 이벤트 타입과 공유하는 컬럼이라
DB 레벨에서는 nullable이다(HIGH_TEMP가 아닌 이벤트는 항상 NULL). 그래서 "HIGH_TEMP
이벤트는 measured_value가 반드시 있어야 한다"는 제약은 DB CHECK 대신 이 모듈이
런타임에 검증한다(ThermalEventResult.__post_init__).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.db.models import Event
from app.services.event.lifecycle import EventObjectInput
from app.vision_ai.pipelines.thermal_camera.temperature_event import TemperatureResult

HIGH_TEMP_EVENT_TYPE_CODE = "HIGH_TEMP"
EQUIPMENT_OBJECT_TYPE_CODE = "EQUIPMENT"
ONGOING_EVENT_STATUS = "ONGOING"


@dataclass
class ThermalEventResult:
    """설비 이상 고온 이벤트 1건 (event + event_object + event_object_position 대응).

    event_object_position.measured_value에는 상한/하한 중 실제로 초과를 유발한
    값이 아니라 measured_max를 그대로 저장한다(설비 표면온도 감지 목적상 최고온도
    기준으로 통일).
    """

    event_type_code: str
    camera_id: int
    zone_id: int
    threshold_id: int
    event_status: str
    risk_level: str | None
    object_type_code: str
    measured_value: float
    detected_at: datetime

    def __post_init__(self) -> None:
        """measured_value NOT NULL 제약을 DB 대신 여기서 강제한다."""
        if self.measured_value is None:
            raise ValueError("HIGH_TEMP 이벤트는 measured_value 없이 생성할 수 없습니다.")


def build_event_result(
    camera_id: int, result: TemperatureResult, detected_at: datetime
) -> ThermalEventResult | None:
    """임계값을 초과하지 않았으면(exceeded=False) 이벤트를 만들지 않는다(None)."""
    if not result.exceeded:
        return None

    return ThermalEventResult(
        event_type_code=HIGH_TEMP_EVENT_TYPE_CODE,
        camera_id=camera_id,
        zone_id=result.zone_id,
        threshold_id=result.threshold_id,
        event_status=ONGOING_EVENT_STATUS,
        risk_level=None,
        object_type_code=EQUIPMENT_OBJECT_TYPE_CODE,
        measured_value=result.measured_max,
        detected_at=detected_at,
    )


def build_event_objects(
    result: ThermalEventResult, *, screen_width: int, screen_height: int
) -> list[EventObjectInput]:
    """`ThermalEventResult` 1건을 `lifecycle.create_or_update_event(objects=...)`에
    넘길 `EventObjectInput` 리스트로 바꾼다(슬롯 1개, EQUIPMENT).

    열화상은 추적된 바운딩박스가 없어 pos_x/pos_y/width/height는 항상 None이다
    (`object_type_code`가 EQUIPMENT면 `position.validate_position_required()`가
    이를 허용한다). `screen_width`/`screen_height`는 vision_ai 판정 결과에는 없는
    카메라 컨텍스트라 호출하는 쪽이 채워 넣는다 — `general_camera_formatter.
    build_event_objects()`와 동일한 책임 분리다.
    """
    return [
        EventObjectInput(
            object_type_code=result.object_type_code,
            pos_x=None,
            pos_y=None,
            width=None,
            height=None,
            screen_width=screen_width,
            screen_height=screen_height,
            measured_value=Decimal(str(result.measured_value)),
        )
    ]


def latest_measured_value(event: Event) -> Decimal | None:
    """이벤트의 EQUIPMENT 슬롯 중 가장 최근 위치 스냅샷의 `measured_value`를 반환한다."""
    for event_object in event.event_objects:
        if event_object.object_type_code != EQUIPMENT_OBJECT_TYPE_CODE:
            continue
        if not event_object.positions:
            continue
        latest = max(event_object.positions, key=lambda position: position.captured_at)
        return latest.measured_value
    return None
