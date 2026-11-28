from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Protocol

from .domain import Frame


@dataclass(frozen=True, slots=True)
class BoundingBox:
    x1: float
    y1: float
    x2: float
    y2: float

    def __post_init__(self) -> None:
        if self.x1 < 0 or self.y1 < 0 or self.x2 > 1 or self.y2 > 1:
            raise ValueError("bounding box coordinates must be normalized to 0..1")
        if self.x1 >= self.x2 or self.y1 >= self.y2:
            raise ValueError("bounding box must have a positive area")

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x1 + self.x2) / 2, (self.y1 + self.y2) / 2)


@dataclass(frozen=True, slots=True)
class Detection:
    class_name: str
    confidence: float
    box: BoundingBox
    track_id: str | None = None
    metadata: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if not 0 <= self.confidence <= 1:
            raise ValueError("confidence must be between 0 and 1")


@dataclass(frozen=True, slots=True)
class ModelDescriptor:
    model_id: str
    version: str
    runtime: str
    task: str
    input_width: int
    input_height: int
    preprocess_version: str
    labels: tuple[str, ...]
    device: str = "cpu"

    def __post_init__(self) -> None:
        if self.device not in {"cpu"}:
            raise ValueError("edge product models must target the cpu device")

    def compatibility_key(self) -> tuple[str, int, int, str, str]:
        return (
            self.task,
            self.input_width,
            self.input_height,
            self.preprocess_version,
            self.device,
        )


class ModelPlugin(Protocol):
    @property
    def descriptor(self) -> ModelDescriptor: ...
    def infer(self, frame: Frame) -> list[Detection]: ...
    def close(self) -> None: ...


class FeaturePipeline(Protocol):
    @property
    def pipeline_id(self) -> str: ...
    def evaluate(self, frame: Frame, shared_detections: list[Detection]) -> Any: ...


@dataclass(frozen=True, slots=True)
class ModelBinding:
    """Binds one active model to a named role inside a feature pipeline."""

    role: str
    model_id: str
    accepted_tasks: tuple[str, ...] = ()
    required_labels: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.role or not self.model_id:
            raise ValueError("model binding role and model id are required")


@dataclass(frozen=True, slots=True)
class FeatureDefinition:
    """Describes every model role used by one independently configurable feature."""

    feature_id: str
    models: tuple[ModelBinding, ...]

    def __post_init__(self) -> None:
        if not self.feature_id:
            raise ValueError("feature id is required")
        if not self.models:
            raise ValueError("feature requires at least one model binding")
        roles = [binding.role for binding in self.models]
        if len(roles) != len(set(roles)):
            raise ValueError(f"duplicate model role in feature {self.feature_id}")


class MultiModelFeaturePipeline(Protocol):
    @property
    def definition(self) -> FeatureDefinition: ...
    def evaluate(self, frame: Frame, model_outputs: dict[str, list[Detection]]) -> Any: ...


class ModelRegistry:
    """Keeps versioned model plug-ins and supports explicit rollback."""

    def __init__(self):
        self._plugins: dict[tuple[str, str], ModelPlugin] = {}
        self._active: dict[str, str] = {}
        self._history: dict[str, list[str]] = {}
        self._lock = threading.RLock()

    def register(self, plugin: ModelPlugin) -> None:
        descriptor = plugin.descriptor
        if not descriptor.model_id or not descriptor.version:
            raise ValueError("model id and version are required")
        key = (descriptor.model_id, descriptor.version)
        with self._lock:
            if key in self._plugins:
                raise ValueError(f"model already registered: {key}")
            self._plugins[key] = plugin

    def activate(self, model_id: str, version: str, require_compatible: bool = True) -> None:
        key = (model_id, version)
        with self._lock:
            if key not in self._plugins:
                raise KeyError(f"unknown model: {model_id}@{version}")
            current_version = self._active.get(model_id)
            if current_version == version:
                return
            if current_version and require_compatible:
                current = self._plugins[(model_id, current_version)].descriptor
                candidate = self._plugins[key].descriptor
                if current.compatibility_key() != candidate.compatibility_key():
                    raise ValueError(
                        "model activation requires incompatible configuration migration"
                    )
            if current_version:
                self._history.setdefault(model_id, []).append(current_version)
            self._active[model_id] = version

    def active(self, model_id: str) -> ModelPlugin:
        with self._lock:
            try:
                return self._plugins[(model_id, self._active[model_id])]
            except KeyError as exc:
                raise KeyError(f"no active model: {model_id}") from exc

    def rollback(self, model_id: str) -> str:
        with self._lock:
            history = self._history.get(model_id, [])
            if not history:
                raise ValueError(f"no rollback target for model: {model_id}")
            previous = history.pop()
            self._active[model_id] = previous
            return previous

    def validate_binding(self, binding: ModelBinding) -> ModelPlugin:
        plugin = self.active(binding.model_id)
        descriptor = plugin.descriptor
        if binding.accepted_tasks and descriptor.task not in binding.accepted_tasks:
            raise ValueError(
                f"model {descriptor.model_id} task {descriptor.task!r} is not accepted "
                f"for role {binding.role!r}"
            )
        missing = set(binding.required_labels) - set(descriptor.labels)
        if missing:
            raise ValueError(
                f"model {descriptor.model_id} is missing labels for role {binding.role!r}: "
                f"{sorted(missing)}"
            )
        return plugin


@dataclass(frozen=True, slots=True)
class PolygonRoi:
    roi_id: str
    points: tuple[tuple[float, float], ...]
    excluded: bool = False

    def __post_init__(self) -> None:
        if len(self.points) < 3:
            raise ValueError("polygon ROI requires at least three points")
        if any(not (0 <= x <= 1 and 0 <= y <= 1) for x, y in self.points):
            raise ValueError("ROI coordinates must be normalized to 0..1")

    def contains(self, point: tuple[float, float]) -> bool:
        x, y = point
        inside = False
        previous = len(self.points) - 1
        for current, (cx, cy) in enumerate(self.points):
            px, py = self.points[previous]
            intersects = (cy > y) != (py > y) and x < (px - cx) * (y - cy) / (py - cy) + cx
            if intersects:
                inside = not inside
            previous = current
        return inside


def filter_by_rois(detections: list[Detection], rois: list[PolygonRoi]) -> list[Detection]:
    includes = [roi for roi in rois if not roi.excluded]
    excludes = [roi for roi in rois if roi.excluded]
    result = []
    for detection in detections:
        center = detection.box.center
        included = not includes or any(roi.contains(center) for roi in includes)
        excluded = any(roi.contains(center) for roi in excludes)
        if included and not excluded:
            result.append(detection)
    return result


class SharedInferenceScheduler:
    """Runs the common detector once and fans its result out to feature pipelines."""

    def __init__(self, registry: ModelRegistry, shared_detector_id: str):
        self.registry = registry
        self.shared_detector_id = shared_detector_id

    def process(self, frame: Frame, pipelines: list[FeaturePipeline]) -> dict[str, Any]:
        detections = self.registry.active(self.shared_detector_id).infer(frame)
        return {
            pipeline.pipeline_id: pipeline.evaluate(frame, detections)
            for pipeline in pipelines
        }


class MultiModelInferenceScheduler:
    """Runs all models required by each feature, sharing duplicate work per frame.

    A feature may bind one or more active models under stable role names such as
    ``person_detector``, ``ppe_classifier`` or ``site_object_detector``. When two
    features bind the same model id, inference runs once and both features receive
    the cached result. Additional object detectors can therefore be registered and
    attached without changing Camera, Stream or scheduler code.
    """

    def __init__(self, registry: ModelRegistry):
        self.registry = registry

    def process(
        self, frame: Frame, pipelines: list[MultiModelFeaturePipeline]
    ) -> dict[str, Any]:
        model_cache: dict[str, list[Detection]] = {}
        feature_results: dict[str, Any] = {}

        for pipeline in pipelines:
            definition = pipeline.definition
            if definition.feature_id in feature_results:
                raise ValueError(f"duplicate feature id: {definition.feature_id}")

            outputs: dict[str, list[Detection]] = {}
            for binding in definition.models:
                plugin = self.registry.validate_binding(binding)
                if binding.model_id not in model_cache:
                    model_cache[binding.model_id] = plugin.infer(frame)
                outputs[binding.role] = model_cache[binding.model_id]

            feature_results[definition.feature_id] = pipeline.evaluate(frame, outputs)

        return feature_results
