"""Validate and prepare the Hugging Face forklift dataset for YOLOX.

The source archives expand to train/valid/test directories containing JPEG
images and one COCO annotation file per split. This script validates the
source and creates the directory names expected by YOLOX's COCO loader.
"""

from __future__ import annotations

import argparse
import json
import shutil
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import cv2


EXPECTED_CLASSES = {0: "forklift", 1: "person"}
SPLITS = {
    "train": ("train2017", "instances_train2017.json"),
    "valid": ("val2017", "instances_val2017.json"),
    "test": ("test2017", "instances_test2017.json"),
}


@dataclass(frozen=True)
class SplitSummary:
    images: int
    annotations: int
    classes: dict[str, int]


def _load_and_validate(source_dir: Path, split: str) -> tuple[dict, SplitSummary]:
    split_dir = source_dir / split
    annotation_path = split_dir / "_annotations.coco.json"
    if not annotation_path.is_file():
        raise ValueError(f"missing annotation file: {annotation_path}")

    document = json.loads(annotation_path.read_text(encoding="utf-8"))
    categories = {item["id"]: item["name"] for item in document["categories"]}
    if categories != EXPECTED_CLASSES:
        raise ValueError(f"unexpected classes in {split}: {categories}")

    images = document["images"]
    annotations = document["annotations"]
    image_by_id = {item["id"]: item for item in images}
    if len(image_by_id) != len(images):
        raise ValueError(f"duplicate image id in {split}")
    annotation_ids = [item["id"] for item in annotations]
    if len(set(annotation_ids)) != len(annotation_ids):
        raise ValueError(f"duplicate annotation id in {split}")

    class_counts: Counter[str] = Counter()
    referenced_files: set[str] = set()
    for image in images:
        image_path = split_dir / image["file_name"]
        referenced_files.add(image["file_name"])
        frame = cv2.imread(str(image_path))
        if frame is None:
            raise ValueError(f"missing or unreadable image: {image_path}")
        height, width = frame.shape[:2]
        if width != image["width"] or height != image["height"]:
            raise ValueError(
                f"image dimensions differ from annotation: {image_path} "
                f"({width}x{height} != {image['width']}x{image['height']})"
            )

    for annotation in annotations:
        image = image_by_id.get(annotation["image_id"])
        if image is None:
            raise ValueError(f"unknown image id in {split}: {annotation['image_id']}")
        category_id = annotation["category_id"]
        if category_id not in EXPECTED_CLASSES:
            raise ValueError(f"unknown category id in {split}: {category_id}")
        x, y, width, height = annotation["bbox"]
        if width <= 0 or height <= 0 or x < 0 or y < 0:
            raise ValueError(f"invalid bbox in {split}: {annotation['bbox']}")
        if x + width > image["width"] + 1 or y + height > image["height"] + 1:
            raise ValueError(f"bbox outside image in {split}: {annotation['bbox']}")
        class_counts[EXPECTED_CLASSES[category_id]] += 1

    jpg_files = {path.name for path in split_dir.glob("*.jpg")}
    if referenced_files != jpg_files:
        missing = sorted(referenced_files - jpg_files)
        extra = sorted(jpg_files - referenced_files)
        raise ValueError(f"image list mismatch in {split}: missing={missing}, extra={extra}")

    return document, SplitSummary(
        images=len(images),
        annotations=len(annotations),
        classes=dict(sorted(class_counts.items())),
    )


def prepare(source_dir: Path, output_dir: Path) -> dict[str, SplitSummary]:
    output_dir.mkdir(parents=True, exist_ok=True)
    annotation_dir = output_dir / "annotations"
    annotation_dir.mkdir(exist_ok=True)
    summaries: dict[str, SplitSummary] = {}

    for source_split, (image_dir_name, annotation_name) in SPLITS.items():
        document, summary = _load_and_validate(source_dir, source_split)
        destination_images = output_dir / image_dir_name
        destination_images.mkdir(exist_ok=True)

        expected_names = {item["file_name"] for item in document["images"]}
        for stale in destination_images.glob("*.jpg"):
            if stale.name not in expected_names:
                stale.unlink()
        for image in document["images"]:
            shutil.copy2(
                source_dir / source_split / image["file_name"],
                destination_images / image["file_name"],
            )

        destination_annotation = annotation_dir / annotation_name
        destination_annotation.write_text(
            json.dumps(document, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        summaries[source_split] = summary

    manifest = {
        "format": "COCO",
        "classes": ["forklift", "person"],
        "splits": {
            name: {
                "images": summary.images,
                "annotations": summary.annotations,
                "classes": summary.classes,
            }
            for name, summary in summaries.items()
        },
    }
    (output_dir / "dataset_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return summaries


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--source",
        type=Path,
        default=Path("datasets/source/forklift-object-detection"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("datasets/person_forklift"),
    )
    args = parser.parse_args()
    summaries = prepare(args.source.resolve(), args.output.resolve())
    for split, summary in summaries.items():
        print(
            f"{split}: images={summary.images}, annotations={summary.annotations}, "
            f"classes={summary.classes}"
        )
    print(f"prepared: {args.output.resolve()}")


if __name__ == "__main__":
    main()
