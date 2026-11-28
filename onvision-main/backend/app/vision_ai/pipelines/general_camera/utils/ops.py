"""
모델 출력 후처리 (NMS 등).
"""

import numpy as np

#: NMS에서 버릴 박스를 정하는 신뢰도(confidence) 기본 임계값.
#: 실제 운영에서는 .env의 GENERAL_CAMERA_CONF_THRESHOLD / PPE_CONF_THRESHOLD /
#: FALL_CONF_THRESHOLD가 detector.py를 거쳐 conf_thres로 주입되므로, 이 상수는
#: 값을 주지 않고 직접 호출할 때(스크립트/테스트 등)만 쓰이는 폴백이다.
DEFAULT_CONF_THRES = 0.25

#: NMS의 IoU 기본 임계값. 모델 종류와 무관한 후처리 특성값이라 .env로 빼지 않고
#: 여기서 고정 관리한다.
DEFAULT_IOU_THRES = 0.45


def clip_boxes(boxes, shape):
    """
    Clip bounding boxes to image boundaries.

    Args:
        boxes (np.ndarray): Bounding boxes to clip.
        shape (tuple): Image shape as (height, width).

    Returns:
        (np.ndarray): Clipped bounding boxes.
    """
    boxes[..., [0, 2]] = boxes[..., [0, 2]].clip(0, shape[1])  # x1, x2
    boxes[..., [1, 3]] = boxes[..., [1, 3]].clip(0, shape[0])  # y1, y2

    return boxes


def scale_boxes(
    img1_shape, boxes, img0_shape, ratio_pad=None, padding: bool = True, xywh: bool = False
):
    if ratio_pad is None:  # calculate from img0_shape
        gain = min(img1_shape[0] / img0_shape[0], img1_shape[1] / img0_shape[1])  # gain = old / new
        pad = (
            round((img1_shape[1] - img0_shape[1] * gain) / 2 - 0.1),
            round((img1_shape[0] - img0_shape[0] * gain) / 2 - 0.1),
        )  # wh padding
    else:
        gain = ratio_pad[0][0]
        pad = ratio_pad[1]

    if padding:
        boxes[..., 0] -= pad[0]  # x padding
        boxes[..., 1] -= pad[1]  # y padding
        if not xywh:
            boxes[..., 2] -= pad[0]  # x padding
            boxes[..., 3] -= pad[1]  # y padding
    boxes[..., :4] /= gain
    return clip_boxes(boxes, img0_shape)


def non_maximum_suppresion(
    pred: np.ndarray,
    conf_thres: float = DEFAULT_CONF_THRES,
    iou_thres: float = DEFAULT_IOU_THRES,
    max_nms: int = 30000,
    max_wh: int = 7680,
    max_det: int = 300,
    return_idxs: bool = False,
):
    """
    ultralytics의 non_max_suppression을 바탕으로 numpy 기반 연산으로 변경함.
    참조 코드: https://github.com/ultralytics/ultralytics/blob/main/ultralytics/utils/ops.py

    conf_thres: 이 값 미만의 박스는 버린다. 낮추면 미탐(놓침)이 줄고 오탐이 늘며,
    높이면 그 반대다. 운영에서는 detector.py의 각 Detector가 .env 값을 받아
    넘겨주고(app.core.config.Settings 참고), 값이 없으면 DEFAULT_CONF_THRES를 쓴다.
    """
    bs = pred.shape[0]  # batch size
    nc = pred.shape[1] - 4
    extra = pred.shape[1] - nc - 4
    mi = 4 + nc
    xc = np.amax(pred[:, 4:mi], axis=1) > conf_thres
    xinds = np.stack([np.arange(len(i)) for i in xc], dtype=np.int32)[..., None]

    pred = np.swapaxes(pred, -1, -2)
    pred[..., :4] = xywh2xyxy(pred[..., :4])

    output = [np.zeros((0, 6 + extra), dtype=np.float32)] * bs
    keepi = [np.zeros((0, 1), dtype=np.float32)] * bs

    for xi, (x, xk) in enumerate(zip(pred, xinds)):
        filt = xc[xi]  # filter
        x, xk = x[filt], xk[filt]

        if not x.shape[0]:
            continue

        sizes = (4, nc, extra)
        idx = np.cumsum(sizes)[:-1]
        box, cls, mask = np.split(x, idx, axis=1)

        conf = np.max(cls, axis=1, keepdims=True)
        j = np.argmax(cls, axis=1)[..., None]
        filt = conf.reshape(-1) > conf_thres  # filter
        x = np.concatenate((box, conf, j.astype(np.float32), mask), 1)[filt]
        xk = xk[filt]

        n = x.shape[0]
        if n > max_nms:  # excess boxes
            filt = np.argsort(-x[:, 4])[:max_nms]  # filter
            x = x[filt]
            xk = xk[filt]

        # Batched NMS
        c = x[:, 5:6] * max_wh
        scores = x[:, 4]
        boxes = x[:, :4] + c
        i = np_nms(boxes, scores, iou_thres)
        i = i[:max_det]

        output[xi] = x[i]
        keepi[xi] = xk[i].reshape(-1)

    return (output, keepi) if return_idxs else output


def np_nms(boxes, scores, iou_threshold):
    """
    torchvision.ops.nms를 numpy 기반 연산으로 변경.
    boxes: (N, 4) ndarray, each box: [x1, y1, x2, y2]
    scores: (N,) ndarray
    iou_threshold: float
    return: kept indices, sorted by score desc
    """
    if len(boxes) == 0:
        return np.array([], dtype=np.int32)

    x1 = boxes[:, 0]
    y1 = boxes[:, 1]
    x2 = boxes[:, 2]
    y2 = boxes[:, 3]

    areas = (x2 - x1) * (y2 - y1)
    order = scores.argsort()[::-1]

    keep = []
    while order.size > 0:
        i = order[0]
        keep.append(i)

        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])

        w = np.maximum(0.0, xx2 - xx1, dtype=np.float32)
        h = np.maximum(0.0, yy2 - yy1, dtype=np.float32)
        inter = w * h

        iou = inter / (areas[i] + areas[order[1:]] - inter + 1e-16)
        inds = np.where(iou <= iou_threshold)[0]
        order = order[inds + 1]

    return np.array(keep, dtype=np.int32)


def xywh2xyxy(x):
    y = np.empty_like(x, dtype=np.float32)
    xy = x[..., :2]  # centers
    wh = x[..., 2:] / 2  # half width-height
    y[..., :2] = xy - wh  # top left xy
    y[..., 2:] = xy + wh  # bottom right xy

    return y


def convert_xyah_to_xyxy(ary: np.ndarray):
    result = ary.copy()
    result[2] *= result[3]
    result[:2] -= result[2:] / 2
    result[2:] += result[:2]
    return result


def convert_xyxy_to_xyah(ary: np.ndarray):
    result = ary.copy()
    width = ary[2] - ary[0]
    height = ary[3] - ary[1]

    result[0] = (ary[0] + ary[2]) / 2
    result[1] = (ary[1] + ary[3]) / 2
    result[2] = width / height
    result[3] = height

    return result
