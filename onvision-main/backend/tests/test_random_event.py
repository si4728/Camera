"""`app/services/event/random_event.py`(테스트용 랜덤 이벤트 발생기) 동작 확인.

`_emit_detection()`이 다른 오케스트레이션 처리 모듈(`general_camera_processing.py`/
`thermal_camera_processing.py`)과 동일하게 `event_type.notify_interval_sec` 간격을
지켜 전송하는지가 핵심 검증 대상이다 - 이 함수가 매 폴링(재감지)마다 무조건 START/
ONGOING을 전송하면 실제 카메라 루프에서 고쳤던 것과 같은 버그가 재발한다.

`_emit_detection()`은 호출마다 새 `SessionLocal()`을 여는 구조라, 테스트에서는
`random_event.SessionLocal`을 in-memory sqlite로 바꿔치기한다(다른 오케스트레이션
루프 테스트들과 동일한 패턴, `tests/test_orchestration_general_camera_loop.py` 참고).
시간 제어를 위해 `random_event.datetime`도 고정 시각을 반환하는 가짜로 바꿔치기한다.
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
from app.services.event import random_event
from tests.conftest import autoincrement_pk, create_sqlite_engine


class _FakeDateTime(datetime):
    """`random_event.datetime.now()`가 고정 시각을 반환하도록 바꿔치기하는 더블."""

    current: datetime = datetime(2026, 8, 9, 12, 0, 0)

    @classmethod
    def now(cls, tz: Any = None) -> datetime:  # noqa: ANN401 - datetime.now 시그니처 그대로
        return cls.current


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


@pytest.fixture
def patched_session_local(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> Generator[sessionmaker, None, None]:
    """`_emit_detection()`/`_load_event_type_timing()`이 매번 여는 새
    `SessionLocal()`이 이 테스트의 `db` 픽스처와 같은 in-memory sqlite를 보게 한다."""
    session_factory = sessionmaker(bind=db.get_bind(), autocommit=False, autoflush=False)
    monkeypatch.setattr(random_event, "SessionLocal", session_factory)
    return session_factory


@pytest.fixture
def fake_clock(monkeypatch: pytest.MonkeyPatch) -> type[_FakeDateTime]:
    _FakeDateTime.current = datetime(2026, 8, 9, 12, 0, 0)
    monkeypatch.setattr(random_event, "datetime", _FakeDateTime)
    return _FakeDateTime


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


def _seed_event_type(db: Session, event_type_code: str, **overrides: Any) -> EventType:
    base: dict[str, Any] = {"event_type_code": event_type_code, "event_type_name": event_type_code}
    base.update(overrides)
    event_type = EventType(**base)
    db.add(event_type)
    db.commit()
    db.refresh(event_type)
    return event_type


def test_emit_detection_creates_event_and_sends_start(
    db: Session,
    patched_session_local: sessionmaker,
    fake_clock: type[_FakeDateTime],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    camera = _seed_camera(db)
    _seed_event_type(db, "FALL_DOWN")

    calls: list[tuple] = []
    monkeypatch.setattr(
        random_event,
        "send_event",
        lambda db_, ev, send_type: calls.append((ev.event_id, send_type)) or True,
    )

    random_event._emit_detection(camera.camera_id, "FALL_DOWN", None, None)

    events = db.query(Event).all()
    assert len(events) == 1
    assert calls == [(events[0].event_id, "START")]
    assert events[0].last_notified_at == _FakeDateTime.current


def test_emit_detection_door_open_has_no_position(
    db: Session,
    patched_session_local: sessionmaker,
    fake_clock: type[_FakeDateTime],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DOOR_OPEN은 EQUIPMENT처럼 좌표를 추적하지 않으므로, 랜덤 이벤트도 DOOR 슬롯에
    임의 바운딩박스를 넣지 않고 항상 좌표를 비워야 한다(실제 운영 코드인
    door_formatter.py와 동일한 규칙)."""
    camera = _seed_camera(db)
    _seed_event_type(db, "DOOR_OPEN")
    monkeypatch.setattr(random_event, "send_event", lambda db_, ev, send_type: True)

    random_event._emit_detection(camera.camera_id, "DOOR_OPEN", None, None)

    event = db.query(Event).one()
    assert len(event.event_objects) == 1
    event_object = event.event_objects[0]
    assert event_object.object_type_code == "DOOR"
    position = event_object.positions[0]
    assert position.pos_x is None
    assert position.pos_y is None
    assert position.width is None
    assert position.height is None


def test_emit_detection_throttles_ongoing_within_notify_interval(
    db: Session,
    patched_session_local: sessionmaker,
    fake_clock: type[_FakeDateTime],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """notify_interval_sec(3초)가 지나기 전에 재감지가 반복돼도 ONGOING을 또 보내면
    안 된다 - 실제 카메라 루프에서 고쳤던 것과 같은 버그의 재발 방지용."""
    camera = _seed_camera(db)
    _seed_event_type(db, "FALL_DOWN", notify_interval_sec=3)

    calls: list[tuple] = []
    monkeypatch.setattr(
        random_event,
        "send_event",
        lambda db_, ev, send_type: calls.append((ev.event_id, send_type)) or True,
    )

    # 1번째 폴링: 최초 감지라 START.
    random_event._emit_detection(camera.camera_id, "FALL_DOWN", None, None)
    # 2번째 폴링(+1초): notify_interval_sec(3초) 이내라 전송을 건너뛴다.
    _FakeDateTime.current = datetime(2026, 8, 9, 12, 0, 1)
    random_event._emit_detection(camera.camera_id, "FALL_DOWN", None, None)
    # 3번째 폴링(+2초): 여전히 3초 미만이라 또 건너뛴다.
    _FakeDateTime.current = datetime(2026, 8, 9, 12, 0, 2)
    random_event._emit_detection(camera.camera_id, "FALL_DOWN", None, None)

    events = db.query(Event).all()
    assert len(events) == 1
    event = events[0]
    # 재감지 자체(마지막 감지 시각)는 계속 갱신되지만, 알림은 간격 내라 보내지 않는다.
    assert event.last_detected_at == datetime(2026, 8, 9, 12, 0, 2)
    assert event.last_notified_at == datetime(2026, 8, 9, 12, 0, 0)
    assert calls == [(event.event_id, "START")]

    # 4번째 폴링(+3초): notify_interval_sec가 지나 ONGOING을 보낸다.
    _FakeDateTime.current = datetime(2026, 8, 9, 12, 0, 3)
    random_event._emit_detection(camera.camera_id, "FALL_DOWN", None, None)

    assert calls == [(event.event_id, "START"), (event.event_id, "ONGOING")]
    db.refresh(event)
    assert event.last_notified_at == datetime(2026, 8, 9, 12, 0, 3)


def test_emit_detection_thermal_event_also_throttles(
    db: Session,
    patched_session_local: sessionmaker,
    fake_clock: type[_FakeDateTime],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    camera = _seed_camera(db, camera_type="THERMAL", screen_width=640, screen_height=480)
    _seed_event_type(db, "HIGH_TEMP", notify_interval_sec=3)
    threshold = ThresholdSetting(
        camera_id=camera.camera_id, max_threshold_value=Decimal("90.00"), unit="C"
    )
    db.add(threshold)
    db.commit()
    db.refresh(threshold)

    calls: list[tuple] = []
    monkeypatch.setattr(
        random_event,
        "send_thermal_event",
        lambda db_, ev, send_type, *, event_val: calls.append((ev.event_id, send_type)) or True,
    )

    random_event._emit_detection(camera.camera_id, "HIGH_TEMP", None, threshold.threshold_id)
    _FakeDateTime.current = datetime(2026, 8, 9, 12, 0, 1)
    random_event._emit_detection(camera.camera_id, "HIGH_TEMP", None, threshold.threshold_id)

    events = db.query(Event).all()
    assert len(events) == 1
    assert calls == [(events[0].event_id, "START")]


@pytest.mark.parametrize(
    ("detection_timeout_sec", "notify_interval_sec", "expected"),
    [
        (5.0, 3.0, 2.5),  # detection_timeout_sec/2가 더 작음
        (60.0, 2.0, 2.0),  # notify_interval_sec가 더 작음
        (60.0, 60.0, 5.0),  # 둘 다 커서 상한(_MAX_POLL_INTERVAL_SEC)에 걸림
        (0.5, 0.5, 0.5),  # 하한(0.5초) 아래로는 내려가지 않음
    ],
)
def test_resolve_poll_interval_sec(
    detection_timeout_sec: float, notify_interval_sec: float, expected: float
) -> None:
    assert (
        random_event._resolve_poll_interval_sec(detection_timeout_sec, notify_interval_sec)
        == expected
    )
