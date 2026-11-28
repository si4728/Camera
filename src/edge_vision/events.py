from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from collections.abc import Iterator
from typing import Any

from .inference import Detection


class EventStatus(StrEnum):
    NEW = "new"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"
    FALSE_POSITIVE = "false_positive"


@dataclass(frozen=True, slots=True)
class RuleDefinition:
    rule_id: str
    class_name: str
    min_confidence: float = 0.5
    persistence_seconds: float = 1.0
    re_alarm_interval_seconds: float = 60.0

    def __post_init__(self) -> None:
        if not self.rule_id or not self.class_name:
            raise ValueError("rule id and class are required")
        if not 0 <= self.min_confidence <= 1:
            raise ValueError("minimum confidence must be between 0 and 1")
        if self.persistence_seconds < 0 or self.re_alarm_interval_seconds < 0:
            raise ValueError("rule durations cannot be negative")


@dataclass(frozen=True, slots=True)
class Event:
    event_id: str
    camera_id: str
    roi_id: str
    rule_id: str
    event_type: str
    occurred_at: datetime
    confidence: float
    track_id: str | None
    status: EventStatus = EventStatus.NEW
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class _RuleState:
    first_seen_at: datetime
    last_seen_at: datetime
    last_alarm_at: datetime | None = None


class RuleEngine:
    """Stateful Detection-to-Event conversion with persistence and re-alarm."""

    def __init__(self):
        self._states: dict[tuple[str, str, str, str], _RuleState] = {}
        self._lock = threading.RLock()

    def reset_camera(self, camera_id: str) -> None:
        """Interrupted inference must not count as continuous event evidence."""
        with self._lock:
            for key in list(self._states):
                if key[0] == camera_id:
                    del self._states[key]

    def evaluate(
        self,
        camera_id: str,
        roi_id: str,
        rule: RuleDefinition,
        detections: list[Detection],
        observed_at: datetime,
    ) -> list[Event]:
        if observed_at.tzinfo is None:
            raise ValueError("observed_at must be timezone-aware")
        matches = [
            detection for detection in detections
            if detection.class_name == rule.class_name and detection.confidence >= rule.min_confidence
        ]
        active_keys: set[tuple[str, str, str, str]] = set()
        events: list[Event] = []
        with self._lock:
            for detection in matches:
                identity = detection.track_id or "untracked"
                key = (camera_id, roi_id, rule.rule_id, identity)
                active_keys.add(key)
                state = self._states.get(key)
                if state is None:
                    state = _RuleState(observed_at, observed_at)
                    self._states[key] = state
                else:
                    state.last_seen_at = observed_at
                persistent = (observed_at - state.first_seen_at).total_seconds() >= rule.persistence_seconds
                due = state.last_alarm_at is None or (
                    observed_at - state.last_alarm_at
                ).total_seconds() >= rule.re_alarm_interval_seconds
                if persistent and due:
                    event = Event(
                        event_id=str(uuid.uuid4()),
                        camera_id=camera_id,
                        roi_id=roi_id,
                        rule_id=rule.rule_id,
                        event_type=rule.class_name,
                        occurred_at=observed_at,
                        confidence=detection.confidence,
                        track_id=detection.track_id,
                        metadata=detection.metadata or {},
                    )
                    events.append(event)
                    state.last_alarm_at = observed_at

            prefix = (camera_id, roi_id, rule.rule_id)
            stale = [key for key in self._states if key[:3] == prefix and key not in active_keys]
            for key in stale:
                del self._states[key]
        return events


class SqliteEventStore:
    SCHEMA_VERSION = 1

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_info (
                    version INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    event_id TEXT PRIMARY KEY,
                    camera_id TEXT NOT NULL,
                    roi_id TEXT NOT NULL,
                    rule_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    track_id TEXT,
                    status TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    updated_by TEXT,
                    memo TEXT,
                    updated_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_events_time ON events(occurred_at DESC);
                CREATE INDEX IF NOT EXISTS idx_events_camera_status ON events(camera_id, status);
                """
            )
            row = connection.execute("SELECT version FROM schema_info LIMIT 1").fetchone()
            if row is None:
                connection.execute("INSERT INTO schema_info(version) VALUES (?)", (self.SCHEMA_VERSION,))
            elif row["version"] != self.SCHEMA_VERSION:
                raise ValueError("unsupported event database schema version")

    def add(self, event: Event) -> None:
        with self._lock, self._connection() as connection:
            connection.execute(
                """INSERT INTO events(
                    event_id, camera_id, roi_id, rule_id, event_type, occurred_at,
                    confidence, track_id, status, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    event.event_id, event.camera_id, event.roi_id, event.rule_id,
                    event.event_type, event.occurred_at.isoformat(), event.confidence,
                    event.track_id, event.status.value,
                    json.dumps(event.metadata, ensure_ascii=False, sort_keys=True),
                ),
            )

    def get(self, event_id: str) -> Event:
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM events WHERE event_id = ?", (event_id,)).fetchone()
        if row is None:
            raise KeyError(f"unknown event: {event_id}")
        return self._to_event(row)

    def search(
        self,
        camera_id: str | None = None,
        status: EventStatus | None = None,
        limit: int = 100,
    ) -> list[Event]:
        if not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        clauses, parameters = [], []
        if camera_id:
            clauses.append("camera_id = ?")
            parameters.append(camera_id)
        if status:
            clauses.append("status = ?")
            parameters.append(status.value)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self._connection() as connection:
            rows = connection.execute(
                f"SELECT * FROM events{where} ORDER BY occurred_at DESC LIMIT ?",  # noqa: S608
                (*parameters, limit),
            ).fetchall()
        return [self._to_event(row) for row in rows]

    def update_status(self, event_id: str, status: EventStatus, operator: str, memo: str = "") -> None:
        if not operator.strip():
            raise ValueError("operator is required")
        current = self.get(event_id)
        allowed = {
            EventStatus.NEW: {EventStatus.ACKNOWLEDGED, EventStatus.RESOLVED, EventStatus.FALSE_POSITIVE},
            EventStatus.ACKNOWLEDGED: {EventStatus.RESOLVED, EventStatus.FALSE_POSITIVE},
            EventStatus.RESOLVED: set(),
            EventStatus.FALSE_POSITIVE: set(),
        }
        if status not in allowed[current.status]:
            raise ValueError(f"invalid event transition: {current.status} -> {status}")
        with self._lock, self._connection() as connection:
            connection.execute(
                """UPDATE events SET status = ?, updated_by = ?, memo = ?, updated_at = ?
                   WHERE event_id = ?""",
                (status.value, operator, memo, datetime.now(timezone.utc).isoformat(), event_id),
            )

    @staticmethod
    def _to_event(row: sqlite3.Row) -> Event:
        return Event(
            event_id=row["event_id"], camera_id=row["camera_id"], roi_id=row["roi_id"],
            rule_id=row["rule_id"], event_type=row["event_type"],
            occurred_at=datetime.fromisoformat(row["occurred_at"]), confidence=row["confidence"],
            track_id=row["track_id"], status=EventStatus(row["status"]),
            metadata=json.loads(row["metadata_json"]),
        )
