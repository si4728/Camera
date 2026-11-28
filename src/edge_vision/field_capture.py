from __future__ import annotations

import csv
import json
import time
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .domain import Frame
from .inference import Detection, ModelPlugin
from .stream import FrameSource


def frame_as_jpeg(frame: Frame) -> bytes:
    if frame.codec in {"jpeg", "mjpeg"}:
        return frame.payload
    if frame.codec != "rgb24":
        raise ValueError(f"unsupported capture frame format: {frame.codec}")
    expected = frame.width * frame.height * 3
    if len(frame.payload) != expected:
        raise ValueError("rgb24 payload size does not match frame dimensions")
    rgb = np.frombuffer(frame.payload, dtype=np.uint8).reshape(frame.height, frame.width, 3)
    ok, encoded = cv2.imencode(".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
    if not ok:
        raise RuntimeError("failed to encode captured frame as JPEG")
    return encoded.tobytes()


def frame_for_ai(frame: Frame, max_width: int = 1280, max_height: int = 720) -> Frame:
    """Returns a JPEG AI frame bounded to 16:9 limits without cropping or upscaling."""
    if max_width <= 0 or max_height <= 0 or max_width * 9 != max_height * 16:
        raise ValueError("AI frame limit must be a positive 16:9 size")
    if frame.codec == "rgb24":
        expected = frame.width * frame.height * 3
        if len(frame.payload) != expected:
            raise ValueError("rgb24 payload size does not match frame dimensions")
        rgb = np.frombuffer(frame.payload, dtype=np.uint8).reshape(frame.height, frame.width, 3)
        image = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    elif frame.codec in {"jpeg", "mjpeg"}:
        if 0 < frame.width <= max_width and 0 < frame.height <= max_height:
            return Frame(
                frame.camera_id, frame.sequence, frame.captured_at, frame.payload,
                frame.width, frame.height, "mjpeg",
            )
        image = cv2.imdecode(np.frombuffer(frame.payload, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("frame is not a decodable JPEG image")
    else:
        raise ValueError(f"unsupported AI frame format: {frame.codec}")

    height, width = image.shape[:2]
    ratio = min(1.0, max_width / width, max_height / height)
    target_width = max(1, round(width * ratio))
    target_height = max(1, round(height * ratio))
    if (target_width, target_height) != (width, height):
        image = cv2.resize(image, (target_width, target_height), interpolation=cv2.INTER_AREA)
    ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        raise RuntimeError("failed to encode AI frame as JPEG")
    return Frame(
        frame.camera_id, frame.sequence, frame.captured_at, encoded.tobytes(),
        target_width, target_height, "mjpeg",
    )


def detections_as_yolo(
    detections: list[Detection], class_names: tuple[str, ...]
) -> tuple[list[str], list[dict[str, object]]]:
    class_ids = {name: index for index, name in enumerate(class_names)}
    labels: list[str] = []
    records: list[dict[str, object]] = []
    for detection in detections:
        if detection.class_name not in class_ids:
            continue
        box = detection.box
        width = box.x2 - box.x1
        height = box.y2 - box.y1
        center_x = box.x1 + width / 2
        center_y = box.y1 + height / 2
        labels.append(
            f"{class_ids[detection.class_name]} {center_x:.8f} {center_y:.8f} "
            f"{width:.8f} {height:.8f}"
        )
        records.append(
            {
                "class_name": detection.class_name,
                "class_id": class_ids[detection.class_name],
                "confidence": round(detection.confidence, 6),
                "box": asdict(box),
            }
        )
    return labels, records


def capture_field_dataset(
    source: FrameSource,
    detector: ModelPlugin,
    output_root: Path,
    count: int,
    interval_seconds: float,
    class_names: tuple[str, ...],
    clock: Callable[[], float] = time.monotonic,
    progress: Callable[[int, int], None] | None = None,
) -> dict[str, object]:
    if count <= 0:
        raise ValueError("count must be positive")
    if interval_seconds < 0:
        raise ValueError("interval_seconds cannot be negative")

    image_dir = output_root / "images" / "review"
    label_dir = output_root / "labels" / "review"
    prediction_dir = output_root / "predictions"
    image_dir.mkdir(parents=True, exist_ok=True)
    label_dir.mkdir(parents=True, exist_ok=True)
    prediction_dir.mkdir(parents=True, exist_ok=True)

    rows: list[dict[str, object]] = []
    next_capture_at = 0.0
    source.open()
    try:
        while len(rows) < count:
            frame = source.read()
            now = clock()
            if rows and now < next_capture_at:
                continue
            jpeg = frame_as_jpeg(frame)
            capture_frame = Frame(
                frame.camera_id,
                frame.sequence,
                frame.captured_at,
                jpeg,
                frame.width,
                frame.height,
                "jpeg",
            )
            started = time.perf_counter()
            detections = detector.infer(capture_frame)
            inference_ms = (time.perf_counter() - started) * 1000
            timestamp = frame.captured_at.astimezone(UTC).strftime("%Y%m%dT%H%M%S_%fZ")
            stem = f"{frame.camera_id}_{timestamp}_{frame.sequence:08d}"
            image_path = image_dir / f"{stem}.jpg"
            label_path = label_dir / f"{stem}.txt"
            prediction_path = prediction_dir / f"{stem}.json"
            image_path.write_bytes(jpeg)
            labels, prediction_records = detections_as_yolo(detections, class_names)
            label_path.write_text("\n".join(labels) + ("\n" if labels else ""), encoding="utf-8")
            prediction_path.write_text(
                json.dumps(
                    {
                        "image": image_path.name,
                        "review_status": "pending",
                        "inference_ms": round(inference_ms, 3),
                        "detections": prediction_records,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            rows.append(
                {
                    "image": image_path.name,
                    "label": label_path.name,
                    "prediction": prediction_path.name,
                    "captured_at": frame.captured_at.isoformat(),
                    "width": frame.width,
                    "height": frame.height,
                    "detection_count": len(prediction_records),
                    "review_status": "pending",
                    "reviewer": "",
                    "reviewed_at": "",
                    "notes": "",
                }
            )
            next_capture_at = now + interval_seconds
            if progress:
                progress(len(rows), count)
    finally:
        source.close()

    review_path = output_root / "review_status.csv"
    with review_path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    manifest = {
        "created_at": datetime.now(UTC).isoformat(),
        "split": "review",
        "images": len(rows),
        "classes": list(class_names),
        "interval_seconds": interval_seconds,
        "model": asdict(detector.descriptor),
        "review_required": True,
        "review_status_file": review_path.name,
    }
    (output_root / "capture_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (output_root / "dataset.yaml").write_text(
        "path: " + output_root.resolve().as_posix() + "\n"
        "train: images/review\n"
        "val: images/review\n"
        "test: images/review\n"
        "names:\n"
        + "".join(f"  {index}: {name}\n" for index, name in enumerate(class_names)),
        encoding="utf-8",
    )
    return manifest
