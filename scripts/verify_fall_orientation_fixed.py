"""Frozen S2/S3 diagnostic, no threshold selection or model training."""
from collections import Counter
from dataclasses import replace,asdict
from datetime import datetime,timedelta,timezone
from pathlib import Path
import json,time,math
import cv2
from edge_vision.domain import Frame
from edge_vision.field_capture import frame_as_jpeg
from edge_vision.experimental_pose import ExperimentalPoseClassifier,PosePolicy
from edge_vision.scene_stability import BackgroundStability
from edge_vision.safety_models import CpuPoseDetector
from edge_vision.object_detection import YoloObjectDetector
from edge_vision.safety_pipelines import FallPipeline,CandidateFallRunner
from edge_vision.tracking import IoUTracker

root=Path('data/public_video_smoke_gmdcsa24_20261005_approved')
out=Path('analysis/fall_orientation_fixed_s2s3_20261005');out.mkdir(exist_ok=False)
refs={'subject_2/ADL/04':(0,.4),'subject_2/ADL/09':(0,1.2),'subject_2/Fall/07':(0,.3),'subject_2/Fall/09':(0,.4),
      'subject_3/ADL/05':(.7,1.8),'subject_3/ADL/07':(0,.3),'subject_3/Fall/03':(0,.6),'subject_3/Fall/16':(0,.4)}
origin=datetime(2026,10,5,tzinfo=timezone.utc)
pose=CpuPoseDetector(Path('onvision-main/backend/app/vision_ai/models/yolo26n-pose.onnx'),confidence=.6)
objects=YoloObjectDetector(Path('models/person_forklift_combined.onnx'));reports=[]
class Cache:
    values=[]
    def infer(self,f):return self.values
try:
 for key,reference in refs.items():
  cap=cv2.VideoCapture(str(root/(key+'.mp4')));scene=BackgroundStability();cache=Cache();tracker=IoUTracker('pose')
  variants=[]
  for temporal in (False,True):
   classifier=ExperimentalPoseClassifier(PosePolicy(.6,.08,2,2,.85,.8,.4,.35,.7,.25,1,.25,.6,.3,.85,.7,.2),
     camera_motion_check=lambda f:False,reference_is_upright=lambda f,d:reference[0]<=f.captured_at.timestamp()-origin.timestamp()<=reference[1],
     scene_stability_check=lambda f:scene.latest,temporal_descent=True,orientation_lying=temporal)
   pipe=FallPipeline(posture_classifier=classifier,lying_seconds=2,maximum_gap_seconds=2)
   variants.append((pipe,CandidateFallRunner(cache,pipe,minimum_overlap=.5),Counter()))
  rows=[];stats=Counter();next_sample=0;index=0;pose_seconds=0
  try:
   while True:
    ok,bgr=cap.read()
    if not ok:break
    sequence=index;index+=1;t=cap.get(cv2.CAP_PROP_POS_MSEC)/1000
    if t+1e-9<next_sample:continue
    next_sample=(math.floor(t*5)+1)/5;rgb=cv2.cvtColor(bgr,cv2.COLOR_BGR2RGB)
    f=Frame('diagnostic',sequence,origin+timedelta(seconds=t),rgb.tobytes(),rgb.shape[1],rgb.shape[0],'rgb24')
    start=time.perf_counter();cache.values=pose.infer(f);pose_seconds+=time.perf_counter()-start
    detected=[d for d in objects.infer(replace(f,payload=frame_as_jpeg(f),codec='mjpeg')) if d.class_name=='person'];persons=tracker.update(cache.values)
    scene.observe(bgr,[d.box for d in cache.values+detected]);stats['sampled_frames']+=1
    stats['person_model_missing']+=not bool(detected);stats['pose_available_when_person_missing']+=not bool(detected) and bool(cache.values)
    stats['pose_missing']+=not bool(cache.values);stats['background_'+scene.last_metrics['status']]+=1
    result_sets=[]
    for pipe,runner,counts in variants:
     pipe.observe_tracks(f,persons);results=runner.process(f,persons)
     for r in results:
      counts[r.posture.value]+=1;counts['confirmed_frames']+=r.confirmed;counts['descent_candidate_frames']+=pipe.classify.last_descent_candidate
      for reason in r.unknown_reasons:counts[reason]+=1
     result_sets.append([{'track':r.track_id,'posture':r.posture.value,'confirmed':r.confirmed,'reasons':r.unknown_reasons} for r in results])
    rows.append({'seconds':t,'sequence':sequence,'width':f.width,'height':f.height,'poses':[asdict(d) for d in cache.values],'person_count':len(detected),'pose_count':len(cache.values),'background':scene.last_metrics,'height_gate':result_sets[0],'orientation_lying':result_sets[1]})
  finally:cap.release()
  report={'clip':key,'stats':dict(stats),'height_gate':dict(variants[0][2]),'orientation_lying':dict(variants[1][2]),'pose_seconds':pose_seconds,
   'scope':'pose-only dense proposals experimental; frozen S2/S3 diagnostics, previously inspected, not independent acceptance; upright window explicit oracle'}
  reports.append(report);(out/(key.replace('/','_')+'.json')).write_text(json.dumps(rows,indent=2));print(json.dumps(report))
finally:pose.close();objects.close()
(out/'summary.json').write_text(json.dumps(reports,indent=2))
