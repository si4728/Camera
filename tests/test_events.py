import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from edge_vision.events import EventStatus, RuleDefinition, RuleEngine, SqliteEventStore
from edge_vision.inference import BoundingBox, Detection


class EventTests(unittest.TestCase):
    def setUp(self):
        self.base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.detection = Detection("no-helmet", 0.9, BoundingBox(0.1, 0.1, 0.3, 0.3), "person-1")
        self.rule = RuleDefinition("ppe-helmet", "no-helmet", 0.8, 2, 10)

    def test_persistence_realarm_and_reset(self):
        engine = RuleEngine()
        self.assertEqual(engine.evaluate("cam", "roi", self.rule, [self.detection], self.base), [])
        first = engine.evaluate("cam", "roi", self.rule, [self.detection], self.base + timedelta(seconds=2))
        self.assertEqual(len(first), 1)
        self.assertEqual(engine.evaluate("cam", "roi", self.rule, [self.detection], self.base + timedelta(seconds=5)), [])
        second = engine.evaluate("cam", "roi", self.rule, [self.detection], self.base + timedelta(seconds=12))
        self.assertEqual(len(second), 1)
        engine.evaluate("cam", "roi", self.rule, [], self.base + timedelta(seconds=13))
        self.assertEqual(engine.evaluate("cam", "roi", self.rule, [self.detection], self.base + timedelta(seconds=14)), [])

    def test_event_store_search_and_status_transition(self):
        event = RuleEngine().evaluate(
            "cam", "roi", RuleDefinition("instant", "no-helmet", persistence_seconds=0),
            [self.detection], self.base,
        )[0]
        with tempfile.TemporaryDirectory() as directory:
            store = SqliteEventStore(Path(directory) / "events.db")
            store.add(event)
            self.assertEqual(store.search(camera_id="cam")[0].event_id, event.event_id)
            store.update_status(event.event_id, EventStatus.ACKNOWLEDGED, "operator", "checked")
            self.assertEqual(store.get(event.event_id).status, EventStatus.ACKNOWLEDGED)
            store.update_status(event.event_id, EventStatus.RESOLVED, "operator")
            with self.assertRaises(ValueError):
                store.update_status(event.event_id, EventStatus.NEW, "operator")


if __name__ == "__main__":
    unittest.main()

