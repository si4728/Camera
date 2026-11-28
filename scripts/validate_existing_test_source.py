"""Explicitly authorized bounded read of the existing camera1 test source.

No endpoint CLI, credential output, device commands, Event store or operating service.
"""
from collections import Counter
from dataclasses import replace,asdict
import hashlib,json,time
from pathlib import Path

from edge_vision.config import JsonConfigStore
from edge_vision.domain import CameraConfig
from edge_vision.server import DEFAULT_CAMERA_URL,DEFAULT_CAMERA_ID
from edge_vision.stream import default_source_factory
from edge_vision.inference import PolygonRoi,filter_by_rois
from edge_vision.roi_config import JsonRoiStore
from edge_vision.object_detection import YoloObjectDetector
from edge_vision.safety_models import CpuPpeDetector,CpuPoseDetector,PPE_LABELS
from edge_vision.safety_pipelines import PpePipeline,FallPipeline,CandidateFallRunner
from edge_vision.experimental_pose import PosePolicy,ExperimentalPoseClassifier,ExperimentalCandidateSelector
from edge_vision.video_judgment import VideoJudgmentProcessor
from edge_vision.video_recording import ReferenceSegmentRecorder,AsyncVideoRecorder,timed_frames,export_segment
from edge_vision.tracking import IoUTracker


def main():
    root=Path("analysis/existing_test_source_live_20261005");root.mkdir(exist_ok=False)
    source=default_source_factory(CameraConfig(DEFAULT_CAMERA_ID,"Existing test source",DEFAULT_CAMERA_URL,connect_timeout_seconds=5))
    config_path=Path("config/cameras.json");config_before=hashlib.sha256(config_path.read_bytes()).hexdigest()
    store=JsonConfigStore(config_path);experiment=JsonConfigStore(root/"storage_config.json")
    experiment.save_detection_storage(replace(store.load_detection_storage(),image_directory="images",record_database="records.db"))
    video_settings=replace(store.load_video_recording(DEFAULT_CAMERA_ID),enabled=True,segment_seconds=2,output_directory="segments")
    experiment.save_video_recording(video_settings,camera_id=DEFAULT_CAMERA_ID)
    recording=AsyncVideoRecorder.from_config_store(experiment,DEFAULT_CAMERA_ID)
    model_paths=[Path("models/person_forklift_combined.onnx"),Path("onvision-main/backend/app/vision_ai/models/ppe.onnx"),Path("onvision-main/backend/app/vision_ai/models/yolo26n-pose.onnx")]
    model_hashes={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in model_paths}
    models=[];counts=Counter();postures=Counter();saved=Counter();received=0;last_frame=None;first_time=None
    report={"source_alias":"existing server default camera1 HTTP MJPEG","credentials_printed":False,"stage":"model_setup","read_window_seconds":5,"maximum_frames":24,
        "timestamp_basis":"receiver UTC timestamps supplied by existing source; camera encoder PTS unavailable","accuracy_claim":False}
    try:
        objects=YoloObjectDetector(model_paths[0]);models.append(objects)
        ppe=CpuPpeDetector(model_paths[1],confidence=.6,nms_threshold=.45);models.append(ppe)
        pose=CpuPoseDetector(model_paths[2],confidence=.6);models.append(pose)
        configured=JsonRoiStore(Path("config/roi.json")).get(DEFAULT_CAMERA_ID)
        rois=[PolygonRoi(r.roi_id,r.points,r.excluded) for r in configured]
        if not rois:rois=[PolygonRoi("diagnostic-full-frame",((0,0),(1,0),(1,1),(0,1)))]
        report["roi_ids"]=[r.roi_id for r in rois];report["diagnostic_roi_fallback"]=not bool(configured)
        pipeline=PpePipeline("objects","ppe",required_items=("belt","hook","shoes","helmet"),
            label_map={label:(label.split("_")[0],"NotWorn" if label in {"belt_no_wear","hook_not_connected","shoes_no_wear","helmet_no_wear"} else "Worn") for label in PPE_LABELS},confidence=.6,minimum_person_height_pixels=20,rois=rois)
        classifier=ExperimentalPoseClassifier(PosePolicy(.6,.08,2,2,.85,.8,.4,.35,.7,.25,1,.25,.6,.3,.85,.7,.2),camera_motion_check=lambda f:False,reference_is_upright=lambda f,d:False)
        processor=VideoJudgmentProcessor(ppe_model=ppe,ppe_pipeline=pipeline,
            fall_runner=CandidateFallRunner(pose,FallPipeline(posture_classifier=classifier,lying_seconds=2,maximum_gap_seconds=2),minimum_overlap=.5),
            candidate_selector=ExperimentalCandidateSelector(probe_seconds=1,motion_rate=1,hold_seconds=.1,maximum_gap_seconds=2),
            supported_object_classes=("person","forklift"),maximum_frame_gap_seconds=2,config_store=experiment)
        tracker=IoUTracker(DEFAULT_CAMERA_ID)
        report["stage"]="open";source.open();start=time.monotonic()
        with (root/"frames.jsonl").open("x",encoding="utf-8") as output:
            while received<24 and time.monotonic()-start<5:
                report["stage"]="read";frame=source.read();received+=1;last_frame=frame
                if first_time is None:first_time=frame.captured_at.timestamp()
                recording.submit(frame)
                report["stage"]="inference"
                detections=tracker.update(filter_by_rois(objects.infer(frame),rois))
                detections=[replace(d,metadata={**(d.metadata or {}),"object_model":asdict(objects.descriptor),
                    "roi_ids":[r.roi_id for r in rois if not r.excluded and r.contains(d.box.center)]}) for d in detections]
                judgment=processor.process(frame,detections);counts.update(d.class_name for d in detections)
                postures.update(p.posture.value for p in judgment.postures);saved.update(r["detection_type"] for r in processor.last_storage_records)
                output.write(json.dumps({"sequence":frame.sequence,"captured_at":frame.captured_at.isoformat(),"judgment":judgment.to_dict(),"storage":processor.last_storage_records,"storage_error":processor.last_storage_error},ensure_ascii=False)+"\n")
        report.update({"status":"success","stage":"bounded_read_complete","read_elapsed_seconds":time.monotonic()-start})
    except Exception as exc:
        cause=getattr(exc,"reason",exc)
        report.update({"status":"blocked" if getattr(cause,"winerror",None)==10013 else "failed","exception_type":type(exc).__name__,"cause_type":type(cause).__name__,"winerror":getattr(cause,"winerror",None),"http_status":getattr(exc,"code",None)})
    finally:
        source.close();recording.close()
        for model in models:model.close()
        report.update({"source_closed":True,"models_closed":True,"frames_received":received,"object_observations":dict(counts),"posture_observations":dict(postures),"saved_records":dict(saved),"recording":recording.status(),
            "image_count":len(list((root/"images").rglob("*.jpg"))),"config_unchanged":config_before==hashlib.sha256(config_path.read_bytes()).hexdigest(),
            "models_unchanged":model_hashes=={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in model_paths},"pose_limitation":"No verified upright reference; Unknown does not establish Fall accuracy."})
        checks=[]
        for i,path in enumerate(report["recording"]["segment_paths"]):
            decoded=list(timed_frames(path));index=json.loads(Path(path).read_text())
            check={"duration_seconds":sum(d for _,d,_ in decoded),"stored_frames":len(decoded),"monotonic_sample_pts":all(b["pts"]>a["pts"] for a,b in zip(index["samples"],index["samples"][1:]))}
            check["compatibility_export"]=export_segment(path,root/f"playback_{i}.avi",30);checks.append(check)
        report["segment_checks"]=checks
        report["receiver_timeline_seconds"]=None if last_frame is None else last_frame.captured_at.timestamp()-first_time+1/video_settings.nominal_fps
        (root/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        print(json.dumps(report,ensure_ascii=False))


if __name__=="__main__":main()
