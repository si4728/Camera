"""event_object_position 위치 필드(pos_x/pos_y/width/height) 검증.

pos_x/pos_y/width/height는 DB 레벨에서는 nullable이다 — 열화상(EQUIPMENT), 문
개폐(DOOR)처럼 추적된 바운딩박스가 없는 이벤트 타입과 컬럼을 공유하기 때문이다.
하지만 일반 카메라 기반 감지(PERSON/FORKLIFT 등 좌표 없는 타입 이외
object_type_code)는 항상 위치 값이 있어야 한다.

DOOR는 마커가 검출되지 않아도(가려짐 등, fail-open 정책) OPEN으로 판정할 수
있어 위치가 항상 있다고 보장할 수 없다 — 그래서 EQUIPMENT와 마찬가지로 위치
없이 이벤트를 생성할 수 있게 한다(door_formatter.py 참고).

이 제약은 event_object(다른 테이블)의 object_type_code를 봐야 판단할 수 있어
순수 CHECK 제약으로 표현할 수 없다 — app.services.threshold.settings의
validate_camera_zone_consistency와 같은 방식으로, 여기서 애플리케이션
레벨에 강제한다.
"""

from __future__ import annotations

from app.core.exceptions import BusinessRuleViolationError

EQUIPMENT_OBJECT_TYPE_CODE = "EQUIPMENT"
DOOR_OBJECT_TYPE_CODE = "DOOR"

#: 위치(pos_x/pos_y/width/height) 없이 이벤트를 생성할 수 있는 object_type_code.
POSITION_OPTIONAL_OBJECT_TYPE_CODES = frozenset(
    {EQUIPMENT_OBJECT_TYPE_CODE, DOOR_OBJECT_TYPE_CODE}
)


def validate_position_required(
    object_type_code: str,
    *,
    pos_x: int | None,
    pos_y: int | None,
    width: int | None,
    height: int | None,
) -> None:
    """EQUIPMENT/DOOR가 아니면 pos_x/pos_y/width/height가 모두 있어야 한다."""
    if object_type_code in POSITION_OPTIONAL_OBJECT_TYPE_CODES:
        return

    if pos_x is None or pos_y is None or width is None or height is None:
        raise BusinessRuleViolationError(
            f"object_type_code={object_type_code}는 pos_x/pos_y/width/height가 모두 "
            "있어야 합니다(EQUIPMENT/DOOR만 위치 없이 이벤트를 생성할 수 있습니다)."
        )
