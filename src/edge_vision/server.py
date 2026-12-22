from __future__ import annotations

import argparse
import os
from collections.abc import Sequence
from pathlib import Path

from .domain import CameraConfig
from .object_detection import YoloObjectDetector
from .tiled_detection import TiledYoloObjectDetector
from .events import RuleDefinition, RuleEngine, SqliteEventStore
from .evidence import EventEvidenceStore
from .clips import EventClipRecorder
from .risk import ForkliftPersonRiskEvaluator
from .stream import StreamSupervisor, default_source_factory
from .web import ManagementServer, WebApplication
from .roi_config import JsonRoiStore
from .person_detection import DetectionResultStore, PersonDetectionWorker
from .labeling import LabelingStore
from .incremental_training import IncrementalTrainingManager


DEFAULT_CAMERA_URL = "http://hanjin.dvrhost.net:84/live/video1.mjpg"
DEFAULT_CAMERA_ID = "camera1"
DEFAULT_CAMERA_NAME = "현장 카메라 1"
DEFAULT_WEB_PORT = 8080
DEFAULT_AI_FPS = 5.0
DEFAULT_OBJECT_MODEL = "person_forklift_combined.onnx"
DEFAULT_OBJECT_CLASSES = "forklift,person"
DEFAULT_OBJECT_INPUT_SIZE = 320


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="AI Edge Vision local Web MVP")
    parser.add_argument("--config",type=Path,help="Existing schema-v1 camera/video configuration")
    parser.add_argument(
        "--camera-url",
        "--camera_url",
        dest="camera_url",
        help=(
            "camera stream URL; defaults to the built-in test camera URL "
            "(warning: credentials may remain in shell history)"
        ),
    )
    parser.add_argument(
        "--camera-url-env",
        default="EDGE_CAMERA1_URL",
        help="environment variable containing the camera URL",
    )
    parser.add_argument("--camera-id", default=DEFAULT_CAMERA_ID)
    parser.add_argument("--camera-name", default=DEFAULT_CAMERA_NAME)
    parser.add_argument("--port", type=int, default=DEFAULT_WEB_PORT)
    parser.add_argument(
        "--object-confidence",
        "--person-confidence",
        dest="object_confidence",
        type=float,
        default=0.25,
        help="minimum confidence for forklift/person/truck detections",
    )
    parser.add_argument(
        "--object-input-size",
        type=int,
        choices=(320, 416, 512, 640),
        default=DEFAULT_OBJECT_INPUT_SIZE,
        help="object model input size; smaller is faster but may miss small objects",
    )
    parser.add_argument(
        "--object-model",
        type=Path,
        help=f"ONNX object model path; defaults to models/{DEFAULT_OBJECT_MODEL}",
    )
    parser.add_argument(
        "--object-classes",
        default=DEFAULT_OBJECT_CLASSES,
        help="comma-separated class names in model output order",
    )
    parser.add_argument(
        "--object-tile-grid",
        choices=("none", "2x2"),
        default="none",
        help="optional overlapping tiled inference for small distant objects",
    )
    parser.add_argument(
        "--object-tile-overlap",
        type=float,
        default=0.20,
        help="tile overlap ratio in [0, 1)",
    )
    parser.add_argument("--ai-fps", type=float, default=DEFAULT_AI_FPS)
    group = parser.add_argument_group("Shared inference (config-based video judgment)")
    group.add_argument("--inference-slots", type=int, choices=range(1, 5),
                       help="maximum simultaneous models (default 2, or 1 below four CPUs)")
    group.add_argument("--inference-threads", type=int,
                       help="ONNX threads per model (auto, up to 4 by default)")
    group.add_argument("--vehicle-max-fps", type=float, help="optional per-camera vehicle inference cap")
    group.add_argument("--ppe-max-fps", type=float, help="optional per-camera PPE inference cap")
    parser.add_argument("--ai-frame-width", type=int, default=1280)
    parser.add_argument("--ai-frame-height", type=int, default=720)
    parser.add_argument("--risk-warning-gap", type=float, default=0.08)
    parser.add_argument("--risk-critical-gap", type=float, default=0.03)
    parser.add_argument("--risk-persistence-seconds", type=float, default=1.0)
    parser.add_argument("--risk-realarm-seconds", type=float, default=60.0)
    parser.add_argument("--event-clip-pre-seconds", type=float, default=5.0)
    parser.add_argument("--event-clip-post-seconds", type=float, default=10.0)
    parser.add_argument(
        "--disable-object-detection",
        "--disable-person-detection",
        dest="disable_object_detection",
        action="store_true",
    )
    return parser


def resolve_stream_url(args: argparse.Namespace) -> str:
    return args.camera_url or os.environ.get(args.camera_url_env) or DEFAULT_CAMERA_URL


def parse_object_classes(value: str) -> tuple[str, ...]:
    classes = tuple(item.strip() for item in value.split(",") if item.strip())
    if not classes:
        raise ValueError("--object-classes must contain at least one class")
    if len(set(classes)) != len(classes):
        raise ValueError("--object-classes cannot contain duplicates")
    return classes


def main(argv: Sequence[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    from .config import JsonConfigStore
    project_root = Path(__file__).resolve().parents[2]
    config_store = JsonConfigStore(args.config or project_root / "config" / "cameras.json")
    if config_store.video_judgment_enabled():
        from .application_runtime import VideoApplicationRuntime
        fallback = CameraConfig(
            args.camera_id,args.camera_name,resolve_stream_url(args),ai_fps=args.ai_fps,
            ai_width=args.ai_frame_width,ai_height=args.ai_frame_height,
        )
        configured = config_store.load_cameras()
        explicit_url = args.camera_url is not None or bool(args.camera_url_env and os.environ.get(args.camera_url_env))
        cameras = [fallback] if explicit_url or not configured else configured
        for configured_camera in cameras:configured_camera.validate()
        existing_camera = CameraConfig(DEFAULT_CAMERA_ID,DEFAULT_CAMERA_NAME,DEFAULT_CAMERA_URL)
        runtime = VideoApplicationRuntime(config_store,project_root,cameras,existing_camera=existing_camera,args=args)
        server = None
        try:
            server = ManagementServer(runtime.application,port=args.port)
            runtime.start();server.start()
            host,port=server.address
            print(f"AI Edge Vision Web: http://{host}:{port}")
            while True:input()
        except (KeyboardInterrupt,EOFError):pass
        finally:
            if server is not None:server.stop()
            runtime.close()
        return
    stream_url = resolve_stream_url(args)

    camera = CameraConfig(
        args.camera_id, args.camera_name, stream_url, ai_fps=args.ai_fps,
        ai_width=args.ai_frame_width, ai_height=args.ai_frame_height,
    )
    camera.validate()
    supervisor = StreamSupervisor(default_source_factory)
    supervisor.apply([camera])
    project_root = Path(__file__).resolve().parents[2]
    roi_store = JsonRoiStore(project_root / "config" / "roi.json")
    detection_results = DetectionResultStore()
    event_store = SqliteEventStore(project_root / "data" / "events.db")
    evidence_store = EventEvidenceStore(project_root / "data" / "event_evidence")
    clip_recorder = EventClipRecorder(
        project_root / "data" / "event_clips",
        fps=args.ai_fps,
        pre_seconds=args.event_clip_pre_seconds,
        post_seconds=args.event_clip_post_seconds,
    )
    detection_worker = None
    if not args.disable_object_detection:
        model_path = args.object_model or project_root / "models" / DEFAULT_OBJECT_MODEL
        base_detector = YoloObjectDetector(
            model_path,
            class_names=parse_object_classes(args.object_classes),
            confidence=args.object_confidence,
            input_size=args.object_input_size,
        )
        detector = (
            TiledYoloObjectDetector(
                base_detector,
                rows=2,
                columns=2,
                overlap=args.object_tile_overlap,
            )
            if args.object_tile_grid == "2x2"
            else base_detector
        )
        vehicle_settings=config_store.load_vehicle_detection()
        if vehicle_settings.enabled:
            from .vehicle_detection import YoloXVehicleDetector,VehicleAugmentedDetector
            detector=VehicleAugmentedDetector(detector,YoloXVehicleDetector(project_root/vehicle_settings.model_path,confidence=vehicle_settings.confidence))
        detection_worker = PersonDetectionWorker(
            camera.id,
            supervisor.broker(camera.id),
            detector,
            detection_results,
            roi_store,
            ai_fps=args.ai_fps,
            risk_evaluator=ForkliftPersonRiskEvaluator(
                warning_gap=args.risk_warning_gap,
                critical_gap=args.risk_critical_gap,
            ),
            rule_engine=RuleEngine(),
            risk_rule=RuleDefinition(
                "forklift-person-proximity",
                "forklift_person_risk",
                min_confidence=args.object_confidence,
                persistence_seconds=args.risk_persistence_seconds,
                re_alarm_interval_seconds=args.risk_realarm_seconds,
            ),
            event_store=event_store,
            evidence_store=evidence_store,
            clip_recorder=clip_recorder,
            ai_frame_width=args.ai_frame_width,
            ai_frame_height=args.ai_frame_height,
        )
        detection_worker.start()
    labeling_store = LabelingStore(project_root / "data" / "labeling")
    server = ManagementServer(
        WebApplication(
            [camera], supervisor, roi_store, detection_results,
            event_store=event_store, evidence_store=evidence_store,
            clip_recorder=clip_recorder,
            labeling_store=labeling_store,
            training_manager=IncrementalTrainingManager(project_root, labeling_store),
            config_store=config_store,
        ),
        port=args.port,
    )
    server.start()
    host, port = server.address
    print(f"AI Edge Vision Web MVP: http://{host}:{port}")
    try:
        while True:
            input()
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        server.stop()
        if detection_worker:
            detection_worker.stop()
        supervisor.stop_all()


if __name__ == "__main__":
    main()
