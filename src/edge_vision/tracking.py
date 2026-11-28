from __future__ import annotations

from dataclasses import dataclass

from .inference import BoundingBox, Detection


def box_iou(left: BoundingBox, right: BoundingBox) -> float:
    intersection_width = max(0.0, min(left.x2, right.x2) - max(left.x1, right.x1))
    intersection_height = max(0.0, min(left.y2, right.y2) - max(left.y1, right.y1))
    intersection = intersection_width * intersection_height
    left_area = (left.x2 - left.x1) * (left.y2 - left.y1)
    right_area = (right.x2 - right.x1) * (right.y2 - right.y1)
    union = left_area + right_area - intersection
    return intersection / union if union > 0 else 0.0


@dataclass
class _Track:
    track_id: str
    class_name: str
    box: BoundingBox
    age: int = 1
    missed: int = 0


class IoUTracker:
    """Lightweight class-aware tracker that assigns stable IDs to real detections."""

    def __init__(self, prefix: str, iou_threshold: float = 0.30, max_missed: int = 5):
        if not 0 < iou_threshold <= 1:
            raise ValueError("iou_threshold must be in (0, 1]")
        if max_missed < 0:
            raise ValueError("max_missed cannot be negative")
        self.prefix = prefix
        self.iou_threshold = iou_threshold
        self.max_missed = max_missed
        self._tracks: dict[str, _Track] = {}
        self._next_id = 1

    def update(self, detections: list[Detection]) -> list[Detection]:
        for track in self._tracks.values():
            track.missed += 1

        candidates = sorted(
            (
                (box_iou(track.box, detection.box), track_id, detection_index)
                for track_id, track in self._tracks.items()
                for detection_index, detection in enumerate(detections)
                if track.class_name == detection.class_name
            ),
            reverse=True,
        )
        used_tracks: set[str] = set()
        used_detections: set[int] = set()
        assignments: dict[int, _Track] = {}
        for score, track_id, detection_index in candidates:
            if score < self.iou_threshold:
                break
            if track_id in used_tracks or detection_index in used_detections:
                continue
            track = self._tracks[track_id]
            track.box = detections[detection_index].box
            track.age += 1
            track.missed = 0
            assignments[detection_index] = track
            used_tracks.add(track_id)
            used_detections.add(detection_index)

        for detection_index, detection in enumerate(detections):
            if detection_index in assignments:
                continue
            track_id = f"{self.prefix}-{self._next_id:06d}"
            self._next_id += 1
            track = _Track(track_id, detection.class_name, detection.box)
            self._tracks[track_id] = track
            assignments[detection_index] = track

        self._tracks = {
            track_id: track
            for track_id, track in self._tracks.items()
            if track.missed <= self.max_missed
        }
        return [
            Detection(
                detection.class_name,
                detection.confidence,
                detection.box,
                assignments[index].track_id,
                {
                    **(detection.metadata or {}),
                    "track_age": assignments[index].age,
                    "track_missed": assignments[index].missed,
                },
            )
            for index, detection in enumerate(detections)
        ]

    @property
    def active_track_count(self) -> int:
        return len(self._tracks)
