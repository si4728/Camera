from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from edge_vision.domain import CameraConfig  # noqa: E402
from edge_vision.field_capture import capture_field_dataset  # noqa: E402
from edge_vision.object_detection import YoloObjectDetector  # noqa: E402
from edge_vision.server import DEFAULT_CAMERA_URL  # noqa: E402
from edge_vision.stream import default_source_factory  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Capture Camera 1 frames for reviewed field evaluation")
    parser.add_argument("--camera-url", "--camera_url")
    parser.add_argument("--camera-url-env", default="EDGE_CAMERA1_URL")
    parser.add_argument("--camera-id", default="camera1")
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument(
        "--model",
        type=Path,
        default=PROJECT_ROOT / "models" / "person_forklift_combined.onnx",
    )
    parser.add_argument("--input-size", type=int, default=320)
    parser.add_argument("--confidence", type=float, default=0.25)
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT / "datasets" / "camera1_field",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    stream_url = args.camera_url or os.environ.get(args.camera_url_env) or DEFAULT_CAMERA_URL
    camera = CameraConfig(args.camera_id, "Field evaluation camera", stream_url)
    camera.validate()
    classes = ("forklift", "person")
    detector = YoloObjectDetector(
        args.model,
        class_names=classes,
        confidence=args.confidence,
        input_size=args.input_size,
    )
    manifest = capture_field_dataset(
        default_source_factory(camera),
        detector,
        args.output,
        args.count,
        args.interval,
        classes,
        progress=lambda current, total: print(f"captured {current}/{total}"),
    )
    print(f"field dataset: {args.output.resolve()}")
    print(f"review required: {manifest['review_status_file']}")


if __name__ == "__main__":
    main()
