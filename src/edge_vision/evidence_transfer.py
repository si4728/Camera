"""Durable localhost-only evidence transport, separate from inference threads."""
import base64
import hashlib
import json
import sqlite3
import threading
import time
from contextlib import contextmanager,closing
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler


MAX_BODY = 24 * 1024 * 1024


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('evidence redirects forbidden')


class EvidenceUploadQueue:
    def __init__(self, path, *, port=8091, max_pending=1000):
        if type(port) is not int or not 1 <= port <= 65535:raise ValueError('invalid local port')
        if type(max_pending) is not int or max_pending < 1:raise ValueError('invalid queue capacity')
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        self.port=port;self.max_pending=max_pending
        self._last_status={'counts':{},'destination':f'127.0.0.1:{self.port}'}
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS uploads(
              id TEXT PRIMARY KEY,payload BLOB NOT NULL,sha TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending',
              attempts INTEGER NOT NULL DEFAULT 0,next_attempt REAL NOT NULL DEFAULT 0,error TEXT);
              CREATE TABLE IF NOT EXISTS scan_progress(source TEXT PRIMARY KEY,last_row INTEGER NOT NULL);''')

    @contextmanager
    def db(self):
        db=sqlite3.connect(self.path,timeout=5);db.row_factory=sqlite3.Row
        try:
            db.execute('PRAGMA journal_mode=WAL');db.execute('PRAGMA synchronous=FULL')
            with db:yield db
        finally:db.close()

    def enqueue(self, document):
        payload=canonical(document)
        if len(payload)>MAX_BODY:raise ValueError('evidence exceeds upload limit')
        sha=hashlib.sha256(payload).hexdigest()
        with self.db() as db:
            old=db.execute('SELECT sha FROM uploads WHERE id=?',(document['id'],)).fetchone()
            if old:
                if old['sha']!=sha:raise ValueError('evidence identity conflict')
                return False
            if db.execute("SELECT count(*) FROM uploads WHERE status='pending'").fetchone()[0]>=self.max_pending:
                raise RuntimeError('durable upload queue full; evidence scan paused')
            if db.execute("SELECT coalesce(sum(length(payload)),0) FROM uploads WHERE status='pending'").fetchone()[0]+len(payload)>256*1024*1024:
                raise RuntimeError('durable pending bytes limit reached; evidence scan paused')
            db.execute('INSERT INTO uploads(id,payload,sha) VALUES(?,?,?)',(document['id'],payload,sha))
        return True

    def send_one(self, now=None):
        now=time.time() if now is None else now
        with self.db() as db:
            row=db.execute("SELECT * FROM uploads WHERE status='pending' AND next_attempt<=? ORDER BY rowid LIMIT 1",(now,)).fetchone()
        if row is None:return False
        try:
            request=Request(f'http://127.0.0.1:{self.port}/api/evidence',data=row['payload'],
                headers={'Content-Type':'application/json','Idempotency-Key':row['id'],'X-Content-SHA256':row['sha']})
            with build_opener(ProxyHandler({}),NoRedirect()).open(request,timeout=5) as response:
                ack=json.loads(response.read(4096))
                if ack.get('id')!=row['id'] or ack.get('sha256')!=row['sha']:raise ValueError('invalid receiver acknowledgement')
            with self.db() as db:
                db.execute("UPDATE uploads SET status='sent',attempts=attempts+1,error=NULL WHERE id=?",(row['id'],))
        except Exception as exc:
            with self.db() as db:
                db.execute('UPDATE uploads SET attempts=attempts+1,next_attempt=?,error=? WHERE id=?',
                    (now+min(300,2**min(row['attempts']+1,8)),type(exc).__name__,row['id']))
        return True

    def status(self):
        try:
            with self.db() as db:
                counts={r['status']:r['n'] for r in db.execute('SELECT status,count(*) n FROM uploads GROUP BY status')}
                error=db.execute('SELECT error FROM uploads WHERE error IS NOT NULL ORDER BY rowid DESC LIMIT 1').fetchone()
                metrics=db.execute("SELECT coalesce(sum(attempts),0),coalesce(sum(CASE WHEN status='pending' THEN length(payload) ELSE 0 END),0) FROM uploads").fetchone()
        except (sqlite3.Error,OSError) as exc:
            return {**self._last_status,'status_error':type(exc).__name__,'status_stale':True}
        result={'counts':counts,'last_error':error['error'] if error else None,'destination':f'127.0.0.1:{self.port}',
            'attempts':metrics[0],'pending_bytes':metrics[1],'pending_capacity':self.max_pending,'pending_byte_capacity':256*1024*1024}
        self._last_status=result;return result

    def scan(self, source, root, limit=20):
        """Snapshot committed event and Unknown records; cursor advances only after durable enqueue."""
        source=Path(source).resolve();root=Path(root).resolve()
        if not source.exists():return 0
        with self.db() as db:
            cursor=db.execute('SELECT last_row FROM scan_progress WHERE source=?',(str(source),)).fetchone()
        last=cursor[0] if cursor else 0
        with closing(sqlite3.connect(f'{source.as_uri()}?mode=ro',uri=True)) as db:
            db.row_factory=sqlite3.Row
            rows=db.execute('SELECT rowid AS source_row,* FROM detection_records WHERE rowid>? ORDER BY rowid LIMIT ?', (last,limit)).fetchall()
        for row in rows:
            record=dict(row);metadata=json.loads(record.pop('metadata_json'))
            record.pop('source_row');record['metadata']=metadata
            if record['event_id'] or metadata.get('training_candidate'):
                assets=metadata.get('frame_assets') or {};files={}
                for role in ('raw','annotated','prediction'):
                    relative=assets.get(role+'_path')
                    if not relative:continue
                    path=(root/relative).resolve()
                    if root not in path.parents:raise ValueError('asset escapes evidence root')
                    payload=path.read_bytes()
                    if len(payload)>MAX_BODY//2:raise ValueError('oversized evidence asset')
                    sha=hashlib.sha256(payload).hexdigest()
                    if assets.get(role+'_sha256') and assets[role+'_sha256']!=sha:raise ValueError('source evidence hash mismatch')
                    files[role]={'name':path.name,'sha256':sha,'data':base64.b64encode(payload).decode('ascii')}
                self.enqueue({'schema':'event-training-evidence-v1','id':record['detection_id'],
                    'record':record,'files':files,'ground_truth':None})
            with self.db() as db:
                db.execute('INSERT OR REPLACE INTO scan_progress VALUES(?,?)',(str(source),row['source_row']))
        return len(rows)


class EvidenceTransferWorker:
    def __init__(self, queue, source, root, interval=1):
        self.queue=queue;self.source=source;self.root=root;self.interval=interval
        self.stop_event=threading.Event();self.last_error=None
        self.thread=threading.Thread(target=self.run,name='localhost-evidence-transfer',daemon=True)

    def start(self):self.thread.start()
    def run(self):
        while not self.stop_event.is_set():
            try:
                self.queue.scan(self.source,self.root);self.last_error=None
            except Exception as exc:self.last_error=type(exc).__name__
            try:self.queue.send_one()
            except Exception as exc:self.last_error=type(exc).__name__
            self.stop_event.wait(self.interval)
    def close(self):
        self.stop_event.set()
        if self.thread.is_alive():self.thread.join(timeout=7)
    def status(self):return {**self.queue.status(),'scan_error':self.last_error,'worker_alive':self.thread.is_alive()}


def configured_worker(project_root,store):
    path=Path(project_root)/'config'/'evidence_pipeline.json'
    if not path.exists():return None
    config=json.loads(path.read_text(encoding='utf-8'))
    if not config.get('enabled',False):return None
    settings=store.load_detection_storage();base=store.path.resolve().parent
    worker=EvidenceTransferWorker(EvidenceUploadQueue(Path(project_root)/config['queue_database'],
        port=config.get('receiver_port',8091),max_pending=config.get('max_pending',1000)),
        base/settings.record_database,base/settings.image_directory)
    return worker
