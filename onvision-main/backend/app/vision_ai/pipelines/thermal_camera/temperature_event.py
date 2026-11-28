"""열화상 임계값(threshold_setting) 초과 여부 판정.

호출자(app.services.threshold 등)가 이미 조회한 zone/threshold 값을 ThresholdRange로 
넘겨주면, 이 모듈은 순수하게 비교 판정만 수행하고 결과 객체를 반환.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.vision_ai.pipelines.thermal_camera.color_analysis import ZoneTemperatureResult


@dataclass
class ThresholdRange:
    """판정에 필요한 임계값 정보 (threshold_setting 행에서 추출).

    min/max 둘 다 optional이며 최소 하나는 값이 있음이 DB 제약으로 보장된다
    (chk_threshold_setting_min_or_max_required).
    """

    threshold_id: int
    min_threshold_value: Decimal | None
    max_threshold_value: Decimal | None


@dataclass
class TemperatureResult:
    """구역 하나에 대한 임계값 판정 결과."""

    zone_id: int
    threshold_id: int
    measured_max: float
    measured_min: float
    exceeded: bool
    exceeded_bound: str | None  # "MIN" | "MAX" | None


class TemperatureEventChecker:
    """구역별 측정 온도를 threshold_setting 범위와 비교한다."""

    def check(
        self,
        zone_id: int,
        threshold: ThresholdRange,
        area_result: ZoneTemperatureResult,
    ) -> TemperatureResult | None:
        """측정값이 없으면(구역 내 샘플 0건) None.

        그 외에는 초과 여부와 무관하게 결과를 반환한다.
        """
        if area_result.sample_count == 0:
            return None

        exceeded = False
        exceeded_bound: str | None = None

        if (
            threshold.max_threshold_value is not None
            and area_result.max >= float(threshold.max_threshold_value)
        ):
            exceeded = True
            exceeded_bound = "MAX"
        elif (
            threshold.min_threshold_value is not None
            and area_result.min < float(threshold.min_threshold_value)
        ):
            exceeded = True
            exceeded_bound = "MIN"

        return TemperatureResult(
            zone_id=zone_id,
            threshold_id=threshold.threshold_id,
            measured_max=area_result.max,
            measured_min=area_result.min,
            exceeded=exceeded,
            exceeded_bound=exceeded_bound,
        )
