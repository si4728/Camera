"""마크로버 API 수신값 저장 서비스 (`threshold_setting`, is_active 이력 보존 패턴).

테이블은 하드 UPDATE/DELETE를 하지 않는다 — 값이 바뀌어도 과거 임계값을 이력으로 남기기
위해 `is_active` 플래그로만 비활성화한다.

1. `create_threshold_setting` — 마크로버가 새 값을 보낼 때마다 항상 새 행으로
   저장한다. 같은 적용 범위(camera_id, zone_id 조합이 정확히 일치)에서 활성 상태였던
   기존 값이 있으면, 그 값을 고치지 않고 `is_active=False`로 전환해 이력을 남긴 뒤
   새 값을 별도 행으로 추가한다("대체" = 비활성화 + 신규 등록).
2. `deactivate_threshold_setting` — 값 교체 없이 임계값 감시 자체를 끄고 싶을 때
   (예: 설비 철거) 쓴다. 이 테이블에는 "구조적 삭제"라는 개념이 없으므로(하드 삭제
   금지) 이 함수가 zone/camera의 `delete_*`에 대응하는 유일한 "제거" 동작이다.
"""

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessRuleViolationError, NotFoundError
from app.core.logging import get_logger
from app.db.models import Camera, ThresholdSetting, Zone

logger = get_logger(__name__)

#: 카메라(열화상)가 측정 가능한 온도 범위(℃)
CAMERA_MEASURABLE_MIN_TEMPERATURE = Decimal("-20")
CAMERA_MEASURABLE_MAX_TEMPERATURE = Decimal("150")

# --- 정합성/값 검증 -------------------------------------------------------------


def _get_camera_or_404(db: Session, camera_id: int) -> Camera:
    camera = db.get(Camera, camera_id)
    if camera is None:
        raise NotFoundError(f"camera_id={camera_id} not found")
    return camera


def _get_zone_or_404(db: Session, zone_id: int) -> Zone:
    zone = db.get(Zone, zone_id)
    if zone is None:
        raise NotFoundError(f"zone_id={zone_id} not found")
    return zone


def validate_camera_zone_consistency(
    db: Session, camera_id: int | None, zone_id: int | None
) -> tuple[Camera | None, Zone | None]:
    """`camera_id`/`zone_id`가 각각 존재하는지 확인하고, 둘 다 있으면 같은 카메라를
    가리키는지 검증한다."""
    camera = _get_camera_or_404(db, camera_id) if camera_id is not None else None
    zone = _get_zone_or_404(db, zone_id) if zone_id is not None else None

    if camera is not None and zone is not None and zone.camera_id != camera.camera_id:
        raise BusinessRuleViolationError(
            f"zone_id={zone_id}는 camera_id={zone.camera_id}에 속해 있어 요청한 "
            f"camera_id={camera_id}와 일치하지 않습니다."
        )
    return camera, zone


def validate_threshold_range(
    min_threshold_value: Decimal | None, max_threshold_value: Decimal | None
) -> None:
    """`min_threshold_value`/`max_threshold_value` 업무 규칙을 검증한다.

    1. 둘 중 최소 하나는 값이 있어야 한다(둘 다 NULL이면 임계값 자체가 없는 것과
       같아 의미가 없다).
    2. 둘 다 값이 있으면 `min <= max`여야 한다.
    """
    if min_threshold_value is None and max_threshold_value is None:
        raise BusinessRuleViolationError(
            "min_threshold_value/max_threshold_value 중 최소 하나는 값이 있어야 합니다."
        )
    if (
        min_threshold_value is not None
        and max_threshold_value is not None
        and min_threshold_value > max_threshold_value
    ):
        raise BusinessRuleViolationError(
            f"min_threshold_value({min_threshold_value})는 "
            f"max_threshold_value({max_threshold_value})보다 클 수 없습니다."
        )


def validate_threshold_camera_range(
    min_threshold_value: Decimal | None, max_threshold_value: Decimal | None
) -> None:
    """min/max 값이 카메라가 측정 가능한 범위(`CAMERA_MEASURABLE_MIN/MAX_TEMPERATURE`,
    -20~150℃) 안에 있는지 검증한다."""
    for label, value in (
        ("min_threshold_value", min_threshold_value),
        ("max_threshold_value", max_threshold_value),
    ):
        if value is None:
            continue
        if not (CAMERA_MEASURABLE_MIN_TEMPERATURE <= value <= CAMERA_MEASURABLE_MAX_TEMPERATURE):
            raise BusinessRuleViolationError(
                f"{label}({value})는 카메라 측정 가능 범위"
                f"({CAMERA_MEASURABLE_MIN_TEMPERATURE}~{CAMERA_MEASURABLE_MAX_TEMPERATURE}℃)를 "
                "벗어났습니다."
            )


# --- 조회 ----------------------------------------------------------------------


def get_threshold_setting(db: Session, threshold_id: int) -> ThresholdSetting:
    """임계값 설정 1건을 조회한다."""
    threshold = db.get(ThresholdSetting, threshold_id)
    if threshold is None:
        raise NotFoundError(f"threshold_id={threshold_id} not found")
    return threshold


def list_threshold_settings(
    db: Session,
    *,
    camera_id: int | None = None,
    zone_id: int | None = None,
    is_active: bool | None = None,
) -> list[ThresholdSetting]:
    """임계값 설정 목록을 조회한다(관리자 화면용)."""
    stmt = select(ThresholdSetting).order_by(ThresholdSetting.threshold_id.desc())
    if camera_id is not None:
        stmt = stmt.where(ThresholdSetting.camera_id == camera_id)
    if zone_id is not None:
        stmt = stmt.where(ThresholdSetting.zone_id == zone_id)
    if is_active is not None:
        stmt = stmt.where(ThresholdSetting.is_active == is_active)
    return list(db.execute(stmt).scalars().all())


# --- 등록/비활성화 --------------------------------------------------------------


def create_threshold_setting(
    db: Session,
    *,
    camera_id: int | None,
    zone_id: int | None,
    min_threshold_value: Decimal | None,
    max_threshold_value: Decimal | None,
    unit: str,
    is_active: bool = True,
) -> ThresholdSetting:
    """마크로버 API가 보낸 임계값을 새 행으로 저장한다(이력 보존 패턴)."""
    validate_camera_zone_consistency(db, camera_id, zone_id)
    validate_threshold_range(min_threshold_value, max_threshold_value)
    validate_threshold_camera_range(min_threshold_value, max_threshold_value)

    superseded_ids: list[int] = []
    if is_active:
        superseded_stmt = select(ThresholdSetting).where(
            ThresholdSetting.camera_id == camera_id,
            ThresholdSetting.zone_id == zone_id,
            ThresholdSetting.is_active.is_(True),
        )
        for previous in db.execute(superseded_stmt).scalars().all():
            previous.is_active = False
            superseded_ids.append(previous.threshold_id)

    threshold = ThresholdSetting(
        camera_id=camera_id,
        zone_id=zone_id,
        min_threshold_value=min_threshold_value,
        max_threshold_value=max_threshold_value,
        unit=unit,
        is_active=is_active,
    )
    db.add(threshold)
    db.commit()
    db.refresh(threshold)
    logger.info(
        "임계값 생성: threshold_id=%s, camera_id=%s, zone_id=%s, min=%s, max=%s, unit=%s, "
        "is_active=%s, superseded=%s",
        threshold.threshold_id,
        camera_id,
        zone_id,
        min_threshold_value,
        max_threshold_value,
        unit,
        is_active,
        superseded_ids,
    )
    return threshold


def deactivate_threshold_setting(db: Session, threshold_id: int) -> ThresholdSetting:
    """임계값 설정을 값 교체 없이 비활성화한다(폐기).

    이 테이블은 이력 보존을 위해 하드 삭제를 지원하지 않으므로, camera/zone의
    `delete_*`와 달리 행을 지우지 않고 `is_active=False`로 전환하기만 한다. 이미
    비활성 상태인 설정에 다시 호출해도 멱등하게 동작한다.
    """
    threshold = get_threshold_setting(db, threshold_id)
    threshold.is_active = False
    db.commit()
    db.refresh(threshold)
    logger.info("임계값 비활성화: threshold_id=%s", threshold_id)
    return threshold
