"""`general_camera/door_state.py`(마커별 독립 기준 이탈 방식 문 개폐 판정) 동작 확인.

실제 ArUco 마커를 합성한 프레임으로 검증한다(cv2.aruco.generateImageMarker) —
순수 좌표 mock이 아니라 실제 cv2.aruco 검출기가 마커를 찾아내는 것까지 확인.
"""

import cv2
import numpy as np
import pytest

from app.vision_ai.pipelines.general_camera.door_state import (
    DoorStabilizer,
    DoorState,
    DoorStateResult,
    LeafStateResult,
    calibrate_door,
    detect_door_state,
)

_DICTIONARY = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
_CAMERA_ID = 1
_MARKER_IDS = (1, 2)


def _compose_frame(
    marker_positions: dict[int, tuple[int, int]],
    marker_sizes: dict[int, int] | None = None,
    canvas_size: tuple[int, int] = (400, 600),
) -> np.ndarray:
    """지정된 위치/크기에 ArUco 마커를 합성한 흰 배경 프레임을 만든다."""
    frame = np.full((canvas_size[0], canvas_size[1], 3), 255, dtype=np.uint8)
    sizes = marker_sizes or {}
    for marker_id, (center_x, center_y) in marker_positions.items():
        size = sizes.get(marker_id, 80)
        marker = cv2.aruco.generateImageMarker(_DICTIONARY, marker_id, size)
        marker_bgr = cv2.cvtColor(marker, cv2.COLOR_GRAY2BGR)
        x1, y1 = center_x - size // 2, center_y - size // 2
        frame[y1 : y1 + size, x1 : x1 + size] = marker_bgr
    return frame


_CLOSED_POSITIONS = {1: (150, 200), 2: (450, 200)}


def _closed_calibration(**overrides: float) -> "object":
    closed_frame = _compose_frame(_CLOSED_POSITIONS)
    defaults = {"max_position_shift_px": 15.0, "max_area_ratio_diff": 0.2}
    defaults.update(overrides)
    return calibrate_door(closed_frame, _MARKER_IDS, **defaults)


def test_calibrate_door_captures_closed_reference_from_frame() -> None:
    calibration = _closed_calibration()

    assert {leaf.marker_id for leaf in calibration.leaves} == {1, 2}
    leaf1 = next(leaf for leaf in calibration.leaves if leaf.marker_id == 1)
    assert leaf1.closed_center_x == pytest.approx(150, abs=1)
    assert leaf1.closed_center_y == pytest.approx(200, abs=1)


def test_calibrate_door_raises_when_marker_missing() -> None:
    frame = _compose_frame({1: (150, 200)})  # marker 2 없음

    with pytest.raises(ValueError):
        calibrate_door(frame, _MARKER_IDS)


def test_door_is_closed_when_both_leaves_unchanged() -> None:
    calibration = _closed_calibration()
    frame = _compose_frame(_CLOSED_POSITIONS)

    result = detect_door_state(frame, _CAMERA_ID, calibration)

    assert result.state is DoorState.CLOSED
    assert all(leaf.state is DoorState.CLOSED for leaf in result.leaves)


def test_door_is_open_when_one_leaf_moves_away_from_closed_position() -> None:
    calibration = _closed_calibration(max_position_shift_px=15.0)
    # marker 2만 크게 이동(문짝 하나만 열림)
    frame = _compose_frame({1: (150, 200), 2: (500, 250)})

    result = detect_door_state(frame, _CAMERA_ID, calibration)

    assert result.state is DoorState.OPEN
    leaf1 = next(leaf for leaf in result.leaves if leaf.marker_id == 1)
    leaf2 = next(leaf for leaf in result.leaves if leaf.marker_id == 2)
    assert leaf1.state is DoorState.CLOSED
    assert leaf2.state is DoorState.OPEN


def test_door_is_open_when_one_leaf_grows_in_area_toward_camera() -> None:
    """카메라 쪽으로 다가오며 커지는 경우(위치는 거의 그대로, 면적만 커짐)도 OPEN으로 잡는다."""
    calibration = _closed_calibration(max_area_ratio_diff=0.2)
    # marker 2를 훨씬 크게(카메라에 가까워진 것처럼) 렌더링, 위치는 거의 동일
    frame = _compose_frame({1: (150, 200), 2: (450, 200)}, marker_sizes={2: 200})

    result = detect_door_state(frame, _CAMERA_ID, calibration)

    assert result.state is DoorState.OPEN
    leaf2 = next(leaf for leaf in result.leaves if leaf.marker_id == 2)
    assert leaf2.state is DoorState.OPEN
    assert leaf2.area_ratio_diff is not None
    assert leaf2.area_ratio_diff > 0.2


def test_door_is_open_when_a_marker_is_not_detected() -> None:
    """마커가 안 보이면(가려짐 등) 안전 우선으로 OPEN 처리한다."""
    calibration = _closed_calibration()
    frame = _compose_frame({1: (150, 200)})  # marker 2 가려짐

    result = detect_door_state(frame, _CAMERA_ID, calibration)

    assert result.state is DoorState.OPEN
    leaf2 = next(leaf for leaf in result.leaves if leaf.marker_id == 2)
    assert leaf2.state is DoorState.OPEN
    assert leaf2.position_shift_px is None
    assert leaf2.area_ratio_diff is None


def test_door_is_open_when_both_markers_missing() -> None:
    calibration = _closed_calibration()
    frame = np.full((400, 600, 3), 255, dtype=np.uint8)

    result = detect_door_state(frame, _CAMERA_ID, calibration)

    assert result.state is DoorState.OPEN
    assert all(leaf.state is DoorState.OPEN for leaf in result.leaves)


def _result(*, marker1_missing: bool = False, marker2_missing: bool = False) -> DoorStateResult:
    def _leaf(marker_id: int, missing: bool) -> LeafStateResult:
        if missing:
            return LeafStateResult(marker_id, DoorState.OPEN, None, None)
        return LeafStateResult(marker_id, DoorState.CLOSED, 0.0, 0.0)

    leaves = (_leaf(1, marker1_missing), _leaf(2, marker2_missing))
    state = DoorState.OPEN if marker1_missing or marker2_missing else DoorState.CLOSED
    return DoorStateResult(camera_id=_CAMERA_ID, state=state, leaves=leaves)


def test_stabilizer_holds_closed_through_brief_flicker() -> None:
    """실기에서 확인된 플리커링(같은 장면인데 검출 성공/실패가 오감) 상황을 재현.

    프레임 "횟수"가 아니라 "시간"으로 디바운스하므로, 호출마다 명시적인
    타임스탬프(now)를 넘겨 폴링 주기와 무관하게 결정적으로 검증한다.
    """
    stabilizer = DoorStabilizer(hold_missing_seconds=5.0)

    assert stabilizer.stabilize(_result(), now=0.0) is DoorState.CLOSED
    # marker1이 3초간 연속 미검출 -> hold_missing_seconds(5) 안이라 여전히 CLOSED 유지
    assert stabilizer.stabilize(_result(marker1_missing=True), now=1.0) is DoorState.CLOSED
    assert stabilizer.stabilize(_result(marker1_missing=True), now=2.0) is DoorState.CLOSED
    assert stabilizer.stabilize(_result(marker1_missing=True), now=3.0) is DoorState.CLOSED
    # 다시 검출 성공 -> 미검출 시작 시각 리셋, CLOSED 유지
    assert stabilizer.stabilize(_result(), now=4.0) is DoorState.CLOSED


def test_stabilized_leaf_states_shows_calm_state_during_flicker() -> None:
    """개별 마커 라벨을 안정화된 값으로 표시할 때 쓰는 API — 플리커링 중에도 CLOSED 유지."""
    stabilizer = DoorStabilizer(hold_missing_seconds=5.0)

    stabilizer.stabilize(_result(), now=0.0)
    stabilizer.stabilize(_result(marker1_missing=True), now=1.0)

    leaf_states = stabilizer.stabilized_leaf_states()

    assert leaf_states[1] is DoorState.CLOSED  # 미검출 중이지만 hold_missing_seconds 안이라 유지
    assert leaf_states[2] is DoorState.CLOSED


def test_stabilizer_confirms_open_after_missing_duration_exceeds_hold() -> None:
    stabilizer = DoorStabilizer(hold_missing_seconds=2.0)

    stabilizer.stabilize(_result(), now=0.0)
    assert stabilizer.stabilize(_result(marker1_missing=True), now=0.5) is DoorState.CLOSED
    assert stabilizer.stabilize(_result(marker1_missing=True), now=1.5) is DoorState.CLOSED
    # 미검출 시작(0.5) 이후 2.6초 경과 -> hold_missing_seconds(2.0) 초과 -> OPEN 확정
    assert stabilizer.stabilize(_result(marker1_missing=True), now=3.1) is DoorState.OPEN


def test_stabilizer_reflects_real_movement_immediately_without_debounce() -> None:
    """마커가 보이는데 위치/면적이 기준을 벗어난 경우(진짜 신호)는 디바운스 없이 즉시 OPEN."""
    stabilizer = DoorStabilizer(hold_missing_seconds=5.0)
    stabilizer.stabilize(_result(), now=0.0)

    moved_leaf = LeafStateResult(2, DoorState.OPEN, position_shift_px=50.0, area_ratio_diff=0.01)
    result = DoorStateResult(
        camera_id=_CAMERA_ID,
        state=DoorState.OPEN,
        leaves=(LeafStateResult(1, DoorState.CLOSED, 0.0, 0.0), moved_leaf),
    )

    assert stabilizer.stabilize(result, now=0.1) is DoorState.OPEN
