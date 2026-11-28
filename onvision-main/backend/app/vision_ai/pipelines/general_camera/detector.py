"""
일반 카메라용 공용 객체 탐지 + 추적 엔진.

GeneralCameraDetector(person/forklift/truck), PPEDetector(보호구 8클래스),
PoseDetector(작업자 포즈 추정) 모두 여기 있음 - "탐지/추적"은 이 파일에 다
모아두고, 판정/이벤트 기록은 각자 파일(intrusion.py, collision.py, ppe.py,
fall.py)에서 담당함.

추론 파이프라인(run_onnx_inference)과 트래킹 관리(ObjectTracker)는 세
Detector가 공통으로 재사용함. onnx 모델 자체는 서로 다른 별도 세션.
"""

import threading
from collections import defaultdict
from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np
import onnxruntime as ort

from app.vision_ai.pipelines.general_camera.utils.byte_tracker import BYTETracker
from app.vision_ai.pipelines.general_camera.utils.ops import (
    DEFAULT_CONF_THRES,
    non_maximum_suppresion,
    scale_boxes,
)
from app.vision_ai.pipelines.general_camera.utils.preprocess import data_preprocess


@dataclass
class TrackedObject:
    """추적된 객체 하나를 표현하는 데이터 클래스. (판정 로직들이 공통으로 사용)"""

    track_id: int
    cls_name: str
    xyxy: list[float]  # [x1, y1, x2, y2], 정규화 좌표(0~1)
    conf: float
    predicted_xyxy: list[float] | None = None  # pred_seconds(기본 3초) 뒤 예측 위치


class _DetAdapter:
    """BYTETracker.update()가 요구하는 .conf / .xywh / .cls 인터페이스 어댑터."""

    def __init__(self, xyxy: np.ndarray, conf: np.ndarray, cls: np.ndarray):
        self.conf = conf
        self.cls = cls

        if len(xyxy) == 0:
            self.xywh = np.zeros((0, 4), dtype=np.float32)
            return

        w = xyxy[:, 2] - xyxy[:, 0]
        h = xyxy[:, 3] - xyxy[:, 1]
        cx = xyxy[:, 0] + w / 2
        cy = xyxy[:, 1] + h / 2
        self.xywh = np.stack([cx, cy, w, h], axis=1)


class ObjectTracker:
    """
    onnx 모델 종류와 무관하게 재사용하는 범용 클래스별 트래킹 관리자.
    detector.py(person/forklift)와 ppe.py(helmet/belt/hook/shoes)가 이 클래스를
    공통으로 사용해서, "트래킹을 어떻게 관리하는지"를 한 곳에서만 관리함.
    """

    def __init__(self, class_names: list[str], tracking_config: dict | None = None):
        self.class_names = class_names

        tracking_config = tracking_config or {}
        self.output_fps = tracking_config.get("output_fps", 10)
        self.lpf_alpha = tracking_config.get("lpf_alpha", 0.9)

        # pred_steps(프레임 수)를 직접 안 주면, pred_seconds(초, 기본 3초)를
        # output_fps 기준으로 환산해서 계산함. output_fps가 바뀌어도 "몇 초 뒤를
        # 예측하는지"는 항상 동일하게 유지되도록 하기 위함(collision.py의 충돌
        # 조기 예측이 fps와 무관하게 항상 3초 뒤를 보게 함).
        pred_seconds = tracking_config.get("pred_seconds", 3.0)
        self.pred_steps = tracking_config.get("pred_steps", round(self.output_fps * pred_seconds))

        bt_cfg = tracking_config.get("bytetrack", {})

        # BYTETracker 내부에서 max_time_lost = int(frame_rate/30 * args.track_buffer)로
        # 한 번 더 가공됨(ultralytics 원본 로직). 우리가 frame_rate로 output_fps를
        # 넘기므로, 최종적으로 "output_fps * track_buffer_sec"이 되게 하려면
        # track_buffer_sec * 30을 넘겨야 함(output_fps는 그 재계산 과정에서 상쇄됨).
        #   max_time_lost = output_fps/30 * track_buffer
        #                 = output_fps/30 * (track_buffer_sec * 30)
        #                 = output_fps * track_buffer_sec  (의도한 값)
        track_buffer_sec = bt_cfg.get("track_buffer_sec", 3.0)
        default_track_buffer = round(track_buffer_sec * 30)

        self._track_args = SimpleNamespace(
            fuse_score=bt_cfg.get("fuse_score", True),
            match_thresh=bt_cfg.get("match_thresh", 0.8),
            new_track_thresh=bt_cfg.get("new_track_thresh", 0.6),
            track_buffer=bt_cfg.get("track_buffer", default_track_buffer),
            track_high_thresh=bt_cfg.get("track_high_thresh", 0.5),
            track_low_thresh=bt_cfg.get("track_low_thresh", 0.1),
        )

        # cam_id -> class_name -> BYTETracker
        self._trackers: dict[str, dict[str, BYTETracker]] = defaultdict(dict)

    def _get_tracker(self, cam_id: str, cls_name: str) -> BYTETracker:
        if cls_name not in self._trackers[cam_id]:
            self._trackers[cam_id][cls_name] = BYTETracker(
                self._track_args, frame_rate=self.output_fps, lpf_alpha=self.lpf_alpha
            )
        return self._trackers[cam_id][cls_name]

    def update_tracks(self, cam_id: str, cls_name: str, pred: np.ndarray) -> list[TrackedObject]:
        """pred 중 cls_name만 골라 tracker 갱신. 프레임당 클래스별 1회만 호출할 것."""
        if cls_name not in self.class_names:
            return []

        cls_idx = self.class_names.index(cls_name)
        mask = pred[:, 5].astype(int) == cls_idx
        sub = pred[mask]
        tracker = self._get_tracker(cam_id, cls_name)

        if len(sub) == 0:
            det = _DetAdapter(np.zeros((0, 4)), np.zeros(0), np.zeros(0))
        else:
            det = _DetAdapter(sub[:, :4], sub[:, 4], sub[:, 5])

        raw_tracks = tracker.update(det)  # 각 행: [x1,y1,x2,y2, track_id, score, cls, idx]

        return [
            TrackedObject(
                track_id=int(t[4]),
                cls_name=cls_name,
                xyxy=t[:4].tolist(),
                conf=float(t[5]),
            )
            for t in raw_tracks
        ]

    def get_predicted_boxes(self, cam_id: str, cls_name: str) -> dict[int, list[float]]:
        """
        해당 cam_id/class의 활성 트랙들에 대해 pred_seconds(기본 3초) 뒤 예상 xyxy를 계산.
        반환: {track_id: [x1, y1, x2, y2]}
        """
        predicted: dict[int, list[float]] = {}

        if cls_name not in self._trackers[cam_id]:
            return predicted

        tracker = self._trackers[cam_id][cls_name]

        for strack in tracker.tracked_stracks:
            if not strack.is_activated:
                continue

            future_mean, _ = strack.kalman_filter.predict(
                strack.mean, strack.covariance, steps=self.pred_steps
            )

            cx, cy, aspect, height = future_mean[:4]
            width = aspect * height
            predicted[strack.track_id] = [
                float(cx - width / 2),
                float(cy - height / 2),
                float(cx + width / 2),
                float(cy + height / 2),
            ]

        return predicted

    def get_tracks_with_prediction(
        self, cam_id: str, cls_name: str, pred: np.ndarray
    ) -> list[TrackedObject]:
        """update_tracks + get_predicted_boxes 합쳐서, 예측 위치까지 채운 리스트 반환."""
        tracks = self.update_tracks(cam_id, cls_name, pred)
        future_boxes = self.get_predicted_boxes(cam_id, cls_name)

        for t in tracks:
            t.predicted_xyxy = future_boxes.get(t.track_id)

        return tracks

    def get_active_track_ids(self, cam_id: str, cls_name: str) -> set:
        """해당 cam_id/class에서 현재 활성 상태인 track_id 집합을 반환 (사라진 트랙 감지용)."""
        if cls_name not in self._trackers[cam_id]:
            return set()
        return {
            strack.track_id
            for strack in self._trackers[cam_id][cls_name].tracked_stracks
            if strack.is_activated
        }


def run_onnx_inference(
    session: ort.InferenceSession,
    image: np.ndarray,
    input_name: str,
    output_name: str,
    conf_thres: float = DEFAULT_CONF_THRES,
) -> np.ndarray:
    """
    onnx 세션과 프레임 하나를 받아 NMS까지 적용한 원본 배열을 반환.
    반환 형식: [x1, y1, x2, y2, conf, cls] (좌표는 원본 프레임 기준 0~1 정규화)
    GeneralCameraDetector, PPEDetector가 공통으로 사용함(모델 종류와 무관한 추론 파이프라인).

    input_name/output_name은 세션 생성 이후 바뀌지 않으므로, 호출하는 쪽(Detector)이
    __init__에서 한 번만 조회해 캐싱한 값을 넘겨받음(매 프레임 재조회 방지).

    conf_thres도 같은 이유로 Detector가 __init__에서 받아둔 값을 그대로 넘겨받는다
    (모델별로 .env에서 조절: GENERAL_CAMERA_CONF_THRESHOLD / PPE_CONF_THRESHOLD).
    """
    original_height, original_width = image.shape[:2]

    images = data_preprocess([image])

    outputs = session.run(input_feed={input_name: images}, output_names=[output_name])
    output = outputs[0]

    results = non_maximum_suppresion(output, conf_thres=conf_thres)

    letterboxed_shape = images.shape[2:]  # LetterBox로 리사이즈된 크기 (예: 640, 640)
    for res in results:
        # scale_boxes는 boxes를 in-place로 수정함 (LetterBox 패딩/스케일링 되돌리기)
        scale_boxes(letterboxed_shape, res[:, :4], (original_height, original_width))
        res[:, 0] /= original_width
        res[:, 2] /= original_width
        res[:, 1] /= original_height
        res[:, 3] /= original_height

    return results[0] if len(results) else np.zeros((0, 6))


class GeneralCameraDetector:
    """
    일반 카메라(가상펜스/충돌/전도 판정용)의 공용 객체 탐지 엔진.
    트래킹 관리는 ObjectTracker에 위임함(같은 파일의 PPEDetector와 로직 공유).

    카메라 하나당 이 클래스를 하나씩 두고, 매 프레임마다:
        preds = detector.infer(frame)
        tracks = detector.update_tracks(cam_id, "person", preds)
        future = detector.get_predicted_boxes(cam_id, "person")
    형태로 사용함.
    """

    def __init__(
        self,
        model_path: str,
        class_names: list[str],  # onnx 모델의 클래스 순서, 예: ["forklift", "person", "truck"]
        tracking_config: dict | None = None,
        providers: list[str] | None = None,
        conf_thres: float = DEFAULT_CONF_THRES,
    ):
        self.class_names = class_names
        # 탐지 신뢰도 임계값(.env의 GENERAL_CAMERA_CONF_THRESHOLD).
        self.conf_thres = conf_thres

        providers = providers or ["CUDAExecutionProvider", "CPUExecutionProvider"]
        self.session = ort.InferenceSession(model_path, providers=providers)
        self.input_name = self.session.get_inputs()[0].name
        self.output_name = self.session.get_outputs()[0].name

        # onnxruntime의 CUDA 세션은 여러 스레드에서 동시에 session.run()을
        # 호출하는 것에 안전하지 않음(illegal memory access로 이어질 수 있음).
        # 카메라마다 별도 스레드(asyncio.to_thread)에서 같은 detector 인스턴스를
        # 공유해 쓰므로, 실제 GPU 추론 구간만 락으로 감싸 한 번에 하나씩만
        # 실행되게 함(디코딩/후처리 등 나머지는 계속 병렬로 진행됨).
        self._session_lock = threading.Lock()

        self.tracker = ObjectTracker(class_names, tracking_config)

    def infer(self, image: np.ndarray) -> np.ndarray:
        with self._session_lock:
            return run_onnx_inference(
                self.session, image, self.input_name, self.output_name, self.conf_thres
            )

    def update_tracks(self, cam_id: str, cls_name: str, pred: np.ndarray) -> list[TrackedObject]:
        return self.tracker.update_tracks(cam_id, cls_name, pred)

    def get_predicted_boxes(self, cam_id: str, cls_name: str) -> dict[int, list[float]]:
        return self.tracker.get_predicted_boxes(cam_id, cls_name)

    def get_tracks_with_prediction(
        self, cam_id: str, cls_name: str, pred: np.ndarray
    ) -> list[TrackedObject]:
        return self.tracker.get_tracks_with_prediction(cam_id, cls_name, pred)

    # ---------------- 조율(orchestration) ----------------
    # 기존 onnx_predictor.py의 _process_zone_collision()과 같은 역할.
    # "추론은 한 번만, 필요한 클래스만 한 번씩 추적, 그 결과를 zone/collision
    # 판정기에 나눠준다"는 규칙을 여기서 관리함.

    def process_frame(
        self,
        cam_id: str,
        frame: np.ndarray,
        zones: list[dict] | None = None,
        collision_pairs: list[tuple[str, str]] | None = None,
        intrusion_detector=None,
        collision_detector=None,
    ) -> dict:
        """
        프레임 하나에 대해 추론 → 추적 → zone/collision 판정까지 한 번에 처리.

        전도(fall.py)는 포즈 키포인트가 필요해서 이 클래스의 bbox 전용 onnx 모델과
        추론을 공유할 수 없다 - PPEDetector처럼 별도 세션을 쓰는 PoseDetector를 통해
        독립적으로 호출한다(process_frame과 무관).

        zones: [{"zone_id": 1, "polygon_points": [...], "target_classes": ["person"],
                 "warning_margin_px": 30, "screen_width": 1920, "screen_height": 1080}, ...]
                 (warning_margin_px는 zone_event_type.warning_margin_px, 사용자가
                 프론트에서 구역·감지기능별로 지정한 값. 없으면 None)
        collision_pairs: [("person", "forklift"), ...]
        intrusion_detector: IntrusionDetector 인스턴스 (없으면 zone 판정 생략)
        collision_detector: CollisionDetector 인스턴스 (없으면 collision 판정 생략)

        반환: {
            "tracks_by_class": {cls_name: [TrackedObject, ...]},
            "intrusion_results": [IntrusionResult, ...],
            "collision_results": [CollisionResult, ...],
        }
        """
        zones = zones or []
        collision_pairs = collision_pairs or []

        # 1) 추론은 딱 한 번만
        pred = self.infer(frame)

        # 2) 필요한 클래스 목록 계산 (zone/collision_pairs에서 쓰는 클래스)
        needed_classes = set()
        for zone in zones:
            needed_classes.update(zone.get("target_classes", []))
        for cls_a, cls_b in collision_pairs:
            needed_classes.add(cls_a)
            needed_classes.add(cls_b)

        # 3) 필요한 클래스마다 딱 한 번씩만 추적 (중복 호출 금지 규칙을 여기서 보장)
        tracks_by_class: dict[str, list[TrackedObject]] = {
            cls_name: self.get_tracks_with_prediction(cam_id, cls_name, pred)
            for cls_name in needed_classes
        }

        # 4) zone(가상펜스) 판정
        intrusion_results = []
        if intrusion_detector is not None:
            for zone in zones:
                target_classes = zone.get("target_classes", [])
                tracks = [
                    t for cls_name in target_classes for t in tracks_by_class.get(cls_name, [])
                ]
                intrusion_results.extend(
                    intrusion_detector.check(
                        tracks=tracks,
                        zone_id=zone["zone_id"],
                        polygon_points=zone["polygon_points"],
                        screen_width=zone["screen_width"],
                        screen_height=zone["screen_height"],
                        warning_margin_px=zone.get("warning_margin_px"),
                    )
                )

        # 5) collision(충돌위험) 판정
        collision_results = []
        if collision_detector is not None:
            for cls_a, cls_b in collision_pairs:
                collision_results.extend(
                    collision_detector.check(
                        tracks_by_class.get(cls_a, []),
                        tracks_by_class.get(cls_b, []),
                    )
                )

        return {
            "tracks_by_class": tracks_by_class,
            "intrusion_results": intrusion_results,
            "collision_results": collision_results,
        }


@dataclass
class PPEDetection:
    """PPE 탐지 결과 하나. 위반 클래스만 track_id가 채워짐."""

    cls_name: str  # 예: "helmet_wear", "helmet_no_wear"
    xyxy: list[float]  # 정규화 좌표 [x1, y1, x2, y2]
    conf: float
    is_violation: bool  # unsafe_classes에 해당하는지
    track_id: int | None = None


class PPEDetector:
    """
    PPE(개인보호구) 착용/미착용 탐지 엔진. GeneralCameraDetector와 별개의
    onnx 모델(belt/hook/shoes/helmet 8클래스)을 쓰지만, 추론 파이프라인
    (run_onnx_inference)과 트래킹 관리(ObjectTracker)는 그대로 재사용함.
    """

    def __init__(
        self,
        model_path: str,
        class_names: list[str],  # onnx 모델의 8개 클래스 순서
        unsafe_classes: list[str] | None = None,
        tracking_config: dict | None = None,
        providers: list[str] | None = None,
        conf_thres: float = DEFAULT_CONF_THRES,
    ):
        self.class_names = class_names
        self.unsafe_classes = set(unsafe_classes or [])
        # 탐지 신뢰도 임계값(.env의 PPE_CONF_THRESHOLD). 보호구 착용/미착용은
        # 가려짐이 많아 일반 카메라와 다른 값이 맞을 수 있어 따로 둔다.
        self.conf_thres = conf_thres

        providers = providers or ["CUDAExecutionProvider", "CPUExecutionProvider"]
        self.session = ort.InferenceSession(model_path, providers=providers)
        self.input_name = self.session.get_inputs()[0].name
        self.output_name = self.session.get_outputs()[0].name

        # GeneralCameraDetector와 같은 이유(GPU 세션 동시 접근 방지)로 락을 둠.
        self._session_lock = threading.Lock()

        self.tracker = ObjectTracker(class_names, tracking_config)

    def infer(self, image: np.ndarray) -> np.ndarray:
        with self._session_lock:
            return run_onnx_inference(
                self.session, image, self.input_name, self.output_name, self.conf_thres
            )

    def detect_all(self, cam_id: str, image: np.ndarray) -> list[PPEDetection]:
        """
        착용/미착용 전체 감지 결과를 반환. 위반 클래스는 ObjectTracker로
        추적해서 track_id가 채워지고, 착용 클래스는 추적 없이 그대로 나옴.
        """
        pred = self.infer(image)
        detections: list[PPEDetection] = []

        for cls_name in self.class_names:
            if cls_name in self.unsafe_classes:
                for track in self.tracker.update_tracks(cam_id, cls_name, pred):
                    detections.append(
                        PPEDetection(
                            cls_name=cls_name,
                            xyxy=track.xyxy,
                            conf=track.conf,
                            is_violation=True,
                            track_id=track.track_id,
                        )
                    )
            else:
                cls_idx = self.class_names.index(cls_name)
                mask = pred[:, 5].astype(int) == cls_idx
                for bbox in pred[mask]:
                    detections.append(
                        PPEDetection(
                            cls_name=cls_name,
                            xyxy=bbox[:4].tolist(),
                            conf=float(bbox[4]),
                            is_violation=False,
                        )
                    )

        return detections

    def check(self, cam_id: str, image: np.ndarray) -> list[PPEDetection]:
        """unsafe_classes(미착용/미연결)에 해당하는 위반만 걸러서 반환 (위험 이벤트 판정용)."""
        return [d for d in self.detect_all(cam_id, image) if d.is_violation]


def run_onnx_pose_inference(
    session: ort.InferenceSession,
    image: np.ndarray,
    input_name: str,
    output_name: str,
    num_keypoints: int = 17,
    conf_thres: float = DEFAULT_CONF_THRES,
) -> np.ndarray:
    """
    포즈 추정 모델(YOLO26-pose 내보내기 포맷) 전용 추론.

    YOLO26은 end-to-end(NMS-free) 아키텍처라 onnx 출력 자체가 이미 NMS를 마친 고정
    개수(예: 300)의 [x1,y1,x2,y2,conf,cls,keypoints...] 행이라, GeneralCameraDetector/
    PPEDetector가 쓰는 dense 예측맵 + non_maximum_suppresion 파이프라인을 재사용할 수
    없음. 여기서는 conf_thres로 저신뢰도 패딩 행만 걸러내고, letterbox 패딩/스케일을
    keypoints까지 포함해 원본 프레임 기준으로 되돌리는 역할만 한다.

    반환 형식: [x1, y1, x2, y2, conf, cls, kp1_x, kp1_y, kp1_conf, ...] 전부 원본
    프레임 기준 0~1 정규화 좌표. cls는 사람 단일 클래스라 항상 0.
    """
    original_height, original_width = image.shape[:2]

    images = data_preprocess([image])

    outputs = session.run(input_feed={input_name: images}, output_names=[output_name])
    output = outputs[0][0]  # (max_det, 6 + num_keypoints*3) - 배치 크기 1 가정

    res = output[output[:, 4] > conf_thres].copy()

    if len(res):
        letterboxed_shape = images.shape[2:]  # LetterBox로 리사이즈된 크기 (예: 640, 640)

        # scale_boxes는 boxes(res[:, :4])를 in-place로 되돌리면서 사용한 gain/pad를
        # 그대로 재사용해 keypoints 좌표도 같은 방식으로 되돌려야 함.
        gain = min(letterboxed_shape[0] / original_height, letterboxed_shape[1] / original_width)
        pad_w = (letterboxed_shape[1] - original_width * gain) / 2
        pad_h = (letterboxed_shape[0] - original_height * gain) / 2

        scale_boxes(letterboxed_shape, res[:, :4], (original_height, original_width))

        kp = res[:, 6:].reshape(-1, num_keypoints, 3)
        kp[..., 0] = (kp[..., 0] - pad_w) / gain
        kp[..., 1] = (kp[..., 1] - pad_h) / gain

        res[:, 0] /= original_width
        res[:, 2] /= original_width
        res[:, 1] /= original_height
        res[:, 3] /= original_height
        kp[..., 0] /= original_width
        kp[..., 1] /= original_height
    else:
        res = np.zeros((0, 6 + num_keypoints * 3), dtype=np.float32)

    return res


@dataclass
class PersonPose:
    """추적된 작업자 한 명의 포즈 추정 결과. (fall.py의 판정 로직이 사용)"""

    track_id: int
    xyxy: list[float]  # [x1, y1, x2, y2], 정규화 좌표(0~1)
    conf: float
    keypoints: np.ndarray  # (17, 2) COCO-17 순서, 정규화 좌표(0~1)
    keypoints_conf: np.ndarray  # (17,) 키포인트별 신뢰도(0~1)
    # 이 포즈를 뽑아낸 프레임의 실제 픽셀 해상도. xyxy/keypoints가 가로/세로 각각
    # 독립적으로 정규화되어 있어서, 정사각형이 아닌 프레임에서는 정규화 좌표만으로
    # 각도·비율을 계산하면 왜곡된다(fall.py의 torso_angle/bbox_ar 계산 참고) -
    # 그걸 픽셀 좌표로 되돌리는 데 필요해서 프레임마다 함께 들고 다닌다.
    screen_width: int
    screen_height: int


def _iou_xyxy(box_a: np.ndarray, box_b: np.ndarray) -> float:
    xx1, yy1 = max(box_a[0], box_b[0]), max(box_a[1], box_b[1])
    xx2, yy2 = min(box_a[2], box_b[2]), min(box_a[3], box_b[3])
    inter = max(0.0, xx2 - xx1) * max(0.0, yy2 - yy1)
    area_a = max(0.0, box_a[2] - box_a[0]) * max(0.0, box_a[3] - box_a[1])
    area_b = max(0.0, box_b[2] - box_b[0]) * max(0.0, box_b[3] - box_b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


class PoseDetector:
    """
    작업자 포즈 추정 전용 탐지 엔진. 사람 단일 클래스만 다루는 pose onnx 모델을 쓰며,
    추론 파이프라인(run_onnx_pose_inference)과 트래킹 관리(ObjectTracker)는
    GeneralCameraDetector/PPEDetector와 동일하게 재사용함(다만 onnx 모델 자체는
    별도 세션 - PPEDetector와 동일한 관계).

    전도(정상/전도) 판정은 fall.py가 담당하고, 이 클래스는 "작업자 탐지 + 트래킹 +
    키포인트 추출"까지만 책임진다.
    """

    PERSON_CLASS = "person"
    NUM_KEYPOINTS = 17

    def __init__(
        self,
        model_path: str,
        tracking_config: dict | None = None,
        providers: list[str] | None = None,
        conf_thres: float = DEFAULT_CONF_THRES,
    ):
        providers = providers or ["CUDAExecutionProvider", "CPUExecutionProvider"]
        self.session = ort.InferenceSession(model_path, providers=providers)
        self.input_name = self.session.get_inputs()[0].name
        self.output_name = self.session.get_outputs()[0].name
        # 사람 탐지 신뢰도 임계값(.env의 POSE_CONF_THRESHOLD). YOLO26-pose는 NMS-free라
        # 이 값이 NMS가 아니라 "고정 개수 출력 중 패딩 행 걸러내기"에 쓰인다.
        # 여기서 통과한 사람 안에서 키포인트를 다시 거르는 값은 FallDetector가 들고
        # 있는 kp_conf_min(.env의 FALL_CONF_THRESHOLD)으로, 서로 다른 단계다.
        self.conf_thres = conf_thres

        # GeneralCameraDetector/PPEDetector와 같은 이유(GPU 세션 동시 접근 방지)로
        # 락을 둠.
        self._session_lock = threading.Lock()

        self.tracker = ObjectTracker([self.PERSON_CLASS], tracking_config)

    def infer(self, image: np.ndarray) -> np.ndarray:
        with self._session_lock:
            return run_onnx_pose_inference(
                self.session,
                image,
                self.input_name,
                self.output_name,
                self.NUM_KEYPOINTS,
                self.conf_thres,
            )

    def detect_and_track(self, cam_id: str, image: np.ndarray) -> list[PersonPose]:
        """프레임 하나를 추론 + 추적해서 트랙별 키포인트가 붙은 PersonPose 리스트로 반환.

        BYTETracker는 박스(+conf/cls)만 다루고 칼만 필터로 보정된 박스를 반환하므로
        keypoints를 직접 들고 있지 않음. 트랙 박스와 IoU가 가장 큰 원본 탐지 행을 찾아
        그 행의 keypoints를 이어붙인다.
        """
        pred = self.infer(image)
        tracks = self.tracker.update_tracks(cam_id, self.PERSON_CLASS, pred[:, :6])

        if len(pred) == 0 or not tracks:
            return []

        screen_height, screen_width = image.shape[:2]

        poses: list[PersonPose] = []
        for track in tracks:
            track_box = np.asarray(track.xyxy)
            best_iou, best_row = 0.0, None
            for row in pred:
                iou = _iou_xyxy(track_box, row[:4])
                if iou > best_iou:
                    best_iou, best_row = iou, row

            if best_row is None:
                continue

            kp = best_row[6:].reshape(self.NUM_KEYPOINTS, 3)
            poses.append(
                PersonPose(
                    track_id=track.track_id,
                    xyxy=track.xyxy,
                    conf=track.conf,
                    keypoints=kp[:, :2],
                    keypoints_conf=kp[:, 2],
                    screen_width=screen_width,
                    screen_height=screen_height,
                )
            )

        return poses
