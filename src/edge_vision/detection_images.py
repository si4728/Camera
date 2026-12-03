"""Optional local detection images and linkage records; never creates an Event."""
from contextlib import contextmanager
import hashlib
from dataclasses import asdict
import json
from pathlib import Path
import re
import sqlite3
import threading
import uuid
from datetime import datetime

import cv2
import numpy as np

from .field_capture import frame_as_jpeg
from .safety_pipelines import PpeState,Posture
from .confidence_policy import ConfidencePolicy,frame_identity


class DetectionImageRecorder:
    def __init__(self,settings,*,image_directory,record_database,confidence_policy=None):
        self.settings=settings;self.root=Path(image_directory).resolve();self.database=Path(record_database).resolve()
        self._lock=threading.RLock();self.active=settings.save_images or settings.record_links or settings.save_predictions
        self.confidence_policy=confidence_policy or ConfidencePolicy()
        if not self.active:return
        self.database.parent.mkdir(parents=True,exist_ok=True)
        with self._db() as db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS detection_save_history(scope TEXT PRIMARY KEY,state TEXT NOT NULL,frame_time REAL NOT NULL);
              CREATE TABLE IF NOT EXISTS detection_records(
                detection_id TEXT PRIMARY KEY,correlation_id TEXT NOT NULL UNIQUE,
                camera_id TEXT NOT NULL,roi_id TEXT,track_id TEXT,detection_type TEXT NOT NULL,
                state TEXT NOT NULL,confidence REAL,frame_time TEXT NOT NULL,frame_sequence INTEGER NOT NULL,
                image_path TEXT,event_id TEXT,metadata_json TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS detection_frames(frame_id TEXT PRIMARY KEY,camera_id TEXT NOT NULL,
                frame_time TEXT NOT NULL,frame_sequence INTEGER NOT NULL,assets_json TEXT NOT NULL,prediction_json TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS diagnostic_capture_count(camera_id TEXT PRIMARY KEY,count INTEGER NOT NULL);
              CREATE TABLE IF NOT EXISTS detection_event_links(detection_id TEXT,event_id TEXT,PRIMARY KEY(detection_id,event_id));
            """)

    @classmethod
    def from_config_store(cls,store):
        settings=store.load_detection_storage();base=store.path.resolve().parent
        return cls(settings,image_directory=base/settings.image_directory,record_database=base/settings.record_database,confidence_policy=store.load_confidence_policy())

    @contextmanager
    def _db(self):
        db=sqlite3.connect(self.database,timeout=5);db.row_factory=sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL");db.execute("PRAGMA synchronous=FULL")
            with db:yield db
        finally:db.close()

    def _observations(self,judgment):
        persons={d.track_id:d for d in judgment.objects if d.class_name=="person"}
        for detection in judgment.objects:
            roi_ids=(detection.metadata or {}).get("roi_ids",[])
            if detection.class_name=="person":
                linked_person=any(e['event_type']=='person' and e['track_id']==detection.track_id for e in judgment.local_events)
                for roi_id in sorted(set(roi_ids)) or ([None] if linked_person else []):
                    yield ("roi_person",detection,roi_id,"Detected",detection.confidence,"object_model")
            elif detection.class_name in ("forklift","car","truck","bus","motorcycle","bicycle"):
                for roi_id in sorted(set(roi_ids)) or [None]:
                    yield (detection.class_name,detection,roi_id,"Detected",detection.confidence,"object_model")
        for ppe in judgment.ppe:
            detection=persons.get(ppe.track_id)
            if detection is None:continue
            if not self.settings.save_unknown and all(state==PpeState.UNKNOWN for state in ppe.states.values()):continue
            state=json.dumps({item:value.value for item,value in ppe.states.items()},sort_keys=True)
            values=[v for v in ppe.confidences.values() if v is not None]
            confidence=min(values) if values else None
            for roi_id in sorted(set((detection.metadata or {}).get("roi_ids",[]))) or [None]:
                yield ("ppe",detection,roi_id,state,confidence,"ppe_model_min_known_item")
        for posture in judgment.postures:
            detection=persons.get(posture.track_id)
            if detection is None:continue
            if posture.posture==Posture.UNKNOWN:
                if self.settings.save_unknown:
                    for roi_id in sorted(set((detection.metadata or {}).get("roi_ids",[]))) or [None]:
                        yield ("fall",detection,roi_id,"Unknown",None,"unresolved_not_fall_probability")
                continue
            if self.settings.fall_confirmed_only and not posture.confirmed:continue
            if posture.posture not in {Posture.FALLING,Posture.LYING}:continue
            for roi_id in sorted(set((detection.metadata or {}).get("roi_ids",[]))) or [None]:
                yield ("fall",detection,roi_id,posture.posture.value,detection.confidence,"person_detection_not_fall_probability")

    def _image(self,frame,judgment,image=None):
        if not self.settings.annotated:return frame_as_jpeg(frame)
        image=image.copy() if image is not None else cv2.imdecode(np.frombuffer(frame_as_jpeg(frame),np.uint8),cv2.IMREAD_COLOR)
        if image is None:raise ValueError("invalid detection image")
        height,width=image.shape[:2]
        ppe_by_track={p.track_id:p for p in judgment.ppe}
        for detection in judgment.objects:
            if detection.confidence<self.confidence_policy.box_threshold_for(frame.camera_id):continue
            b=detection.box;x1,y1=int(b.x1*width),int(b.y1*height);x2,y2=int(b.x2*width),int(b.y2*height)
            cv2.rectangle(image,(x1,y1),(x2,y2),(0,210,240),2)
            label=f"{detection.class_name} {detection.track_id or ''} {detection.confidence*100:.2f}%"
            cv2.putText(image,label,(x1,max(15,y1-5)),cv2.FONT_HERSHEY_SIMPLEX,.45,(0,210,240),1)
            if detection.track_id in ppe_by_track:
                label=" ".join(f"{item}:{state.value}" for item,state in ppe_by_track[detection.track_id].states.items())
                cv2.putText(image,label[:120],(x1,min(height-5,y2+15)),cv2.FONT_HERSHEY_SIMPLEX,.4,(0,210,240),1)
        ok,encoded=cv2.imencode(".jpg",image,[cv2.IMWRITE_JPEG_QUALITY,self.settings.jpeg_quality])
        if not ok:raise RuntimeError("detection JPEG encoding failed")
        return encoded.tobytes()

    def _assets(self,frame,judgment):
        payload_sha=hashlib.sha256(frame.payload).hexdigest()
        identity=json.dumps([frame.camera_id,frame.sequence,frame.captured_at.isoformat(),payload_sha])
        frame_id=frame_identity(frame)
        safe=(re.sub(r'[^A-Za-z0-9_-]','_',frame.camera_id)[:40] or 'camera')+'-'+hashlib.sha256(frame.camera_id.encode()).hexdigest()[:8]
        base=Path(safe)/frame.captured_at.strftime('%Y-%m-%d')/frame_id
        assets={'frame_id':frame_id,'frame_time':frame.captured_at.isoformat(),'frame_sequence':frame.sequence,
            'camera_id':frame.camera_id,'source_codec':frame.codec,'source_payload_sha256':payload_sha,
            'raw_path':None,'annotated_path':None,'prediction_path':None,'raw_pixel_sha256':None,
            'raw_status':'disabled','annotated_status':'disabled','prediction_status':'disabled','errors':{}}
        assets['overlay_applied']=self.settings.annotated
        image=None
        if self.settings.save_images:
            try:
                if frame.codec=='rgb24':
                    image=cv2.cvtColor(np.frombuffer(frame.payload,np.uint8).reshape(frame.height,frame.width,3),cv2.COLOR_RGB2BGR)
                else:image=cv2.imdecode(np.frombuffer(frame.payload,np.uint8),cv2.IMREAD_COLOR)
                if image is None:raise ValueError('source frame is not decodable')
                assets.update(raw_pixel_sha256=hashlib.sha256(image.tobytes()).hexdigest(),raw_pixel_color_space='BGR',
                    raw_width=image.shape[1],raw_height=image.shape[0])
            except (ValueError,cv2.error) as exc:assets['errors']['decode']=type(exc).__name__
        def write(name,payload,suffix):
            relative=base.parent/(base.name+suffix);target=self.root/relative
            target.parent.mkdir(parents=True,exist_ok=True);temporary=target.with_suffix(target.suffix+'.tmp')
            temporary.write_bytes(payload);temporary.replace(target)
            assets[name+'_path']=relative.as_posix();assets[name+'_sha256']=hashlib.sha256(payload).hexdigest();assets[name+'_status']='saved'
        if self.settings.save_images:
            if self.settings.save_raw_images:
                try:
                    if image is None:raise ValueError('raw decode failed')
                    ok,encoded=cv2.imencode('.png',image)
                    if not ok:raise RuntimeError('raw PNG encoding failed')
                    write('raw',encoded.tobytes(),'_raw.png')
                except (OSError,RuntimeError,ValueError,cv2.error) as exc:assets['raw_status']='failed';assets['errors']['raw']=type(exc).__name__
            try:
                # Legacy save_images remains the result image toggle. If annotation
                # is off and raw is selected, share the lossless raw asset.
                if not self.settings.annotated and self.settings.save_raw_images:
                    image_path=assets['raw_path']
                else:
                    write('annotated',self._image(frame,judgment,image),'_annotated.jpg' if self.settings.annotated else '_unannotated.jpg')
                    image_path=assets['annotated_path']
            except (OSError,RuntimeError,ValueError,cv2.error) as exc:
                assets['annotated_status']='failed';assets['errors']['annotated']=type(exc).__name__;image_path=None
        else:image_path=None
        prediction={'schema':'frame-prediction-pair-v1','frame_id':frame_id,'source':{'camera_id':frame.camera_id,
            'timestamp':frame.captured_at.isoformat(),'sequence':frame.sequence,'codec':frame.codec,'width':frame.width,'height':frame.height},
            'assets':assets,'prediction_trace':judgment.prediction_trace,'model_versions':judgment.model_versions,
            'final_objects':[asdict(d) for d in judgment.objects],'ppe':[asdict(p) for p in judgment.ppe],
            'postures':[asdict(p) for p in judgment.postures],'ground_truth_complete':False,'ground_truth_labels':None,
            'alarm_eligible':False,'review_status':'pending_human_review','confidence_policy':self.confidence_policy.to_dict(),
            'local_events':list(judgment.local_events)}
        if self.settings.save_predictions:
            try:
                # Do not embed a sidecar hash inside itself; companion hashes are
                # finalized in the durable DB frame record after this write.
                assets['prediction_path']=(base.parent/(base.name+'_predictions.json')).as_posix()
                assets['prediction_status']='saved'
                write('prediction',json.dumps(prediction,ensure_ascii=False,allow_nan=False,indent=2).encode('utf-8'),'_predictions.json')
            except (OSError,ValueError,TypeError) as exc:assets['prediction_path']=None;assets['prediction_status']='failed';assets['errors']['prediction']=type(exc).__name__
        return image_path,assets,prediction

    def record(self,frame,judgment):
        if not self.active:return []
        if frame.camera_id!=judgment.camera_id or frame.sequence!=judgment.frame_sequence or frame.captured_at.tzinfo is None:
            raise ValueError("detection storage frame identity mismatch")
        saved=[];image_path=None;image_error=None;image_attempted=False;assets=None;prediction=None
        now=frame.captured_at.timestamp()
        with self._lock,self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            observations=list(self._observations(judgment))
            if self.settings.diagnostic_frames:
                count=db.execute('SELECT count FROM diagnostic_capture_count WHERE camera_id=?',(frame.camera_id,)).fetchone()
                if count is None or count['count']<self.settings.diagnostic_max_frames_per_camera:
                    from .inference import Detection,BoundingBox
                    observations.append(('diagnostic',Detection('diagnostic',0,BoundingBox(0,0,1,1),None,{}),None,
                        'EmptyPredictions' if not judgment.objects else 'DiagnosticSample',None,'not_ground_truth_not_a_negative_label'))
            for kind,detection,roi_id,state,confidence,basis in observations:
                if kind!='diagnostic' and not self.settings.types[kind]:continue
                scope=json.dumps([frame.camera_id,roi_id,detection.track_id,kind],ensure_ascii=False)
                linked=[e for e in judgment.local_events if e['metadata']['source_detection_type']==kind and e['track_id']==detection.track_id and e['roi_id']==(roi_id or 'camera')]
                previous=db.execute("SELECT state,frame_time FROM detection_save_history WHERE scope=?",(scope,)).fetchone()
                if previous:
                    elapsed=now-previous["frame_time"]
                    changed=state!=previous["state"] and self.settings.save_on_state_change
                    if not linked and (elapsed<self.settings.minimum_interval_seconds or (not changed and elapsed<self.settings.cooldown_seconds)):continue
                if not image_attempted:
                    image_attempted=True
                    try:
                        image_path,assets,prediction=self._assets(frame,judgment)
                        image_error=next(iter(assets['errors'].values()),None)
                        if self.settings.record_links or self.settings.save_predictions:
                            db.execute('INSERT OR IGNORE INTO detection_frames VALUES(?,?,?,?,?,?)',
                                (assets['frame_id'],frame.camera_id,frame.captured_at.isoformat(),frame.sequence,
                                 json.dumps(assets,ensure_ascii=False,allow_nan=False),json.dumps(prediction,ensure_ascii=False,allow_nan=False)))
                    except (OSError,RuntimeError,ValueError) as exc:image_error=type(exc).__name__
                identifier=uuid.uuid4().hex;correlation=uuid.uuid4().hex
                metadata={"confidence_basis":basis,"validation_status":judgment.validation_status,
                    "alarm_eligible":False,"image_status":"failed" if image_error else "saved" if image_path else "disabled",
                    "image_error":image_error,"frame_width":frame.width,"frame_height":frame.height,
                    "box":{"x1":detection.box.x1,"y1":detection.box.y1,"x2":detection.box.x2,"y2":detection.box.y2},
                    "image_directory":str(self.root) if image_path else None}
                metadata.update({'frame_id':assets['frame_id'] if assets else None,'frame_assets':assets,
                    'prediction_trace_available':bool(judgment.prediction_trace),'image_directory':str(self.root) if image_path or (assets and (assets['prediction_path'] or assets['raw_path'])) else None})
                ppe=next((p for p in judgment.ppe if p.track_id==detection.track_id),None)
                posture=next((p for p in judgment.postures if p.track_id==detection.track_id),None)
                unresolved=(kind=="ppe" and ppe is not None and any(v==PpeState.UNKNOWN for v in ppe.states.values())) or (kind=="fall" and state=="Unknown")
                distance_observations=judgment.prediction_trace.get('distance_policy',{}).get('observations',[])
                distance_matches=[o for o in distance_observations if o['track_id']==detection.track_id and o['class_name']==detection.class_name]
                metadata['distance_policy_observations']=distance_matches
                metadata['distance_unknown_evidence_candidate']=bool(self.settings.save_unknown and any(o['unknown_evidence_candidate'] for o in distance_matches))
                unresolved=unresolved or metadata['distance_unknown_evidence_candidate']
                metadata.update({"review_status":"pending_human_review" if unresolved else "unreviewed",
                    "training_candidate":bool(unresolved or kind=='diagnostic'),"ground_truth_label":None,"event_link_status":"unlinked",
                    "unknown_reasons":ppe.unknown_reasons if kind=="ppe" and ppe else list(posture.unknown_reasons) if kind=="fall" and posture else [],
                    "detection_metadata":detection.metadata or {},"model_versions":judgment.model_versions,
                    "pose_metadata":posture.pose_metadata if kind=="fall" and posture else {},
                    "unsupported_object_classes":judgment.unsupported_object_classes,
                    "unsupported_ppe_states":judgment.unsupported_ppe_states})
                event_ids=[e['event_id'] for e in linked]
                if event_ids:metadata.update(event_link_status='linked',event_ids=event_ids)
                record={"detection_id":identifier,"correlation_id":correlation,"camera_id":frame.camera_id,
                    "roi_id":roi_id,"track_id":detection.track_id,"detection_type":kind,"state":state,
                    "confidence":confidence,"frame_time":frame.captured_at.isoformat(),"frame_sequence":frame.sequence,
                    "image_path":image_path,"event_id":event_ids[0] if event_ids else None,"metadata":metadata}
                if self.settings.record_links:
                    db.execute("INSERT INTO detection_records VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (identifier,correlation,frame.camera_id,roi_id,detection.track_id,kind,state,confidence,
                         record["frame_time"],frame.sequence,image_path,record['event_id'],json.dumps(metadata,ensure_ascii=False,allow_nan=False)))
                    for event_id in event_ids:db.execute('INSERT OR IGNORE INTO detection_event_links VALUES(?,?)',(identifier,event_id))
                db.execute("INSERT OR REPLACE INTO detection_save_history VALUES(?,?,?)",(scope,state,now))
                if kind=='diagnostic':db.execute('INSERT INTO diagnostic_capture_count VALUES(?,1) ON CONFLICT(camera_id) DO UPDATE SET count=count+1',(frame.camera_id,))
                saved.append(record)
        return saved

    def get(self,detection_id):
        with self._db() as db:
            row=db.execute("SELECT * FROM detection_records WHERE detection_id=?",(detection_id,)).fetchone()
            if row is None:raise KeyError(detection_id)
            return dict(row)

    def get_frame(self,frame_id):
        with self._db() as db:
            row=db.execute('SELECT * FROM detection_frames WHERE frame_id=?',(frame_id,)).fetchone()
            if row is None:raise KeyError(frame_id)
            return dict(row)

    def link_existing_event(self,detection_id,event_id,event_store):
        if not self.settings.record_links:raise ValueError("link recording is disabled")
        event=event_store.get(event_id)  # proves it exists; never creates an Event
        with self._lock,self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM detection_records WHERE detection_id=?",(detection_id,)).fetchone()
            if row is None:raise KeyError(detection_id)
            kind=row["detection_type"]
            if kind=='diagnostic':raise ValueError('diagnostic frames cannot link to events')
            if kind=="fall" and row["state"]=="Unknown":raise ValueError("Unknown review candidate cannot link to a confirmed Fall event")
            valid_type=(event.event_type.startswith("ppe_") if kind=="ppe" else
                        event.event_type=={"roi_person":"person","forklift":"forklift","fall":"fall_confirmed"}[kind])
            if (event.camera_id!=row["camera_id"] or event.track_id!=row["track_id"] or not valid_type
                    or (row["roi_id"] is not None and event.roi_id!=row["roi_id"])):
                raise ValueError("event does not match detection camera/ROI/track/type")
            if (event.occurred_at.tzinfo is None or
                    abs((event.occurred_at-datetime.fromisoformat(row["frame_time"])).total_seconds())>self.settings.cooldown_seconds
                    or ("frame_sequence" in event.metadata and event.metadata["frame_sequence"]!=row["frame_sequence"])):
                raise ValueError("event does not match detection frame/time window")
            if row["event_id"] not in (None,event_id):raise ValueError("detection is already linked to another event")
            metadata=json.loads(row["metadata_json"]);metadata["event_link_status"]="linked"
            db.execute("UPDATE detection_records SET event_id=?,metadata_json=? WHERE detection_id=?",
                (event_id,json.dumps(metadata,ensure_ascii=False,allow_nan=False),detection_id))
