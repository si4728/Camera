"""열화상 카메라 화면에 표시된 숫자(컬러바 범위 라벨 등) OCR 판독기.

카메라의 컬러바가 매 프레임 오토레인지(장면에 따라 min/max가 바뀜)로 동작하는
것이 실제 장비로 확인되어, 컬러바 상/하단에 표시되는 온도 라벨을 프레임마다
OCR로 읽어야 한다(color_analysis.py 참고). PP-OCRv5(PaddleOCR)만 사용한다.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

import numpy as np

_NUMBER_PATTERN = re.compile(r"-?\d+\.\d+|-?\d+")


@dataclass
class OcrReadResult:
    """OCR 판독 결과 1건."""

    value: float | None
    score: float | None
    text: str | None
    inference_time_ms: float


# 실기 검증 중 실제 오판독 사례(예: "34.66"->"30.68")가 score=0.72로 나온 것을
# 확인해 0.5에서 상향 조정했다. 정상 판독은 대체로 0.86 이상이었다.
# 현장에 따라 조정이 필요할 수 있어 .env의 THERMAL_OCR_MIN_SCORE로 덮어쓸 수 있고
# (colorbar_range.ColorbarRangeReader -> orchestration/manager.py 경로로 주입됨),
# 이 상수는 값을 주지 않고 직접 생성할 때의 폴백이다.
DEFAULT_MIN_SCORE = 0.8


class PaddleOcrReader:
    """PaddleOCR(PP-OCRv5) 기반 숫자 판독기.

    신뢰도(score)가 낮은 판독은 오판독 가능성이 높다고 보고(예: "36.5"를
    "365"로 잘못 읽는 경우) value를 None으로 무효화한다. text/score는 원래
    판독 결과를 그대로 남겨 디버깅에 쓸 수 있게 한다.
    """

    def __init__(
        self,
        model_name: str = "PP-OCRv5_mobile_rec",
        min_score: float = DEFAULT_MIN_SCORE,
    ) -> None:
        from paddleocr import TextRecognition

        self._recognizer = TextRecognition(model_name=model_name)
        self._min_score = min_score

    def read(self, roi: np.ndarray) -> OcrReadResult:
        """크롭된 ROI 이미지에서 숫자값 하나를 읽어 반환한다."""
        start = time.perf_counter()
        results = self._recognizer.predict(roi)
        inference_time_ms = (time.perf_counter() - start) * 1000

        if not results:
            return OcrReadResult(None, None, None, inference_time_ms)

        result = results[0]
        text = result.get("rec_text")
        score = result.get("rec_score")
        value = self._extract_number(text)

        if value is not None and (score is None or score < self._min_score):
            value = None

        return OcrReadResult(value, score, text, inference_time_ms)

    @staticmethod
    def _extract_number(text: str | None) -> float | None:
        if not text:
            return None
        match = _NUMBER_PATTERN.search(text)
        return float(match.group()) if match else None


def crop(frame: np.ndarray, roi: tuple[int, int, int, int]) -> np.ndarray:
    """ROI(x1, y1, x2, y2) 좌표로 프레임을 잘라낸다."""
    x1, y1, x2, y2 = roi
    return frame[y1:y2, x1:x2]
