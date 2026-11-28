from __future__ import annotations

import queue
import random
import json
import subprocess
import threading
import time
import base64
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Protocol
from urllib.parse import unquote, urlsplit, urlunsplit
from urllib.request import Request, urlopen, build_opener, HTTPRedirectHandler
import tempfile
import os

from .domain import CameraConfig, Frame, WorkerHealth, WorkerState, utc_now


class FrameSource(Protocol):
    def open(self) -> None: ...
    def read(self) -> Frame: ...
    def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class BackoffPolicy:
    initial_seconds: float = 1.0
    maximum_seconds: float = 30.0
    multiplier: float = 2.0
    jitter_ratio: float = 0.1

    def delay(self, failures: int, random_value: float | None = None) -> float:
        base = min(self.maximum_seconds, self.initial_seconds * self.multiplier ** max(0, failures - 1))
        if self.jitter_ratio == 0:
            return base
        value = random.random() if random_value is None else random_value
        return max(0.0, base * (1 + ((value * 2) - 1) * self.jitter_ratio))


class FrameBroker:
    """Non-blocking bounded queue; oldest inference frame is dropped first."""

    def __init__(self, capacity: int = 2, *, recording_consumer=None):
        if capacity < 1:
            raise ValueError("capacity must be at least one")
        self._queue: queue.Queue[Frame] = queue.Queue(maxsize=capacity)
        self._dropped = 0
        self._lock = threading.Lock()
        self._latest: Frame | None = None
        self.recording_consumer=recording_consumer
        self.last_recording_error=None

    @property
    def dropped_frames(self) -> int:
        with self._lock:
            return self._dropped

    def publish(self, frame: Frame) -> None:
        if self.recording_consumer is not None:
            try:
                self.recording_consumer.submit(frame)
                self.last_recording_error=None
            except Exception as exc:
                self.last_recording_error=type(exc).__name__
        with self._lock:
            self._latest = frame
        try:
            self._queue.put_nowait(frame)
            return
        except queue.Full:
            pass
        try:
            self._queue.get_nowait()
        except queue.Empty:
            pass
        with self._lock:
            self._dropped += 1
        self._queue.put_nowait(frame)

    def take(self, timeout: float | None = None) -> Frame:
        return self._queue.get(timeout=timeout)

    def latest(self) -> Frame | None:
        with self._lock:
            return self._latest


class StreamWorker:
    def __init__(
        self,
        camera: CameraConfig,
        source_factory: Callable[[CameraConfig], FrameSource],
        broker: FrameBroker,
        backoff: BackoffPolicy | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.camera = camera
        self.source_factory = source_factory
        self.broker = broker
        self.backoff = backoff or BackoffPolicy()
        self.sleep = sleep
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._source: FrameSource | None = None
        self._source_lock = threading.Lock()
        self._lock = threading.Lock()
        self._state = WorkerState.STOPPED
        self._last_frame_at = None
        self._received_frames = 0
        self._reconnects = 0
        self._consecutive_failures = 0
        self._last_error: str | None = None

    def start(self) -> None:
        if not self.camera.enabled:
            with self._lock:
                self._state = WorkerState.DISABLED
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name=f"stream-{self.camera.id}", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        # Closing the source interrupts a blocking network/process read.
        with self._source_lock:
            source = self._source
        if source is not None:
            try:
                source.close()
            except Exception:
                pass
        if self._thread:
            self._thread.join(timeout)
            if self._thread.is_alive():
                raise TimeoutError(f"worker {self.camera.id} did not stop")
        with self._lock:
            self._state = WorkerState.STOPPED

    def health(self) -> WorkerHealth:
        with self._lock:
            return WorkerHealth(
                camera_id=self.camera.id,
                state=self._state,
                last_frame_at=self._last_frame_at,
                received_frames=self._received_frames,
                dropped_frames=self.broker.dropped_frames,
                reconnects=self._reconnects,
                consecutive_failures=self._consecutive_failures,
                last_error=self._last_error,
            )

    def _set_state(self, state: WorkerState) -> None:
        with self._lock:
            self._state = state

    def _run(self) -> None:
        failures = 0
        while not self._stop.is_set():
            source = None
            try:
                self._set_state(WorkerState.CONNECTING)
                # Adapter construction can fail too; recover through the same
                # backoff path as open/read failures instead of killing the worker.
                source = self.source_factory(self.camera)
                with self._source_lock:
                    self._source = source
                source.open()
                self._set_state(WorkerState.STREAMING)
                while not self._stop.is_set():
                    frame = source.read()
                    self.broker.publish(frame)
                    with self._lock:
                        self._received_frames += 1
                        self._last_frame_at = frame.captured_at
                        self._consecutive_failures = 0
                    failures = 0
            except EOFError:
                break
            except Exception as exc:
                if self._stop.is_set():
                    break
                failures += 1
                with self._lock:
                    self._state = WorkerState.BACKOFF
                    self._reconnects += 1
                    self._consecutive_failures = failures
                    self._last_error = f"{type(exc).__name__}: {exc}"
                self._stop.wait(self.backoff.delay(failures))
            finally:
                if source is not None:
                    try:
                        source.close()
                    except Exception:
                        pass
                with self._source_lock:
                    if self._source is source:
                        self._source = None
        self._set_state(WorkerState.STOPPED)


class StreamSupervisor:
    """Owns independently-failing camera workers and their frame brokers."""

    def __init__(
        self,
        source_factory: Callable[[CameraConfig], FrameSource],
        broker_capacity: int = 2,
        backoff: BackoffPolicy | None = None,
        *, broker_factory=None,
    ):
        self.source_factory = source_factory
        self.broker_capacity = broker_capacity
        self.backoff = backoff
        self.broker_factory=broker_factory
        self._workers: dict[str, StreamWorker] = {}
        self._brokers: dict[str, FrameBroker] = {}
        self._lock = threading.RLock()

    def apply(self, cameras: list[CameraConfig]) -> None:
        desired = {camera.id: camera for camera in cameras}
        with self._lock:
            for camera_id in set(self._workers) - set(desired):
                self._workers.pop(camera_id).stop()
                self._brokers.pop(camera_id, None)
            for camera_id, camera in desired.items():
                current = self._workers.get(camera_id)
                if current is not None and current.camera == camera:
                    continue
                if current is not None:
                    current.stop()
                broker = self.broker_factory(camera) if self.broker_factory is not None else FrameBroker(self.broker_capacity)
                worker = StreamWorker(camera, self.source_factory, broker, self.backoff)
                self._brokers[camera_id] = broker
                self._workers[camera_id] = worker
                worker.start()

    def broker(self, camera_id: str) -> FrameBroker:
        with self._lock:
            try:
                return self._brokers[camera_id]
            except KeyError as exc:
                raise KeyError(f"unknown camera: {camera_id}") from exc

    def health(self) -> list[WorkerHealth]:
        with self._lock:
            return [worker.health() for worker in self._workers.values()]

    def stop_all(self) -> None:
        with self._lock:
            workers = list(self._workers.values())
        for worker in workers:
            worker.stop()


class FFmpegFrameSource:
    """RTSP adapter producing decoded RGB24 frames through an FFmpeg pipe."""

    def __init__(self, camera: CameraConfig, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe"):
        self.camera = camera
        self.ffmpeg = ffmpeg
        self.ffprobe = ffprobe
        self.width = 0
        self.height = 0
        self.sequence = 0
        self._process: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()

    def open(self) -> None:
        probe = subprocess.run(
            [
                self.ffprobe,
                "-v", "error",
                "-rtsp_transport", self.camera.transport.value,
                "-select_streams", "v:0",
                "-show_entries", "stream=width,height",
                "-of", "json",
                self.camera.stream_url,
            ],
            capture_output=True,
            timeout=self.camera.connect_timeout_seconds,
            check=False,
        )
        if probe.returncode != 0:
            raise ConnectionError("FFprobe could not read the RTSP video stream")
        try:
            stream = json.loads(probe.stdout)["streams"][0]
            self.width, self.height = int(stream["width"]), int(stream["height"])
        except (KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ConnectionError("RTSP stream has no usable video dimensions") from exc
        command = [
            self.ffmpeg,
            "-nostdin", "-loglevel", "error",
            "-rtsp_transport", self.camera.transport.value,
            "-i", self.camera.stream_url,
            "-an", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
        ]
        flags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
        )
        with self._lock:
            self._process = process

    def read(self) -> Frame:
        with self._lock:
            process = self._process
        if process is None or process.stdout is None:
            raise RuntimeError("source is not open")
        expected = self.width * self.height * 3
        chunks = bytearray()
        while len(chunks) < expected:
            block = process.stdout.read(expected - len(chunks))
            if not block:
                raise ConnectionError("FFmpeg stream ended")
            chunks.extend(block)
        self.sequence += 1
        return Frame(
            self.camera.id,
            self.sequence,
            utc_now(),
            bytes(chunks),
            self.width,
            self.height,
            "rgb24",
        )

    def close(self) -> None:
        with self._lock:
            process, self._process = self._process, None
        if process is None:
            return
        if process.stdout:
            process.stdout.close()
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)


def _jpeg_dimensions(data: bytes) -> tuple[int, int]:
    """Reads width/height from a JPEG SOF marker without image dependencies."""
    index = 2
    sof_markers = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
    while index + 8 < len(data):
        if data[index] != 0xFF:
            index += 1
            continue
        marker = data[index + 1]
        if marker in sof_markers:
            height = int.from_bytes(data[index + 5:index + 7], "big")
            width = int.from_bytes(data[index + 7:index + 9], "big")
            return width, height
        if marker in {0xD8, 0xD9}:
            index += 2
            continue
        if index + 4 > len(data):
            break
        length = int.from_bytes(data[index + 2:index + 4], "big")
        if length < 2:
            break
        index += 2 + length
    return 0, 0


class HttpMjpegFrameSource:
    """HTTP MJPEG source with credentials kept out of child-process arguments."""

    def __init__(self, camera: CameraConfig, read_size: int = 16384, max_frame_bytes: int = 20_000_000):
        self.camera = camera
        self.read_size = read_size
        self.max_frame_bytes = max_frame_bytes
        self.sequence = 0
        self._response = None
        self._buffer = bytearray()
        self._lock = threading.Lock()

    def open(self) -> None:
        parts = urlsplit(self.camera.stream_url)
        if parts.scheme not in {"http", "https"}:
            raise ValueError("HTTP MJPEG source requires an http(s) URL")
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        clean_url = urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))
        headers = {"Accept": "multipart/x-mixed-replace,image/jpeg"}
        if parts.username is not None:
            credentials = f"{unquote(parts.username)}:{unquote(parts.password or '')}".encode("utf-8")
            headers["Authorization"] = "Basic " + base64.b64encode(credentials).decode("ascii")
        class NoRedirect(HTTPRedirectHandler):
            def redirect_request(self,*args,**kwargs):
                raise ConnectionError('MJPEG redirects are disabled')
        response = build_opener(NoRedirect).open(Request(clean_url, headers=headers), timeout=self.camera.connect_timeout_seconds)
        content_type = response.headers.get("Content-Type", "").lower()
        if "multipart/" not in content_type and "image/jpeg" not in content_type:
            response.close()
            raise ConnectionError(f"unexpected MJPEG content type: {content_type or 'missing'}")
        with self._lock:
            self._response = response

    def read(self) -> Frame:
        while True:
            start = self._buffer.find(b"\xff\xd8")
            if start >= 0:
                end = self._buffer.find(b"\xff\xd9", start + 2)
                if end >= 0:
                    jpeg = bytes(self._buffer[start:end + 2])
                    del self._buffer[:end + 2]
                    self.sequence += 1
                    width, height = _jpeg_dimensions(jpeg)
                    return Frame(
                        self.camera.id, self.sequence, utc_now(), jpeg, width, height, "mjpeg"
                    )
                if start > 0:
                    del self._buffer[:start]
            with self._lock:
                response = self._response
            if response is None:
                raise RuntimeError("source is not open")
            chunk = response.read(self.read_size)
            if not chunk:
                raise ConnectionError("HTTP MJPEG stream ended")
            self._buffer.extend(chunk)
            if len(self._buffer) > self.max_frame_bytes:
                self._buffer.clear()
                raise ValueError("MJPEG frame exceeds configured size limit")

    def close(self) -> None:
        with self._lock:
            response, self._response = self._response, None
        if response is not None:
            response.close()


def default_source_factory(camera: CameraConfig) -> FrameSource:
    scheme = urlsplit(camera.stream_url).scheme.lower()
    if scheme in {"http", "https"}:
        if urlsplit(camera.stream_url).path.lower().endswith('.mp4'):
            return HttpMp4FrameSource(camera)
        return HttpMjpegFrameSource(camera)
    if scheme == "rtsp":
        return FFmpegFrameSource(camera)
    raise ValueError(f"unsupported stream scheme: {scheme}")


class HttpMp4FrameSource:
    """Bounded finite HTTP file; media timestamps, realtime pacing, no automatic loop."""
    def __init__(self,camera,maximum_bytes=64*1024*1024,download_seconds=30):
        self.camera=camera;self.maximum_bytes=maximum_bytes;self.download_seconds=download_seconds
        self.sequence=0;self._capture=None;self._path=None;self._stop=threading.Event();self._response=None

    def open(self):
        import cv2
        parts=urlsplit(self.camera.stream_url)
        clean=urlunsplit((parts.scheme,parts.netloc.rsplit('@',1)[-1],parts.path,parts.query,''))
        headers={'Accept':'video/mp4'}
        if parts.username is not None:
            value=f"{unquote(parts.username)}:{unquote(parts.password or '')}".encode()
            headers['Authorization']='Basic '+base64.b64encode(value).decode('ascii')
        class NoRedirect(HTTPRedirectHandler):
            def redirect_request(self,*args,**kwargs):
                raise ConnectionError('MP4 redirects are disabled')
        started=time.monotonic()
        try:
            self._response=build_opener(NoRedirect).open(Request(clean,headers=headers),timeout=self.camera.connect_timeout_seconds)
            length=self._response.headers.get('Content-Length')
            if length and int(length)>self.maximum_bytes:raise ValueError('MP4 exceeds configured byte limit')
            fd,self._path=tempfile.mkstemp(suffix='.mp4');count=0;prefix=b''
            with os.fdopen(fd,'wb') as target:
                while not self._stop.is_set():
                    if time.monotonic()-started>self.download_seconds:raise TimeoutError('MP4 download deadline exceeded')
                    block=self._response.read(min(65536,self.maximum_bytes-count+1))
                    if not block:break
                    count+=len(block)
                    if count>self.maximum_bytes:raise ValueError('MP4 exceeds configured byte limit')
                    if not prefix:prefix=block[:32]
                    target.write(block)
            self._response.close();self._response=None
            if self._stop.is_set():raise EOFError('MP4 stopped')
            if b'ftyp' not in prefix:raise ValueError('response is not an MP4 container')
            self._capture=cv2.VideoCapture(self._path)
            if not self._capture.isOpened():raise ValueError('MP4 decoder could not open input')
            self._fps=self._capture.get(cv2.CAP_PROP_FPS)
            if not 0<self._fps<=240:raise ValueError('MP4 has no usable frame rate')
            self._origin=utc_now();self._clock=time.monotonic();self._last_pts=-1
        except Exception:
            self.close();raise

    def read(self):
        import cv2
        if self._capture is None:raise RuntimeError('source is not open')
        ok,bgr=self._capture.read()
        if not ok:raise EOFError('finite MP4 input completed')
        pts=self._capture.get(cv2.CAP_PROP_POS_MSEC)/1000
        if pts==0 and self.sequence:pts=self.sequence/self._fps
        if not pts>=0 or pts<=self._last_pts:raise ValueError('MP4 timestamps must increase')
        if self._stop.wait(max(0,self._clock+pts-time.monotonic())):raise EOFError('MP4 stopped')
        self._last_pts=pts;self.sequence+=1
        rgb=cv2.cvtColor(bgr,cv2.COLOR_BGR2RGB)
        return Frame(self.camera.id,self.sequence,self._origin+timedelta(seconds=pts),rgb.tobytes(),rgb.shape[1],rgb.shape[0],'rgb24')

    def close(self):
        self._stop.set()
        if self._response is not None:self._response.close();self._response=None
        if self._capture is not None:self._capture.release();self._capture=None
        if self._path is not None:
            try:os.unlink(self._path)
            except FileNotFoundError:pass
            self._path=None


class SyntheticFrameSource:
    """Deterministic development source; never use as production evidence input."""

    def __init__(self, camera_id: str, fps: float = 20.0, fail_after: int | None = None):
        self.camera_id = camera_id
        self.period = 1.0 / fps
        self.fail_after = fail_after
        self.sequence = 0
        self.opened = False

    def open(self) -> None:
        self.opened = True

    def read(self) -> Frame:
        if not self.opened:
            raise RuntimeError("source is not open")
        if self.fail_after is not None and self.sequence >= self.fail_after:
            raise ConnectionError("simulated stream failure")
        time.sleep(self.period)
        self.sequence += 1
        return Frame(self.camera_id, self.sequence, utc_now(), b"synthetic")

    def close(self) -> None:
        self.opened = False
