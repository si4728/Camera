"""구역-감지기능 매핑(zone_event_type) 및 가상펜스 경고 판정 마진(warning_margin_px) 설정 서비스"""

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessRuleViolationError, ConflictError, NotFoundError
from app.core.logging import get_logger
from app.db.models import EventType, ZoneEventType
from app.services.zone.polygon import get_zone

logger = get_logger(__name__)

#: warning_margin_px에 값을 넣을 수 있는 이벤트 유형. 지금은 가상펜스 하나뿐이다(DB 설계서
#: 4.5절: "warning_margin_px는 event_type_code=VIRTUAL_FENCE인 행에서만 값이 있어야 하고,
#: 그 외에는 NULL이어야 한다").
MARGIN_ELIGIBLE_EVENT_TYPE_CODES = frozenset({"VIRTUAL_FENCE"})


class _Unset:
    """`update_zone_event_type`에서 "값을 변경하지 않음"을 표현하는 sentinel.

    `warning_margin_px`는 `None`(마진 해제)도 유효한 값이라, 생략(변경하지 않음)과 명시적
    `None` 지정(해제)을 구분하려면 파라미터 기본값으로 `None`을 쓸 수 없다.
    """


#: 공개 sentinel — API 계층(`app/api/zones.py`)이 "요청 본문에 이 필드가 없었다"는 것을
#: `update_zone_event_type(warning_margin_px=UNSET)`로 그대로 전달할 때 쓴다.
UNSET = _Unset()


# --- 마진 값 검증 -------------------------------------------------------------


def validate_warning_margin_px(event_type_code: str, warning_margin_px: int | None) -> int | None:
    """`warning_margin_px` 값이 업무 규칙을 지키는지 검증하고 그대로 돌려준다.

    검증 규칙(위반 시 `BusinessRuleViolationError` → 422):

    1. `MARGIN_ELIGIBLE_EVENT_TYPE_CODES`에 속하지 않는 이벤트 유형에는 값을 줄 수 없다
       (예: HIGH_TEMP 매핑에 warning_margin_px 지정).
    2. 값을 준다면 0보다 커야 한다 — DB의 `chk_zone_event_type_margin_positive` CHECK와
       동일한 규칙을 앞단에서 먼저 검증해 DB 오류 대신 422로 응답한다.

    `None`은 이벤트 유형과 무관하게 항상 허용한다(마진 미설정 상태).
    """
    if warning_margin_px is None:
        return None

    if event_type_code not in MARGIN_ELIGIBLE_EVENT_TYPE_CODES:
        raise BusinessRuleViolationError(
            f"warning_margin_px는 {sorted(MARGIN_ELIGIBLE_EVENT_TYPE_CODES)} 매핑에만 설정할 "
            f"수 있습니다(입력: event_type_code={event_type_code})."
        )

    if warning_margin_px <= 0:
        raise BusinessRuleViolationError(
            f"warning_margin_px는 0보다 커야 합니다(입력: {warning_margin_px})."
        )

    return warning_margin_px


# --- 조회 ----------------------------------------------------------------------


def _get_event_type_or_404(db: Session, event_type_code: str) -> EventType:
    event_type = db.get(EventType, event_type_code)
    if event_type is None:
        raise NotFoundError(f"event_type_code={event_type_code} not found")
    return event_type


def get_zone_event_type(db: Session, zone_id: int, event_type_code: str) -> ZoneEventType:
    """구역-감지기능 매핑 1건을 조회한다. 없으면 `NotFoundError`(404)."""
    mapping = db.get(ZoneEventType, (zone_id, event_type_code))
    if mapping is None:
        raise NotFoundError(
            f"zone_id={zone_id}, event_type_code={event_type_code} 매핑을 찾을 수 없습니다."
        )
    return mapping


def list_zone_event_types(
    db: Session,
    *,
    zone_id: int | None = None,
    event_type_code: str | None = None,
    is_active: bool | None = None,
) -> list[ZoneEventType]:
    """구역-감지기능 매핑 목록을 조회한다."""
    stmt = select(ZoneEventType).order_by(ZoneEventType.zone_id, ZoneEventType.event_type_code)
    if zone_id is not None:
        stmt = stmt.where(ZoneEventType.zone_id == zone_id)
    if event_type_code is not None:
        stmt = stmt.where(ZoneEventType.event_type_code == event_type_code)
    if is_active is not None:
        stmt = stmt.where(ZoneEventType.is_active == is_active)
    return list(db.execute(stmt).scalars().all())


# --- 등록/수정/삭제 ------------------------------------------------------------


def create_zone_event_type(
    db: Session,
    *,
    zone_id: int,
    event_type_code: str,
    warning_margin_px: int | None = None,
    is_active: bool = True,
) -> ZoneEventType:
    """구역에 감지기능을 매핑하고(필요하면) 경고 마진을 함께 설정한다.

    같은 구역에 같은 감지기능을 중복 등록하면(복합 PK `(zone_id, event_type_code)` 위반)
    `ConflictError`(409)로 변환한다 — 이미 매핑이 있다면 새로 만들지 말고
    `update_zone_event_type`으로 마진/on-off를 바꿔야 한다.
    """
    get_zone(db, zone_id)
    _get_event_type_or_404(db, event_type_code)
    validated_margin = validate_warning_margin_px(event_type_code, warning_margin_px)

    mapping = ZoneEventType(
        zone_id=zone_id,
        event_type_code=event_type_code,
        warning_margin_px=validated_margin,
        is_active=is_active,
    )
    db.add(mapping)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            f"zone_id={zone_id}, event_type_code={event_type_code} 매핑이 이미 존재합니다."
        ) from exc
    db.refresh(mapping)
    logger.info(
        "구역-감지기능 매핑 생성: zone_id=%s, event_type_code=%s, warning_margin_px=%s, "
        "is_active=%s",
        zone_id,
        event_type_code,
        mapping.warning_margin_px,
        mapping.is_active,
    )
    return mapping


def update_zone_event_type(
    db: Session,
    zone_id: int,
    event_type_code: str,
    *,
    warning_margin_px: int | None | _Unset = UNSET,
    is_active: bool | None = None,
) -> ZoneEventType:
    """구역-감지기능 매핑을 부분 수정한다.

    `warning_margin_px`는 기본값(`UNSET`, 생략)이면 변경하지 않고, 명시적으로 `None`을
    넘기면 마진을 해제한다(값을 지운다). `is_active`는 `None`이면 변경하지 않는다 — 이
    컬럼은 NOT NULL이라 "변경 안 함"과 "False로 설정"을 `None`으로 구분해도 모호하지
    않다.
    """
    mapping = get_zone_event_type(db, zone_id, event_type_code)

    if warning_margin_px is not UNSET:
        mapping.warning_margin_px = validate_warning_margin_px(event_type_code, warning_margin_px)
    if is_active is not None:
        mapping.is_active = is_active

    db.commit()
    db.refresh(mapping)
    logger.info(
        "구역-감지기능 매핑 수정: zone_id=%s, event_type_code=%s, warning_margin_px=%s, "
        "is_active=%s",
        zone_id,
        event_type_code,
        mapping.warning_margin_px,
        mapping.is_active,
    )
    return mapping


def delete_zone_event_type(db: Session, zone_id: int, event_type_code: str) -> None:
    """구역-감지기능 매핑을 삭제한다.

    이 테이블은 다른 어떤 테이블에서도 FK로 참조되지 않아(ER 다이어그램 참고) 삭제가
    항상 가능하다. 다만 설정(마진 등)을 보존한 채 일시적으로 끄고 싶다면 삭제 대신
    `update_zone_event_type(..., is_active=False)`를 쓰는 것이 DB 설계서가 권장하는
    방식이다 — 행 삭제(구조적 제외)와 `is_active=False`(일시적 비활성화)는 의미가
    다르다.
    """
    get_zone_event_type(db, zone_id, event_type_code)
    db.execute(
        delete(ZoneEventType).where(
            ZoneEventType.zone_id == zone_id,
            ZoneEventType.event_type_code == event_type_code,
        )
    )
    db.commit()
    logger.info("구역-감지기능 매핑 삭제: zone_id=%s, event_type_code=%s", zone_id, event_type_code)
