from __future__ import annotations

import base64
import html
import json
import threading
import time
from dataclasses import asdict
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from .discovery_ui import PANEL_HTML as DISCOVERY_HTML, CSS as DISCOVERY_CSS, JS as DISCOVERY_JS
from .connection_ui import PANEL_HTML as CONNECTION_HTML, JS as CONNECTION_JS
from .camera_controls_ui import panel as camera_controls_panel, CSS as CAMERA_CONTROLS_CSS, JS as CAMERA_CONTROLS_JS
from .domain import CameraConfig
from .stream import StreamSupervisor
from .roi_config import JsonRoiStore, MemoryRoiStore, RoiConfig, ROI_SCHEMA_VERSION
from .person_detection import DetectionResultStore
from .events import SqliteEventStore
from .evidence import EventEvidenceStore
from .clips import EventClipRecorder
from .field_capture import frame_as_jpeg
from .labeling import LABELING_SCHEMA_VERSION, LabelingStore
from .incremental_training import IncrementalTrainingManager


class WebApplication:
    """Local-only Phase 3 Web MVP over the shared stream supervisor."""

    def __init__(
        self,
        cameras: list[CameraConfig],
        supervisor: StreamSupervisor,
        roi_store: JsonRoiStore | MemoryRoiStore | None = None,
        detection_results: DetectionResultStore | None = None,
        event_store: SqliteEventStore | None = None,
        evidence_store: EventEvidenceStore | None = None,
        clip_recorder: EventClipRecorder | None = None,
        judgment_processors=None,
        recording_consumers=None,
        confidence_policy=None,
        labeling_store: LabelingStore | None = None,
        training_manager: IncrementalTrainingManager | None = None,
        config_store=None,
    ):
        self.config_store = config_store
        self.recording_lock = threading.RLock()
        self.camera_toggle_handler = None
        self.cameras = {camera.id: camera for camera in cameras}
        self.supervisor = supervisor
        self.roi_store = roi_store or MemoryRoiStore()
        self.detection_results = detection_results
        self.event_store = event_store
        self.evidence_store = evidence_store
        self.clip_recorder = clip_recorder
        self.judgment_processors=judgment_processors if judgment_processors is not None else {}
        self.inference_scheduler = None
        self.recording_consumers=recording_consumers if recording_consumers is not None else {}
        from .confidence_policy import ConfidencePolicy
        self.confidence_policy=confidence_policy or (config_store.load_confidence_policy() if config_store is not None else ConfidencePolicy())
        self.labeling_store = labeling_store
        self.training_manager = training_manager
        from .discovery import VideoDiscovery
        def discovery_cameras():
            values = {c.id: c for c in config_store.load_cameras()} if config_store else {}
            for key, camera in self.cameras.items():
                values.setdefault(key, camera)
            return list(values.values())
        self.discovery = VideoDiscovery(discovery_cameras)
        from .camera_connect import ConnectionDiagnostics
        self.connection_diagnostics = ConnectionDiagnostics()

    @staticmethod
    def preview_lifetime(snapshot):
        # Allow the next AI result to finish, but bound a stalled pipeline.
        return min(15.0,max(1.0,snapshot.inference_ms/1000*2))

    def visible_detections(self,snapshot,*,current_frame=None,streaming=True,synchronized=False):
        if snapshot is None or not streaming:return []
        lifetime=self.preview_lifetime(snapshot) if synchronized else 1.0
        if time.monotonic()-snapshot.updated_monotonic>lifetime:return []
        if not synchronized and current_frame is not None and snapshot.source_captured_at is not None:
            lag=(current_frame.captured_at-snapshot.source_captured_at).total_seconds()
            if lag<0 or lag>1.0:return []
        values=snapshot.to_dict()['detections']
        return [{**v,'confidence':d.confidence} for d,v in zip(snapshot.detections,values) if d.confidence>=self.confidence_policy.box_threshold_for(snapshot.camera_id)]

    def video_status(self,camera_id):
        processor=self.judgment_processors.get(camera_id);recorder=self.recording_consumers.get(camera_id)
        result=processor.get(camera_id) if processor is not None else None
        return {"judgment":result.to_dict() if result is not None else None,
            "storage_error":processor.last_storage_error if processor is not None else None,
            'event_error':processor.last_event_error if processor is not None else None,
            'confidence_policy':{**self.confidence_policy.to_dict(),'effective_box_min_confidence':self.confidence_policy.box_threshold_for(camera_id)},
            "recording":recorder.status() if recorder is not None else None,
            "evidence_transfer":self.evidence_transfer.status() if getattr(self,'evidence_transfer',None) is not None else None}

    def preview(self,camera_id):
        if camera_id not in self.cameras:raise KeyError(camera_id)
        if not self.cameras[camera_id].enabled:raise RuntimeError("camera_disabled")
        broker=self.supervisor.broker(camera_id)
        frame=broker.latest()
        if frame is None:raise RuntimeError("frame not ready")
        snapshot=self.detection_results.get(camera_id) if self.detection_results is not None else None
        streaming=any(h.camera_id==camera_id and h.state=='streaming' for h in self.supervisor.health())
        fresh=snapshot is not None and snapshot.preview_jpeg is not None and streaming and time.monotonic()-snapshot.updated_monotonic<=self.preview_lifetime(snapshot)
        if fresh and snapshot.source_captured_at is not None:
            lag=(frame.captured_at-snapshot.source_captured_at).total_seconds()
            fresh=lag>=0 and snapshot.frame_sequence<=frame.sequence
        if fresh:
            payload=snapshot.preview_jpeg
            sequence=snapshot.frame_sequence
            width,height=snapshot.processing_width,snapshot.processing_height
            detections=self.visible_detections(snapshot,streaming=streaming,synchronized=True)
        else:
            payload=frame_as_jpeg(frame);sequence=frame.sequence
            width,height=frame.width,frame.height;detections=[]
        return {"camera_id":camera_id,"frame_sequence":sequence,"width":width,"height":height,
            "image_jpeg":base64.b64encode(payload).decode('ascii'),"detections":detections,
            "synchronized":bool(fresh),
            "inference_ms":snapshot.inference_ms if fresh else None,
            "frame_age_seconds":max(0,(frame.captured_at-snapshot.source_captured_at).total_seconds()) if fresh and snapshot.source_captured_at is not None else None}

    def set_recording(self,camera_id,enabled):
        from dataclasses import replace
        if camera_id not in self.cameras:raise KeyError(camera_id)
        if type(enabled) is not bool:raise ValueError("enabled must be boolean")
        recorder=self.recording_consumers.get(camera_id)
        if recorder is None or not hasattr(recorder,"set_enabled"):
            raise RuntimeError("Recording is unavailable for this camera")
        with self.recording_lock:
            if not self.cameras[camera_id].enabled:raise RuntimeError("camera_disabled")
            settings=self.config_store.load_video_recording(camera_id) if self.config_store is not None else None
            def persist():
                if self.config_store is not None:
                    self.config_store.update_video_recording(camera_id,enabled=enabled)
            recorder.set_enabled(enabled,persist=persist,settings=settings)
            return recorder.status()

    def set_recording_fps(self,camera_id,fps):
        if camera_id not in self.cameras:raise KeyError(camera_id)
        recorder=self.recording_consumers.get(camera_id)
        if recorder is None:raise RuntimeError("Recording is unavailable")
        with self.recording_lock:
            if not self.cameras[camera_id].enabled:raise RuntimeError("camera_disabled")
            settings=self.config_store.load_video_recording(camera_id) if self.config_store is not None else None
            def persist(updated):
                if self.config_store is not None:
                    self.config_store.update_video_recording(camera_id,nominal_fps=updated.nominal_fps)
            recorder.set_output_fps(fps,persist=persist,settings=settings)
            return recorder.status()

    def set_camera_enabled(self,camera_id,enabled):
        if type(enabled) is not bool:raise ValueError("enabled must be boolean")
        if camera_id not in self.cameras:raise KeyError(camera_id)
        if self.camera_toggle_handler is None:raise RuntimeError("live_camera_control_unavailable")
        with self.recording_lock:
            return self.camera_toggle_handler(camera_id,enabled)

    def handler_type(self) -> type[BaseHTTPRequestHandler]:
        application = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "EdgeVision/0.1"

            def handle(self) -> None:
                try:
                    super().handle()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    self.close_connection = True

            def do_GET(self) -> None:
                path = urlsplit(self.path).path
                if path == "/":
                    self._dashboard()
                elif path == "/api/v1/discovery":
                    self._json(application.discovery.snapshot())
                elif path == "/api/v1/discovery/networks":
                    self._json({"networks": application.discovery.network_provider()})
                elif path == "/api/v1/onvif/discovery":
                    self._json(application.connection_diagnostics.snapshot("__onvif_discovery__"))
                elif path.startswith("/api/v1/cameras/") and path.endswith("/connection"):
                    camera_id = path.removeprefix("/api/v1/cameras/").removesuffix("/connection").strip("/")
                    if camera_id not in application.cameras:
                        self._json({"error": "unknown_camera"}, HTTPStatus.NOT_FOUND)
                    else:
                        self._json(application.connection_diagnostics.snapshot(camera_id))
                elif path == "/api/v1/health":
                    self._json([asdict(item) for item in application.supervisor.health()])
                elif path == "/api/v1/inference":
                    scheduler = application.inference_scheduler
                    self._json(scheduler.status() if scheduler else {"enabled": False})
                elif path == "/api/v1/cameras":
                    self._json([
                        {
                            "id": camera.id,
                            "name": camera.name,
                            "enabled": camera.enabled,
                            "stream_url": camera.safe_stream_url,
                            "input_scheme": urlsplit(camera.stream_url).scheme,
                            "input_configured": bool(camera.stream_url),
                        }
                        for camera in application.cameras.values()
                    ])
                elif path.startswith("/api/v1/cameras/") and path.endswith("/preview"):
                    camera_id=path.removeprefix("/api/v1/cameras/").removesuffix("/preview").strip("/")
                    try:self._json(application.preview(camera_id))
                    except KeyError:self._json({"error":"unknown camera"},HTTPStatus.NOT_FOUND)
                    except (ValueError,RuntimeError):self._json({"error":"preview unavailable"},HTTPStatus.SERVICE_UNAVAILABLE)
                elif path.startswith("/api/v1/cameras/") and path.endswith("/status"):
                    camera_id = path.removeprefix("/api/v1/cameras/").removesuffix("/status").strip("/")
                    self._camera_status(camera_id)
                elif path.startswith("/api/v1/cameras/") and path.endswith("/rois"):
                    camera_id = path.removeprefix("/api/v1/cameras/").removesuffix("/rois").strip("/")
                    self._get_rois(camera_id)
                elif path.startswith("/api/v1/cameras/") and path.endswith("/snapshot"):
                    camera_id = path.removeprefix("/api/v1/cameras/").removesuffix("/snapshot").strip("/")
                    self._snapshot(camera_id)
                elif path == "/api/v1/labeling/classes":
                    self._get_label_classes()
                elif path.startswith("/api/v1/labeling/captures/") and path.endswith("/image"):
                    capture_id = path.removeprefix("/api/v1/labeling/captures/").removesuffix("/image").strip("/")
                    self._labeling_image(capture_id)
                elif path.startswith("/api/v1/labeling/captures/"):
                    capture_id = path.removeprefix("/api/v1/labeling/captures/").strip("/")
                    self._get_labeling_capture(capture_id)
                elif path == "/api/v1/training/status":
                    self._training_status()
                elif path.startswith("/api/v1/training/jobs/") and path.endswith("/log"):
                    job_id = path.removeprefix("/api/v1/training/jobs/").removesuffix("/log").strip("/")
                    self._training_log(job_id)
                elif path.startswith("/api/v1/training/jobs/"):
                    job_id = path.removeprefix("/api/v1/training/jobs/").strip("/")
                    self._training_job(job_id)
                elif path == "/api/v1/events":
                    self._events()
                elif path.startswith("/api/v1/events/") and path.endswith("/image"):
                    event_id = path.removeprefix("/api/v1/events/").removesuffix("/image").strip("/")
                    self._event_image(event_id)
                elif path.startswith("/api/v1/events/") and path.endswith("/clip"):
                    event_id = path.removeprefix("/api/v1/events/").removesuffix("/clip").strip("/")
                    self._event_clip(event_id)
                elif path.startswith("/live/") and path.endswith(".mjpg"):
                    camera_id = path.removeprefix("/live/").removesuffix(".mjpg")
                    self._live(camera_id)
                elif path == "/assets/app.js":
                    self._asset(APP_JS, "text/javascript; charset=utf-8")
                elif path == "/assets/styles.css":
                    self._asset(STYLES_CSS, "text/css; charset=utf-8")
                else:
                    self.send_error(HTTPStatus.NOT_FOUND)

            def do_PUT(self) -> None:
                path = urlsplit(self.path).path
                if path.startswith("/api/v1/cameras/") and path.endswith("/enabled"):
                    camera_id = path.removeprefix("/api/v1/cameras/").removesuffix("/enabled").strip("/")
                    self._put_camera_enabled(camera_id)
                elif path.startswith("/api/v1/cameras/") and path.endswith("/rois"):
                    camera_id = path.removeprefix("/api/v1/cameras/").removesuffix("/rois").strip("/")
                    self._put_rois(camera_id)
                elif path.startswith("/api/v1/cameras/") and path.endswith("/recording"):
                    camera_id = path.removeprefix("/api/v1/cameras/").removesuffix("/recording").strip("/")
                    self._put_recording(camera_id)
                elif path == "/api/v1/labeling/classes":
                    self._put_label_classes()
                elif path.startswith("/api/v1/labeling/captures/") and path.endswith("/annotations"):
                    capture_id = path.removeprefix("/api/v1/labeling/captures/").removesuffix("/annotations").strip("/")
                    self._put_labeling_annotations(capture_id)
                else:
                    self.send_error(HTTPStatus.NOT_FOUND)

            def do_POST(self) -> None:
                path = urlsplit(self.path).path
                if path == "/api/v1/discovery":
                    self._start_discovery()
                elif path == "/api/v1/onvif/discovery":
                    self._connection_action()
                elif path.startswith("/api/v1/cameras/") and path.endswith("/connection"):
                    camera_id = path.removeprefix("/api/v1/cameras/").removesuffix("/connection").strip("/")
                    self._connection_action(camera_id)
                elif path.startswith("/api/v1/cameras/") and path.endswith("/labeling/captures"):
                    camera_id = path.removeprefix("/api/v1/cameras/").removesuffix("/labeling/captures").strip("/")
                    self._capture_for_labeling(camera_id)
                elif path == "/api/v1/training/jobs":
                    self._start_training()
                else:
                    self.send_error(HTTPStatus.NOT_FOUND)

            def _put_camera_enabled(self,camera_id):
                origin=self.headers.get("Origin")
                if self.headers.get("Sec-Fetch-Site")=="cross-site" or (origin and urlsplit(origin).netloc!=self.headers.get("Host")):
                    self._json({"error":"다른 출처에서 카메라를 변경할 수 없습니다."},HTTPStatus.FORBIDDEN)
                    return
                try:
                    length=int(self.headers.get("Content-Length","0"))
                    if not 0 < length <= 4096:raise ValueError()
                    body=json.loads(self.rfile.read(length))
                    if not isinstance(body,dict) or set(body)!={"enabled"} or type(body["enabled"]) is not bool:raise ValueError()
                    result=application.set_camera_enabled(camera_id,body["enabled"])
                except KeyError:
                    self._json({"error":"카메라를 찾을 수 없습니다."},HTTPStatus.NOT_FOUND);return
                except (ValueError,TypeError):
                    self._json({"error":"enabled는 true 또는 false여야 하며 카메라 설정이 유효해야 합니다."},HTTPStatus.BAD_REQUEST);return
                except RuntimeError:
                    self._json({"error":"카메라 상태를 변경할 수 없습니다. 실행 모드와 설정을 확인하세요."},HTTPStatus.CONFLICT);return
                except OSError:
                    self._json({"error":"카메라 설정 저장 또는 적용에 실패했습니다."},HTTPStatus.SERVICE_UNAVAILABLE);return
                except Exception:
                    self._json({"error":"카메라 상태 적용에 실패했습니다."},HTTPStatus.INTERNAL_SERVER_ERROR);return
                self._json(result)

            def _connection_action(self, camera_id=None):
                origin = self.headers.get("Origin")
                if self.headers.get("Sec-Fetch-Site") == "cross-site" or (origin and urlsplit(origin).netloc != self.headers.get("Host")):
                    self._json({"error": "cross_site_request_rejected"}, HTTPStatus.FORBIDDEN)
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 4096:
                        raise ValueError()
                    body = json.loads(self.rfile.read(length))
                    if not isinstance(body, dict) or set(body) - ({"interface"} if camera_id is None else set()):
                        raise ValueError()
                    if camera_id is None:
                        result = application.connection_diagnostics.start_discovery(body.get("interface", "0.0.0.0"))
                    else:
                        result = application.connection_diagnostics.start(application.cameras[camera_id])
                    self._json(result, HTTPStatus.ACCEPTED)
                except KeyError:
                    self._json({"error": "unknown_camera"}, HTTPStatus.NOT_FOUND)
                except (ValueError, TypeError):
                    self._json({"error": "invalid_connection_request"}, HTTPStatus.BAD_REQUEST)
                except RuntimeError:
                    self._json({"error": "connection_diagnostic_busy"}, HTTPStatus.CONFLICT)

            def _start_discovery(self):
                origin = self.headers.get('Origin')
                if self.headers.get('Sec-Fetch-Site') == 'cross-site' or (origin and urlsplit(origin).netloc != self.headers.get('Host')):
                    self._json({'error': 'Cross-site discovery is not allowed.'}, HTTPStatus.FORBIDDEN)
                    return
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= 4096:
                        raise ValueError('Invalid request size.')
                    document = json.loads(self.rfile.read(length))
                    if not isinstance(document, dict):
                        raise ValueError('A JSON object is required.')
                    networks = document.get('networks')
                    if networks is None:
                        networks = application.discovery.network_provider()
                    result = application.discovery.start(networks)
                except RuntimeError as exc:
                    self._json({'error': str(exc)}, HTTPStatus.CONFLICT)
                    return
                except (ValueError, TypeError):
                    self._json({'error': 'Use private IPv4 CIDRs, /24 or narrower, up to 512 hosts.'}, HTTPStatus.BAD_REQUEST)
                    return
                except Exception:
                    self._json({'error': 'Cannot read discovery configuration or interfaces.'}, HTTPStatus.INTERNAL_SERVER_ERROR)
                    return
                self._json(result, HTTPStatus.ACCEPTED)

            def _headers(
                self,
                content_type: str,
                length: int | None = None,
                status: HTTPStatus = HTTPStatus.OK,
            ) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' blob:; style-src 'self'; script-src 'self'")
                if length is not None:
                    self.send_header("Content-Length", str(length))
                self.end_headers()

            def _json(self, value: object, status: HTTPStatus = HTTPStatus.OK) -> None:
                payload = json.dumps(value, default=self._json_default, ensure_ascii=False).encode("utf-8")
                try:
                    self._headers("application/json; charset=utf-8", len(payload), status)
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    self.close_connection = True

            def _asset(self, content: str, content_type: str) -> None:
                payload = content.encode("utf-8")
                self._headers(content_type, len(payload))
                self.wfile.write(payload)

            def _request_json(self) -> object:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 1 or length > 1_000_000:
                    raise ValueError("request body size is invalid")
                return json.loads(self.rfile.read(length))

            def _put_recording(self,camera_id):
                origin=self.headers.get("Origin")
                if self.headers.get("Sec-Fetch-Site")=="cross-site" or (origin and urlsplit(origin).netloc!=self.headers.get("Host")):
                    self._json({"error":"Cross-site recording control is not allowed."},HTTPStatus.FORBIDDEN)
                    return
                if camera_id not in application.cameras:
                    self._json({"error":"Unknown camera"},HTTPStatus.NOT_FOUND)
                    return
                try:
                    document=self._request_json()
                    if not isinstance(document,dict):raise ValueError("JSON object required")
                    if set(document)=={"nominal_fps"}:
                        status=application.set_recording_fps(camera_id,document["nominal_fps"])
                    elif set(document)=={"enabled"} and type(document["enabled"]) is bool:
                        status=application.set_recording(camera_id,document["enabled"])
                    else:raise ValueError("Send enabled or nominal_fps")
                except (ValueError,TypeError) as exc:
                    self._json({"error":str(exc)},HTTPStatus.BAD_REQUEST)
                    return
                except RuntimeError as exc:
                    self._json({"error":str(exc)},HTTPStatus.CONFLICT)
                    return
                except Exception:
                    self._json({"error":"Could not update recording or save settings."},HTTPStatus.INTERNAL_SERVER_ERROR)
                    return
                self._json({"camera_id":camera_id,"recording":status})

            def _camera_status(self, camera_id: str) -> None:
                try:
                    broker = application.supervisor.broker(camera_id)
                    health = next(
                        item for item in application.supervisor.health() if item.camera_id == camera_id
                    )
                except (KeyError, StopIteration):
                    self.send_error(HTTPStatus.NOT_FOUND, "unknown camera")
                    return
                frame = broker.latest()
                detection_snapshot = (
                    application.detection_results.get(camera_id)
                    if application.detection_results is not None else None
                )
                self._json({
                    **asdict(health),
                    "width": frame.width if frame else None,
                    "height": frame.height if frame else None,
                    "codec": frame.codec if frame else None,
                    "sequence": frame.sequence if frame else None,
                    "detections": detection_snapshot.to_dict()["detections"] if detection_snapshot else [],
                    'display_detections':application.visible_detections(detection_snapshot,current_frame=frame,streaming=health.state=='streaming' and frame is not None),
                    "inference_ms": detection_snapshot.inference_ms if detection_snapshot else None,
                    "model_version": detection_snapshot.model_version if detection_snapshot else None,
                    "ai_width": application.cameras[camera_id].ai_width,
                    "ai_height": application.cameras[camera_id].ai_height,
                    "processing_width": detection_snapshot.processing_width if detection_snapshot else None,
                    "processing_height": detection_snapshot.processing_height if detection_snapshot else None,
                    **application.video_status(camera_id),
                })

            def _get_rois(self, camera_id: str) -> None:
                if camera_id not in application.cameras:
                    self.send_error(HTTPStatus.NOT_FOUND, "unknown camera")
                    return
                rois = application.roi_store.get(camera_id)
                self._json({
                    "schema_version": ROI_SCHEMA_VERSION,
                    "camera_id": camera_id,
                    "rois": [roi.to_dict() for roi in rois],
                })

            def _put_rois(self, camera_id: str) -> None:
                if camera_id not in application.cameras:
                    self.send_error(HTTPStatus.NOT_FOUND, "unknown camera")
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length < 1 or length > 1_000_000:
                        raise ValueError("request body size is invalid")
                    document = json.loads(self.rfile.read(length))
                    if document.get("schema_version", ROI_SCHEMA_VERSION) != ROI_SCHEMA_VERSION:
                        raise ValueError("unsupported ROI schema version")
                    values = document.get("rois")
                    if not isinstance(values, list) or len(values) > 100:
                        raise ValueError("rois must be a list with at most 100 items")
                    rois = [RoiConfig.from_dict(value) for value in values]
                    application.roi_store.replace(camera_id, rois)
                except (ValueError, TypeError, KeyError, IndexError, json.JSONDecodeError) as exc:
                    self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                self._json({
                    "schema_version": ROI_SCHEMA_VERSION,
                    "camera_id": camera_id,
                    "rois": [roi.to_dict() for roi in rois],
                })

            @staticmethod
            def _json_default(value: object) -> str:
                if isinstance(value, datetime):
                    return value.isoformat()
                return str(value)

            def _snapshot(self, camera_id: str) -> None:
                if camera_id not in application.cameras or not application.cameras[camera_id].enabled:
                    self.send_error(HTTPStatus.NOT_FOUND,"camera disabled or unknown")
                    return
                try:
                    frame = application.supervisor.broker(camera_id).latest()
                except KeyError:
                    self.send_error(HTTPStatus.NOT_FOUND, "unknown camera")
                    return
                if frame is None:
                    self.send_error(HTTPStatus.SERVICE_UNAVAILABLE, "frame not ready")
                    return
                if frame.codec not in {"mjpeg", "jpeg", "rgb24"}:
                    self.send_error(HTTPStatus.NOT_IMPLEMENTED, "snapshot encoder is not configured")
                    return
                try:
                    payload = frame_as_jpeg(frame)
                except (ValueError, RuntimeError):
                    self.send_error(HTTPStatus.SERVICE_UNAVAILABLE, "frame could not be encoded")
                    return
                self._headers("image/jpeg", len(payload))
                self.wfile.write(payload)

            def _labeling_store(self) -> LabelingStore | None:
                if application.labeling_store is None:
                    self.send_error(HTTPStatus.SERVICE_UNAVAILABLE, "labeling store is not configured")
                    return None
                return application.labeling_store

            def _get_label_classes(self) -> None:
                store = self._labeling_store()
                if store is None:
                    return
                try:
                    classes = store.classes()
                except (ValueError, OSError, json.JSONDecodeError) as exc:
                    self._json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                    return
                self._json({"schema_version": LABELING_SCHEMA_VERSION, "classes": classes})

            def _put_label_classes(self) -> None:
                store = self._labeling_store()
                if store is None:
                    return
                try:
                    document = self._request_json()
                    if not isinstance(document, dict):
                        raise ValueError("request body must be an object")
                    if document.get("schema_version", LABELING_SCHEMA_VERSION) != LABELING_SCHEMA_VERSION:
                        raise ValueError("unsupported labeling class schema version")
                    classes = store.replace_classes(document.get("classes"))
                except (ValueError, TypeError, OSError, json.JSONDecodeError) as exc:
                    self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                self._json({"schema_version": LABELING_SCHEMA_VERSION, "classes": classes})

            def _capture_for_labeling(self, camera_id: str) -> None:
                store = self._labeling_store()
                if store is None:
                    return
                if camera_id not in application.cameras:
                    self.send_error(HTTPStatus.NOT_FOUND, "unknown camera")
                    return
                try:
                    frame = application.supervisor.broker(camera_id).latest()
                except KeyError:
                    self.send_error(HTTPStatus.NOT_FOUND, "unknown camera")
                    return
                if frame is None:
                    self.send_error(HTTPStatus.SERVICE_UNAVAILABLE, "frame not ready")
                    return
                try:
                    capture = store.capture(camera_id, frame)
                except (ValueError, RuntimeError, OSError) as exc:
                    self._json({"error": str(exc)}, HTTPStatus.SERVICE_UNAVAILABLE)
                    return
                capture = dict(capture)
                capture["image_url"] = f"/api/v1/labeling/captures/{capture['capture_id']}/image"
                self._json(capture, HTTPStatus.CREATED)

            def _get_labeling_capture(self, capture_id: str) -> None:
                store = self._labeling_store()
                if store is None:
                    return
                try:
                    capture = store.get(capture_id)
                except (KeyError, FileNotFoundError, ValueError, json.JSONDecodeError):
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                capture = dict(capture)
                capture["image_url"] = f"/api/v1/labeling/captures/{capture_id}/image"
                self._json(capture)

            def _labeling_image(self, capture_id: str) -> None:
                store = self._labeling_store()
                if store is None:
                    return
                try:
                    payload = store.image_path(capture_id).read_bytes()
                except (KeyError, FileNotFoundError, ValueError, json.JSONDecodeError):
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                self._headers("image/jpeg", len(payload))
                self.wfile.write(payload)

            def _put_labeling_annotations(self, capture_id: str) -> None:
                store = self._labeling_store()
                if store is None:
                    return
                try:
                    document = self._request_json()
                    if not isinstance(document, dict):
                        raise ValueError("request body must be an object")
                    if document.get("schema_version", LABELING_SCHEMA_VERSION) != LABELING_SCHEMA_VERSION:
                        raise ValueError("unsupported labeling annotation schema version")
                    capture = store.save_annotations(capture_id, document.get("boxes"))
                except KeyError:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                except (ValueError, TypeError, OSError, json.JSONDecodeError) as exc:
                    self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                capture = dict(capture)
                capture["image_url"] = f"/api/v1/labeling/captures/{capture_id}/image"
                self._json(capture)

            def _training_manager(self) -> IncrementalTrainingManager | None:
                if application.training_manager is None:
                    self.send_error(HTTPStatus.SERVICE_UNAVAILABLE, "training manager is not configured")
                    return None
                return application.training_manager

            def _training_status(self) -> None:
                manager = self._training_manager()
                if manager is None:
                    return
                try:
                    self._json(manager.summary())
                except (ValueError, OSError, json.JSONDecodeError) as exc:
                    self._json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

            def _start_training(self) -> None:
                manager = self._training_manager()
                if manager is None:
                    return
                try:
                    document = self._request_json()
                    if not isinstance(document, dict):
                        raise ValueError("request body must be an object")
                    job = manager.start(document)
                except RuntimeError as exc:
                    self._json({"error": str(exc)}, HTTPStatus.CONFLICT)
                    return
                except (ValueError, TypeError, FileNotFoundError, OSError, json.JSONDecodeError) as exc:
                    self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                self._json(job, HTTPStatus.CREATED)

            def _training_job(self, job_id: str) -> None:
                manager = self._training_manager()
                if manager is None:
                    return
                try:
                    self._json(manager.job(job_id))
                except (KeyError, ValueError, OSError, json.JSONDecodeError):
                    self.send_error(HTTPStatus.NOT_FOUND)

            def _training_log(self, job_id: str) -> None:
                manager = self._training_manager()
                if manager is None:
                    return
                try:
                    payload = manager.log_tail(job_id).encode("utf-8")
                except (KeyError, ValueError, OSError, json.JSONDecodeError):
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                self._headers("text/plain; charset=utf-8", len(payload))
                self.wfile.write(payload)

            def _events(self) -> None:
                if application.event_store is None:
                    self._json([])
                    return
                self._json([
                    {
                        "event_id": event.event_id,
                        "camera_id": event.camera_id,
                        "event_type": event.event_type,
                        "occurred_at": event.occurred_at,
                        "confidence": event.confidence,
                        "track_id": event.track_id,
                        "status": event.status.value,
                        "metadata": event.metadata,
                        "image_url": (
                            f"/api/v1/events/{event.event_id}/image"
                            if event.metadata.get("evidence_image") else None
                        ),
                        "clip_url": (
                            f"/api/v1/events/{event.event_id}/clip"
                            if event.metadata.get("evidence_clip") else None
                        ),
                    }
                    for event in application.event_store.search(limit=100)
                ])

            def _event_image(self, event_id: str) -> None:
                if application.event_store is None or application.evidence_store is None:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                try:
                    event = application.event_store.get(event_id)
                    evidence_path=application.evidence_store.path_for(event)
                    payload = evidence_path.read_bytes()
                except (KeyError, FileNotFoundError, ValueError):
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                self._headers("image/png" if evidence_path.suffix.lower()=='.png' else "image/jpeg", len(payload))
                self.wfile.write(payload)

            def _event_clip(self, event_id: str) -> None:
                if application.event_store is None or application.clip_recorder is None:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                try:
                    event = application.event_store.get(event_id)
                    payload = application.clip_recorder.path_for(event).read_bytes()
                except (KeyError, FileNotFoundError, ValueError):
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                self._headers("video/mp4", len(payload))
                self.wfile.write(payload)

            def _live(self, camera_id: str) -> None:
                if camera_id not in application.cameras or not application.cameras[camera_id].enabled:
                    self.send_error(HTTPStatus.NOT_FOUND,"camera disabled or unknown")
                    return
                try:
                    broker = application.supervisor.broker(camera_id)
                except KeyError:
                    self.send_error(HTTPStatus.NOT_FOUND, "unknown camera")
                    return
                self._headers("multipart/x-mixed-replace; boundary=frame")
                last_sequence = -1
                try:
                    while True:
                        if not application.cameras[camera_id].enabled:return
                        frame = broker.latest()
                        if frame is None or frame.sequence == last_sequence or frame.codec not in {"mjpeg", "jpeg", "rgb24"}:
                            time.sleep(0.03)
                            continue
                        last_sequence = frame.sequence
                        try:
                            payload = frame_as_jpeg(frame)
                        except (ValueError, RuntimeError):
                            continue
                        header = (
                            b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                            + str(len(payload)).encode("ascii")
                            + b"\r\n\r\n"
                        )
                        self.wfile.write(header + payload + b"\r\n")
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    return

            def _dashboard(self) -> None:
                # Finite previews carry matching inference images and detections.
                snapshot_mode=True
                cards = "".join(
                    f'<section class="camera-card" data-camera-id="{html.escape(camera.id)}">'
                    f'<header><div><span class="status-dot"></span><h2>{html.escape(camera.name)}</h2>'
                    f'<p class="status-text">연결 확인 중</p></div>'
                    f'<button class="fullscreen" type="button">전체화면</button></header>'
                    f'<div class="camera-preview"><div class="video-wrap"><img src="{("/api/v1/cameras/" + html.escape(camera.id) + "/snapshot") if snapshot_mode else ("/live/" + html.escape(camera.id) + ".mjpg")}" '
                    f'data-snapshot-mode="{str(snapshot_mode).lower()}" '
                    f'alt="{html.escape(camera.name)} 실시간 영상"><canvas class="roi-canvas"></canvas></div>'
                    f'<div class="recording-controls"><span class="recording-status" role="status" aria-live="polite">녹화 상태 확인 중</span>'
                    f'<label>FPS <input class="recording-fps" type="number" min="0.1" max="60" step="0.1" value="30" aria-label="{html.escape(camera.name)} recording FPS" disabled></label>'
                    f'<button class="recording-fps-save" type="button" disabled>FPS ??</button>'
                    f'<button class="recording-toggle" type="button" role="switch" aria-checked="false" aria-label="{html.escape(camera.name)} 녹화" disabled>녹화 OFF</button></div></div>'
                    f'<dl><div><dt>입력</dt><dd>{html.escape(urlsplit(camera.stream_url).scheme.upper())}</dd></div>'
                    f'<div><dt>해상도</dt><dd class="resolution">-</dd></div>'
                    f'<div><dt>수신 Frame</dt><dd class="frames">0</dd></div>'
                    f'<div><dt>Drop</dt><dd class="drops">0</dd></div>'
                    f'<div><dt>재연결</dt><dd class="reconnects">0</dd></div>'
                    f'<div><dt>연결 경로</dt><dd class="connection-route">기본 입력</dd></div>'
                    f'<div><dt>마지막 Frame</dt><dd class="last-frame">-</dd></div>'
                    f'<div><dt>검출 객체</dt><dd class="object-count">0</dd></div>'
                    f'<div><dt>AI 추론</dt><dd class="inference-time">-</dd></div></dl>'
                    f'<div class="actions"><a class="snapshot" href="/api/v1/cameras/{html.escape(camera.id)}/snapshot" '
                    f'target="_blank" rel="noopener">현재 화면 열기</a>'
                    f'<div><button class="labeling-open" type="button">라벨링</button>'
                    f'<button class="connection-probe" type="button">연결 진단</button>'
                    f'<button class="roi-toggle" type="button">ROI 설정</button></div></div>'
                    f'<p class="connection-result" role="status" aria-live="polite"></p>'
                    f'<div class="roi-panel" hidden><div class="roi-tools">'
                    f'<input class="roi-name" maxlength="40" value="감시영역" aria-label="ROI 이름">'
                    f'<select class="roi-type" aria-label="ROI 유형"><option value="include">포함영역</option>'
                    f'<option value="exclude">제외영역</option></select>'
                    f'<button class="roi-add" type="button">다각형 추가</button>'
                    f'<button class="roi-undo" type="button">점 취소</button>'
                    f'<button class="roi-clear" type="button">전체 삭제</button>'
                    f'<button class="roi-save" type="button">저장</button></div>'
                    f'<p class="roi-help">다각형 추가 후 영상에서 3개 이상의 점을 클릭하고 첫 점을 다시 클릭하세요.</p>'
                    f'<ul class="roi-list"></ul></div></section>'
                    for camera in application.cameras.values() if camera.enabled
                )
                if not cards:cards='<p class="camera-empty">사용 중인 카메라가 없습니다. 하단 카메라 사용 설정에서 TRUE를 선택하세요.</p>'
                camera_controls=camera_controls_panel(list(application.cameras.values()),application.camera_toggle_handler is not None)
                document = f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>AI Edge Vision</title><link rel="stylesheet" href="/assets/styles.css"></head>
<body><main><div class="page-title"><div><p>EDGE MONITORING</p><h1>AI Edge Vision Server</h1></div>
<span>LIVE</span></div><div class="grid">{cards}</div>
<section class="events-panel"><header><div><p>SAFETY EVENTS</p><h2>최근 지게차·사람 근접 경보</h2></div>
<span class="event-count">0건</span></header><div class="events-empty">발생한 경보가 없습니다.</div>
<div class="events-list"></div></section>
<section class="training-panel"><header><div><p>INCREMENTAL TRAINING</p><h2>기존 가중치 추가 학습</h2></div>
  <span class="training-state">확인 중</span></header>
  <div class="training-summary"><span class="training-images">라벨 이미지 -</span><span class="training-classes">Class -</span><span class="training-weight">기준 Weight -</span></div>
  <div class="training-controls">
    <label>Epoch<input class="training-epochs" type="number" min="1" max="100" value="10"></label>
    <label>Batch<input class="training-batch" type="number" min="1" max="32" value="2"></label>
    <label>Image size<select class="training-imgsz"><option>320</option><option>416</option><option>512</option><option>640</option></select></label>
    <label>Device<select class="training-device"><option value="auto">자동 GPU/CPU</option><option value="cpu">CPU</option><option value="cuda:0">GPU 0</option></select></label>
    <button class="training-start" type="button">추가 학습 시작</button>
  </div>
  <p class="training-help">최소 5개의 저장 완료 라벨이 필요합니다. 학습 결과는 후보 모델로 저장되며 현재 운영 모델을 자동 교체하지 않습니다.</p>
  <pre class="training-log" hidden></pre>
</section>
{CONNECTION_HTML}
{DISCOVERY_HTML}
{camera_controls}</main>
<section class="labeling-modal" hidden aria-label="스크린샷 라벨링">
  <div class="labeling-dialog">
    <header><div><p>DATA LABELING</p><h2><span class="labeling-camera">-</span> 스크린샷 라벨링</h2></div>
      <button class="labeling-close" type="button">닫기</button></header>
    <div class="labeling-layout">
      <div class="labeling-stage"><img alt="라벨링 스크린샷" hidden><canvas></canvas><div class="labeling-loading">스크린샷을 저장하는 중입니다.</div></div>
      <aside class="labeling-sidebar">
        <label>선택 클래스<select class="labeling-class"></select></label>
        <div class="labeling-buttons"><button class="labeling-class-edit" type="button">클래스 편집</button>
          <button class="labeling-undo" type="button">마지막 박스 취소</button>
          <button class="labeling-clear" type="button">박스 전체 삭제</button></div>
        <div class="labeling-class-panel" hidden><label>클래스 목록<textarea rows="6" maxlength="6500"></textarea></label>
          <p>한 줄에 클래스 하나를 입력하세요. 순서는 YOLO class ID가 됩니다.</p>
          <button class="labeling-class-save" type="button">클래스 목록 저장</button></div>
        <p class="labeling-help">이미지에서 객체의 왼쪽 위부터 오른쪽 아래까지 드래그하세요.</p>
        <ol class="labeling-box-list"></ol>
        <button class="labeling-save" type="button">라벨 저장</button>
      </aside>
    </div>
  </div>
</section>
<script src="/assets/app.js"></script></body></html>"""
                payload = document.encode("utf-8")
                self._headers("text/html; charset=utf-8", len(payload))
                self.wfile.write(payload)

            def log_message(self, format: str, *args: object) -> None:
                return

        return Handler


STYLES_CSS = """
:root{color-scheme:dark;font-family:Inter,Segoe UI,system-ui,sans-serif;background:#07111f;color:#e5edf7}
*{box-sizing:border-box}body{margin:0;min-height:100vh;background:radial-gradient(circle at 80% 0,#173456 0,transparent 35%),#07111f;padding:28px}
main{width:min(1480px,100%);margin:auto}.page-title{display:flex;align-items:end;justify-content:space-between;margin-bottom:22px}
.page-title p{margin:0 0 5px;color:#38bdf8;font-size:12px;font-weight:800;letter-spacing:.2em}.page-title h1{margin:0;font-size:clamp(24px,4vw,38px)}
.page-title>span{color:#fb7185;border:1px solid #fb718566;background:#fb718512;padding:7px 13px;border-radius:99px;font-weight:800;font-size:12px;letter-spacing:.14em}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(680px,100%),1fr));gap:20px}.camera-card{background:#0d1b2dcc;border:1px solid #28415f;border-radius:18px;padding:16px;box-shadow:0 22px 60px #0006}
.camera-card header{display:flex;align-items:center;justify-content:space-between;margin-bottom:13px}.camera-card header>div{display:grid;grid-template-columns:auto 1fr;align-items:center;column-gap:9px}
h2{font-size:18px;margin:0}.status-text{grid-column:2;margin:3px 0 0;color:#91a4bb;font-size:12px}.status-dot{width:10px;height:10px;border-radius:50%;background:#f59e0b;box-shadow:0 0 16px currentColor}
.camera-card.online .status-dot{background:#34d399}.camera-card.offline .status-dot{background:#fb7185}.fullscreen,.roi-toggle,.labeling-open,.roi-tools button,.roi-tools select,.roi-tools input{border:1px solid #385574;background:#13263c;color:#dce9f7;padding:8px 12px;border-radius:9px}.fullscreen,.roi-toggle,.labeling-open,.roi-tools button{cursor:pointer}.labeling-open{border-color:#22c55e;color:#bbf7d0;margin-right:8px}
.video-wrap{position:relative;width:min(100%,var(--preview-width,100%));aspect-ratio:var(--preview-ratio,16/9);margin-inline:auto;display:grid;place-items:center;overflow:hidden;border-radius:12px;background:#02060b;border:1px solid #1f334b}.video-wrap:fullscreen{width:100%;height:100%;aspect-ratio:auto}.video-wrap img{width:100%;height:100%;object-fit:contain;min-width:0;min-height:0}.roi-canvas{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}.camera-card.roi-editing .roi-canvas{pointer-events:auto;cursor:crosshair}.camera-card.roi-editing .video-wrap{border-color:#38bdf8;box-shadow:0 0 0 2px #38bdf844}
dl{display:grid;grid-template-columns:repeat(6,1fr);gap:8px;margin:13px 0}dl div{background:#101f32;padding:10px;border-radius:9px;min-width:0}dt{font-size:10px;text-transform:uppercase;color:#7f94ad;margin-bottom:5px}dd{margin:0;font-size:13px;font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.actions{display:flex;align-items:center;justify-content:space-between}.snapshot{display:inline-block;color:#7dd3fc;text-decoration:none;font-size:13px;font-weight:700;padding:6px 0}.roi-panel{margin-top:14px;padding-top:14px;border-top:1px solid #28415f}.roi-tools{display:flex;flex-wrap:wrap;gap:8px}.roi-tools input{min-width:130px;flex:1}.roi-save{background:#0369a1!important;border-color:#38bdf8!important}.roi-help{font-size:12px;color:#91a4bb;margin:10px 0}.roi-help.error{color:#fda4af}.roi-list{display:flex;flex-wrap:wrap;gap:7px;list-style:none;padding:0;margin:0}.roi-list li{display:flex;align-items:center;gap:7px;background:#101f32;border:1px solid #28415f;padding:6px 8px;border-radius:8px;font-size:12px}.roi-list .swatch{width:8px;height:8px;border-radius:50%;background:#38bdf8}.roi-list li.exclude .swatch{background:#fb7185}.roi-list button{border:0;background:none;color:#fda4af;cursor:pointer;padding:0 2px}
.labeling-modal{position:fixed;inset:0;z-index:100;background:#02060be8;padding:24px;overflow:auto}.labeling-modal[hidden]{display:none}.labeling-dialog{width:min(1500px,100%);margin:auto;background:#0d1b2d;border:1px solid #385574;border-radius:18px;padding:16px;box-shadow:0 28px 90px #000}.labeling-dialog>header{display:flex;justify-content:space-between;align-items:center;margin-bottom:14px}.labeling-dialog header p{margin:0 0 4px;color:#22c55e;font-size:11px;font-weight:800;letter-spacing:.18em}.labeling-dialog button,.labeling-dialog select,.labeling-dialog textarea{border:1px solid #385574;background:#13263c;color:#dce9f7;padding:9px 11px;border-radius:9px}.labeling-dialog button{cursor:pointer}.labeling-layout{display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:16px}.labeling-stage{position:relative;display:grid;place-items:center;min-height:420px;background:#02060b;border:1px solid #28415f;border-radius:12px;overflow:hidden}.labeling-stage img{display:block;max-width:100%;max-height:76vh}.labeling-stage img[hidden]{display:none}.labeling-stage canvas{position:absolute;inset:0;width:100%;height:100%;cursor:crosshair;touch-action:none}.labeling-loading{color:#91a4bb;font-size:14px}.labeling-loading[hidden]{display:none}.labeling-loading.error{color:#fda4af}.labeling-sidebar{display:flex;flex-direction:column;gap:10px}.labeling-sidebar label{display:flex;flex-direction:column;gap:6px;font-size:12px;color:#9fb2c8}.labeling-buttons{display:grid;gap:7px}.labeling-class-panel{padding:10px;background:#101f32;border:1px solid #28415f;border-radius:10px}.labeling-class-panel textarea{width:100%;resize:vertical}.labeling-class-panel p,.labeling-help{font-size:12px;color:#91a4bb;margin:8px 0}.labeling-help.error{color:#fda4af}.labeling-help.success{color:#86efac}.labeling-box-list{margin:0;padding-left:24px;max-height:260px;overflow:auto}.labeling-box-list li{font-size:12px;margin:5px 0;color:#c9d8e8}.labeling-box-list button{float:right;border:0;padding:0 5px;color:#fda4af;background:none}.labeling-save{margin-top:auto;background:#047857!important;border-color:#34d399!important;font-weight:800}
.events-panel{margin-top:20px;background:#0d1b2dcc;border:1px solid #28415f;border-radius:18px;padding:16px}.events-panel>header{display:flex;justify-content:space-between;align-items:end;margin-bottom:13px}.events-panel p{margin:0 0 5px;color:#fb7185;font-size:11px;font-weight:800;letter-spacing:.18em}.events-panel h2{font-size:18px}.event-count{font-size:12px;color:#9fb2c8}.events-list{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px}.event-card{display:grid;grid-template-columns:112px 1fr;gap:12px;background:#101f32;border:1px solid #334b67;border-radius:11px;padding:9px;color:#dce9f7;text-decoration:none}.event-card img{width:112px;height:74px;object-fit:cover;border-radius:7px;background:#02060b}.event-card strong{display:block;color:#fb7185;font-size:13px;margin-bottom:5px}.event-card.critical{border-color:#ef4444}.event-card.warning{border-color:#f59e0b}.event-card dl{display:block;margin:0}.event-card dl div{display:flex;background:none;padding:0;margin:2px 0}.event-card dt{width:48px;margin:0}.event-card dd{font-size:11px}.events-empty{color:#7f94ad;font-size:13px;padding:18px;text-align:center}.events-list:not(:empty)+*{display:none}
.training-panel{margin-top:20px;background:#0d1b2dcc;border:1px solid #28415f;border-radius:18px;padding:16px}.training-panel>header{display:flex;justify-content:space-between;align-items:end}.training-panel header p{margin:0 0 5px;color:#a78bfa;font-size:11px;font-weight:800;letter-spacing:.18em}.training-state{font-size:12px;color:#c4b5fd}.training-summary{display:flex;flex-wrap:wrap;gap:8px;margin:14px 0}.training-summary span{background:#101f32;border:1px solid #28415f;border-radius:8px;padding:8px 10px;font-size:12px}.training-controls{display:grid;grid-template-columns:repeat(4,minmax(110px,1fr)) auto;gap:9px;align-items:end}.training-controls label{display:flex;flex-direction:column;gap:5px;color:#91a4bb;font-size:11px}.training-controls input,.training-controls select,.training-controls button{border:1px solid #385574;background:#13263c;color:#dce9f7;padding:9px;border-radius:9px}.training-controls button{cursor:pointer;background:#6d28d9;border-color:#a78bfa;font-weight:800}.training-controls button:disabled{opacity:.45;cursor:not-allowed}.training-help{font-size:12px;color:#91a4bb;margin:10px 0 0}.training-help.error{color:#fda4af}.training-help.success{color:#86efac}.training-log{max-height:260px;overflow:auto;white-space:pre-wrap;background:#02060b;border:1px solid #28415f;padding:10px;border-radius:9px;color:#b7c8db;font-size:11px}
@media(max-width:800px){body{padding:14px}dl{grid-template-columns:repeat(2,1fr)}.roi-tools>*{flex:1 1 42%}.event-card{grid-template-columns:92px 1fr}.event-card img{width:92px;height:64px}.labeling-modal{padding:8px}.labeling-layout{grid-template-columns:1fr}.labeling-stage{min-height:240px}.labeling-sidebar{min-height:360px}.training-controls{grid-template-columns:repeat(2,1fr)}.training-start{grid-column:1/-1}}
"""


APP_JS = """
const cards = [...document.querySelectorAll('.camera-card')];
const fmt = value => value ? new Date(value).toLocaleTimeString() : '-';
const eventsList = document.querySelector('.events-list');
const eventsEmpty = document.querySelector('.events-empty');
const eventCount = document.querySelector('.event-count');
async function updateEvents() {
  try {
    const response = await fetch('/api/v1/events', {cache:'no-store'});
    if (!response.ok) throw new Error(String(response.status));
    const events = (await response.json()).slice(0, 10);
    eventsList.replaceChildren(); eventCount.textContent = `${events.length}건`; eventsEmpty.hidden = events.length > 0;
    events.forEach(event => {
      const severity = event.metadata.severity || 'warning';
      const targetUrl = event.clip_url || event.image_url;
      const card = document.createElement(targetUrl ? 'a' : 'article');
      card.className = `event-card ${severity}`;
      if (targetUrl) { card.href = targetUrl; card.target = '_blank'; card.rel = 'noopener'; }
      const image = document.createElement('img'); image.alt = `${event.camera_id} 경보 증거`;
      if (event.image_url) image.src = event.image_url;
      const info = document.createElement('div'), title = document.createElement('strong');
      title.textContent = severity === 'critical' ? '위험 근접' : '접근 주의'; info.append(title);
      const details = document.createElement('dl');
      [['시각',new Date(event.occurred_at).toLocaleString()],['카메라',event.camera_id],['추적',event.track_id||'-']].forEach(([name,value])=>{const row=document.createElement('div'),dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=name;dd.textContent=value;row.append(dt,dd);details.append(row)});
      info.append(details); card.append(image,info); eventsList.append(card);
    });
  } catch (_) { eventCount.textContent = '조회 실패'; }
}
function sizeCameraPreview(card,width,height) {
  if(!Number.isInteger(width)||!Number.isInteger(height)||width<=0||height<=0)return;
  const wrap=card.querySelector('.video-wrap');
  const lowerResolution=width<1280||height<720;
  wrap.style.setProperty('--preview-width',lowerResolution?`${width}px`:'100%');
  wrap.style.setProperty('--preview-ratio',`${width} / ${height}`);
}
function renderRecording(card,recording) {
  const status=card.querySelector('.recording-status'),button=card.querySelector('.recording-toggle');
  const enabled=!!recording?.enabled;
  status.textContent=!recording?'녹화 사용 불가':({finalizing:'녹화 OFF · 파일 저장 중',recording:'● REC 녹화 중',waiting:'● 녹화 대기',off:'녹화 꺼짐',error:enabled?'녹화 오류':'파일 저장 오류'}[recording.state]||'녹화 상태 확인 중');
  status.dataset.state=recording?.state||'unavailable';
  status.title=recording?.last_error||'';
  button.setAttribute('aria-checked',String(enabled));
  button.textContent=enabled?'녹화 ON':'녹화 OFF';
  button.disabled=!recording||!!recording.finalizing;
  const fps=card.querySelector('.recording-fps'),save=card.querySelector('.recording-fps-save');
  fps.disabled=save.disabled=!recording||enabled||!!recording.finalizing;
  fps.title='?? OFF ? FPS? ????? (0.1~60)';
  if(recording && document.activeElement!==fps && !fps.dataset.dirty)fps.value=recording.nominal_fps;

}
cards.forEach(card=>{
  const button=card.querySelector('.recording-toggle');
  const fps=card.querySelector('.recording-fps'),save=card.querySelector('.recording-fps-save');
  fps.addEventListener('input',()=>{fps.dataset.dirty='true';});
  save.addEventListener('click',async()=>{
    if(card.recordingBusy||!fps.reportValidity())return;
    card.recordingBusy=true;save.disabled=true;button.disabled=true;fps.disabled=true;
    const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),10000);
    try {
      const response=await fetch(`/api/v1/cameras/${encodeURIComponent(card.dataset.cameraId)}/recording`,{
        method:'PUT',headers:{'Content-Type':'application/json'},signal:controller.signal,
        body:JSON.stringify({nominal_fps:Number(fps.value)})});
      const data=await response.json();
      if(!response.ok)throw new Error(data.error||String(response.status));
      delete fps.dataset.dirty;renderRecording(card,data.recording);
    } catch(error) {
      card.querySelector('.recording-status').textContent='FPS ?? ??';
      card.querySelector('.recording-status').title=error.message;
    } finally {clearTimeout(timer);card.recordingBusy=false;update(card);}
  });
  button.addEventListener('click',async()=>{
    if(card.recordingBusy)return;
    card.recordingBusy=true;button.disabled=true;
    card.querySelector('.recording-status').textContent='녹화 변경 중…';
    const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),10000);
    try {
      const response=await fetch(`/api/v1/cameras/${encodeURIComponent(card.dataset.cameraId)}/recording`,{
        signal:controller.signal,
        method:'PUT',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({enabled:button.getAttribute('aria-checked')!=='true'})});
      const data=await response.json();
      if(!response.ok)throw new Error(data.error||String(response.status));
      renderRecording(card,data.recording);
    } catch(error) {
      card.querySelector('.recording-status').textContent='녹화 변경 실패';
      card.querySelector('.recording-status').title=error.message;
      button.disabled=false;
    } finally {clearTimeout(timer);card.recordingBusy=false;}
  });
});
function setupSynchronizedPreview(card,image) {
  card.synchronizedPreview=true;
  let currentUrl=null;
  const refresh=async()=>{
    const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),5000);
    let nextUrl=null;
    try {
      const response=await fetch(`/api/v1/cameras/${encodeURIComponent(card.dataset.cameraId)}/preview`,{cache:'no-store',signal:controller.signal});
      if(!response.ok)throw new Error(String(response.status));
      const data=await response.json();
      const bytes=Uint8Array.from(atob(data.image_jpeg),c=>c.charCodeAt(0));
      nextUrl=URL.createObjectURL(new Blob([bytes],{type:'image/jpeg'}));
      // Remove the previous overlay before changing the image, then await this image.
      showDetections(card,[]);
      image.src=nextUrl;
      await image.decode();
      sizeCameraPreview(card,data.width,data.height);
      showDetections(card,data.detections||[]);
      card.dataset.previewSequence=String(data.frame_sequence);
      if(currentUrl)URL.revokeObjectURL(currentUrl);
      currentUrl=nextUrl;nextUrl=null;
    } catch(_) {showDetections(card,[]);}
    finally {
      clearTimeout(timer);
      if(nextUrl)URL.revokeObjectURL(nextUrl);
      setTimeout(refresh,200);
    }
  };
  refresh();
}
function showDetections(card,detected) {
  clearTimeout(card.detectionExpiry);
  const counts=detected.reduce((result,item)=>{result[item.class_name]=(result[item.class_name]||0)+1;return result},{});
  card.querySelector('.object-count').textContent=Object.entries(counts).map(([name,count])=>`${name} ${count}`).join(' / ')||'0';
  card.dispatchEvent(new CustomEvent('detections',{detail:detected}));
  if(detected.length)card.detectionExpiry=setTimeout(()=>showDetections(card,[]),1000);
}
async function update(card) {
  if(card.statusBusy||card.recordingBusy)return;
  card.statusBusy=true;
  const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),5000);
  const id = card.dataset.cameraId;
  try {
    const response = await fetch(`/api/v1/cameras/${encodeURIComponent(id)}/status`, {cache:'no-store',signal:controller.signal});
    if (!response.ok) throw new Error(String(response.status));
    const data = await response.json();
    if (!card.recordingBusy) renderRecording(card,data.recording);
    sizeCameraPreview(card,data.width,data.height);
    const online = data.state === 'streaming';
    card.classList.toggle('online', online); card.classList.toggle('offline', !online);
    card.querySelector('.status-text').textContent = online ? '실시간 연결됨' : `상태: ${data.state}`;
    card.querySelector('.resolution').textContent = data.width ? `${data.width} × ${data.height}` : '-';
    card.querySelector('.frames').textContent = data.received_frames.toLocaleString();
    card.querySelector('.drops').textContent = data.dropped_frames.toLocaleString();
    card.querySelector('.reconnects').textContent = data.reconnects.toLocaleString();
    card.querySelector('.connection-route').textContent = data.connection?.selected_url ? `${data.connection.transport}: ${data.connection.selected_url}` : '기본 입력';
    card.querySelector('.last-frame').textContent = fmt(data.last_frame_at);
    const detected = data.display_detections || [];
    if(!card.synchronizedPreview)showDetections(card,detected);
    card.querySelector('.inference-time').textContent = data.inference_ms == null ? '-' : `${data.inference_ms.toFixed(1)} ms`;
    let summary=card.querySelector('.judgment-summary');
    if (!summary) { summary=document.createElement('p'); summary.className='judgment-summary'; card.appendChild(summary); }
    if (data.judgment) {
      const ppe=(data.judgment.ppe||[]).map(p=>`${p.track_id}: ${Object.entries(p.states).map(([k,v])=>`${k}=${v}`).join(', ')}`).join(' / ');
      const poses=(data.judgment.postures||[]).map(p=>`${p.track_id}: ${p.posture}`).join(' / ');
      summary.textContent=`검증 전 영상 판단 · PPE ${ppe||'-'} · 자세 ${poses||'-'}`;
      if (data.storage_error) summary.textContent+=' · 저장 실패';
    } else summary.textContent='';
    if (data.recording) summary.textContent+=` · 녹화 ${data.recording.accepted_frames} 입력 / ${data.recording.stored_input_frames} 저장 / ${data.recording.queue_dropped} 누락`;
  } catch (_) {
    showDetections(card,[]);
    if (!card.recordingBusy) { card.querySelector('.recording-status').textContent='녹화 상태 확인 실패'; card.querySelector('.recording-toggle').disabled=true; }
    card.classList.remove('online'); card.classList.add('offline');
    card.querySelector('.status-text').textContent = '상태 조회 실패';
  } finally {clearTimeout(timer);card.statusBusy=false;}
}
function setupRoi(card) {
  const id = card.dataset.cameraId, wrap = card.querySelector('.video-wrap');
  const image = wrap.querySelector('img'), canvas = wrap.querySelector('.roi-canvas'), ctx = canvas.getContext('2d');
  const panel = card.querySelector('.roi-panel'), help = card.querySelector('.roi-help');
  let rois = [], current = [], detections = [], drawing = false;
  const imageRect = () => {
    const cw = canvas.width, ch = canvas.height, nw = image.naturalWidth || cw, nh = image.naturalHeight || ch;
    const scale = Math.min(cw / nw, ch / nh), w = nw * scale, h = nh * scale;
    return {x:(cw-w)/2, y:(ch-h)/2, w, h};
  };
  const resize = () => { canvas.width = wrap.clientWidth; canvas.height = wrap.clientHeight; draw(); };
  const polygon = (points, excluded, active=false) => {
    if (!points.length) return; const r=imageRect();
    ctx.beginPath(); points.forEach((p,i)=>{const x=r.x+p[0]*r.w,y=r.y+p[1]*r.h;i?ctx.lineTo(x,y):ctx.moveTo(x,y)});
    if (!active) ctx.closePath(); ctx.fillStyle=excluded?'#fb718533':'#38bdf833'; ctx.strokeStyle=excluded?'#fb7185':'#38bdf8';
    ctx.lineWidth=2; if(!active)ctx.fill(); ctx.stroke();
    points.forEach(p=>{ctx.beginPath();ctx.arc(r.x+p[0]*r.w,r.y+p[1]*r.h,4,0,Math.PI*2);ctx.fillStyle=excluded?'#fb7185':'#38bdf8';ctx.fill()});
  };
  const drawDetections = () => {const r=imageRect(),colors={forklift:'#f97316',person:'#22c55e',car:'#38bdf8',truck:'#a78bfa',bus:'#facc15',motorcycle:'#2dd4bf',bicycle:'#e879f9',forklift_person_risk:'#ef4444'};ctx.font='bold 13px Segoe UI';detections.forEach(item=>{const b=item.box,x=r.x+b.x1*r.w,y=r.y+b.y1*r.h,w=(b.x2-b.x1)*r.w,h=(b.y2-b.y1)*r.h,color=colors[item.class_name]||'#eab308';ctx.strokeStyle=color;ctx.lineWidth=item.class_name==='forklift_person_risk'?5:3;ctx.strokeRect(x,y,w,h);const id=item.track_id?` #${item.track_id.split('-').pop()}`:'';const text=`${item.class_name.toUpperCase()}${id} ${(item.confidence*100).toFixed(2)}%`;const tw=ctx.measureText(text).width+10;ctx.fillStyle=color;ctx.fillRect(x,Math.max(0,y-22),tw,22);ctx.fillStyle='#fff';ctx.fillText(text,x+5,Math.max(15,y-6))})};
  const draw = () => { ctx.clearRect(0,0,canvas.width,canvas.height); drawDetections(); rois.forEach(r=>polygon(r.points,r.excluded)); polygon(current,card.querySelector('.roi-type').value==='exclude',true); };
  const renderList = () => {
    const list=card.querySelector('.roi-list'); list.replaceChildren();
    rois.forEach((roi,index)=>{const li=document.createElement('li');li.className=roi.excluded?'exclude':'';
      const dot=document.createElement('span');dot.className='swatch';const label=document.createElement('span');label.textContent=`${roi.name} (${roi.points.length}점)`;
      const remove=document.createElement('button');remove.type='button';remove.textContent='삭제';remove.addEventListener('click',()=>{rois.splice(index,1);renderList();draw()});
      li.append(dot,label,remove);list.append(li)});
  };
  const finish = () => {
    if(current.length<3)return; const name=card.querySelector('.roi-name').value.trim()||'감시영역';
    rois.push({roi_id:crypto.randomUUID?crypto.randomUUID():`roi-${Date.now()}`,name,excluded:card.querySelector('.roi-type').value==='exclude',points:current});
    current=[];drawing=false;renderList();draw();help.textContent='다각형이 추가되었습니다. 저장 버튼을 누르세요.';
  };
  canvas.addEventListener('click',event=>{if(!drawing)return;const box=canvas.getBoundingClientRect(),r=imageRect();const x=event.clientX-box.left,y=event.clientY-box.top;
    const point=[(x-r.x)/r.w,(y-r.y)/r.h];if(point[0]<0||point[0]>1||point[1]<0||point[1]>1)return;
    if(current.length>=3){const fx=r.x+current[0][0]*r.w,fy=r.y+current[0][1]*r.h;if(Math.hypot(x-fx,y-fy)<14){finish();return}}
    current.push(point);draw()});
  canvas.addEventListener('dblclick',event=>{event.preventDefault();finish()});
  card.querySelector('.roi-toggle').addEventListener('click',()=>{const opening=panel.hidden;panel.hidden=!opening;card.classList.toggle('roi-editing',opening);draw()});
  card.querySelector('.roi-add').addEventListener('click',()=>{current=[];drawing=true;help.classList.remove('error');help.textContent='영상에서 점을 클릭하세요. 첫 점 재클릭 또는 더블클릭으로 완료합니다.';draw()});
  card.querySelector('.roi-undo').addEventListener('click',()=>{current.pop();draw()});
  card.querySelector('.roi-clear').addEventListener('click',()=>{if(confirm('모든 ROI를 삭제할까요?')){rois=[];current=[];renderList();draw()}});
  card.querySelector('.roi-save').addEventListener('click',async()=>{if(current.length>=3)finish();try{const response=await fetch(`/api/v1/cameras/${encodeURIComponent(id)}/rois`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({schema_version:1,rois})});const data=await response.json();if(!response.ok)throw new Error(data.error||String(response.status));rois=data.rois;renderList();draw();help.classList.remove('error');help.textContent=`${rois.length}개 ROI가 저장되었습니다.`}catch(error){help.classList.add('error');help.textContent=`저장 실패: ${error.message}`}});
  fetch(`/api/v1/cameras/${encodeURIComponent(id)}/rois`,{cache:'no-store'}).then(r=>r.json()).then(data=>{rois=data.rois||[];renderList();draw()}).catch(()=>{help.classList.add('error');help.textContent='ROI 설정을 불러오지 못했습니다.'});
  card.addEventListener('detections',event=>{detections=event.detail;draw()});
  new ResizeObserver(resize).observe(wrap); image.addEventListener('load',resize); resize();
}
function setupLabeling() {
  const modal=document.querySelector('.labeling-modal'),stage=modal.querySelector('.labeling-stage');
  const image=stage.querySelector('img'),canvas=stage.querySelector('canvas'),ctx=canvas.getContext('2d'),loading=stage.querySelector('.labeling-loading');
  const classSelect=modal.querySelector('.labeling-class'),classPanel=modal.querySelector('.labeling-class-panel');
  const classText=classPanel.querySelector('textarea'),help=modal.querySelector('.labeling-help');
  const boxList=modal.querySelector('.labeling-box-list');
  let capture=null,boxes=[],drag=null,dirty=false;
  const setHelp=(text,kind='')=>{help.textContent=text;help.className=`labeling-help ${kind}`.trim()};
  const imageRect=()=>{const outer=stage.getBoundingClientRect(),inner=image.getBoundingClientRect();return{x:inner.left-outer.left,y:inner.top-outer.top,w:inner.width,h:inner.height}};
  const color=name=>name==='person'?'#22c55e':name==='forklift'?'#f97316':'#38bdf8';
  const drawBox=(box,active=false)=>{const r=imageRect(),x=r.x+box.x1*r.w,y=r.y+box.y1*r.h,w=(box.x2-box.x1)*r.w,h=(box.y2-box.y1)*r.h,c=color(box.class_name);ctx.strokeStyle=c;ctx.lineWidth=active?2:3;ctx.setLineDash(active?[7,4]:[]);ctx.strokeRect(x,y,w,h);ctx.setLineDash([]);ctx.font='bold 13px Segoe UI';const tw=ctx.measureText(box.class_name).width+10;ctx.fillStyle=c;ctx.fillRect(x,Math.max(0,y-21),tw,21);ctx.fillStyle='#fff';ctx.fillText(box.class_name,x+5,Math.max(15,y-6))};
  const draw=()=>{ctx.clearRect(0,0,canvas.width,canvas.height);boxes.forEach(box=>drawBox(box));if(drag)drawBox({...drag.box,class_name:classSelect.value},true)};
  const resize=()=>{canvas.width=stage.clientWidth;canvas.height=stage.clientHeight;draw()};
  const renderBoxes=()=>{boxList.replaceChildren();boxes.forEach((box,index)=>{const li=document.createElement('li');li.textContent=`${index+1}. ${box.class_name} · ${(box.x1*100).toFixed(1)}, ${(box.y1*100).toFixed(1)} → ${(box.x2*100).toFixed(1)}, ${(box.y2*100).toFixed(1)}`;const remove=document.createElement('button');remove.type='button';remove.textContent='삭제';remove.addEventListener('click',()=>{boxes.splice(index,1);dirty=true;renderBoxes();draw()});li.append(remove);boxList.append(li)})};
  const setClasses=classes=>{const previous=classSelect.value;classSelect.replaceChildren();classes.forEach(name=>{const option=document.createElement('option');option.value=name;option.textContent=name;classSelect.append(option)});if(classes.includes(previous))classSelect.value=previous;classText.value=classes.join('\\n')};
  const loadClasses=async()=>{const response=await fetch('/api/v1/labeling/classes',{cache:'no-store'});const data=await response.json();if(!response.ok)throw new Error(data.error||String(response.status));setClasses(data.classes);return data.classes};
  const point=event=>{const bounds=canvas.getBoundingClientRect(),r=imageRect();const x=(event.clientX-bounds.left)*canvas.width/bounds.width,y=(event.clientY-bounds.top)*canvas.height/bounds.height;if(!r.w||!r.h)return{x:0,y:0,inside:false};return{x:Math.max(0,Math.min(1,(x-r.x)/r.w)),y:Math.max(0,Math.min(1,(y-r.y)/r.h)),inside:x>=r.x&&x<=r.x+r.w&&y>=r.y&&y<=r.y+r.h}};
  canvas.addEventListener('pointerdown',event=>{if(!capture||!classSelect.value)return;const p=point(event);if(!p.inside)return;canvas.setPointerCapture(event.pointerId);drag={pointerId:event.pointerId,start:p,box:{x1:p.x,y1:p.y,x2:p.x,y2:p.y}};draw()});
  canvas.addEventListener('pointermove',event=>{if(!drag||drag.pointerId!==event.pointerId)return;const p=point(event);drag.box={x1:Math.min(drag.start.x,p.x),y1:Math.min(drag.start.y,p.y),x2:Math.max(drag.start.x,p.x),y2:Math.max(drag.start.y,p.y)};draw()});
  const finishDrag=event=>{if(!drag||drag.pointerId!==event.pointerId)return;const box=drag.box;drag=null;if(box.x2-box.x1>=.002&&box.y2-box.y1>=.002){boxes.push({...box,class_name:classSelect.value});dirty=true;renderBoxes();setHelp(`${boxes.length}개 박스가 작성되었습니다. 저장 버튼을 누르세요.`)}draw()};
  canvas.addEventListener('pointerup',finishDrag);canvas.addEventListener('pointercancel',()=>{drag=null;draw()});
  const open=async card=>{modal.hidden=false;document.body.style.overflow='hidden';capture=null;boxes=[];dirty=false;renderBoxes();image.hidden=true;image.removeAttribute('src');loading.hidden=false;loading.classList.remove('error');loading.textContent='스크린샷을 저장하는 중입니다.';modal.querySelector('.labeling-camera').textContent=card.querySelector('h2').textContent;setHelp('현재 프레임을 스크린샷으로 저장하는 중입니다.');try{const id=card.dataset.cameraId,response=await fetch(`/api/v1/cameras/${encodeURIComponent(id)}/labeling/captures`,{method:'POST'});const data=await response.json();if(!response.ok)throw new Error(data.error||String(response.status));capture=data;if(Array.isArray(data.class_names)&&data.class_names.length)setClasses(data.class_names);else await loadClasses();image.onload=()=>{image.hidden=false;loading.hidden=true;resize();setHelp('클래스를 선택하고 객체의 왼쪽 위에서 오른쪽 아래로 드래그하세요.')};image.onerror=()=>{image.hidden=true;loading.hidden=false;loading.classList.add('error');loading.textContent='저장된 스크린샷을 불러오지 못했습니다.';setHelp('스크린샷 이미지 로드에 실패했습니다. 다시 시도하세요.','error')};image.src=`${data.image_url}?v=${encodeURIComponent(data.capture_id)}`}catch(error){loading.hidden=false;loading.classList.add('error');loading.textContent='스크린샷 저장에 실패했습니다.';setHelp(`스크린샷 저장 실패: ${error.message}`,'error')}};
  document.querySelectorAll('.labeling-open').forEach(button=>button.addEventListener('click',()=>open(button.closest('.camera-card'))));
  modal.querySelector('.labeling-close').addEventListener('click',()=>{if(dirty&&!confirm('저장하지 않은 박스가 있습니다. 닫을까요?'))return;modal.hidden=true;document.body.style.overflow='';capture=null;image.onload=null;image.onerror=null;image.hidden=true;image.removeAttribute('src');loading.hidden=false;loading.classList.remove('error')});
  modal.querySelector('.labeling-undo').addEventListener('click',()=>{if(boxes.length){boxes.pop();dirty=true;renderBoxes();draw()}});
  modal.querySelector('.labeling-clear').addEventListener('click',()=>{if(boxes.length&&confirm('작성한 박스를 모두 삭제할까요?')){boxes=[];dirty=true;renderBoxes();draw()}});
  modal.querySelector('.labeling-class-edit').addEventListener('click',()=>{classPanel.hidden=!classPanel.hidden});
  modal.querySelector('.labeling-class-save').addEventListener('click',async()=>{const classes=classText.value.split(/\\r?\\n/).map(value=>value.trim()).filter(Boolean);const used=[...new Set(boxes.map(box=>box.class_name))];const missing=used.filter(name=>!classes.includes(name));if(missing.length){setHelp(`현재 박스에서 사용 중인 클래스는 삭제할 수 없습니다: ${missing.join(', ')}`,'error');return}try{const response=await fetch('/api/v1/labeling/classes',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({schema_version:1,classes})});const data=await response.json();if(!response.ok)throw new Error(data.error||String(response.status));await loadClasses();classPanel.hidden=true;setHelp(`${data.classes.length}개 클래스가 저장되었습니다.`,'success')}catch(error){setHelp(`클래스 저장 실패: ${error.message}`,'error')}});
  modal.querySelector('.labeling-save').addEventListener('click',async()=>{if(!capture){setHelp('저장할 스크린샷이 없습니다.','error');return}try{const response=await fetch(`/api/v1/labeling/captures/${encodeURIComponent(capture.capture_id)}/annotations`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({schema_version:1,boxes})});const data=await response.json();if(!response.ok)throw new Error(data.error||String(response.status));capture=data;dirty=false;setHelp(`${boxes.length}개 박스와 YOLO 라벨을 저장했습니다.`,'success');window.dispatchEvent(new Event('labeling-saved'))}catch(error){setHelp(`라벨 저장 실패: ${error.message}`,'error')}});
  new ResizeObserver(resize).observe(stage);window.addEventListener('resize',resize);
}
setupLabeling();
function setupTraining() {
  const panel=document.querySelector('.training-panel'),state=panel.querySelector('.training-state');
  const images=panel.querySelector('.training-images'),classes=panel.querySelector('.training-classes'),weight=panel.querySelector('.training-weight');
  const start=panel.querySelector('.training-start'),help=panel.querySelector('.training-help'),log=panel.querySelector('.training-log');
  let latest=null,busy=false;
  const setHelp=(text,kind='')=>{help.textContent=text;help.className=`training-help ${kind}`.trim()};
  const update=async()=>{try{const response=await fetch('/api/v1/training/status',{cache:'no-store'}),data=await response.json();if(!response.ok)throw new Error(data.error||String(response.status));latest=data.latest_job;images.textContent=`라벨 이미지 ${data.labeled_images} / 최소 ${data.minimum_labeled_images}`;classes.textContent=`Class ${data.classes.map((name,index)=>`${index}:${name}`).join(', ')}`;weight.textContent=`기준 Weight ${data.checkpoint}`;const running=latest&&['starting','running'].includes(latest.status);const ready=data.labeled_images>=data.minimum_labeled_images&&data.checkpoint_available&&data.training_runtime_available&&data.class_order_compatible&&!running;start.disabled=!ready||busy;state.textContent=running?'학습 실행 중':latest?`최근 작업: ${latest.status}`:'대기';if(!data.class_order_compatible)setHelp('기존 Weight를 사용하려면 0=forklift, 1=person 순서를 유지해야 합니다.','error');else if(!data.checkpoint_available)setHelp('기준 best.pt를 찾지 못했습니다.','error');else if(!data.training_runtime_available)setHelp('학습용 Python 환경을 찾지 못했습니다.','error');else if(data.labeled_images<data.minimum_labeled_images)setHelp(`저장 완료 라벨이 ${data.minimum_labeled_images-data.labeled_images}개 더 필요합니다.`);else if(latest?.status==='completed')setHelp(`학습 완료: training/incremental/jobs/${latest.job_id}/${latest.candidate_onnx}`,'success');else if(latest?.status==='failed')setHelp(`학습 실패(exit ${latest.exit_code}). 로그를 확인하세요.`,'error');else if(!running)setHelp('학습 중 CPU/GPU 부하가 증가합니다. 결과는 후보 모델로만 저장됩니다.');if(latest){const logResponse=await fetch(`/api/v1/training/jobs/${encodeURIComponent(latest.job_id)}/log`,{cache:'no-store'});if(logResponse.ok){const value=await logResponse.text();log.textContent=value;log.hidden=!value;if(value)log.scrollTop=log.scrollHeight}}}catch(error){state.textContent='조회 실패';start.disabled=true;setHelp(`학습 상태 조회 실패: ${error.message}`,'error')}};
  start.addEventListener('click',async()=>{if(!confirm('추가 학습을 시작하면 시스템 부하가 증가합니다. 현재 운영 모델은 자동 교체되지 않습니다. 계속할까요?'))return;busy=true;start.disabled=true;setHelp('학습 데이터 Snapshot을 준비하고 있습니다.');try{const body={epochs:Number(panel.querySelector('.training-epochs').value),batch:Number(panel.querySelector('.training-batch').value),imgsz:Number(panel.querySelector('.training-imgsz').value),device:panel.querySelector('.training-device').value};const response=await fetch('/api/v1/training/jobs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const data=await response.json();if(!response.ok)throw new Error(data.error||String(response.status));latest=data;setHelp(`추가 학습 작업 ${data.job_id}을 시작했습니다.`,'success')}catch(error){setHelp(`학습 시작 실패: ${error.message}`,'error')}finally{busy=false;await update()}});
  window.addEventListener('labeling-saved',update);update();setInterval(update,2000);
}
setupTraining();
cards.forEach(card => {
  card.querySelector('.fullscreen').addEventListener('click', () => card.querySelector('.camera-preview').requestFullscreen());
  const image=card.querySelector('.video-wrap img');
  const sizePreview=()=>sizeCameraPreview(card,image.naturalWidth,image.naturalHeight);
  image.addEventListener('load',sizePreview);
  if(image.complete)sizePreview();
  setupSynchronizedPreview(card,image);
  setupRoi(card);
  update(card);
});
setInterval(() => {if(document.querySelector('.labeling-modal').hidden)cards.forEach(update)}, 250);
updateEvents();
setInterval(updateEvents, 2000);
"""


class ManagementServer:
    def __init__(self, application: WebApplication, host: str = "127.0.0.1", port: int = 8080):
        if host not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("non-loopback bind requires authentication and HTTPS")
        self._server = ThreadingHTTPServer((host, port), application.handler_type())
        self._application = application
        self._server.daemon_threads = True
        self._thread: threading.Thread | None = None

    @property
    def address(self) -> tuple[str, int]:
        host, port = self._server.server_address[:2]
        return str(host), int(port)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._application.connection_diagnostics.close()
        self._server.shutdown()
        self._server.server_close()
        if self._thread:
            self._thread.join(timeout=3)


STYLES_CSS += DISCOVERY_CSS
APP_JS += DISCOVERY_JS
APP_JS += CONNECTION_JS
STYLES_CSS += CAMERA_CONTROLS_CSS
APP_JS += CAMERA_CONTROLS_JS

STYLES_CSS += """
.camera-preview{position:relative;min-width:0}
.camera-preview:fullscreen{display:grid;place-items:center;background:#02060b;width:100%;height:100%}
.camera-preview:fullscreen .video-wrap{width:100%;height:100%;aspect-ratio:auto}
.recording-controls{position:absolute;top:10px;right:10px;z-index:3;display:flex;flex-wrap:wrap;justify-content:flex-end;align-items:center;gap:8px;box-sizing:border-box;max-width:calc(100% - 20px);padding:7px 9px;border-radius:10px;background:#07111ee6;color:#e2e8f0;font-size:13px}
.recording-status[data-state="recording"]{color:#fb7185;font-weight:700}
.recording-status[data-state="waiting"],.recording-status[data-state="finalizing"]{color:#fbbf24}
.recording-status[data-state="error"]{color:#fb7185}
.recording-status{min-width:0;overflow-wrap:anywhere}
.recording-toggle{flex-shrink:0;cursor:pointer;border:1px solid #64748b;border-radius:16px;padding:6px 10px;background:#334155;color:white;white-space:nowrap}
.recording-toggle[aria-checked="true"]{background:#be123c;border-color:#fb7185}
.recording-toggle:disabled{opacity:.6;cursor:wait}
.recording-toggle:focus-visible{outline:2px solid #38bdf8;outline-offset:2px}
"""

STYLES_CSS += """
.recording-fps{width:65px;padding:5px;border:1px solid #64748b;border-radius:6px;background:#13263c;color:white}
.recording-fps-save{padding:6px;border:1px solid #64748b;border-radius:6px;background:#334155;color:white;cursor:pointer}
"""
