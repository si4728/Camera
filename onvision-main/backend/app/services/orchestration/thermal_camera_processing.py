"""열화상 카메라(HIGH_TEMP) 프레임 1장을 판정 → 저장 → 전송까지 처리한다.

`color_analysis.ColorTemperatureEstimator`(구역별 온도 추정) + `colorbar_range.
ColorbarRangeReader`(컬러바 OCR) + `temperature_event.TemperatureEventChecker`(임계값
판정)를 순서대로 돌려서, 초과한 구역이 있으면:

1. `thermal_camera_formatter.build_event_result()`로 `ThermalEventResult` 생성
2. `build_event_objects()`로 `EventObjectInput` 리스트로 변환
3. `lifecycle.create_or_update_event()`로 저장(신규/갱신 여부는 `is_new`로 판단)
4. `lifecycle.should_send_notification()`으로 `event_type.notify_interval_sec` 간격을
   확인해, 신규(START)거나 간격이 지난 재감지(ONGOING)일 때만
   `markrover_client.send_thermal_event()`로 전송하고 `lifecycle.mark_notified()`로
   마지막 알림 시각을 갱신한다 — 매 프레임마다 무조건 보내지 않는다.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import numpy as np
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.models import Camera
from app.services.event.lifecycle import (
    create_or_update_event,
    mark_notified,
    should_send_notification,
)
from app.services.event.markrover_client import send_thermal_event
from app.services.event.thermal_camera_formatter import build_event_objects, build_event_result
from app.services.pipeline_config.thermal_camera import ThermalZoneConfig
from app.vision_ai.pipelines.thermal_camera.color_analysis import ColorTemperatureEstimator
from app.vision_ai.pipelines.thermal_camera.colorbar_range import ColorbarRange, ColorbarRangeReader
from app.vision_ai.pipelines.thermal_camera.temperature_event import TemperatureEventChecker

logger = get_logger(__name__)


def _handle_zone(
    db: Session,
    camera: Camera,
    zone_config: ThermalZoneConfig,
    estimator: ColorTemperatureEstimator,
    checker: TemperatureEventChecker,
    frame: np.ndarray,
    colorbar_range: ColorbarRange,
    detected_at: datetime,
) -> None:
    area_result = estimator.estimate_zone_temperature(
        frame, zone_config.polygon_points, colorbar_range
    )
    temperature_result = checker.check(zone_config.zone_id, zone_config.threshold, area_result)

    # 임계값 조정용 진단 로그(DEBUG). 초과하지 않은 구역은 이벤트가 안 남아서
    # 지금 몇 도로 읽히고 있는지 볼 방법이 없다.
    logger.debug(
        "열화상 구역: zone_id=%s, 측정 max=%s min=%s (샘플 %d px), 임계 %s~%s -> %s",
        zone_config.zone_id,
        area_result.max,
        area_result.min,
        area_result.sample_count,
        zone_config.threshold.min_threshold_value,
        zone_config.threshold.max_threshold_value,
        "초과(이벤트)" if temperature_result is not None else "정상",
    )

    if temperature_result is None:
        return

    event_result = build_event_result(camera.camera_id, temperature_result, detected_at)
    if event_result is None:
        return

    objects = build_event_objects(
        event_result,
        screen_width=zone_config.screen_width,
        screen_height=zone_config.screen_height,
    )
    event, is_new = create_or_update_event(
        db,
        event_type_code=event_result.event_type_code,
        camera_id=event_result.camera_id,
        zone_id=event_result.zone_id,
        threshold_id=event_result.threshold_id,
        detected_at=event_result.detected_at,
        risk_level=event_result.risk_level,
        objects=objects,
    )
    if should_send_notification(event, at=event_result.detected_at, is_new=is_new):
        result = send_thermal_event(
            db,
            event,
            "START" if is_new else "ONGOING",
            event_val=Decimal(str(event_result.measured_value)),
        )
        if result is not None:
            mark_notified(db, event, event_result.detected_at)


def process_thermal_camera_frame(
    db: Session,
    *,
    camera: Camera,
    frame: np.ndarray,
    zone_configs: list[ThermalZoneConfig],
    estimator: ColorTemperatureEstimator,
    colorbar_reader: ColorbarRangeReader,
    checker: TemperatureEventChecker,
    detected_at: datetime,
) -> None:
    """프레임 1장에 대해 구역별 온도를 추정하고, 임계값을 초과한 구역만 저장·전송한다.

    컬러바 OCR(`colorbar_reader.read()`)은 프레임당 한 번만 수행한다 —
    `color_analysis.py` 문서 그대로, 구역이 여러 개라도 같은 프레임 안에서는 컬러바
    범위가 하나이기 때문이다(PaddleOCR 추론 비용 절약). OCR이 실패하면(라벨을 못
    읽음) 이번 프레임 전체를 건너뛴다 — 다음 프레임에서 다시 시도한다.
    """
    colorbar_range = colorbar_reader.read(frame)
    if colorbar_range is None:
        # THERMAL_OCR_MIN_SCORE를 너무 높이면 이 경고가 잦아진다(판독 자체는 됐는데
        # score가 낮아 버려지는 경우도 포함).
        logger.warning("컬러바 OCR 실패, 이번 프레임 건너뜀: camera_id=%s", camera.camera_id)
        return

    logger.debug(
        "열화상 프레임: camera_id=%s, 컬러바 %s~%s도, 구역 %d개",
        camera.camera_id,
        colorbar_range.min_temperature_c,
        colorbar_range.max_temperature_c,
        len(zone_configs),
    )

    for zone_config in zone_configs:
        try:
            _handle_zone(
                db, camera, zone_config, estimator, checker, frame, colorbar_range, detected_at
            )
        except Exception:  # noqa: BLE001 - 한 구역 실패가 나머지 구역 처리까지 막으면 안 됨
            db.rollback()
            logger.exception(
                "HIGH_TEMP 이벤트 처리 실패: camera_id=%s, zone_id=%s",
                camera.camera_id,
                zone_config.zone_id,
            )
