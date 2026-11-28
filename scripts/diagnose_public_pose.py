"""Subject-1 diagnostic: actual raw pose, original gates, overlays, no threshold tuning."""
from collections import Counter
from dataclasses import asdict,replace
from datetime import datetime,timedelta,timezone
import hashlib,json,math
from pathlib import Path
import cv2,numpy as np
from edge_vision.domain import Frame
from edge_vision.field_capture import frame_as_jpeg
from edge_vision.object_detection import YoloObjectDetector
from edge_vision.safety_models import CpuPoseDetector
from edge_vision.safety_pipelines import CandidateFallRunner,FallPipeline
from edge_vision.experimental_pose import ExperimentalPoseClassifier,ExperimentalCandidateSelector,PosePolicy
from edge_vision.tracking import IoUTracker,box_iou

root=Path('analysis/public_pose_stage_diagnostic_20261005');root.mkdir(exist_ok=False)
data=Path('data/public_video_smoke_gmdcsa24_20261005_approved/subject_1')
objects=YoloObjectDetector(Path('models/person_forklift_combined.onnx'))
pose=CpuPoseDetector(Path('onvision-main/backend/app/vision_ai/models/yolo26n-pose.onnx'),confidence=.6)
origin=datetime(2026,10,5,tzinfo=timezone.utc);references={'ADL/11':(0,.8),'ADL/15':(0,.5),'Fall/03':None,'Fall/05':(0,.8)}
reports=[]
try:
 for path in sorted(data.glob('*/*.mp4')):
    key=path.relative_to(data).with_suffix('').as_posix();ref=references[key];out=root/key.replace('/','_');out.mkdir()
    reference=lambda f,d:ref is not None and ref[0]<=f.captured_at.timestamp()-origin.timestamp()<=ref[1]
    classifier=ExperimentalPoseClassifier(PosePolicy(.6,.08,2,2,.85,.8,.4,.35,.7,.25,1,.25,.6,.3,.85,.7,.2),camera_motion_check=lambda f:False,reference_is_upright=reference)
    selector=ExperimentalCandidateSelector(probe_seconds=1,motion_rate=1,hold_seconds=.1,maximum_gap_seconds=2,force_probe=reference)
    pipeline=FallPipeline(posture_classifier=classifier,lying_seconds=2,maximum_gap_seconds=2)
    class Cached:
        values=[]
        def infer(self,f):return self.values
    cached=Cached();runner=CandidateFallRunner(cached,pipeline,minimum_overlap=.5);tracker=IoUTracker('offline-video')
    capture=cv2.VideoCapture(str(path));fps=capture.get(cv2.CAP_PROP_FPS);count=int(capture.get(cv2.CAP_PROP_FRAME_COUNT));next_sample=0;index=0;stats=Counter();frames=[];sheets=[]
    anchors=[count/fps*v for v in (0,.15,.3,.45,.65,.9)];anchor_pos=0
    with (out/'frames.jsonl').open('x',encoding='utf-8') as log:
     while True:
      ok,bgr=capture.read()
      if not ok:break
      sequence=index;index+=1;seconds=capture.get(cv2.CAP_PROP_POS_MSEC)/1000
      if seconds+1e-9<next_sample:continue
      next_sample=(math.floor(seconds*5)+1)/5
      rgb=cv2.cvtColor(bgr,cv2.COLOR_BGR2RGB);h,w=rgb.shape[:2]
      frame=Frame('offline-video',sequence,origin+timedelta(seconds=seconds),rgb.tobytes(),w,h,'rgb24')
      jpeg=frame_as_jpeg(frame);tracked=tracker.update(objects.infer(replace(frame,payload=jpeg,codec='mjpeg')));persons=[d for d in tracked if d.class_name=='person']
      image=cv2.imdecode(np.frombuffer(jpeg,np.uint8),cv2.IMREAD_COLOR);tensor,ratio,px,py=pose._preprocess(image)
      raw=pose._session.run([pose._output_name],{pose._input_name:tensor})[0];decoded=pose.decode(raw,image.shape[:2],ratio,px,py);cached.values=decoded
      selected=selector(frame,persons);pipeline.observe_tracks(frame,persons)
      history_before={k[1]:v.copy() for k,v in classifier._tracks.items()};fall=runner.process(frame,selected)
      associations=[{'pose':j,'ious':{p.track_id:box_iou(p.box,d.box) for p in selected},'owners':[p.track_id for p in selected if box_iou(p.box,d.box)>=.5]} for j,d in enumerate(decoded)]
      stats['frames']+=1;stats['no_person']+=not bool(persons);stats['pose_available_without_person']+=bool(decoded) and not persons
      stats['selected_persons']+=len(selected);stats['associated_poses']+=len(fall);stats['not_probed_persons']+=len(persons)-len(selected)
      stats['selected_without_association']+=len(selected)-len(fall)
      for result in fall:
       stats[result.posture.value]+=1
       for reason in result.unknown_reasons:stats[reason]+=1
      entry={'seconds':seconds,'sequence':sequence,'persons':[asdict(p) for p in persons],'selected_track_ids':[p.track_id for p in selected],
        'raw_shape':list(raw.shape),'letterbox':{'ratio':ratio,'pad_x':px,'pad_y':py,'source_width':w,'source_height':h},
        'raw_top_rows':[row.tolist() for row in raw[0] if row[4]>=.2][:5],'poses':[asdict(p) for p in decoded],
        'associations':associations,'fall':[asdict(f) for f in fall],'history_before':history_before,'history_after':{k[1]:v.copy() for k,v in classifier._tracks.items()}}
      log.write(json.dumps(entry,ensure_ascii=False)+'\n');frames.append(entry)
      if anchor_pos<len(anchors) and seconds>=anchors[anchor_pos]:
       for person in persons:
        box=person.box;cv2.rectangle(image,(int(box.x1*w),int(box.y1*h)),(int(box.x2*w),int(box.y2*h)),(0,0,255),2)
        cv2.putText(image,person.track_id,(int(box.x1*w),max(15,int(box.y1*h))),cv2.FONT_HERSHEY_SIMPLEX,.5,(0,0,255),1)
       for detection in decoded:
        box=detection.box;cv2.rectangle(image,(int(box.x1*w),int(box.y1*h)),(int(box.x2*w),int(box.y2*h)),(0,255,0),2)
        points=detection.metadata['keypoints']
        for a,b in ((5,6),(5,11),(6,12),(11,12),(11,13),(13,15),(12,14),(14,16)):
         if points[a][2]>=.6 and points[b][2]>=.6:cv2.line(image,(int(points[a][0]*w),int(points[a][1]*h)),(int(points[b][0]*w),int(points[b][1]*h)),(0,255,255),2)
        for i,(x,y,c) in enumerate(points):
         cv2.circle(image,(int(x*w),int(y*h)),3,(0,255,0) if c>=.6 else (255,0,255),-1)
       canvas=np.full((212,320,3),245,np.uint8);canvas[:180]=cv2.resize(image,(320,180));cv2.putText(canvas,f'{key} t={seconds:.2f} obj={len(persons)} pose={len(decoded)}',(2,200),cv2.FONT_HERSHEY_SIMPLEX,.4,(0,0,0),1);sheets.append(canvas);anchor_pos+=1
    capture.release();cv2.imwrite(str(out/'overlay.jpg'),np.hstack(sheets));reports.append({'clip':key,'stats':dict(stats)})
    print(json.dumps(reports[-1]),flush=True)
 (root/'summary.json').write_text(json.dumps(reports,indent=2))
finally:objects.close();pose.close()
