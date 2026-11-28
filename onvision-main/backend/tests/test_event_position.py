"""`app/services/event/position.py`(위치 필드 검증) 동작 확인."""

import pytest

from app.core.exceptions import BusinessRuleViolationError
from app.services.event.position import (
    DOOR_OBJECT_TYPE_CODE,
    EQUIPMENT_OBJECT_TYPE_CODE,
    POSITION_OPTIONAL_OBJECT_TYPE_CODES,
    validate_position_required,
)

_COMPLETE_POSITION = {"pos_x": 10, "pos_y": 20, "width": 30, "height": 40}


@pytest.mark.parametrize("object_type_code", sorted(POSITION_OPTIONAL_OBJECT_TYPE_CODES))
def test_position_optional_types_allow_all_missing_position_fields(object_type_code: str) -> None:
    validate_position_required(
        object_type_code, pos_x=None, pos_y=None, width=None, height=None
    )


@pytest.mark.parametrize("object_type_code", sorted(POSITION_OPTIONAL_OBJECT_TYPE_CODES))
def test_position_optional_types_allow_complete_position_fields_too(
    object_type_code: str,
) -> None:
    validate_position_required(object_type_code, **_COMPLETE_POSITION)


@pytest.mark.parametrize("object_type_code", ["PERSON", "FORKLIFT"])
def test_non_optional_types_require_all_position_fields(object_type_code: str) -> None:
    validate_position_required(object_type_code, **_COMPLETE_POSITION)


@pytest.mark.parametrize("missing_field", ["pos_x", "pos_y", "width", "height"])
def test_non_optional_types_reject_when_any_field_missing(missing_field: str) -> None:
    fields = dict(_COMPLETE_POSITION)
    fields[missing_field] = None

    with pytest.raises(BusinessRuleViolationError):
        validate_position_required("PERSON", **fields)


def test_door_and_equipment_are_the_position_optional_types() -> None:
    """의도 문서화: 좌표 없이 이벤트를 만들 수 있는 타입은 EQUIPMENT/DOOR뿐이다."""
    assert POSITION_OPTIONAL_OBJECT_TYPE_CODES == {
        EQUIPMENT_OBJECT_TYPE_CODE,
        DOOR_OBJECT_TYPE_CODE,
    }
