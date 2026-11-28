"""`app/vision_ai/pipelines/general_camera/fall.py`(전도 판정) 동작 확인."""

import numpy as np
import pytest

from app.vision_ai.pipelines.general_camera.detector import PersonPose
from app.vision_ai.pipelines.general_camera.fall import FallDetector, extract_fall_features

# COCO-17 인덱스 (어깨/엉덩이만 있으면 됨)
_L_SHOULDER, _R_SHOULDER, _L_HIP, _R_HIP = 5, 6, 11, 12


def _make_keypoints(*, standing: bool) -> np.ndarray:
    kp = np.zeros((17, 2), dtype=np.float32)
    if standing:
        kp[_L_SHOULDER] = [0.45, 0.2]
        kp[_R_SHOULDER] = [0.55, 0.2]
        kp[_L_HIP] = [0.45, 0.6]
        kp[_R_HIP] = [0.55, 0.6]
    else:
        kp[_L_SHOULDER] = [0.2, 0.42]
        kp[_R_SHOULDER] = [0.2, 0.38]
        kp[_L_HIP] = [0.8, 0.42]
        kp[_R_HIP] = [0.8, 0.38]
    return kp


def _make_keypoints_conf() -> np.ndarray:
    conf = np.zeros(17, dtype=np.float32)
    conf[[_L_SHOULDER, _R_SHOULDER, _L_HIP, _R_HIP]] = 1.0
    return conf


# 실제 카메라 해상도(정사각형이 아님) - torso_angle/bbox_ar이 화면비 왜곡 없이
# 계산되는지를 기본 테스트들에서도 자연히 검증하기 위해 정사각형이 아닌 값을 씀.
_SCREEN_WIDTH, _SCREEN_HEIGHT = 2592, 1944


def _standing_pose(track_id: int = 1, conf: float = 0.9) -> PersonPose:
    return PersonPose(
        track_id=track_id,
        xyxy=[0.4, 0.15, 0.6, 0.65],
        conf=conf,
        keypoints=_make_keypoints(standing=True),
        keypoints_conf=_make_keypoints_conf(),
        screen_width=_SCREEN_WIDTH,
        screen_height=_SCREEN_HEIGHT,
    )


def _fallen_pose(track_id: int = 1, conf: float = 0.9) -> PersonPose:
    return PersonPose(
        track_id=track_id,
        xyxy=[0.15, 0.35, 0.85, 0.5],
        conf=conf,
        keypoints=_make_keypoints(standing=False),
        keypoints_conf=_make_keypoints_conf(),
        screen_width=_SCREEN_WIDTH,
        screen_height=_SCREEN_HEIGHT,
    )


# --- extract_fall_features -------------------------------------------------------


def test_extract_fall_features_standing_has_small_torso_angle_and_tall_bbox() -> None:
    feats = extract_fall_features(
        _make_keypoints(standing=True),
        _make_keypoints_conf(),
        xyxy=[0.4, 0.15, 0.6, 0.65],
        screen_width=_SCREEN_WIDTH,
        screen_height=_SCREEN_HEIGHT,
    )

    assert feats["torso_angle"] < 10
    assert feats["bbox_ar"] < 1.0


def test_extract_fall_features_fallen_has_large_torso_angle_and_wide_bbox() -> None:
    feats = extract_fall_features(
        _make_keypoints(standing=False),
        _make_keypoints_conf(),
        xyxy=[0.15, 0.35, 0.85, 0.5],
        screen_width=_SCREEN_WIDTH,
        screen_height=_SCREEN_HEIGHT,
    )

    assert feats["torso_angle"] > 80
    assert feats["bbox_ar"] > 1.3


def test_extract_fall_features_skips_torso_angle_when_keypoints_low_confidence() -> None:
    feats = extract_fall_features(
        _make_keypoints(standing=True),
        np.zeros(17, dtype=np.float32),
        xyxy=[0.4, 0.15, 0.6, 0.65],
        screen_width=_SCREEN_WIDTH,
        screen_height=_SCREEN_HEIGHT,
    )

    assert "torso_angle" not in feats
    assert "bbox_ar" in feats  # bbox_ar은 keypoints 신뢰도와 무관하게 항상 채워짐


def test_extract_fall_features_torso_angle_uses_pixel_space_not_normalized_space() -> None:
    """리뷰 대응: 정규화 좌표를 그대로 각도 계산에 쓰면 정사각형이 아닌 프레임에서
    실제 각도와 달라진다. screen_width/height로 픽셀 좌표로 되돌린 뒤 계산해야
    프레임 비율과 무관하게 실제 기울기가 나온다."""
    width, height = 2000, 1000  # 가로가 세로의 2배인 프레임
    # 실제 픽셀 좌표 기준 어깨(550,100) - 엉덩이(500,500): dx=50px, dy=400px
    keypoints = np.zeros((17, 2), dtype=np.float32)
    keypoints[_L_SHOULDER] = keypoints[_R_SHOULDER] = [550 / width, 100 / height]
    keypoints[_L_HIP] = keypoints[_R_HIP] = [500 / width, 500 / height]

    feats = extract_fall_features(
        keypoints,
        _make_keypoints_conf(),
        xyxy=[0.4, 0.1, 0.6, 0.5],
        screen_width=width,
        screen_height=height,
    )

    expected_angle = np.degrees(np.arctan2(50, 400))  # 픽셀 좌표 기준 실제 각도 (~7.13도)
    wrong_angle_if_normalized_only = np.degrees(np.arctan2(0.025, 0.4))  # 왜곡된 각도 (~3.58도)

    assert feats["torso_angle"] == pytest.approx(expected_angle, abs=0.01)
    assert feats["torso_angle"] != pytest.approx(wrong_angle_if_normalized_only, abs=0.5)


# --- FallDetector ------------------------------------------------------------------


def test_check_returns_empty_when_buffer_too_short() -> None:
    detector = FallDetector()

    results = []
    for _ in range(3):
        results = detector.check("cam1", [_fallen_pose()])

    assert results == []


def test_check_returns_empty_for_sustained_standing_posture() -> None:
    detector = FallDetector()

    results = []
    for _ in range(10):
        results = detector.check("cam1", [_standing_pose()])

    assert results == []


def test_check_confirms_fall_after_sustained_wide_torso_angle() -> None:
    detector = FallDetector()

    results = []
    for _ in range(10):
        results = detector.check("cam1", [_fallen_pose()])

    assert len(results) == 1
    assert results[0].track_id == 1
    assert results[0].xyxy == [0.15, 0.35, 0.85, 0.5]


def test_check_recovers_to_normal_once_buffer_fills_with_standing_frames() -> None:
    detector = FallDetector()

    for _ in range(10):
        detector.check("cam1", [_fallen_pose()])

    results = []
    for _ in range(detector.buffer_size):
        results = detector.check("cam1", [_standing_pose()])

    assert results == []


def test_check_tracks_multiple_persons_independently() -> None:
    detector = FallDetector()

    results = []
    for _ in range(10):
        results = detector.check("cam1", [_fallen_pose(track_id=1), _standing_pose(track_id=2)])

    assert [r.track_id for r in results] == [1]


def test_check_forgets_buffer_for_track_that_disappears() -> None:
    detector = FallDetector()

    for _ in range(10):
        detector.check("cam1", [_fallen_pose()])
    assert ("cam1", 1) in detector._buffers

    detector.check("cam1", [])  # 트랙이 화면에서 사라짐

    assert ("cam1", 1) not in detector._buffers


def test_check_keeps_buffers_independent_across_cameras() -> None:
    """오케스트레이션 계층이 이 인스턴스를 여러 카메라가 공유하므로(모듈 docstring
    참고), 서로 다른 카메라의 같은 track_id가 버퍼를 공유하면 안 된다."""
    detector = FallDetector()

    for _ in range(10):
        detector.check("cam1", [_fallen_pose(track_id=1)])

    results = []
    for _ in range(3):
        results = detector.check("cam2", [_fallen_pose(track_id=1)])

    # cam2는 아직 버퍼가 짧아(3프레임) 확정 안 됨 - cam1의 이력과 섞이지 않았다는 뜻.
    assert results == []
    assert ("cam1", 1) in detector._buffers
    assert ("cam2", 1) in detector._buffers


def test_inference_interval_changes_recent_window_size() -> None:
    fast = FallDetector(inference_interval_sec=0.1)  # 10fps -> 3초 = 30프레임
    slow = FallDetector(inference_interval_sec=0.5)  # 2fps -> 3초 = 6프레임

    assert fast.recent_window == 30
    assert slow.recent_window == 6


# --- 숙임 vs 전도 구분 (하체 각도) ----------------------------------------------

_L_KNEE, _R_KNEE, _L_ANKLE, _R_ANKLE = 13, 14, 15, 16


def _keypoints_with_legs(
    *, torso_deg: float, leg_deg: float, cx: float = 0.5, hip_y: float = 0.6
) -> np.ndarray:
    """상체/하체 기울기를 각각 지정해 어깨·엉덩이·발목을 만든다(픽셀 기준 각도)."""
    kp = np.zeros((17, 2), dtype=np.float32)

    torso_len_px, leg_len_px = 400.0, 400.0
    t = np.radians(torso_deg)
    hip = np.array([cx, hip_y], dtype=np.float32)
    shoulder = np.array(
        [
            cx + torso_len_px * np.sin(t) / _SCREEN_WIDTH,
            hip_y - torso_len_px * np.cos(t) / _SCREEN_HEIGHT,
        ],
        dtype=np.float32,
    )
    g = np.radians(leg_deg)
    ankle = np.array(
        [
            cx + leg_len_px * np.sin(g) / _SCREEN_WIDTH,
            hip_y + leg_len_px * np.cos(g) / _SCREEN_HEIGHT,
        ],
        dtype=np.float32,
    )

    kp[_L_SHOULDER] = kp[_R_SHOULDER] = shoulder
    kp[_L_HIP] = kp[_R_HIP] = hip
    kp[_L_ANKLE] = kp[_R_ANKLE] = ankle
    return kp


def _keypoints_conf_with_legs(*, ankles: bool = True, knees: bool = False) -> np.ndarray:
    conf = np.zeros(17, dtype=np.float32)
    conf[[_L_SHOULDER, _R_SHOULDER, _L_HIP, _R_HIP]] = 1.0
    if ankles:
        conf[[_L_ANKLE, _R_ANKLE]] = 1.0
    if knees:
        conf[[_L_KNEE, _R_KNEE]] = 1.0
    return conf


def _bending_pose(track_id: int = 1) -> PersonPose:
    """허리를 숙여 작업하는 자세 - 상체는 70도 기울었지만 다리는 수직.

    수치는 실제 오탐 영상(카메라 3, 2026-09-11 09:05)에서 측정한 값 기준이다:
    torso 63~78도, leg 2~9도, bbox_ar 0.5~0.83(세로가 여전히 길다).
    """
    return PersonPose(
        track_id=track_id,
        xyxy=[0.42, 0.3, 0.58, 0.72],  # bbox_ar ≈ 0.55
        conf=0.9,
        keypoints=_keypoints_with_legs(torso_deg=70, leg_deg=7),
        keypoints_conf=_keypoints_conf_with_legs(),
        screen_width=_SCREEN_WIDTH,
        screen_height=_SCREEN_HEIGHT,
    )


def _fallen_pose_with_legs(track_id: int = 1) -> PersonPose:
    """진짜 전도 - 상체와 하체가 같이 누웠다."""
    return PersonPose(
        track_id=track_id,
        xyxy=[0.15, 0.35, 0.85, 0.5],
        conf=0.9,
        keypoints=_keypoints_with_legs(torso_deg=85, leg_deg=88),
        keypoints_conf=_keypoints_conf_with_legs(),
        screen_width=_SCREEN_WIDTH,
        screen_height=_SCREEN_HEIGHT,
    )


def test_extract_fall_features_reports_leg_angle_from_ankles() -> None:
    feats = extract_fall_features(
        _keypoints_with_legs(torso_deg=70, leg_deg=7),
        _keypoints_conf_with_legs(),
        xyxy=[0.42, 0.3, 0.58, 0.72],
        screen_width=_SCREEN_WIDTH,
        screen_height=_SCREEN_HEIGHT,
    )

    assert feats["torso_angle"] == pytest.approx(70, abs=1)
    assert feats["leg_angle"] == pytest.approx(7, abs=1)


def test_extract_fall_features_falls_back_to_knees_when_ankles_hidden() -> None:
    """현장 앵글에서는 발목이 먼저 가려지고 무릎만 남는 경우가 잦다."""
    keypoints = _keypoints_with_legs(torso_deg=70, leg_deg=7)
    keypoints[_L_KNEE] = keypoints[_R_KNEE] = keypoints[_L_ANKLE]

    feats = extract_fall_features(
        keypoints,
        _keypoints_conf_with_legs(ankles=False, knees=True),
        xyxy=[0.42, 0.3, 0.58, 0.72],
        screen_width=_SCREEN_WIDTH,
        screen_height=_SCREEN_HEIGHT,
    )

    assert feats["leg_angle"] == pytest.approx(7, abs=1)


def test_extract_fall_features_omits_leg_angle_when_lower_body_hidden() -> None:
    feats = extract_fall_features(
        _keypoints_with_legs(torso_deg=70, leg_deg=7),
        _keypoints_conf_with_legs(ankles=False),
        xyxy=[0.42, 0.3, 0.58, 0.72],
        screen_width=_SCREEN_WIDTH,
        screen_height=_SCREEN_HEIGHT,
    )

    assert "leg_angle" not in feats
    assert "torso_angle" in feats


def test_check_does_not_fire_for_worker_bending_over() -> None:
    """회귀 방지: 숙여 작업하는 동안 상체 각도 지속 조건이 충족돼도 전도가 아니다."""
    detector = FallDetector(inference_interval_sec=0.5)

    results = []
    for _ in range(20):
        results = detector.check("cam1", [_bending_pose()])

    assert results == []


def test_check_does_not_fire_when_bending_starts_abruptly() -> None:
    """급증 추세 조건도 하체가 수직이면 확정에 쓰이면 안 된다."""
    detector = FallDetector(inference_interval_sec=0.5)

    upright = PersonPose(
        track_id=1,
        xyxy=[0.45, 0.2, 0.55, 0.8],
        conf=0.9,
        keypoints=_keypoints_with_legs(torso_deg=3, leg_deg=3),
        keypoints_conf=_keypoints_conf_with_legs(),
        screen_width=_SCREEN_WIDTH,
        screen_height=_SCREEN_HEIGHT,
    )

    for _ in range(6):
        detector.check("cam1", [upright])

    results = []
    for _ in range(4):
        results = detector.check("cam1", [_bending_pose()])

    assert results == []


def test_check_still_confirms_fall_when_lower_body_also_lying() -> None:
    detector = FallDetector(inference_interval_sec=0.5)

    results = []
    for _ in range(10):
        results = detector.check("cam1", [_fallen_pose_with_legs()])

    assert [r.track_id for r in results] == [1]


def test_check_uses_bbox_shape_when_lower_body_not_visible() -> None:
    """하체가 안 보이면 leg_angle이 없어 누운 실루엣(bbox_ar)으로만 뒷받침한다."""
    detector = FallDetector(inference_interval_sec=0.5)

    hidden_legs = PersonPose(
        track_id=1,
        xyxy=[0.15, 0.35, 0.85, 0.5],  # bbox_ar ≈ 6.2
        conf=0.9,
        keypoints=_keypoints_with_legs(torso_deg=85, leg_deg=88),
        keypoints_conf=_keypoints_conf_with_legs(ankles=False),
        screen_width=_SCREEN_WIDTH,
        screen_height=_SCREEN_HEIGHT,
    )

    results = []
    for _ in range(10):
        results = detector.check("cam1", [hidden_legs])

    assert [r.track_id for r in results] == [1]


def test_evaluate_reason_explains_why_bending_was_rejected() -> None:
    """임계값 조정에 쓰는 근거 문자열 - DEBUG 로그로도 나간다."""
    detector = FallDetector(inference_interval_sec=0.5)

    for _ in range(10):
        detector.check("cam1", [_bending_pose()])

    is_fallen, reason = detector._evaluate(detector._buffers[("cam1", 1)])

    assert is_fallen is False
    assert "하체가 수직" in reason
