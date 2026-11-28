from __future__ import annotations

import json
import os
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .inference import PolygonRoi


ROI_SCHEMA_VERSION = 1


@dataclass(frozen=True, slots=True)
class RoiConfig:
    roi_id: str
    name: str
    points: tuple[tuple[float, float], ...]
    excluded: bool = False

    def validate(self) -> None:
        if not self.roi_id.strip() or not self.name.strip():
            raise ValueError("ROI id and name are required")
        PolygonRoi(self.roi_id, self.points, self.excluded)

    def to_dict(self) -> dict[str, Any]:
        return {
            "roi_id": self.roi_id,
            "name": self.name,
            "excluded": self.excluded,
            "points": [[x, y] for x, y in self.points],
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> RoiConfig:
        points = tuple((float(point[0]), float(point[1])) for point in value.get("points", []))
        roi = cls(
            roi_id=str(value.get("roi_id", "")),
            name=str(value.get("name", "")),
            excluded=bool(value.get("excluded", False)),
            points=points,
        )
        roi.validate()
        return roi


class JsonRoiStore:
    """Thread-safe, atomically persisted per-camera ROI configuration."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()

    def get(self, camera_id: str) -> list[RoiConfig]:
        with self._lock:
            document = self._load()
            return [RoiConfig.from_dict(value) for value in document["cameras"].get(camera_id, [])]

    def replace(self, camera_id: str, rois: list[RoiConfig]) -> None:
        if not camera_id.strip():
            raise ValueError("camera id is required")
        seen: set[str] = set()
        for roi in rois:
            roi.validate()
            if roi.roi_id in seen:
                raise ValueError(f"duplicate ROI id: {roi.roi_id}")
            seen.add(roi.roi_id)
        with self._lock:
            document = self._load()
            document["cameras"][camera_id] = [roi.to_dict() for roi in rois]
            self._save(document)

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"schema_version": ROI_SCHEMA_VERSION, "cameras": {}}
        document = json.loads(self.path.read_text(encoding="utf-8"))
        if document.get("schema_version") != ROI_SCHEMA_VERSION:
            raise ValueError("unsupported ROI schema version")
        if not isinstance(document.get("cameras"), dict):
            raise ValueError("invalid ROI configuration")
        return document

    def _save(self, document: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(
            dir=self.path.parent, prefix=f".{self.path.name}.", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(document, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise


class MemoryRoiStore:
    """Ephemeral ROI store for tests and non-persistent embedded use."""

    def __init__(self):
        self._values: dict[str, list[RoiConfig]] = {}
        self._lock = threading.RLock()

    def get(self, camera_id: str) -> list[RoiConfig]:
        with self._lock:
            return list(self._values.get(camera_id, []))

    def replace(self, camera_id: str, rois: list[RoiConfig]) -> None:
        seen: set[str] = set()
        for roi in rois:
            roi.validate()
            if roi.roi_id in seen:
                raise ValueError(f"duplicate ROI id: {roi.roi_id}")
            seen.add(roi.roi_id)
        with self._lock:
            self._values[camera_id] = list(rois)
