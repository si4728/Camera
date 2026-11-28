"""`app/services/orchestration/general_camera_processing.py`(일반 카메라 프레임 1장
처리) 동작 확인.

`GeneralCameraDetector.process_frame()`은 실제 onnx 모델이 있어야 해서, 여기서는
같은 인터페이스를 흉내 낸 가짜 detector(`_FakeDetector`)로 대체한다 — 이 모듈이
검증해야 할 것은 추론 자체가 아니라 "판정 결과를 받아서 올바르게 저장·전송하는지"다.
"""

from collections.abc import Generator
from datetime import datetime
from typing import Any

import cv2
import numpy as np
import pytest
from sqlalchemy import event as sa_event
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    Camera,
    Event,
    EventObject,
    EventObjectPosition,
    EventSendLog,
    EventType,
    NvrInfo,
    ThresholdSetting,
    Zone,
)
from app.services.orchestration.general_camera_processing import (
    process_door_frame,
    process_fall_frame,
    process_general_camera_frame,
    process_ppe_frame,
)
from app.services.pipeline_config.general_camera import GeneralCameraRuntimeConfig
from app.vision_ai.pipelines.general_camera.collision import CollisionResult
from app.vision_ai.pipelines.general_camera.detector import PersonPose, PPEDetection
from app.vision_ai.pipelines.general_camera.door_state import DoorStabilizer, calibrate_door
from app.vision_ai.pipelines.general_camera.fall import FallResult
from app.vision_ai.pipelines.general_camera.intrusion import IntrusionResult
from tests.conftest import autoincrement_pk, create_sqlite_engine

_FRAME = np.zeros((10, 10, 3), dtype=np.uint8)
_DETECTED_AT = datetime(2026, 8, 9, 12, 0, 0)


class _FakeDetector:
    """`GeneralCameraDetector.process_frame()`과 같은 인터페이스를 흉내 낸 테스트 더블."""

    def __init__(
        self,
        intrusion_results: list[IntrusionResult] | None = None,
        collision_results: list[CollisionResult] | None = None,
    ) -> None:
        self.intrusion_results = intrusion_results or []
        self.collision_results = collision_results or []
        self.calls: list[dict[str, Any]] = []

    def process_frame(
        self,
        cam_id: str,
        frame: np.ndarray,
        *,
        zones: list[dict],
        collision_pairs: list[tuple[str, str]],
        intrusion_detector: object,
        collision_detector: object,
    ) -> dict:
        self.calls.append({"cam_id": cam_id, "zones": zones, "collision_pairs": collision_pairs})
        return {
            "tracks_by_class": {},
            "intrusion_results": self.intrusion_results,
            "collision_results": self.collision_results,
        }


class _FakePPEDetector:
    """`PPEDetector.detect_all()`과 같은 인터페이스를 흉내 낸 테스트 더블."""

    def __init__(self, detections: list[PPEDetection] | None = None) -> None:
        self.detections = detections or []
        self.calls: list[str] = []

    def detect_all(self, cam_id: str, frame: np.ndarray) -> list[PPEDetection]:
        self.calls.append(cam_id)
        return self.detections


class _FakePoseDetector:
    """`PoseDetector.detect_and_track()`과 같은 인터페이스를 흉내 낸 테스트 더블."""

    def __init__(self, poses: list[PersonPose] | None = None) -> None:
        self.poses = poses or []
        self.calls: list[str] = []

    def detect_and_track(self, cam_id: str, frame: np.ndarray) -> list[PersonPose]:
        self.calls.append(cam_id)
        return self.poses


class _FakeFallDetector:
    """`FallDetector.check()`과 같은 인터페이스를 흉내 낸 테스트 더블."""

    def __init__(self, results: list[FallResult] | None = None) -> None:
        self.results = results or []
        self.calls: list[str] = []

    def check(self, cam_id: str, poses: list[PersonPose]) -> list[FallResult]:
        self.calls.append(cam_id)
        return self.results


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Generator[Session, None, None]:
    engine = create_sqlite_engine(
        NvrInfo.__table__,
        Camera.__table__,
        Zone.__table__,
        EventType.__table__,
        ThresholdSetting.__table__,
        Event.__table__,
        EventObject.__table__,
        EventObjectPosition.__table__,
        EventSendLog.__table__,
    )
    listeners = [
        (NvrInfo, autoincrement_pk(NvrInfo, "nvr_id")),
        (Camera, autoincrement_pk(Camera, "camera_id")),
        (Zone, autoincrement_pk(Zone, "zone_id")),
        (Event, autoincrement_pk(Event, "event_id")),
        (EventObject, autoincrement_pk(EventObject, "event_object_id")),
        (EventObjectPosition, autoincrement_pk(EventObjectPosition, "position_id")),
        (EventSendLog, autoincrement_pk(EventSendLog, "send_log_id")),
    ]
    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    try:
        yield session
    finally:
        session.close()
        for model, listener in listeners:
            sa_event.remove(model, "before_insert", listener)
        engine.dispose()


def _seed_camera(db: Session, **overrides: Any) -> Camera:
    nvr = NvrInfo(
        nvr_name="엠스톤 NVR 1호기",
        ip_address="192.168.0.10",
        port=8080,
        account_id="onbranding",
        account_password="encrypted",
        api_base_url="http://192.168.0.10:8080",
    )
    db.add(nvr)
    db.flush()

    base: dict[str, Any] = {
        "nvr_id": nvr.nvr_id,
        "channel_no": 1,
        "camera_name": "일반 카메라",
        "camera_type": "GENERAL",
        "screen_width": 1920,
        "screen_height": 1080,
    }
    base.update(overrides)
    camera = Camera(**base)
    db.add(camera)
    db.commit()
    db.refresh(camera)
    return camera


def _seed_event_type(db: Session, event_type_code: str, **overrides: Any) -> None:
    base: dict[str, Any] = {"event_type_code": event_type_code, "event_type_name": event_type_code}
    base.update(overrides)
    db.add(EventType(**base))
    db.commit()


def _seed_zone(db: Session, camera: Camera) -> Zone:
    """Event.zone_id는 zone.zone_id를 참조하는 FK라, config dict에만 있는 가짜
    zone_id가 아니라 실제 DB에 존재하는 zone이 있어야 한다."""
    zone = Zone(
        camera_id=camera.camera_id,
        zone_name="정문",
        polygon_points=[{"x": 0, "y": 0}, {"x": 100, "y": 0}, {"x": 100, "y": 100}],
        screen_width=1920,
        screen_height=1080,
    )
    db.add(zone)
    db.commit()
    db.refresh(zone)
    return zone


def _config_for_zone(zone_id: int) -> GeneralCameraRuntimeConfig:
    return GeneralCameraRuntimeConfig(
        zones=[
            {
                "zone_id": zone_id,
                "polygon_points": [{"x": 0, "y": 0}, {"x": 100, "y": 0}, {"x": 100, "y": 100}],
                "target_classes": ["person"],
                "warning_margin_px": 30,
                "screen_width": 1920,
                "screen_height": 1080,
            }
        ],
        collision_pairs=[("person", "forklift")],
        ppe_enabled_cls_names=set(),
    )


# 구역이 필요 없는 테스트(collision/빈 결과)용 — 실제 zone 시딩 없이도 FK 문제가 없다.
_EMPTY_ZONE_CONFIG = GeneralCameraRuntimeConfig(
    zones=[], collision_pairs=[("person", "forklift")], ppe_enabled_cls_names=set()
)

# PPE 테스트용 — helmet_no_wear 위반 클래스만 켜둔 설정.
_PPE_HELMET_CONFIG = GeneralCameraRuntimeConfig(
    zones=[], collision_pairs=[], ppe_enabled_cls_names={"helmet_no_wear"}
)


def test_intrusion_result_creates_event_and_sends_start(db: Session) -> None:
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera)
    _seed_event_type(db, "VIRTUAL_FENCE")
    config = _config_for_zone(zone.zone_id)
    detector = _FakeDetector(
        intrusion_results=[
            IntrusionResult(
                track_id=1,
                cls_name="person",
                zone_id=zone.zone_id,
                risk_level="DANGER",
                xyxy=[0.05, 0.18, 0.08, 0.24],
            )
        ]
    )

    process_general_camera_frame(
        db,
        camera=camera,
        frame=_FRAME,
        detector=detector,
        intrusion_detector=object(),
        collision_detector=object(),
        config=config,
        detected_at=_DETECTED_AT,
    )

    events = db.query(Event).all()
    assert len(events) == 1
    event = events[0]
    assert event.event_type_code == "VIRTUAL_FENCE"
    assert event.zone_id == zone.zone_id
    assert event.risk_level == "DANGER"

    send_logs = db.query(EventSendLog).all()
    assert len(send_logs) == 1
    assert send_logs[0].send_type == "START"

    # process_frame에 config.zones/collision_pairs가 그대로 전달됐는지도 확인.
    assert detector.calls[0]["zones"] == config.zones
    assert detector.calls[0]["collision_pairs"] == config.collision_pairs


def test_repeated_intrusion_result_with_same_track_id_sends_ongoing(db: Session) -> None:
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera)
    _seed_event_type(db, "VIRTUAL_FENCE")
    config = _config_for_zone(zone.zone_id)
    result = IntrusionResult(
        track_id=1,
        cls_name="person",
        zone_id=zone.zone_id,
        risk_level="DANGER",
        xyxy=[0.0, 0.0, 0.1, 0.1],
    )
    detector = _FakeDetector(intrusion_results=[result])

    process_general_camera_frame(
        db,
        camera=camera,
        frame=_FRAME,
        detector=detector,
        intrusion_detector=object(),
        collision_detector=object(),
        config=config,
        detected_at=_DETECTED_AT,
    )
    process_general_camera_frame(
        db,
        camera=camera,
        frame=_FRAME,
        detector=detector,
        intrusion_detector=object(),
        collision_detector=object(),
        config=config,
        detected_at=datetime(2026, 8, 9, 12, 0, 3),
    )

    events = db.query(Event).all()
    assert len(events) == 1

    send_logs = db.query(EventSendLog).order_by(EventSendLog.send_log_id).all()
    assert [log.send_type for log in send_logs] == ["START", "ONGOING"]


def test_repeated_intrusion_result_within_notify_interval_does_not_resend(db: Session) -> None:
    """notify_interval_sec(3초)가 아직 안 지났으면 재감지해도 ONGOING을 또 보내면
    안 된다 - 매 프레임마다 무조건 전송하던 버그의 재발 방지용."""
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera)
    _seed_event_type(db, "VIRTUAL_FENCE", notify_interval_sec=3)
    config = _config_for_zone(zone.zone_id)
    result = IntrusionResult(
        track_id=1,
        cls_name="person",
        zone_id=zone.zone_id,
        risk_level="DANGER",
        xyxy=[0.0, 0.0, 0.1, 0.1],
    )
    detector = _FakeDetector(intrusion_results=[result])

    for detected_at in (
        _DETECTED_AT,
        datetime(2026, 8, 9, 12, 0, 1),
        datetime(2026, 8, 9, 12, 0, 2),
    ):
        process_general_camera_frame(
            db,
            camera=camera,
            frame=_FRAME,
            detector=detector,
            intrusion_detector=object(),
            collision_detector=object(),
            config=config,
            detected_at=detected_at,
        )

    events = db.query(Event).all()
    assert len(events) == 1
    # 마지막 감지 시각은 계속 갱신되지만(재감지 자체는 기록), 알림은 간격 내라 보내지 않는다.
    assert events[0].last_detected_at == datetime(2026, 8, 9, 12, 0, 2)
    assert events[0].last_notified_at == _DETECTED_AT

    send_logs = db.query(EventSendLog).order_by(EventSendLog.send_log_id).all()
    assert [log.send_type for log in send_logs] == ["START"]

    process_general_camera_frame(
        db,
        camera=camera,
        frame=_FRAME,
        detector=detector,
        intrusion_detector=object(),
        collision_detector=object(),
        config=config,
        detected_at=datetime(2026, 8, 9, 12, 0, 3),
    )

    send_logs = db.query(EventSendLog).order_by(EventSendLog.send_log_id).all()
    assert [log.send_type for log in send_logs] == ["START", "ONGOING"]


def test_collision_result_creates_event_with_two_slots_and_sends_start(db: Session) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "COLLISION_RISK")
    detector = _FakeDetector(
        collision_results=[
            CollisionResult(
                object_a=(1, "person"),
                object_b=(2, "forklift"),
                xyxy_a=[0.1, 0.2, 0.2, 0.3],
                xyxy_b=[0.3, 0.4, 0.5, 0.6],
            )
        ]
    )

    process_general_camera_frame(
        db,
        camera=camera,
        frame=_FRAME,
        detector=detector,
        intrusion_detector=object(),
        collision_detector=object(),
        config=_EMPTY_ZONE_CONFIG,
        detected_at=_DETECTED_AT,
    )

    events = db.query(Event).all()
    assert len(events) == 1
    event = events[0]
    assert event.event_type_code == "COLLISION_RISK"
    assert event.zone_id is None
    assert len(event.event_objects) == 2

    send_logs = db.query(EventSendLog).all()
    assert len(send_logs) == 1
    assert send_logs[0].send_type == "START"


def test_no_results_creates_nothing(db: Session) -> None:
    camera = _seed_camera(db)
    detector = _FakeDetector()

    process_general_camera_frame(
        db,
        camera=camera,
        frame=_FRAME,
        detector=detector,
        intrusion_detector=object(),
        collision_detector=object(),
        config=_EMPTY_ZONE_CONFIG,
        detected_at=_DETECTED_AT,
    )

    assert db.query(Event).count() == 0
    assert db.query(EventSendLog).count() == 0


_DOOR_DICTIONARY = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)


def _compose_door_frame(
    marker_positions: dict[int, tuple[int, int]], canvas_size: tuple[int, int] = (400, 600)
) -> np.ndarray:
    """지정된 위치에 ArUco 마커를 합성한 흰 배경 프레임을 만든다(test_door_state.py와 동일 방식)."""
    frame = np.full((canvas_size[0], canvas_size[1], 3), 255, dtype=np.uint8)
    for marker_id, (center_x, center_y) in marker_positions.items():
        size = 80
        marker = cv2.aruco.generateImageMarker(_DOOR_DICTIONARY, marker_id, size)
        marker_bgr = cv2.cvtColor(marker, cv2.COLOR_GRAY2BGR)
        x1, y1 = center_x - size // 2, center_y - size // 2
        frame[y1 : y1 + size, x1 : x1 + size] = marker_bgr
    return frame


_DOOR_CLOSED_POSITION = {1: (150, 200)}


def _door_calibration():
    closed_frame = _compose_door_frame(_DOOR_CLOSED_POSITION)
    return calibrate_door(closed_frame, (1,), max_position_shift_px=15.0, max_area_ratio_diff=0.2)


def test_door_open_creates_event_and_sends_start(db: Session) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "DOOR_OPEN")
    config = GeneralCameraRuntimeConfig(
        zones=[],
        collision_pairs=[],
        ppe_enabled_cls_names=set(),
        door_calibration=_door_calibration(),
    )
    # 캘리브레이션 기준(150, 200)에서 임계값(15px)을 훌쩍 넘게 이동 -> 즉시 OPEN
    # (위치/면적 이탈로 인한 OPEN은 디바운스 대상이 아니다).
    open_frame = _compose_door_frame({1: (250, 200)})

    process_door_frame(
        db,
        camera=camera,
        frame=open_frame,
        door_stabilizer=DoorStabilizer(),
        config=config,
        detected_at=_DETECTED_AT,
    )

    events = db.query(Event).all()
    assert len(events) == 1
    event = events[0]
    assert event.event_type_code == "DOOR_OPEN"
    assert event.zone_id is None  # DOOR_OPEN은 zone 없이 카메라 단위로 취급
    assert len(event.event_objects) == 1
    event_object = event.event_objects[0]
    assert event_object.object_type_code == "DOOR"

    # 캘리브레이션을 DB화하지도, 좌표를 추적하지도 않기로 했다 — 문 상태 이벤트만
    # 남기면 충분하다는 결정에 따라 좌표는 항상 비운다.
    position = event_object.positions[0]
    assert position.pos_x is None
    assert position.pos_y is None
    assert position.width is None
    assert position.height is None

    send_logs = db.query(EventSendLog).all()
    assert len(send_logs) == 1
    assert send_logs[0].send_type == "START"


def test_door_closed_creates_nothing(db: Session) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "DOOR_OPEN")
    config = GeneralCameraRuntimeConfig(
        zones=[],
        collision_pairs=[],
        ppe_enabled_cls_names=set(),
        door_calibration=_door_calibration(),
    )
    closed_frame = _compose_door_frame(_DOOR_CLOSED_POSITION)

    process_door_frame(
        db,
        camera=camera,
        frame=closed_frame,
        door_stabilizer=DoorStabilizer(),
        config=config,
        detected_at=_DETECTED_AT,
    )

    assert db.query(Event).count() == 0
    assert db.query(EventSendLog).count() == 0


def test_one_failing_result_does_not_block_the_rest(db: Session) -> None:
    """zone_id가 config에 없는(구성 불일치) IntrusionResult 하나가 실패해도, 나머지
    정상 결과(충돌위험)는 계속 처리돼야 한다."""
    camera = _seed_camera(db)
    _seed_event_type(db, "COLLISION_RISK")
    detector = _FakeDetector(
        intrusion_results=[
            IntrusionResult(
                track_id=1,
                cls_name="person",
                zone_id=99999,  # config.zones에 없는 zone_id
                risk_level="DANGER",
                xyxy=[0.0, 0.0, 0.1, 0.1],
            )
        ],
        collision_results=[
            CollisionResult(
                object_a=(1, "person"),
                object_b=(2, "forklift"),
                xyxy_a=[0.1, 0.2, 0.2, 0.3],
                xyxy_b=[0.3, 0.4, 0.5, 0.6],
            )
        ],
    )

    process_general_camera_frame(
        db,
        camera=camera,
        frame=_FRAME,
        detector=detector,
        intrusion_detector=object(),
        collision_detector=object(),
        config=_EMPTY_ZONE_CONFIG,
        detected_at=_DETECTED_AT,
    )

    events = db.query(Event).all()
    assert len(events) == 1
    assert events[0].event_type_code == "COLLISION_RISK"


def test_ppe_violation_creates_event_and_sends_start(db: Session) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "PPE_HELMET_MISSING")
    ppe_detector = _FakePPEDetector(
        detections=[
            PPEDetection(
                cls_name="helmet_no_wear",
                xyxy=[0.1, 0.2, 0.2, 0.3],
                conf=0.9,
                is_violation=True,
                track_id=1,
            )
        ]
    )

    process_ppe_frame(
        db,
        camera=camera,
        frame=_FRAME,
        ppe_detector=ppe_detector,
        config=_PPE_HELMET_CONFIG,
        detected_at=_DETECTED_AT,
    )

    events = db.query(Event).all()
    assert len(events) == 1
    assert events[0].event_type_code == "PPE_HELMET_MISSING"

    send_logs = db.query(EventSendLog).all()
    assert len(send_logs) == 1
    assert send_logs[0].send_type == "START"


def test_repeated_ppe_violation_within_notify_interval_does_not_resend(db: Session) -> None:
    """PPE도 가상펜스/충돌위험과 동일하게 notify_interval_sec 간격을 지켜야 한다 -
    이 함수는 다른 이벤트 유형들과 별개로 최근에 추가된 경로라 같은 버그(재감지마다
    무조건 전송)가 재발하기 쉽다."""
    camera = _seed_camera(db)
    _seed_event_type(db, "PPE_HELMET_MISSING", notify_interval_sec=3)
    detection = PPEDetection(
        cls_name="helmet_no_wear",
        xyxy=[0.1, 0.2, 0.2, 0.3],
        conf=0.9,
        is_violation=True,
        track_id=1,
    )
    ppe_detector = _FakePPEDetector(detections=[detection])

    for detected_at in (
        _DETECTED_AT,
        datetime(2026, 8, 9, 12, 0, 1),
        datetime(2026, 8, 9, 12, 0, 2),
    ):
        process_ppe_frame(
            db,
            camera=camera,
            frame=_FRAME,
            ppe_detector=ppe_detector,
            config=_PPE_HELMET_CONFIG,
            detected_at=detected_at,
        )

    events = db.query(Event).all()
    assert len(events) == 1
    assert events[0].last_notified_at == _DETECTED_AT

    send_logs = db.query(EventSendLog).order_by(EventSendLog.send_log_id).all()
    assert [log.send_type for log in send_logs] == ["START"]

    process_ppe_frame(
        db,
        camera=camera,
        frame=_FRAME,
        ppe_detector=ppe_detector,
        config=_PPE_HELMET_CONFIG,
        detected_at=datetime(2026, 8, 9, 12, 0, 3),
    )

    send_logs = db.query(EventSendLog).order_by(EventSendLog.send_log_id).all()
    assert [log.send_type for log in send_logs] == ["START", "ONGOING"]


def test_fall_result_creates_event_and_sends_start(db: Session) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "FALL_DOWN")
    pose_detector = _FakePoseDetector()
    fall_detector = _FakeFallDetector(
        results=[FallResult(track_id=1, xyxy=[0.1, 0.2, 0.2, 0.3], conf=0.9)]
    )

    process_fall_frame(
        db,
        camera=camera,
        frame=_FRAME,
        pose_detector=pose_detector,
        fall_detector=fall_detector,
        detected_at=_DETECTED_AT,
    )

    events = db.query(Event).all()
    assert len(events) == 1
    assert events[0].event_type_code == "FALL_DOWN"

    send_logs = db.query(EventSendLog).all()
    assert len(send_logs) == 1
    assert send_logs[0].send_type == "START"

    assert pose_detector.calls == [str(camera.camera_id)]
    assert fall_detector.calls == [str(camera.camera_id)]


def test_repeated_fall_result_within_notify_interval_does_not_resend(db: Session) -> None:
    """전도도 가상펜스/충돌위험/PPE와 동일하게 notify_interval_sec 간격을 지켜야 한다."""
    camera = _seed_camera(db)
    _seed_event_type(db, "FALL_DOWN", notify_interval_sec=3)
    result = FallResult(track_id=1, xyxy=[0.1, 0.2, 0.2, 0.3], conf=0.9)
    pose_detector = _FakePoseDetector()
    fall_detector = _FakeFallDetector(results=[result])

    for detected_at in (
        _DETECTED_AT,
        datetime(2026, 8, 9, 12, 0, 1),
        datetime(2026, 8, 9, 12, 0, 2),
    ):
        process_fall_frame(
            db,
            camera=camera,
            frame=_FRAME,
            pose_detector=pose_detector,
            fall_detector=fall_detector,
            detected_at=detected_at,
        )

    events = db.query(Event).all()
    assert len(events) == 1
    assert events[0].last_notified_at == _DETECTED_AT

    send_logs = db.query(EventSendLog).order_by(EventSendLog.send_log_id).all()
    assert [log.send_type for log in send_logs] == ["START"]

    process_fall_frame(
        db,
        camera=camera,
        frame=_FRAME,
        pose_detector=pose_detector,
        fall_detector=fall_detector,
        detected_at=datetime(2026, 8, 9, 12, 0, 3),
    )

    send_logs = db.query(EventSendLog).order_by(EventSendLog.send_log_id).all()
    assert [log.send_type for log in send_logs] == ["START", "ONGOING"]
