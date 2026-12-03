"""Bounded asynchronous JPEG/reference segments with exact source-time holds.

Format edge-frame-reference-v1 is an indexed recording, not a conventional MP4.
Only changed/forced frames have JPEG assets. The index records every accepted PTS.
"""
from dataclasses import dataclass,asdict,replace
from pathlib import Path
import hashlib,json,math,os,queue,threading,time,uuid
import cv2
import numpy as np
from .field_capture import frame_as_jpeg


@dataclass(frozen=True)
class VideoRecordingConfig:
    enabled: bool=False
    output_directory: str="../data/video_recordings"
    segment_seconds: float=300
    mean_difference_threshold: float=2/255
    changed_pixel_threshold: float=5/255
    changed_fraction_threshold: float=.02
    maximum_hold_seconds: float=10
    maximum_gap_seconds: float=2
    nominal_fps: float=30
    jpeg_quality: int=92
    comparison_width: int=64
    queue_capacity: int=32
    output_format: str="mp4"

    def __post_init__(self):
        if type(self.enabled) is not bool:raise ValueError("enabled must be boolean")
        if not isinstance(self.output_directory,str) or not self.output_directory.strip():raise ValueError("output directory required")
        for name in ("segment_seconds","maximum_hold_seconds","maximum_gap_seconds","nominal_fps"):
            if not math.isfinite(getattr(self,name)) or getattr(self,name)<=0:raise ValueError(f"positive {name} required")
        for name in ("mean_difference_threshold","changed_pixel_threshold","changed_fraction_threshold"):
            if not math.isfinite(getattr(self,name)) or not 0<=getattr(self,name)<=1:raise ValueError(f"invalid {name}")
        for name in ("jpeg_quality","comparison_width","queue_capacity"):
            if type(getattr(self,name)) is not int or getattr(self,name)<=0:raise ValueError(f"positive integer {name} required")
        if self.jpeg_quality>100:raise ValueError("JPEG quality exceeds 100")
        if self.output_format not in {"mp4","reference"}:raise ValueError("output_format must be mp4 or reference")
        if self.nominal_fps>60:raise ValueError("recording FPS exceeds bounded encoder limit 60")
        if self.segment_seconds*self.nominal_fps<1:raise ValueError("segment must contain at least one video frame")

    def to_dict(self):return asdict(self)


class ReferenceSegmentRecorder:
    def __init__(self,settings,root,*,camera_id):
        self.settings=settings;self.root=Path(root);self.camera_id=camera_id
        self.segment=None;self.last_time=None;self.last_sequence=None;self.last_saved=None;self.last_small=None
        self.accepted=0;self.stored=0;self.stored_input=0;self.stored_boundary=0;self.suppressed=0;self.segment_paths=[];self.discontinuities=[];self.cpu_seconds=0

    def _start(self,now,image):
        safe=hashlib.sha256(self.camera_id.encode()).hexdigest()[:12]
        directory=self.root/safe/uuid.uuid4().hex;directory.mkdir(parents=True,exist_ok=False)
        self.segment={"format":"edge-frame-reference-v1","camera_id":self.camera_id,"start_epoch":now,
            "width":image.shape[1],"height":image.shape[0],"settings":self.settings.to_dict(),"samples":[],"keyframes":[]}
        self.directory=directory;self.last_saved=None;self.last_small=None
        self._journal_samples=0;self._journal_keys=0
        (directory/"index.json").write_text(json.dumps({**self.segment,"complete":False}),encoding="utf-8")

    def _store(self,image,now,*,boundary=False):
        ok,encoded=cv2.imencode(".jpg",image,[cv2.IMWRITE_JPEG_QUALITY,self.settings.jpeg_quality])
        if not ok:raise RuntimeError("recording JPEG encoder failed")
        filename=f"{len(self.segment['keyframes']):06d}.jpg";target=self.directory/filename
        temporary=target.with_suffix(".tmp");temporary.write_bytes(encoded.tobytes());temporary.replace(target)
        self.segment["keyframes"].append({"file":filename,"pts":now-self.segment["start_epoch"],"bytes":len(encoded)})
        self.last_saved=now;self.stored+=1
        if boundary:self.stored_boundary+=1
        else:self.stored_input+=1
        height=max(1,round(image.shape[0]*self.settings.comparison_width/image.shape[1]))
        self.last_small=cv2.resize(image,(self.settings.comparison_width,height),interpolation=cv2.INTER_AREA)
        return filename

    def _persist(self,complete=False,end=None):
        if self.segment is None:return
        if not complete:
            with (self.directory/"journal.jsonl").open("a",encoding="utf-8") as handle:
                handle.write(json.dumps({"samples":self.segment["samples"][self._journal_samples:],
                    "keyframes":self.segment["keyframes"][self._journal_keys:]},allow_nan=False)+"\n")
            self._journal_samples=len(self.segment["samples"]);self._journal_keys=len(self.segment["keyframes"])
            return
        document={**self.segment,"complete":complete}
        if end is not None:document["duration_seconds"]=end-document["start_epoch"]
        target=self.directory/"index.json";temporary=target.with_suffix(".tmp")
        with temporary.open("w",encoding="utf-8") as handle:
            json.dump(document,handle,ensure_ascii=False,allow_nan=False);handle.flush()
            if complete:os.fsync(handle.fileno())
        temporary.replace(target)
        if complete:
            self.segment_paths.append(str(target));self.segment_paths=self.segment_paths[-128:];self.segment=None

    def consume(self,frame):
        if not self.settings.enabled:return
        started=time.thread_time()
        try:
            if frame.camera_id!=self.camera_id or frame.captured_at.tzinfo is None:raise ValueError("camera and aware timestamp required")
            now=frame.captured_at.timestamp()
            if self.last_time is not None and (now<=self.last_time or frame.sequence<=self.last_sequence):raise ValueError("recording PTS/sequence must increase")
            image=cv2.imdecode(np.frombuffer(frame_as_jpeg(frame),np.uint8),cv2.IMREAD_COLOR)
            if image is None:raise ValueError("recording frame decode failed")
            if self.segment is not None:
                gap=now-self.last_time
                resized=image.shape[:2]!=(self.segment["height"],self.segment["width"])
                if gap>self.settings.maximum_gap_seconds or resized:
                    end=now if resized and gap<=self.settings.maximum_gap_seconds else self.last_time+1/self.settings.nominal_fps
                    self._persist(True,end);self.discontinuities.append({"at":now,"reason":"size_change" if resized else "missing_time_interval","gap_seconds":gap})
                    self.discontinuities=self.discontinuities[-128:]
                while self.segment is not None and now>=self.segment["start_epoch"]+self.settings.segment_seconds:
                    boundary=self.segment["start_epoch"]+self.settings.segment_seconds
                    carry=cv2.imread(str(self.directory/self.segment["samples"][-1]["frame_reference"]))
                    self._persist(True,boundary)
                    if now==boundary:break
                    self._start(boundary,carry);ref=self._store(carry,boundary,boundary=True)
                    self.segment["samples"].append({"pts":0,"sequence":None,"frame_reference":ref,"carried_boundary":True})
            if self.segment is None:self._start(now,image)
            h=max(1,round(image.shape[0]*self.settings.comparison_width/image.shape[1]))
            small=cv2.resize(image,(self.settings.comparison_width,h),interpolation=cv2.INTER_AREA)
            duplicate=False
            if self.last_small is not None:
                difference=np.abs(small.astype(np.float32)-self.last_small.astype(np.float32))/255
                duplicate=(float(difference.mean())<=self.settings.mean_difference_threshold+1e-7 and
                    float((difference>self.settings.changed_pixel_threshold).mean())<=self.settings.changed_fraction_threshold and
                    now-self.last_saved<self.settings.maximum_hold_seconds)
            ref=self.segment["samples"][-1]["frame_reference"] if duplicate else self._store(image,now)
            if duplicate:self.suppressed+=1
            self.segment["samples"].append({"pts":now-self.segment["start_epoch"],"sequence":frame.sequence,"frame_reference":ref,"suppressed":duplicate})
            self._persist();self.accepted+=1;self.last_time=now;self.last_sequence=frame.sequence
        except (OSError,RuntimeError,cv2.error):
            # Keep the incomplete segment on disk; a later valid frame starts a fresh segment.
            self.segment=None;self.last_saved=None;self.last_small=None
            raise
        finally:self.cpu_seconds+=time.thread_time()-started

    def close(self,end_epoch=None):
        if self.segment is None:return
        end=self.last_time+1/self.settings.nominal_fps if end_epoch is None else end_epoch
        if not math.isfinite(end) or end<=self.last_time:raise ValueError("end duration must include the final frame")
        while end>self.segment["start_epoch"]+self.settings.segment_seconds:
            boundary=self.segment["start_epoch"]+self.settings.segment_seconds
            carry=cv2.imread(str(self.directory/self.segment["samples"][-1]["frame_reference"]))
            self._persist(True,boundary);self._start(boundary,carry);ref=self._store(carry,boundary,boundary=True)
            self.segment["samples"].append({"pts":0,"sequence":None,"frame_reference":ref,"carried_boundary":True})
        self._persist(True,end)

    def status(self):
        return {"accepted_frames":self.accepted,"stored_frames":self.stored,"suppressed_frames":self.suppressed,
            "stored_input_frames":self.stored_input,"stored_boundary_frames":self.stored_boundary,
            "segment_paths":self.segment_paths,"discontinuities":self.discontinuities,"recording_cpu_seconds":self.cpu_seconds}


class RealVideoSegmentRecorder(ReferenceSegmentRecorder):
    """Write a conventional MP4 incrementally while retaining the v1 evidence journal.

    Source timestamps select CFR slots, so repeated frames retain elapsed time.
    Deduplication compares against the last stored frame (including slow motion).
    Partial MP4s and journals survive failures; only finalized files are published.
    """
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        slots=self.settings.segment_seconds*self.settings.nominal_fps
        if not math.isclose(slots,round(slots),abs_tol=1e-6):
            raise ValueError('MP4 segment_seconds * nominal_fps must be an integer to avoid accumulated boundary drift')
        self.writer=None;self.video_paths=[];self.video_frames=0;self.hold_image=None

    def _start(self,now,image):
        super()._start(now,image)
        self.video_count=0;self.hold_image=image;self.hold_reference=None
        self.video_width=image.shape[1]+image.shape[1]%2
        self.video_height=image.shape[0]+image.shape[0]%2
        self.partial=self.directory/'video.partial.mp4'
        self.writer=cv2.VideoWriter(str(self.partial),cv2.VideoWriter_fourcc(*'mp4v'),
            self.settings.nominal_fps,(self.video_width,self.video_height))
        if not self.writer.isOpened():
            self.writer.release();self.writer=None
            raise RuntimeError('MP4 encoder unavailable')

    def _fill(self,pts):
        count=max(0,math.ceil(pts*self.settings.nominal_fps-1e-5))
        image=self.hold_image
        if image.shape[1]!=self.video_width or image.shape[0]!=self.video_height:
            image=cv2.copyMakeBorder(image,0,self.video_height-image.shape[0],0,self.video_width-image.shape[1],cv2.BORDER_REPLICATE)
        while self.video_count<count:
            self.writer.write(image);self.video_count+=1;self.video_frames+=1

    def _persist(self,complete=False,end=None):
        if self.segment is None:return
        if self.writer is None:raise RuntimeError('MP4 writer unavailable')
        if complete:
            self._fill(end-self.segment['start_epoch'])
            self.writer.release();self.writer=None
            if not self.partial.is_file() or self.partial.stat().st_size==0:raise RuntimeError('empty MP4 segment')
            capture=cv2.VideoCapture(str(self.partial))
            try:
                ok,image=capture.read()
                encoded_count=round(capture.get(cv2.CAP_PROP_FRAME_COUNT))
                if not ok or encoded_count!=self.video_count or image.shape[:2]!=(self.video_height,self.video_width):
                    raise RuntimeError('MP4 finalization verification failed')
            finally:capture.release()
            target=self.directory/'video.mp4';self.partial.replace(target)
            self.segment['video']={'file':'video.mp4','codec':'mp4v','fps':self.settings.nominal_fps,
                'width':self.video_width,'height':self.video_height,'padding':'replicate_to_even_dimensions',
                'frame_count':self.video_count,'duration_seconds':self.video_count/self.settings.nominal_fps,
                'timing_quantization_seconds':1/self.settings.nominal_fps}
            self.video_paths.append(str(target))
            self.video_paths=self.video_paths[-128:]
        else:
            sample=self.segment['samples'][-1]
            self._fill(sample['pts'])
            if sample['frame_reference']!=self.hold_reference:
                self.hold_image=cv2.imread(str(self.directory/sample['frame_reference']))
                if self.hold_image is None:raise RuntimeError('video source asset missing')
                self.hold_reference=sample['frame_reference']
        super()._persist(complete,end)

    def consume(self,frame):
        try:super().consume(frame)
        except Exception:
            if self.segment is None and self.writer is not None:
                self.writer.release();self.writer=None
            raise

    def status(self):
        return {**super().status(),'output_format':'mp4','video_paths':self.video_paths,
            'encoded_video_frames':self.video_frames,'active_partial_video':str(self.partial) if self.writer else None}


class AsyncVideoRecorder:
    @classmethod
    def from_config_store(cls,store,camera_id,*,camera_enabled=True):
        settings=store.load_video_recording(camera_id)
        if not camera_enabled:settings=replace(settings,enabled=False)
        recorder=RealVideoSegmentRecorder if settings.output_format=="mp4" else ReferenceSegmentRecorder
        return cls(recorder(settings,store.path.resolve().parent/settings.output_directory,camera_id=camera_id))

    def __init__(self,recorder):
        self._control_lock=threading.RLock()
        self.recorder=recorder;self.queue=queue.Queue(recorder.settings.queue_capacity)
        self.dropped=0;self.last_error=None;self.failures=0;self.submitted=0;self.high_water=0;self._closed=False;self._end=None;self._sentinel=object();self._last_consumed_at=None
        self._enabled=recorder.settings.enabled;self._stopping=threading.Event();self._finalizing=False
        self.thread=None
        if recorder.settings.enabled:
            self.thread=threading.Thread(target=self._run,name="local-video-recorder",daemon=True);self.thread.start()

    def set_enabled(self,enabled,*,persist=None,settings=None):
        if type(enabled) is not bool:raise ValueError("enabled must be boolean")
        with self._control_lock:
            if self._closed:raise RuntimeError("recorder closed")
            if enabled and self._finalizing:raise RuntimeError("Recording file is still finalizing")
            candidate=None
            if enabled and not self._enabled:
                old=self.recorder
                candidate=type(old)(replace(settings or old.settings,enabled=True),old.root,camera_id=old.camera_id)
            if persist is not None:persist()
            if self._enabled == enabled:return
            if not enabled:
                self._enabled=False
                self._finalizing=self.thread is not None and self.thread.is_alive()
                self._stopping.set()
                return
            old=self.recorder
            self.recorder=candidate
            self.queue=queue.Queue(self.recorder.settings.queue_capacity)
            self._end=None;self._last_consumed_at=None;self.last_error=None
            self._stopping=threading.Event();self._enabled=True
            self.thread=threading.Thread(target=self._run,name="local-video-recorder",daemon=True)
            self.thread.start()

    def set_output_fps(self,fps,*,persist=None,settings=None):
        if isinstance(fps,bool) or not isinstance(fps,(int,float)) or not math.isfinite(fps) or not .1<=fps<=60 or not math.isclose(fps*10,round(fps*10),abs_tol=1e-8):
            raise ValueError("Output FPS must be 0.1 to 60 in 0.1 increments")
        with self._control_lock:
            if self._closed or self._enabled or self._finalizing:
                raise RuntimeError("Stop recording and wait for finalization before changing FPS")
            settings=replace(settings or self.recorder.settings,nominal_fps=float(fps))
            candidate=type(self.recorder)(settings,self.recorder.root,camera_id=self.recorder.camera_id)
            if persist is not None:persist(settings)
            self.recorder=candidate

    def submit(self,frame):
        if not self._control_lock.acquire(blocking=False):
            self.dropped+=1
            return False
        try:return self._submit(frame)
        finally:self._control_lock.release()

    def _submit(self,frame):
        if self._closed:raise RuntimeError("recorder closed")
        if not self._enabled or self.thread is None:return False
        try:
            self.queue.put_nowait(frame);self.submitted+=1;self.high_water=max(self.high_water,self.queue.qsize());return True
        except queue.Full:self.dropped+=1;return False

    def _run(self):
        while True:
            try:item=self.queue.get(timeout=.1)
            except queue.Empty:
                if self._stopping.is_set():break
                continue
            try:
                if item is self._sentinel:break
                try:
                    self.recorder.consume(item)
                    self._last_consumed_at=time.monotonic()
                except Exception as exc:self.failures+=1;self.last_error=type(exc).__name__
            finally:self.queue.task_done()
        try:self.recorder.close(self._end)
        except Exception as exc:self.failures+=1;self.last_error=type(exc).__name__
        finally:
            with self._control_lock:self._finalizing=False

    def close(self,end_epoch=None):
        with self._control_lock:
            self._closed=True;self._enabled=False
            if end_epoch is not None:self._end=end_epoch
            self._finalizing=self.thread is not None and self.thread.is_alive()
            self._stopping.set()
            thread=self.thread
        if thread is not None:thread.join()

    def status(self):
        with self._control_lock:
            enabled=self._enabled and not self._closed
            active=enabled and self.recorder.segment is not None and self._last_consumed_at is not None and time.monotonic()-self._last_consumed_at<=self.recorder.settings.maximum_gap_seconds
            state="finalizing" if self._finalizing else "error" if self.last_error else ("recording" if active else "waiting" if enabled else "off")
            return {**self.recorder.status(),"enabled":enabled,"state":state,"finalizing":self._finalizing,
                "nominal_fps":self.recorder.settings.nominal_fps,"queue_dropped":self.dropped,"failures":self.failures,"last_error":self.last_error,
                "queue_depth":self.queue.qsize(),"queue_capacity":self.queue.maxsize,"queue_high_water":self.high_water,"submitted_frames":self.submitted}


def timed_frames(index_path):
    """Decode stored frames and exact hold durations without accelerating time."""
    path=Path(index_path);index=json.loads(path.read_text(encoding="utf-8"))
    if index.get("format")!="edge-frame-reference-v1" or not index.get("complete"):raise ValueError("complete reference segment required")
    frames=index["keyframes"]
    for position,entry in enumerate(frames):
        end=frames[position+1]["pts"] if position+1<len(frames) else index["duration_seconds"]
        image=cv2.imread(str(path.parent/entry["file"]))
        if image is None or end<entry["pts"]:raise ValueError("invalid referenced frame or duration")
        yield entry["pts"],end-entry["pts"],image


def export_segment(index_path,output,fps=30):
    """Optional conventional AVI playback copy; repeated holds generated at export."""
    if not math.isfinite(fps) or fps<=0:raise ValueError("positive export FPS required")
    output=Path(output)
    if output.exists():raise FileExistsError(output)
    frames=list(timed_frames(index_path));height,width=frames[0][2].shape[:2]
    duration=sum(item[1] for item in frames);count=round(duration*fps)
    if count<1:raise ValueError("export FPS cannot represent this short duration")
    writer=cv2.VideoWriter(str(output),cv2.VideoWriter_fourcc(*"MJPG"),fps,(width,height))
    if not writer.isOpened():raise RuntimeError("export video encoder unavailable")
    try:
        position=0
        for number in range(count):
            while position+1<len(frames) and frames[position+1][0]<=number/fps+1e-6:position+=1
            writer.write(frames[position][2])
    finally:writer.release()
    return {"duration_seconds":count/fps,"frame_count":count,"timing_quantization_seconds":1/fps}


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description="Export a complete local reference segment to an AVI playback copy")
    parser.add_argument("--index",type=Path,required=True);parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--fps",type=float,default=30)
    args=parser.parse_args();print(json.dumps(export_segment(args.index,args.output,args.fps)))
