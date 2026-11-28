"""진행중(ONGOING) 이벤트를 추적하기 위한 런타임(메모리) 레지스트리."""

from dataclasses import dataclass
from threading import Lock


@dataclass(frozen=True)
class TrackKey:
    """진행중 이벤트 하나를 식별하는 키."""

    camera_id: int
    event_type_code: str
    zone_id: int | None
    track_id: int | None


class EventTrackRegistry:
    """`TrackKey` -> `event_id` 인메모리 매핑."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._event_id_by_key: dict[TrackKey, int] = {}

    def get(self, key: TrackKey) -> int | None:
        with self._lock:
            return self._event_id_by_key.get(key)

    def put(self, key: TrackKey, event_id: int) -> None:
        with self._lock:
            self._event_id_by_key[key] = event_id

    def discard(self, key: TrackKey) -> None:
        with self._lock:
            self._event_id_by_key.pop(key, None)

    def discard_event(self, event_id: int) -> None:
        """이벤트가 종료(ENDED)될 때, 그 이벤트를 가리키던 키를 전부 제거한다."""
        with self._lock:
            stale_keys = [key for key, value in self._event_id_by_key.items() if value == event_id]
            for key in stale_keys:
                del self._event_id_by_key[key]

    def clear(self) -> None:
        """테스트 및 프로세스 재시작 시뮬레이션용. 운영 코드에서는 호출하지 않는다."""
        with self._lock:
            self._event_id_by_key.clear()


default_registry = EventTrackRegistry()
