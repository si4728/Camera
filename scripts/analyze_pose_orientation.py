"""Replay already computed real Subject-1 poses; isolate proposal/probe/geometry gates."""
from collections import Counter
from datetime import datetime,timedelta,timezone
import json,math,time
import cv2
from edge_vision.scene_stability import BackgroundStability
from pathlib import Path
from edge_vision.domain import Frame
from edge_vision.inference import Detection,BoundingBox
from edge_vision.experimental_pose import ExperimentalPoseClassifier,ExperimentalCandidateSelector,PosePolicy
from edge_vision.safety_pipelines import FallPipeline,CandidateFallRunner
from edge_vision.tracking import IoUTracker

root=Path('analysis/public_pose_stage_diagnostic_20261005');output=Path('analysis/public_pose_orientation_lying_20261005');output.mkdir(exist_ok=False)
refs={'ADL_11':(0,.8),'ADL_15':(0,.5),'Fall_03':None,'Fall_05':(0,.8)};origin=datetime(2026,10,5,tzinfo=timezone.utc)
reports=[]
def point(points,a,b,w,h):return ((points[a][0]+points[b][0])*w/2,(points[a][1]+points[b][1])*h/2)
def sub(a,b):return(a[0]-b[0],a[1]-b[1])
def norm(v):return math.hypot(*v)
def align(a,b):return sum(x*y for x,y in zip(a,b))/max(norm(a)*norm(b),1e-9)
for folder in sorted(p for p in root.iterdir() if p.is_dir()):
 entries=[json.loads(l) for l in (folder/'frames.jsonl').read_text().splitlines()];reference=refs[folder.name]
 for temporal_mode in (False,True):
  stable_mode=True
  dense=True;scene=BackgroundStability();capture=cv2.VideoCapture(str(Path('data/public_video_smoke_gmdcsa24_20261005_approved/subject_1')/folder.name.split('_')[0]/(folder.name.split('_')[1]+'.mp4')))
  classifier=ExperimentalPoseClassifier(PosePolicy(.6,.08,2,2,.85,.8,.4,.35,.7,.25,1,.25,.6,.3,.85,.7,.2),camera_motion_check=lambda f:False,reference_is_upright=lambda f,d:reference is not None and reference[0]<=f.captured_at.timestamp()-origin.timestamp()<=reference[1],scene_stability_check=(lambda f:scene.latest) if stable_mode else None,temporal_descent=True,orientation_lying=temporal_mode)
  pipeline=FallPipeline(posture_classifier=classifier,lying_seconds=2,maximum_gap_seconds=2)
  selector=ExperimentalCandidateSelector(probe_seconds=1,motion_rate=1,hold_seconds=.1,maximum_gap_seconds=2,force_probe=lambda f,d:dense or (reference is not None and reference[0]<=f.captured_at.timestamp()-origin.timestamp()<=reference[1]))
  class Cache:
   values=[]
   def infer(self,f):return self.values
  cache=Cache();runner=CandidateFallRunner(cache,pipeline,minimum_overlap=.5);tracker=IoUTracker('pose');stats=Counter();rows=[];trackids=set()
  for entry in entries:
   width=entry['letterbox']['source_width'];height=entry['letterbox']['source_height'];now=origin.timestamp()+entry['seconds']
   f=Frame('offline-video',entry['sequence'],origin+timedelta(seconds=entry['seconds']),b'',width,height,'unused')
   cache.values=[Detection(p['class_name'],p['confidence'],BoundingBox(**p['box']),None,p['metadata']) for p in entry['poses']]
   while int(capture.get(cv2.CAP_PROP_POS_FRAMES))<=entry['sequence']:
    ok,bgr=capture.read()
    if not ok:raise RuntimeError('source frame unavailable')
   scene.observe(bgr,[d.box for d in cache.values]);stats['background_'+scene.last_metrics['status']]+=1
   persons=tracker.update(cache.values);trackids.update(p.track_id for p in persons);pipeline.observe_tracks(f,persons)
   selected=selector(f,persons);before={k[1]:v.copy() for k,v in classifier._tracks.items()};results=runner.process(f,selected)
   geometries=[]
   for result in results:
    stats[result.posture.value]+=1;stats['confirmed_frames']+=result.confirmed;stats['descent_candidate_frames']+=classifier.last_descent_candidate
    for reason in result.unknown_reasons:stats[reason]+=1
    prev=before.get(result.track_id);pts=result.pose_metadata.get('keypoints')
    if prev and pts:
     sh,hip,knee,ankle=[point(pts,a,b,width,height) for a,b in ((5,6),(11,12),(13,14),(15,16))]
     leg=sub(ankle,hip);torso=sub(hip,sh);upper=sub(knee,hip);lower=sub(ankle,knee);axis=prev['axis'];length=prev['length'];dt=now-prev['time']
     h=sum(x*y for x,y in zip(leg,axis))/norm(axis)/length;hipmove=sub(hip,prev['hip']);footmove=sub(ankle,prev['last_ankle'])
     speed=(prev['height']-h)/max(dt,1e-8);drift=norm(sub(ankle,prev['ankle']))/length
     geometries.append({'track':result.track_id,'state':result.posture.value,'reason':result.unknown_reasons,'dt':dt,'foot_drift':drift,'foot_limit':.25,'hip_height':h,'descent_speed':speed,'speed_limit':1,'leg_alignment':align(upper,lower),'torso_leg_alignment':align(torso,leg),'support_axis_alignment':align(leg,axis),'coupled_motion_alignment':align(hipmove,footmove)})
   rows.append({'t':entry['seconds'],'background':scene.last_metrics,'descent_candidate':classifier.last_descent_candidate,'candidate_reason':classifier.last_candidate_reason,'person_track_ids':[p.track_id for p in persons],'selected':[p.track_id for p in selected],'geometry':geometries,'results':[{'track':r.track_id,'posture':r.posture.value,'confirmed':r.confirmed,'reason':r.unknown_reasons} for r in results]})
  capture.release();name=folder.name+('_orientation' if temporal_mode else '_height_gate');(output/(name+'.json')).write_text(json.dumps(rows,indent=2))
  r={'clip':folder.name,'variant':'temporal + horizontal torso and legs' if temporal_mode else 'temporal + original height gate','unique_tracks':len(trackids),'states':dict(stats)};reports.append(r);print(json.dumps(r))
(output/'summary.json').write_text(json.dumps(reports,indent=2))
