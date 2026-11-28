"""컬러바 상/하단 온도 라벨 OCR 판독.

실제 장비(엠스톤 열화상 채널)로 확인한 결과 컬러바가 고정 범위(-20~150도)가
아니라 장면에 따라 매 프레임 오토레인지된다 — 같은 채널에서 촬영 시점에 따라
컬러바 범위가 35.46~33.46, 53.96~20.96 등으로 계속 바뀌는 것을 실측으로 확인했다.
따라서 색상→온도 변환에 쓸 min/max를 고정 상수로 둘 수 없고, 프레임마다 컬러바
상/하단에 표시되는 숫자 라벨을 OCR로 읽어야 한다.

TODO: 라벨 ROI 좌표는 현재 카메라 1대 기준 고정값이다. 카메라가 늘어나면
camera 테이블에 캘리브레이션 컬럼을 추가하는 등 DB 기반으로 옮겨야 한다.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from app.vision_ai.pipelines.thermal_camera.ocr_reader import (
    DEFAULT_MIN_SCORE,
    PaddleOcrReader,
    crop,
)

# 컬러바 상단(최고온도)/하단(최저온도) 라벨이 표시되는 화면 영역(x1, y1, x2, y2).
TOP_LABEL_ROI = (1190, 30, 1280, 75)
BOTTOM_LABEL_ROI = (1190, 895, 1280, 940)


@dataclass
class ColorbarRange:
    """한 프레임에서 OCR로 읽은 컬러바 범위."""

    max_temperature_c: float
    min_temperature_c: float


class ColorbarRangeReader:
    """컬러바 상/하단 라벨을 OCR로 읽어 현재 프레임의 온도 범위를 반환한다."""

    def __init__(
        self,
        ocr_reader: PaddleOcrReader | None = None,
        top_label_roi: tuple[int, int, int, int] = TOP_LABEL_ROI,
        bottom_label_roi: tuple[int, int, int, int] = BOTTOM_LABEL_ROI,
        min_score: float = DEFAULT_MIN_SCORE,
    ) -> None:
        # min_score는 ocr_reader를 직접 넘기지 않은 경우에만 쓰인다(.env의
        # THERMAL_OCR_MIN_SCORE가 orchestration/manager.py를 거쳐 들어옴).
        self._ocr_reader = ocr_reader or PaddleOcrReader(min_score=min_score)
        self._top_label_roi = top_label_roi
        self._bottom_label_roi = bottom_label_roi

    def read(self, frame: np.ndarray) -> ColorbarRange | None:
        """라벨 중 하나라도 숫자를 읽지 못하면 None을 반환한다."""
        max_temperature_c = self._ocr_reader.read(crop(frame, self._top_label_roi)).value
        min_temperature_c = self._ocr_reader.read(crop(frame, self._bottom_label_roi)).value

        if max_temperature_c is None or min_temperature_c is None:
            return None

        return ColorbarRange(
            max_temperature_c=max_temperature_c, min_temperature_c=min_temperature_c
        )
