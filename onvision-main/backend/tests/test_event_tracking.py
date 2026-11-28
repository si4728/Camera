"""`app/services/event/tracking.py`(진행중 이벤트 런타임 레지스트리) 동작 확인."""

from app.services.event.tracking import EventTrackRegistry, TrackKey


def _key(track_id: int | None = 1, zone_id: int | None = 10) -> TrackKey:
    return TrackKey(
        camera_id=1, event_type_code="VIRTUAL_FENCE", zone_id=zone_id, track_id=track_id
    )


def test_get_returns_none_when_not_registered() -> None:
    registry = EventTrackRegistry()
    assert registry.get(_key()) is None


def test_put_then_get_returns_event_id() -> None:
    registry = EventTrackRegistry()
    registry.put(_key(), 42)
    assert registry.get(_key()) == 42


def test_discard_removes_single_key() -> None:
    registry = EventTrackRegistry()
    registry.put(_key(track_id=1), 1)
    registry.put(_key(track_id=2), 2)

    registry.discard(_key(track_id=1))

    assert registry.get(_key(track_id=1)) is None
    assert registry.get(_key(track_id=2)) == 2


def test_discard_event_removes_every_key_pointing_to_it() -> None:
    """같은 event_id를 가리키는 키가 여러 개(같은 이벤트에 여러 track_id가 섞이는
    경우는 없지만, 이벤트 종료 시 관련 키를 전부 정리한다는 계약을 확인)."""
    registry = EventTrackRegistry()
    registry.put(_key(track_id=1), 99)
    registry.put(_key(track_id=2), 99)
    registry.put(_key(track_id=3), 100)

    registry.discard_event(99)

    assert registry.get(_key(track_id=1)) is None
    assert registry.get(_key(track_id=2)) is None
    assert registry.get(_key(track_id=3)) == 100


def test_clear_removes_all_keys() -> None:
    registry = EventTrackRegistry()
    registry.put(_key(track_id=1), 1)
    registry.put(_key(track_id=2), 2)

    registry.clear()

    assert registry.get(_key(track_id=1)) is None
    assert registry.get(_key(track_id=2)) is None


def test_track_key_distinguishes_by_zone_and_track_id() -> None:
    """같은 카메라·이벤트 유형이라도 zone_id/track_id가 다르면 별개 키다(동일 폴리곤에
    여러 명이 동시에 있어도 사람별로 이벤트를 구분하기 위한 핵심 계약)."""
    registry = EventTrackRegistry()
    registry.put(_key(track_id=1, zone_id=10), 1)
    registry.put(_key(track_id=1, zone_id=20), 2)
    registry.put(_key(track_id=2, zone_id=10), 3)

    assert registry.get(_key(track_id=1, zone_id=10)) == 1
    assert registry.get(_key(track_id=1, zone_id=20)) == 2
    assert registry.get(_key(track_id=2, zone_id=10)) == 3
