"""`app/services/orchestration/timeout_sweep.py`(타임아웃 이벤트 END 전송) 동작 확인.

실제 마크로버 HTTP 전송(`send_event`/`send_thermal_event`)은 `test_markrover_client.py`
에서 이미 검증했으므로, 여기서는 그 두 함수를 스파이로 바꿔치기해서 "닫힌 이벤트마다
표준/온도 API 중 올바른 쪽으로, 올바른 인자로 END를 보내는지"만 확인한다.
"""

from collections.abc import Generator
from datetime import datetime
from decimal import Decimal
from typing import Any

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
from app.services.orchestration import timeout_sweep
from tests.conftest import autoincrement_pk, create_sqlite_engine

_NOW = datetime(2026, 8, 9, 12, 0, 0)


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
        camera_name="카메라",
        camera_type="GENERAL",
        screen_width=1920,
        screen_height=1080,
    )
    db.add(camera)
    db.commit()
    db.refresh(camera)
    return camera


def _seed_event_type(db: Session, event_type_code: str, *, detection_timeout_sec: int) -> None:
    db.add(
        EventType(
            event_type_code=event_type_code,
            event_type_name=event_type_code,
            detection_timeout_sec=detection_timeout_sec,
        )
    )
    db.commit()


def _seed_event(
    db: Session,
    camera: Camera,
    *,
    event_type_code: str,
    last_detected_at: datetime,
    **overrides: Any,
) -> Event:
    base: dict[str, Any] = {
        "event_type_code": event_type_code,
        "camera_id": camera.camera_id,
        "started_at": last_detected_at,
        "last_detected_at": last_detected_at,
        "last_notified_at": last_detected_at,
        "event_status": "ONGOING",
        "risk_level": "WARNING" if event_type_code != "HIGH_TEMP" else None,
    }
    base.update(overrides)
    event = Event(**base)
    db.add(event)
    db.commit()
    db.refresh(event)
    return event


def _seed_threshold(
    db: Session, camera: Camera, *, max_threshold_value: Decimal
) -> ThresholdSetting:
    threshold = ThresholdSetting(
        camera_id=camera.camera_id, max_threshold_value=max_threshold_value, unit="C"
    )
    db.add(threshold)
    db.commit()
    db.refresh(threshold)
    return threshold


def _add_equipment_measured_value(db: Session, event: Event, *, measured_value: Decimal) -> None:
    obj = EventObject(event_id=event.event_id, object_type_code="EQUIPMENT")
    db.add(obj)
    db.flush()
    position = EventObjectPosition(
        event_object_id=obj.event_object_id,
        captured_at=event.last_detected_at,
        screen_width=640,
        screen_height=480,
        measured_value=measured_value,
    )
    db.add(position)
    db.commit()


def test_closes_and_sends_end_for_standard_event(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "VIRTUAL_FENCE", detection_timeout_sec=5)
    event = _seed_event(
        db,
        camera,
        event_type_code="VIRTUAL_FENCE",
        last_detected_at=datetime(2026, 8, 9, 11, 59, 0),
    )

    calls: list[tuple] = []
    monkeypatch.setattr(
        timeout_sweep,
        "send_event",
        lambda db_, ev, send_type: calls.append((ev.event_id, send_type)),
    )

    closed = timeout_sweep.close_and_send_timed_out_events(db, now=_NOW)

    assert [e.event_id for e in closed] == [event.event_id]
    assert calls == [(event.event_id, "END")]
    db.refresh(event)
    assert event.event_status == "ENDED"


def test_closes_and_sends_end_for_thermal_event_with_latest_measured_value(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "HIGH_TEMP", detection_timeout_sec=5)
    event = _seed_event(
        db,
        camera,
        event_type_code="HIGH_TEMP",
        last_detected_at=datetime(2026, 8, 9, 11, 59, 0),
        risk_level=None,
    )
    _add_equipment_measured_value(db, event, measured_value=Decimal("97.5"))

    calls: list[tuple] = []
    monkeypatch.setattr(
        timeout_sweep,
        "send_thermal_event",
        lambda db_, ev, send_type, *, event_val: calls.append((ev.event_id, send_type, event_val)),
    )

    closed = timeout_sweep.close_and_send_timed_out_events(db, now=_NOW)

    assert [e.event_id for e in closed] == [event.event_id]
    assert calls == [(event.event_id, "END", Decimal("97.5"))]


def test_falls_back_to_threshold_when_no_measured_value(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """END는 마크로버 쪽 이벤트 상태를 닫는 용도라, 측정값이 없다고 전송 자체를
    건너뛰면 안 된다 — 이벤트를 만들 때 실제로 초과했던 임계값으로 대신 보낸다."""
    camera = _seed_camera(db)
    threshold = _seed_threshold(db, camera, max_threshold_value=Decimal("90.00"))
    _seed_event_type(db, "HIGH_TEMP", detection_timeout_sec=5)
    event = _seed_event(
        db,
        camera,
        event_type_code="HIGH_TEMP",
        last_detected_at=datetime(2026, 8, 9, 11, 59, 0),
        risk_level=None,
        threshold_id=threshold.threshold_id,
    )
    # EQUIPMENT 슬롯/위치 스냅샷을 일부러 만들지 않음(비정상 상태 시뮬레이션).

    calls: list[tuple] = []
    monkeypatch.setattr(
        timeout_sweep,
        "send_thermal_event",
        lambda db_, ev, send_type, *, event_val: calls.append((ev.event_id, send_type, event_val)),
    )

    closed = timeout_sweep.close_and_send_timed_out_events(db, now=_NOW)

    assert [e.event_id for e in closed] == [event.event_id]
    assert calls == [(event.event_id, "END", Decimal("90.00"))]
    db.refresh(event)
    assert event.event_status == "ENDED"


def test_falls_back_to_zero_when_no_measured_value_and_no_threshold(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """측정값도, 임계값도 없는 최악의 경우에도 END 전송 자체는 반드시 시도한다."""
    camera = _seed_camera(db)
    _seed_event_type(db, "HIGH_TEMP", detection_timeout_sec=5)
    event = _seed_event(
        db,
        camera,
        event_type_code="HIGH_TEMP",
        last_detected_at=datetime(2026, 8, 9, 11, 59, 0),
        risk_level=None,
        threshold_id=None,
    )

    calls: list[tuple] = []
    monkeypatch.setattr(
        timeout_sweep,
        "send_thermal_event",
        lambda db_, ev, send_type, *, event_val: calls.append((ev.event_id, send_type, event_val)),
    )

    closed = timeout_sweep.close_and_send_timed_out_events(db, now=_NOW)

    assert [e.event_id for e in closed] == [event.event_id]
    assert calls == [(event.event_id, "END", Decimal("0"))]


def test_not_yet_timed_out_events_are_left_alone(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "VIRTUAL_FENCE", detection_timeout_sec=60)
    event = _seed_event(
        db,
        camera,
        event_type_code="VIRTUAL_FENCE",
        last_detected_at=datetime(2026, 8, 9, 11, 59, 30),
    )

    calls: list[tuple] = []
    monkeypatch.setattr(
        timeout_sweep,
        "send_event",
        lambda db_, ev, send_type: calls.append((ev.event_id, send_type)),
    )

    closed = timeout_sweep.close_and_send_timed_out_events(db, now=_NOW)

    assert closed == []
    assert calls == []
    db.refresh(event)
    assert event.event_status == "ONGOING"


def test_one_event_send_failure_does_not_block_others(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "VIRTUAL_FENCE", detection_timeout_sec=5)
    _seed_event_type(db, "COLLISION_RISK", detection_timeout_sec=5)
    failing_event = _seed_event(
        db,
        camera,
        event_type_code="VIRTUAL_FENCE",
        last_detected_at=datetime(2026, 8, 9, 11, 59, 0),
    )
    ok_event = _seed_event(
        db,
        camera,
        event_type_code="COLLISION_RISK",
        last_detected_at=datetime(2026, 8, 9, 11, 59, 0),
    )

    calls: list[int] = []

    def _fake_send_event(db_: Session, ev: Event, send_type: str) -> None:
        if ev.event_id == failing_event.event_id:
            raise RuntimeError("전송 중 예기치 못한 오류")
        calls.append(ev.event_id)

    monkeypatch.setattr(timeout_sweep, "send_event", _fake_send_event)

    closed = timeout_sweep.close_and_send_timed_out_events(db, now=_NOW)

    assert {e.event_id for e in closed} == {failing_event.event_id, ok_event.event_id}
    assert calls == [ok_event.event_id]
    # 실패한 이벤트도 ENDED 전환 자체는 이미 커밋됐으므로 유지된다(전송 실패와 무관).
    db.refresh(failing_event)
    assert failing_event.event_status == "ENDED"
