"""Opt-in local safety processing. Stores unvalidated observations, never activates alarms."""
from dataclasses import replace
import sqlite3
import threading

from .events import RuleEngine
from .inference import Detection
from .safety_pipelines import PpeState


class SafetyProcessor:
    def __init__(self, *, ppe_model, ppe_pipeline, fall_runner, candidate_selector,
                 rules, event_store, pending_capacity, evidence_store=None):
        if pending_capacity < 1:
            raise ValueError("explicit positive pending event capacity is required")
        self.ppe_model, self.ppe_pipeline = ppe_model, ppe_pipeline
        self.fall_runner, self.candidate_selector = fall_runner, candidate_selector
        self.rules = tuple(rules)
        supported = {"fall_confirmed"} | {f"ppe_not_worn:{item}" for item in ppe_pipeline.items}
        if not self.rules or any(r.class_name not in supported for r in self.rules):
            raise ValueError("explicit supported safety event rules are required")
        if len({r.rule_id for r in self.rules}) != len(self.rules):
            raise ValueError("duplicate safety rule id")
        self.events, self.evidence = event_store, evidence_store
        self.engine = RuleEngine()
        self.pending_capacity = pending_capacity
        self.pending = []
        self.latest = None
        self.last_error = None
        self._lock = threading.RLock()

    def flush_pending(self):
        with self._lock:
            if hasattr(self.events,"flush"):
                self.events.flush()
            while self.pending:
                event = self.pending[0]
                try:
                    self.events.add(event)
                except sqlite3.IntegrityError:
                    # A commit followed by a transport/storage error may have succeeded.
                    if self.events.get(event.event_id) != event:
                        raise
                except Exception as exc:
                    self.last_error = type(exc).__name__
                    return False
                self.pending.pop(0)
            self.last_error = getattr(self.events,"last_error",None)
            return True

    def invalidate(self, camera_id):
        with self._lock:
            self.engine.reset_camera(camera_id)
            self.fall_runner.pipeline.remove_camera(camera_id)

    def process(self, frame, tracked_detections):
        try:
            return self._process(frame, tracked_detections)
        except Exception:
            self.invalidate(frame.camera_id)
            raise

    def _process(self, frame, tracked_detections):
        with self._lock:
            self.flush_pending()
            # Reserve worst-case one event per configured rule per tracked person
            # before consuming state. Backpressure cannot silently discard events.
            persons = [d for d in tracked_detections if d.class_name == "person"]
            if len(self.pending)+len(persons)*len(self.rules) > self.pending_capacity:
                self.last_error = "PendingCapacityExceeded"
                raise BufferError("safety event queue capacity exhausted")
            ppe = self.ppe_pipeline.evaluate(frame, {
                "persons": persons, "equipment": self.ppe_model.infer(frame),
            })
            candidates = self.candidate_selector(frame, persons)
            self.fall_runner.pipeline.observe_tracks(frame,persons)
            fall = self.fall_runner.process(frame, candidates)
            by_track = {d.track_id: d for d in persons if d.track_id is not None}
            signals = []
            metadata = {"validation_status": "unvalidated", "alarm_eligible": False,
                        "frame_sequence": frame.sequence}
            for result in ppe:
                person = by_track.get(result.track_id)
                if person is None:
                    continue
                for item, state in result.states.items():
                    if state == PpeState.NOT_WORN:
                        signals.append(Detection(f"ppe_not_worn:{item}", person.confidence,
                            person.box, person.track_id, {**metadata,"ppe_item":item,"ppe_state":state.value,
                            "confidence_basis":"person_detection"}))
            for result in fall:
                person = by_track.get(result.track_id)
                if result.confirmed and person is not None:
                    signals.append(Detection("fall_confirmed", person.confidence, person.box,
                        person.track_id, {**metadata,"posture":result.posture.value,
                                          "confidence_basis":"person_detection"}))
            for rule in self.rules:
                for event in self.engine.evaluate(frame.camera_id, "camera", rule, signals, frame.captured_at):
                    if self.evidence is not None:
                        try:
                            event = self.evidence.save(event, frame, persons)
                        except (OSError, RuntimeError, ValueError) as exc:
                            event = replace(event, metadata={**event.metadata,"evidence_error":type(exc).__name__})
                    self.pending.append(event)
            self.latest = {"camera_id":frame.camera_id,"frame_sequence":frame.sequence,
                           "ppe":ppe,"fall":fall,"validation_status":"unvalidated",
                           "ppe_unsupported_states": sorted({s.value for s in PpeState} -
                               {state.value for _, state in self.ppe_pipeline.label_map.values()} - {"Unknown"})}
            self.flush_pending()
            return self.latest
