import json
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from urllib.request import urlopen

from edge_vision.events import RuleDefinition, SqliteEventStore
from edge_vision.inference import BoundingBox, Detection
from edge_vision.safety_pipelines import PpePipeline, FallPipeline, CandidateFallRunner
from edge_vision.safety_service import SafetyProcessor
from edge_vision.person_detection import PersonDetectionWorker, DetectionResultStore
from edge_vision.roi_config import MemoryRoiStore
from edge_vision.stream import FrameBroker, StreamSupervisor
from edge_vision.web import ManagementServer, WebApplication
from edge_vision.integration_contracts import MqttContract, RetryDispatcher, RelayContract, status_envelope
from edge_vision.fall_features import extract_pose_features
from tests.test_safety_pipelines import frame, person
from tests.test_person_detection import FakePersonDetector


class Equipment:
    def infer(self,f):
        return [Detection("helmet_no_wear",.9,BoundingBox(.2,.2,.3,.3))]


class Pose:
    def infer(self,f):
        trace=json.loads((Path(__file__).parent/"fixtures"/"safety_observations.json").read_text())
        states={entry["seconds"]:entry["posture"] for entry in trace["frames"]}
        return [person(states.get(f.sequence,"Unknown"),track=None)]


def processor(store,*,capacity=10,evidence=None,persistence=0):
    ppe=PpePipeline("people","ppe",required_items=("helmet",),
                    label_map={"helmet_no_wear":("helmet","NotWorn")},
                    confidence=.6,minimum_person_height_pixels=20)
    fall=FallPipeline(posture_classifier=lambda f,d:d.metadata["posture"],lying_seconds=2,maximum_gap_seconds=2)
    return SafetyProcessor(ppe_model=Equipment(),ppe_pipeline=ppe,
        fall_runner=CandidateFallRunner(Pose(),fall,minimum_overlap=.5),
        candidate_selector=lambda f,d:d,rules=(RuleDefinition("ppe","ppe_not_worn:helmet",.6,persistence,60),
                                             RuleDefinition("fall","fall_confirmed",.6,0,60)),
        event_store=store,pending_capacity=capacity,evidence_store=evidence)


class SafetyServiceTests(unittest.TestCase):
    def test_recorded_observations_to_database_reset_dedup_and_alarm_gate(self):
        with tempfile.TemporaryDirectory() as directory:
            store=SqliteEventStore(Path(directory)/"events.db");service=processor(store)
            for t in (0,1,2,3,4):service.process(frame(t),[person()])
            events=store.search()
            self.assertEqual(sorted(e.event_type for e in events),["fall_confirmed","ppe_not_worn:helmet"])
            self.assertEqual(service.latest["frame_sequence"],4)
            self.assertIn("Incorrect",service.latest["ppe_unsupported_states"])
            relay=RelayContract("mock","high","low","pulse",.5)
            for event in events:
                self.assertFalse(event.metadata["alarm_eligible"])
                with self.assertRaises(ValueError):relay.command(event)

    def test_storage_failure_retries_same_event_and_media_failure_is_visible(self):
        with tempfile.TemporaryDirectory() as directory:
            actual=SqliteEventStore(Path(directory)/"events.db")
            class FailingStore:
                fail=True
                def add(self,event):
                    if self.fail:raise OSError("simulated full disk")
                    actual.add(event)
                def get(self,identifier):return actual.get(identifier)
            class FailingEvidence:
                def save(self,*args):raise OSError("simulated media failure")
            store=FailingStore();service=processor(store,evidence=FailingEvidence())
            service.process(frame(),[person()]);self.assertEqual(len(service.pending),1)
            identifier=service.pending[0].event_id
            self.assertEqual(service.last_error,"OSError")
            store.fail=False;self.assertTrue(service.flush_pending())
            event=actual.get(identifier);self.assertEqual(event.metadata["evidence_error"],"OSError")
            service.flush_pending();self.assertEqual(len(actual.search()),1)

    def test_commit_then_error_retry_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            actual=SqliteEventStore(Path(directory)/"events.db")
            class AmbiguousStore:
                first=True
                def add(self,event):
                    actual.add(event)
                    if self.first:self.first=False;raise OSError("after commit")
                def get(self,identifier):return actual.get(identifier)
            service=processor(AmbiguousStore());service.process(frame(),[person()])
            self.assertEqual(len(service.pending),1);self.assertTrue(service.flush_pending())
            self.assertEqual(len(actual.search()),1)

    def test_queue_backpressure_preserves_pending_and_interrupts_continuity(self):
        class Store:
            def add(self,e):raise OSError()
        service=processor(Store(),capacity=2)
        service.process(frame(),[person()]);pending=service.pending[0].event_id
        with self.assertRaises(BufferError):service.process(frame(1),[person()])
        self.assertEqual(service.pending[0].event_id,pending)
        self.assertEqual(service.fall_runner.pipeline._tracks,{})

    def test_actual_worker_to_rest_and_recovers_model_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            store=SqliteEventStore(Path(directory)/"events.db");service=processor(store)
            class RecoveringEquipment(Equipment):
                fail=True
                def infer(self,f):
                    if self.fail:self.fail=False;raise RuntimeError("fixture failure")
                    return super().infer(f)
            class People(FakePersonDetector):
                def infer(self,f):return [person()]
            service.ppe_model=RecoveringEquipment()
            broker=FrameBroker();results=DetectionResultStore()
            worker=PersonDetectionWorker("a",broker,People(),results,MemoryRoiStore(),ai_fps=1000,safety_processor=service)
            supervisor=StreamSupervisor(lambda c:None)
            server=ManagementServer(WebApplication([],supervisor,event_store=store),port=0)
            worker.start();server.start()
            try:
                broker.publish(frame())
                deadline=time.monotonic()+2
                while results.get("a") is None and time.monotonic()<deadline:time.sleep(.01)
                self.assertEqual(worker.last_safety_error,"RuntimeError")
                self.assertIsNotNone(results.get("a"))
                time.sleep(worker.period)
                broker.publish(frame(1))
                deadline=time.monotonic()+2
                while not store.search() and time.monotonic()<deadline:time.sleep(.01)
                # Wait for this whole frame's persistence/recovery, rather than
                # racing REST against the first visible event commit.
                deadline=time.monotonic()+2
                while (results.get("a") is None or results.get("a").frame_sequence!=1) and time.monotonic()<deadline:time.sleep(.005)
                self.assertEqual(results.get("a").frame_sequence,1)
                with urlopen(f"http://{server.address[0]}:{server.address[1]}/api/v1/events",timeout=2) as response:
                    events=json.load(response)
                self.assertEqual(len(events),1)
                self.assertEqual(events[0]["event_type"],"ppe_not_worn:helmet")
                self.assertFalse(events[0]["metadata"]["alarm_eligible"])
                self.assertIsNone(worker.last_safety_error)
            finally:worker.stop();server.stop()

    def test_mqtt_retry_ack_timeout_capacity_and_stable_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            store=SqliteEventStore(Path(directory)/"events.db");processor(store).process(frame(),[person()])
            event=store.search()[0];calls=[]
            def publish(*args):
                calls.append(args)
                if len(calls)==1:raise OSError("disconnected")
                return True
            queue=RetryDispatcher(MqttContract("test/events",1,False),publish,capacity=1,maximum_attempts=2,
                                  retry_seconds=1,ttl_seconds=10,dedup_capacity=2)
            self.assertTrue(queue.enqueue(event,0));self.assertFalse(queue.enqueue(event,0))
            with self.assertRaises(BufferError):queue.enqueue(replace(event,event_id="second"),0)
            queue.drain(0);queue.drain(.5);self.assertEqual(len(calls),1)
            queue.drain(1);self.assertEqual(calls[0],calls[1]);self.assertEqual(len(queue.pending),0)
            self.assertFalse(queue.enqueue(event,2))
            self.assertEqual(json.loads(calls[0][1])["message_id"],event.event_id)
            queue.enqueue(replace(event,event_id="expires"),0);queue.drain(10)
            self.assertEqual(queue.failures["expires"],"expired")

    def test_mqtt_attempt_limit_relay_policy_and_contract_rejection(self):
        with self.assertRaises(ValueError):MqttContract("test/#",1,False)
        with self.assertRaises(ValueError):RelayContract("test","high","low","pulse",float("nan"))
        with tempfile.TemporaryDirectory() as directory:
            store=SqliteEventStore(Path(directory)/"events.db");processor(store).process(frame(),[person()])
            event=store.search()[0]
            queue=RetryDispatcher(MqttContract("test/events",0,False),lambda *a:False,capacity=1,
                maximum_attempts=1,retry_seconds=1,ttl_seconds=10,dedup_capacity=1)
            queue.enqueue(event,0);queue.drain(0)
            self.assertEqual(queue.failures[event.event_id],"attempts_exhausted")
            validated=replace(event,metadata={"alarm_eligible":True,"validation_status":"validated"})
            command=RelayContract("fixture","low","high","hold",1).command(validated)
            self.assertEqual(command["fail_safe_level"],"high")

    def test_legacy_feature_geometry_is_unknown_and_aspect_correct(self):
        points=[[.5,.5,.9] for _ in range(17)]
        for i in (5,6):points[i]=[.3,.3,.9]
        for i in (11,12):points[i]=[.5,.5,.9]
        for i in (15,16):points[i]=[.5,.9,.9]
        detection=replace(person(),metadata={"keypoints":points})
        features=extract_pose_features(replace(frame(),width=200),detection,keypoint_confidence=.6)
        self.assertAlmostEqual(features["torso_angle"],63.434948,places=4)
        self.assertEqual(features["leg_angle"],0)
        self.assertEqual(features["posture"],"Unknown")
        for i in (5,6):points[i][2]=.1
        self.assertNotIn("torso_angle",extract_pose_features(frame(),detection,keypoint_confidence=.6))

    def test_failure_cancels_ppe_persistence_without_resetting_other_camera(self):
        with tempfile.TemporaryDirectory() as directory:
            store=SqliteEventStore(Path(directory)/"events.db")
            service=processor(store,persistence=2)
            service.process(frame(),[person()]);service.process(frame(camera="b"),[person()])
            service.invalidate("a")
            service.process(frame(2),[person()]);service.process(frame(2,"b"),[person()])
            self.assertEqual([e.camera_id for e in store.search()],["b"])

    def test_status_contract_has_explicit_identity_timestamp_and_counters(self):
        payload=status_envelope("status-1","a",frame().captured_at,"backoff",
                                received_frames=10,dropped_frames=2,reconnects=1)
        self.assertEqual(payload["schema_version"],"1")
        self.assertEqual(payload["status"]["dropped_frames"],2)
        with self.assertRaises(ValueError):
            status_envelope("status-1","a",frame().captured_at,"streaming",
                            received_frames=-1,dropped_frames=0,reconnects=0)
