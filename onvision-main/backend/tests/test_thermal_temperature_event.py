"""`thermal_camera/temperature_event.py`(임계값 초과 판정) 동작 확인."""

from decimal import Decimal

from app.vision_ai.pipelines.thermal_camera.color_analysis import ZoneTemperatureResult
from app.vision_ai.pipelines.thermal_camera.temperature_event import (
    TemperatureEventChecker,
    ThresholdRange,
)

_ZONE_ID = 1
_THRESHOLD_ID = 10


def _checker() -> TemperatureEventChecker:
    return TemperatureEventChecker()


def test_returns_none_when_no_samples() -> None:
    threshold = ThresholdRange(
        _THRESHOLD_ID, min_threshold_value=None, max_threshold_value=Decimal("90")
    )
    area_result = ZoneTemperatureResult(max=None, min=None, sample_count=0)

    result = _checker().check(_ZONE_ID, threshold, area_result)

    assert result is None


def test_not_exceeded_when_within_range() -> None:
    threshold = ThresholdRange(
        _THRESHOLD_ID, min_threshold_value=None, max_threshold_value=Decimal("90")
    )
    area_result = ZoneTemperatureResult(max=80.0, min=70.0, sample_count=100)

    result = _checker().check(_ZONE_ID, threshold, area_result)

    assert result is not None
    assert result.exceeded is False
    assert result.exceeded_bound is None
    assert result.measured_max == 80.0
    assert result.measured_min == 70.0


def test_exceeds_max_only_threshold() -> None:
    threshold = ThresholdRange(
        _THRESHOLD_ID, min_threshold_value=None, max_threshold_value=Decimal("90")
    )
    area_result = ZoneTemperatureResult(max=95.0, min=85.0, sample_count=100)

    result = _checker().check(_ZONE_ID, threshold, area_result)

    assert result is not None
    assert result.exceeded is True
    assert result.exceeded_bound == "MAX"


def test_exceeds_min_only_threshold() -> None:
    threshold = ThresholdRange(
        _THRESHOLD_ID, min_threshold_value=Decimal("10"), max_threshold_value=None
    )
    area_result = ZoneTemperatureResult(max=8.0, min=5.0, sample_count=100)

    result = _checker().check(_ZONE_ID, threshold, area_result)

    assert result is not None
    assert result.exceeded is True
    assert result.exceeded_bound == "MIN"


def test_both_thresholds_set_max_takes_priority_when_both_violated() -> None:
    """min/max 둘 다 설정된 상태에서 동시에 위반되면(편차가 큰 구역) MAX를 우선한다."""
    threshold = ThresholdRange(
        _THRESHOLD_ID, min_threshold_value=Decimal("10"), max_threshold_value=Decimal("90")
    )
    area_result = ZoneTemperatureResult(max=95.0, min=5.0, sample_count=100)

    result = _checker().check(_ZONE_ID, threshold, area_result)

    assert result is not None
    assert result.exceeded is True
    assert result.exceeded_bound == "MAX"


def test_both_thresholds_set_min_violation_detected_when_max_not_violated() -> None:
    threshold = ThresholdRange(
        _THRESHOLD_ID, min_threshold_value=Decimal("10"), max_threshold_value=Decimal("90")
    )
    area_result = ZoneTemperatureResult(max=50.0, min=5.0, sample_count=100)

    result = _checker().check(_ZONE_ID, threshold, area_result)

    assert result is not None
    assert result.exceeded is True
    assert result.exceeded_bound == "MIN"
