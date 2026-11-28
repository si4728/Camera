"""Transport-independent contracts. No network client or device driver is constructed."""
from collections import OrderedDict
from dataclasses import dataclass
import json
import math


def status_envelope(message_id, camera_id, observed_at, state, *, received_frames, dropped_frames, reconnects):
    if not message_id or not camera_id or observed_at.tzinfo is None:
        raise ValueError("status identity and timezone-aware observation required")
    if state not in {"stopped","connecting","streaming","backoff","disabled"}:
        raise ValueError("unsupported worker status")
    values=(received_frames,dropped_frames,reconnects)
    if any(type(v) is not int or v<0 for v in values):
        raise ValueError("status counters must be nonnegative integers")
    return {"schema_version":"1","message_id":message_id,"kind":"status",
            "status":{"camera_id":camera_id,"observed_at":observed_at.isoformat(),"state":state,
                      "received_frames":received_frames,"dropped_frames":dropped_frames,"reconnects":reconnects}}


def event_envelope(event):
    return {"schema_version":"1", "message_id":event.event_id,"kind":"event",
            "event":{"event_id":event.event_id,"camera_id":event.camera_id,"roi_id":event.roi_id,
                     "rule_id":event.rule_id,"event_type":event.event_type,
                     "occurred_at":event.occurred_at.isoformat(),"confidence":event.confidence,
                     "track_id":event.track_id,"status":event.status.value,"metadata":event.metadata}}


@dataclass(frozen=True)
class MqttContract:
    event_topic: str
    qos: int
    retained: bool

    def __post_init__(self):
        if not self.event_topic or any(c in self.event_topic for c in ("#","+","\0")):
            raise ValueError("explicit MQTT publish topic required")
        if self.qos not in (0,1,2) or not isinstance(self.retained,bool):
            raise ValueError("explicit valid MQTT QoS/retained policy required")

    def encode(self,event):
        return json.dumps(event_envelope(event),ensure_ascii=False,sort_keys=True,allow_nan=False).encode("utf-8")


class RetryDispatcher:
    """Bounded in-memory queue. publish(topic,payload,qos,retained) returns acknowledgement.

    Stable message IDs permit receiver deduplication. An ambiguous acknowledgement can
    duplicate MQTT delivery; this does not provide durable spool or exactly-once semantics.
    """
    def __init__(self, contract, publish, *, capacity, maximum_attempts, retry_seconds,
                 ttl_seconds, dedup_capacity):
        if min(capacity,maximum_attempts,dedup_capacity) < 1:
            raise ValueError("positive queue/attempt/dedup capacities required")
        if any(not math.isfinite(v) or v <= 0 for v in (retry_seconds,ttl_seconds)):
            raise ValueError("explicit finite retry and TTL required")
        self.contract,self.publish=contract,publish
        self.capacity,self.maximum_attempts=capacity,maximum_attempts
        self.retry_seconds,self.ttl_seconds=retry_seconds,ttl_seconds
        self.dedup_capacity=dedup_capacity
        self.pending=OrderedDict();self.delivered=OrderedDict();self.failures={}

    def enqueue(self,event,now):
        if event.event_id in self.pending or event.event_id in self.delivered:
            return False
        if len(self.pending)>=self.capacity:
            raise BufferError("delivery queue capacity exhausted")
        self.pending[event.event_id]=[self.contract.encode(event),now,now,0]
        return True

    def drain(self,now):
        for identifier, item in list(self.pending.items()):
            payload,created,next_attempt,attempts=item
            if now-created>=self.ttl_seconds:
                self.failures[identifier]="expired";del self.pending[identifier];continue
            if now<next_attempt:
                continue
            attempts+=1
            try:
                acknowledged=self.publish(self.contract.event_topic,payload,self.contract.qos,self.contract.retained)
            except Exception:
                acknowledged=False
            if acknowledged:
                del self.pending[identifier];self.delivered[identifier]=None
                while len(self.delivered)>self.dedup_capacity:
                    self.delivered.popitem(last=False)
            elif attempts>=self.maximum_attempts:
                self.failures[identifier]="attempts_exhausted";del self.pending[identifier]
            else:
                self.pending[identifier]=[payload,created,now+self.retry_seconds,attempts]
        # Diagnostics remain bounded too; event database remains the source of truth.
        while len(self.failures)>self.dedup_capacity:
            del self.failures[next(iter(self.failures))]


@dataclass(frozen=True)
class RelayContract:
    channel: str
    active_level: str
    fail_safe_level: str
    mode: str
    duration_seconds: float

    def __post_init__(self):
        if not self.channel or self.active_level not in {"high","low"} or self.fail_safe_level not in {"high","low"}:
            raise ValueError("explicit channel/polarity/fail-safe required")
        if self.mode not in {"pulse","hold"} or not math.isfinite(self.duration_seconds) or self.duration_seconds<=0:
            raise ValueError("explicit bounded pulse/hold duration required")

    def command(self,event):
        if event.metadata.get("alarm_eligible") is not True or event.metadata.get("validation_status") != "validated":
            raise ValueError("unvalidated events cannot produce relay commands")
        return {"command_id":event.event_id,"channel":self.channel,"active_level":self.active_level,
                "fail_safe_level":self.fail_safe_level,"mode":self.mode,"duration_seconds":self.duration_seconds}
