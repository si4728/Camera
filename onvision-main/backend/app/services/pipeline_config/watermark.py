"""카메라 1대의 감지 설정(zone/zone_event_type/threshold_setting)이 가장 최근 언제
바뀌었는지 계산한다.

오케스트레이션 루프가 이 값을 캐시해두고, 이전에 본 값보다 최신이면 그때만
`build_general_camera_config()`/`build_thermal_camera_config()`를 다시 실행해서
매 프레임 DB를 다시 조회하지 않도록 하기 위한 용도다.

`event_type.is_active`(전역 스위치)는 이 워터마크에 포함되지 않는다 — `EventType`에는
`updated_at` 컬럼 자체가 없다("평소 false, 현장 점검/검증 시에만" 담당자가 토글하는
드문 값이라 스키마에 없다). 그래서 이 값만 보고는 전역 스위치 변경을 감지하지 못한다 —
`is_active`를 바꾼 뒤에는 오케스트레이션 루프(`services.orchestration.*_loop`)를
재시작해야 반영된다. 드물게 발생하는 수동 토글이라 재시작을 요구하는 편이
매 프레임/주기마다 전체 재조립하는 것보다 합리적인 트레이드오프로 판단했다.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError
from app.db.models import Camera, ThresholdSetting, Zone, ZoneEventType


def get_camera_config_watermark(db: Session, camera_id: int) -> datetime:
    """카메라 자신 + 그 카메라에 속한 zone/zone_event_type/threshold_setting 중
    가장 최근 `updated_at`을 반환한다.
    """
    camera = db.get(Camera, camera_id)
    if camera is None:
        raise NotFoundError(f"camera_id={camera_id} not found")

    zone_ids = [
        zone_id
        for (zone_id,) in db.execute(select(Zone.zone_id).where(Zone.camera_id == camera_id)).all()
    ]

    candidates: list[datetime] = [camera.updated_at]

    zone_max = db.execute(
        select(func.max(Zone.updated_at)).where(Zone.camera_id == camera_id)
    ).scalar_one()
    if zone_max is not None:
        candidates.append(zone_max)

    if zone_ids:
        mapping_max = db.execute(
            select(func.max(ZoneEventType.updated_at)).where(ZoneEventType.zone_id.in_(zone_ids))
        ).scalar_one()
        if mapping_max is not None:
            candidates.append(mapping_max)

    threshold_max = db.execute(
        select(func.max(ThresholdSetting.updated_at)).where(
            or_(
                ThresholdSetting.camera_id == camera_id,
                ThresholdSetting.zone_id.in_(zone_ids),
            )
        )
    ).scalar_one()
    if threshold_max is not None:
        candidates.append(threshold_max)

    return max(candidates)
