from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np

from .domain import Frame
from .events import Event
from .inference import Detection


class EventEvidenceStore:
    """Writes annotated event frames and returns events linked to their evidence."""

    def __init__(self, root: Path,confidence_policy=None,legacy_root=None):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        from .confidence_policy import ConfidencePolicy
        self.confidence_policy=confidence_policy or ConfidencePolicy()
        self.legacy_root=Path(legacy_root).resolve() if legacy_root is not None else None

    def save(self, event: Event, frame: Frame, detections: list[Detection]) -> Event:
        if frame.codec != "mjpeg":
            raise ValueError("event evidence currently requires a JPEG frame")
        image = cv2.imdecode(np.frombuffer(frame.payload, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("event frame is not a decodable JPEG image")
        height, width = image.shape[:2]
        colors = {
            "person": (80, 200, 70),
            "forklift": (20, 120, 245),
            "forklift_person_risk": (30, 30, 230),
        }
        for detection in detections:
            if detection.confidence<self.confidence_policy.box_threshold_for(frame.camera_id):continue
            box = detection.box
            x1, y1 = int(box.x1 * width), int(box.y1 * height)
            x2, y2 = int(box.x2 * width), int(box.y2 * height)
            color = colors.get(detection.class_name, (0, 210, 240))
            thickness = 4 if detection.class_name == "forklift_person_risk" else 2
            cv2.rectangle(image, (x1, y1), (x2, y2), color, thickness)
            track = f" #{detection.track_id}" if detection.track_id else ""
            label = f"{detection.class_name}{track} {detection.confidence:.2f}"
            cv2.putText(
                image, label, (x1, max(18, y1 - 7)), cv2.FONT_HERSHEY_SIMPLEX,
                0.55, color, 2, cv2.LINE_AA,
            )

        day = event.occurred_at.strftime("%Y-%m-%d")
        relative = Path(event.camera_id) / day / f"{event.event_id}.jpg"
        target = self.root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 92])
        if not ok:
            raise RuntimeError("failed to encode event evidence image")
        temporary = target.with_suffix(".tmp")
        temporary.write_bytes(encoded.tobytes())
        temporary.replace(target)
        metadata = {
            **event.metadata,
            "evidence_image": relative.as_posix(),
            "frame_sequence": frame.sequence,
            "frame_width": width,
            "frame_height": height,
        }
        return replace(event, metadata=metadata)

    def path_for(self, event: Event) -> Path:
        relative = event.metadata.get("evidence_image")
        if not isinstance(relative, str) or not relative:
            raise KeyError(f"event has no evidence image: {event.event_id}")
        root=self.legacy_root if self.legacy_root is not None and not event.metadata.get('frame_assets') else self.root
        candidate = (root / relative).resolve()
        if candidate != root and root not in candidate.parents:
            raise ValueError("event evidence path escapes storage root")
        if not candidate.is_file():
            raise FileNotFoundError(candidate)
        return candidate
