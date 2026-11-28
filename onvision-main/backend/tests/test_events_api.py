"""`app/api/events.py`(이벤트 이력 조회 API) 동작 확인"""

from collections.abc import Generator
from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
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
from app.db.session import get_db
from app.main import app
from app.services.event.lifecycle import EventObjectInput, create_or_update_event
from app.services.event.tracking import EventTrackRegistry
from tests.conftest import autoincrement_pk, create_sqlite_engine


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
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
def events_client(db_session: Session) -> Generator[TestClient, None, None]:
    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _seed_camera(db_session: Session, **overrides: Any) -> Camera:
    nvr = NvrInfo(
        nvr_name="엠스톤 NVR 1호기",
        ip_address="192.168.0.10",
        port=8080,
        account_id="onbranding",
        account_password="encrypted",
        api_base_url="http://192.168.0.10:8080",
    )
    db_session.add(nvr)
    db_session.flush()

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
    db_session.add(camera)
    db_session.commit()
    db_session.refresh(camera)
    return camera


def _seed_event(db_session: Session, camera: Camera, *, track_id: int, **overrides: Any) -> Event:
    if db_session.get(EventType, "FALL_DOWN") is None:
        db_session.add(EventType(event_type_code="FALL_DOWN", event_type_name="전도"))
        db_session.commit()

    event, _ = create_or_update_event(
        db_session,
        event_type_code="FALL_DOWN",
        camera_id=camera.camera_id,
        detected_at=datetime(2026, 8, 9, 10, 0, 0),
        track_id=track_id,
        objects=[
            EventObjectInput(
                object_type_code="PERSON",
                pos_x=1,
                pos_y=2,
                width=30,
                height=60,
                screen_width=1920,
                screen_height=1080,
            )
        ],
        registry=EventTrackRegistry(),
        **overrides,
    )
    return event


def test_list_events_returns_seeded_events(events_client: TestClient, db_session: Session) -> None:
    camera = _seed_camera(db_session)
    _seed_event(db_session, camera, track_id=1)
    _seed_event(db_session, camera, track_id=2)

    response = events_client.get("/api/events")

    assert response.status_code == 200
    assert len(response.json()) == 2


def test_list_events_filters_by_camera_id(events_client: TestClient, db_session: Session) -> None:
    camera_a = _seed_camera(db_session)
    camera_b = _seed_camera(db_session, channel_no=2)
    _seed_event(db_session, camera_a, track_id=1)
    _seed_event(db_session, camera_b, track_id=1)

    response = events_client.get("/api/events", params={"camera_id": camera_a.camera_id})

    body = response.json()
    assert len(body) == 1
    assert body[0]["camera_id"] == camera_a.camera_id


def test_get_event_detail_includes_objects_and_positions(
    events_client: TestClient, db_session: Session
) -> None:
    camera = _seed_camera(db_session)
    event = _seed_event(db_session, camera, track_id=1)

    response = events_client.get(f"/api/events/{event.event_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["event_id"] == event.event_id
    assert body["event_status"] == "ONGOING"
    assert len(body["event_objects"]) == 1
    assert len(body["event_objects"][0]["positions"]) == 1
    assert body["send_logs"] == []


def test_get_event_detail_with_null_position_object(
    events_client: TestClient, db_session: Session
) -> None:
    """EQUIPMENT/DOOR처럼 pos_x/pos_y/width/height가 None인 슬롯도 API 응답 스키마를
    통과해야 한다(EventObjectPositionRead가 이 필드들을 nullable로 선언해야 함)."""
    camera = _seed_camera(db_session)
    db_session.add(EventType(event_type_code="DOOR_OPEN", event_type_name="문 개폐"))
    db_session.commit()

    event, _ = create_or_update_event(
        db_session,
        event_type_code="DOOR_OPEN",
        camera_id=camera.camera_id,
        detected_at=datetime(2026, 8, 9, 10, 0, 0),
        objects=[
            EventObjectInput(
                object_type_code="DOOR",
                pos_x=None,
                pos_y=None,
                width=None,
                height=None,
                screen_width=1920,
                screen_height=1080,
            )
        ],
    )

    response = events_client.get(f"/api/events/{event.event_id}")

    assert response.status_code == 200
    position = response.json()["event_objects"][0]["positions"][0]
    assert position["pos_x"] is None
    assert position["width"] is None


def test_get_event_detail_404_when_missing(events_client: TestClient) -> None:
    response = events_client.get("/api/events/9999")
    assert response.status_code == 404
    assert response.json()["error_code"] == "NOT_FOUND"
