"""`app/services/orchestration/general_camera_loop.py`(카메라 1대 감지 루프) 동작 확인.

실제 NVR 연결·onnx 추론은 없이, `open_frame_stream`/detector를 가짜로 바꿔치기해서
이 모듈이 책임지는 부분만 검증한다: 프레임을 순서대로 처리에 넘기는지, config를
매 프레임 다시 조립하지 않고 캐시하는지, `stop_event`가 set되면 멈추는지, 카메라가
비활성화되면 루프를 종료하는지. 판정 결과를 실제로 저장·전송하는지는
`_process_frame`이 그대로 쓰는 `process_general_camera_frame`(이미
`test_orchestration_general_camera_processing.py`에서 검증됨)에 위임한다 — 여기서는
그 함수가 올바른 인자로 실제로 호출되는지만 확인한다.
"""

import asyncio
from collections.abc import AsyncIterator, Generator
from types import SimpleNamespace, TracebackType
from typing import Any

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
from app.services.orchestration import general_camera_loop
from app.services.pipeline_config.general_camera import GeneralCameraRuntimeConfig
from app.vision_ai.pipelines.general_camera.intrusion import IntrusionResult
from tests.conftest import autoincrement_pk, create_sqlite_engine

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class _FakeDetector:
    """`GeneralCameraDetector.process_frame()`과 같은 인터페이스를 흉내 낸 테스트 더블."""

    def __init__(self, intrusion_result: IntrusionResult) -> None:
        self._intrusion_result = intrusion_result
        self.calls = 0

    def process_frame(self, cam_id: str, frame: np.ndarray, **kwargs: Any) -> dict:
        self.calls += 1
        return {
            "tracks_by_class": {},
            "intrusion_results": [self._intrusion_result],
            "collision_results": [],
        }


class _FakePoseDetector:
    """`PoseDetector.detect_and_track()`과 같은 인터페이스를 흉내 낸 테스트 더블."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def detect_and_track(self, cam_id: str, image: np.ndarray) -> list:
        self.calls.append(cam_id)
        return []


class _FakeFallDetector:
    """`FallDetector.check()`과 같은 인터페이스를 흉내 낸 테스트 더블."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def check(self, cam_id: str, poses: list) -> list:
        self.calls.append(cam_id)
        return []


class _FakeNvrClient:
    def __init__(self) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


class _FakeFrameStream:
    """지정된 프레임 바이트를 다 내보낸 뒤 `stop_event`를 set해 루프가 재연결 없이
    끝나도록 한다(실제 스트림 단절 대신 "정상적으로 다 봤다"는 상황을 흉내)."""

    def __init__(self, frames: list[bytes], stop_event: asyncio.Event) -> None:
        self._frames = frames
        self._stop_event = stop_event

    async def _aiter(self) -> AsyncIterator[bytes]:
        for frame in self._frames:
            yield frame
        self._stop_event.set()

    def aiter_frames(self) -> AsyncIterator[bytes]:
        return self._aiter()

    async def __aenter__(self) -> "_FakeFrameStream":
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None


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
    session_factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
        for model, listener in listeners:
            sa_event.remove(model, "before_insert", listener)
        engine.dispose()


@pytest.fixture
def patched_session_local(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> Generator[sessionmaker, None, None]:
    """루프 내부(`_open_nvr_connection`/`_refresh_config`/`_process_frame`)는 매번
    새 `SessionLocal()`을 여는데, 그게 이 테스트의 `db` 픽스처와 같은 in-memory
    sqlite를 보게 하려면 세션 팩토리 자체를 바꿔치기해야 한다."""
    session_factory = sessionmaker(bind=db.get_bind(), autocommit=False, autoflush=False)
    monkeypatch.setattr(general_camera_loop, "SessionLocal", session_factory)
    return session_factory


def _seed_camera(db: Session) -> Camera:
    nvr = NvrInfo(
        nvr_name="엠스톤 NVR",
        ip_address="192.168.0.10",
        port=8080,
        account_id="onbranding",
        account_password="encrypted",
        api_base_url="http://192.168.0.10:8080",
    )
    db.add(nvr)
    db.flush()
    camera = Camera(
        nvr_id=nvr.nvr_id,
        channel_no=1,
        camera_name="일반 카메라",
        camera_type="GENERAL",
        screen_width=1920,
        screen_height=1080,
        is_active=True,
    )
    db.add(camera)
    db.commit()
    db.refresh(camera)
    return camera


def _seed_zone(db: Session, camera: Camera) -> Zone:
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


async def test_processes_each_frame_and_caches_config_across_frames(
    db: Session, patched_session_local: sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera)
    db.add(EventType(event_type_code="VIRTUAL_FENCE", event_type_name="VIRTUAL_FENCE"))
    db.commit()

    config = GeneralCameraRuntimeConfig(
        zones=[
            {
                "zone_id": zone.zone_id,
                "polygon_points": zone.polygon_points,
                "target_classes": ["person"],
                "warning_margin_px": 30,
                "screen_width": 1920,
                "screen_height": 1080,
            }
        ],
        collision_pairs=[],
        ppe_enabled_cls_names=set(),
    )
    refresh_calls = 0

    def _fake_refresh_config(camera_id, current_watermark, current_config):
        nonlocal refresh_calls
        refresh_calls += 1
        return "watermark-1", config

    monkeypatch.setattr(general_camera_loop, "_refresh_config", _fake_refresh_config)
    monkeypatch.setattr(
        general_camera_loop, "_decode_frame", lambda b: np.zeros((10, 10, 3), np.uint8)
    )
    # 프레임 두 장이 실시간으로는 거의 동시에 들어오므로, 추론 간격(기본 0.5초)이
    # 그대로면 두 번째 프레임은 간격 미도달로 건너뛴다 - 이 테스트는 간격 자체가
    # 아니라 "매 프레임 처리에 넘기는지"를 보는 것이라 간격을 0으로 낮춘다.
    monkeypatch.setattr(
        general_camera_loop,
        "get_settings",
        lambda: SimpleNamespace(
            general_camera_inference_interval_sec=0.0,
            ppe_inference_interval_sec=0.0,
            fall_inference_interval_sec=0.0,
        ),
    )

    stop_event = asyncio.Event()
    frame_stream = _FakeFrameStream([b"frame-1", b"frame-2"], stop_event)

    async def _fake_open_frame_stream(client, channel_no):
        return frame_stream

    monkeypatch.setattr(general_camera_loop, "open_frame_stream", _fake_open_frame_stream)

    nvr_client = _FakeNvrClient()
    detector = _FakeDetector(
        IntrusionResult(
            track_id=1,
            cls_name="person",
            zone_id=zone.zone_id,
            risk_level="DANGER",
            xyxy=[0.0, 0.0, 0.1, 0.1],
        )
    )

    await general_camera_loop.run_general_camera_loop(
        camera.camera_id,
        nvr_client_factory=lambda nvr: nvr_client,
        detector=detector,
        intrusion_detector=object(),
        collision_detector=object(),
        ppe_detector=None,
        pose_detector=None,
        fall_detector=None,
        stop_event=stop_event,
    )

    assert detector.calls == 2
    assert refresh_calls == 1  # 두 번째 프레임은 워터마크 확인 주기(5초) 전이라 재사용
    assert nvr_client.closed is True

    events = db.query(Event).all()
    assert len(events) == 1
    # 두 프레임 다 처리되지만(감지 자체는 두 번), 알림은 event_type.notify_interval_sec
    # 간격을 지켜야 해서 두 번째 프레임(ONGOING)은 간격 미도달로 전송이 스킵된다
    # (should_send_notification, general_camera_processing.py 참고).
    send_logs = db.query(EventSendLog).order_by(EventSendLog.send_log_id).all()
    assert [log.send_type for log in send_logs] == ["START"]


async def test_processes_fall_when_fall_enabled_and_detectors_present(
    db: Session, patched_session_local: sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    """config.fall_enabled이 True고 pose/fall detector가 둘 다 있으면, 매 프레임
    포즈 추정 + 전도 판정까지 넘어간다(가상펜스/충돌위험 구역·페어가 없어도 별개로
    돈다)."""
    camera = _seed_camera(db)

    config = GeneralCameraRuntimeConfig(
        zones=[],
        collision_pairs=[],
        ppe_enabled_cls_names=set(),
        fall_enabled=True,
    )

    def _fake_refresh_config(camera_id, current_watermark, current_config):
        return "watermark-1", config

    monkeypatch.setattr(general_camera_loop, "_refresh_config", _fake_refresh_config)
    monkeypatch.setattr(
        general_camera_loop, "_decode_frame", lambda b: np.zeros((10, 10, 3), np.uint8)
    )
    monkeypatch.setattr(
        general_camera_loop,
        "get_settings",
        lambda: SimpleNamespace(
            general_camera_inference_interval_sec=0.0,
            ppe_inference_interval_sec=0.0,
            fall_inference_interval_sec=0.0,
        ),
    )

    stop_event = asyncio.Event()
    frame_stream = _FakeFrameStream([b"frame-1", b"frame-2"], stop_event)

    async def _fake_open_frame_stream(client, channel_no):
        return frame_stream

    monkeypatch.setattr(general_camera_loop, "open_frame_stream", _fake_open_frame_stream)

    nvr_client = _FakeNvrClient()
    detector = _FakeDetector(
        IntrusionResult(
            track_id=1, cls_name="person", zone_id=1, risk_level="DANGER", xyxy=[0.0, 0.0, 0.1, 0.1]
        )
    )
    pose_detector = _FakePoseDetector()
    fall_detector = _FakeFallDetector()

    await general_camera_loop.run_general_camera_loop(
        camera.camera_id,
        nvr_client_factory=lambda nvr: nvr_client,
        detector=detector,
        intrusion_detector=object(),
        collision_detector=object(),
        ppe_detector=None,
        pose_detector=pose_detector,
        fall_detector=fall_detector,
        stop_event=stop_event,
    )

    # zones/collision_pairs가 비어 있어 가상펜스/충돌위험 추론은 안 돌지만
    # (detector.calls == 0), fall_enabled이라 전도 쪽은 매 프레임 돈다.
    assert detector.calls == 0
    assert pose_detector.calls == [str(camera.camera_id), str(camera.camera_id)]
    assert fall_detector.calls == [str(camera.camera_id), str(camera.camera_id)]


async def test_stops_loop_when_camera_becomes_inactive(
    db: Session, patched_session_local: sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    camera = _seed_camera(db)

    def _fake_refresh_config(camera_id, current_watermark, current_config):
        return None, None  # 카메라 비활성화/삭제 신호

    monkeypatch.setattr(general_camera_loop, "_refresh_config", _fake_refresh_config)
    monkeypatch.setattr(
        general_camera_loop, "_decode_frame", lambda b: np.zeros((10, 10, 3), np.uint8)
    )

    stop_event = asyncio.Event()
    frame_stream = _FakeFrameStream([b"frame-1"], stop_event)

    async def _fake_open_frame_stream(client, channel_no):
        return frame_stream

    monkeypatch.setattr(general_camera_loop, "open_frame_stream", _fake_open_frame_stream)

    nvr_client = _FakeNvrClient()
    detector = _FakeDetector(
        IntrusionResult(
            track_id=1, cls_name="person", zone_id=1, risk_level="DANGER", xyxy=[0.0, 0.0, 0.1, 0.1]
        )
    )

    await general_camera_loop.run_general_camera_loop(
        camera.camera_id,
        nvr_client_factory=lambda nvr: nvr_client,
        detector=detector,
        intrusion_detector=object(),
        collision_detector=object(),
        ppe_detector=None,
        pose_detector=None,
        fall_detector=None,
        stop_event=stop_event,
    )

    assert detector.calls == 0  # config가 None이라 추론까지 가지 않고 바로 종료
    assert db.query(Event).count() == 0
