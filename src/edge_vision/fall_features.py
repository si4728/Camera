"""Legacy-derived geometry for offline experiments; no validated posture classifier."""
import math


def extract_pose_features(frame, detection, *, keypoint_confidence):
    if not 0 < keypoint_confidence <= 1:
        raise ValueError("explicit keypoint confidence required")
    points=(detection.metadata or {}).get("keypoints")
    if frame.width<=0 or frame.height<=0 or not points or len(points)!=17:
        return {"validation_status":"unvalidated","posture":"Unknown"}
    def midpoint(a,b):
        pair=[points[a],points[b]]
        if any(len(p)!=3 or not all(math.isfinite(v) for v in p) or p[2]<keypoint_confidence
               or not 0<=p[0]<=1 or not 0<=p[1]<=1 for p in pair):
            return None
        return ((pair[0][0]+pair[1][0])/2,(pair[0][1]+pair[1][1])/2)
    def angle(a,b):
        return math.degrees(math.atan2(abs(a[0]-b[0])*frame.width,abs(a[1]-b[1])*frame.height+1e-6))
    shoulder,hip=midpoint(5,6),midpoint(11,12)
    lower=midpoint(15,16) or midpoint(13,14)
    result={"validation_status":"unvalidated","posture":"Unknown"}
    if shoulder is not None and hip is not None:
        result["torso_angle"]=angle(shoulder,hip)
    if hip is not None and lower is not None:
        result["leg_angle"]=angle(hip,lower)
    box=detection.box
    result["bbox_aspect_ratio"]=(box.x2-box.x1)*frame.width/((box.y2-box.y1)*frame.height)
    return result
