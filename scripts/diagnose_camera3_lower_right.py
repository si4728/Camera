"""Bounded Camera 3 lower-right person diagnostic; never prints stream credentials."""
from __future__ import annotations

import json
import sys
import time
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import cv2
import numpy as np


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from edge_vision.application_runtime import existing_auth_for_same_origin  # noqa: E402
from edge_vision.config import JsonConfigStore  # noqa: E402
from edge_vision.domain import CameraConfig  # noqa: E402
from edge_vision.field_capture import frame_for_ai  # noqa: E402
from edge_vision.inference import PolygonRoi, filter_by_rois  # noqa: E402
from edge_vision.object_detection import YoloObjectDetector  # noqa: E402
from edge_vision.roi_config import JsonRoiStore  # noqa: E402
from edge_vision.server import DEFAULT_CAMERA_URL  # noqa: E402
from edge_vision.stream import default_source_factory  # noqa: E402
from edge_vision.tiled_detection import TiledYoloObjectDetector  # noqa: E402


OUTPUT = ROOT / "analysis" / "camera3_lower_right_20261022"
MODEL = ROOT / "models" / "person_forklift_combined.onnx"
FRAME_COUNT = 3


def record(detection, rois: list[PolygonRoi]) -> dict[str, object]:
    center_x, center_y = detection.box.center
    return {
        "class_name": detection.class_name,
        "confidence": round(float(detection.confidence), 6),
        "box": asdict(detection.box),
        "center": [round(center_x, 6), round(center_y, 6)],
        "inside_roi": bool(filter_by_rois([detection], rois)),
        "lower_right": center_x >= 0.65 and center_y >= 0.55,
        "passes_model_threshold_0_25": detection.confidence >= 0.25,
        "passes_display_threshold_0_55": detection.confidence >= 0.55,
    }


def annotate(frame, rois, full_detections, tiled_detections, path: Path) -> None:
    image = cv2.imdecode(np.frombuffer(frame.payload, dtype=np.uint8), cv2.IMREAD_COLOR)
    height, width = image.shape[:2]
    for roi in rois:
        points = np.array(
            [[round(x * width), round(y * height)] for x, y in roi.points], dtype=np.int32
        )
        cv2.polylines(image, [points], True, (0, 255, 255), 3)
    for detections, color, prefix in (
        (full_detections, (0, 255, 0), "FULL"),
        (tiled_detections, (255, 128, 0), "TILE"),
    ):
        for detection in detections:
            if detection.class_name != "person":
                continue
            box = detection.box
            p1 = (round(box.x1 * width), round(box.y1 * height))
            p2 = (round(box.x2 * width), round(box.y2 * height))
            cv2.rectangle(image, p1, p2, color, 2)
            cv2.putText(
                image,
                f"{prefix} person {detection.confidence:.2f}",
                (p1[0], max(20, p1[1] - 5)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.5,
                color,
                1,
                cv2.LINE_AA,
            )
    cv2.imwrite(str(path), image)


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=False)
    store = JsonConfigStore(ROOT / "config" / "cameras.json")
    camera = next(camera for camera in store.load_cameras() if camera.id == "camera3")
    existing = CameraConfig("camera1", "camera1", DEFAULT_CAMERA_URL)
    source = default_source_factory(existing_auth_for_same_origin(camera, existing))
    roi_values = JsonRoiStore(ROOT / "config" / "roi.json").get("camera3")
    rois = [PolygonRoi(value.roi_id, value.points, value.excluded) for value in roi_values]
    full = YoloObjectDetector(MODEL, confidence=0.05, capture_prediction_trace=True)
    tiled_base = YoloObjectDetector(MODEL, confidence=0.05, capture_prediction_trace=True)
    tiled = TiledYoloObjectDetector(tiled_base, rows=2, columns=2, overlap=0.20)
    report = {
        "created_at": datetime.now(UTC).isoformat(),
        "camera_id": "camera3",
        "frame_count": FRAME_COUNT,
        "source_url_recorded": False,
        "model_threshold": 0.25,
        "display_threshold": 0.55,
        "roi_filter_rule": "detection box center must be inside an include ROI",
        "rois": [asdict(value) for value in roi_values],
        "frames": [],
    }
    try:
        source.open()
        for index in range(FRAME_COUNT):
            raw = source.read()
            frame = frame_for_ai(raw, camera.ai_width, camera.ai_height)
            started = time.perf_counter()
            full_detections = full.infer(frame)
            full_ms = (time.perf_counter() - started) * 1000
            started = time.perf_counter()
            tiled_detections = tiled.infer(frame)
            tiled_ms = (time.perf_counter() - started) * 1000
            image_name = f"camera3_{index + 1:02d}_annotated.jpg"
            raw_name = f"camera3_{index + 1:02d}_raw.jpg"
            (OUTPUT / raw_name).write_bytes(frame.payload)
            annotate(frame, rois, full_detections, tiled_detections, OUTPUT / image_name)
            report["frames"].append(
                {
                    "sequence": raw.sequence,
                    "captured_at": raw.captured_at.isoformat(),
                    "source_size": [raw.width, raw.height],
                    "processing_size": [frame.width, frame.height],
                    "full_inference_ms": round(full_ms, 3),
                    "tiled_inference_ms": round(tiled_ms, 3),
                    "full": [record(value, rois) for value in full_detections],
                    "tiled": [record(value, rois) for value in tiled_detections],
                    "raw_image": raw_name,
                    "annotated_image": image_name,
                }
            )
    except Exception as exc:
        report["error_type"] = type(exc).__name__
        raise
    finally:
        source.close()
        full.close()
        tiled.close()
        (OUTPUT / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(json.dumps({"output": str(OUTPUT), "frames": len(report["frames"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
