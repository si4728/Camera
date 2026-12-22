"""Config-backed video runtime with shared inference and camera-local judgments."""
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit,urlunsplit
import threading

from .config import JsonConfigStore
from .inference_scheduler import CameraModel, InferenceScheduler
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
        self.store=store;self.root=Path(project_root);self.cameras=cameras;self.workers=[]
        self.recorders={};self.judgments={};self.started=False
        self._control_lock=threading.RLock();self._closed=False
        self._shared_models = {}
        self._camera_detectors = {}
        self._camera_workers = {}
        self.scheduler = InferenceScheduler(getattr(args, "inference_slots", None),
                                            getattr(args, "inference_threads", None))
        from .evidence_transfer import configured_worker
        self.evidence_transfer=configured_worker(self.root,store)
        self.roi_store=JsonRoiStore(self.root/'config'/'roi.json');self.results=DetectionResultStore()
        self.confidence_policy=store.load_confidence_policy();self.local_event_service=None
        if self.confidence_policy.local_events_enabled:
            from .local_confidence_events import LocalConfidenceEvents
            self.local_event_service=LocalConfidenceEvents(self.confidence_policy,store.path.resolve().parent/self.confidence_policy.event_database)
        self.supervisor=StreamSupervisor(lambda c:source_factory(existing_auth_for_same_origin(c,existing_camera)),
            broker_factory=lambda c:FrameBroker(capacity=1,recording_consumer=self.recorders[c.id]))
        supported_object_classes=(
            tuple(value.strip() for value in args.object_classes.split(',') if value.strip())
            if args is not None else ('person','forklift')
        )
        from .vehicle_detection import VEHICLE_CLASSES,VehicleAugmentedDetector,YoloXVehicleDetector
        vehicle_settings=store.load_vehicle_detection()
        if vehicle_settings.enabled:supported_object_classes=tuple(dict.fromkeys((*supported_object_classes,*VEHICLE_CLASSES)))
        threads = self.scheduler.threads

        def load_model(kind, path):
            if model_factory is not None:
                return model_factory(kind, path)
            if kind == "objects":
                options = {}
                if args is not None:
                    options = dict(class_names=tuple(v.strip() for v in args.object_classes.split(',')),
                                   confidence=args.object_confidence, input_size=args.object_input_size)
                return YoloObjectDetector(path, threads=threads,
                    capture_prediction_trace=store.load_detection_storage().save_predictions, **options)
            if kind == "vehicles":
                return YoloXVehicleDetector(path, confidence=vehicle_settings.confidence, threads=threads)
            if kind == "ppe":
                return CpuPpeDetector(path, confidence=.6, nms_threshold=.45, threads=threads)
            return CpuPoseDetector(path, confidence=.6, threads=threads)

        def prepare_camera(camera):
            if not camera.enabled or (args is not None and args.disable_object_detection):
                return None

            def model(kind, path):
                if kind not in self._shared_models:
                    self._shared_models[kind] = load_model(kind, path)
                    if kind == "objects" and args is not None and args.object_tile_grid == "2x2":
                        from .tiled_detection import TiledYoloObjectDetector
                        self._shared_models[kind] = TiledYoloObjectDetector(
                            self._shared_models[kind], rows=2, columns=2, overlap=args.object_tile_overlap)
                return CameraModel(self.scheduler, camera.id, kind, self._shared_models[kind])

            object_path = getattr(args, "object_model", None) or self.root/'models'/'person_forklift_combined.onnx'
            base = self.root/'onvision-main'/'backend'/'app'/'vision_ai'/'models'
            objects = model("objects", object_path)
            if vehicle_settings.enabled:
                objects = VehicleAugmentedDetector(objects, model("vehicles", self.root/vehicle_settings.model_path),
                                                   max_fps=getattr(args, "vehicle_max_fps", None))
            ppe = model("ppe", base/'ppe.onnx')
            pose = model("pose", base/'yolo26n-pose.onnx')
            # The worker filters people against the current ROI for every frame.
            # A second, startup-only ROI would mask people after an edit.
            pipeline=PpePipeline('objects','ppe',required_items=('belt','hook','shoes','helmet'),label_map={
                label:(label.split('_')[0],'NotWorn' if label in {'belt_no_wear','hook_not_connected','shoes_no_wear','helmet_no_wear'} else 'Worn') for label in PPE_LABELS},confidence=.6,minimum_person_height_pixels=20)
            classifier=ExperimentalPoseClassifier(PosePolicy(.6,.08,2,2,.85,.8,.4,.35,.7,.25,1,.25,.6,.3,.85,.7,.2),camera_motion_check=lambda f:False,reference_is_upright=lambda f,d:False)
            self.judgments[camera.id]=VideoJudgmentProcessor(ppe_model=ppe,ppe_pipeline=pipeline,
                ppe_max_fps=getattr(args, "ppe_max_fps", None),
                fall_runner=CandidateFallRunner(pose,FallPipeline(posture_classifier=classifier,lying_seconds=2,maximum_gap_seconds=2),minimum_overlap=.5),
                candidate_selector=ExperimentalCandidateSelector(probe_seconds=1,motion_rate=1,hold_seconds=.1,maximum_gap_seconds=2),
                supported_object_classes=supported_object_classes,maximum_frame_gap_seconds=2,config_store=store,local_event_service=self.local_event_service)
            return objects
        self._prepare_camera=prepare_camera
        try:
            for camera in cameras:
                self.recorders[camera.id]=AsyncVideoRecorder.from_config_store(store,camera.id,camera_enabled=camera.enabled)
                if not camera.enabled:continue
                objects=prepare_camera(camera)
                self._camera_detectors[camera.id]=objects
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
            training_manager=IncrementalTrainingManager(self.root,labeling_store),config_store=store)
        self.application.inference_scheduler = self.scheduler
        self.application.camera_toggle_handler=self.set_camera_enabled
        def discovery_cameras():
            values = {c.id: c for c in store.load_cameras()}
            for camera in cameras:
                values.setdefault(camera.id, camera)
            return [existing_auth_for_same_origin(c, existing_camera) for c in values.values()]
        self.application.discovery.camera_provider = discovery_cameras
        self.application.evidence_transfer=self.evidence_transfer

    @property
    def models(self):
        return list(self._shared_models.values())

    def start(self):
        if self.started or self._closed:
            raise RuntimeError('runtime already started or closed')
        self.started = True
        try:
            if self.evidence_transfer is not None:
                self.evidence_transfer.start()
            self.supervisor.apply(self.cameras)
            for camera in self.cameras:
                self._start_camera_ai(camera)
        except Exception:
            self.close()
            raise

    def _start_camera_ai(self,camera):
        objects=self._camera_detectors.get(camera.id)
        if objects is None:return
        self.scheduler.activate(camera.id)
        worker=PersonDetectionWorker(camera.id,self.supervisor.broker(camera.id),objects,self.results,self.roi_store,
            ai_fps=camera.ai_fps,judgment_processor=self.judgments[camera.id],
            ai_frame_width=camera.ai_width,ai_frame_height=camera.ai_height)
        worker.start()
        self._camera_workers[camera.id]=worker
        self.workers.append(worker)

    def _stop_camera_ai(self,camera_id):
        worker=self._camera_workers.get(camera_id)
        if worker is not None:
            self.scheduler.cancel(camera_id)
            worker.stop()
            self._camera_workers.pop(camera_id,None)
            self.workers.remove(worker)
        self.results.discard(camera_id)
        processor=self.judgments.get(camera_id)
        if processor is not None:processor.reset_camera(camera_id)

    def _release_shared_models(self):
        for model in self._shared_models.values():
            model.close()
        self._shared_models.clear()

    def _release_camera_models(self, camera_id):
        self.scheduler.remove(camera_id)
        self._camera_detectors.pop(camera_id, None)
        self.judgments.pop(camera_id, None)
        if not self._camera_detectors:
            self._release_shared_models()

    def set_camera_enabled(self,camera_id,enabled):
        """Persist enabled and replace only this camera's workers; other streams keep running."""
        from .config import validate_camera_set
        if type(enabled) is not bool:raise ValueError("enabled must be boolean")
        with self._control_lock:
            if not self.started or self._closed:raise RuntimeError("camera_runtime_not_running")
            old=next((c for c in self.cameras if c.id==camera_id),None)
            if old is None:raise KeyError(camera_id)
            stored=next((c for c in self.store.load_cameras() if c.id==camera_id),None)
            if stored is None:raise KeyError(camera_id)
            candidate=replace(stored,enabled=enabled)
            desired=[candidate if c.id==camera_id else c for c in self.cameras]
            validate_camera_set(desired)
            if old.enabled==enabled:
                self.store.update_camera_enabled(camera_id,enabled,expected=stored)
                return {"camera_id":camera_id,"enabled":enabled,"applied":True}
            previous_recorder=self.recorders[camera_id]
            replacement_recorder=None
            saved=False
            try:
                if enabled:
                    objects=self._prepare_camera(candidate)
                    self._camera_detectors[camera_id]=objects
                    replacement_recorder=AsyncVideoRecorder.from_config_store(self.store,camera_id)
                self.store.update_camera_enabled(camera_id,enabled,expected=stored)
                saved=True
                if enabled:
                    self.recorders[camera_id]=replacement_recorder
                    self.supervisor.apply(desired)
                    self._start_camera_ai(candidate)
                else:
                    self._stop_camera_ai(camera_id)
                    self.supervisor.apply(desired)
                    previous_recorder.close()  # Drain accepted frames and finalize the existing MP4.
                self.cameras=desired
                self.application.cameras={c.id:c for c in desired}
            except Exception:
                if saved:
                    self.store.update_camera_enabled(camera_id,stored.enabled)
                if enabled:
                    self._stop_camera_ai(camera_id)
                    self.supervisor.apply(self.cameras)
                    if replacement_recorder is not None:replacement_recorder.close()
                    self.recorders[camera_id]=previous_recorder
                    self._release_camera_models(camera_id)
                else:
                    self.supervisor.apply(self.cameras)
                    if camera_id not in self._camera_workers:self._start_camera_ai(old)
                raise
            if enabled:
                previous_recorder.close()
            else:
                self._release_camera_models(camera_id)
            return {"camera_id":camera_id,"enabled":enabled,"applied":True}

    def close(self):
        with self._control_lock:
            if self._closed:return
            self._closed=True
        # Stop intake for all cameras together, then drain in-flight judgments
        # before closing any of the shared sessions.
        for worker in self.workers:
            worker.request_stop()
        self.supervisor.stop_all()
        for worker in self.workers:
            worker.stop()
        for recorder in self.recorders.values():recorder.close()
        if self.evidence_transfer is not None:self.evidence_transfer.close()
        self._release_shared_models()
