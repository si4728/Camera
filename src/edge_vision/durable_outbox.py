"""Separate opt-in SQLite retry journal. No deletion or operating retention changes."""
from dataclasses import asdict, dataclass
from contextlib import contextmanager
from datetime import datetime
import json
import math
from pathlib import Path
import sqlite3
import threading
import uuid

from .events import Event, EventStatus


@dataclass(frozen=True)
class OutboxPolicy:
    pending_capacity: int
    maximum_bytes: int
    maximum_attempts: int
    retry_seconds: float
    ttl_seconds: float
    lease_seconds: float

    def __post_init__(self):
        if any(type(v) is not int or v<1 for v in
               (self.pending_capacity,self.maximum_bytes,self.maximum_attempts)):
            raise ValueError("explicit positive integer outbox budgets required")
        if any(not math.isfinite(v) or v<=0 for v in
               (self.retry_seconds,self.ttl_seconds,self.lease_seconds)):
            raise ValueError("explicit finite positive outbox durations required")


class DurableOutbox:
    def __init__(self,path: Path,policy: OutboxPolicy):
        self.path,self.policy=Path(path),policy
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self._lock=threading.RLock()
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS outbox_meta(version INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS retry_messages(
                  id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload BLOB NOT NULL,
                  created REAL NOT NULL, expires REAL NOT NULL, next_attempt REAL NOT NULL,
                  attempts INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'pending',
                  token TEXT, lease_until REAL, error TEXT);
            """)
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT version FROM outbox_meta").fetchone()
            if row is None:db.execute("INSERT INTO outbox_meta VALUES(1)")
            elif row[0]!=1:raise ValueError("unsupported retry journal schema")

    @contextmanager
    def _connect(self):
        db=sqlite3.connect(self.path,timeout=5)
        try:
            db.row_factory=sqlite3.Row
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _time(now):
        if not math.isfinite(now) or now<0:
            raise ValueError("persistent retry time must be finite Unix seconds")

    def enqueue(self,identifier,kind,payload,now):
        self._time(now)
        if not identifier or not kind or not isinstance(payload,bytes):
            raise ValueError("message identity, kind and bytes payload required")
        with self._lock, self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing=db.execute("SELECT kind,payload FROM retry_messages WHERE id=?",(identifier,)).fetchone()
            if existing:
                if existing["kind"]!=kind or existing["payload"]!=payload:
                    raise ValueError("message ID reused with different content")
                return False
            count=db.execute("SELECT count(*) FROM retry_messages WHERE state IN ('pending','inflight')").fetchone()[0]
            size=db.execute("SELECT coalesce(sum(length(payload)),0) FROM retry_messages").fetchone()[0]
            if count>=self.policy.pending_capacity or size+len(payload)>self.policy.maximum_bytes:
                raise BufferError("retry journal budget exhausted; existing records preserved")
            db.execute("INSERT INTO retry_messages(id,kind,payload,created,expires,next_attempt) VALUES(?,?,?,?,?,?)",
                       (identifier,kind,payload,now,now+self.policy.ttl_seconds,now))
            return True

    def claim(self,now):
        self._time(now)
        with self._lock,self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE retry_messages SET state='pending',token=NULL,lease_until=NULL WHERE state='inflight' AND lease_until<=?",(now,))
            db.execute("UPDATE retry_messages SET state='failed',error='expired' WHERE state='pending' AND expires<=?",(now,))
            db.execute("UPDATE retry_messages SET state='failed',error='attempts_exhausted' WHERE state='pending' AND attempts>=?",(self.policy.maximum_attempts,))
            row=db.execute("SELECT * FROM retry_messages WHERE state='pending' AND next_attempt<=? ORDER BY created,id LIMIT 1",(now,)).fetchone()
            if row is None:return None
            token=uuid.uuid4().hex
            db.execute("UPDATE retry_messages SET state='inflight',token=?,lease_until=?,attempts=attempts+1 WHERE id=?",
                       (token,now+self.policy.lease_seconds,row["id"]))
            return {**dict(row),"token":token,"attempts":row["attempts"]+1}

    def finish(self,identifier,token,*,acknowledged,now,error=None):
        self._time(now)
        with self._lock,self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT attempts FROM retry_messages WHERE id=? AND state='inflight' AND token=?",(identifier,token)).fetchone()
            if row is None:return False  # stale acknowledgements cannot finish a reclaimed lease
            state="sent" if acknowledged else ("failed" if row[0]>=self.policy.maximum_attempts else "pending")
            db.execute("UPDATE retry_messages SET state=?,next_attempt=?,token=NULL,lease_until=NULL,error=? WHERE id=?",
                       (state,now+self.policy.retry_seconds,None if acknowledged else (error or "not_acknowledged"),identifier))
            return True

    def inspect(self,identifier):
        with self._connect() as db:
            row=db.execute("SELECT * FROM retry_messages WHERE id=?",(identifier,)).fetchone()
            if row is None:raise KeyError(identifier)
            return dict(row)

    def counts(self):
        with self._connect() as db:
            return {row[0]:row[1] for row in db.execute("SELECT state,count(*) FROM retry_messages GROUP BY state")}

    def pending_error(self):
        with self._connect() as db:
            row=db.execute("SELECT error FROM retry_messages WHERE state!='sent' ORDER BY created LIMIT 1").fetchone()
            return (row[0] or "PendingDelivery") if row else None

    def drain(self,deliver,now,*,limit):
        if type(limit) is not int or limit<1:raise ValueError("positive drain limit required")
        completed=0
        for _ in range(limit):
            item=self.claim(now)
            if item is None:break
            error=None
            try:acknowledged=deliver(item["kind"],item["payload"]) is True
            except Exception as exc:acknowledged=False;error=type(exc).__name__
            if self.finish(item["id"],item["token"],acknowledged=acknowledged,now=now,error=error) and acknowledged:
                completed+=1
        return completed


def encode_event(event):
    body=asdict(event);body["occurred_at"]=event.occurred_at.isoformat();body["status"]=event.status.value
    return json.dumps(body,ensure_ascii=False,sort_keys=True,allow_nan=False).encode("utf-8")


def decode_event(payload):
    body=json.loads(payload);body["occurred_at"]=datetime.fromisoformat(body["occurred_at"])
    body["status"]=EventStatus(body["status"])
    return Event(**body)


class DurableEventSink:
    """add() acknowledges durable staging; target DB delivery can be retried after restart."""
    def __init__(self,outbox,target_store,clock,*,drain_limit):
        if type(drain_limit) is not int or drain_limit<1:raise ValueError("positive drain limit required")
        self.outbox,self.target,self.clock=outbox,target_store,clock
        self.drain_limit=drain_limit

    def add(self,event):
        self.outbox.enqueue(event.event_id,"event",encode_event(event),self.clock())
        self.flush()

    def get(self,identifier):
        return self.target.get(identifier)

    @property
    def last_error(self):
        return self.outbox.pending_error()

    def flush(self):
        def deliver(kind,payload):
            if kind!="event":raise ValueError("event sink requires a dedicated event journal")
            event=decode_event(payload)
            try:existing=self.target.get(event.event_id)
            except KeyError:existing=None
            if existing is None:
                try:self.target.add(event)
                except sqlite3.IntegrityError:
                    existing=self.target.get(event.event_id)
                else:return True
            # Status may have changed since delivery. Never overwrite it.
            if replace_status(existing)!=replace_status(event):
                raise ValueError("target event ID content conflict")
            return True
        return self.outbox.drain(deliver,self.clock(),limit=self.drain_limit)


def replace_status(event):
    from dataclasses import replace
    return replace(event,status=EventStatus.NEW)
