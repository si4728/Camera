from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from edge_vision.domain import Frame, utc_now  # noqa: E402
from edge_vision.object_detection import YoloObjectDetector  # noqa: E402
from edge_vision.tiled_detection import TiledYoloObjectDetector  # noqa: E402


IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
CLASS_NAMES = ("forklift", "person")


@dataclass(frozen=True)
class Box:
    x1: float
    y1: float
    x2: float
    y2: float

    @property
    def area(self) -> float:
        return max(0.0, self.x2 - self.x1) * max(0.0, self.y2 - self.y1)

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x1 + self.x2) / 2, (self.y1 + self.y2) / 2)


@dataclass
class PersonCase:
    image: str
    sequence: str
    person_index: int
    status: str
    primary_type: str
    tags: str
    best_iou: float
    prediction_confidence: float | None
    best_below_threshold_confidence: float | None
    best_below_threshold_iou: float | None
    input_height_px: float
    source_height_px: float
    person_size: str
    forklift_coverage: float
    person_coverage: float
    border: bool
    center_x: float
    center_y: float
    prediction_area_ratio: float | None
    center_error: float | None
    gt_box: str
    prediction_box: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract and categorize person false negatives and low-IoU cases."
    )
    parser.add_argument(
        "--dataset-root",
        type=Path,
        default=PROJECT_ROOT / "datasets" / "person_forklift_combined",
    )
    parser.add_argument("--split", default="external_test")
    parser.add_argument(
        "--model",
        type=Path,
        default=PROJECT_ROOT / "models" / "person_forklift_combined.onnx",
    )
    parser.add_argument("--input-size", type=int, default=320)
    parser.add_argument(
        "--tile-grid",
        choices=("none", "2x2"),
        default="none",
        help="Run full-frame inference or overlapping 2x2 tiled inference.",
    )
    parser.add_argument("--tile-overlap", type=float, default=0.20)
    parser.add_argument(
        "--color-order",
        choices=("rgb", "bgr"),
        default="rgb",
        help="Use rgb to match Ultralytics training/export; bgr reproduces the current server path.",
    )
    parser.add_argument("--confidence", type=float, default=0.25)
    parser.add_argument("--fn-iou", type=float, default=0.10)
    parser.add_argument("--low-iou", type=float, default=0.50)
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT / "analysis" / "person_failure_external_test",
    )
    parser.add_argument("--contact-sheet-limit", type=int, default=30)
    return parser.parse_args()


def iou(a: Box, b: Box) -> float:
    intersection = intersection_area(a, b)
    union = a.area + b.area - intersection
    return intersection / union if union > 0 else 0.0


def intersection_area(a: Box, b: Box) -> float:
    return max(0.0, min(a.x2, b.x2) - max(a.x1, b.x1)) * max(
        0.0, min(a.y2, b.y2) - max(a.y1, b.y1)
    )


def coverage(target: Box, occluder: Box) -> float:
    return intersection_area(target, occluder) / target.area if target.area > 0 else 0.0


def load_labels(label_path: Path) -> dict[int, list[Box]]:
    result: dict[int, list[Box]] = defaultdict(list)
    if not label_path.exists():
        return result
    for line in label_path.read_text(encoding="utf-8").splitlines():
        fields = line.split()
        if len(fields) != 5:
            continue
        class_id = int(fields[0])
        cx, cy, width, height = map(float, fields[1:])
        result[class_id].append(
            Box(
                max(0.0, cx - width / 2),
                max(0.0, cy - height / 2),
                min(1.0, cx + width / 2),
                min(1.0, cy + height / 2),
            )
        )
    return result


def sequence_name(filename: str) -> str:
    match = re.match(r"rf_frame_(.+)_\d+_jpg_", filename)
    return match.group(1) if match else "unknown"


def match_boxes(gt_boxes: list[Box], predictions: list[tuple[Box, float]]) -> dict[int, int]:
    candidates = sorted(
        (
            (iou(gt, prediction), gt_index, prediction_index)
            for gt_index, gt in enumerate(gt_boxes)
            for prediction_index, (prediction, _) in enumerate(predictions)
        ),
        reverse=True,
    )
    matched_gt: set[int] = set()
    matched_predictions: set[int] = set()
    matches: dict[int, int] = {}
    for score, gt_index, prediction_index in candidates:
        if score <= 0 or gt_index in matched_gt or prediction_index in matched_predictions:
            continue
        matches[gt_index] = prediction_index
        matched_gt.add(gt_index)
        matched_predictions.add(prediction_index)
    return matches


def size_name(input_height: float) -> str:
    if input_height < 16:
        return "tiny_lt16"
    if input_height < 32:
        return "small_16_32"
    if input_height < 64:
        return "medium_32_64"
    return "large_ge64"


def classify_case(
    status: str,
    size: str,
    forklift_coverage: float,
    person_coverage: float,
    border: bool,
    low_conf_candidate: bool,
    class_confusion: bool,
    area_ratio: float | None,
    center_error: float | None,
) -> tuple[str, list[str]]:
    tags: list[str] = []
    if forklift_coverage >= 0.10:
        tags.append("forklift_overlap")
    if person_coverage >= 0.10:
        tags.append("person_overlap")
    if size.startswith("tiny"):
        tags.append("tiny_person")
    elif size.startswith("small"):
        tags.append("small_person")
    if border:
        tags.append("border_truncated")
    if low_conf_candidate:
        tags.append("low_confidence")
    if class_confusion:
        tags.append("forklift_class_confusion")
    if status == "low_iou" and area_ratio is not None:
        if area_ratio < 0.60:
            tags.append("box_too_small")
        elif area_ratio > 1.67:
            tags.append("box_too_large")
    if status == "low_iou" and center_error is not None and center_error > 0.35:
        tags.append("box_center_shift")
    if not tags:
        tags.append("isolated_miss" if status == "fn" else "localization_error")

    priority = (
        "forklift_class_confusion",
        "forklift_overlap",
        "person_overlap",
        "tiny_person",
        "small_person",
        "border_truncated",
        "low_confidence",
        "box_center_shift",
        "box_too_small",
        "box_too_large",
        "isolated_miss",
        "localization_error",
    )
    primary = next(name for name in priority if name in tags)
    return primary, tags


def pixel_box(box: Box, width: int, height: int) -> tuple[int, int, int, int]:
    return (
        round(box.x1 * width),
        round(box.y1 * height),
        round(box.x2 * width),
        round(box.y2 * height),
    )


def render_case(
    image: np.ndarray,
    case: PersonCase,
    gt: Box,
    prediction: Box | None,
    output_base: Path,
) -> tuple[Path, Path]:
    rendered = image.copy()
    height, width = rendered.shape[:2]
    gt_xyxy = pixel_box(gt, width, height)
    cv2.rectangle(rendered, gt_xyxy[:2], gt_xyxy[2:], (0, 0, 255), 3)
    if prediction is not None:
        pred_xyxy = pixel_box(prediction, width, height)
        cv2.rectangle(rendered, pred_xyxy[:2], pred_xyxy[2:], (0, 255, 255), 2)
    caption = (
        f"{case.status.upper()} {case.primary_type} IoU={case.best_iou:.2f} "
        f"h={case.input_height_px:.1f}px"
    )
    cv2.rectangle(rendered, (0, 0), (min(width, 900), 34), (0, 0, 0), -1)
    cv2.putText(
        rendered,
        caption,
        (8, 24),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.62,
        (255, 255, 255),
        2,
        cv2.LINE_AA,
    )
    filename = f"{Path(case.image).stem}__p{case.person_index}.jpg"
    annotated_path = output_base / "annotated" / case.status / filename
    annotated_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(annotated_path), rendered)

    x1, y1, x2, y2 = gt_xyxy
    pad_x = max(24, round((x2 - x1) * 1.5))
    pad_y = max(24, round((y2 - y1) * 1.0))
    crop = rendered[
        max(0, y1 - pad_y) : min(height, y2 + pad_y),
        max(0, x1 - pad_x) : min(width, x2 + pad_x),
    ]
    crop_path = output_base / "crops" / case.primary_type / filename
    crop_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(crop_path), crop)
    return annotated_path, crop_path


def make_contact_sheet(paths: list[Path], destination: Path, limit: int) -> None:
    tiles: list[np.ndarray] = []
    for path in paths[:limit]:
        image = cv2.imread(str(path))
        if image is None:
            continue
        scale = min(320 / image.shape[1], 220 / image.shape[0])
        resized = cv2.resize(
            image,
            (max(1, round(image.shape[1] * scale)), max(1, round(image.shape[0] * scale))),
        )
        tile = np.full((250, 340, 3), 245, dtype=np.uint8)
        x = (340 - resized.shape[1]) // 2
        y = (220 - resized.shape[0]) // 2
        tile[y : y + resized.shape[0], x : x + resized.shape[1]] = resized
        cv2.putText(
            tile,
            path.stem[-28:],
            (6, 242),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.38,
            (0, 0, 0),
            1,
            cv2.LINE_AA,
        )
        tiles.append(tile)
    if not tiles:
        return
    columns = 3
    rows = (len(tiles) + columns - 1) // columns
    blank = np.full_like(tiles[0], 245)
    tiles.extend([blank] * (rows * columns - len(tiles)))
    sheet = cv2.vconcat(
        [cv2.hconcat(tiles[row * columns : (row + 1) * columns]) for row in range(rows)]
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(destination), sheet)


def main() -> None:
    args = parse_args()
    image_dir = args.dataset_root / "images" / args.split
    label_dir = args.dataset_root / "labels" / args.split
    images = sorted(path for path in image_dir.iterdir() if path.suffix.lower() in IMAGE_SUFFIXES)
    if not images:
        raise SystemExit(f"no images found: {image_dir}")
    if not args.model.exists():
        raise SystemExit(f"model not found: {args.model}")
    args.output.mkdir(parents=True, exist_ok=True)

    detector = YoloObjectDetector(
        args.model,
        CLASS_NAMES,
        confidence=0.001,
        input_size=args.input_size,
        color_order=args.color_order,
    )
    inference_detector = (
        TiledYoloObjectDetector(detector, rows=2, columns=2, overlap=args.tile_overlap)
        if args.tile_grid == "2x2"
        else detector
    )
    cases: list[PersonCase] = []
    primary_counts: Counter[str] = Counter()
    tag_counts: Counter[str] = Counter()
    status_counts: Counter[str] = Counter()
    size_totals: Counter[str] = Counter()
    size_failures: Counter[str] = Counter()
    sequence_totals: Counter[str] = Counter()
    sequence_failures: Counter[str] = Counter()
    type_crops: dict[str, list[Path]] = defaultdict(list)
    total_persons = 0
    inference_times: list[float] = []
    confidence_thresholds = (0.10, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50)
    threshold_counts = {
        threshold: {"tp": 0, "fp": 0, "fn": 0} for threshold in confidence_thresholds
    }

    for image_number, image_path in enumerate(images, start=1):
        image = cv2.imread(str(image_path))
        if image is None:
            continue
        height, width = image.shape[:2]
        labels = load_labels(label_dir / f"{image_path.stem}.txt")
        gt_forklifts = labels[0]
        gt_persons = labels[1]
        total_persons += len(gt_persons)
        sequence = sequence_name(image_path.name)
        jpeg = image_path.read_bytes()
        inference_started = time.perf_counter()
        detections = inference_detector.infer(
            Frame("external-test", image_number, utc_now(), jpeg, width, height, "jpeg")
        )
        inference_times.append((time.perf_counter() - inference_started) * 1000)
        person_all = [
            (Box(d.box.x1, d.box.y1, d.box.x2, d.box.y2), d.confidence)
            for d in detections
            if d.class_name == "person"
        ]
        forklift_all = [
            (Box(d.box.x1, d.box.y1, d.box.x2, d.box.y2), d.confidence)
            for d in detections
            if d.class_name == "forklift"
        ]
        person_operating = [item for item in person_all if item[1] >= args.confidence]
        matches = match_boxes(gt_persons, person_operating)

        for threshold in confidence_thresholds:
            threshold_predictions = [item for item in person_all if item[1] >= threshold]
            threshold_matches = match_boxes(gt_persons, threshold_predictions)
            true_positives = sum(
                iou(gt_persons[gt_index], threshold_predictions[prediction_index][0]) >= 0.50
                for gt_index, prediction_index in threshold_matches.items()
            )
            threshold_counts[threshold]["tp"] += true_positives
            threshold_counts[threshold]["fp"] += len(threshold_predictions) - true_positives
            threshold_counts[threshold]["fn"] += len(gt_persons) - true_positives

        for person_index, gt in enumerate(gt_persons):
            ratio = min(args.input_size / height, args.input_size / width)
            input_height = (gt.y2 - gt.y1) * height * ratio
            source_height = (gt.y2 - gt.y1) * height
            size = size_name(input_height)
            size_totals[size] += 1
            sequence_totals[sequence] += 1
            forklift_cover = max((coverage(gt, box) for box in gt_forklifts), default=0.0)
            person_cover = max(
                (coverage(gt, other) for index, other in enumerate(gt_persons) if index != person_index),
                default=0.0,
            )
            border = gt.x1 <= 0.01 or gt.y1 <= 0.01 or gt.x2 >= 0.99 or gt.y2 >= 0.99
            matched_index = matches.get(person_index)
            prediction = person_operating[matched_index][0] if matched_index is not None else None
            confidence = person_operating[matched_index][1] if matched_index is not None else None
            best_iou = iou(gt, prediction) if prediction is not None else 0.0
            status = "good" if best_iou >= args.low_iou else "low_iou"
            if best_iou < args.fn_iou:
                status = "fn"

            if status == "good":
                continue

            below_threshold = sorted(
                (
                    (iou(gt, box), score)
                    for box, score in person_all
                    if score < args.confidence
                ),
                reverse=True,
            )
            best_below_iou, best_below_confidence = (
                below_threshold[0] if below_threshold else (0.0, None)
            )
            low_conf_candidate = status == "fn" and best_below_iou >= args.low_iou
            class_confusion = forklift_cover < 0.10 and any(
                score >= args.confidence and iou(gt, box) >= 0.30
                for box, score in forklift_all
            )
            area_ratio = prediction.area / gt.area if prediction is not None and gt.area > 0 else None
            if prediction is not None:
                gt_cx, gt_cy = gt.center
                pred_cx, pred_cy = prediction.center
                diagonal = max(1e-9, ((gt.x2 - gt.x1) ** 2 + (gt.y2 - gt.y1) ** 2) ** 0.5)
                center_error = ((gt_cx - pred_cx) ** 2 + (gt_cy - pred_cy) ** 2) ** 0.5 / diagonal
            else:
                center_error = None
            primary_type, tags = classify_case(
                status,
                size,
                forklift_cover,
                person_cover,
                border,
                low_conf_candidate,
                class_confusion,
                area_ratio,
                center_error,
            )
            case = PersonCase(
                image=image_path.name,
                sequence=sequence,
                person_index=person_index,
                status=status,
                primary_type=primary_type,
                tags=";".join(tags),
                best_iou=round(best_iou, 6),
                prediction_confidence=round(confidence, 6) if confidence is not None else None,
                best_below_threshold_confidence=(
                    round(best_below_confidence, 6)
                    if best_below_confidence is not None and best_below_iou >= args.low_iou
                    else None
                ),
                best_below_threshold_iou=(
                    round(best_below_iou, 6) if best_below_iou >= args.low_iou else None
                ),
                input_height_px=round(input_height, 3),
                source_height_px=round(source_height, 3),
                person_size=size,
                forklift_coverage=round(forklift_cover, 6),
                person_coverage=round(person_cover, 6),
                border=border,
                center_x=round(gt.center[0], 6),
                center_y=round(gt.center[1], 6),
                prediction_area_ratio=round(area_ratio, 6) if area_ratio is not None else None,
                center_error=round(center_error, 6) if center_error is not None else None,
                gt_box=json.dumps(asdict(gt), separators=(",", ":")),
                prediction_box=(
                    json.dumps(asdict(prediction), separators=(",", ":"))
                    if prediction is not None
                    else ""
                ),
            )
            cases.append(case)
            status_counts[status] += 1
            primary_counts[primary_type] += 1
            tag_counts.update(tags)
            size_failures[size] += 1
            sequence_failures[sequence] += 1
            _, crop_path = render_case(image, case, gt, prediction, args.output)
            type_crops[primary_type].append(crop_path)

        if image_number % 100 == 0 or image_number == len(images):
            print(f"processed {image_number}/{len(images)} images")

    cases.sort(key=lambda item: (item.status, item.primary_type, item.best_iou, item.image))
    csv_path = args.output / "person_failure_cases.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(PersonCase.__annotations__))
        writer.writeheader()
        writer.writerows(asdict(case) for case in cases)

    size_breakdown = {
        size: {
            "total": size_totals[size],
            "failures": size_failures[size],
            "failure_rate": round(size_failures[size] / size_totals[size], 6)
            if size_totals[size]
            else 0,
        }
        for size in sorted(size_totals)
    }
    sequence_breakdown = {
        sequence: {
            "total": sequence_totals[sequence],
            "failures": sequence_failures[sequence],
            "failure_rate": round(sequence_failures[sequence] / sequence_totals[sequence], 6)
            if sequence_totals[sequence]
            else 0,
        }
        for sequence in sorted(sequence_totals)
    }
    confidence_breakdown = {}
    for threshold, counts in threshold_counts.items():
        precision_denominator = counts["tp"] + counts["fp"]
        recall_denominator = counts["tp"] + counts["fn"]
        precision = counts["tp"] / precision_denominator if precision_denominator else 0.0
        recall = counts["tp"] / recall_denominator if recall_denominator else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        confidence_breakdown[f"{threshold:.2f}"] = {
            **counts,
            "precision": round(precision, 6),
            "recall": round(recall, 6),
            "f1": round(f1, 6),
        }
    summary = {
        "configuration": {
            "model": str(args.model.resolve()),
            "dataset": str(args.dataset_root.resolve()),
            "split": args.split,
            "images": len(images),
            "input_size": args.input_size,
            "color_order": args.color_order,
            "tile_grid": args.tile_grid,
            "tile_overlap": args.tile_overlap,
            "confidence": args.confidence,
            "fn_iou_threshold": args.fn_iou,
            "low_iou_threshold": args.low_iou,
            "occlusion_note": "Overlap is a bounding-box proxy, not a labeled visibility fraction.",
        },
        "person_ground_truth": total_persons,
        "status_counts": dict(status_counts),
        "total_failure_cases": len(cases),
        "primary_type_counts": dict(primary_counts.most_common()),
        "multi_label_tag_counts": dict(tag_counts.most_common()),
        "size_breakdown": size_breakdown,
        "sequence_breakdown": sequence_breakdown,
        "confidence_breakdown_at_iou_0_50": confidence_breakdown,
        "performance_ms": {
            "mean": round(float(np.mean(inference_times)), 3),
            "p50": round(float(np.percentile(inference_times, 50)), 3),
            "p95": round(float(np.percentile(inference_times, 95)), 3),
        },
    }
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    for type_name, paths in type_crops.items():
        make_contact_sheet(
            paths,
            args.output / "contact_sheets" / f"{type_name}.jpg",
            args.contact_sheet_limit,
        )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"report: {args.output.resolve()}")


if __name__ == "__main__":
    main()
