"""Independent loopback evidence receiver, human review and reproducible dataset jobs."""
import argparse
import base64
import hashlib
import html
import json
import math
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import uuid
from datetime import datetime,timezone
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from contextlib import contextmanager

import cv2
import numpy as np
from .evidence_transfer import MAX_BODY,canonical


def utcnow():return datetime.now(timezone.utc).isoformat()


class ReceivingStore:
    def __init__(self,root):
        self.root=Path(root).resolve();self.root.mkdir(parents=True,exist_ok=True)
        self.database=self.root/'receiver.db';self.job_lock=threading.Lock()
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS evidence(id TEXT PRIMARY KEY,sha TEXT NOT NULL,
                document BLOB NOT NULL,received TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS reviews(revision INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT NOT NULL,
                document TEXT NOT NULL,created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS split_groups(group_id TEXT PRIMARY KEY,split TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS split_assets(sha TEXT PRIMARY KEY,group_id TEXT NOT NULL,split TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,status TEXT NOT NULL,document TEXT NOT NULL);''')
            db.execute("UPDATE jobs SET status='interrupted' WHERE status='running'")

    @contextmanager
    def db(self):
        db=sqlite3.connect(self.database,timeout=10);db.row_factory=sqlite3.Row
        try:
            db.execute('PRAGMA journal_mode=WAL');db.execute('PRAGMA synchronous=FULL')
            with db:yield db
        finally:db.close()

    def receive(self,payload,key,sha):
        if len(payload)>MAX_BODY or hashlib.sha256(payload).hexdigest()!=sha:raise ValueError('payload hash/size mismatch')
        document=json.loads(payload)
        if document.get('schema')!='event-training-evidence-v1' or document.get('id')!=key:raise ValueError('invalid evidence identity/schema')
        if not isinstance(key,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',key):raise ValueError('invalid identity')
        if document.get('ground_truth') is not None:raise ValueError('predictions cannot supply ground truth')
        record=document['record'];metadata=record['metadata']
        if record['detection_id']!=key or not record['camera_id'] or not metadata.get('frame_id'):raise ValueError('missing camera/frame linkage')
        files=document.get('files',{})
        if set(files)-{'raw','annotated','prediction'}:raise ValueError('invalid asset roles')
        if not files:raise ValueError('evidence has no assets')
        for role,asset in files.items():
            decoded=base64.b64decode(asset['data'],validate=True)
            if hashlib.sha256(decoded).hexdigest()!=asset['sha256']:raise ValueError('asset hash mismatch')
            if role=='prediction':
                prediction=json.loads(decoded)
                if prediction.get('frame_id')!=metadata['frame_id']:raise ValueError('prediction frame mismatch')
            elif cv2.imdecode(np.frombuffer(decoded,np.uint8),cv2.IMREAD_COLOR) is None:raise ValueError('invalid image')
        with self.db() as db:
            old=db.execute('SELECT sha FROM evidence WHERE id=?',(key,)).fetchone()
            if old and old['sha']!=sha:raise ValueError('idempotency conflict')
            db.execute('INSERT OR IGNORE INTO evidence VALUES(?,?,?,?)',(key,sha,payload,utcnow()))
        return {'id':key,'sha256':sha,'duplicate':bool(old)}

    def get(self,key):
        with self.db() as db:
            row=db.execute('SELECT * FROM evidence WHERE id=?',(key,)).fetchone()
            review=db.execute('SELECT revision,document FROM reviews WHERE id=? ORDER BY revision DESC LIMIT 1',(key,)).fetchone()
        if row is None:raise KeyError(key)
        return {'id':key,'original':json.loads(row['document']),'sha256':row['sha'],
            'review':json.loads(review['document']) if review else None,'revision':review['revision'] if review else None}

    def list(self):
        with self.db() as db:
            ids=[r[0] for r in db.execute('SELECT id FROM evidence ORDER BY received DESC LIMIT 200')]
        results=[]
        for key in ids:
            result=self.get(key)
            for asset in result['original']['files'].values():asset.pop('data',None)
            results.append(result)
        return results

    def review(self,key,document):
        evidence=self.get(key)
        if document.get('status') not in {'approved','rejected'}:raise ValueError('approve or reject required')
        if not isinstance(document.get('reviewer'),str) or not document['reviewer'].strip():raise ValueError('reviewer required')
        if not isinstance(document.get('group_id'),str) or not document['group_id'].strip():raise ValueError('independent capture group required')
        # Whole-image completeness is explicit; empty boxes are reviewed negatives.
        if document['status']=='approved' and document.get('labels_complete') is not True:raise ValueError('complete image annotation required')
        boxes=document.get('boxes',[])
        if not isinstance(boxes,list) or len(boxes)>500:raise ValueError('invalid boxes')
        for box in boxes:
            if not isinstance(box.get('class'),str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}',box['class']) or box['class'].lower()=='unknown':raise ValueError('explicit reviewed class required')
            xy=box.get('xyxy')
            if not isinstance(xy,list) or len(xy)!=4 or any(type(x) not in (int,float) or not math.isfinite(x) or not 0<=x<=1 for x in xy) or xy[2]<=xy[0] or xy[3]<=xy[1]:raise ValueError('normalized xyxy required')
        if document['status']=='approved' and 'raw' not in evidence['original']['files']:raise ValueError('raw image required for training approval')
        # Preserve each correction separately, including original predictions.
        with self.db() as db:
            db.execute('INSERT INTO reviews(id,document,created) VALUES(?,?,?)',(key,canonical(document).decode(),utcnow()))
        return self.get(key)

    def prepare(self):
        with self.db() as db:
            ids=[r[0] for r in db.execute('SELECT id FROM evidence ORDER BY id')]
        approved=[]
        for key in ids:
            record=self.get(key)
            if record['review'] and record['review']['status']=='approved':
                # Keep only review/link/hash metadata between passes, never an
                # entire collection of decoded/base64 images in memory.
                for asset in record['original']['files'].values():asset.pop('data',None)
                approved.append(record)
        groups=sorted({r['review']['group_id'] for r in approved},key=lambda g:hashlib.sha256(g.encode()).hexdigest())
        if len(groups)<3:raise ValueError('at least three independent reviewed groups required for train/val/test')
        classes=sorted({b['class'] for r in approved for b in r['review']['boxes']})
        if not classes:raise ValueError('at least one reviewed object class required')
        # Exact duplicate raw evidence may never cross independent groups/splits.
        seen={}
        for r in approved:
            sha=r['original']['files']['raw']['sha256'];group=r['review']['group_id']
            if sha in seen and seen[sha]!=group:raise ValueError('duplicate raw image spans groups; merge groups before preparing')
            seen[sha]=group
        # Once assigned, a reviewed capture group cannot move between splits
        # on later preparations when new evidence arrives.
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            persisted={row['group_id']:row['split'] for row in db.execute('SELECT * FROM split_groups')}
            missing=[split for split in ('test','val','train') if split not in persisted.values()]
            for group in groups:
                if group not in persisted:
                    split=missing.pop(0) if missing else 'train'
                    db.execute('INSERT INTO split_groups VALUES(?,?)',(group,split));persisted[group]=split
            assignments={g:persisted[g] for g in groups}
            if set(assignments.values())!={'train','val','test'}:
                raise ValueError('approved evidence must include the persistent train/val/test groups; held-out groups cannot move')
            for record in approved:
                sha=record['original']['files']['raw']['sha256'];group=record['review']['group_id']
                prior=db.execute('SELECT group_id,split FROM split_assets WHERE sha=?',(sha,)).fetchone()
                if prior and (prior['group_id']!=group or prior['split']!=assignments[group]):
                    raise ValueError('previously prepared raw evidence cannot move groups or held-out splits')
                db.execute('INSERT OR IGNORE INTO split_assets VALUES(?,?,?)',(sha,group,assignments[group]))
        name=uuid.uuid4().hex;target=self.root/'datasets'/name;target.mkdir(parents=True)
        manifest={'schema':'reviewed-detection-dataset-v1','created':utcnow(),'seed':42,
            'classes':classes,'groups':assignments,'samples':[],'automatic_deployment':False}
        try:
            for split in ('train','val','test'):
                (target/'images'/split).mkdir(parents=True);(target/'labels'/split).mkdir(parents=True)
            for r in approved:
                review=r['review'];split=assignments[review['group_id']];asset=r['original']['files']['raw']
                raw=self.get(r['id'])['original']['files']['raw']['data']
                image=cv2.imdecode(np.frombuffer(base64.b64decode(raw),np.uint8),cv2.IMREAD_COLOR)
                if image is None:raise ValueError('raw image decode failed')
                image_path=target/'images'/split/(r['id']+'.png')
                if not cv2.imwrite(str(image_path),image):raise RuntimeError('dataset image write failed')
                labels=[]
                for box in review['boxes']:
                    x1,y1,x2,y2=box['xyxy'];labels.append(f"{classes.index(box['class'])} {(x1+x2)/2:.9f} {(y1+y2)/2:.9f} {x2-x1:.9f} {y2-y1:.9f}")
                label_path=target/'labels'/split/(r['id']+'.txt');label_path.write_text('\n'.join(labels)+'\n' if labels else '',encoding='utf-8')
                manifest['samples'].append({'id':r['id'],'revision':r['revision'],'group':review['group_id'],'split':split,
                    'original_sha256':r['sha256'],'raw_sha256':asset['sha256'],
                    'image_sha256':hashlib.sha256(image_path.read_bytes()).hexdigest(),
                    'label_sha256':hashlib.sha256(label_path.read_bytes()).hexdigest(),'review':review})
            # JSON is a valid YAML subset, accepted by the existing Ultralytics loader.
            (target/'dataset.yaml').write_text(json.dumps({'path':str(target),'train':'images/train','val':'images/val','test':'images/test',
                'names':dict(enumerate(classes))},indent=2),encoding='utf-8')
            (target/'manifest.json').write_bytes(canonical(manifest))
            return {'dataset_id':name,'path':str(target),'samples':len(approved),'groups':assignments,'classes':classes}
        except Exception:
            (target/'FAILED.txt').write_text('Dataset preparation incomplete; do not train.',encoding='utf-8');raise

    def train(self,dataset_id,project_root):
        if not re.fullmatch('[a-f0-9]{32}',dataset_id):raise ValueError('invalid dataset id')
        dataset=self.root/'datasets'/dataset_id
        if not (dataset/'manifest.json').is_file() or (dataset/'FAILED.txt').exists():raise ValueError('complete prepared dataset required')
        project=Path(project_root).resolve();python=project/'training'/'cpu'/'.venv-cpu'/'Scripts'/'python.exe'
        if not python.is_file():raise ValueError('existing training environment unavailable')
        if not (project/'yolo11n.pt').is_file():raise ValueError('local pretrained model required')
        if not self.job_lock.acquire(blocking=False):raise ValueError('training job already running')
        try:
            job_id=uuid.uuid4().hex;job_dir=self.root/'jobs'/job_id;job_dir.mkdir(parents=True)
            command=[str(python),'-B',str(project/'scripts'/'train_reviewed_evidence.py'),'--dataset',str(dataset),
                '--model',str(project/'yolo11n.pt'),'--output',str(job_dir)]
            document={'id':job_id,'command':command,'created':utcnow(),'dataset_id':dataset_id,'automatic_deployment':False}
            with self.db() as db:db.execute('INSERT INTO jobs VALUES(?,?,?)',(job_id,'running',json.dumps(document)))
        except Exception:
            self.job_lock.release();raise
        def run():
            status='failed'
            try:
                with (job_dir/'stdout.log').open('w',encoding='utf-8') as log:
                    result=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,cwd=project,check=False)
                document['exit_code']=result.returncode;status='completed' if result.returncode==0 else 'failed'
            except Exception as exc:document['error']=type(exc).__name__
            finally:
                document['finished']=utcnow()
                try:
                    with self.db() as db:db.execute('UPDATE jobs SET status=?,document=? WHERE id=?',(status,json.dumps(document),job_id))
                finally:self.job_lock.release()
        threading.Thread(target=run,name='reviewed-evidence-training',daemon=False).start()
        return document


PAGE='''<!doctype html><meta charset="utf-8"><title>Local evidence review</title>
<style>body{font:16px system-ui;max-width:1100px;margin:30px auto}img{max-width:95%;max-height:480px}textarea{width:95%;height:270px}button{padding:10px;margin:8px}pre{white-space:pre-wrap}</style>
<h1>Local evidence review</h1><p>Predictions and Unknown are candidates. Inspect the raw image; correct every object box before approval. Original evidence and all review revisions are preserved.</p>
<select id="items" onchange="show()"></select><p id="info"></p><img id="image" hidden><canvas id="canvas" style="max-width:95%;touch-action:none;border:1px solid #ccc"></canvas><br>
<label>Object class: <input id="objectClass" value="person"></label><button onclick="clearBoxes()">Clear corrected boxes</button><p>Drag on the image to add a corrected box. Edit or remove boxes in the review JSON below. Boxes are human annotations; predictions are never pre-approved.</p>
<p>Boxes use normalized [left, top, right, bottom] from 0 to 1. Empty boxes means a reviewed negative. Keep related scenes/captures in one group; default groups keep each camera together. Event/PPE/posture corrections can be preserved in event_label and notes; this job trains object boxes.</p>
<textarea id="review"></textarea><br><button onclick="save()">Save human review</button>
<button onclick="prepare()">Prepare reviewed dataset</button><button onclick="train()">Train prepared candidate (CPU)</button>
<p>At least three independent groups are required. Training never deploys a model. Job logs and metrics are available under jobs in the configured storage directory.</p><pre id="result"></pre>
<script>
let records=[],dataset=null;
async function api(path,body){let r=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{});let d=await r.json();if(!r.ok)throw Error(d.error);return d}
async function load(){records=await api('/api/evidence');items.replaceChildren(...records.map(r=>{let o=document.createElement('option');o.value=r.id;o.textContent=r.original.record.camera_id+' / '+r.original.record.detection_type+' / '+r.original.record.state+' / '+(r.review?.status||'unreviewed');return o}));show()}
function show(){let r=records.find(r=>r.id===items.value);if(!r)return;info.textContent=JSON.stringify(r.original.record);image.src='/api/evidence/'+r.id+'/image';review.value=JSON.stringify(r.review||{status:'approved',reviewer:'',group_id:r.original.record.camera_id,labels_complete:false,boxes:[],event_label:null,notes:''},null,2)}
function draw(){if(!image.naturalWidth)return;canvas.width=Math.min(1000,image.naturalWidth);canvas.height=canvas.width*image.naturalHeight/image.naturalWidth;let c=canvas.getContext('2d');c.drawImage(image,0,0,canvas.width,canvas.height);try{let d=JSON.parse(review.value);c.strokeStyle='#00bb55';c.fillStyle='#003311';c.lineWidth=2;c.font='16px sans-serif';for(let b of d.boxes||[]){let [x1,y1,x2,y2]=b.xyxy;c.strokeRect(x1*canvas.width,y1*canvas.height,(x2-x1)*canvas.width,(y2-y1)*canvas.height);c.fillText(b.class,x1*canvas.width,Math.max(16,y1*canvas.height-4))}}catch(e){}}
image.onload=draw;review.oninput=draw;let drag=null;
function point(e){let r=canvas.getBoundingClientRect();return [Math.max(0,Math.min(1,(e.clientX-r.left)/r.width)),Math.max(0,Math.min(1,(e.clientY-r.top)/r.height))]}
canvas.onpointerdown=e=>{drag=point(e);canvas.setPointerCapture(e.pointerId)};
canvas.onpointerup=e=>{if(!drag)return;let p=point(e),xy=[Math.min(drag[0],p[0]),Math.min(drag[1],p[1]),Math.max(drag[0],p[0]),Math.max(drag[1],p[1])];drag=null;if(xy[2]-xy[0]<.005||xy[3]-xy[1]<.005)return;try{let d=JSON.parse(review.value);d.boxes.push({class:objectClass.value,xyxy:xy.map(x=>+x.toFixed(6))});d.labels_complete=false;review.value=JSON.stringify(d,null,2);draw()}catch(e){result.textContent=e.message}};
function clearBoxes(){try{let d=JSON.parse(review.value);d.boxes=[];d.labels_complete=false;review.value=JSON.stringify(d,null,2);draw()}catch(e){result.textContent=e.message}}
async function action(fn){try{result.textContent=JSON.stringify(await fn(),null,2)}catch(e){result.textContent=e.message}}
function save(){action(async()=>{let id=items.value;let r=await api('/api/evidence/'+id+'/review',JSON.parse(review.value));await load();items.value=id;show();return {saved:id,revision:r.revision}})}
function prepare(){action(async()=>{dataset=await api('/api/datasets',{});return dataset})}
function train(){action(()=>{if(!dataset)throw Error('Prepare a dataset first');return api('/api/jobs',{dataset_id:dataset.dataset_id})})}load().catch(e=>result.textContent=e.message);
</script>'''


def create_server(store,port=8091,project_root=None):
    project_root=project_root or Path(__file__).resolve().parents[2]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def reply(self,status,payload,content_type='application/json'):
            payload=canonical(payload) if content_type=='application/json' else payload
            self.send_response(status);self.send_header('Content-Type',content_type);self.send_header('Content-Length',str(len(payload)))
            self.send_header('X-Content-Type-Options','nosniff');self.end_headers();self.wfile.write(payload)
        def do_GET(self):
            try:
                if self.path=='/':return self.reply(200,PAGE.encode(),'text/html; charset=utf-8')
                if self.path=='/api/evidence':return self.reply(200,store.list())
                if self.path=='/api/jobs':
                    with store.db() as db:rows=[{'status':r['status'],**json.loads(r['document'])} for r in db.execute('SELECT * FROM jobs ORDER BY rowid DESC LIMIT 50')]
                    return self.reply(200,rows)
                match=re.fullmatch('/api/evidence/([A-Za-z0-9_-]+)/image',self.path)
                if match:
                    files=store.get(match[1])['original']['files'];asset=files.get('raw') or files.get('annotated')
                    if asset is None:return self.reply(404,{'error':'image evidence unavailable'})
                    return self.reply(200,base64.b64decode(asset['data']),'image/png' if asset['name'].lower().endswith('.png') else 'image/jpeg')
                return self.reply(404,{'error':'not found'})
            except (KeyError,ValueError):self.reply(404,{'error':'not found'})
        def do_POST(self):
            try:
                # Reject browser cross-origin writes; there is no external destination or CORS.
                origin=self.headers.get('Origin')
                if origin and origin!=f'http://127.0.0.1:{self.server.server_port}':raise ValueError('cross-origin writes forbidden')
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=MAX_BODY:raise ValueError('invalid request size')
                self.connection.settimeout(10);payload=self.rfile.read(length)
                if len(payload)!=length:raise ValueError('incomplete request')
                if self.path=='/api/evidence':
                    result=store.receive(payload,self.headers.get('Idempotency-Key'),self.headers.get('X-Content-SHA256'))
                elif self.path=='/api/datasets':result=store.prepare()
                elif self.path=='/api/jobs':result=store.train(json.loads(payload)['dataset_id'],project_root)
                else:
                    match=re.fullmatch('/api/evidence/([A-Za-z0-9_-]+)/review',self.path)
                    if not match:return self.reply(404,{'error':'not found'})
                    result=store.review(match[1],json.loads(payload))
                self.reply(200,result)
            except ValueError as exc:self.reply(400,{'error':str(exc)[:300]})
            except (KeyError,TypeError,OverflowError):self.reply(400,{'error':'Invalid request structure or linkage.'})
            except Exception:self.reply(500,{'error':'Local storage/job failure; original evidence retained.'})
    server=ThreadingHTTPServer(('127.0.0.1',port),Handler);server.daemon_threads=True
    return server


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=Path('data/training_receiver'))
    parser.add_argument('--port',type=int,default=8091)
    args=parser.parse_args(argv);store=ReceivingStore(args.root);server=create_server(store,args.port)
    print(f'Local evidence review: http://127.0.0.1:{server.server_port}',flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()


if __name__=='__main__':main()
