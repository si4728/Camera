"""Review candidates only; no GT labels, training, thresholds/config changes or new capture."""
from dataclasses import asdict
from datetime import datetime,timezone
import hashlib,json
from pathlib import Path
import cv2,numpy as np
from edge_vision.domain import Frame
from edge_vision.object_detection import YoloObjectDetector
from edge_vision.safety_models import CpuPoseDetector

output=Path('analysis/drum_person_diagnostic_20261005_run2');output.mkdir(exist_ok=False)
sources=[Path('artifacts/hardware_test_20261005/camera1_snapshot.jpg'),Path('analysis/existing_test_source_approved_probe_20261005/first_frame.jpg')]
models={320:YoloObjectDetector(Path('models/person_forklift_combined.onnx'),input_size=320)}
unsupported={}
try:models[640]=YoloObjectDetector(Path('models/person_forklift_combined.onnx'),input_size=640)
except ValueError as error:unsupported['640']=str(error)
pose=CpuPoseDetector(Path('onvision-main/backend/app/vision_ai/models/yolo26n-pose.onnx'),confidence=.6)
reports=[]
try:
 for index,source in enumerate(sources):
    payload=source.read_bytes();image=cv2.imdecode(np.frombuffer(payload,np.uint8),cv2.IMREAD_COLOR);h,w=image.shape[:2]
    frame=Frame('camera1',index,datetime.now(timezone.utc),payload,w,h,'mjpeg');(output/f'full_frame_{index}.jpg').write_bytes(payload)
    predictions={};candidates=[];overlay=image.copy()
    for size,model in models.items():
     detections=model.infer(frame);predictions[str(size)]=[asdict(d) for d in detections]
     for number,d in enumerate(detections):
      if d.class_name!='person':continue
      b=d.box;x1,y1,x2,y2=int(b.x1*w),int(b.y1*h),int(b.x2*w),int(b.y2*h)
      color=(0,0,255) if size==320 else (0,255,0)
      cv2.rectangle(overlay,(x1,y1),(x2,y2),color,2);cv2.putText(overlay,f'{size}/{number} person {d.confidence:.3f}',(x1,max(15,y1)),cv2.FONT_HERSHEY_SIMPLEX,.5,color,1)
      crop=f'crop_{index}_{size}_{number}.jpg';cv2.imwrite(str(output/crop),image[y1:y2,x1:x2])
      candidates.append({'id':f'frame{index}-{size}-{number}','crop':crop,'source_frame':f'full_frame_{index}.jpg','box':asdict(b),'confidence':d.confidence,
        'box_pixels':[x1,y1,x2,y2],'height_pixels':y2-y1,'input_size':size,'review_status':'pending_human_review','expected_entity':None,'person_ground_truth':None})
    cv2.imwrite(str(output/f'overlay_{index}.jpg'),overlay)
    report={'source':str(source),'sha256':hashlib.sha256(payload).hexdigest(),'width':w,'height':h,'model_predictions':predictions,
        'pose_positive_person_proposals':[asdict(d) for d in pose.infer(frame)],'candidates':candidates,'full_frame_person_annotation_required':True,
        'training_performed':False,'automatic_empty_labels_created':False,'operating_defaults_changed':False,'unsupported_input_sizes':unsupported}
    reports.append(report);print(json.dumps({'frame':index,'person_counts':{k:sum(d['class_name']=='person' for d in v) for k,v in predictions.items()},'scores':{k:[round(d['confidence'],3) for d in v if d['class_name']=='person'] for k,v in predictions.items()},'pose_persons':len(report['pose_positive_person_proposals'])}))
 (output/'review_manifest.json').write_text(json.dumps(reports,ensure_ascii=False,indent=2))
finally:
 for model in models.values():model.close()
 pose.close()
