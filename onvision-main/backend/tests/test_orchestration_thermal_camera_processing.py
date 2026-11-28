"""`app/services/orchestration/thermal_camera_processing.py`(열화상 카메라 프레임 1장
처리) 동작 확인.

`ColorTemperatureEstimator`/`ColorbarRangeReader`는 실제 이미지 처리·PaddleOCR가
필요해서, 여기서는 같은 인터페이스를 흉내 낸 가짜 객체로 대체한다 — 검증 대상은
"판정 결과를 받아서 올바르게 저장·전송하는지"다."""

from collections.abc import Generator
from datetime import datetime
from decimal import Decimal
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
from app.services.orchestration.thermal_camera_processing import process_thermal_camera_frame
from app.services.pipeline_config.thermal_camera import ThermalZoneConfig
from app.vision_ai.pipelines.thermal_camera.color_analysis import ZoneTemperatureResult
from app.vision_ai.pipelines.thermal_camera.colorbar_range import ColorbarRange
from app.vision_ai.pipelines.thermal_camera.temperature_event import (
    TemperatureEventChecker,
    ThresholdRange,
)
from tests.conftest import autoincrement_pk, create_sqlite_engine

_FRAME = np.zeros((10, 10, 3), dtype=np.uint8)
_DETECTED_AT = datetime(2026, 8, 9, 12, 0, 0)
_RANGE = ColorbarRange(max_temperature_c=100.0, min_temperature_c=0.0)


class _FakeEstimator:
    """`ColorTemperatureEstimator`와 같은 인터페이스를 흉내 낸 테스트 더블.

    zone_id는 실제로 안 넘어오므로(estimate_zone_temperature는 polygon_points만 받음),
    polygon_points의 첫 좌표로 어느 구역인지 구분한다."""

    def __init__(self, results_by_first_x: dict[int, ZoneTemperatureResult | Exception]) -> None:
        self._results_by_first_x = results_by_first_x
        self.calls: list[list[dict]] = []

    def estimate_zone_temperature(
        self,
        frame: np.ndarray,
        polygon_points: list[dict[str, int]],
        colorbar_range: ColorbarRange,
        sample_step: int = 5,
    ) -> ZoneTemperatureResult:
        self.calls.append(polygon_points)
        outcome = self._results_by_first_x[polygon_points[0]["x"]]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class _FakeColorbarReader:
    def __init__(self, range_: ColorbarRange | None) -> None:
        self._range = range_
        self.calls = 0

    def read(self, frame: np.ndarray) -> ColorbarRange | None:
        self.calls += 1
        return self._range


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
        "camera_name": "열화상 카메라",
        "camera_type": "THERMAL",
        "screen_width": 640,
        "screen_height": 480,
    }
    base.update(overrides)
    camera = Camera(**base)
    db.add(camera)
    db.commit()
    db.refresh(camera)
    return camera


def _seed_event_type(db: Session, **overrides: Any) -> None:
    base: dict[str, Any] = {"event_type_code": "HIGH_TEMP", "event_type_name": "이상고온"}
    base.update(overrides)
    db.add(EventType(**base))
    db.commit()


def _seed_zone(db: Session, camera: Camera, *, first_x: int) -> Zone:
    zone = Zone(
        camera_id=camera.camera_id,
        zone_name="설비",
        polygon_points=[
            {"x": first_x, "y": 0},
            {"x": first_x + 100, "y": 0},
            {"x": first_x + 100, "y": 100},
        ],
        screen_width=640,
        screen_height=480,
    )
    db.add(zone)
    db.commit()
    db.refresh(zone)
    return zone


def _seed_threshold(db: Session, zone: Zone, *, max_threshold: Decimal) -> ThresholdSetting:
    # threshold_id는 Event.threshold_id가 참조하는 FK라, 가짜 id가 아니라 실제
    # DB에 존재하는 ThresholdSetting이 있어야 한다(위 zone과 동일한 이유).
    threshold = ThresholdSetting(
        zone_id=zone.zone_id,
        min_threshold_value=None,
        max_threshold_value=max_threshold,
        unit="C",
    )
    db.add(threshold)
    db.commit()
    db.refresh(threshold)
    return threshold


def _zone_config(zone: Zone, threshold: ThresholdSetting) -> ThermalZoneConfig:
    return ThermalZoneConfig(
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


def test_creates_event_and_sends_start_when_exceeded(db: Session) -> None:
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera, first_x=0)
    threshold = _seed_threshold(db, zone, max_threshold=Decimal("90.00"))
    _seed_event_type(db)
    estimator = _FakeEstimator({0: ZoneTemperatureResult(max=95.0, min=80.0, sample_count=10)})
    colorbar_reader = _FakeColorbarReader(_RANGE)
    checker = TemperatureEventChecker()

    process_thermal_camera_frame(
        db,
        camera=camera,
        frame=_FRAME,
        zone_configs=[_zone_config(zone, threshold)],
        estimator=estimator,
        colorbar_reader=colorbar_reader,
        checker=checker,
        detected_at=_DETECTED_AT,
    )

    events = db.query(Event).all()
    assert len(events) == 1
    event = events[0]
    assert event.event_type_code == "HIGH_TEMP"
    assert event.zone_id == zone.zone_id

    position = event.event_objects[0].positions[0]
    assert position.measured_value == Decimal("95.0")
    assert position.pos_x is None

    send_logs = db.query(EventSendLog).all()
    assert len(send_logs) == 1
    assert send_logs[0].send_type == "START"


def test_repeated_exceed_sends_ongoing(db: Session) -> None:
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera, first_x=0)
    threshold = _seed_threshold(db, zone, max_threshold=Decimal("90.00"))
    _seed_event_type(db)
    estimator = _FakeEstimator({0: ZoneTemperatureResult(max=95.0, min=80.0, sample_count=10)})
    colorbar_reader = _FakeColorbarReader(_RANGE)
    checker = TemperatureEventChecker()

    for detected_at in (_DETECTED_AT, datetime(2026, 8, 9, 12, 0, 5)):
        process_thermal_camera_frame(
            db,
            camera=camera,
            frame=_FRAME,
            zone_configs=[_zone_config(zone, threshold)],
            estimator=estimator,
            colorbar_reader=colorbar_reader,
            checker=checker,
            detected_at=detected_at,
        )

    assert db.query(Event).count() == 1
    send_logs = db.query(EventSendLog).order_by(EventSendLog.send_log_id).all()
    assert [log.send_type for log in send_logs] == ["START", "ONGOING"]


def test_repeated_exceed_within_notify_interval_does_not_resend(db: Session) -> None:
    """notify_interval_sec(3초)가 아직 안 지났으면 재감지해도 ONGOING을 또 보내면
    안 된다 - 매 프레임마다 무조건 전송하던 버그의 재발 방지용."""
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera, first_x=0)
    threshold = _seed_threshold(db, zone, max_threshold=Decimal("90.00"))
    _seed_event_type(db, notify_interval_sec=3)
    estimator = _FakeEstimator({0: ZoneTemperatureResult(max=95.0, min=80.0, sample_count=10)})
    colorbar_reader = _FakeColorbarReader(_RANGE)
    checker = TemperatureEventChecker()

    for detected_at in (
        _DETECTED_AT,
        datetime(2026, 8, 9, 12, 0, 1),
        datetime(2026, 8, 9, 12, 0, 2),
    ):
        process_thermal_camera_frame(
            db,
            camera=camera,
            frame=_FRAME,
            zone_configs=[_zone_config(zone, threshold)],
            estimator=estimator,
            colorbar_reader=colorbar_reader,
            checker=checker,
            detected_at=detected_at,
        )

    assert db.query(Event).count() == 1
    send_logs = db.query(EventSendLog).order_by(EventSendLog.send_log_id).all()
    assert [log.send_type for log in send_logs] == ["START"]

    process_thermal_camera_frame(
        db,
        camera=camera,
        frame=_FRAME,
        zone_configs=[_zone_config(zone, threshold)],
        estimator=estimator,
        colorbar_reader=colorbar_reader,
        checker=checker,
        detected_at=datetime(2026, 8, 9, 12, 0, 3),
    )

    send_logs = db.query(EventSendLog).order_by(EventSendLog.send_log_id).all()
    assert [log.send_type for log in send_logs] == ["START", "ONGOING"]


def test_ocr_failure_skips_frame_without_calling_estimator(db: Session) -> None:
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera, first_x=0)
    threshold = _seed_threshold(db, zone, max_threshold=Decimal("90.00"))
    _seed_event_type(db)
    estimator = _FakeEstimator({0: ZoneTemperatureResult(max=95.0, min=80.0, sample_count=10)})
    colorbar_reader = _FakeColorbarReader(None)
    checker = TemperatureEventChecker()

    process_thermal_camera_frame(
        db,
        camera=camera,
        frame=_FRAME,
        zone_configs=[_zone_config(zone, threshold)],
        estimator=estimator,
        colorbar_reader=colorbar_reader,
        checker=checker,
        detected_at=_DETECTED_AT,
    )

    assert estimator.calls == []
    assert db.query(Event).count() == 0


def test_no_event_when_not_exceeded(db: Session) -> None:
    camera = _seed_camera(db)
    zone = _seed_zone(db, camera, first_x=0)
    threshold = _seed_threshold(db, zone, max_threshold=Decimal("90.00"))
    _seed_event_type(db)
    estimator = _FakeEstimator({0: ZoneTemperatureResult(max=50.0, min=40.0, sample_count=10)})
    colorbar_reader = _FakeColorbarReader(_RANGE)
    checker = TemperatureEventChecker()

    process_thermal_camera_frame(
        db,
        camera=camera,
        frame=_FRAME,
        zone_configs=[_zone_config(zone, threshold)],
        estimator=estimator,
        colorbar_reader=colorbar_reader,
        checker=checker,
        detected_at=_DETECTED_AT,
    )

    assert db.query(Event).count() == 0
    assert db.query(EventSendLog).count() == 0


def test_one_zone_failure_does_not_block_other_zones(db: Session) -> None:
    camera = _seed_camera(db)
    ok_zone = _seed_zone(db, camera, first_x=0)
    ok_threshold = _seed_threshold(db, ok_zone, max_threshold=Decimal("90.00"))
    bad_zone = _seed_zone(db, camera, first_x=200)
    bad_threshold = _seed_threshold(db, bad_zone, max_threshold=Decimal("90.00"))
    _seed_event_type(db)
    estimator = _FakeEstimator(
        {
            0: ZoneTemperatureResult(max=95.0, min=80.0, sample_count=10),
            200: RuntimeError("카메라 프레임 디코딩 실패"),
        }
    )
    colorbar_reader = _FakeColorbarReader(_RANGE)
    checker = TemperatureEventChecker()

    process_thermal_camera_frame(
        db,
        camera=camera,
        frame=_FRAME,
        zone_configs=[_zone_config(bad_zone, bad_threshold), _zone_config(ok_zone, ok_threshold)],
        estimator=estimator,
        colorbar_reader=colorbar_reader,
        checker=checker,
        detected_at=_DETECTED_AT,
    )

    events = db.query(Event).all()
    assert len(events) == 1
    assert events[0].zone_id == ok_zone.zone_id
