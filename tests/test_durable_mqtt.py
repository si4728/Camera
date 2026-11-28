import json
from pathlib import Path
import tempfile
import unittest

from edge_vision.durable_outbox import DurableOutbox,OutboxPolicy,DurableEventSink
from edge_vision.mqtt_adapter import MqttPublisher,MqttSettings,MqttProtocolError,DurableMqttDispatcher
from edge_vision.integration_contracts import MqttContract
from edge_vision.events import SqliteEventStore,EventStatus
from tests.test_safety_service import processor
from tests.test_safety_pipelines import frame,person


def policy(**changes):
    values=dict(pending_capacity=2,maximum_bytes=50000,maximum_attempts=3,retry_seconds=1,ttl_seconds=20,lease_seconds=2)
    return OutboxPolicy(**{**values,**changes})


class Wire:
    def __init__(self,responses):self.responses=bytearray(responses);self.sent=[];self.closed=False
    def settimeout(self,value):self.timeout=value
    def sendall(self,payload):
        if self.closed:raise ConnectionError()
        self.sent.append(payload)
    def recv(self,size):
        if not self.responses:raise TimeoutError("fixture timeout")
        # Fragment every response byte to verify framing.
        result=bytes(self.responses[:1]);del self.responses[:1];return result
    def close(self):self.closed=True


class DurableMqttTests(unittest.TestCase):
    def client(self,responses):
        wire=Wire(responses)
        client=MqttPublisher(wire,MqttSettings("offline-test",10,.1,65536))
        client.connect();return client,wire

    def test_restart_delivery_and_dedup_preserve_original_event(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);actual=SqliteEventStore(root/"target.db")
            class Offline:
                def get(self,i):raise KeyError(i)
                def add(self,e):raise OSError("simulated unavailable target")
            box=DurableOutbox(root/"retry.db",policy())
            sink=DurableEventSink(box,Offline(),lambda:0,drain_limit=2)
            service=processor(sink);service.process(frame(),[person()])
            self.assertEqual(box.counts(),{"pending":1});self.assertEqual(service.last_error,"OSError")
            reopened=DurableOutbox(root/"retry.db",policy())
            recovered=DurableEventSink(reopened,actual,lambda:1,drain_limit=2)
            self.assertEqual(recovered.flush(),1);self.assertEqual(len(actual.search()),1)
            event=actual.search()[0];recovered.add(event)
            self.assertEqual(len(actual.search()),1);self.assertEqual(reopened.counts(),{"sent":1})

    def test_claim_crash_lease_and_stale_ack(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"retry.db";box=DurableOutbox(path,policy())
            box.enqueue("id","test",b"body",0);old=box.claim(0)
            recovered=DurableOutbox(path,policy())
            self.assertIsNone(recovered.claim(1));new=recovered.claim(2)
            self.assertIsNotNone(new)
            self.assertFalse(box.finish("id",old["token"],acknowledged=True,now=2))
            self.assertTrue(recovered.finish("id",new["token"],acknowledged=True,now=2))
            self.assertFalse(recovered.enqueue("id","test",b"body",3))

    def test_capacity_bytes_ttl_attempts_and_conflicting_id(self):
        with tempfile.TemporaryDirectory() as directory:
            box=DurableOutbox(Path(directory)/"retry.db",policy(pending_capacity=1,maximum_bytes=4,maximum_attempts=1))
            box.enqueue("a","test",b"body",0)
            with self.assertRaises(BufferError):box.enqueue("b","test",b"b",0)
            with self.assertRaises(ValueError):box.enqueue("a","test",b"new",0)
            box.drain(lambda *a:False,0,limit=1)
            self.assertEqual(box.inspect("a")["state"],"failed")
            # Failed payload is preserved and still counts toward journal budget.
            with self.assertRaises(BufferError):box.enqueue("b","test",b"b",1)
            other=DurableOutbox(Path(directory)/"ttl.db",policy())
            other.enqueue("x","test",b"x",0);self.assertIsNone(other.claim(20))
            self.assertEqual(other.inspect("x")["error"],"expired")

    def test_invalid_settings_do_not_create_transport_or_journal(self):
        for changes in ({"retry_seconds":float("nan")},{"pending_capacity":1.5},{"maximum_bytes":0}):
            with self.assertRaises(ValueError):policy(**changes)
        for args in (("bad\0",10,.1,100),("a",-1,.1,100),("a",10,float("nan"),100),("a",10,.1,0)):
            with self.assertRaises(ValueError):MqttSettings(*args)

    def test_mqtt_connect_qos0_qos1_qos2_ping_and_shutdown_bytes(self):
        client,wire=self.client(b"\x20\x02\0\0\x40\x02\0\x01\x50\x02\0\x02\x70\x02\0\x02\xd0\0")
        self.assertIn(b"MQTT\x04\x02",wire.sent[0])
        self.assertTrue(client.publish("test/event",b"a",0,False))
        self.assertTrue(client.publish("test/event",b"b",1,False))
        self.assertTrue(client.publish("test/event",b"c",2,True))
        self.assertEqual(wire.sent[-1],b"\x62\x02\0\x02")
        client.ping();client.close()
        self.assertEqual(wire.sent[-1],b"\xe0\0");self.assertTrue(wire.closed)

    def test_timeout_refusal_bad_ack_and_malformed_packets_close_transport(self):
        for responses in (b"\x20\x02\0\x05",b"\x20\x80\x80\x80\x80"):
            wire=Wire(responses);client=MqttPublisher(wire,MqttSettings("test",10,.1,100))
            with self.assertRaises(MqttProtocolError):client.connect()
            self.assertTrue(wire.closed)
        for ack in (b"",b"\x40\x02\0\x02",b"\x40\x02\0"):
            client,wire=self.client(b"\x20\x02\0\0"+ack)
            with self.assertRaises((TimeoutError,MqttProtocolError)):client.publish("test",b"x",1,False)
            self.assertFalse(client.connected);self.assertTrue(wire.closed)

    def test_mqtt_durable_restart_replays_stable_message_id(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=SqliteEventStore(root/"events.db")
            processor(store).process(frame(),[person()]);event=store.search()[0]
            failed,wire=self.client(b"\x20\x02\0\0")
            box=DurableOutbox(root/"mqtt.db",policy())
            dispatcher=DurableMqttDispatcher(box,failed,MqttContract("test/events",1,False),lambda:0,drain_limit=1)
            self.assertTrue(dispatcher.enqueue(event));self.assertEqual(dispatcher.flush(),0)
            success,newwire=self.client(b"\x20\x02\0\0\x40\x02\0\x01")
            reopened=DurableOutbox(root/"mqtt.db",policy())
            resumed=DurableMqttDispatcher(reopened,success,MqttContract("test/events",1,False),lambda:1,drain_limit=1)
            self.assertEqual(resumed.flush(),1)
            self.assertEqual(wire.sent[1],newwire.sent[1])
            self.assertIn(event.event_id.encode(),newwire.sent[1])
            self.assertFalse(resumed.enqueue(event));success.close()

    def test_target_commit_then_termination_is_recovered_without_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);actual=SqliteEventStore(root/"events.db")
            class AfterCommit:
                def get(self,i):return actual.get(i)
                def add(self,e):actual.add(e);raise OSError("after commit")
            box=DurableOutbox(root/"retry.db",policy());sink=DurableEventSink(box,AfterCommit(),lambda:0,drain_limit=1)
            processor(sink).process(frame(),[person()])
            self.assertEqual(len(actual.search()),1)
            actual.update_status(actual.search()[0].event_id,EventStatus.ACKNOWLEDGED,"fixture")
            recovered=DurableEventSink(DurableOutbox(root/"retry.db",policy()),actual,lambda:1,drain_limit=1)
            self.assertEqual(recovered.flush(),1);self.assertEqual(len(actual.search()),1)
            self.assertEqual(actual.search()[0].status,EventStatus.ACKNOWLEDGED)

    def test_qos2_duplicate_pubrec_repeats_release_and_oversized_response_fails(self):
        client,wire=self.client(b"\x20\x02\0\0\x50\x02\0\x01\x50\x02\0\x01\x70\x02\0\x01")
        self.assertTrue(client.publish("test",b"x",2,False))
        self.assertEqual(wire.sent.count(b"\x62\x02\0\x01"),2);client.close()
        wire=Wire(b"\x20\x7f")
        client=MqttPublisher(wire,MqttSettings("test",10,.1,16))
        with self.assertRaises(MqttProtocolError):client.connect()
        self.assertTrue(wire.closed)

    def test_abrupt_child_process_exit_recovers_committed_inflight_message(self):
        import subprocess,sys
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"retry.db"
            code="""import os,sys
from pathlib import Path
from edge_vision.durable_outbox import DurableOutbox,OutboxPolicy
box=DurableOutbox(Path(sys.argv[1]),OutboxPolicy(2,50000,3,1,20,2))
box.enqueue('abrupt','fixture',b'payload',0)
box.claim(0)
os._exit(0)
"""
            subprocess.run([sys.executable,"-B","-c",code,str(path)],check=True,timeout=5,capture_output=True)
            box=DurableOutbox(path,policy())
            self.assertEqual(box.inspect("abrupt")["state"],"inflight")
            self.assertEqual(box.drain(lambda kind,payload:payload==b"payload",2,limit=1),1)

    def test_status_payload_uses_explicit_status_topic_and_survives_restart(self):
        from edge_vision.integration_contracts import status_envelope
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"mqtt.db"
            client,wire=self.client(b"\x20\x02\0\0\x40\x02\0\x01")
            dispatcher=DurableMqttDispatcher(DurableOutbox(path,policy()),client,
                    MqttContract("fixture/events",1,False),lambda:0,drain_limit=1)
            body=status_envelope("status-a-1","a",frame().captured_at,"backoff",received_frames=2,dropped_frames=1,reconnects=1)
            dispatcher.enqueue_message(body["message_id"],MqttContract("fixture/status",1,False),json.dumps(body).encode())
            recovered=DurableMqttDispatcher(DurableOutbox(path,policy()),client,
                    MqttContract("fixture/events",1,False),lambda:0,drain_limit=1)
            self.assertEqual(recovered.flush(),1);self.assertIn(b"fixture/status",wire.sent[1]);client.close()
