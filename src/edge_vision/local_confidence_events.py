"""Only local SQLite observations. No MQTT, relay, outbox or alarm dependencies."""
import json,threading,uuid,math
from .events import Event,SqliteEventStore
from .safety_pipelines import PpeState
from .confidence_policy import frame_identity

class LocalConfidenceEvents:
    def __init__(self,policy,path):
        self.policy=policy;self.store=SqliteEventStore(path);self._lock=threading.RLock()
        with self.store._connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS confidence_event_state(scope TEXT PRIMARY KEY,signature TEXT,last_alarm REAL,first_seen REAL,last_seen REAL)')
            db.execute('CREATE TABLE IF NOT EXISTS confidence_event_frames(event_id TEXT PRIMARY KEY,frame_id TEXT NOT NULL)')
            db.execute('CREATE INDEX IF NOT EXISTS confidence_frame_lookup ON confidence_event_frames(frame_id)')

    def _signals(self,judgment):
        persons={d.track_id:d for d in judgment.objects if d.class_name=='person' and d.track_id is not None}
        for d in judgment.objects:
            if d.track_id is None or d.class_name not in ('person','forklift'):continue
            for roi in sorted(set((d.metadata or {}).get('roi_ids',[]))) or ['camera']:
                yield d.class_name,d,roi,d.confidence,'object_detection',d.class_name,('roi_person' if d.class_name=='person' else 'forklift')
        for p in judgment.ppe:
            d=persons.get(p.track_id)
            if d is None:continue
            for item,state in p.states.items():
                if state!=PpeState.NOT_WORN or p.confidences.get(item) is None:continue
                score=min(d.confidence,p.confidences[item])
                for roi in sorted(set((d.metadata or {}).get('roi_ids',[]))) or ['camera']:
                    yield f'ppe_not_worn:{item}',d,roi,score,'minimum_person_and_known_not_worn_item_confidence',state.value,'ppe'
        for p in judgment.postures:
            d=persons.get(p.track_id)
            if not p.confirmed or d is None or p.posture.value not in ('Falling','Lying'):continue
            for roi in sorted(set((d.metadata or {}).get('roi_ids',[]))) or ['camera']:
                yield 'fall_confirmed',d,roi,d.confidence,'person_detection_not_fall_probability',p.posture.value,'fall'

    def process(self,frame,judgment):
        if not self.policy.local_events_enabled:return []
        if frame.camera_id!=judgment.camera_id or frame.sequence!=judgment.frame_sequence or frame.captured_at.tzinfo is None:
            raise ValueError('local event frame identity mismatch')
        now=frame.captured_at.timestamp();results=[];active=set();fid=frame_identity(frame)
        # A skipped PPE sample neither confirms nor clears an ongoing observation.
        # Leaving the ROI or losing the track still interrupts persistence.
        unsampled = set()
        if judgment.ppe_rate_limited:
            unsampled = {(roi, d.track_id) for d in judgment.objects if d.class_name == 'person'
                         for roi in ((d.metadata or {}).get('roi_ids') or ['camera'])}
        with self._lock,self.store._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            for p in judgment.ppe:
                for item,state in p.states.items():
                    if state!=PpeState.WORN:continue
                    for row in db.execute('SELECT scope FROM confidence_event_state').fetchall():
                        key=json.loads(row['scope'])
                        if key[0]==frame.camera_id and key[2]==p.track_id and key[3]==f'ppe_not_worn:{item}':
                            db.execute('UPDATE confidence_event_state SET signature=?,first_seen=NULL WHERE scope=?',(state.value,row['scope']))
            for kind,d,roi,score,basis,signature,source_kind in self._signals(judgment):
                if score is None or not math.isfinite(score) or not 0<=score<=1 or score<self.policy.event_min_confidence:continue
                scope=json.dumps([frame.camera_id,roi,d.track_id,kind]);active.add(scope)
                old=db.execute('SELECT * FROM confidence_event_state WHERE scope=?',(scope,)).fetchone()
                first=now if old is None or old['first_seen'] is None or (old['last_seen'] is not None and now-old['last_seen']>2) else old['first_seen']
                last=old['last_alarm'] if old else None
                due=last is None or now-last>=self.policy.event_cooldown_seconds or (source_kind=='ppe' and old and old['signature']==PpeState.WORN.value and now-last>=self.policy.event_minimum_interval_seconds)
                if now-first>=self.policy.event_persistence_seconds and due:
                    metadata={'alarm_eligible':False,'delivery':'local_sqlite_only','validation_status':judgment.validation_status,
                        'confidence_basis':basis,'event_min_confidence':self.policy.event_min_confidence,'frame_id':fid,
                        'frame_sequence':frame.sequence,'source_detection_type':source_kind,'box':{'x1':d.box.x1,'y1':d.box.y1,'x2':d.box.x2,'y2':d.box.y2},
                        'model_versions':judgment.model_versions,'state':signature}
                    event=Event(str(uuid.uuid4()),frame.camera_id,roi,'confidence-'+kind,kind,frame.captured_at,score,d.track_id,metadata=metadata)
                    db.execute('INSERT INTO events(event_id,camera_id,roi_id,rule_id,event_type,occurred_at,confidence,track_id,status,metadata_json) VALUES(?,?,?,?,?,?,?,?,?,?)',
                        (event.event_id,event.camera_id,roi,event.rule_id,kind,event.occurred_at.isoformat(),score,d.track_id,event.status.value,json.dumps(metadata,ensure_ascii=False)))
                    db.execute('INSERT INTO confidence_event_frames VALUES(?,?)',(event.event_id,fid))
                    results.append({'event_id':event.event_id,'event_type':kind,'camera_id':frame.camera_id,'roi_id':roi,'track_id':d.track_id,
                        'confidence':score,'occurred_at':frame.captured_at.isoformat(),'metadata':metadata});last=now
                db.execute('INSERT OR REPLACE INTO confidence_event_state VALUES(?,?,?,?,?)',(scope,signature,last,first,now))
            for row in db.execute('SELECT scope FROM confidence_event_state').fetchall():
                key = json.loads(row['scope'])
                if key[0] != frame.camera_id or row['scope'] in active:
                    continue
                if key[3].startswith('ppe_not_worn:') and (key[1], key[2]) in unsampled:
                    continue
                db.execute('UPDATE confidence_event_state SET first_seen=NULL,last_seen=? WHERE scope=?',(now,row['scope']))
        return results

    def attach_assets(self,frame_id,assets):
        with self._lock,self.store._connection() as db:
            for row in db.execute('SELECT e.event_id,e.metadata_json FROM events e JOIN confidence_event_frames f ON f.event_id=e.event_id WHERE f.frame_id=?',(frame_id,)).fetchall():
                metadata=json.loads(row['metadata_json'])
                if metadata.get('frame_id')!=frame_id:continue
                metadata['frame_assets']=assets
                if assets.get('annotated_path') or assets.get('raw_path'):metadata['evidence_image']=assets.get('annotated_path') or assets['raw_path']
                db.execute('UPDATE events SET metadata_json=? WHERE event_id=?',(json.dumps(metadata,ensure_ascii=False),row['event_id']))
