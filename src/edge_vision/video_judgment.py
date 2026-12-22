"""Opt-in video judgment without event storage, external interfaces or alarm effects."""
from dataclasses import asdict, dataclass,field,replace
import threading
import hashlib

from .safety_pipelines import PpeState
from .inference_scheduler import SampleInterval


@dataclass(frozen=True)
class VideoJudgment:
    camera_id: str
    frame_sequence: int
    objects: tuple
    ppe: tuple
    postures: tuple
    unsupported_object_classes: tuple
    unsupported_ppe_states: tuple
    validation_status: str = "experimental-unvalidated"
    alarm_eligible: bool = False
    model_versions: dict = field(default_factory=dict)
    prediction_trace: dict = field(default_factory=dict)
    local_events: tuple = ()
    ppe_rate_limited: bool = False

    def to_dict(self):
        return asdict(self)


class VideoJudgmentProcessor:
    def __init__(self,*,ppe_model,ppe_pipeline,fall_runner,candidate_selector,
                 supported_object_classes,maximum_frame_gap_seconds,image_recorder=None,config_store=None,local_event_service=None,
                 ppe_max_fps=None):
        import math
        if "person" not in supported_object_classes or "forklift" not in supported_object_classes:
            raise ValueError("explicit person/forklift object contract required")
        if not math.isfinite(maximum_frame_gap_seconds) or maximum_frame_gap_seconds<=0:
            raise ValueError("explicit positive video frame gap required")
        self.ppe_model,self.ppe_pipeline=ppe_model,ppe_pipeline
        self.ppe_interval = SampleInterval(ppe_max_fps)
        self.fall_runner,self.selector=fall_runner,candidate_selector
        self.classes=frozenset(supported_object_classes);self.maximum_gap=maximum_frame_gap_seconds
        if image_recorder is not None and config_store is not None:raise ValueError("choose a recorder or config store")
        if config_store is not None:
            from .detection_images import DetectionImageRecorder
            image_recorder=DetectionImageRecorder.from_config_store(config_store)
        self.config_store=config_store
        self.image_recorder=image_recorder;self.last_storage_error=None;self.last_storage_records=[]
        self.local_event_service=local_event_service;self.last_event_error=None
        self._frames={};self._results={};self._lock=threading.RLock()

    def reset_camera(self,camera_id):
        with self._lock:
            self.fall_runner.pipeline.remove_camera(camera_id)
            if hasattr(self.selector,"reset_camera"):self.selector.reset_camera(camera_id)
            self._frames.pop(camera_id,None)
            self.ppe_interval.reset(camera_id)
            self._results.pop(camera_id,None)

    def get(self,camera_id):
        with self._lock:return self._results.get(camera_id)

    def process(self,frame,tracked_detections,*,source_frame=None,prediction_trace=None):
        with self._lock:
            try:
                if frame.captured_at.tzinfo is None:raise ValueError("video timestamps must be timezone-aware")
                if source_frame is not None and (source_frame.camera_id!=frame.camera_id or source_frame.sequence!=frame.sequence or source_frame.captured_at!=frame.captured_at):
                    raise ValueError('source and inference frames must have the same camera/sequence/timestamp')
                now=frame.captured_at.timestamp();previous=self._frames.get(frame.camera_id)
                if previous is not None and (frame.sequence<=previous[0] or now<=previous[1]):
                    raise ValueError("video sequence/timestamp must strictly increase")
                if previous is not None and now-previous[1]>self.maximum_gap:self.reset_camera(frame.camera_id)
                persons=[d for d in tracked_detections if d.class_name=="person"]
                ids=[d.track_id for d in persons if d.track_id is not None]
                if len(ids)!=len(set(ids)):raise ValueError("duplicate person track")
                from .inference import filter_by_rois
                ppe_persons=filter_by_rois(persons,self.ppe_pipeline.rois)
                if not ppe_persons:
                    self.ppe_interval.reset(frame.camera_id)
                skipped = bool(ppe_persons) and not self.ppe_interval.due(frame)
                equipment=self.ppe_model.infer(frame) if ppe_persons and not skipped else []
                ppe=[] if skipped else self.ppe_pipeline.evaluate(frame,{"persons":persons,"equipment":equipment})
                self.fall_runner.pipeline.observe_tracks(frame,persons)
                postures=self.fall_runner.process(frame,self.selector(frame,persons))
                # No pose probe is distinct from Unknown. Publish an explicit Unknown
                # observation to consumers without resetting internal valid probe history.
                from .safety_pipelines import FallResult,Posture
                present={p.track_id for p in postures}
                postures.extend(FallResult(frame.camera_id,p.track_id,Posture.UNKNOWN,False,("pose_not_probed_or_no_unambiguous_pose",))
                                for p in persons if p.track_id not in present)
                result=VideoJudgment(frame.camera_id,frame.sequence,tuple(tracked_detections),tuple(ppe),tuple(postures),
                    tuple(sorted({d.class_name for d in tracked_detections}-self.classes)),
                    tuple(sorted({s.value for s in PpeState}-{state.value for _,state in self.ppe_pipeline.label_map.values()}-{"Unknown"})))
                versions={}
                for name,model in (("ppe",self.ppe_model),("pose",self.fall_runner.pose_model)):
                    descriptor=getattr(model,"descriptor",None)
                    if descriptor is not None:versions[name]=asdict(descriptor)
                if prediction_trace and prediction_trace.get('model'):versions['objects']=prediction_trace['model']
                trace={**(prediction_trace or {}),'ppe_stage':{'rate_limited':skipped,'settings':{'confidence':self.ppe_pipeline.confidence,
                    'minimum_person_height_pixels':self.ppe_pipeline.minimum_height,'model_confidence':getattr(self.ppe_model,'confidence',None),
                    'nms_threshold':getattr(self.ppe_model,'nms_threshold',None)},'post_decode':[asdict(d) for d in equipment],
                    'final_states':[asdict(p) for p in ppe]},'pose_stage':{'settings':{'model_confidence':getattr(self.fall_runner.pose_model,'confidence',None),
                    'association_minimum_overlap':self.fall_runner.minimum_overlap},'post_decode':[asdict(d) for d in getattr(self.fall_runner,'last_pose_outputs',[])],
                    'final_states':[asdict(p) for p in postures],'unavailable_stages':['raw_pose_rows_below_model_confidence','raw_ppe_rows_below_model_confidence']}}
                if self.config_store is not None:
                    policy=self.config_store.load_distance_policy(frame.camera_id)
                    trace['distance_policy']={'policy':policy.to_dict(),'observations':[policy.observe(d,frame) for d in tracked_detections]}
                trace['inference_frame']={'codec':frame.codec,'width':frame.width,'height':frame.height,
                    'payload_sha256':hashlib.sha256(frame.payload).hexdigest(),'pre_inference_overlay':False}
                result=replace(result,model_versions=versions,prediction_trace=trace,ppe_rate_limited=skipped)
                self.last_event_error=None
                if self.local_event_service is not None:
                    try:result=replace(result,local_events=tuple(self.local_event_service.process(source_frame or frame,result)))
                    except Exception as exc:self.last_event_error=type(exc).__name__
                self._results[frame.camera_id]=result;self._frames[frame.camera_id]=(frame.sequence,now)
                self.last_storage_records=[];self.last_storage_error=None
                if self.image_recorder is not None:
                    try:
                        self.last_storage_records=self.image_recorder.record(source_frame or frame,result)
                        self.last_storage_error=next((r["metadata"]["image_error"] for r in self.last_storage_records
                                                      if r["metadata"]["image_error"]),None)
                        if result.local_events and self.local_event_service is not None and self.last_storage_records:
                            assets=self.last_storage_records[0]['metadata'].get('frame_assets')
                            if assets:self.local_event_service.attach_assets(assets['frame_id'],assets)
                    except Exception as exc:
                        # A storage failure must not destroy a valid video judgment.
                        self.last_storage_error=type(exc).__name__
                return result
            except Exception:
                self.reset_camera(frame.camera_id)
                self._results.pop(frame.camera_id,None)
                raise
