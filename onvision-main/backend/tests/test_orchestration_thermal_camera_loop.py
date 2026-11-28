"""`app/services/orchestration/thermal_camera_loop.py`(열화상 카메라 1대 감지 루프) 동작 확인.

`test_orchestration_general_camera_loop.py`와 같은 방식이다 — NVR 연결·컬러바
OCR·온도 추정은 가짜로 바꿔치고, 이 모듈이 책임지는 부분(프레임 순차 처리, config
캐시, 비활성화 시 종료)만 검증한다.
"""

import asyncio
from collections.abc import AsyncIterator, Generator
from decimal import Decimal
from types import TracebackType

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
from app.services.orchestration import thermal_camera_loop
from app.services.pipeline_config.thermal_camera import ThermalZoneConfig
from app.vision_ai.pipelines.thermal_camera.color_analysis import ZoneTemperatureResult
from app.vision_ai.pipelines.thermal_camera.temperature_event import ThresholdRange
from tests.conftest import autoincrement_pk, create_sqlite_engine

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class _FakeEstimator:
    def __init__(self, result: ZoneTemperatureResult) -> None:
        self._result = result
        self.calls = 0

    def estimate_zone_temperature(self, frame, polygon_points, colorbar_range, sample_step=5):
        self.calls += 1
        return self._result


class _FakeColorbarReader:
    def read(self, frame):
        from app.vision_ai.pipelines.thermal_camera.colorbar_range import ColorbarRange

        return ColorbarRange(max_temperature_c=100.0, min_temperature_c=0.0)


class _FakeNvrClient:
    def __init__(self) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


class _FakeFrameStream:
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
        (ThresholdSetting, autoincrement_pk(ThresholdSetting, "threshold_id")),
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
    session_factory = sessionmaker(bind=db.get_bind(), autocommit=False, autoflush=False)
    monkeypatch.setattr(thermal_camera_loop, "SessionLocal", session_factory)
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
        camera_name="열화상 카메라",
        camera_type="THERMAL",
        screen_width=640,
        screen_height=480,
        is_active=True,
    )
    db.add(camera)
    db.commit()
    db.refresh(camera)
    return camera


def _seed_zone(db: Session, camera: Camera) -> Zone:
    zone = Zone(
        camera_id=camera.camera_id,
        zone_name="설비",
        polygon_points=[{"x": 0, "y": 0}, {"x": 100, "y": 0}, {"x": 100, "y": 100}],
        screen_width=640,
        screen_height=480,
    )
    db.add(zone)
    db.commit()
    db.refresh(zone)
    return zone


def _seed_threshold(db: Session, zone: Zone) -> ThresholdSetting:
    # threshold_id는 Event.threshold_id가 참조하는 FK라, 가짜 id가 아니라 실제 DB에
    # 있는 ThresholdSetting이 있어야 한다(zone과 동일한 이유).
    threshold = ThresholdSetting(
        zone_id=zone.zone_id,
        min_threshold_value=None,
        max_threshold_value=Decimal("90.00"),
        unit="C",
    )
    db.add(threshold)
    db.commit()
    db.refresh(threshold)
    return threshold


async def test_processes_each_frame_and_caches_config_across_frames(
    db: Session, patched_session_local: sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera)
    threshold = _seed_threshold(db, zone)
    db.add(EventType(event_type_code="HIGH_TEMP", event_type_name="HIGH_TEMP"))
    db.commit()

    zone_configs = [
        ThermalZoneConfig(
            zone_id=zone.zone_id,
            polygon_points=zone.polygon_points,
            screen_width=zone.screen_width,
            screen_height=zone.screen_height,
            threshold=ThresholdRange(
                threshold_id=threshold.threshold_id,
                min_threshold_value=threshold.min_threshold_value,
                max_threshold_value=threshold.max_threshold_value,
            ),
        )
    ]
    refresh_calls = 0

    def _fake_refresh_config(camera_id, current_watermark, current_config):
        nonlocal refresh_calls
        refresh_calls += 1
        return "watermark-1", zone_configs

    monkeypatch.setattr(thermal_camera_loop, "_refresh_config", _fake_refresh_config)
    monkeypatch.setattr(
        thermal_camera_loop, "_decode_frame", lambda b: np.zeros((10, 10, 3), np.uint8)
    )

    stop_event = asyncio.Event()
    frame_stream = _FakeFrameStream([b"frame-1", b"frame-2"], stop_event)

    async def _fake_open_frame_stream(client, channel_no):
        return frame_stream

    monkeypatch.setattr(thermal_camera_loop, "open_frame_stream", _fake_open_frame_stream)

    nvr_client = _FakeNvrClient()
    estimator = _FakeEstimator(ZoneTemperatureResult(max=95.0, min=80.0, sample_count=10))

    await thermal_camera_loop.run_thermal_camera_loop(
        camera.camera_id,
        nvr_client_factory=lambda nvr: nvr_client,
        estimator=estimator,
        colorbar_reader=_FakeColorbarReader(),
        checker=thermal_camera_loop.TemperatureEventChecker(),
        stop_event=stop_event,
    )

    assert estimator.calls == 2
    assert refresh_calls == 1  # 두 번째 프레임은 워터마크 확인 주기(5초) 전이라 재사용
    assert nvr_client.closed is True

    events = db.query(Event).all()
    assert len(events) == 1
    send_logs = db.query(EventSendLog).order_by(EventSendLog.send_log_id).all()
    assert [log.send_type for log in send_logs] == ["START", "ONGOING"]


async def test_stops_loop_when_camera_becomes_inactive(
    db: Session, patched_session_local: sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    camera = _seed_camera(db)

    def _fake_refresh_config(camera_id, current_watermark, current_config):
        return None, None

    monkeypatch.setattr(thermal_camera_loop, "_refresh_config", _fake_refresh_config)
    monkeypatch.setattr(
        thermal_camera_loop, "_decode_frame", lambda b: np.zeros((10, 10, 3), np.uint8)
    )

    stop_event = asyncio.Event()
    frame_stream = _FakeFrameStream([b"frame-1"], stop_event)

    async def _fake_open_frame_stream(client, channel_no):
        return frame_stream

    monkeypatch.setattr(thermal_camera_loop, "open_frame_stream", _fake_open_frame_stream)

    nvr_client = _FakeNvrClient()
    estimator = _FakeEstimator(ZoneTemperatureResult(max=95.0, min=80.0, sample_count=10))

    await thermal_camera_loop.run_thermal_camera_loop(
        camera.camera_id,
        nvr_client_factory=lambda nvr: nvr_client,
        estimator=estimator,
        colorbar_reader=_FakeColorbarReader(),
        checker=thermal_camera_loop.TemperatureEventChecker(),
        stop_event=stop_event,
    )

    assert estimator.calls == 0
    assert db.query(Event).count() == 0
