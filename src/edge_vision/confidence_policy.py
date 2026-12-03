from dataclasses import dataclass,asdict,field
import math

@dataclass(frozen=True)
class ConfidencePolicy:
    box_min_confidence: float = .55
    event_min_confidence: float = .70
    local_events_enabled: bool = False
    event_database: str = '../data/events.db'
    event_cooldown_seconds: float = 30
    event_minimum_interval_seconds: float = 5
    event_persistence_seconds: float = 0
    camera_box_min_confidence: dict[str,float] = field(default_factory=dict)

    def __post_init__(self):
        if type(self.local_events_enabled) is not bool:raise ValueError('local_events_enabled must be boolean')
        if any(not math.isfinite(v) or not 0<=v<=1 for v in (self.box_min_confidence,self.event_min_confidence)):raise ValueError('invalid confidence gates')
        if self.box_min_confidence>self.event_min_confidence:raise ValueError('box gate must not exceed event gate')
        if any(not math.isfinite(v) or v<0 for v in (self.event_cooldown_seconds,self.event_minimum_interval_seconds,self.event_persistence_seconds)):raise ValueError('invalid event durations')
        if self.event_minimum_interval_seconds>self.event_cooldown_seconds:raise ValueError('minimum interval exceeds cooldown')
        if not isinstance(self.event_database,str) or not self.event_database.strip():raise ValueError('local database path required')
        if not isinstance(self.camera_box_min_confidence,dict):raise ValueError('camera_box_min_confidence must be an object')
        for camera_id,threshold in self.camera_box_min_confidence.items():
            if not isinstance(camera_id,str) or not camera_id.strip():raise ValueError('camera override requires a camera id')
            if isinstance(threshold,bool) or not isinstance(threshold,(int,float)) or not math.isfinite(threshold) or not 0<=threshold<=self.event_min_confidence:
                raise ValueError('camera display threshold must be between 0 and event_min_confidence')
        object.__setattr__(self,'camera_box_min_confidence',dict(self.camera_box_min_confidence))

    def box_threshold_for(self,camera_id):
        return self.camera_box_min_confidence.get(camera_id,self.box_min_confidence)

    def to_dict(self):return asdict(self)

def frame_identity(frame):
    import hashlib,json
    payload=hashlib.sha256(frame.payload).hexdigest()
    return hashlib.sha256(json.dumps([frame.camera_id,frame.sequence,frame.captured_at.isoformat(),payload]).encode()).hexdigest()[:32]
