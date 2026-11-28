"""컬러맵 기반 열화상 온도 추정.

컬러맵(iron_red)은 고정 팔레트를 쓰지만, 온도 표시 범위(최저/최고)는 실제
장비 확인 결과 프레임마다 오토레인지되므로(colorbar_range.py 참고) 고정 상수로
둘 수 없다. 이 클래스는 그 범위를 스스로 읽지 않고, 호출자가 프레임당 한 번
OCR로 읽은 ColorbarRange(colorbar_range.py의 ColorbarRangeReader 참고)를
넘겨받아 색상→온도 변환에만 사용한다. 구역이 여러 개라도 프레임당 OCR은
한 번만 수행하도록 호출자 쪽에서 재사용해야 한다(PaddleOCR 추론 비용 고려).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from app.vision_ai.pipelines.thermal_camera.colorbar_range import ColorbarRange

# 팔레트 인덱스 0 = 최고온도, 마지막 인덱스 = 최저온도.
_PALETTE_PATH = Path(__file__).parent / "palettes" / "iron_red.json"


def _load_palette(path: Path) -> np.ndarray:
    with open(path, encoding="utf-8") as f:
        colors = json.load(f)
    return np.array(colors, dtype=np.int32)


@dataclass
class ZoneTemperatureResult:
    """구역(zone) 하나에 대한 색상 기반 온도 추정 결과."""

    max: float | None
    min: float | None
    sample_count: int


class ColorTemperatureEstimator:
    """컬러바 범위(호출자가 OCR로 판독해 전달)를 기준으로 픽셀 색상을 온도로 환산한다."""

    def __init__(self, palette_path: Path = _PALETTE_PATH) -> None:
        self._palette = _load_palette(palette_path)

    def _color_to_temperature(
        self, pixel_color: np.ndarray, colorbar_range: ColorbarRange
    ) -> float:
        pixel_color = pixel_color.astype(np.int32)
        distances = np.linalg.norm(self._palette - pixel_color, axis=1)
        best_index = int(np.argmin(distances))
        ratio = best_index / (len(self._palette) - 1)

        # 팔레트 인덱스 0 = 최고온도, 마지막 인덱스 = 최저온도
        max_c, min_c = colorbar_range.max_temperature_c, colorbar_range.min_temperature_c
        return max_c - ratio * (max_c - min_c)

    def estimate_zone_temperature(
        self,
        frame: np.ndarray,
        polygon_points: list[dict[str, int]],
        colorbar_range: ColorbarRange,
        sample_step: int = 5,
    ) -> ZoneTemperatureResult:
        """다각형 구역(zone.polygon_points) 내부를 샘플링해 온도 통계를 추정한다."""
        mask = self._build_polygon_mask(frame.shape[:2], polygon_points)
        ys, xs = np.where(mask)

        if len(ys) == 0:
            return ZoneTemperatureResult(None, None, 0)

        temperatures = [
            self._color_to_temperature(frame[y, x], colorbar_range)
            for y, x in zip(ys[::sample_step], xs[::sample_step], strict=True)
        ]

        temperatures_arr = np.array(temperatures)

        return ZoneTemperatureResult(
            max=float(np.max(temperatures_arr)),
            min=float(np.min(temperatures_arr)),
            sample_count=len(temperatures_arr),
        )

    @staticmethod
    def _build_polygon_mask(
        frame_shape: tuple[int, int], polygon_points: list[dict[str, int]]
    ) -> np.ndarray:
        points = np.array([[p["x"], p["y"]] for p in polygon_points], dtype=np.int32)
        mask = np.zeros(frame_shape, dtype=np.uint8)
        cv2.fillPoly(mask, [points], color=1)
        return mask.astype(bool)
