from __future__ import annotations

import json
import os
import tempfile
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .domain import Frame
from .field_capture import frame_as_jpeg


LABELING_SCHEMA_VERSION = 1
DEFAULT_LABEL_CLASSES = ("forklift", "person", "drum")


class LabelingStore:
    """Persists frozen camera frames and reviewed bounding-box annotations."""

    def __init__(self, root: Path, default_classes: tuple[str, ...] = DEFAULT_LABEL_CLASSES):
        self.root = Path(root)
        self._default_classes = self._validate_classes(list(default_classes))
        self._lock = threading.RLock()

    @property
    def classes_path(self) -> Path:
        return self.root / "classes.json"

    def classes(self) -> list[str]:
        with self._lock:
            if not self.classes_path.exists():
                return list(self._default_classes)
            document = json.loads(self.classes_path.read_text(encoding="utf-8"))
            if document.get("schema_version") != LABELING_SCHEMA_VERSION:
                raise ValueError("unsupported labeling class schema version")
            return self._validate_classes(document.get("classes"))

    def replace_classes(self, values: list[str]) -> list[str]:
        classes = self._validate_classes(values)
        with self._lock:
            self._atomic_json(
                self.classes_path,
                {
                    "schema_version": LABELING_SCHEMA_VERSION,
                    "updated_at": datetime.now(UTC).isoformat(),
                    "classes": classes,
                },
            )
        return classes

    def capture(self, camera_id: str, frame: Frame) -> dict[str, Any]:
        if not camera_id or frame.camera_id != camera_id:
            raise ValueError("camera frame does not match the requested camera")
        payload = frame_as_jpeg(frame)
        capture_id = uuid.uuid4().hex
        created_at = datetime.now(UTC).isoformat()
        image_path = self.root / "images" / f"{capture_id}.jpg"
        annotation_path = self.root / "annotations" / f"{capture_id}.json"
        document = {
            "schema_version": LABELING_SCHEMA_VERSION,
            "capture_id": capture_id,
            "camera_id": camera_id,
            "created_at": created_at,
            "frame_captured_at": frame.captured_at.isoformat(),
            "frame_sequence": frame.sequence,
            "width": frame.width,
            "height": frame.height,
            "image": f"images/{capture_id}.jpg",
            "review_status": "pending",
            "class_names": self.classes(),
            "boxes": [],
        }
        with self._lock:
            image_path.parent.mkdir(parents=True, exist_ok=True)
            annotation_path.parent.mkdir(parents=True, exist_ok=True)
            self._atomic_bytes(image_path, payload)
            try:
                self._atomic_json(annotation_path, document)
            except BaseException:
                image_path.unlink(missing_ok=True)
                raise
        return document

    def get(self, capture_id: str) -> dict[str, Any]:
        path = self._annotation_path(capture_id)
        with self._lock:
            if not path.is_file():
                raise KeyError(capture_id)
            document = json.loads(path.read_text(encoding="utf-8"))
        if document.get("schema_version") != LABELING_SCHEMA_VERSION:
            raise ValueError("unsupported labeling annotation schema version")
        return document

    def image_path(self, capture_id: str) -> Path:
        document = self.get(capture_id)
        expected = f"images/{capture_id}.jpg"
        if document.get("image") != expected:
            raise ValueError("invalid labeling image reference")
        path = self.root / expected
        if not path.is_file():
            raise FileNotFoundError(path)
        return path

    def captures(self, review_status: str | None = None) -> list[dict[str, Any]]:
        annotation_root = self.root / "annotations"
        if not annotation_root.exists():
            return []
        values = []
        with self._lock:
            for path in annotation_root.glob("*.json"):
                document = json.loads(path.read_text(encoding="utf-8"))
                if document.get("schema_version") != LABELING_SCHEMA_VERSION:
                    raise ValueError("unsupported labeling annotation schema version")
                if review_status is None or document.get("review_status") == review_status:
                    values.append(document)
        return sorted(values, key=lambda item: (item.get("created_at", ""), item["capture_id"]))

    def save_annotations(self, capture_id: str, values: list[dict[str, Any]]) -> dict[str, Any]:
        if not isinstance(values, list) or len(values) > 500:
            raise ValueError("boxes must be a list with at most 500 items")
        with self._lock:
            document = self.get(capture_id)
            classes = self.classes()
            boxes = [self._validate_box(value, classes) for value in values]
            document.update(
                {
                    "review_status": "labeled",
                    "labeled_at": datetime.now(UTC).isoformat(),
                    "class_names": classes,
                    "boxes": boxes,
                }
            )
            self._atomic_json(self._annotation_path(capture_id), document)
            label_path = self.root / "labels" / f"{capture_id}.txt"
            lines = []
            for box in boxes:
                width = box["x2"] - box["x1"]
                height = box["y2"] - box["y1"]
                center_x = box["x1"] + width / 2
                center_y = box["y1"] + height / 2
                lines.append(
                    f"{classes.index(box['class_name'])} {center_x:.8f} {center_y:.8f} "
                    f"{width:.8f} {height:.8f}"
                )
            self._atomic_bytes(
                label_path,
                ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8"),
            )
        return document

    @staticmethod
    def _validate_classes(values: Any) -> list[str]:
        if not isinstance(values, list) or not 1 <= len(values) <= 100:
            raise ValueError("classes must contain 1 to 100 items")
        result: list[str] = []
        seen: set[str] = set()
        for value in values:
            if not isinstance(value, str):
                raise ValueError("each class must be a string")
            name = value.strip()
            if not name or len(name) > 64 or any(ord(character) < 32 for character in name):
                raise ValueError("class names must contain 1 to 64 printable characters")
            key = name.casefold()
            if key in seen:
                raise ValueError("class names must be unique")
            seen.add(key)
            result.append(name)
        return result

    @staticmethod
    def _validate_box(value: Any, classes: list[str]) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise ValueError("each box must be an object")
        class_name = value.get("class_name")
        if class_name not in classes:
            raise ValueError(f"unknown labeling class: {class_name}")
        try:
            x1, y1, x2, y2 = (float(value[name]) for name in ("x1", "y1", "x2", "y2"))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("box coordinates must be numbers") from exc
        if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
            raise ValueError("box coordinates must satisfy 0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1")
        if x2 - x1 < 0.002 or y2 - y1 < 0.002:
            raise ValueError("labeling box is too small")
        return {
            "class_name": class_name,
            "x1": round(x1, 8),
            "y1": round(y1, 8),
            "x2": round(x2, 8),
            "y2": round(y2, 8),
        }

    def _annotation_path(self, capture_id: str) -> Path:
        try:
            normalized = uuid.UUID(capture_id).hex
        except (ValueError, AttributeError) as exc:
            raise KeyError(capture_id) from exc
        if normalized != capture_id:
            raise KeyError(capture_id)
        return self.root / "annotations" / f"{normalized}.json"

    @staticmethod
    def _atomic_bytes(path: Path, payload: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    def _atomic_json(self, path: Path, document: dict[str, Any]) -> None:
        self._atomic_bytes(
            path,
            json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8"),
        )
