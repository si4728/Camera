"""Same cached real outputs before/after bounded existing-track Pose support. No inference."""
from collections import Counter
from datetime import datetime,timedelta,timezone
from pathlib import Path
from dataclasses import asdict
import json,time
from edge_vision.domain import Frame
from edge_vision.inference import Detection,BoundingBox
from edge_vision.pose_continuity import PoseContinuityBridge
from edge_vision.experimental_pose import ExperimentalPoseClassifier,PosePolicy
from edge_vision.safety_pipelines import FallPipeline,CandidateFallRunner

out=Path('analysis/pose_continuity_cached_20261005_final');out.mkdir(exist_ok=False);reports=[]
refs={'subject_1_ADL_11':(0,.8),'subject_1_ADL_15':(0,.5),'subject_1_Fall_03':None,'subject_1_Fall_05':(0,.8),
 'subject_2_ADL_04':(0,.4),'subject_2_ADL_09':(0,1.2),'subject_2_Fall_07':(0,.3),'subject_2_Fall_09':(0,.4),
 'subject_3_ADL_05':(.7,1.8),'subject_3_ADL_07':(0,.3),'subject_3_Fall_03':(0,.6),'subject_3_Fall_16':(0,.4)}
origin=datetime(2026,10,5,tzinfo=timezone.utc)
def det(v):return Detection(v['class_name'],v['confidence'],BoundingBox(**v['box']),v['track_id'],v['metadata'])
class Cache:
 values=[]
 def infer(self,f):return self.values
for key,ref in refs.items():
 if key.startswith('subject_1'):
  folder=key.replace('subject_1_','');raw=[json.loads(x) for x in (Path('analysis/public_pose_stage_diagnostic_20261005')/folder/'frames.jsonl').read_text().splitlines()]
  backgrounds=json.loads((Path('analysis/public_pose_orientation_lying_20261005')/(folder+'_orientation.json')).read_text())
  entries=[{'seconds':e['seconds'],'sequence':e['sequence'],'width':e['letterbox']['source_width'],'height':e['letterbox']['source_height'],'poses':e['poses'],'persons':e['persons'],'background':b['background']} for e,b in zip(raw,backgrounds)]
 else:
  raw=json.loads((Path('analysis/fall_orientation_fixed_s2s3_20261005')/(key+'.json')).read_text())
  original=[json.loads(x) for x in (Path('analysis/public_video_judgment_20261005')/key/'frames.jsonl').read_text().splitlines()]
  persons={x['judgment']['frame_sequence']:[d for d in x['judgment']['objects'] if d['class_name']=='person'] for x in original}
  entries=[{**e,'persons':persons[e['sequence']]} for e in raw]
 for enabled in (False,True):
  scene=[None];cache=Cache();bridge=PoseContinuityBridge();stats=Counter();rows=[];cpu=0
  c=ExperimentalPoseClassifier(PosePolicy(.6,.08,2,2,.85,.8,.4,.35,.7,.25,1,.25,.6,.3,.85,.7,.2),camera_motion_check=lambda f:False,
    reference_is_upright=lambda f,d:ref is not None and ref[0]<=f.captured_at.timestamp()-origin.timestamp()<=ref[1],
    scene_stability_check=lambda f:scene[0],temporal_descent=True,orientation_lying=True)
  pipe=FallPipeline(posture_classifier=c,lying_seconds=2,maximum_gap_seconds=2);runner=CandidateFallRunner(cache,pipe,minimum_overlap=.5)
  for e in entries:
   f=Frame(key,e['sequence'],origin+timedelta(seconds=e['seconds']),b'',e['width'],e['height'],'unused')
   scene[0]=True if e['background']['status']=='stable' else False if e['background']['status']=='moving' else None
   persons=[det(d) for d in e['persons']];cache.values=[det(d) for d in e['poses']]
   start=time.process_time();support=bridge.update(f,persons,cache.values) if enabled else [];cpu+=time.process_time()-start
   all_persons=persons+support;pipe.observe_tracks(f,all_persons);results=runner.process(f,all_persons)
   stats['sampled_frames']+=1;stats['person_missing_frames']+=not bool(persons);stats['fallback_supported_frames']+=bool(support)
   for r in results:stats[r.posture.value]+=1;stats['confirmed_frames']+=r.confirmed
   for reason in bridge.last_rejections:stats['rejected_'+reason]+=1
   rows.append({'seconds':e['seconds'],'primary_track_ids':[p.track_id for p in persons],'continuity':[asdict(p) for p in support],
    'results':[asdict(r) for r in results],'rejections':bridge.last_rejections})
  variant='bounded_fallback' if enabled else 'person_gate';report={'clip':key,'variant':variant,'stats':dict(stats),'bridge_cpu_seconds':cpu}
  (out/(key+'_'+variant+'.json')).write_text(json.dumps(rows,indent=2));reports.append(report);print(json.dumps(report))
(out/'summary.json').write_text(json.dumps(reports,indent=2))
