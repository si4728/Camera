"""일반 카메라 판정 결과(가상펜스/충돌위험/PPE 미착용/전도) → event_object 입력 변환.

모델이 낸 탐지 신뢰도는 `event_object_position.confidence_score`(numeric(5,4),
0~1 CHECK)에 기록되고 마크로버 이벤트의 OBJECTS[].CONFIDENCE로 나간다. float을
Decimal로 바로 넘기면 이진 부동소수 오차가 그대로 들어가 자리수 제약에 걸릴 수
있으므로, 소수점 4자리로 반올림한 뒤 문자열을 거쳐 Decimal로 변환한다.
"""

from __future__ import annotations

from decimal import Decimal

from app.services.event.lifecycle import EventObjectInput
from app.vision_ai.pipelines.general_camera.collision import CollisionResult
from app.vision_ai.pipelines.general_camera.detector import PPEDetection
from app.vision_ai.pipelines.general_camera.fall import FallResult
from app.vision_ai.pipelines.general_camera.intrusion import IntrusionResult

PERSON_OBJECT_TYPE_CODE = "PERSON"
FORKLIFT_OBJECT_TYPE_CODE = "FORKLIFT"

CLS_NAME_TO_OBJECT_TYPE_CODE: dict[str, str] = {
    "person": PERSON_OBJECT_TYPE_CODE,
    "forklift": FORKLIFT_OBJECT_TYPE_CODE,
}

# PPEDetector.unsafe_classes(위반 클래스명) -> event_type_code.
# 보호구를 미착용한 주체는 결국 "사람"이므로 event_object는 항상 PERSON으로
# 기록하고, "어떤 보호구를 미착용했는지"는 event_type_code로 구분한다.
PPE_CLS_NAME_TO_EVENT_TYPE_CODE: dict[str, str] = {
    "helmet_no_wear": "PPE_HELMET_MISSING",
    "belt_no_wear": "PPE_BELT_MISSING",
    "hook_not_connected": "PPE_HOOK_MISSING",
    "shoes_no_wear": "PPE_SHOES_MISSING",
}

#: confidence_score 컬럼이 numeric(5,4)이므로 소수점 4자리까지만 보관한다.
_CONFIDENCE_DECIMAL_PLACES = 4


def _object_type_code(cls_name: str) -> str:
    try:
        return CLS_NAME_TO_OBJECT_TYPE_CODE[cls_name]
    except KeyError as exc:
        raise ValueError(
            f"cls_name={cls_name!r}에 대응하는 object_type_code가 없습니다"
            "(CLS_NAME_TO_OBJECT_TYPE_CODE에 매핑을 추가하세요)."
        ) from exc


def ppe_event_type_code(cls_name: str) -> str:
    """PPE 위반 클래스명 -> event_type_code(PPE_HELMET_MISSING 등)."""
    try:
        return PPE_CLS_NAME_TO_EVENT_TYPE_CODE[cls_name]
    except KeyError as exc:
        raise ValueError(
            f"cls_name={cls_name!r}에 대응하는 event_type_code가 없습니다"
            "(PPE_CLS_NAME_TO_EVENT_TYPE_CODE에 매핑을 추가하세요)."
        ) from exc


def _to_confidence_score(conf: float | None) -> Decimal | None:
    """모델 신뢰도(float)를 confidence_score 컬럼에 넣을 Decimal로 변환한다.

    Decimal(float)은 0.83 -> 0.8300000000000000266... 처럼 이진 오차를 그대로
    옮기므로, 반올림 후 str을 거쳐 변환한다.
    """
    if conf is None:
        return None
    return Decimal(str(round(conf, _CONFIDENCE_DECIMAL_PLACES)))


def _xyxy_to_position(xyxy: list[float]) -> tuple[int, int, int, int]:
    """픽셀 좌표 xyxy(x1,y1,x2,y2)를 (pos_x, pos_y, width, height)로 변환한다(단순 산술)."""
    x1, y1, x2, y2 = xyxy
    return int(x1), int(y1), int(x2 - x1), int(y2 - y1)


def _normalized_to_pixel_xyxy(
    xyxy: list[float], screen_width: int, screen_height: int
) -> list[float]:
    """정규화(0~1) xyxy를 픽셀 좌표로 변환한다."""
    x1, y1, x2, y2 = xyxy
    return [x1 * screen_width, y1 * screen_height, x2 * screen_width, y2 * screen_height]


def _build_intrusion_event_objects(
    result: IntrusionResult, screen_width: int, screen_height: int
) -> list[EventObjectInput]:
    pixel_xyxy = _normalized_to_pixel_xyxy(result.xyxy, screen_width, screen_height)
    pos_x, pos_y, width, height = _xyxy_to_position(pixel_xyxy)
    return [
        EventObjectInput(
            object_type_code=_object_type_code(result.cls_name),
            pos_x=pos_x,
            pos_y=pos_y,
            width=width,
            height=height,
            screen_width=screen_width,
            screen_height=screen_height,
            confidence_score=_to_confidence_score(result.conf),
        )
    ]


def _build_collision_event_objects(
    result: CollisionResult, screen_width: int, screen_height: int
) -> list[EventObjectInput]:
    objects: list[EventObjectInput] = []
    for (_track_id, cls_name), xyxy, conf in (
        (result.object_a, result.xyxy_a, result.conf_a),
        (result.object_b, result.xyxy_b, result.conf_b),
    ):
        pixel_xyxy = _normalized_to_pixel_xyxy(xyxy, screen_width, screen_height)
        pos_x, pos_y, width, height = _xyxy_to_position(pixel_xyxy)
        objects.append(
            EventObjectInput(
                object_type_code=_object_type_code(cls_name),
                pos_x=pos_x,
                pos_y=pos_y,
                width=width,
                height=height,
                screen_width=screen_width,
                screen_height=screen_height,
                confidence_score=_to_confidence_score(conf),
            )
        )
    return objects


def _build_ppe_event_objects(
    detection: PPEDetection, screen_width: int, screen_height: int
) -> list[EventObjectInput]:
    pixel_xyxy = _normalized_to_pixel_xyxy(detection.xyxy, screen_width, screen_height)
    pos_x, pos_y, width, height = _xyxy_to_position(pixel_xyxy)
    return [
        EventObjectInput(
            object_type_code=PERSON_OBJECT_TYPE_CODE,
            pos_x=pos_x,
            pos_y=pos_y,
            width=width,
            height=height,
            screen_width=screen_width,
            screen_height=screen_height,
            confidence_score=_to_confidence_score(detection.conf),
        )
    ]


def _build_fall_event_objects(
    result: FallResult, screen_width: int, screen_height: int
) -> list[EventObjectInput]:
    pixel_xyxy = _normalized_to_pixel_xyxy(result.xyxy, screen_width, screen_height)
    pos_x, pos_y, width, height = _xyxy_to_position(pixel_xyxy)
    return [
        EventObjectInput(
            object_type_code=PERSON_OBJECT_TYPE_CODE,
            pos_x=pos_x,
            pos_y=pos_y,
            width=width,
            height=height,
            screen_width=screen_width,
            screen_height=screen_height,
            confidence_score=_to_confidence_score(result.conf),
        )
    ]


def build_event_objects(
    result: IntrusionResult | CollisionResult | PPEDetection | FallResult,
    *,
    screen_width: int,
    screen_height: int,
) -> list[EventObjectInput]:
    if isinstance(result, IntrusionResult):
        return _build_intrusion_event_objects(result, screen_width, screen_height)
    if isinstance(result, CollisionResult):
        return _build_collision_event_objects(result, screen_width, screen_height)
    if isinstance(result, PPEDetection):
        return _build_ppe_event_objects(result, screen_width, screen_height)
    if isinstance(result, FallResult):
        return _build_fall_event_objects(result, screen_width, screen_height)
    raise TypeError(f"지원하지 않는 판정 결과 타입입니다: {type(result)!r}")
