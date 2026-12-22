"""Bound CPU inference across camera workers without queuing extra video frames."""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
import math
import os
import threading
import time


class InferenceScheduler:
    """One call per model, with a global limit across different models.

    Each camera has one synchronous worker, hence at most one outstanding call.
    The first runnable request wins, so a busy model cannot block other models.
    """

    def __init__(self, slots=None, threads=None):
        cpus = getattr(os, "process_cpu_count", os.cpu_count)() or 1
        self.slots = slots if slots is not None else (2 if cpus >= 4 else 1)
        if type(self.slots) is not int or not 1 <= self.slots <= 4:
            raise ValueError("inference slots must be in 1..4")
        self.threads = threads if threads is not None else max(1, min(4, cpus // self.slots))
        if type(self.threads) is not int or self.threads < 1 or self.threads * self.slots > cpus:
            raise ValueError("inference slots × threads must fit the available logical CPUs")
        self._condition = threading.Condition()
        self._waiting = deque()
        self._running = set()
        self._stats = {}
        self._cancelled = set()

    def activate(self, camera_id):
        with self._condition:
            self._cancelled.discard(camera_id)
            self._stats.setdefault(camera_id, {})

    def cancel(self, camera_id):
        with self._condition:
            self._cancelled.add(camera_id)
            self._condition.notify_all()

    def remove(self, camera_id):
        with self._condition:
            self._stats.pop(camera_id, None)
            self._cancelled.discard(camera_id)

    def _ready(self, request):
        if request[0] in self._cancelled:
            return True
        if len(self._running) >= self.slots:
            return False
        return next((item for item in self._waiting if item[1] not in self._running), None) is request

    @contextmanager
    def reserve(self, camera_id, kind):
        queued = time.perf_counter()
        request = (camera_id, kind, object())
        with self._condition:
            self._waiting.append(request)
            try:
                self._condition.wait_for(lambda: self._ready(request))
                if camera_id in self._cancelled:
                    raise RuntimeError("camera inference cancelled")
                stats = self._stats[camera_id].setdefault(kind, {
                    "calls": 0, "errors": 0, "wait_ms": 0.0, "run_ms": 0.0,
                })
                self._running.add(kind)
            finally:
                self._waiting.remove(request)
                self._condition.notify_all()
        started = time.perf_counter()
        success = False
        try:
            yield
            success = True
        finally:
            elapsed = time.perf_counter() - started
            with self._condition:
                stats["calls"] += 1
                stats["errors"] += int(not success)
                stats["wait_ms"] += (started - queued) * 1000
                stats["run_ms"] += elapsed * 1000
                self._running.remove(kind)
                self._condition.notify_all()

    def status(self):
        with self._condition:
            cameras = {}
            for camera_id, models in self._stats.items():
                cameras[camera_id] = {
                    kind: {
                        "calls": s["calls"], "errors": s["errors"],
                        "mean_wait_ms": round(s["wait_ms"] / max(1, s["calls"]), 2),
                        "mean_run_ms": round(s["run_ms"] / max(1, s["calls"]), 2),
                    } for kind, s in models.items()
                }
            return {"enabled": True, "slots": self.slots, "threads_per_model": self.threads,
                    "running": sorted(self._running), "waiting": len(self._waiting),
                    "cameras": cameras}


class CameraModel:
    """A camera-local view of a shared model. Only the runtime owns its lifetime."""

    def __init__(self, scheduler, camera_id, kind, model):
        self.scheduler = scheduler
        self.camera_id = camera_id
        self.kind = kind
        self._model = model
        self.descriptor = model.descriptor
        self.confidence = getattr(model, "confidence", None)
        self.nms_threshold = getattr(model, "nms_threshold", None)
        self.last_prediction_trace = {}

    def infer(self, frame):
        if frame.camera_id != self.camera_id:
            raise ValueError("frame belongs to a different camera")
        with self.scheduler.reserve(self.camera_id, self.kind):
            result = self._model.infer(frame)
            # YOLO and tiled detectors replace the trace on each call. Capture it
            # before another worker can replace it, including during vehicle inference.
            self.last_prediction_trace = getattr(self._model, "last_prediction_trace", {})
            return result


class SampleInterval:
    """Per-camera optional rate cap based on frame timestamps, never cached detections."""

    def __init__(self, fps=None):
        if fps is not None and (not math.isfinite(fps) or fps <= 0):
            raise ValueError("inference FPS cap must be positive and finite")
        self.period = 1 / fps if fps else 0
        self._last = {}

    def reset(self, camera_id):
        self._last.pop(camera_id, None)

    def due(self, frame):
        if not self.period:
            return True
        now = frame.captured_at.timestamp()
        last = self._last.get(frame.camera_id)
        if last is not None and 0 <= now - last < self.period - 1e-6:
            return False
        self._last[frame.camera_id] = now
        return True
