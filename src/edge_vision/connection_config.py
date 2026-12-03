"""Validated, opt-in camera connection policy; credentials stay in environment variables."""
from dataclasses import dataclass, field
import math
import os
import re
from urllib.parse import urlsplit, urlunsplit, quote, unquote

STREAM_SCHEMES = {"rtsp", "rtsps", "http", "https", "rtmp", "rtmps", "srt", "udp", "rtp"}
TRANSPORTS = {"tcp", "udp", "http", "https"}
MEDIA_TYPES = {"auto", "mjpeg", "mp4", "ffmpeg"}


def validate_url(value, schemes=STREAM_SCHEMES):
    if not isinstance(value, str) or len(value) > 8192 or any(c in value for c in "\r\n\x00"):
        raise ValueError("invalid connection URL")
    try:
        parts = urlsplit(value)
        if parts.scheme.lower() not in schemes or not parts.hostname or parts.port == 0:
            raise ValueError()
    except ValueError:
        raise ValueError("unsupported or invalid connection URL") from None
    return value


def public_url(value):
    parts = urlsplit(value)
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    if parts.port:
        host += f":{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


@dataclass(frozen=True)
class StreamCandidate:
    url: str
    transport: str = "tcp"
    media: str = "auto"
    label: str = "configured"

    def __post_init__(self):
        validate_url(self.url)
        if self.transport not in TRANSPORTS or self.media not in MEDIA_TYPES:
            raise ValueError("invalid connection transport or media type")
        if not isinstance(self.label, str) or len(self.label) > 128:
            raise ValueError("invalid candidate label")


@dataclass(frozen=True)
class ConnectionPolicy:
    enabled: bool = False
    candidates: tuple[StreamCandidate, ...] = ()
    onvif_url: str | None = None
    onvif_source_token: str | None = None
    username_env: str | None = None
    password_env: str | None = None
    credential_url_env: str | None = None
    transport_fallback: bool = True
    allow_insecure_fallback: bool = False
    read_timeout_seconds: float = 15.0
    attempt_timeout_seconds: float = 30.0
    validation_frames: int = 2
    refresh_seconds: float = 300.0

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict):
            raise ValueError("connection must be an object")
        try:
            raw = dict(value)
            candidates = raw.pop("candidates", [])
            if not isinstance(candidates, list) or len(candidates) > 16:
                raise ValueError("at most 16 connection candidates")
            policy = cls(candidates=tuple(StreamCandidate(**c) for c in candidates), **raw)
        except (TypeError, AttributeError):
            raise ValueError("invalid connection policy fields") from None
        for flag in (policy.enabled, policy.transport_fallback, policy.allow_insecure_fallback):
            if type(flag) is not bool:
                raise ValueError("connection flags must be boolean")
        for number in (policy.read_timeout_seconds, policy.attempt_timeout_seconds, policy.refresh_seconds):
            if isinstance(number, bool) or not isinstance(number, (int, float)) or not math.isfinite(number) or not 0 < number <= 3600:
                raise ValueError("connection timeouts must be finite and within (0, 3600]")
        if type(policy.validation_frames) is not int or not 1 <= policy.validation_frames <= 30:
            raise ValueError("validation_frames must be between 1 and 30")
        if policy.onvif_url:
            validate_url(policy.onvif_url, {"http", "https"})
            if urlsplit(policy.onvif_url).username is not None:
                raise ValueError("use credential environment references for ONVIF")
        if policy.onvif_source_token is not None and (not isinstance(policy.onvif_source_token, str) or not 0 < len(policy.onvif_source_token) <= 128):
            raise ValueError("invalid ONVIF source token")
        for key in (policy.username_env, policy.password_env, policy.credential_url_env):
            if key is not None and (not isinstance(key, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", key)):
                raise ValueError("invalid credential environment reference")
        if bool(policy.username_env) != bool(policy.password_env):
            raise ValueError("both credential environment references are required")
        if policy.credential_url_env and policy.username_env:
            raise ValueError("choose username/password references or a credential URL reference")
        return policy

    def credentials(self, target_url=None):
        if self.credential_url_env:
            raw = os.environ.get(self.credential_url_env)
            if not raw:
                raise ConnectionError("credential_environment_missing")
            validate_url(raw)
            original, target = urlsplit(raw), urlsplit(target_url or "")
            origin = lambda p: (p.scheme, p.hostname, p.port or {"http": 80, "https": 443, "rtsp": 554, "rtsps": 322}.get(p.scheme))
            if origin(original) != origin(target):
                raise ConnectionError("credential_origin_mismatch")
            if original.username is None:
                raise ConnectionError("credential_environment_missing")
            return unquote(original.username), unquote(original.password or "")
        if not self.username_env:
            return None
        username, password = os.environ.get(self.username_env), os.environ.get(self.password_env)
        if username is None or password is None:
            raise ConnectionError("credential_environment_missing")
        return username, password


def with_credentials(url, credentials):
    if credentials is None:
        return url
    parts = urlsplit(url)
    if parts.username is not None:
        return url
    username, password = credentials
    netloc = f"{quote(username, safe='')}:{quote(password, safe='')}@{parts.netloc}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, ""))
