"""Read-only connection diagnostics and explicitly requested, validated camera registration."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
import re
import subprocess
import threading
import time

from .connection_config import ConnectionPolicy
from .connection_runtime import ManagedFrameSource, failure_code
from .domain import CameraConfig
from .onvif_client import OnvifClient, discover_devices


def probe_camera(camera, *, source_factory=ManagedFrameSource, on_source=None, frames=3):
    camera = replace(camera, connection={**camera.connection, "enabled": True})
    camera.validate()
    source = source_factory(camera)
    if on_source:
        on_source(source)
    started = time.monotonic()
    try:
        source.open()
        samples = [source.read() for _ in range(frames)]
        span = (samples[-1].captured_at-samples[0].captured_at).total_seconds()
        return {"success": True, "camera_id": camera.id, "frames": len(samples),
            "elapsed_seconds": round(time.monotonic()-started, 4),
            "sample_fps": round((len(samples)-1)/span, 3) if span > 0 else None,
            "connection": source.status(), "validation": "short_connection_probe_not_sustained_benchmark"}
    except Exception as exc:
        return {"success": False, "camera_id": camera.id, "error": failure_code(exc),
                "connection": source.status(), "elapsed_seconds": round(time.monotonic()-started, 4)}
    finally:
        source.close()


def decoder_capabilities():
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    def run(option):
        result = subprocess.run(["ffmpeg", "-hide_banner", option], capture_output=True, text=True, timeout=10, creationflags=flags)
        if result.returncode:
            raise RuntimeError("ffmpeg_unavailable")
        return result.stdout
    try:
        protocols_output = run("-protocols")
        inputs = protocols_output.split("Input:", 1)[1].split("Output:", 1)[0]
        protocols = set(inputs.split())
        demuxers = {m.group(1) for m in re.finditer(r"^\s*D\s+(\S+)", run("-demuxers"), re.MULTILINE)}
        decoders = {m.group(1) for m in re.finditer(r"^\s*V\S*\s+(\S+)", run("-decoders"), re.MULTILINE)}
        return {"available": True, "inputs": {
            "rtsp": "rtsp" in demuxers, "rtsps": "rtsp" in demuxers and "tls" in protocols,
            "hls": "hls" in demuxers and "http" in protocols,
            **{p: p in protocols for p in ("http", "https", "rtmp", "rtmps", "srt", "udp", "rtp")}},
            "decoders": {c: c in decoders for c in ("h264", "hevc", "mjpeg")},
            "note": "build_capabilities_only_not_device_compatibility"}
    except (OSError, subprocess.SubprocessError, ValueError, IndexError, RuntimeError):
        return {"available": False, "error": "ffmpeg_unavailable"}


class ConnectionDiagnostics:
    """At most one explicit probe/discovery job, independent of analysis and recording."""
    def __init__(self, *, probe=probe_camera, discovery=discover_devices):
        self.probe = probe
        self.discovery = discovery
        self._lock = threading.RLock()
        self._states = {}
        self._thread = None
        self._source = None
        self._closed = False

    def snapshot(self, camera_id):
        with self._lock:
            return dict(self._states.get(camera_id, {"running": False, "state": "idle"}))

    def _start(self, key, work):
        with self._lock:
            if self._closed:
                raise RuntimeError("diagnostics_closed")
            if self._thread and self._thread.is_alive():
                raise RuntimeError("connection_diagnostic_busy")
            self._states[key] = {"running": True, "state": "running"}
            def run():
                try:
                    result = work()
                except Exception as exc:
                    result = {"success": False, "error": failure_code(exc)}
                with self._lock:
                    self._states[key] = {**result, "running": False, "state": "completed"}
                    self._source = None
            self._thread = threading.Thread(target=run, daemon=True, name="camera-connection-diagnostic")
            self._thread.start()
            return dict(self._states[key])

    def start(self, camera):
        def source_ready(source):
            with self._lock:
                if self._closed:
                    source.close()
                    raise RuntimeError("diagnostics_closed")
                self._source = source
        return self._start(camera.id, lambda: self.probe(camera, on_source=source_ready))

    def start_discovery(self, interface="0.0.0.0"):
        import ipaddress
        if not isinstance(interface, str):
            raise ValueError("interface must be an IPv4 string")
        ipaddress.IPv4Address(interface)
        return self._start("__onvif_discovery__", lambda: {"success": True, "devices": self.discovery(interface=interface)})

    def close(self):
        with self._lock:
            self._closed = True
            source, thread = self._source, self._thread
        if source:
            source.close()
        if thread:
            thread.join(3)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("config/cameras.json"))
    sub = parser.add_subparsers(dest="command", required=True)
    discover = sub.add_parser("discover", help="ONVIF WS-Discovery on the selected interface")
    discover.add_argument("--interface", default="0.0.0.0")
    discover.add_argument("--timeout", type=float, default=2)
    sub.add_parser("capabilities", help="Inspect the installed FFmpeg build")
    inspect = sub.add_parser("inspect", help="Read ONVIF Media/Media2 profiles")
    inspect.add_argument("--device-url", required=True)
    inspect.add_argument("--username-env")
    inspect.add_argument("--password-env")
    probe = sub.add_parser("probe", help="Decode a few frames from an existing camera")
    probe.add_argument("--camera-id", required=True)
    register = sub.add_parser("register", help="Verify a new/revised camera before saving configuration")
    register.add_argument("--camera-id", required=True)
    register.add_argument("--name")
    register.add_argument("--url", default="")
    register.add_argument("--onvif-url")
    register.add_argument("--source-token")
    register.add_argument("--username-env")
    register.add_argument("--password-env")
    register.add_argument("--credential-url-env")
    register.add_argument("--candidate", action="append", default=[])
    register.add_argument("--activate", action="store_true", help="Enable after successful probe; server restart required")
    args = parser.parse_args(argv)
    try:
        if args.command == "discover":
            result = {"success": True, "devices": discover_devices(args.timeout, args.interface)}
        elif args.command == "capabilities":
            result = decoder_capabilities()
        elif args.command == "inspect":
            policy = ConnectionPolicy.from_dict({"onvif_url": args.device_url,
                "username_env": args.username_env, "password_env": args.password_env})
            client = OnvifClient(args.device_url, policy.credentials())
            result = {"success": True, "profiles": [p.public() for p in client.profiles()], "profile_errors": client.profile_errors}
        else:
            from .config import CameraRegistry, JsonConfigStore
            registry = CameraRegistry(JsonConfigStore(args.config))
            if args.command == "probe":
                result = probe_camera(registry.get(args.camera_id))
            else:
                existing = next((c for c in registry.list() if c.id == args.camera_id), None)
                policy = {"enabled": True, "onvif_url": args.onvif_url, "onvif_source_token": args.source_token,
                    "username_env": args.username_env, "password_env": args.password_env,
                    "credential_url_env": args.credential_url_env,
                    "candidates": [{"url": url} for url in args.candidate]}
                base = existing or CameraConfig(args.camera_id, args.name or args.camera_id, "", enabled=False)
                camera = replace(base, name=args.name or base.name, stream_url=args.url or base.stream_url,
                    enabled=args.activate or base.enabled, connection=policy)
                camera.validate()
                # Validate the active channel limit before opening an additional stream.
                from .config import validate_camera_set
                validate_camera_set([c for c in registry.list() if c.id != camera.id]+[camera])
                result = probe_camera(camera)
                if result["success"]:
                    registry.upsert(camera)
                    result.update(saved=True, enabled=camera.enabled, restart_required=True)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("success", result.get("available", False)) else 1
    except (ValueError, KeyError, ConnectionError, OSError) as exc:
        print(json.dumps({"success": False, "error": "invalid_configuration" if isinstance(exc, (ValueError, KeyError)) else failure_code(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
