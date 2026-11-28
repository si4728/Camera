"""임계값 설정(`threshold_setting`) API.

마크로버가 설비 표면온도 임계값을 전송하는 설정 API(POST)와, 관리자 화면이 현재/과거
설정을 조회하는 API(GET)를 제공한다. 값 변경은 항상 새 등록으로 처리되므로(이력 보존
패턴, `services/threshold/settings.py` 참고) 값 자체를 고치는 PATCH는 두지 않는다.
"""

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.db.models import ThresholdSetting
from app.db.session import get_db
from app.schemas.thresholds import ThresholdSettingCreate, ThresholdSettingRead
from app.services.threshold.settings import (
    create_threshold_setting,
    deactivate_threshold_setting,
    get_threshold_setting,
    list_threshold_settings,
)

router = APIRouter(prefix="/api/thresholds", tags=["thresholds"])


@router.post("", response_model=ThresholdSettingRead, status_code=status.HTTP_201_CREATED)
def create_threshold_setting_endpoint(
    payload: ThresholdSettingCreate, db: Session = Depends(get_db)
) -> ThresholdSetting:
    """마크로버가 보낸 임계값을 신규 등록한다.

    같은 적용 범위(camera_id·zone_id 조합)에서 기존에 활성 상태였던 설정은 값을
    고치지 않고 자동으로 비활성화되어 이력으로 남는다.
    """
    return create_threshold_setting(
        db,
        camera_id=payload.camera_id,
        zone_id=payload.zone_id,
        min_threshold_value=payload.min_threshold_value,
        max_threshold_value=payload.max_threshold_value,
        unit=payload.unit,
        is_active=payload.is_active,
    )


@router.get("", response_model=list[ThresholdSettingRead])
def list_threshold_settings_endpoint(
    camera_id: int | None = None,
    zone_id: int | None = None,
    is_active: bool | None = None,
    db: Session = Depends(get_db),
) -> list[ThresholdSetting]:
    """임계값 설정 목록을 조회한다(관리자 화면용). 최신 등록 건이 먼저 온다."""
    return list_threshold_settings(db, camera_id=camera_id, zone_id=zone_id, is_active=is_active)


@router.get("/{threshold_id}", response_model=ThresholdSettingRead)
def get_threshold_setting_endpoint(
    threshold_id: int, db: Session = Depends(get_db)
) -> ThresholdSetting:
    """임계값 설정 1건을 조회한다."""
    return get_threshold_setting(db, threshold_id)


@router.post("/{threshold_id}/deactivate", response_model=ThresholdSettingRead)
def deactivate_threshold_setting_endpoint(
    threshold_id: int, db: Session = Depends(get_db)
) -> ThresholdSetting:
    """임계값 설정을 값 교체 없이 비활성화한다(폐기).

    이 테이블은 이력 보존을 위해 하드 삭제를 지원하지 않으므로, 다른 리소스의
    `DELETE ... -> 204`와 달리 별도 액션 엔드포인트로 두고 비활성화된 행을 그대로
    200으로 반환한다.
    """
    return deactivate_threshold_setting(db, threshold_id)
