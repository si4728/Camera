"""`app/services/event/markrover_client.py`(마크로버 이벤트 전송, event_send_log 기록) 동작 확인."""

from collections.abc import Generator
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from sqlalchemy import event as sa_event
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Camera, Event, EventObject, EventType, NvrInfo, ThresholdSetting, Zone
from app.services.event import markrover_client
from tests.conftest import autoincrement_pk, create_sqlite_engine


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
        markrover_client.EventSendLog.__table__,
    )
    listeners = [
        (NvrInfo, autoincrement_pk(NvrInfo, "nvr_id")),
        (Camera, autoincrement_pk(Camera, "camera_id")),
        (Event, autoincrement_pk(Event, "event_id")),
        (
            markrover_client.EventSendLog,
            autoincrement_pk(markrover_client.EventSendLog, "send_log_id"),
        ),
    ]
    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    try:
        yield session
    finally:
        session.close()
        for model, listener in listeners:
            sa_event.remove(model, "before_insert", listener)
        engine.dispose()


def _seed_event(
    db: Session,
    *,
    event_type_code: str = "VIRTUAL_FENCE",
    notify_interval_sec: int = 30,
    **overrides: Any,
) -> Event:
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
    db.flush()
    # notify_interval_sec은 DB server_default(30)가 있지만, flush만으로는 Python 쪽
    # 속성에 반영되지 않아(refresh 필요) 테스트에서는 항상 명시적으로 값을 준다.
    event_type = EventType(
        event_type_code=event_type_code,
        event_type_name=event_type_code,
        notify_interval_sec=notify_interval_sec,
    )
    db.add(event_type)
    db.flush()

    base: dict[str, Any] = {
        "event_type_code": event_type_code,
        "camera_id": camera.camera_id,
        "started_at": datetime(2026, 8, 9, 10, 0, 0),
        "last_detected_at": datetime(2026, 8, 9, 10, 0, 0),
        "last_notified_at": datetime(2026, 8, 9, 10, 0, 0),
        "event_status": "ONGOING",
        "risk_level": "WARNING" if event_type_code != "HIGH_TEMP" else None,
    }
    base.update(overrides)
    event = Event(**base)
    event.event_objects = []
    db.add(event)
    db.commit()
    db.refresh(event)
    return event


def _settings(**overrides: Any) -> SimpleNamespace:
    base = {
        "markrover_api_base_url": "",
        "markrover_api_timeout_sec": 5.0,
        "markrover_api_username": "",
        "markrover_api_password": "",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _seed_send_log(
    db: Session,
    event: Event,
    *,
    sent_at: datetime,
    send_type: str = "ONGOING",
    send_status: str = "SENT",
) -> markrover_client.EventSendLog:
    """`notify_interval_sec` 간격 계산의 기준이 될 "마지막 전송 시도"를 직접 심는다.

    `send_event()`/`send_thermal_event()`를 거치지 않고 `EventSendLog`를 바로
    만들어서 `sent_at`을 원하는 시각으로 고정한다(실제 함수는 `server_default=now()`라
    시각을 테스트에서 제어할 수 없다).
    """
    log = markrover_client.EventSendLog(
        event_id=event.event_id,
        send_type=send_type,
        send_status=send_status,
        risk_level=event.risk_level,
        sent_at=sent_at,
    )
    db.add(log)
    db.commit()
    db.refresh(log)
    return log


# --- send_event(표준 이벤트 API) ---------------------------------------------------


def test_send_event_skips_http_call_and_records_failed_when_base_url_unset(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(markrover_client, "get_settings", lambda: _settings())
    event = _seed_event(db)

    log = markrover_client.send_event(db, event, "START")

    assert log.send_status == "FAILED"
    assert log.http_status_code is None
    assert "정의서 미수령" in log.response_body


def test_send_event_records_sent_on_success(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        markrover_client,
        "get_settings",
        lambda: _settings(
            markrover_api_base_url="http://markrover.local",
            markrover_api_username="mkuser",
            markrover_api_password="mkpass",
        ),
    )
    event = _seed_event(db)

    captured: dict[str, Any] = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        captured["authorization"] = request.headers.get("authorization", "")
        captured["path"] = request.url.path
        return httpx2.Response(200, json={"RESULT": "OK"})

    log = markrover_client.send_event(db, event, "START", transport=httpx2.MockTransport(handler))

    assert log.send_status == "SENT"
    assert log.http_status_code == 200
    assert log.send_type == "START"
    assert log.risk_level == "WARNING"
    # 표준 이벤트 API도 온도 API와 같은 base_url/Basic Auth를 쓴다는 가정 확인
    assert captured["authorization"].startswith("Basic ")
    assert captured["path"] == "/mkv1/rcv/event"


def test_send_event_records_failed_on_http_error_status(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        markrover_client,
        "get_settings",
        lambda: _settings(markrover_api_base_url="http://markrover.local"),
    )
    event = _seed_event(db)

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(500, text="internal error")

    log = markrover_client.send_event(db, event, "ONGOING", transport=httpx2.MockTransport(handler))

    assert log.send_status == "FAILED"
    assert log.http_status_code == 500


def test_send_event_records_failed_on_network_error_without_status_code(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        markrover_client,
        "get_settings",
        lambda: _settings(markrover_api_base_url="http://markrover.local"),
    )
    event = _seed_event(db)

    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused", request=request)

    log = markrover_client.send_event(db, event, "END", transport=httpx2.MockTransport(handler))

    assert log.send_status == "FAILED"
    assert log.http_status_code is None


def test_send_event_does_not_raise_so_caller_can_continue(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """재시도 없음 정책 — 전송 실패가 이벤트 처리 파이프라인을 중단시키면 안 된다."""
    monkeypatch.setattr(markrover_client, "get_settings", lambda: _settings())
    event = _seed_event(db)

    markrover_client.send_event(db, event, "START")  # 예외 없이 반환되면 통과


# --- send_thermal_event(온도 전용 API) ---------------------------------------------


def test_send_thermal_event_skips_when_base_url_unset(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(markrover_client, "get_settings", lambda: _settings())
    event = _seed_event(db, event_type_code="HIGH_TEMP", zone_id=None)

    log = markrover_client.send_thermal_event(db, event, "START", event_val=Decimal("90.0"))

    assert log.send_status == "FAILED"
    assert log.http_status_code is None


def test_send_thermal_event_sends_basic_auth_and_records_sent(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        markrover_client,
        "get_settings",
        lambda: _settings(
            markrover_api_base_url="http://markrover.local",
            markrover_api_username="mkuser",
            markrover_api_password="mkpass",
        ),
    )
    event = _seed_event(db, event_type_code="HIGH_TEMP", zone_id=None, risk_level=None)

    captured: dict[str, Any] = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        captured["authorization"] = request.headers.get("authorization", "")
        captured["path"] = request.url.path
        return httpx2.Response(200, json={"RESULT_CODE": "S", "RESULT_MSG": "OK"})

    log = markrover_client.send_thermal_event(
        db, event, "ONGOING", event_val=Decimal("95.3"), transport=httpx2.MockTransport(handler)
    )

    assert log.send_status == "SENT"
    assert captured["authorization"].startswith("Basic ")
    assert captured["path"] == "/mkv1/rcv/thermal"
    assert log.risk_level is None  # HIGH_TEMP는 risk_level 개념이 없음


def test_send_thermal_event_records_failed_on_http_error_status(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        markrover_client,
        "get_settings",
        lambda: _settings(
            markrover_api_base_url="http://markrover.local",
            markrover_api_username="mkuser",
            markrover_api_password="mkpass",
        ),
    )
    event = _seed_event(db, event_type_code="HIGH_TEMP", zone_id=None)

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(401, text="unauthorized")

    log = markrover_client.send_thermal_event(
        db, event, "START", event_val=Decimal("90.0"), transport=httpx2.MockTransport(handler)
    )

    assert log.send_status == "FAILED"
    assert log.http_status_code == 401


# --- ONGOING 알림 간격 제한(event_type.notify_interval_sec) ------------------------


def test_send_event_skips_ongoing_within_notify_interval(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        markrover_client,
        "get_settings",
        lambda: _settings(markrover_api_base_url="http://markrover.local"),
    )
    event = _seed_event(db, notify_interval_sec=30)
    last_sent_at = datetime(2026, 8, 9, 10, 0, 0)
    _seed_send_log(db, event, sent_at=last_sent_at, send_type="START")

    called = False

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal called
        called = True
        return httpx2.Response(200, json={"RESULT": "OK"})

    log = markrover_client.send_event(
        db,
        event,
        "ONGOING",
        transport=httpx2.MockTransport(handler),
        now=last_sent_at + timedelta(seconds=5),  # 30초 간격 중 5초 경과
    )

    assert log is None
    assert not called  # API 호출 자체가 일어나지 않아야 함
    # event_send_log에 새 행이 추가되지 않아야 함(START 1건만 남아 있어야 함)
    remaining = (
        db.execute(
            select(markrover_client.EventSendLog).where(
                markrover_client.EventSendLog.event_id == event.event_id
            )
        )
        .scalars()
        .all()
    )
    assert len(remaining) == 1


def test_send_event_sends_ongoing_after_notify_interval_elapsed(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        markrover_client,
        "get_settings",
        lambda: _settings(markrover_api_base_url="http://markrover.local"),
    )
    event = _seed_event(db, notify_interval_sec=30)
    last_sent_at = datetime(2026, 8, 9, 10, 0, 0)
    _seed_send_log(db, event, sent_at=last_sent_at, send_type="START")

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json={"RESULT": "OK"})

    log = markrover_client.send_event(
        db,
        event,
        "ONGOING",
        transport=httpx2.MockTransport(handler),
        now=last_sent_at + timedelta(seconds=31),  # 30초 간격을 넘겨서 도착
    )

    assert log is not None
    assert log.send_status == "SENT"
    assert log.send_type == "ONGOING"


def test_send_event_start_and_end_ignore_notify_interval(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """START/END는 마지막 전송 직후라도 간격 제한 없이 항상 보낸다."""
    monkeypatch.setattr(
        markrover_client,
        "get_settings",
        lambda: _settings(markrover_api_base_url="http://markrover.local"),
    )
    event = _seed_event(db, notify_interval_sec=30)
    last_sent_at = datetime(2026, 8, 9, 10, 0, 0)
    _seed_send_log(db, event, sent_at=last_sent_at, send_type="ONGOING")

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json={"RESULT": "OK"})

    log = markrover_client.send_event(
        db,
        event,
        "END",
        transport=httpx2.MockTransport(handler),
        now=last_sent_at + timedelta(seconds=1),  # 간격 내지만 END라 무조건 전송
    )

    assert log is not None
    assert log.send_status == "SENT"
    assert log.send_type == "END"


def test_send_thermal_event_skips_ongoing_within_notify_interval(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        markrover_client,
        "get_settings",
        lambda: _settings(markrover_api_base_url="http://markrover.local"),
    )
    event = _seed_event(
        db, event_type_code="HIGH_TEMP", zone_id=None, risk_level=None, notify_interval_sec=30
    )
    last_sent_at = datetime(2026, 8, 9, 10, 0, 0)
    _seed_send_log(db, event, sent_at=last_sent_at, send_type="START")

    called = False

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal called
        called = True
        return httpx2.Response(200, json={"RESULT_CODE": "S", "RESULT_MSG": "OK"})

    log = markrover_client.send_thermal_event(
        db,
        event,
        "ONGOING",
        event_val=Decimal("95.3"),
        transport=httpx2.MockTransport(handler),
        now=last_sent_at + timedelta(seconds=5),
    )

    assert log is None
    assert not called
