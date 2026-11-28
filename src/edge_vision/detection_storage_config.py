"""Optional detection data settings carried by the existing schema-v1 config store."""
from dataclasses import asdict,dataclass,field
import math


DETECTION_TYPES=("ppe","roi_person","forklift","fall")


@dataclass(frozen=True)
class DetectionStorageConfig:
    save_images: bool = False
    record_links: bool = False
    types: dict = field(default_factory=lambda:{kind:True for kind in DETECTION_TYPES})
    image_directory: str = "../data/detection_images"
    record_database: str = "../data/detection_records.db"
    annotated: bool = True
    jpeg_quality: int = 92
    cooldown_seconds: float = 30
    minimum_interval_seconds: float = 5
    save_on_state_change: bool = True
    save_unknown: bool = True
    fall_confirmed_only: bool = True
    save_raw_images: bool = False
    save_predictions: bool = False
    diagnostic_frames: bool = False
    diagnostic_max_frames_per_camera: int = 20

    def __post_init__(self):
        for name in ("save_images","record_links","annotated","save_on_state_change","save_unknown","fall_confirmed_only","save_raw_images","save_predictions","diagnostic_frames"):
            if type(getattr(self,name)) is not bool:raise ValueError(f"{name} must be boolean")
        if set(self.types)!=set(DETECTION_TYPES) or any(type(v) is not bool for v in self.types.values()):
            raise ValueError("detection types require four explicit boolean flags")
        if not isinstance(self.image_directory,str) or not self.image_directory.strip() or not isinstance(self.record_database,str) or not self.record_database.strip():
            raise ValueError("storage paths required")
        if type(self.jpeg_quality) is not int or not 1<=self.jpeg_quality<=100:raise ValueError("invalid JPEG quality")
        if any(not math.isfinite(v) or v<0 for v in (self.cooldown_seconds,self.minimum_interval_seconds)):
            raise ValueError("storage intervals must be finite and nonnegative")
        if self.minimum_interval_seconds>self.cooldown_seconds:raise ValueError("minimum interval exceeds cooldown")
        if type(self.diagnostic_max_frames_per_camera) is not int or self.diagnostic_max_frames_per_camera<1:
            raise ValueError('diagnostic capture quota must be a positive integer')

    @classmethod
    def from_dict(cls,value):
        return cls(**value)

    def to_dict(self):return asdict(self)
