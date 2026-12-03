"""Candidate negotiation and frame watchdog, shared by runtime and connection preflight."""
from collections import deque
from dataclasses import replace
import queue
import ssl
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from .connection_config import ConnectionPolicy, StreamCandidate, public_url, with_credentials
from .onvif_client import OnvifClient


class ConnectionFailure(ConnectionError):
    pass


def failure_code(exc):
    if isinstance(exc, HTTPError):
        code = "authentication_failed" if exc.code in (401, 403) else "stream_not_found" if exc.code == 404 else "http_error"
        exc.close()
        return code
    if isinstance(exc, ssl.SSLError) or isinstance(getattr(exc, 'reason', None), ssl.SSLError):
        return "tls_error"
    if isinstance(exc, (TimeoutError, queue.Empty)):
        return "frame_timeout"
    known = {"authentication_failed", "credential_environment_missing", "invalid_frame", "invalid_frame_order",
             "frame_timeout", "cleanup_incomplete", "no_usable_profiles", "connection_failed", "codec_unavailable",
             "attempt_timeout", "stopped", "unsupported_http_media", "redirect_rejected"}
    known.update({"onvif_source_selection_required", "onvif_source_unavailable", "credential_origin_mismatch", "tls_error", "invalid_xml",
                  "soap_fault", "unexpected_response", "media_service_unavailable", "device_endpoint_host_mismatch",
                  "stream_host_mismatch", "encrypted_endpoint_downgrade", "http_error", "stream_not_found"})
    if str(exc) in known:
        return str(exc)
    return "stream_ended" if isinstance(exc, EOFError) else "connection_failed"


def check_frame(frame):
    if frame.width <= 0 or frame.height <= 0 or frame.width * frame.height > 33_177_600:
        raise ConnectionFailure("invalid_frame")
    if frame.codec == "rgb24":
        if len(frame.payload) != frame.width * frame.height * 3:
            raise ConnectionFailure("invalid_frame")
    elif frame.codec in ("jpeg", "mjpeg"):
        import cv2
        import numpy as np
        decoded = cv2.imdecode(np.frombuffer(frame.payload, dtype=np.uint8), cv2.IMREAD_COLOR)
        if decoded is None or decoded.shape[:2] != (frame.height, frame.width):
            raise ConnectionFailure("invalid_frame")
    else:
        raise ConnectionFailure("invalid_frame")
    if frame.captured_at.tzinfo is None:
        raise ConnectionFailure("invalid_frame")


class SourceSession:
    """One bounded pump per attempted source. A timed-out session is retired before replacement."""
    def __init__(self, source):
        self.source = source
        self.frames = queue.Queue(maxsize=2)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._pump, daemon=True, name="camera-source-pump")
        self.cleanup = None
        self.thread.start()

    def _put(self, value):
        while not self.stop.is_set():
            try:
                self.frames.put(value, timeout=.1)
                return
            except queue.Full:
                pass

    def _pump(self):
        try:
            self.source.open()
            while not self.stop.is_set():
                self._put((True, self.source.read()))
        except Exception as exc:
            self._put((False, exc))
        finally:
            try:
                self.source.close()
            except Exception:
                pass

    def read(self, timeout):
        if timeout <= 0:
            raise ConnectionFailure("attempt_timeout")
        try:
            success, value = self.frames.get(timeout=timeout)
        except queue.Empty:
            raise ConnectionFailure("frame_timeout") from None
        if not success:
            raise value
        return value

    def close(self, timeout=2.0):
        self.stop.set()
        if self.cleanup is None:
            def cleanup():
                try:
                    self.source.close()
                except Exception:
                    pass
            self.cleanup = threading.Thread(target=cleanup, daemon=True, name="camera-source-close")
            self.cleanup.start()
        deadline = time.monotonic() + timeout
        self.thread.join(max(0, deadline - time.monotonic()))
        self.cleanup.join(max(0, deadline - time.monotonic()))
        return not self.thread.is_alive() and not self.cleanup.is_alive()


class ManagedFrameSource:
    def __init__(self, camera, *, source_factory=None, onvif_factory=OnvifClient):
        self.camera = camera
        self.policy = ConnectionPolicy.from_dict(camera.connection)
        self.source_factory = source_factory or self._create_source
        self.onvif_factory = onvif_factory
        self.history = {}
        self._stop = threading.Event()
        self._session = None
        self._pending = deque()
        self._candidate = None
        self._previous = None
        self._status = {"state": "idle", "attempts": []}
        self._lock = threading.RLock()

    def set_history(self, history):
        self.history = history

    def status(self):
        with self._lock:
            return {**self._status, "attempts": list(self._status.get("attempts", []))}

    def _update(self, **values):
        with self._lock:
            self._status.update(values)

    @staticmethod
    def _create_source(camera, candidate):
        from .stream import default_source_factory, FFmpegFrameSource, HttpMjpegFrameSource, HttpMp4FrameSource, HttpAutoFrameSource
        if candidate.media == "ffmpeg":
            return FFmpegFrameSource(camera)
        if candidate.media == "mjpeg":
            return HttpMjpegFrameSource(camera)
        if candidate.media == "mp4":
            return HttpMp4FrameSource(camera)
        from .youtube_source import is_youtube_url
        if urlsplit(candidate.url).scheme in {"http", "https"} and not is_youtube_url(candidate.url):
            return HttpAutoFrameSource(camera)
        return default_source_factory(camera)

    @staticmethod
    def _key(candidate):
        return candidate.url, candidate.transport, candidate.media

    def _candidates(self, deadline):
        values = []
        if self.camera.stream_url:
            values.append(StreamCandidate(self.camera.stream_url, self.camera.transport.value, label="primary"))
        values.extend(self.policy.candidates)
        if self.policy.onvif_url:
            cached = self.history.get("onvif_profiles")
            if not cached or time.monotonic() - self.history.get("profile_time", 0) >= self.policy.refresh_seconds:
                try:
                    client = self.onvif_factory(self.policy.onvif_url, self.policy.credentials(self.policy.onvif_url),
                        timeout=min(self.camera.connect_timeout_seconds, max(.01, deadline - time.monotonic())),
                        budget_seconds=max(.01, deadline-time.monotonic()))
                    cached = client.profiles()
                    self.history.update(onvif_profiles=cached, profile_time=time.monotonic())
                except Exception as exc:
                    self._update(onvif_error=failure_code(exc))
                    if not values:
                        raise ConnectionFailure(failure_code(exc)) from None
            if cached:
                source_tokens = {p.source_token for p in cached if p.source_token}
                if self.policy.onvif_source_token:
                    cached = [p for p in cached if p.source_token == self.policy.onvif_source_token]
                    if not cached:
                        raise ConnectionFailure("onvif_source_unavailable")
                elif len(source_tokens) > 1:
                    raise ConnectionFailure("onvif_source_selection_required")
                values.extend(StreamCandidate(p.uri, label=p.name[:128]) for p in cached)
        anchor_url = self.camera.stream_url or self.policy.onvif_url or (values[0].url if values else "")
        anchor = urlsplit(anchor_url)
        secure = anchor.scheme in {"https", "rtsps", "rtmps"} and bool(self.camera.stream_url)
        credentials = None if anchor.username is not None else self.policy.credentials(anchor_url)
        result, seen = [], set()
        for candidate in values:
            parts = urlsplit(candidate.url)
            if secure and parts.scheme not in {"https", "rtsps", "rtmps"} and not self.policy.allow_insecure_fallback:
                continue
            if credentials and parts.hostname == anchor.hostname:
                if self.policy.credential_url_env:
                    self.policy.credentials(candidate.url)  # Exact origin check before forwarding a URL credential reference.
                candidate = replace(candidate, url=with_credentials(candidate.url, credentials))
            transports = [candidate.transport]
            if self.policy.transport_fallback and parts.scheme == "rtsp":
                transports += [v for v in ("tcp", "udp") if v not in transports]
            for transport in transports:
                value = replace(candidate, transport=transport)
                if self._key(value) not in seen:
                    result.append(value)
                    seen.add(self._key(value))
        last, failed = self.history.get("last_success"), self.history.get("last_failed")
        return sorted(result, key=lambda c: (self._key(c) == failed, self._key(c) != last))[:32]

    def open(self):
        retired = self.history.get("retired_session")
        if retired and not retired.close(.05):
            raise ConnectionFailure("cleanup_incomplete")
        self.history.pop("retired_session", None)
        deadline = time.monotonic() + self.policy.attempt_timeout_seconds
        attempts = []
        self._update(state="connecting", attempts=attempts)
        try:
            candidates = self._candidates(deadline)
            for candidate in candidates:
                if self._stop.is_set():
                    raise ConnectionFailure("stopped")
                if time.monotonic() >= deadline:
                    raise ConnectionFailure("attempt_timeout")
                self._candidate, self._previous = candidate, None
                session = None
                started = time.monotonic()
                try:
                    from .domain import Transport
                    # HTTP tunneling is an FFmpeg option, not a change to the RTSP URI.
                    transport = Transport(candidate.transport)
                    camera = replace(self.camera, stream_url=candidate.url, transport=transport, connection={})
                    adapter = self.source_factory(camera, candidate)
                    if hasattr(adapter, "read_timeout_seconds"):
                        adapter.read_timeout_seconds = self.policy.read_timeout_seconds
                    session = SourceSession(adapter)
                    self._session = session
                    accepted = []
                    for _ in range(self.policy.validation_frames):
                        frame = session.read(min(self.policy.read_timeout_seconds, deadline - time.monotonic()))
                        self._validate(frame)
                        accepted.append(frame)
                    self._pending.extend(accepted)
                    self.history["last_success"] = self._key(candidate)
                    self.history.pop("last_failed", None)
                    self._update(state="streaming", selected_url=public_url(candidate.url), transport=candidate.transport,
                        media=candidate.media, profile=candidate.label, first_frames_seconds=round(time.monotonic()-started, 4),
                        validation_frames=len(accepted), width=frame.width, height=frame.height, codec=frame.codec,
                        attempts=attempts, last_error=None)
                    return
                except Exception as exc:
                    code = failure_code(exc)
                    attempts.append({"url": public_url(candidate.url), "transport": candidate.transport, "error": code})
                    self._update(attempts=attempts, last_error=code)
                    if session and not session.close():
                        self.history["retired_session"] = session
                        raise ConnectionFailure("cleanup_incomplete") from None
                    self._session = None
                    if code == "authentication_failed":
                        # Same credential must not be retried over every transport.
                        raise ConnectionFailure(code) from None
            self.history.pop("onvif_profiles", None)
            raise ConnectionFailure(attempts[-1]["error"] if attempts else "no_usable_profiles")
        except Exception:
            self._update(state="failed")
            raise

    def _validate(self, frame):
        check_frame(frame)
        if frame.camera_id != self.camera.id:
            raise ConnectionFailure("invalid_frame")
        if self._previous is not None and (frame.sequence <= self._previous.sequence or frame.captured_at <= self._previous.captured_at):
            raise ConnectionFailure("invalid_frame_order")
        self._previous = frame

    def read(self):
        if self._stop.is_set():
            raise EOFError("stopped")
        if self._pending:
            return self._pending.popleft()
        if self._session is None:
            raise ConnectionFailure("connection_failed")
        try:
            frame = self._session.read(self.policy.read_timeout_seconds)
            self._validate(frame)
            return frame
        except Exception as exc:
            if isinstance(exc, EOFError) and (getattr(self._session.source, "finite", False) or self._candidate.media == "mp4" or urlsplit(self._candidate.url).path.lower().endswith('.mp4')):
                self._update(state="finished")
                raise
            code = failure_code(exc)
            self.history["last_failed"] = self._key(self._candidate)
            self._update(state="failed", last_error=code)
            raise ConnectionFailure(code) from None

    def close(self):
        self._stop.set()
        session = self._session
        if session and not session.close():
            self.history["retired_session"] = session
        self._pending.clear()

