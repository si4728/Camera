"""Resolve YouTube page URLs at each connection; never persist expiring media URLs."""
from dataclasses import replace
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit
from .stream import FFmpegFrameSource


def is_youtube_url(url):
    parts=urlsplit(url)
    return parts.scheme.lower() in {"http","https"} and (parts.hostname or "").lower() in {
        "youtube.com","www.youtube.com","m.youtube.com","music.youtube.com","youtu.be"}


class YouTubeFrameSource(FFmpegFrameSource):
    def __init__(self,camera,**kwargs):
        super().__init__(camera,**kwargs)
        self.page_camera=camera
        self._playback_stop=threading.Event();self._next_frame_at=None

    def open(self):
        self._playback_stop.clear();self._next_frame_at=None
        flags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess,"CREATE_NO_WINDOW") else 0
        try:
            result=subprocess.run([
                sys.executable,"-m","yt_dlp","--ignore-config","--no-playlist",
                "--no-warnings","--socket-timeout","10","--retries","1",
                "--format","best[height<=720]/bestvideo[height<=720]/best/bestvideo",
                "--get-url","--",self.page_camera.stream_url,
            ],capture_output=True,text=True,timeout=45,check=False,creationflags=flags)
        except subprocess.TimeoutExpired:
            raise ConnectionError("YouTube URL resolution timed out") from None
        urls=result.stdout.strip().splitlines()
        if result.returncode or len(urls)!=1 or urlsplit(urls[0]).scheme not in {"http","https"}:
            raise ConnectionError("YouTube stream unavailable; check URL and yt-dlp installation")
        self.camera=replace(self.page_camera,stream_url=urls[0])
        try:super().open()
        except Exception:
            self.close()
            raise ConnectionError("YouTube video connection failed") from None

    def read(self):
        # Pace every decoded frame, retaining frames for detection and recording.
        # Input backpressure prevents the decoder from advancing at normal speed.
        if self._playback_stop.is_set():raise EOFError("YouTube playback stopped")
        if self._next_frame_at is not None:
            if self._playback_stop.wait(max(0,self._next_frame_at-time.monotonic())):
                raise EOFError("YouTube playback stopped")
        frame=super().read()
        self._next_frame_at=time.monotonic()+1/(self.source_fps*self.page_camera.youtube_playback_speed)
        return frame

    def close(self):
        self._playback_stop.set()
        super().close()
