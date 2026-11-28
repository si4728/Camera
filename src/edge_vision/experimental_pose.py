"""Configurable experimental pose states; no field accuracy or alarm approval."""
from dataclasses import dataclass
import math

from .safety_pipelines import Posture


@dataclass(frozen=True)
class PosePolicy:
    keypoint_confidence: float
    minimum_body_fraction: float
    maximum_gap_seconds: float
    baseline_samples: int
    standing_leg_alignment: float
    standing_height_ratio: float
    bending_torso_alignment: float
    lying_axis_alignment: float
    lying_torso_leg_alignment: float
    lying_height_ratio: float
    falling_height_speed: float
    maximum_foot_drift: float
    crouching_height_ratio: float
    sitting_thigh_alignment: float
    sitting_shin_alignment: float
    crouching_segment_alignment: float
    walking_speed: float

    def __post_init__(self):
        ratios=(self.keypoint_confidence,self.minimum_body_fraction,self.standing_leg_alignment,
                self.standing_height_ratio,self.bending_torso_alignment,self.lying_axis_alignment,
                self.lying_torso_leg_alignment,self.lying_height_ratio,self.crouching_height_ratio,
                self.sitting_thigh_alignment,self.sitting_shin_alignment,self.crouching_segment_alignment)
        if any(not math.isfinite(v) or not 0<v<1 for v in ratios):
            raise ValueError("explicit finite experimental ratios must be between zero and one")
        if any(not math.isfinite(v) or v<=0 for v in
               (self.maximum_gap_seconds,self.falling_height_speed,self.maximum_foot_drift,self.walking_speed)):
            raise ValueError("explicit positive experimental time/motion thresholds required")
        if type(self.baseline_samples) is not int or self.baseline_samples<2:
            raise ValueError("at least two baseline observations required")
        if not self.lying_height_ratio<self.crouching_height_ratio<self.standing_height_ratio:
            raise ValueError("experimental height thresholds must be ordered")


def subtract(a,b):return (a[0]-b[0],a[1]-b[1])
def norm(a):return math.hypot(*a)
def dot(a,b):return a[0]*b[0]+a[1]*b[1]
def alignment(a,b):
    denominator=norm(a)*norm(b)
    return dot(a,b)/denominator if denominator>1e-8 else None


class ExperimentalPoseClassifier:
    """Relative lower-body support and temporal hip descent, in camera/track scope.

    Initial aligned legs establish a provisional support axis, not world vertical.
    A supplied scene-motion check and foot-anchor drift invalidate that baseline.
    Single-person pose cannot distinguish every camera rotation from body rotation.
    """
    validation_status="experimental-unvalidated"

    def __init__(self,policy: PosePolicy,*,camera_motion_check,reference_is_upright,scene_stability_check=None,temporal_descent=False,orientation_lying=False):
        self.policy,self.camera_motion_check,self.reference_is_upright=policy,camera_motion_check,reference_is_upright
        self._tracks={}
        self.scene_stability_check=scene_stability_check
        if type(temporal_descent) is not bool:raise ValueError('temporal_descent must be boolean')
        self.temporal_descent=temporal_descent
        if type(orientation_lying) is not bool:raise ValueError('orientation_lying must be boolean')
        self.orientation_lying=orientation_lying

    def reset_track(self,camera_id,track_id):
        self._tracks.pop((camera_id,track_id),None)

    def reset_camera(self,camera_id):
        for key in list(self._tracks):
            if key[0]==camera_id:del self._tracks[key]

    def _unknown(self,key,reason="pose_geometry_or_reference_unresolved"):
        self.last_unknown_reason=reason
        self._tracks.pop(key,None)
        return Posture.UNKNOWN

    def __call__(self,frame,detection):
        self.last_unknown_reason="ambiguous_posture_geometry"
        self.last_descent_candidate=False
        self.last_candidate_reason="inactive"
        key=(frame.camera_id,detection.track_id);p=self.policy
        scene_status=self.scene_stability_check(frame) if self.scene_stability_check is not None else None
        if self.camera_motion_check(frame) or scene_status is False:
            self.reset_camera(frame.camera_id)
            self.last_unknown_reason="camera_motion"
            return Posture.UNKNOWN
        if detection.track_id is None:
            return self._unknown(key,"missing_track")
        if frame.captured_at.tzinfo is None or frame.width<=0 or frame.height<=0:
            return self._unknown(key,"invalid_frame_geometry_or_time")
        metadata=detection.metadata or {}
        points=metadata.get("keypoints")
        if metadata.get("occluded") or metadata.get("out_of_view") or points is None or len(points)!=17:
            return self._unknown(key,"occluded" if metadata.get("occluded") else "out_of_view" if metadata.get("out_of_view") else "missing_keypoints")
        required=(5,6,11,12,13,14,15,16)
        try:
            invalid=any(len(points[i])!=3 or not all(math.isfinite(v) for v in points[i])
                        or not p.keypoint_confidence<=points[i][2]<=1 or not 0<=points[i][0]<=1
                        or not 0<=points[i][1]<=1 for i in required)
        except (TypeError,ValueError,IndexError):
            invalid=True
        if invalid:
            return self._unknown(key,"low_confidence_or_invalid_keypoints")
        def midpoint(a,b):
            return ((points[a][0]+points[b][0])*frame.width/2,
                    (points[a][1]+points[b][1])*frame.height/2)
        shoulder,hip,knee,ankle=(midpoint(a,b) for a,b in ((5,6),(11,12),(13,14),(15,16)))
        torso,upper,lower,leg=subtract(hip,shoulder),subtract(knee,hip),subtract(ankle,knee),subtract(ankle,hip)
        if (norm(torso)+norm(upper)+norm(lower))/math.hypot(frame.width,frame.height)<p.minimum_body_fraction:
            return self._unknown(key,"small_target")
        leg_alignment=alignment(upper,lower);torso_alignment=alignment(torso,leg)
        if leg_alignment is None or torso_alignment is None:return self._unknown(key)
        now=frame.captured_at.timestamp()
        previous=self._tracks.get(key)
        if previous is not None and (now<=previous["time"] or now-previous["time"]>p.maximum_gap_seconds):
            return self._unknown(key)
        if previous is None:
            if not self.reference_is_upright(frame,detection) or leg_alignment<p.standing_leg_alignment:
                self.last_unknown_reason="upright_reference_unavailable_or_not_aligned"
                return Posture.UNKNOWN
            self._tracks[key]={"time":now,"samples":1,"axis":leg,"length":norm(leg),"ankle":ankle,
                               "height":1.,"falling":False,"hip":hip,"last_ankle":ankle}
            self.last_unknown_reason="baseline_warming_up"
            return Posture.UNKNOWN
        if previous["samples"]<p.baseline_samples:
            axis_alignment=alignment(leg,previous["axis"])
            length_ratio=norm(leg)/max(previous["length"],1e-8)
            anchor_drift=norm(subtract(ankle,previous["ankle"]))/max(previous["length"],1e-8)
            if (not self.reference_is_upright(frame,detection) or leg_alignment<p.standing_leg_alignment
                    or axis_alignment is None or axis_alignment<p.standing_leg_alignment
                    or not p.standing_height_ratio<=length_ratio<=1/p.standing_height_ratio
                    or anchor_drift>p.maximum_foot_drift):
                return self._unknown(key)
            previous["samples"]+=1;previous["time"]=now;previous["hip"]=hip;previous["last_ankle"]=ankle
            self.last_unknown_reason="baseline_warming_up"
            return Posture.UNKNOWN
        if previous["length"]<=1e-8:return self._unknown(key)
        foot_drift=norm(subtract(ankle,previous["ankle"]))/previous["length"]
        axis=previous["axis"];axis_unit=(axis[0]/norm(axis),axis[1]/norm(axis))
        height=dot(subtract(ankle,hip),axis_unit)/previous["length"]
        speed=(previous["height"]-height)/(now-previous["time"])
        axis_alignment=alignment(leg,axis)
        supported=(leg_alignment>=p.standing_leg_alignment and height>=p.standing_height_ratio
                   and axis_alignment is not None and axis_alignment>=p.standing_leg_alignment)
        dt=now-previous["time"]
        hip_motion=subtract(hip,previous["hip"]);foot_motion=subtract(ankle,previous["last_ankle"])
        coupled=alignment(hip_motion,foot_motion)
        walking=(supported and torso_alignment>p.bending_torso_alignment and coupled is not None
                 and coupled>=p.standing_leg_alignment
                 and min(norm(hip_motion),norm(foot_motion))/previous["length"]/dt>=p.walking_speed)
        # Foot translation is body motion, not evidence of camera motion. Preserve
        # the calibrated axis only with positive independent background evidence.
        scene_stable=scene_status is True
        if foot_drift>p.maximum_foot_drift and not walking and not scene_stable:
            return self._unknown(key,"foot_drift_without_verified_scene_stability")
        torso_axis=alignment(torso,axis)
        horizontal_body=(axis_alignment is not None and torso_axis is not None
            and abs(axis_alignment)<=p.lying_axis_alignment
            and abs(torso_axis)<=p.lying_axis_alignment and torso_alignment>=p.lying_torso_leg_alignment)
        lying=((height<=p.lying_height_ratio or (self.orientation_lying and scene_stable and horizontal_body)) and axis_alignment is not None
               and abs(axis_alignment)<=p.lying_axis_alignment
               and torso_alignment>=p.lying_torso_leg_alignment)
        pending=previous.get('descent_started')
        if self.temporal_descent:
            if pending is not None and (now-pending>p.maximum_gap_seconds or height>=p.standing_height_ratio or speed<0):
                previous.pop('descent_started',None);pending=None
                self.last_candidate_reason='expired_or_recovered'
            # Existing speed, height, lower-body and torso thresholds; start is
            # evidence of descent only, not a Falling/confirmed classification.
            if pending is None and speed>=p.falling_height_speed and height<p.standing_height_ratio and leg_alignment<p.standing_leg_alignment and torso_alignment>=p.lying_torso_leg_alignment:
                pending=now;previous['descent_started']=now
                self.last_candidate_reason='rapid_lower_body_descent'
            self.last_descent_candidate=pending is not None
        temporal_falling=(self.temporal_descent and pending is not None and not lying
            and height<p.standing_height_ratio and abs(axis_alignment or 0)<p.standing_leg_alignment
            and torso_alignment>=p.lying_torso_leg_alignment)
        if supported:
            state=(Posture.BENDING if torso_alignment<=p.bending_torso_alignment
                   else Posture.WALKING if walking else Posture.STANDING)
            if walking:previous["ankle"]=ankle
            previous["falling"]=False
        elif temporal_falling or (speed>=p.falling_height_speed and height< p.standing_height_ratio
              and abs(axis_alignment or 0)<p.standing_leg_alignment
              and torso_alignment>=p.lying_torso_leg_alignment):
            # Requires lower-body change as well as descent; a bent torso alone is insufficient.
            state=Posture.FALLING;previous["falling"]=True
        elif lying:
            state=Posture.LYING
        elif height<=p.crouching_height_ratio and leg_alignment<p.standing_leg_alignment:
            upper_axis=alignment(upper,axis);lower_axis=alignment(lower,axis)
            if (upper_axis is not None and lower_axis is not None
                    and abs(upper_axis)<=p.sitting_thigh_alignment and lower_axis>=p.sitting_shin_alignment):
                state=Posture.SITTING
            elif (upper_axis is not None and lower_axis is not None and torso_axis is not None
                    and torso_axis>p.lying_axis_alignment
                    and 0<upper_axis<=p.crouching_segment_alignment and 0<lower_axis<=p.crouching_segment_alignment):
                state=Posture.CROUCHING
            else:state=Posture.UNKNOWN
            previous["falling"]=False
        else:
            state=Posture.UNKNOWN;previous["falling"]=False
        previous["time"],previous["height"]=now,height
        previous["hip"],previous["last_ankle"]=hip,ankle
        return state


class ExperimentalCandidateSelector:
    """Periodic baseline probe or motion-triggered pose candidate, never a Fall decision."""
    def __init__(self,*,probe_seconds,motion_rate,hold_seconds,maximum_gap_seconds,force_probe=None):
        if any(not math.isfinite(v) or v<=0 for v in (probe_seconds,motion_rate,hold_seconds,maximum_gap_seconds)):
            raise ValueError("explicit positive experimental candidate thresholds required")
        self.probe,self.motion,self.hold,self.gap=probe_seconds,motion_rate,hold_seconds,maximum_gap_seconds
        if force_probe is not None and not callable(force_probe):raise ValueError("force probe must be a callable")
        self.force_probe=force_probe
        self._tracks={}

    def reset_camera(self,camera_id):
        for key in list(self._tracks):
            if key[0]==camera_id:del self._tracks[key]

    def __call__(self,frame,persons):
        now=frame.captured_at.timestamp();seen=set();selected=[]
        for person in persons:
            if person.track_id is None:continue
            key=(frame.camera_id,person.track_id);seen.add(key)
            old=self._tracks.get(key);center=person.box.center
            diagonal=math.hypot(person.box.x2-person.box.x1,person.box.y2-person.box.y1)
            if old is None or now<=old[0] or now-old[0]>self.gap:
                old=(now,center,now-self.probe,now)
            rate=norm(subtract(center,old[1]))/max(diagonal,1e-8)/max(now-old[0],1e-8)
            until=now+self.hold if rate>=self.motion else old[3]
            take=(self.force_probe is not None and self.force_probe(frame,person)) or now<=until or now-old[2]>=self.probe
            if take:selected.append(person)
            self._tracks[key]=(now,center,now if take else old[2],until)
        for key in list(self._tracks):
            if key[0]==frame.camera_id and key not in seen:del self._tracks[key]
        return selected
