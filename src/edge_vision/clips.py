from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
from pathlib import Path

import cv2
import numpy as np

from .domain import Frame
from .events import Event


@dataclass(slots=True)
class _PendingClip:
    target: Path
    frames: list[Frame]
    post_frames_remaining: int


class EventClipRecorder:
    """Keeps a bounded JPEG ring buffer and writes pre/post event MP4 clips."""

    def __init__(self, root: Path, fps: float, pre_seconds: float = 5, post_seconds: float = 10):
        if fps <= 0 or pre_seconds < 0 or post_seconds < 0:
            raise ValueError("clip fps must be positive and durations cannot be negative")
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.fps = fps
        self.pre_seconds = pre_seconds
        self.post_seconds = post_seconds
        self._buffer: deque[Frame] = deque(maxlen=max(1, round(fps * pre_seconds)))
        self._pending: list[_PendingClip] = []
        self.last_error: str | None = None

    def observe(self, frame: Frame) -> None:
        completed: list[_PendingClip] = []
        for clip in self._pending:
            clip.frames.append(frame)
            clip.post_frames_remaining -= 1
            if clip.post_frames_remaining <= 0:
                completed.append(clip)
        for clip in completed:
            try:
                self._write(clip.target, clip.frames)
                self.last_error = None
            except (OSError, RuntimeError, ValueError) as exc:
                self.last_error = str(exc)
            self._pending.remove(clip)
        self._buffer.append(frame)

    def start(self, event: Event) -> Event:
        day = event.occurred_at.strftime("%Y-%m-%d")
        relative = Path(event.camera_id) / day / f"{event.event_id}.mp4"
        target = self.root / relative
        pending = _PendingClip(target, list(self._buffer), round(self.fps * self.post_seconds))
        if pending.post_frames_remaining <= 0:
            self._write(target, pending.frames)
        else:
            self._pending.append(pending)
        return replace(event, metadata={
            **event.metadata,
            "evidence_clip": relative.as_posix(),
            "clip_pre_seconds": self.pre_seconds,
            "clip_post_seconds": self.post_seconds,
            "clip_fps": self.fps,
        })

    def flush(self) -> None:
        for clip in list(self._pending):
            try:
                self._write(clip.target, clip.frames)
            except (OSError, RuntimeError, ValueError) as exc:
                self.last_error = str(exc)
            self._pending.remove(clip)

    def path_for(self, event: Event) -> Path:
        relative = event.metadata.get("evidence_clip")
        if not isinstance(relative, str) or not relative:
            raise KeyError(f"event has no evidence clip: {event.event_id}")
        candidate = (self.root / relative).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise ValueError("event clip path escapes storage root")
        if not candidate.is_file():
            raise FileNotFoundError(candidate)
        return candidate

    def _write(self, target: Path, frames: list[Frame]) -> None:
        images = []
        for frame in frames:
            if frame.codec != "mjpeg":
                continue
            image = cv2.imdecode(np.frombuffer(frame.payload, dtype=np.uint8), cv2.IMREAD_COLOR)
            if image is not None:
                images.append(image)
        if not images:
            raise ValueError("clip has no decodable JPEG frames")
        height, width = images[0].shape[:2]
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.stem + ".tmp.mp4")
        writer = cv2.VideoWriter(
            str(temporary), cv2.VideoWriter_fourcc(*"mp4v"), self.fps, (width, height)
        )
        if not writer.isOpened():
            raise RuntimeError("MP4 writer could not be opened")
        try:
            for image in images:
                if image.shape[:2] != (height, width):
                    image = cv2.resize(image, (width, height))
                writer.write(image)
        finally:
            writer.release()
        temporary.replace(target)
