"""문 개폐 상태 감지 — 마커별 독립 기준 이탈 방식(양쪽 여닫이/안전바형 문).

두 문짝이 각자 힌지를 중심으로 카메라 쪽으로 열리는 구조(예: 안전바형 게이트)를
전제로 한다. 

그래서 마커를 서로 비교하지 않고, 마커마다 캘리브레이션된 "닫힘" 기준(기준
위치, 기준 면적)에서 얼마나 벗어났는지를 각각 독립적으로 검사한다. 문짝 중
하나라도 기준을 벗어나면 문 전체를 OPEN으로 판정한다.

안전 정책: 마커가 검출되지 않으면(가려짐, 조명 문제 등) 상태를 알 수 없다고
방치하지 않고 OPEN(위험 우선)으로 간주한다.

"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import StrEnum
from functools import lru_cache
from typing import Any

import cv2
import numpy as np


class DoorState(StrEnum):
    """문 개폐 상태."""

    OPEN = "OPEN"
    CLOSED = "CLOSED"


@dataclass(frozen=True)
class LeafCalibration:
    """마커 하나(문짝 하나)의 "닫힘" 기준(오프라인 캘리브레이션 산출값)."""

    marker_id: int
    closed_center_x: float
    closed_center_y: float
    closed_area: float
    max_position_shift_px: float
    max_area_ratio_diff: float


@dataclass(frozen=True)
class DoorCalibration:
    """문 하나에 대한 캘리브레이션(문짝마다 LeafCalibration 1개씩)."""

    leaves: tuple[LeafCalibration, ...]
    dictionary_name: str = "DICT_4X4_50"
    min_marker_area_px: float = 20.0


@dataclass
class MarkerReading:
    """마커 1개의 판독 결과(픽셀 좌표/크기)."""

    marker_id: int
    center_x: float
    center_y: float
    area: float


@dataclass
class LeafStateResult:
    """문짝 하나(마커 하나)의 판정 결과."""

    marker_id: int
    state: DoorState
    position_shift_px: float | None  # 마커 미검출 시 None
    area_ratio_diff: float | None  # 마커 미검출 시 None


@dataclass
class DoorStateResult:
    """문 하나에 대한 이번 프레임의 판정 결과(문짝별 상세 포함).

    문 개폐는 zone(구역) 개념을 쓰지 않는다(카메라 1대 = 문 1개, DOOR_OPEN은
    zone_id 없이 카메라 단위로 이벤트를 생성함 - pipeline_config/general_camera.py
    참고). `camera_id`는 순수 식별/로깅용이라 DB에 그대로 쓰이지 않는다.
    """

    camera_id: int
    state: DoorState  # 문짝 중 하나라도 OPEN이면 OPEN
    leaves: tuple[LeafStateResult, ...]


def _get_aruco_dictionary(name: str) -> cv2.aruco.Dictionary:
    """딕셔너리 이름 문자열(예: "DICT_4X4_50")을 실제 cv2 Dictionary 객체로 변환한다."""
    dict_id = getattr(cv2.aruco, name)
    return cv2.aruco.getPredefinedDictionary(dict_id)


def _get_detector_params() -> cv2.aruco.DetectorParameters:
    """실기(NVR 스냅샷) 검증 결과에 맞춘 완화된 검출 파라미터.

    기본 cv2.aruco.DetectorParameters()로는 실제 카메라 화질(JPEG 압축,
    비스듬한 촬영 각도)에서 마커가 전혀 검출되지 않았다 — 적응형 임계값
    윈도우 범위를 넓히고, 마커 둘레/근사 허용치를 완화하고, 서브픽셀 코너
    보정을 켜야 실제 프레임에서 검출됐다.
    """
    params = cv2.aruco.DetectorParameters()
    params.adaptiveThreshWinSizeMin = 3
    params.adaptiveThreshWinSizeMax = 53
    params.adaptiveThreshWinSizeStep = 4
    params.minMarkerPerimeterRate = 0.01
    params.maxMarkerPerimeterRate = 4.0
    params.polygonalApproxAccuracyRate = 0.08
    params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    params.errorCorrectionRate = 0.8
    return params


@lru_cache(maxsize=8)
def _get_detector(dictionary_name: str) -> cv2.aruco.ArucoDetector:
    """딕셔너리별로 ArucoDetector를 한 번만 만들어 재사용한다.

    프레임마다 새로 만들면(특히 서브픽셀 코너 보정 등으로 무거워진 파라미터
    조합에서) 불필요한 오버헤드가 커서, 실시간 미리보기(watch_door_state.py)의
    성능 문제 원인 중 하나였다.
    """
    dictionary = _get_aruco_dictionary(dictionary_name)
    return cv2.aruco.ArucoDetector(dictionary, _get_detector_params())


def _detect_markers_raw(
    frame: np.ndarray,
    marker_ids: frozenset[int],
    dictionary_name: str,
    min_marker_area_px: float,
) -> list[MarkerReading]:
    detector = _get_detector(dictionary_name)
    corners, ids, _ = detector.detectMarkers(frame)

    if ids is None:
        return []

    readings: list[MarkerReading] = []
    for marker_corners, marker_id in zip(corners, ids.flatten(), strict=True):
        if int(marker_id) not in marker_ids:
            continue

        points = marker_corners.reshape(4, 2)
        area = float(cv2.contourArea(points))
        if area < min_marker_area_px:
            continue

        center_x, center_y = points.mean(axis=0)
        readings.append(MarkerReading(int(marker_id), float(center_x), float(center_y), area))

    return readings


def detect_markers(frame: np.ndarray, calibration: DoorCalibration) -> list[MarkerReading]:
    """프레임에서 캘리브레이션에 등록된 마커 ID들을 찾아 좌표/크기를 반환한다."""
    marker_ids = frozenset(leaf.marker_id for leaf in calibration.leaves)
    return _detect_markers_raw(
        frame, marker_ids, calibration.dictionary_name, calibration.min_marker_area_px
    )


def calibrate_door(
    frame: np.ndarray,
    marker_ids: tuple[int, ...],
    *,
    dictionary_name: str = "DICT_4X4_50",
    min_marker_area_px: float = 20.0,
    max_position_shift_px: float = 10.0,
    max_area_ratio_diff: float = 0.2,
) -> DoorCalibration:
    """문이 닫힌 상태의 프레임에서 마커들을 읽어 DoorCalibration을 만든다(1회성 오프라인 작업).

    marker_ids 중 하나라도 이 프레임에서 검출되지 않으면 ValueError를 던진다
    (닫힌 상태의 기준 프레임이어야 하므로, 이 시점엔 모든 마커가 보여야 정상).
    """
    readings = _detect_markers_raw(
        frame, frozenset(marker_ids), dictionary_name, min_marker_area_px
    )
    readings_by_id = {r.marker_id: r for r in readings}

    missing = [marker_id for marker_id in marker_ids if marker_id not in readings_by_id]
    if missing:
        raise ValueError(f"캘리브레이션 프레임에서 마커를 찾지 못했습니다: {missing}")

    leaves = tuple(
        LeafCalibration(
            marker_id=marker_id,
            closed_center_x=readings_by_id[marker_id].center_x,
            closed_center_y=readings_by_id[marker_id].center_y,
            closed_area=readings_by_id[marker_id].area,
            max_position_shift_px=max_position_shift_px,
            max_area_ratio_diff=max_area_ratio_diff,
        )
        for marker_id in marker_ids
    )

    return DoorCalibration(
        leaves=leaves, dictionary_name=dictionary_name, min_marker_area_px=min_marker_area_px
    )


def _position_shift_px(reading: MarkerReading, leaf: LeafCalibration) -> float:
    """현재 검출 위치와 캘리브레이션 기준점 사이의 유클리드 거리(px)."""
    return float(
        np.hypot(reading.center_x - leaf.closed_center_x, reading.center_y - leaf.closed_center_y)
    )


def _area_ratio_diff(current_area: float, closed_area: float) -> float:
    """현재 면적과 캘리브레이션 기준 면적 사이의 변화율(0~1)."""
    return abs(current_area - closed_area) / max(current_area, closed_area)


def detect_leaf_state(reading: MarkerReading | None, leaf: LeafCalibration) -> LeafStateResult:
    """문짝 하나(마커 하나)의 개폐 상태를 독립적으로 판정한다.

    마커가 검출되지 않으면 안전 우선 원칙에 따라 OPEN으로 간주한다.
    """
    if reading is None:
        return LeafStateResult(leaf.marker_id, DoorState.OPEN, None, None)

    position_shift_px = _position_shift_px(reading, leaf)
    area_ratio_diff = _area_ratio_diff(reading.area, leaf.closed_area)

    if position_shift_px > leaf.max_position_shift_px or area_ratio_diff > leaf.max_area_ratio_diff:
        state = DoorState.OPEN
    else:
        state = DoorState.CLOSED

    return LeafStateResult(leaf.marker_id, state, position_shift_px, area_ratio_diff)


def detect_door_state_from_readings(
    readings: list[MarkerReading], camera_id: int, calibration: DoorCalibration
) -> DoorStateResult:
    """이미 검출된 마커 목록으로 문짝별 상태를 판정한다(프레임 재검출 없음).

    같은 프레임에 대해 판정(detect_door_state)과 시각화(render_debug_overlay)를
    둘 다 해야 할 때, ArUco 검출(무거운 연산)을 한 번만 하고 그 결과를
    재사용하기 위한 버전 — detect_door_state는 이 함수의 편의 래퍼다.
    """
    readings_by_id = {r.marker_id: r for r in readings}

    leaf_results = tuple(
        detect_leaf_state(readings_by_id.get(leaf.marker_id), leaf) for leaf in calibration.leaves
    )

    overall_state = (
        DoorState.OPEN
        if any(leaf.state is DoorState.OPEN for leaf in leaf_results)
        else DoorState.CLOSED
    )

    return DoorStateResult(camera_id=camera_id, state=overall_state, leaves=leaf_results)


def detect_door_state(
    frame: np.ndarray, camera_id: int, calibration: DoorCalibration
) -> DoorStateResult:
    """문 하나에 대해 문짝별 상태를 독립 판정하고, 하나라도 OPEN이면 전체를 OPEN으로 본다.

    프레임에서 매번 새로 마커를 검출한다 — 같은 프레임으로 render_debug_overlay도
    그려야 한다면, detect_markers를 직접 한 번만 호출해 그 결과를
    detect_door_state_from_readings와 render_debug_overlay에 함께 넘겨서
    중복 검출을 피하는 게 좋다.
    """
    readings = detect_markers(frame, calibration)
    return detect_door_state_from_readings(readings, camera_id, calibration)


# --- 디바운스(플리커링 대응) --------------------------------------------------


@dataclass
class LeafStabilizer:
    """문짝 하나(마커 하나)의 "미검출로 인한 OPEN" 판정만 디바운스한다.

    위치/면적 이탈로 인한 OPEN(마커는 보이는데 기준을 벗어난 경우)은 실제
    신호이므로 디바운스 없이 즉시 반영한다. 마커가 아예 안 보이는 경우만
    hold_missing_seconds만큼 연속돼야 OPEN으로 확정하고, 그 전까지는 직전
    상태를 유지한다.
    """

    hold_missing_seconds: float = 5.0

    _last_state: DoorState = field(default=DoorState.CLOSED, init=False)
    _missing_since: float | None = field(default=None, init=False)

    def stabilize(self, leaf_result: LeafStateResult, now: float | None = None) -> DoorState:
        """now(초 단위 타임스탬프, 기본 time.monotonic())를 기준으로 안정화한다."""
        if now is None:
            now = time.monotonic()

        if leaf_result.position_shift_px is None:  # 마커 미검출
            if self._missing_since is None:
                self._missing_since = now
            if now - self._missing_since <= self.hold_missing_seconds:
                return self._last_state
            self._last_state = DoorState.OPEN
            return self._last_state

        self._missing_since = None
        self._last_state = leaf_result.state
        return self._last_state


@dataclass
class DoorStabilizer:
    """문 하나에 대해 문짝별 LeafStabilizer를 관리하고 종합한다.

    문(zone) 하나당 인스턴스 하나를 두고 매 호출마다 재사용한다 — 내부에
    문짝별 직전 상태를 들고 있는 상태 저장형 컴포넌트다.
    """

    hold_missing_seconds: float = 5.0

    _leaf_stabilizers: dict[int, LeafStabilizer] = field(default_factory=dict, init=False)

    def stabilize(self, result: DoorStateResult, now: float | None = None) -> DoorState:
        """이번 판정(DoorStateResult)을 디바운스해 안정화한다."""
        if now is None:
            now = time.monotonic()

        stabilized_states = []
        for leaf_result in result.leaves:
            leaf_stabilizer = self._leaf_stabilizers.setdefault(
                leaf_result.marker_id, LeafStabilizer(self.hold_missing_seconds)
            )
            stabilized_states.append(leaf_stabilizer.stabilize(leaf_result, now))

        return (
            DoorState.OPEN
            if any(state is DoorState.OPEN for state in stabilized_states)
            else DoorState.CLOSED
        )

    def stabilized_leaf_states(self) -> dict[int, DoorState]:
        """가장 최근 stabilize() 호출 기준, 문짝(마커)별 안정화된 상태를 반환한다.

        render_debug_overlay에서 개별 마커 라벨을 raw(디바운스 전) 대신 안정화된
        값으로 표시하고 싶을 때 쓴다 — 그렇지 않으면 마커 검출이 플리커링할 때마다
        라벨이 매 프레임 깜빡여서 실제로는 안정적인 상황도 불안해 보일 수 있다.
        """
        return {marker_id: s._last_state for marker_id, s in self._leaf_stabilizers.items()}


# --- 캘리브레이션 직렬화 -----------------------------------------------------
# 카메라(문)마다 설치 위치/각도가 달라 캘리브레이션 값이 전부 다르다. 현장에서
# 카메라별로 1회 캘리브레이션한 결과를 파일로 저장해두고, 감지 시점에 그대로
# 불러와 쓸 수 있도록 dict<->DoorCalibration 변환만 제공한다(실제 파일 I/O는
# 호출자 책임 — calibration/calibrate_door.py 참고).


def calibration_to_dict(calibration: DoorCalibration) -> dict[str, Any]:
    """DoorCalibration을 JSON으로 저장 가능한 dict로 변환한다."""
    return {
        "dictionary_name": calibration.dictionary_name,
        "min_marker_area_px": calibration.min_marker_area_px,
        "leaves": [
            {
                "marker_id": leaf.marker_id,
                "closed_center_x": leaf.closed_center_x,
                "closed_center_y": leaf.closed_center_y,
                "closed_area": leaf.closed_area,
                "max_position_shift_px": leaf.max_position_shift_px,
                "max_area_ratio_diff": leaf.max_area_ratio_diff,
            }
            for leaf in calibration.leaves
        ],
    }


def calibration_from_dict(data: dict[str, Any]) -> DoorCalibration:
    """calibration_to_dict()의 역변환."""
    leaves = tuple(LeafCalibration(**leaf) for leaf in data["leaves"])
    return DoorCalibration(
        leaves=leaves,
        dictionary_name=data.get("dictionary_name", "DICT_4X4_50"),
        min_marker_area_px=data.get("min_marker_area_px", 20.0),
    )


# --- 디버그 시각화 -----------------------------------------------------------


def render_debug_overlay(
    frame: np.ndarray,
    calibration: DoorCalibration,
    result: DoorStateResult,
    stabilized_state: DoorState | None = None,
    readings: list[MarkerReading] | None = None,
    stabilized_leaf_states: dict[int, DoorState] | None = None,
) -> np.ndarray:
    """마커 위치/판정 결과를 프레임에 그려 눈으로 확인할 수 있게 한다.

    순수 함수(입력 프레임을 복사해 그린 새 프레임을 반환) — 원본은 변경하지 않는다.
    캘리브레이션 도구/디버그 스크립트에서만 쓰고, 실제 판정 경로(detect_door_state)는
    이 함수를 거치지 않는다.

    stabilized_state를 넘기면 상단의 최종 표시는 그 값을 쓴다(DoorStabilizer를
    함께 쓰는 라이브 미리보기용).

    stabilized_leaf_states(DoorStabilizer.stabilized_leaf_states())를 넘기면
    마커별 원 색상/라벨 상태도 raw(디바운스 전) 대신 안정화된 값으로 표시한다 —
    안 넘기면 기존처럼 이번 프레임의 순간값을 그대로 보여줘서 플리커링 자체를
    눈으로 확인할 수 있다. shift/area_diff 숫자는 넘기든 안 넘기든 항상 raw 값이다
    (디바운스 대상이 아니라 참고용 수치라서).

    readings를 넘기면 프레임을 다시 검출하지 않고 그 값을 그대로 그린다 —
    이미 detect_markers/detect_door_state_from_readings로 검출해 둔 결과가
    있다면 반드시 넘겨서 중복 검출(무거운 연산)을 피해야 한다.
    """
    overlay = frame.copy()
    if readings is None:
        readings = detect_markers(frame, calibration)
    readings_by_id = {r.marker_id: r for r in readings}
    leaves_by_id = {leaf.marker_id: leaf for leaf in calibration.leaves}
    results_by_id = {leaf.marker_id: leaf for leaf in result.leaves}

    for marker_id, leaf in leaves_by_id.items():
        leaf_result = results_by_id[marker_id]
        display_leaf_state = (
            stabilized_leaf_states.get(marker_id, leaf_result.state)
            if stabilized_leaf_states is not None
            else leaf_result.state
        )
        color = (0, 200, 0) if display_leaf_state is DoorState.CLOSED else (0, 0, 255)

        closed_point = (int(leaf.closed_center_x), int(leaf.closed_center_y))
        cv2.drawMarker(overlay, closed_point, (255, 255, 0), cv2.MARKER_CROSS, 20, 2)
        # 실제 판정에 쓰이는 허용 반경(max_position_shift_px)을 그대로 원으로 그린다.
        # 위치가 이 원을 벗어나면 OPEN — 아래 cv2.circle(현재 위치 점)과는 별개다.
        cv2.circle(
            overlay, closed_point, int(leaf.max_position_shift_px), (255, 255, 0), 1
        )

        reading = readings_by_id.get(marker_id)
        if reading is not None:
            current_point = (int(reading.center_x), int(reading.center_y))
            cv2.circle(overlay, current_point, 10, color, 2)
            cv2.line(overlay, closed_point, current_point, color, 1)
            label = (
                f"id={marker_id} shift={leaf_result.position_shift_px:.1f}px "
                f"area_diff={leaf_result.area_ratio_diff:.2f} {display_leaf_state.value}"
            )
            cv2.putText(
                overlay, label, (current_point[0] + 15, current_point[1]),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2,
            )
        else:
            label = f"id={marker_id} NOT DETECTED -> {display_leaf_state.value}"
            cv2.putText(
                overlay, label, (closed_point[0] + 15, closed_point[1]),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2,
            )

    display_state = stabilized_state if stabilized_state is not None else result.state
    overall_color = (0, 200, 0) if display_state is DoorState.CLOSED else (0, 0, 255)
    cv2.putText(
        overlay, f"DOOR: {display_state.value}", (20, 40),
        cv2.FONT_HERSHEY_SIMPLEX, 1.2, overall_color, 3,
    )

    return overlay
