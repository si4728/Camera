"""Approved camera1 only, five-second fresh evidence; no server/events/actuators."""
from dataclasses import replace
from pathlib import Path
import hashlib,json,time
from edge_vision.server import DEFAULT_CAMERA_URL
from edge_vision.domain import CameraConfig
from edge_vision.config import JsonConfigStore
from edge_vision.application_runtime import VideoApplicationRuntime,existing_auth_for_same_origin
from edge_vision.stream import HttpMjpegFrameSource
from edge_vision.tracking import IoUTracker
from edge_vision.inference import filter_by_rois
from edge_vision.video_recording import VideoRecordingConfig

out=Path('analysis/camera1_raw_pairs_live_20261005');out.mkdir(exist_ok=False)
actual=JsonConfigStore(Path('config/cameras.json'));before=hashlib.sha256(actual.path.read_bytes()).hexdigest()
settings=replace(actual.load_detection_storage(),image_directory='images',record_database='records.db')
store=JsonConfigStore(out/'storage_config.json');store.save_detection_storage(settings)
store.save_video_recording(VideoRecordingConfig(enabled=False,output_directory='segments'),camera_id='camera1')
camera=CameraConfig('camera1','camera1','http://hanjin.dvrhost.net:84/live/video1.mjpg',connect_timeout_seconds=5)
existing=CameraConfig('camera1','camera1',DEFAULT_CAMERA_URL)
source=HttpMjpegFrameSource(existing_auth_for_same_origin(camera,existing));runtime=None
report={'camera_id':'camera1','scope':'fresh five-second receiver-timestamp capture; not contemporaneous with uploaded evidence',
    'frames':0,'record_ids':[],'frame_ids':[],'network_target_path':'/live/video1.mjpg','alarm_eligible':False}
try:
 runtime=VideoApplicationRuntime(store,Path('.').resolve(),[camera],existing_camera=existing)
 detector=runtime.workers[0][1];processor=runtime.judgments['camera1'];tracker=IoUTracker('live-raw-review')
 source.open();start=time.monotonic()
 while time.monotonic()-start<5 and report['frames']<24:
  frame=source.read();before_roi=tracker.update(detector.infer(frame));rois=processor.ppe_pipeline.rois
  retained=filter_by_rois(before_roi,rois)
  tracked=[replace(d,metadata={**(d.metadata or {}),'roi_ids':[r.roi_id for r in rois if not r.excluded and r.contains(d.box.center)]}) for d in retained]
  from dataclasses import asdict
  trace={**detector.last_prediction_trace,'source':{'camera_id':'camera1','codec':frame.codec,'width':frame.width,'height':frame.height},
    'roi_filter':{'configured_rois':[asdict(r) for r in rois],
        'actions':[{'class_name':d.class_name,'score':d.confidence,'box':asdict(d.box),'action':'kept' if d in retained else 'excluded_by_roi'} for d in before_roi]}}
  processor.process(frame,tracked,source_frame=frame,prediction_trace=trace);report['frames']+=1
  report['record_ids'].extend(r['detection_id'] for r in processor.last_storage_records)
  report['frame_ids'].extend(r['metadata']['frame_id'] for r in processor.last_storage_records)
 report.update(success=True,read_elapsed_seconds=time.monotonic()-start)
except Exception as exc:report.update(success=False,error_type=type(exc).__name__)
finally:
 source.close()
 if runtime is not None:runtime.close()
 report['frame_ids']=sorted(set(report['frame_ids']));report['config_hash_unchanged']=before==hashlib.sha256(actual.path.read_bytes()).hexdigest()
 report['raw_files']=len(list(out.rglob('*_raw.png')));report['annotated_files']=len(list(out.rglob('*_annotated.jpg')))
 report['prediction_files']=len(list(out.rglob('*_predictions.json')));report['total_asset_bytes']=sum(p.stat().st_size for p in (out/'images').rglob('*') if p.is_file())
 (out/'summary.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report))
