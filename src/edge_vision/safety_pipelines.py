"""Offline PPE/Fall contracts. No production policy defaults or alarm side effects."""
from dataclasses import dataclass,field
from enum import StrEnum
import math

from .inference import Detection, FeatureDefinition, ModelBinding, filter_by_rois


class PpeState(StrEnum):
    WORN = "Worn"
    NOT_WORN = "NotWorn"
    INCORRECT = "Incorrect"
    UNKNOWN = "Unknown"


class Posture(StrEnum):
    STANDING = "Standing"
    WALKING = "Walking"
    BENDING = "Bending"
    CROUCHING = "Crouching"
    SITTING = "Sitting"
    FALLING = "Falling"
    LYING = "Lying"
    UNKNOWN = "Unknown"


@dataclass(frozen=True)
class PpeResult:
    camera_id: str
    track_id: str | None
    states: dict[str, PpeState]
    confidences: dict = field(default_factory=dict)
    unknown_reasons: dict = field(default_factory=dict)


class PpePipeline:
    def __init__(self, person_model, ppe_model, *, required_items, label_map,
                 confidence, minimum_person_height_pixels, rois=()):
        if not required_items or len(set(required_items)) != len(required_items):
            raise ValueError("unique required PPE items must be explicitly supplied")
        if not 0 < confidence <= 1 or minimum_person_height_pixels <= 0:
            raise ValueError("explicit positive PPE thresholds are required")
        self.items = tuple(required_items)
        self.label_map = {label: (item, PpeState(state)) for label, (item, state) in label_map.items()}
        if any(item not in self.items for item, _ in self.label_map.values()):
            raise ValueError("label mapping contains an unconfigured item")
        self.confidence = confidence
        self.minimum_height = minimum_person_height_pixels
        self.rois = list(rois)
        self.definition = FeatureDefinition("ppe", (
            ModelBinding("persons", person_model, ("object-detection",), ("person",)),
            ModelBinding("equipment", ppe_model, ("object-detection",), tuple(label_map)),
        ))

    def evaluate(self, frame, model_outputs):
        persons = filter_by_rois([p for p in model_outputs["persons"] if p.class_name == "person"], self.rois)
        observations = {id(p): {item: set() for item in self.items} for p in persons}
        scores={}
        for equipment in model_outputs["equipment"]:
            if equipment.confidence < self.confidence or equipment.class_name not in self.label_map:
                continue
            x, y = equipment.box.center
            owners = [p for p in persons if p.box.x1 <= x <= p.box.x2 and p.box.y1 <= y <= p.box.y2]
            # Overlapping people cannot establish ownership from a 2D center alone.
            if len(owners) == 1:
                item, state = self.label_map[equipment.class_name]
                observations[id(owners[0])][item].add(state)
                score_key=(id(owners[0]),item,state)
                scores[score_key]=max(scores.get(score_key,0),equipment.confidence)
        result = []
        for person in persons:
            visible = (frame.height > 0 and (person.box.y2-person.box.y1)*frame.height >= self.minimum_height
                       and not (person.metadata or {}).get("occluded")
                       and not (person.metadata or {}).get("out_of_view"))
            states = {item: (next(iter(values)) if visible and len(values) == 1 else PpeState.UNKNOWN)
                      for item, values in observations[id(person)].items()}
            confidences={item:(scores.get((id(person),item,state)) if state!=PpeState.UNKNOWN else None)
                         for item,state in states.items()}
            reasons={item: ("occluded" if (person.metadata or {}).get("occluded") else
                "out_of_view" if (person.metadata or {}).get("out_of_view") else
                "small_target" if not visible else "conflicting_equipment" if len(observations[id(person)][item])>1 else
                "equipment_missing_low_confidence_or_ambiguous_owner") for item,state in states.items() if state==PpeState.UNKNOWN}
            result.append(PpeResult(frame.camera_id, person.track_id, states,confidences,reasons))
        return result


@dataclass(frozen=True)
class FallResult:
    camera_id: str
    track_id: str | None
    posture: Posture
    confirmed: bool
    unknown_reasons: tuple = ()
    pose_metadata: dict = field(default_factory=dict)


class FallPipeline:
    """Consumes candidate pose observations; confirms only Falling -> continuous Lying.

    posture_classifier(frame, detection) must return a Posture. An ONNX pose model
    alone does not supply a posture label. Candidate selection is supplied by the
    caller, so pose inference is not silently run for every camera frame.
    """
    def __init__(self, *, posture_classifier, lying_seconds, maximum_gap_seconds, rois=()):
        if any(not math.isfinite(v) or v <= 0 for v in (lying_seconds, maximum_gap_seconds)):
            raise ValueError("explicit finite positive Fall durations are required")
        self.classify = posture_classifier
        self.lying_seconds = lying_seconds
        self.maximum_gap = maximum_gap_seconds
        self.rois = list(rois)
        self._tracks = {}

    def evaluate(self, frame, candidates, *, evaluated_track_ids=None):
        now = frame.captured_at.timestamp()
        for key, history in list(self._tracks.items()):
            if key[0] == frame.camera_id and now-history[0] > self.maximum_gap:
                del self._tracks[key]
                if hasattr(self.classify,"reset_track"):
                    self.classify.reset_track(*key)
        result = []
        seen = set()
        for detection in filter_by_rois(candidates, self.rois):
            if detection.class_name != "person":
                continue
            posture = Posture(self.classify(frame, detection))
            key = (frame.camera_id, detection.track_id)
            confirmed = False
            if detection.track_id is not None:
                if key in seen:
                    raise ValueError("duplicate person track in candidate frame")
                seen.add(key)
                last, armed, lying = self._tracks.get(key, (now, False, None))
                if now <= last and key in self._tracks:
                    raise ValueError("Fall frame timestamps must strictly increase per track")
                if posture == Posture.FALLING:
                    armed, lying = True, None
                elif posture == Posture.LYING and armed:
                    lying = now if lying is None else lying
                    confirmed = now-lying >= self.lying_seconds
                else:
                    armed, lying = False, None
                self._tracks[key] = (now, armed, lying)
            reason=getattr(self.classify,"last_unknown_reason","pose_or_reference_unresolved")
            result.append(FallResult(frame.camera_id, detection.track_id, posture, confirmed,
                (reason,) if posture==Posture.UNKNOWN else (),detection.metadata or {}))
        # Absence interrupts the continuous evidence requirement.
        for key in list(self._tracks):
            if (key[0] == frame.camera_id and key not in seen
                    and (evaluated_track_ids is None or key[1] in evaluated_track_ids)):
                del self._tracks[key]
                if hasattr(self.classify,"reset_track"):
                    self.classify.reset_track(*key)
        return result

    def observe_tracks(self, frame, persons):
        present={p.track_id for p in persons}
        for key in list(self._tracks):
            if key[0]==frame.camera_id and key[1] not in present:
                del self._tracks[key]
                if hasattr(self.classify,"reset_track"):
                    self.classify.reset_track(*key)

    def remove_camera(self, camera_id):
        for key in list(self._tracks):
            if key[0] == camera_id:
                del self._tracks[key]
        if hasattr(self.classify,"reset_camera"):
            self.classify.reset_camera(camera_id)


class CandidateFallRunner:
    """Pose runs only when explicitly selected, tracked person candidates exist."""
    def __init__(self, pose_model, pipeline, *, minimum_overlap):
        if not 0 < minimum_overlap <= 1:
            raise ValueError("explicit pose association overlap is required")
        self.pose_model, self.pipeline = pose_model, pipeline
        self.minimum_overlap = minimum_overlap

    def process(self, frame, candidates):
        candidates = [p for p in filter_by_rois(candidates, self.pipeline.rois)
                      if p.class_name == "person" and p.track_id is not None]
        poses = self.pose_model.infer(frame) if candidates else []
        self.last_pose_outputs=list(poses)
        matches = []
        for pose in poses:
            owners = []
            for person in candidates:
                a, b = pose.box, person.box
                intersection = max(0, min(a.x2,b.x2)-max(a.x1,b.x1))*max(0,min(a.y2,b.y2)-max(a.y1,b.y1))
                union = (a.x2-a.x1)*(a.y2-a.y1)+(b.x2-b.x1)*(b.y2-b.y1)-intersection
                if intersection/union >= self.minimum_overlap:
                    owners.append(person)
            if len(owners) == 1:
                matches.append((pose, owners[0]))
        counts = {}
        for _, person in matches:
            counts[person.track_id] = counts.get(person.track_id, 0)+1
        associated = [Detection(pose.class_name, pose.confidence, pose.box, person.track_id,
                      {**(person.metadata or {}), **(pose.metadata or {}),
                       "occluded":bool((person.metadata or {}).get("occluded") or (pose.metadata or {}).get("occluded")),
                       "out_of_view":bool((person.metadata or {}).get("out_of_view") or (pose.metadata or {}).get("out_of_view"))})
                      for pose, person in matches if counts[person.track_id] == 1]
        return self.pipeline.evaluate(frame, associated, evaluated_track_ids={p.track_id for p in candidates})
