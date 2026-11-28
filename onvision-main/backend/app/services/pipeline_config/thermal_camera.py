"""열화상 카메라(HIGH_TEMP) 판정에 필요한 DB 설정을 vision_ai 파이프라인이 요구하는
모양으로 조립한다.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.db.models import Camera
from app.services.event.lifecycle import is_event_type_enabled
from app.services.threshold.settings import list_threshold_settings
from app.services.zone.polygon import list_zones
from app.vision_ai.pipelines.thermal_camera.temperature_event import ThresholdRange

HIGH_TEMP_EVENT_TYPE_CODE = "HIGH_TEMP"


@dataclass
class ThermalZoneConfig:
    """열화상 구역 1개에 대해 온도 판정에 필요한 설정 한 벌."""

    zone_id: int
    polygon_points: list[dict]
    screen_width: int
    screen_height: int
    threshold: ThresholdRange


def build_thermal_camera_config(db: Session, camera: Camera) -> list[ThermalZoneConfig]:
    """카메라 1대(열화상)의 활성 구역 중 HIGH_TEMP가 켜져 있고 활성 임계값 설정이 있는
    구역만 골라 반환한다.
    """
    if camera.camera_type != "THERMAL":
        raise ValueError(f"THERMAL 카메라가 아닙니다(camera_id={camera.camera_id}).")

    configs: list[ThermalZoneConfig] = []
    for zone in list_zones(db, camera_id=camera.camera_id, is_active=True):
        if not is_event_type_enabled(db, HIGH_TEMP_EVENT_TYPE_CODE, zone_id=zone.zone_id):
            continue

        active_thresholds = list_threshold_settings(db, zone_id=zone.zone_id, is_active=True)
        if not active_thresholds:
            continue
        threshold = max(active_thresholds, key=lambda t: t.threshold_id)

        configs.append(
            ThermalZoneConfig(
                zone_id=zone.zone_id,
                polygon_points=zone.polygon_points,
                screen_width=zone.screen_width,
                screen_height=zone.screen_height,
                threshold=ThresholdRange(
                    threshold_id=threshold.threshold_id,
                    min_threshold_value=threshold.min_threshold_value,
                    max_threshold_value=threshold.max_threshold_value,
                ),
            )
        )

    return configs
