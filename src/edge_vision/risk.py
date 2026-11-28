from __future__ import annotations

import math

from .inference import BoundingBox, Detection


def normalized_box_gap(left: BoundingBox, right: BoundingBox) -> float:
    horizontal = max(left.x1 - right.x2, right.x1 - left.x2, 0.0)
    vertical = max(left.y1 - right.y2, right.y1 - left.y2, 0.0)
    return math.hypot(horizontal, vertical)


class ForkliftPersonRiskEvaluator:
    """Creates tracked proximity-risk candidates from person/forklift detections."""

    def __init__(self, warning_gap: float = 0.08, critical_gap: float = 0.03):
        if not 0 <= critical_gap <= warning_gap <= 1:
            raise ValueError("risk gaps must satisfy 0 <= critical <= warning <= 1")
        self.warning_gap = warning_gap
        self.critical_gap = critical_gap

    def evaluate(self, detections: list[Detection]) -> list[Detection]:
        people = [item for item in detections if item.class_name == "person"]
        forklifts = [item for item in detections if item.class_name == "forklift"]
        risks: list[Detection] = []
        for person in people:
            for forklift in forklifts:
                gap = normalized_box_gap(person.box, forklift.box)
                if gap > self.warning_gap:
                    continue
                severity = "critical" if gap <= self.critical_gap else "warning"
                union = BoundingBox(
                    min(person.box.x1, forklift.box.x1),
                    min(person.box.y1, forklift.box.y1),
                    max(person.box.x2, forklift.box.x2),
                    max(person.box.y2, forklift.box.y2),
                )
                person_id = person.track_id or "person-untracked"
                forklift_id = forklift.track_id or "forklift-untracked"
                risks.append(
                    Detection(
                        "forklift_person_risk",
                        min(person.confidence, forklift.confidence),
                        union,
                        f"{forklift_id}+{person_id}",
                        {
                            "severity": severity,
                            "normalized_gap": round(gap, 6),
                            "person_track_id": person.track_id,
                            "forklift_track_id": forklift.track_id,
                        },
                    )
                )
        return risks
