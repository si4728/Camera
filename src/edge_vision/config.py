from __future__ import annotations

import json
import os
import tempfile
import threading
from dataclasses import replace
from pathlib import Path

from .domain import CameraConfig
from .detection_storage_config import DetectionStorageConfig


SCHEMA_VERSION = 1
MAX_ACTIVE_CAMERAS = 6


def validate_camera_set(cameras: list[CameraConfig]) -> None:
    ids: set[str] = set()
    active = 0
    for camera in cameras:
        camera.validate()
        if camera.id in ids:
            raise ValueError(f"duplicate camera id: {camera.id}")
        ids.add(camera.id)
        active += int(camera.enabled)
    if active > MAX_ACTIVE_CAMERAS:
        raise ValueError(
            f"at most {MAX_ACTIVE_CAMERAS} cameras may be enabled; got {active}"
        )


class JsonConfigStore:
    """Versioned config store using same-directory atomic replacement."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()

    def load_cameras(self) -> list[CameraConfig]:
        with self._lock:
            if not self.path.exists():
                return []
            document = json.loads(self.path.read_text(encoding="utf-8"))
            if document.get("schema_version") != SCHEMA_VERSION:
                raise ValueError("unsupported config schema version")
            cameras = [CameraConfig.from_dict(item) for item in document.get("cameras", [])]
            validate_camera_set(cameras)
            return cameras

    def save_cameras(self, cameras: list[CameraConfig]) -> None:
        validate_camera_set(cameras)
        with self._lock:
            document=self._document()
            document["cameras"]=[camera.to_dict() for camera in cameras]
            self._write_document(document)

    def update_camera_enabled(self, camera_id: str, enabled: bool, *, expected=None) -> CameraConfig:
        """Change only enabled, preserving concurrent edits to other camera/settings fields."""
        if type(enabled) is not bool:
            raise ValueError("enabled must be boolean")
        with self._lock:
            document = self._document()
            entry = next((c for c in document.get("cameras", []) if c.get("id") == camera_id), None)
            if entry is None:
                raise KeyError(camera_id)
            current = CameraConfig.from_dict(entry)
            if expected is not None and current != expected:
                raise RuntimeError("camera_configuration_changed")
            candidate = replace(current, enabled=enabled)
            entry["enabled"] = enabled
            validate_camera_set([CameraConfig.from_dict(c) for c in document["cameras"]])
            self._write_document(document)
            return candidate

    def _document(self):
        if not self.path.exists():return {"schema_version":SCHEMA_VERSION,"cameras":[]}
        document=json.loads(self.path.read_text(encoding="utf-8"))
        if document.get("schema_version")!=SCHEMA_VERSION:raise ValueError("unsupported config schema version")
        return document

    def load_detection_storage(self):
        with self._lock:
            return DetectionStorageConfig.from_dict(self._document().get("detection_storage",{}))

    def save_detection_storage(self,settings: DetectionStorageConfig):
        with self._lock:
            document=self._document()
            document["detection_storage"]=settings.to_dict()
            self._write_document(document)

    def load_distance_policy(self, camera_id):
        from .distance_policy import DistancePolicyStore
        from .distance_policy import DistancePolicy
        with self._lock:
            reference = self._document().get("distance_policy_file")
            if reference is None:
                return DistancePolicy()
            if not isinstance(reference, str) or not reference.strip():
                raise ValueError("distance_policy_file must be null or a nonempty path")
            policy_path = Path(reference)
            if not policy_path.is_absolute():
                policy_path = self.path.resolve().parent / policy_path
            if not policy_path.is_file():
                raise ValueError("explicit distance_policy_file is missing or not a file")
            return DistancePolicyStore(policy_path).get(camera_id)

    def load_vehicle_detection(self):
        from .vehicle_detection import VehicleDetectionConfig
        with self._lock:return VehicleDetectionConfig(**self._document().get('vehicle_detection',{}))

    def load_confidence_policy(self):
        from .confidence_policy import ConfidencePolicy
        with self._lock:return ConfidencePolicy(**self._document().get('confidence_policy',{}))

    def save_confidence_policy(self,policy):
        with self._lock:
            document=self._document();document['confidence_policy']=policy.to_dict();self._write_document(document)

    def load_video_recording(self,camera_id):
        from .video_recording import VideoRecordingConfig
        with self._lock:
            section=self._document().get("video_recording",{})
            return VideoRecordingConfig(**{**section.get("defaults",{}),**section.get("cameras",{}).get(camera_id,{})})

    def video_judgment_enabled(self):
        with self._lock:
            value=self._document().get("video_judgment",{}).get("enabled",False)
            if type(value) is not bool:raise ValueError("video judgment enabled must be boolean")
            return value

    def update_video_recording(self,camera_id,**changes):
        """Atomically update only requested camera fields, preserving file edits."""
        from .video_recording import VideoRecordingConfig
        with self._lock:
            document=self._document()
            section=document.setdefault("video_recording",{"defaults":{},"cameras":{}})
            overrides=section.setdefault("cameras",{}).get(camera_id,{})
            settings=VideoRecordingConfig(**{**section.get("defaults",{}),**overrides,**changes})
            section["cameras"][camera_id]={**overrides,**changes}
            self._write_document(document)
            return settings

    def save_video_recording(self,settings,*,camera_id=None):
        with self._lock:
            document=self._document();section=document.setdefault("video_recording",{"defaults":{},"cameras":{}})
            if camera_id is None:section["defaults"]=settings.to_dict()
            else:section.setdefault("cameras",{})[camera_id]=settings.to_dict()
            self._write_document(document)

    def _write_document(self,document):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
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


class CameraRegistry:
    def __init__(self, store: JsonConfigStore):
        self.store = store
        self._lock = threading.RLock()
        self._cameras = {camera.id: camera for camera in store.load_cameras()}

    def list(self) -> list[CameraConfig]:
        with self._lock:
            return list(self._cameras.values())

    def get(self, camera_id: str) -> CameraConfig:
        with self._lock:
            try:
                return self._cameras[camera_id]
            except KeyError as exc:
                raise KeyError(f"unknown camera: {camera_id}") from exc

    def upsert(self, camera: CameraConfig) -> None:
        camera.validate()
        with self._lock:
            updated = {**self._cameras, camera.id: camera}
            cameras = list(updated.values())
            validate_camera_set(cameras)
            self.store.save_cameras(cameras)
            self._cameras = updated

    def remove(self, camera_id: str) -> None:
        with self._lock:
            if camera_id not in self._cameras:
                raise KeyError(f"unknown camera: {camera_id}")
            del self._cameras[camera_id]
            self.store.save_cameras(list(self._cameras.values()))
