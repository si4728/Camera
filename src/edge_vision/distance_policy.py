"""Distance policy observations only; no metric estimator or event filtering."""
from dataclasses import dataclass, field, asdict
import json
import math
from pathlib import Path

FEATURES = ('person', 'forklift', 'ppe', 'pose', 'fall')
INVALIDATION = ('mount_position', 'orientation', 'lens', 'zoom', 'resolution', 'crop', 'preprocessing')


def number(value, name):
    if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
        raise ValueError(f'{name} must be null or a finite nonnegative number')


@dataclass(frozen=True)
class ResolutionRequirement:
    coordinate_space: str = 'source_frame'
    minimum_width_pixels: float | None = None
    minimum_height_pixels: float | None = None

    def __post_init__(self):
        if self.coordinate_space != 'source_frame':
            raise ValueError('only source_frame pixel requirements are supported; model transforms are not interchangeable')
        number(self.minimum_width_pixels, 'minimum_width_pixels')
        number(self.minimum_height_pixels, 'minimum_height_pixels')


@dataclass(frozen=True)
class FloorInstallation:
    floor_id: str
    elevation_m: float
    image_roi: None = None
    calibration_ref: None = None

    def __post_init__(self):
        if not isinstance(self.floor_id,str) or not self.floor_id.strip():raise ValueError('floor_id required')
        number(self.elevation_m,'floor elevation_m')
        if self.elevation_m is None:raise ValueError('floor elevation_m required')
        if self.image_roi is not None or self.calibration_ref is not None:
            raise ValueError('floor ROI/calibration references are unsupported; keep null')


@dataclass(frozen=True)
class InstallationMetadata:
    camera_id: str
    height_reference_floor_id: str
    mounting_floor_id: str
    mounting_height_m: float
    camera_z_m: float
    floors: tuple
    camera_xy_m: tuple | None = None
    direction_degrees: None = None
    calibration_ref: None = None

    def __post_init__(self):
        if not isinstance(self.camera_id,str) or not self.camera_id.strip():raise ValueError('installation camera_id required')
        if not isinstance(self.floors,tuple) or not self.floors or any(not isinstance(f,FloorInstallation) for f in self.floors):
            raise ValueError('installation floors required')
        indexed={f.floor_id:f for f in self.floors}
        if len(indexed)!=len(self.floors):raise ValueError('duplicate floor_id')
        if self.height_reference_floor_id not in indexed or self.mounting_floor_id not in indexed:
            raise ValueError('unknown height reference or mounting floor')
        if indexed[self.height_reference_floor_id].elevation_m!=0:raise ValueError('height reference floor elevation must be zero')
        number(self.mounting_height_m,'mounting_height_m');number(self.camera_z_m,'camera_z_m')
        if self.mounting_height_m is None or self.camera_z_m is None:raise ValueError('installation heights required')
        if not math.isclose(self.camera_z_m,indexed[self.mounting_floor_id].elevation_m+self.mounting_height_m,rel_tol=0,abs_tol=1e-6):
            raise ValueError('camera_z_m inconsistent with mounting floor and height')
        if self.camera_xy_m is not None:
            if not isinstance(self.camera_xy_m,tuple) or len(self.camera_xy_m)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) for v in self.camera_xy_m):
                raise ValueError('camera_xy_m must be null or two finite coordinates')
        if self.direction_degrees is not None or self.calibration_ref is not None:
            raise ValueError('direction/calibration references are unsupported; keep null')

    @classmethod
    def from_dict(cls,value):
        if not isinstance(value,dict) or set(value)-set(cls.__dataclass_fields__):raise ValueError('invalid installation fields')
        data=dict(value)
        try:
            data['floors']=tuple(FloorInstallation(**f) for f in data.get('floors',[]))
            if data.get('camera_xy_m') is not None:data['camera_xy_m']=tuple(data['camera_xy_m'])
            return cls(**data)
        except (TypeError,AttributeError) as exc:raise ValueError('invalid installation structure') from exc


@dataclass(frozen=True)
class DistancePolicy:
    mode: str = 'disabled'
    min_distance_m: float | None = None
    max_distance_m: float | None = None
    distance_basis: str = 'unspecified'
    calibration_status: str = 'incomplete'
    calibration_method: str | None = None
    invalidate_on_changes: tuple = INVALIDATION
    event_action: str = 'preserve'
    features: dict = field(default_factory=dict)
    installation: InstallationMetadata | None = None

    def __post_init__(self):
        if self.installation is not None and not isinstance(self.installation,InstallationMetadata):raise ValueError('invalid installation metadata')
        if self.mode not in ('disabled', 'observe'):raise ValueError('mode must be disabled or observe')
        if self.event_action != 'preserve':raise ValueError('event suppression is unsupported')
        number(self.min_distance_m, 'min_distance_m');number(self.max_distance_m, 'max_distance_m')
        if self.min_distance_m is not None and self.max_distance_m is not None and self.min_distance_m > self.max_distance_m:
            raise ValueError('min_distance_m exceeds max_distance_m')
        if self.distance_basis not in ('unspecified', 'horizontal_ground', 'optical_axis', 'slant_range'):
            raise ValueError('unsupported distance_basis')
        if (self.min_distance_m is not None or self.max_distance_m is not None) and self.distance_basis == 'unspecified':
            raise ValueError('metric limits require an explicit distance_basis')
        if self.calibration_status not in ('incomplete', 'invalidated'):
            raise ValueError('no metric calibration implementation; valid calibration is unsupported')
        if self.calibration_method is not None and (not isinstance(self.calibration_method,str) or not self.calibration_method.strip()):
            raise ValueError('calibration_method must be null or a nonempty description')
        if set(self.invalidate_on_changes) != set(INVALIDATION):raise ValueError('all camera/transform invalidation conditions are required')
        if set(self.features) - set(FEATURES):raise ValueError('unsupported feature')
        if any(not isinstance(v,ResolutionRequirement) for v in self.features.values()):raise ValueError('invalid feature requirement')

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value,dict):raise ValueError('distance policy must be an object')
        if set(value)-set(cls.__dataclass_fields__):raise ValueError('unknown distance policy field')
        data=dict(value)
        try:
            data['features']={k:ResolutionRequirement(**v) for k,v in data.get('features',{}).items()}
            if data.get('installation') is not None:data['installation']=InstallationMetadata.from_dict(data['installation'])
            return cls(**data)
        except (TypeError,AttributeError) as exc:raise ValueError('invalid distance policy structure') from exc

    def to_dict(self):return asdict(self)

    def observe(self, detection, frame):
        """Boxes are normalized in the inference source frame, before model letterbox."""
        result={'class_name':detection.class_name,'track_id':detection.track_id,'mode':self.mode,
                'distance_m':None,'distance_basis':self.distance_basis,'distance_status':'disabled',
                'reasons':[], 'features':{},'event_action':'preserve','unknown_evidence_candidate':False}
        if self.mode=='disabled':return result
        result.update(distance_status='distance_unknown',reasons=['calibration_'+self.calibration_status,'metric_estimator_unavailable'])
        names=('person','ppe','pose','fall') if detection.class_name=='person' else ('forklift',) if detection.class_name=='forklift' else ()
        width=(detection.box.x2-detection.box.x1)*frame.width
        height=(detection.box.y2-detection.box.y1)*frame.height
        for name in names:
            req=self.features.get(name,ResolutionRequirement())
            state='not_configured';reasons=[]
            if req.minimum_width_pixels is not None or req.minimum_height_pixels is not None:
                if frame.width<=0 or frame.height<=0:state='resolution_unknown';reasons=['source_dimensions_unavailable']
                elif ((req.minimum_width_pixels is not None and width<req.minimum_width_pixels) or
                      (req.minimum_height_pixels is not None and height<req.minimum_height_pixels)):
                    state='too_small';reasons=['insufficient_source_pixels']
                else:state='sufficient_pixels'
            result['features'][name]={'status':state,'reasons':reasons,'coordinate_space':'source_frame',
                                     'width_pixels':width if frame.width>0 else None,'height_pixels':height if frame.height>0 else None}
        result['unknown_evidence_candidate']=True
        return result


class DistancePolicyStore:
    def __init__(self,path):self.path=Path(path)

    def load(self):
        if not self.path.exists():return {}
        document=json.loads(self.path.read_text(encoding='utf-8'))
        if not isinstance(document,dict) or set(document)!={'schema_version','cameras'} or type(document['schema_version']) is not int or document['schema_version']!=1:
            raise ValueError('invalid distance policy document')
        if not isinstance(document['cameras'],dict):raise ValueError('distance cameras must be an object')
        if any(not isinstance(k,str) or not k.strip() for k in document['cameras']):raise ValueError('camera id required')
        policies={k:DistancePolicy.from_dict(v) for k,v in document['cameras'].items()}
        if any(p.installation is not None and p.installation.camera_id!=k for k,p in policies.items()):
            raise ValueError('installation camera_id does not match policy camera')
        return policies

    def get(self,camera_id):return self.load().get(camera_id,DistancePolicy())
