"""Synchronous MQTT 3.1.1 publisher over an explicitly supplied connected transport.

No socket factory, credentials, TLS policy or operating endpoint is selected here.
The owner supplies a socket-compatible transport; tests use in-memory packet fixtures.
"""
from dataclasses import dataclass
import math
import struct
import threading
import time

from .integration_contracts import MqttContract


class MqttProtocolError(RuntimeError):
    pass


def mqtt_string(value):
    if not isinstance(value,str) or not value or any(ord(c)==0 or 0xD800<=ord(c)<=0xDFFF
            or 0xFDD0<=ord(c)<=0xFDEF or ord(c)&0xFFFF in (0xFFFE,0xFFFF) for c in value):
        raise ValueError("invalid MQTT UTF-8 string")
    encoded=value.encode("utf-8")
    if len(encoded)>65535:raise ValueError("MQTT string exceeds 65535 bytes")
    return struct.pack("!H",len(encoded))+encoded


def packet(header,body):
    size=len(body)
    if size>268435455:raise ValueError("MQTT packet too large")
    length=bytearray()
    while True:
        digit=size%128;size//=128
        length.append(digit | (128 if size else 0))
        if not size:break
    return bytes([header])+length+body


@dataclass(frozen=True)
class MqttSettings:
    client_id: str
    keepalive_seconds: int
    timeout_seconds: float
    maximum_packet_bytes: int

    def __post_init__(self):
        mqtt_string(self.client_id)
        if type(self.keepalive_seconds) is not int or not 0<=self.keepalive_seconds<=65535:
            raise ValueError("explicit MQTT keepalive required")
        if not math.isfinite(self.timeout_seconds) or self.timeout_seconds<=0:
            raise ValueError("explicit finite MQTT timeout required")
        if type(self.maximum_packet_bytes) is not int or not 16<=self.maximum_packet_bytes<=268435455:
            raise ValueError("explicit MQTT packet budget required")


class MqttPublisher:
    """Single in-flight publish, clean session; QoS 0/1/2 wire handshakes.

    Retry/restart deduplication belongs to the durable message ID and consumer.
    QoS 0 returns local send completion, not broker acknowledgement. Persistent MQTT
    sessions, auth, subscriptions and automatic keepalive threads are outside this adapter.
    """
    def __init__(self,transport,settings: MqttSettings):
        self.transport,self.settings=transport,settings
        self.connected=False;self._identifier=0;self._lock=threading.RLock()
        self._deadline=None
        self.transport.settimeout(settings.timeout_seconds)

    def _send(self,header,body=b""):
        if len(body)>self.settings.maximum_packet_bytes:
            raise ValueError("MQTT packet budget exceeded")
        self._remaining_timeout()
        self.transport.sendall(packet(header,body))

    def _remaining_timeout(self):
        remaining=self.settings.timeout_seconds if self._deadline is None else self._deadline-time.monotonic()
        if remaining<=0:raise TimeoutError("MQTT operation deadline exceeded")
        self.transport.settimeout(remaining)

    def _exact(self,size):
        result=bytearray()
        while len(result)<size:
            self._remaining_timeout()
            part=self.transport.recv(size-len(result))
            if not part:raise ConnectionError("MQTT transport closed")
            result.extend(part)
        return bytes(result)

    def _receive(self):
        header=self._exact(1)[0];size=0;multiplier=1
        for _ in range(4):
            digit=self._exact(1)[0];size+=(digit&127)*multiplier
            if not digit&128:
                if size>self.settings.maximum_packet_bytes:raise MqttProtocolError("MQTT packet budget exceeded")
                return header,self._exact(size)
            multiplier*=128
        raise MqttProtocolError("malformed MQTT remaining length")

    def _expect(self,header,identifier=None):
        received,body=self._receive()
        if received!=header:raise MqttProtocolError("unexpected MQTT response")
        if identifier is not None and body!=struct.pack("!H",identifier):
            raise MqttProtocolError("MQTT packet identifier mismatch")
        return body

    def connect(self):
        with self._lock:
            if self.connected:raise RuntimeError("MQTT client already connected")
            try:
                self._deadline=time.monotonic()+self.settings.timeout_seconds
                self._send(0x10,b"\0\x04MQTT\x04\x02"+struct.pack("!H",self.settings.keepalive_seconds)+mqtt_string(self.settings.client_id))
                if self._expect(0x20)!=b"\0\0":raise MqttProtocolError("MQTT connection refused or invalid CONNACK")
                self.connected=True
            except Exception:
                self.close(graceful=False);raise

    def publish(self,topic,payload,qos,retained):
        with self._lock:
            MqttContract(topic,qos,retained)
            if type(qos) is not int or not isinstance(payload,bytes):raise ValueError("invalid MQTT publish types")
            if not self.connected:raise RuntimeError("MQTT client is not connected")
            try:
                self._deadline=time.monotonic()+self.settings.timeout_seconds
                body=mqtt_string(topic)
                if qos:
                    self._identifier=self._identifier%65535+1
                    body+=struct.pack("!H",self._identifier)
                self._send(0x30|(qos<<1)|int(retained),body+payload)
                if qos==1:self._expect(0x40,self._identifier)
                elif qos==2:
                    self._expect(0x50,self._identifier)
                    self._send(0x62,struct.pack("!H",self._identifier))
                    while True:
                        header,body=self._receive()
                        if body!=struct.pack("!H",self._identifier):raise MqttProtocolError("MQTT packet identifier mismatch")
                        if header==0x70:break
                        if header!=0x50:raise MqttProtocolError("unexpected MQTT QoS2 response")
                        self._send(0x62,body)  # duplicate PUBREC repeats PUBREL
                return True
            except Exception:
                self.close(graceful=False);raise

    def ping(self):
        with self._lock:
            if not self.connected:raise RuntimeError("MQTT client is not connected")
            try:
                self._deadline=time.monotonic()+self.settings.timeout_seconds
                self._send(0xC0)
                if self._expect(0xD0)!=b"":raise MqttProtocolError("invalid PINGRESP")
            except Exception:
                self.close(graceful=False);raise

    def close(self,*,graceful=True):
        with self._lock:
            try:
                self._deadline=time.monotonic()+self.settings.timeout_seconds
                if graceful and self.connected:self._send(0xE0)
            finally:
                self.connected=False
                self.transport.close()


class DurableMqttDispatcher:
    def __init__(self,outbox,publisher,contract,clock,*,drain_limit):
        if type(drain_limit) is not int or drain_limit<1:raise ValueError("positive MQTT drain limit required")
        if outbox.policy.lease_seconds<=publisher.settings.timeout_seconds:
            raise ValueError("outbox lease must exceed MQTT operation timeout")
        self.outbox,self.publisher,self.contract,self.clock=outbox,publisher,contract,clock
        self.drain_limit=drain_limit

    def enqueue(self,event):
        return self.enqueue_message(event.event_id,self.contract,self.contract.encode(event))

    def enqueue_message(self,message_id,contract,payload):
        import json
        if not isinstance(payload,bytes):raise ValueError("durable MQTT payload must be UTF-8 bytes")
        body=json.dumps({"topic":contract.event_topic,"qos":contract.qos,
                         "retained":contract.retained,"payload":payload.decode("utf-8")},
                        sort_keys=True,ensure_ascii=False).encode("utf-8")
        return self.outbox.enqueue(message_id,"mqtt",body,self.clock())

    def flush(self):
        import json
        def deliver(kind,payload):
            if kind!="mqtt":raise ValueError("MQTT dispatcher requires dedicated MQTT journal")
            body=json.loads(payload)
            return self.publisher.publish(body["topic"],body["payload"].encode("utf-8"),body["qos"],body["retained"])
        return self.outbox.drain(deliver,self.clock(),limit=self.drain_limit)
