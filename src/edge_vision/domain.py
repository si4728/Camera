from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit, urlunsplit
import re


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def normalize_stream_url(value: str) -> str:
    """Normalizes common pasted RTSP notation errors without decoding credentials."""
    normalized = value.strip()
    markdown_link = re.fullmatch(
        r"\[((?:https?|rtsp|rstp)://[^\]]*)\]\(((?:https?|rtsp|rstp)://[^)]*)\)",
        normalized,
        re.IGNORECASE,
    )
    if markdown_link:
        # Prefer the link target. Chat clients commonly turn a pasted URL into this form.
        normalized = markdown_link.group(2)
    lower = normalized.lower()
    prefixes = {
        "rstp\\://": "rtsp://",
        "rtsp\\://": "rtsp://",
        "rstp://": "rtsp://",
    }
    for prefix, replacement in prefixes.items():
        if lower.startswith(prefix):
            return replacement + normalized[len(prefix):]
    return normalized


class Transport(StrEnum):
    TCP = "tcp"
    UDP = "udp"


class WorkerState(StrEnum):
    STOPPED = "stopped"
    CONNECTING = "connecting"
    STREAMING = "streaming"
    BACKOFF = "backoff"
    DISABLED = "disabled"


@dataclass(slots=True)
class CameraConfig:
    id: str
    name: str
    stream_url: str
    enabled: bool = True
    transport: Transport = Transport.TCP
    connect_timeout_seconds: float = 10.0
    ai_fps: float = 5.0
    display_fps: float = 15.0
    ai_width: int = 1280
    ai_height: int = 720

    def __post_init__(self) -> None:
        self.stream_url = normalize_stream_url(self.stream_url)

    def validate(self) -> None:
        if not self.id.strip() or not self.name.strip():
            raise ValueError("camera id and name are required")
        parsed = urlsplit(self.stream_url)
        pending_disabled = not self.enabled and not self.stream_url
        if not pending_disabled and (parsed.scheme.lower() not in {"rtsp", "http", "https"} or not parsed.hostname):
            raise ValueError("stream_url must be a valid rtsp://, http:// or https:// URL")
        if self.connect_timeout_seconds <= 0:
            raise ValueError("connect timeout must be positive")
        if self.ai_fps <= 0 or self.display_fps <= 0:
            raise ValueError("fps values must be positive")
        if self.ai_fps > self.display_fps:
            raise ValueError("ai_fps cannot exceed display_fps")
        if type(self.ai_width) is not int or type(self.ai_height) is not int:
            raise ValueError("AI frame dimensions must be integers")
        if self.ai_width <= 0 or self.ai_height <= 0:
            raise ValueError("AI frame dimensions must be positive")
        if self.ai_width * 9 != self.ai_height * 16:
            raise ValueError("AI frame dimensions must use a 16:9 aspect ratio")

    @property
    def safe_stream_url(self) -> str:
        parts = urlsplit(self.stream_url)
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        if parts.username:
            host = f"{parts.username}:***@{host}"
        return urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["transport"] = self.transport.value
        return result

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> CameraConfig:
        copy = dict(value)
        if "rtsp_url" in copy and "stream_url" not in copy:
            copy["stream_url"] = copy.pop("rtsp_url")
        copy["transport"] = Transport(copy.get("transport", "tcp"))
        camera = cls(**copy)
        camera.validate()
        return camera


@dataclass(frozen=True, slots=True)
class Frame:
    camera_id: str
    sequence: int
    captured_at: datetime
    payload: bytes = field(repr=False)
    width: int = 0
    height: int = 0
    codec: str = "raw"


@dataclass(frozen=True, slots=True)
class WorkerHealth:
    camera_id: str
    state: WorkerState
    last_frame_at: datetime | None
    received_frames: int
    dropped_frames: int
    reconnects: int
    consecutive_failures: int
    last_error: str | None
