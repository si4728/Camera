import base64
import hashlib
import importlib.util
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from contextlib import contextmanager
from unittest.mock import patch
from urllib.request import Request,urlopen
import cv2
import numpy as np
from edge_vision.evidence_transfer import EvidenceUploadQueue,canonical,NoRedirect
from edge_vision.training_receiver import ReceivingStore,create_server


def document(key='sample1',camera='camera1',value=40):
    image=np.full((64,64,3),value,np.uint8);cv2.rectangle(image,(10,10),(40,45),(value+15,value,value),-1)
    ok,payload=cv2.imencode('.png',image);assert ok
    payload=payload.tobytes();sha=hashlib.sha256(payload).hexdigest()
    return {'schema':'event-training-evidence-v1','id':key,'ground_truth':None,
        'record':{'detection_id':key,'camera_id':camera,'event_id':'event-'+key,'state':'Unknown',
            'detection_type':'fall','frame_sequence':1,'metadata':{'frame_id':'frame-'+key,
                'model_versions':{'objects':'model-v1'},'training_candidate':True,'ground_truth_label':None}},
        'files':{'raw':{'name':'raw.png','sha256':sha,'data':base64.b64encode(payload).decode()}}}


def receive(store,doc):
    payload=canonical(doc);return store.receive(payload,doc['id'],hashlib.sha256(payload).hexdigest())


def review(group='camera1',**kwargs):
    return {'status':'approved','reviewer':'synthetic tester','group_id':group,'labels_complete':True,
        'boxes':[{'class':'person','xyxy':[.1,.1,.7,.8]}],**kwargs}


class EvidenceTrainingTests(unittest.TestCase):
    def test_actual_sqlite_full_rolls_back_and_keeps_existing_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            queue=EvidenceUploadQueue(Path(tmp)/'queue.db');queue.enqueue(document())
            original=queue.db
            @contextmanager
            def limited():
                with original() as db:
                    pages=db.execute('PRAGMA page_count').fetchone()[0];db.execute(f'PRAGMA max_page_count={pages}')
                    yield db
            large=document('large');large['record']['metadata']['synthetic_padding']='x'*65536
            with patch.object(queue,'db',limited):
                with self.assertRaisesRegex(sqlite3.OperationalError,'full'):queue.enqueue(large)
            self.assertEqual(queue.status()['counts'],{'pending':1})
            with queue.db() as db:self.assertEqual(json.loads(db.execute('SELECT payload FROM uploads').fetchone()[0])['id'],'sample1')
            queue.enqueue(document('recovered'));self.assertEqual(queue.status()['counts'],{'pending':2})
            with patch.object(queue,'db',side_effect=sqlite3.OperationalError('database or disk is full')):
                status=queue.status();self.assertEqual(status['status_error'],'OperationalError');self.assertTrue(status['status_stale'])
                self.assertEqual(status['counts'],{'pending':2})

    def test_destination_validation_no_proxy_or_redirect(self):
        with tempfile.TemporaryDirectory() as tmp:
            for port in ('http://example.com',True,0,65536):
                with self.assertRaises(ValueError):EvidenceUploadQueue(Path(tmp)/'q.db',port=port)
            with self.assertRaises(ValueError):NoRedirect().redirect_request(None,None,None,None,None,'http://example.com')
            queue=EvidenceUploadQueue(Path(tmp)/'q.db');queue.enqueue(document())
            class Response:
                def __enter__(self):return self
                def __exit__(self,*args):pass
                def read(self,*args):return canonical({'id':'sample1','sha256':'incorrect'})
            with patch('edge_vision.evidence_transfer.build_opener') as opener:
                opener.return_value.open.return_value=Response();queue.send_one(now=0)
                request=opener.return_value.open.call_args.args[0]
                self.assertEqual(request.full_url,'http://127.0.0.1:8091/api/evidence')
                self.assertEqual(opener.call_args.args[0].proxies,{})
            self.assertEqual(queue.status()['counts'],{'pending':1});self.assertEqual(queue.status()['last_error'],'ValueError')

    def test_fall_ppe_original_labels_and_evidence_survive_rejected_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=ReceivingStore(tmp)
            for kind in ('fall','ppe'):
                doc=document(kind);doc['record']['detection_type']=kind
                doc['record']['metadata']['original_states']={'fall':'Unknown','helmet':'NotWorn','hook':'Unknown'}
                raw=doc['files']['raw'];doc['files']['annotated']={**raw,'name':'annotated.png'}
                prediction=canonical({'frame_id':'frame-'+kind,'ppe':{'helmet':'NotWorn'},'posture':'Unknown','ground_truth_labels':None})
                doc['files']['prediction']={'name':'prediction.json','sha256':hashlib.sha256(prediction).hexdigest(),'data':base64.b64encode(prediction).decode()}
                receive(store,doc);store.review(kind,review(status='rejected',event_label='needs task-specific annotations'))
                self.assertEqual(store.get(kind)['original'],doc)
            restarted=ReceivingStore(tmp)
            self.assertEqual(restarted.get('ppe')['original']['record']['metadata']['original_states']['helmet'],'NotWorn')
            self.assertEqual(set(restarted.get('fall')['original']['files']),{'raw','annotated','prediction'})

    def test_scanner_disk_full_does_not_advance_or_delete_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);doc=document();payload=base64.b64decode(doc['files']['raw']['data']);(root/'raw.png').write_bytes(payload)
            source=root/'source.db';metadata={**doc['record']['metadata'],'frame_assets':{'raw_path':'raw.png'}}
            db=sqlite3.connect(source)
            with db:
                db.execute('CREATE TABLE detection_records(detection_id TEXT,event_id TEXT,metadata_json TEXT)')
                db.execute('INSERT INTO detection_records VALUES(?,?,?)',('sample1','event1',json.dumps(metadata)))
            db.close();queue=EvidenceUploadQueue(root/'queue.db')
            with patch.object(queue,'enqueue',side_effect=sqlite3.OperationalError('database or disk is full')):
                with self.assertRaises(sqlite3.OperationalError):queue.scan(source,root)
            with queue.db() as db:self.assertEqual(db.execute('SELECT count(*) FROM scan_progress').fetchone()[0],0)
            self.assertEqual((root/'raw.png').read_bytes(),payload)
            self.assertEqual(queue.scan(source,root),1);self.assertEqual(queue.status()['counts'],{'pending':1})

    def test_training_subprocess_is_async_and_has_no_deploy_argument(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=ReceivingStore(Path(tmp)/'receiver');project=Path(tmp)/'project'
            python=project/'training/cpu/.venv-cpu/Scripts/python.exe';python.parent.mkdir(parents=True);python.write_bytes(b'fixture')
            (project/'yolo11n.pt').write_bytes(b'fixture')
            for i in range(3):
                doc=document('job'+str(i),value=60+i*20);receive(store,doc);store.review(doc['id'],review(group=str(i)))
            dataset=store.prepare();entered=threading.Event();release=threading.Event();done=threading.Event()
            def blocked(*args,**kwargs):
                entered.set();release.wait(3);done.set();return type('Result',(),{'returncode':0})()
            with patch('edge_vision.training_receiver.subprocess.run',side_effect=blocked) as run:
                job=store.train(dataset['dataset_id'],project);self.assertTrue(entered.wait(1))
                # Receiver operations and a separate video/inference broker remain usable while training blocks.
                self.assertIsNone(store.get('job0')['original']['ground_truth'])
                with self.assertRaisesRegex(ValueError,'already running'):store.train(dataset['dataset_id'],project)
                self.assertFalse(job['automatic_deployment']);self.assertNotIn('--deploy-output',job['command'])
                self.assertNotIn('--overwrite',job['command']);self.assertNotIn('--skip-test',job['command'])
                from edge_vision.stream import FrameBroker
                from edge_vision.video_recording import RealVideoSegmentRecorder,VideoRecordingConfig,AsyncVideoRecorder
                from tests.test_video_recording import frame
                video=AsyncVideoRecorder(RealVideoSegmentRecorder(VideoRecordingConfig(enabled=True,nominal_fps=10),Path(tmp)/'video',camera_id='a'))
                broker=FrameBroker(capacity=20,recording_consumer=video)
                for i in range(20):broker.publish(frame(i/10))
                self.assertEqual([broker.take().sequence for _ in range(20)],[i*100 for i in range(20)])
                video.close();self.assertEqual(video.status()['accepted_frames'],20)
                self.assertEqual(video.status()['failures'],0);self.assertTrue(video.status()['video_paths'])
                release.set();self.assertTrue(done.wait(2))
            for _ in range(100):
                if not store.job_lock.locked():break
                threading.Event().wait(.01)
            self.assertFalse(store.job_lock.locked());self.assertEqual((project/'yolo11n.pt').read_bytes(),b'fixture')

    def test_training_setup_disk_full_releases_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=ReceivingStore(Path(tmp)/'receiver');project=Path(tmp)/'project'
            python=project/'training/cpu/.venv-cpu/Scripts/python.exe';python.parent.mkdir(parents=True);python.write_bytes(b'fixture')
            (project/'yolo11n.pt').write_bytes(b'fixture')
            for i in range(3):
                doc=document('lock'+str(i),value=60+i*20);receive(store,doc);store.review(doc['id'],review(group=str(i)))
            dataset=store.prepare()
            with patch('edge_vision.training_receiver.Path.mkdir',side_effect=OSError('synthetic disk full')):
                with self.assertRaises(OSError):store.train(dataset['dataset_id'],project)
            self.assertFalse(store.job_lock.locked())

    def test_hash_idempotency_and_original_preservation(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=ReceivingStore(tmp);doc=document();self.assertFalse(receive(store,doc)['duplicate'])
            self.assertTrue(receive(store,doc)['duplicate'])
            changed=document(value=80)
            with self.assertRaises(ValueError):receive(store,changed)
            broken=document('broken');broken['files']['raw']['sha256']='0'*64
            with self.assertRaises(ValueError):receive(store,broken)
            with self.assertRaises(ValueError):store.receive(canonical(doc),doc['id'],'0'*64)
            store.review(doc['id'],review());store.review(doc['id'],review(status='rejected',notes='correction'))
            self.assertEqual(store.get(doc['id'])['original'],doc)
            with store.db() as db:self.assertEqual(db.execute('SELECT count(*) FROM reviews').fetchone()[0],2)

    def test_unknown_not_ground_truth_and_complete_boxes_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=ReceivingStore(tmp);receive(store,document())
            self.assertIsNone(store.get('sample1')['review'])
            for invalid in (review(labels_complete=False),review(boxes=[{'class':'Unknown','xyxy':[0,0,1,1]}]),
                            review(boxes=[{'class':'person','xyxy':[0,0,2,1]}]),review(reviewer='')):
                with self.assertRaises(ValueError):store.review('sample1',invalid)
            with self.assertRaises(ValueError):store.prepare()
            store.review('sample1',review(boxes=[]))

    def test_dataset_group_split_hashes_and_training_preflight(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=ReceivingStore(tmp)
            for i in range(6):
                doc=document('sample'+str(i),'camera'+str(i//2),30+i*20);receive(store,doc)
                store.review(doc['id'],review(group=doc['record']['camera_id']))
            result=store.prepare();target=Path(result['path']);manifest=json.loads((target/'manifest.json').read_bytes())
            self.assertEqual({s['split'] for s in manifest['samples']},{'train','val','test'})
            self.assertEqual(len(manifest['groups']),3)
            spec=importlib.util.spec_from_file_location('reviewed_train',Path(__file__).resolve().parents[1]/'scripts/train_reviewed_evidence.py')
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            _,counts=module.verify_dataset(target);self.assertEqual(counts,{'train':2,'val':2,'test':2})
            sample=manifest['samples'][0];(target/'labels'/sample['split']/(sample['id']+'.txt')).write_text('changed')
            with self.assertRaises(ValueError):module.verify_dataset(target)

    def test_duplicate_scene_cannot_cross_groups(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=ReceivingStore(tmp)
            for i in range(3):
                doc=document('sample'+str(i),value=40);receive(store,doc);store.review(doc['id'],review(group=str(i)))
            with self.assertRaises(ValueError):store.prepare()

    def test_groups_keep_their_held_out_split_across_new_dataset_versions(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=ReceivingStore(tmp)
            for i in range(3):
                doc=document('stable'+str(i),value=30+i*20);receive(store,doc);store.review(doc['id'],review(group='group'+str(i)))
            old=store.prepare()['groups']
            doc=document('newgroup',value=150);receive(store,doc);store.review(doc['id'],review(group='new-group'))
            new=store.prepare()['groups']
            self.assertTrue(all(new[g]==split for g,split in old.items()));self.assertEqual(new['new-group'],'train')
            restarted=ReceivingStore(tmp);self.assertEqual(restarted.prepare()['groups'],new)
            old_record=restarted.get('stable0');restarted.review('stable0',review(group='new-group'))
            with self.assertRaises(ValueError):restarted.prepare()

    def test_durable_retry_queue_and_capacity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'queue.db';queue=EvidenceUploadQueue(path,max_pending=1);queue.enqueue(document())
            with self.assertRaises(RuntimeError):queue.enqueue(document('second'))
            with patch('edge_vision.evidence_transfer.build_opener',side_effect=OSError):queue.send_one(now=1)
            restarted=EvidenceUploadQueue(path,max_pending=1)
            self.assertEqual(restarted.status()['counts'],{'pending':1})
            with restarted.db() as db:
                row=db.execute('SELECT attempts,next_attempt,error FROM uploads').fetchone()
            self.assertEqual(tuple(row),(1,3.0,'OSError'))
            self.assertFalse(restarted.send_one(now=2))

    def test_scanner_preserves_event_model_camera_frame_and_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);images=root/'images';images.mkdir();source=root/'records.db'
            doc=document();payload=base64.b64decode(doc['files']['raw']['data']);(images/'raw.png').write_bytes(payload)
            meta={**doc['record']['metadata'],'frame_assets':{'raw_path':'raw.png','raw_sha256':doc['files']['raw']['sha256']}}
            with sqlite3.connect(source) as db:
                db.execute('CREATE TABLE detection_records(detection_id TEXT,camera_id TEXT,event_id TEXT,metadata_json TEXT)')
                db.execute('INSERT INTO detection_records VALUES(?,?,?,?)',('sample1','camera1',None,json.dumps(meta)))
            db.close()
            queue=EvidenceUploadQueue(root/'queue.db');self.assertEqual(queue.scan(source,images),1)
            self.assertEqual(queue.scan(source,images),0)
            with queue.db() as db:stored=json.loads(db.execute('SELECT payload FROM uploads').fetchone()[0])
            self.assertEqual(stored['record']['metadata']['model_versions'],{'objects':'model-v1'})
            self.assertIsNone(stored['ground_truth']);self.assertEqual(stored['files']['raw']['sha256'],doc['files']['raw']['sha256'])

    def test_localhost_evidence_end_to_end(self):
        # Explicit synthetic loopback test, excluded from socket-denying regression.
        with tempfile.TemporaryDirectory() as tmp:
            store=ReceivingStore(Path(tmp)/'receiver');server=create_server(store,0)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                self.assertEqual(server.server_address[0],'127.0.0.1')
                queue=EvidenceUploadQueue(Path(tmp)/'queue.db',port=server.server_port);queue.enqueue(document())
                queue.send_one();self.assertEqual(queue.status()['counts'],{'sent':1})
                self.assertEqual(store.get('sample1')['original']['record']['event_id'],'event-sample1')
                # Ambiguous success/retry: receiver returns the same durable acknowledgement.
                with queue.db() as db:db.execute("UPDATE uploads SET status='pending',next_attempt=0")
                queue.send_one();self.assertEqual(queue.status()['counts'],{'sent':1})
                with store.db() as db:self.assertEqual(db.execute('SELECT count(*) FROM evidence').fetchone()[0],1)
                origin=f'http://127.0.0.1:{server.server_port}'
                for i in range(3):
                    doc=document('http'+str(i),'camera'+str(i),70+i*20);queue.enqueue(doc);queue.send_one()
                    req=Request(origin+'/api/evidence/'+doc['id']+'/review',data=canonical(review(group=doc['record']['camera_id'])),headers={'Content-Type':'application/json'})
                    with urlopen(req,timeout=5) as response:self.assertEqual(json.load(response)['review']['status'],'approved')
                with urlopen(Request(origin+'/api/datasets',data=b'{}',headers={'Content-Type':'application/json'}),timeout=5) as response:
                    dataset=json.load(response)
                self.assertEqual(dataset['samples'],3)
                with urlopen(origin+'/',timeout=5) as response:self.assertIn(b'<canvas',response.read())
                with urlopen(origin+'/api/evidence',timeout=5) as response:
                    listing=json.load(response)
                self.assertTrue(all('data' not in asset for r in listing for asset in r['original']['files'].values()))
                server.shutdown();server.server_close();thread.join(2)
                queue.enqueue(document('after_downtime',value=140));queue.send_one(now=100)
                self.assertEqual(queue.status()['counts']['pending'],1)
                restarted_queue=EvidenceUploadQueue(Path(tmp)/'queue.db',port=server.server_port)
                self.assertEqual(restarted_queue.status()['counts']['pending'],1)
                restarted_store=ReceivingStore(Path(tmp)/'receiver')
                self.assertEqual(restarted_store.get('http0')['review']['status'],'approved')
                server=create_server(restarted_store,server.server_port)
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                restarted_queue.send_one(now=103)
                self.assertEqual(restarted_queue.status()['counts'],{'sent':5})
                self.assertIsNone(restarted_store.get('after_downtime')['review'])
            finally:server.shutdown();server.server_close();thread.join(2)
