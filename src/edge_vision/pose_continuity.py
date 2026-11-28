"""Experimental continuity evidence for established person IDs, never new person proposals."""
from dataclasses import replace
import math
from .tracking import box_iou

class PoseContinuityBridge:
    def __init__(self,*,maximum_detector_gap=2,maximum_pose_gap=.5,minimum_overlap=.3,
                 keypoint_confidence=.6,maximum_joint_rate=4,required_person_observations=2):
        if any(not math.isfinite(v) or v<=0 for v in (maximum_detector_gap,maximum_pose_gap,maximum_joint_rate)):raise ValueError('positive finite bounded gaps/rate required')
        if not 0<minimum_overlap<=1 or not 0<keypoint_confidence<=1:raise ValueError('invalid confidence/overlap')
        if required_person_observations<2:raise ValueError('repeated person + pose evidence required')
        self.detector_gap=maximum_detector_gap;self.pose_gap=maximum_pose_gap;self.overlap=minimum_overlap
        self.confidence=keypoint_confidence;self.rate=maximum_joint_rate;self.observations=required_person_observations
        self._tracks={};self.last_rejections=[]

    def _valid(self,pose,frame):
        points=(pose.metadata or {}).get('keypoints');required=(5,6,11,12,13,14,15,16)
        try:
            if pose.confidence<self.confidence or (pose.metadata or {}).get('occluded') or (pose.metadata or {}).get('out_of_view'):return False
            if len(points)!=17:return False
            if any(len(points[i])!=3 or not all(math.isfinite(v) for v in points[i]) or not self.confidence<=points[i][2]<=1 or not 0<=points[i][0]<=1 or not 0<=points[i][1]<=1 for i in required):return False
            span=math.hypot((pose.box.x2-pose.box.x1)*frame.width,(pose.box.y2-pose.box.y1)*frame.height)
            return span/math.hypot(frame.width,frame.height)>=.08
        except (TypeError,ValueError,IndexError,ZeroDivisionError):return False

    def update(self,frame,persons,poses):
        self.last_rejections=[];now=frame.captured_at.timestamp();camera=frame.camera_id
        if frame.width<=0 or frame.height<=0 or frame.captured_at.tzinfo is None:raise ValueError('valid timestamp and dimensions required')
        valid=[p for p in poses if p.class_name=='person' and self._valid(p,frame)]
        present={p.track_id:p for p in persons if p.class_name=='person' and p.track_id is not None}
        for key,history in list(self._tracks.items()):
            if key[0]!=camera:continue
            if history['size']!=(frame.width,frame.height) or now<=history['time'] or now-history['time']>self.pose_gap or now-history['detector_time']>self.detector_gap:
                del self._tracks[key];self.last_rejections.append('expired_or_nonmonotonic')
        # Ground every anchor in uniquely matched current person detector output.
        for track,person in present.items():
            key=(camera,track);matches=[p for p in valid if box_iou(person.box,p.box)>=.5]
            unique=not (person.metadata or {}).get('occluded') and not (person.metadata or {}).get('out_of_view') and len(matches)==1 and sum(box_iou(other.box,matches[0].box)>=.5 for other in present.values())==1
            if not unique:
                self._tracks.pop(key,None);self.last_rejections.append('unverified_or_ambiguous_person_anchor');continue
            old=self._tracks.get(key);self._tracks[key]={'time':now,'detector_time':now,'pose':matches[0],'size':(frame.width,frame.height),
                'observations':old['observations']+1 if old else 1}
        edges={}
        for key,old in list(self._tracks.items()):
            if key[0]!=camera or key[1] in present:continue
            if old['observations']<self.observations:
                del self._tracks[key];self.last_rejections.append('insufficient_verified_history');continue
            dt=now-old['time'];previous=old['pose'];diagonal=math.hypot((previous.box.x2-previous.box.x1)*frame.width,(previous.box.y2-previous.box.y1)*frame.height)
            indices=[]
            for i,p in enumerate(valid):
                if any(box_iou(person.box,p.box)>=self.overlap for person in present.values()):continue
                if box_iou(previous.box,p.box)<self.overlap:continue
                a=previous.metadata['keypoints'];b=p.metadata['keypoints']
                displacement=math.sqrt(sum(((a[j][0]-b[j][0])*frame.width)**2+((a[j][1]-b[j][1])*frame.height)**2 for j in (5,6,11,12,13,14,15,16))/8)
                if displacement/max(diagonal*dt,1e-9)<=self.rate:indices.append(i)
            edges[key]=indices
        evidence=[]
        for key,indices in edges.items():
            if len(indices)!=1 or sum(indices[0] in others for others in edges.values())!=1:
                self._tracks.pop(key,None);self.last_rejections.append('missing_or_ambiguous_pose_continuity');continue
            pose=valid[indices[0]];old=self._tracks[key];old['time']=now;old['pose']=pose
            evidence.append(replace(pose,track_id=key[1],metadata={**pose.metadata,'continuity_only':True,
                'person_detector_missing':True,'seconds_since_person_detector':now-old['detector_time']}))
        return evidence
