"""
작업자 전도(쓰러짐) 판정 로직.

PoseDetector(작업자 포즈 추정)가 만든 키포인트를 받아, 상체 기울기(torso_angle),
하체 기울기(leg_angle), 바운딩박스 가로/세로 비율(bbox_ar)로 정상/전도를 규칙 기반
판정한다. intrusion.py/collision.py와 동일하게 순수 판정만 담당하며 DB를 모른다
(이벤트 기록은 app/services/event/fall.py가 담당).

단일 프레임의 신호만 보면 허리를 숙이거나 웅크리는 동작도 순간적으로 전도처럼
보일 수 있어 오탐하기 쉽다. 그래서 트랙별로 최근 특징 이력을 내부 버퍼로 들고
있다가, 그중 일정 비율 이상이 지속적으로 "전도 신호"를 보일 때만 FALLEN으로
확정한다.

다만 시간 누적만으로는 부족하다 - 작업자가 허리를 숙여 물건을 다루면 상체 각도가
80도까지 올라간 채로 수 초간 유지되므로, 상체 각도의 지속 조건을 그대로 만족한다.
숙임과 전도를 실제로 가르는 건 **하체**다. 숙인 자세는 다리가 수직으로 남아
leg_angle이 10도 안쪽이지만, 진짜 전도는 하체까지 같이 눕는다. 그래서 판정을
3단계로 둔다.

  1) 거부(veto)  - 하체가 수직이면 상체가 아무리 기울어도 정상(숙인 작업 자세).
  2) 뒷받침      - 하체가 기울었거나(leg_lying) 실루엣이 누운 모양이거나(lying_shape)
                   둘 중 하나는 있어야 한다.
  3) 상체 신호   - 지속 기울기나 급증 추세는 뒷받침이 있을 때만 확정에 쓴다.

IntrusionDetector/CollisionDetector와 달리 이 판정기는 인스턴스 내부에 트랙별
상태(버퍼)를 유지한다. 오케스트레이션 계층은 IntrusionDetector/CollisionDetector와
마찬가지로 인스턴스 하나를 모든 카메라가 공유하므로(둘은 상태가 없어 문제없지만
이건 상태가 있음), 버퍼 키를 track_id 단독이 아니라 (cam_id, track_id)로 둬서
서로 다른 카메라의 같은 track_id가 섞이지 않게 한다 - ObjectTracker가 cam_id로
트래커를 구분하는 것과 동일한 이유.
"""

from collections import deque
from dataclasses import dataclass

import numpy as np

from app.core.logging import get_logger
from app.vision_ai.pipelines.general_camera.detector import PersonPose

logger = get_logger(__name__)

# COCO-17 키포인트 인덱스
_L_SHOULDER, _R_SHOULDER = 5, 6
_L_HIP, _R_HIP = 11, 12
_L_KNEE, _R_KNEE = 13, 14
_L_ANKLE, _R_ANKLE = 15, 16


def extract_fall_features(
    keypoints: np.ndarray,
    keypoints_conf: np.ndarray,
    xyxy: list[float],
    screen_width: int,
    screen_height: int,
    kp_conf_min: float = 0.3,
) -> dict:
    """전도 판정에 필요한 최소 특징만 추출.

    - torso_angle: 어깨중점→엉덩이중점 축이 수직에서 기운 각도.
    - leg_angle: 엉덩이중점→발목중점 축이 수직에서 기운 각도. 발목이 안 보이면
      무릎중점으로 대체한다(작업대·자재에 하반신이 가려지는 현장 앵글에서는 발목이
      먼저 사라지고 무릎은 남는 경우가 많다). 둘 다 없으면 이 키가 아예 빠진다.
    - bbox_ar: 바운딩박스 가로/세로 비 - 누우면 가로로 넓어진다.

    keypoints/xyxy는 가로/세로 각각 독립적으로 정규화(0~1)되어 있어서, 정사각형이
    아닌 프레임(예: 2592x1944)에서는 정규화 좌표 그대로 각도·비율을 계산하면
    가로세로 비율만큼 왜곡된다(예: 실제로는 수직인 상체도 계산된 각도가 크게
    벗어남). 그래서 screen_width/screen_height로 픽셀 좌표로 되돌린 뒤 계산한다.
    """

    def kp(idx: int) -> np.ndarray | None:
        return keypoints[idx] if keypoints_conf[idx] >= kp_conf_min else None

    def mid(a_idx: int, b_idx: int) -> np.ndarray | None:
        a, b = kp(a_idx), kp(b_idx)
        return (a + b) / 2 if a is not None and b is not None else None

    def angle_from_vertical(upper: np.ndarray, lower: np.ndarray) -> float:
        dx = (upper[0] - lower[0]) * screen_width
        dy = (upper[1] - lower[1]) * screen_height
        return float(np.degrees(np.arctan2(abs(dx), abs(dy) + 1e-6)))

    feats: dict = {}

    sh_mid = mid(_L_SHOULDER, _R_SHOULDER)
    hip_mid = mid(_L_HIP, _R_HIP)
    if sh_mid is not None and hip_mid is not None:
        feats["torso_angle"] = angle_from_vertical(sh_mid, hip_mid)

    if hip_mid is not None:
        # 발목 우선, 없으면 무릎. 무릎만 쓰면 축이 짧아 각도가 덜 안정적이지만,
        # 하체가 수직인지 누웠는지를 가르는 데는 충분하다.
        leg_low = mid(_L_ANKLE, _R_ANKLE)
        if leg_low is None:
            leg_low = mid(_L_KNEE, _R_KNEE)
        if leg_low is not None:
            feats["leg_angle"] = angle_from_vertical(hip_mid, leg_low)

    x1, y1, x2, y2 = xyxy
    width_px = max((x2 - x1) * screen_width, 1e-6)
    height_px = max((y2 - y1) * screen_height, 1e-6)
    feats["bbox_ar"] = float(width_px / height_px)

    return feats


@dataclass
class FallResult:
    """전도로 확정 판정된 트랙 하나."""

    track_id: int
    xyxy: list[float]  # [x1, y1, x2, y2], 정규화 좌표(0~1)
    conf: float


class FallDetector:
    """포즈 키포인트(상체/하체 기울기) + 바운딩박스 비율 기반 전도 판정기."""

    #: inference_interval_sec를 안 넘겼을 때 쓰는 기본값(초). 실제로는 manager.py가
    #: settings.fall_inference_interval_sec를 그대로 넘겨준다.
    DEFAULT_INFERENCE_INTERVAL_SEC = 0.1
    RECENT_WINDOW_SECONDS = 3.0  # "최근"을 몇 초로 볼지 - 추론 간격이 바뀌어도 이 초 단위는 유지
    MIN_BUFFER_LEN = 5

    #: kp_conf_min을 안 넘겼을 때 쓰는 기본값. 실제로는 manager.py가
    #: settings.fall_conf_threshold(.env의 FALL_CONF_THRESHOLD)를 넘겨준다.
    #: PoseDetector.conf_thres(POSE_CONF_THRESHOLD)와는 다른 단계의 값이다 -
    #: 저쪽은 "이게 사람인지", 이쪽은 "그 사람의 이 키포인트를 각도 계산에 쓸지".
    KP_CONF_MIN = 0.3

    FALLEN_TORSO_ANGLE_DEG = 55  # 이 각도 넘게 기운 프레임 비율이 임계치 이상이면 상체 신호
    FALLEN_RATIO_THRESHOLD = 0.5  # 최근 프레임 중 이 비율 이상이 전도 신호여야 확정
    #: 하체가 이 각도 이하로 수직에 가까우면 전도가 아니다(허리 숙인 작업 자세).
    #: 오탐의 대부분이 이 한 줄에서 걸러지므로, 현장에서 제일 먼저 만지게 될 값이다.
    #: 올리면 더 관대해지고(오탐↑), 내리면 더 엄격해진다(미탐↑).
    FALLEN_LEG_ANGLE_DEG = 45
    WIDE_BBOX_AR = 1.3  # 가로가 세로보다 이 배율 이상 넓으면 누운 실루엣으로 본다
    TREND_RISE_DEG = 30  # 버퍼 전반부 대비 후반부 상체 각도가 이만큼 급증하면 전도 전환 중
    TREND_TORSO_ANGLE_DEG = 45

    def __init__(
        self,
        inference_interval_sec: float | None = None,
        kp_conf_min: float | None = None,
    ):
        """
        inference_interval_sec: check()가 몇 초 간격으로 호출되는지(추론 간격). 이
            값으로 "최근 RECENT_WINDOW_SECONDS초"에 해당하는 프레임 개수를 역산한다
            (recent_window = (1 / 추론간격) * RECENT_WINDOW_SECONDS). None이면
            DEFAULT_INFERENCE_INTERVAL_SEC을 쓴다.
        kp_conf_min: 키포인트 신뢰도 임계값(extract_fall_features에 그대로 전달).
            None이면 KP_CONF_MIN을 쓴다.
        """
        interval = inference_interval_sec or self.DEFAULT_INFERENCE_INTERVAL_SEC
        self.recent_window = round((1 / interval) * self.RECENT_WINDOW_SECONDS)
        # 버퍼가 recent_window보다 짧으면 "최근 N초"를 온전히 못 보게 되므로, 버퍼
        # 길이는 항상 recent_window 이상으로 맞춘다.
        self.buffer_size = max(self.recent_window, self.MIN_BUFFER_LEN)
        self.kp_conf_min = kp_conf_min if kp_conf_min is not None else self.KP_CONF_MIN

        self._buffers: dict[tuple[str, int], deque[dict]] = {}

    def check(self, cam_id: str, poses: list[PersonPose]) -> list[FallResult]:
        """poses 중 전도로 확정된 것들을 찾아 반환. 프레임마다(카메라당 1회) 호출.

        cam_id: 이 인스턴스를 여러 카메라가 공유할 수 있어(오케스트레이션 계층의
            IntrusionDetector/CollisionDetector 공유 패턴과 동일), 버퍼를 카메라별로
            구분하는 데 쓴다.
        """
        results: list[FallResult] = []

        for p in poses:
            feats = extract_fall_features(
                p.keypoints, p.keypoints_conf, p.xyxy,
                p.screen_width, p.screen_height, self.kp_conf_min,
            )
            key = (cam_id, p.track_id)
            buffer = self._buffers.setdefault(key, deque(maxlen=self.buffer_size))
            buffer.append(feats)

            is_fallen, reason = self._evaluate(buffer)
            # 임계값을 현장에서 조정하려면 "무엇 때문에 그렇게 판정했는지"가 필요하다.
            # 트랙마다 매 프레임 찍히므로 DEBUG로만 남긴다.
            logger.debug(
                "전도 판정: cam=%s track_id=%s -> %s (%s)",
                cam_id, p.track_id, "전도" if is_fallen else "정상", reason,
            )
            if is_fallen:
                results.append(FallResult(track_id=p.track_id, xyxy=p.xyxy, conf=p.conf))

        self._forget_stale_tracks(cam_id, {p.track_id for p in poses})
        return results

    def _evaluate(self, buffer: deque[dict]) -> tuple[bool, str]:
        """버퍼 하나를 보고 (전도여부, 근거문자열)을 돌려준다."""
        if len(buffer) < self.MIN_BUFFER_LEN:
            return False, f"버퍼 부족({len(buffer)}/{self.MIN_BUFFER_LEN})"

        recent = list(buffer)[-self.recent_window :]
        all_features = list(buffer)

        torso_angles = [f["torso_angle"] for f in recent if "torso_angle" in f]
        if not torso_angles:
            return False, "상체 각도를 낼 수 있는 프레임 없음"

        leg_angles = [f["leg_angle"] for f in recent if "leg_angle" in f]
        bbox_ars = [f["bbox_ar"] for f in recent if "bbox_ar" in f]

        avg_torso = float(np.mean(torso_angles))
        avg_leg = float(np.mean(leg_angles)) if leg_angles else None
        avg_ar = float(np.mean(bbox_ars)) if bbox_ars else None

        def summary() -> str:
            leg_txt = f"{avg_leg:.0f}deg" if avg_leg is not None else "없음"
            ar_txt = f"{avg_ar:.2f}" if avg_ar is not None else "없음"
            return f"torso={avg_torso:.0f}deg, leg={leg_txt}, ar={ar_txt}"

        # 1) 거부: 하체가 수직으로 서 있으면 상체가 아무리 기울어도 전도가 아니다.
        #    허리 숙여 작업하는 자세가 전부 여기서 걸러진다.
        if avg_leg is not None and avg_leg <= self.FALLEN_LEG_ANGLE_DEG:
            return False, f"하체가 수직({summary()}) - 숙인 작업 자세로 판단"

        # 2) 뒷받침: 상체 각도만으로는 확정하지 않는다. 하체가 같이 기울었거나,
        #    실루엣이 누운 모양이거나, 둘 중 하나는 있어야 한다.
        leg_lying = avg_leg is not None and avg_leg > self.FALLEN_LEG_ANGLE_DEG
        lying_shape = avg_ar is not None and avg_ar > self.WIDE_BBOX_AR
        if not (leg_lying or lying_shape):
            return False, f"뒷받침 신호 없음({summary()})"

        support = "하체도 기움" if leg_lying else "누운 실루엣"

        # 3) 상체 신호: 지속 기울기 또는 급증 추세.
        fallen_count = sum(1 for a in torso_angles if a > self.FALLEN_TORSO_ANGLE_DEG)
        ratio = fallen_count / len(torso_angles)
        if ratio >= self.FALLEN_RATIO_THRESHOLD:
            return True, f"{support} + 상체 지속 기울기(비율 {ratio:.2f}, {summary()})"

        all_torso = [f["torso_angle"] for f in all_features if "torso_angle" in f]
        if len(all_torso) >= self.recent_window:
            early_mean = float(np.mean(all_torso[: len(all_torso) // 3]))
            late_mean = float(np.mean(all_torso[-len(all_torso) // 3 :]))
            if (
                (late_mean - early_mean) > self.TREND_RISE_DEG
                and late_mean > self.TREND_TORSO_ANGLE_DEG
            ):
                return True, (
                    f"{support} + 상체 각도 급증"
                    f"({early_mean:.0f}->{late_mean:.0f}deg, {summary()})"
                )

        return False, f"{support}이지만 상체 신호 부족(비율 {ratio:.2f}, {summary()})"

    def _forget_stale_tracks(self, cam_id: str, active_track_ids: set[int]) -> None:
        """화면에서 사라진 트랙의 버퍼를 지운다 - 나중에 같은 track_id가 다시 잡혀도
        예전 이력이 섞이지 않게 한다. 같은 cam_id의 트랙만 정리한다."""
        for key in list(self._buffers):
            if key[0] == cam_id and key[1] not in active_track_ids:
                del self._buffers[key]
