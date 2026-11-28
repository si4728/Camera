"""Local-file replay only. No stream supervisor, Event store, or device client."""
import argparse
from collections import Counter
from dataclasses import replace,asdict
from datetime import datetime,timedelta,timezone
import hashlib
import json
import math
from pathlib import Path
import time

import cv2

from .config import JsonConfigStore
from .domain import Frame
from .field_capture import frame_as_jpeg
from .experimental_pose import PosePolicy,ExperimentalPoseClassifier,ExperimentalCandidateSelector
from .inference import PolygonRoi,filter_by_rois
from .object_detection import YoloObjectDetector
from .roi_config import JsonRoiStore
from .safety_models import CpuPpeDetector,CpuPoseDetector,PPE_LABELS
from .safety_pipelines import PpePipeline,FallPipeline,CandidateFallRunner
from .tracking import IoUTracker
from .video_judgment import VideoJudgmentProcessor
from .video_recording import ReferenceSegmentRecorder,AsyncVideoRecorder


def local_video(value):
    path=Path(value)
    if "://" in str(value) or not path.is_file():raise ValueError("existing local video file required")
    return path.resolve()


def replay(path,output,processor,objects,*,camera_id,rois=(),sample_fps=5,recording=None):
    path=local_video(path)
    if not math.isfinite(sample_fps) or sample_fps<=0:raise ValueError("positive sample FPS required")
    capture=cv2.VideoCapture(str(path));tracker=IoUTracker(camera_id)
    counts=Counter();postures=Counter();saved=Counter();start=time.monotonic();decoded=processed=0
    origin=datetime(2026,10,5,tzinfo=timezone.utc);next_sample=0;last_seconds=None;timestamp_fallbacks=0
    try:
        if not capture.isOpened():raise ValueError("video decoder cannot open local file")
        fps=capture.get(cv2.CAP_PROP_FPS)
        if not math.isfinite(fps) or fps<=0:raise ValueError("video has no valid FPS")
        with Path(output).open("x",encoding="utf-8") as stream:
            while True:
                ok,image=capture.read()
                if not ok:break
                sequence=decoded;decoded+=1
                seconds=capture.get(cv2.CAP_PROP_POS_MSEC)/1000
                if not math.isfinite(seconds) or seconds<0 or (sequence>0 and seconds==0):
                    seconds=sequence/fps;timestamp_fallbacks+=1
                if last_seconds is not None and seconds<=last_seconds:raise ValueError("nonmonotonic decoded video timestamps")
                last_seconds=seconds
                rgb=cv2.cvtColor(image,cv2.COLOR_BGR2RGB);height,width=rgb.shape[:2]
                frame=Frame(camera_id,sequence,origin+timedelta(seconds=seconds),rgb.tobytes(),width,height,"rgb24")
                if recording is not None:recording.submit(frame)
                if seconds+1e-9<next_sample:continue
                next_sample=(math.floor(seconds*sample_fps)+1)/sample_fps
                object_frame=replace(frame,payload=frame_as_jpeg(frame),codec="mjpeg")
                raw_detections=objects.infer(object_frame)
                retained=filter_by_rois(raw_detections,rois)
                detections=tracker.update(retained)
                descriptor=getattr(objects,"descriptor",None)
                detections=[replace(d,metadata={**(d.metadata or {}),"object_model":asdict(descriptor) if descriptor else None,"roi_ids":[r.roi_id for r in rois
                    if not r.excluded and r.contains(d.box.center)]}) for d in detections]
                trace={**getattr(objects,'last_prediction_trace',{}),'source':{'camera_id':frame.camera_id,'codec':frame.codec,
                    'width':frame.width,'height':frame.height,'inference_codec':object_frame.codec},
                    'roi_filter':{'configured_rois':[{'roi_id':r.roi_id,'points':r.points,'excluded':r.excluded} for r in rois],
                        'actions':[{'class_name':d.class_name,'score':d.confidence,'box':asdict(d.box),
                            'action':'kept' if d in retained else 'excluded_by_roi'} for d in raw_detections]}}
                judgment=processor.process(frame,detections,source_frame=frame,prediction_trace=trace);processed+=1
                counts.update(d.class_name for d in detections);postures.update(p.posture.value for p in judgment.postures)
                saved.update(r["detection_type"] for r in processor.last_storage_records)
                stream.write(json.dumps({"seconds":seconds,"judgment":judgment.to_dict(),
                    "storage":processor.last_storage_records,"storage_error":processor.last_storage_error},ensure_ascii=False)+"\n")
        if decoded==0:raise ValueError("video contains no decodable frames")
        duration=last_seconds+1/fps
        if recording is not None:recording.close(origin.timestamp()+duration)
        return {"source":str(path),"source_sha256":hashlib.sha256(path.read_bytes()).hexdigest(),
            "source_fps":fps,"decoded_frames":decoded,"duration_seconds":duration,"frame_count_over_fps_seconds":decoded/fps,
            "timestamp_basis":"OpenCV decoded presentation milliseconds; FPS fallback when unavailable","timestamp_fallback_frames":timestamp_fallbacks,
            "processed_frames":processed,"sample_fps":sample_fps,"elapsed_seconds":time.monotonic()-start,
            "object_observations":dict(counts),"posture_observations":dict(postures),"saved_records":dict(saved),
            "accuracy_claim":False,"upright_reference_available":False,"recording":recording.status() if recording else None}
    finally:
        capture.release()
        if recording is not None:recording.close()


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input",required=True,type=local_video);p.add_argument("--output",required=True,type=Path)
    p.add_argument("--config",type=Path,default=Path("config/cameras.json"))
    p.add_argument("--roi-config",type=Path,default=Path("config/roi.json"));p.add_argument("--camera-id",default="offline-video")
    p.add_argument("--models",type=Path,default=Path("onvision-main/backend/app/vision_ai/models"))
    p.add_argument("--object-model",type=Path,default=Path("models/person_forklift_combined.onnx"))
    p.add_argument("--sample-fps",type=float,default=5);p.add_argument("--full-frame-roi",action="store_true")
    p.add_argument("--record-video",action="store_true",help="Enable recording only in this isolated experiment")
    p.add_argument("--upright-reference-start",type=float);p.add_argument("--upright-reference-end",type=float)
    a=p.parse_args(argv)
    reference=(a.upright_reference_start,a.upright_reference_end)
    if any(v is not None for v in reference):
        if any(v is None or not math.isfinite(v) or v<0 for v in reference) or reference[1]<=reference[0]:
            p.error("explicit finite ordered upright reference start/end required")
    config_hash=hashlib.sha256(a.config.read_bytes()).hexdigest()
    store=JsonConfigStore(a.config);settings=store.load_detection_storage()
    # Clone just the loaded storage options into a new experiment, never camera URLs or credentials.
    a.output.mkdir(parents=True,exist_ok=False)
    experiment=JsonConfigStore(a.output/"storage_config.json")
    experiment.save_detection_storage(replace(settings,image_directory="images",record_database="records.db"))
    recording_settings=store.load_video_recording(a.camera_id)
    if a.record_video:recording_settings=replace(recording_settings,enabled=True)
    experiment.save_video_recording(replace(recording_settings,output_directory="segments"),camera_id=a.camera_id)
    recording=AsyncVideoRecorder(ReferenceSegmentRecorder(recording_settings,a.output/"segments",camera_id=a.camera_id))
    rois=[PolygonRoi("diagnostic-full-frame",((0,0),(1,0),(1,1),(0,1)))] if a.full_frame_roi else [
        PolygonRoi(r.roi_id,r.points,r.excluded) for r in JsonRoiStore(a.roi_config).get(a.camera_id)]
    paths=[a.object_model,a.models/"ppe.onnx",a.models/"yolo26n-pose.onnx"]
    before={str(path):hashlib.sha256(path.read_bytes()).hexdigest() for path in paths};models=[]
    try:
        objects=YoloObjectDetector(paths[0],capture_prediction_trace=settings.save_predictions);models.append(objects)
        ppe=CpuPpeDetector(paths[1],confidence=.6,nms_threshold=.45);models.append(ppe)
        pose=CpuPoseDetector(paths[2],confidence=.6);models.append(pose)
        policy=PosePolicy(.6,.08,2,2,.85,.8,.4,.35,.7,.25,1,.25,.6,.3,.85,.7,.2)
        epoch=datetime(2026,10,5,tzinfo=timezone.utc).timestamp()
        classifier=ExperimentalPoseClassifier(policy,camera_motion_check=lambda f:False,
            reference_is_upright=lambda f,d:reference[0] is not None and reference[0]<=f.captured_at.timestamp()-epoch<=reference[1])
        pipeline=PpePipeline("objects","ppe",required_items=("belt","hook","shoes","helmet"),
            label_map={label:(label.split("_")[0],"NotWorn" if label in {"belt_no_wear","hook_not_connected","shoes_no_wear","helmet_no_wear"} else "Worn") for label in PPE_LABELS},
            confidence=.6,minimum_person_height_pixels=20,rois=rois)
        processor=VideoJudgmentProcessor(ppe_model=ppe,ppe_pipeline=pipeline,
            fall_runner=CandidateFallRunner(pose,FallPipeline(posture_classifier=classifier,lying_seconds=2,maximum_gap_seconds=2),minimum_overlap=.5),
            candidate_selector=ExperimentalCandidateSelector(probe_seconds=1,motion_rate=1,hold_seconds=.1,maximum_gap_seconds=2,
                force_probe=lambda f,d:reference[0] is not None and reference[0]<=f.captured_at.timestamp()-epoch<=reference[1]),
            supported_object_classes=("person","forklift"),maximum_frame_gap_seconds=2,config_store=experiment)
        report=replay(a.input,a.output/"frames.jsonl",processor,objects,camera_id=a.camera_id,rois=rois,sample_fps=a.sample_fps,recording=recording)
        report.update({"loaded_config":str(a.config.resolve()),"storage_options":experiment.load_detection_storage().to_dict(),
            "config_sha256_before":config_hash,"config_sha256_after":hashlib.sha256(a.config.read_bytes()).hexdigest(),
            "model_hashes_before":before,"model_hashes_after":{str(path):hashlib.sha256(path.read_bytes()).hexdigest() for path in paths},
            "upright_reference_seconds":reference if reference[0] is not None else None,
            "pose_limitation":"Explicit experimental reference window only when supplied; no field camera-motion/accuracy validation."})
        report["upright_reference_available"]=reference[0] is not None
        (a.output/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        print(json.dumps(report,ensure_ascii=False))
    finally:
        recording.close()
        for model in models:model.close()


if __name__=="__main__":main()
