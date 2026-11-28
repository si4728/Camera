"""Config-backed experimental video runtime; no event/risk/external action wiring."""
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit,urlunsplit

from .config import JsonConfigStore
from .inference import PolygonRoi
from .experimental_pose import PosePolicy,ExperimentalPoseClassifier,ExperimentalCandidateSelector
from .object_detection import YoloObjectDetector
from .person_detection import PersonDetectionWorker,DetectionResultStore
from .roi_config import JsonRoiStore
from .safety_models import CpuPpeDetector,CpuPoseDetector,PPE_LABELS
from .safety_pipelines import PpePipeline,FallPipeline,CandidateFallRunner
from .stream import StreamSupervisor,FrameBroker,default_source_factory
from .video_judgment import VideoJudgmentProcessor
from .video_recording import AsyncVideoRecorder
from .web import WebApplication
from .labeling import LabelingStore
from .incremental_training import IncrementalTrainingManager


def existing_auth_for_same_origin(camera,existing_camera):
    """Ephemeral same-origin reference, with exact explicitly approved camera paths."""
    current=urlsplit(camera.stream_url);existing=urlsplit(existing_camera.stream_url)
    origin=lambda u:(u.scheme.lower(),u.hostname,u.port or (443 if u.scheme=='https' else 80))
    approved_paths={'camera2':'/live/video2.mjpg','camera3':'/live/video3.mjpg','camera4':'/live/video4.mjpg'}
    approved_reference=(existing_camera.id=='camera1' and camera.id in approved_paths and current.scheme=='http' and current.hostname=='hanjin.dvrhost.net' and current.port==84 and current.path==approved_paths[camera.id] and not current.query and not current.fragment)
    if (camera.id!=existing_camera.id and not approved_reference) or current.username is not None or existing.username is None or origin(current)!=origin(existing):return camera
    auth=existing.netloc.rsplit('@',1)[0]
    return replace(camera,stream_url=urlunsplit((current.scheme,auth+'@'+current.netloc,current.path,current.query,current.fragment)))


class VideoApplicationRuntime:
    def __init__(self,store,project_root,cameras,*,existing_camera,source_factory=default_source_factory,model_factory=None,args=None):
        self.store=store;self.root=Path(project_root);self.cameras=cameras;self.models=[];self.workers=[]
        self.recorders={};self.judgments={};self.started=False
        from .evidence_transfer import configured_worker
        self.evidence_transfer=configured_worker(self.root,store)
        self.roi_store=JsonRoiStore(self.root/'config'/'roi.json');self.results=DetectionResultStore()
        self.confidence_policy=store.load_confidence_policy();self.local_event_service=None
        if self.confidence_policy.local_events_enabled:
            from .local_confidence_events import LocalConfidenceEvents
            self.local_event_service=LocalConfidenceEvents(self.confidence_policy,store.path.resolve().parent/self.confidence_policy.event_database)
        self.supervisor=StreamSupervisor(lambda c:source_factory(existing_auth_for_same_origin(c,existing_camera)),
            broker_factory=lambda c:FrameBroker(recording_consumer=self.recorders[c.id]))
        supported_object_classes=(
            tuple(value.strip() for value in args.object_classes.split(',') if value.strip())
            if args is not None else ('person','forklift')
        )
        def models(kind,path):
            if model_factory is not None:return model_factory(kind,path)
            if kind=='objects':
                return YoloObjectDetector(path,capture_prediction_trace=store.load_detection_storage().save_predictions,**({"class_names":tuple(v.strip() for v in args.object_classes.split(',')),"confidence":args.object_confidence,"input_size":args.object_input_size} if args is not None else {}))
            if kind=='ppe':return CpuPpeDetector(path,confidence=.6,nms_threshold=.45)
            return CpuPoseDetector(path,confidence=.6)
        try:
            for camera in cameras:
                self.recorders[camera.id]=AsyncVideoRecorder.from_config_store(store,camera.id)
                if not camera.enabled or (args is not None and args.disable_object_detection):continue
                object_path=(args.object_model if args is not None else None) or self.root/'models'/'person_forklift_combined.onnx'
                base=self.root/'onvision-main'/'backend'/'app'/'vision_ai'/'models'
                objects=models('objects',object_path);self.models.append(objects)
                if args is not None and args.object_tile_grid=='2x2':
                    from .tiled_detection import TiledYoloObjectDetector
                    objects=TiledYoloObjectDetector(objects,rows=2,columns=2,overlap=args.object_tile_overlap)
                ppe=models('ppe',base/'ppe.onnx');self.models.append(ppe)
                pose=models('pose',base/'yolo26n-pose.onnx');self.models.append(pose)
                rois=[PolygonRoi(r.roi_id,r.points,r.excluded) for r in self.roi_store.get(camera.id)]
                pipeline=PpePipeline('objects','ppe',required_items=('belt','hook','shoes','helmet'),label_map={
                    label:(label.split('_')[0],'NotWorn' if label in {'belt_no_wear','hook_not_connected','shoes_no_wear','helmet_no_wear'} else 'Worn') for label in PPE_LABELS},confidence=.6,minimum_person_height_pixels=20,rois=rois)
                classifier=ExperimentalPoseClassifier(PosePolicy(.6,.08,2,2,.85,.8,.4,.35,.7,.25,1,.25,.6,.3,.85,.7,.2),camera_motion_check=lambda f:False,reference_is_upright=lambda f,d:False)
                self.judgments[camera.id]=VideoJudgmentProcessor(ppe_model=ppe,ppe_pipeline=pipeline,
                    fall_runner=CandidateFallRunner(pose,FallPipeline(posture_classifier=classifier,lying_seconds=2,maximum_gap_seconds=2),minimum_overlap=.5),
                    candidate_selector=ExperimentalCandidateSelector(probe_seconds=1,motion_rate=1,hold_seconds=.1,maximum_gap_seconds=2),
                    supported_object_classes=supported_object_classes,maximum_frame_gap_seconds=2,config_store=store,local_event_service=self.local_event_service)
                self.workers.append((camera,objects))
        except Exception:
            self.close();raise
        evidence=None
        if self.local_event_service and store.load_detection_storage().save_images:
            from .evidence import EventEvidenceStore
            evidence=EventEvidenceStore(store.path.resolve().parent/store.load_detection_storage().image_directory,confidence_policy=self.confidence_policy,legacy_root=self.root/'data'/'event_evidence')
        labeling_store=LabelingStore(self.root/'data'/'labeling')
        self.application=WebApplication(cameras,self.supervisor,self.roi_store,self.results,
            judgment_processors=self.judgments,recording_consumers=self.recorders,
            event_store=self.local_event_service.store if self.local_event_service else None,confidence_policy=self.confidence_policy,evidence_store=evidence,
            labeling_store=labeling_store,
            training_manager=IncrementalTrainingManager(self.root,labeling_store))
        self.application.evidence_transfer=self.evidence_transfer

    def start(self):
        if self.started:raise RuntimeError('runtime already started')
        self.started=True
        if self.evidence_transfer is not None:self.evidence_transfer.start()
        prepared=self.workers;self.workers=[]
        try:
            self.supervisor.apply(self.cameras)
            for camera,objects in prepared:
                worker=PersonDetectionWorker(camera.id,self.supervisor.broker(camera.id),objects,self.results,self.roi_store,
                    ai_fps=camera.ai_fps,judgment_processor=self.judgments[camera.id],
                    ai_frame_width=camera.ai_width,ai_frame_height=camera.ai_height)
                self.workers.append(worker);worker.start()
        except Exception:self.close();raise

    def close(self):
        self.supervisor.stop_all()
        for worker in self.workers:
            if isinstance(worker,PersonDetectionWorker):worker.stop()
        for recorder in self.recorders.values():recorder.close()
        if self.evidence_transfer is not None:self.evidence_transfer.close()
        for model in self.models:model.close()
