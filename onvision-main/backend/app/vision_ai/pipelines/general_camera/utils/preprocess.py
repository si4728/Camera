"""
모델 입력 전처리 (리사이즈/정규화).
"""

import numpy as np
from typing import List

from ultralytics.data.augment import LetterBox


def data_preprocess(input_data: List[np.ndarray], is_bgr=False) -> np.ndarray:
    """
    모델 입력 전 데이터 전처리
    입력 형식: numpy 이미지 리스트
    """

    lettered = letterbox_augment(input_data)
    images = np.stack(lettered)

    # convert bgr to rgb
    if is_bgr:
        images = images[..., ::-1]

    # convert BHWC to BCHW
    images = images.transpose((0, 3, 1, 2))
    images = np.ascontiguousarray(images)

    # normalize
    images = images.astype(np.float32)
    images /= 255.0

    return images


def letterbox_augment(input_data: List[np.ndarray]) -> List[np.ndarray]:
    letterbox = LetterBox(new_shape=(640, 640), auto=True, stride=32)

    return [letterbox(image=data) for data in input_data]
