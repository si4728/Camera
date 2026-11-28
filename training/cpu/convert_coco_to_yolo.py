"""Convert the prepared two-class COCO dataset to Ultralytics YOLO format."""

from __future__ import annotations

import argparse
import json
import shutil
from collections import defaultdict
from pathlib import Path


CLASS_NAMES = ("forklift", "person")
SPLITS = {
    "train": ("train2017", "instances_train2017.json"),
    "val": ("val2017", "instances_val2017.json"),
    "test": ("test2017", "instances_test2017.json"),
}


def _normalized_box(annotation: dict, image: dict) -> tuple[float, float, float, float]:
    x, y, width, height = (float(value) for value in annotation["bbox"])
    image_width = float(image["width"])
    image_height = float(image["height"])
    if width <= 0 or height <= 0 or image_width <= 0 or image_height <= 0:
        raise ValueError(f"invalid box or image size: {annotation}")
    values = (
        (x + width / 2) / image_width,
        (y + height / 2) / image_height,
        width / image_width,
        height / image_height,
    )
    if any(value < 0 or value > 1.000001 for value in values):
        raise ValueError(f"box outside image: {annotation['bbox']}")
    return tuple(min(1.0, max(0.0, value)) for value in values)


def convert(source: Path, output: Path) -> dict[str, dict[str, int]]:
    source = source.resolve()
    output = output.resolve()
    summary: dict[str, dict[str, int]] = {}

    for split, (source_image_dir, annotation_name) in SPLITS.items():
        annotation_path = source / "annotations" / annotation_name
        if not annotation_path.is_file():
            raise FileNotFoundError(annotation_path)
        document = json.loads(annotation_path.read_text(encoding="utf-8"))
        category_names = {item["id"]: item["name"] for item in document["categories"]}
        category_map = {
            category_id: CLASS_NAMES.index(name)
            for category_id, name in category_names.items()
            if name in CLASS_NAMES
        }
        if set(category_names.values()) != set(CLASS_NAMES):
            raise ValueError(f"expected only {CLASS_NAMES}, got {category_names}")

        images = {item["id"]: item for item in document["images"]}
        by_image: dict[int, list[dict]] = defaultdict(list)
        class_counts = {name: 0 for name in CLASS_NAMES}
        for annotation in document["annotations"]:
            if annotation["image_id"] not in images:
                raise ValueError(f"unknown image id: {annotation['image_id']}")
            if annotation["category_id"] not in category_map:
                raise ValueError(f"unknown category id: {annotation['category_id']}")
            by_image[annotation["image_id"]].append(annotation)
            class_counts[category_names[annotation["category_id"]]] += 1

        image_output = output / "images" / split
        label_output = output / "labels" / split
        image_output.mkdir(parents=True, exist_ok=True)
        label_output.mkdir(parents=True, exist_ok=True)
        expected_images = {item["file_name"] for item in images.values()}
        expected_labels = {Path(name).with_suffix(".txt").name for name in expected_images}
        for existing in image_output.iterdir():
            if existing.is_file() and existing.name not in expected_images:
                existing.unlink()
        for existing in label_output.glob("*.txt"):
            if existing.name not in expected_labels:
                existing.unlink()

        for image_id, image in images.items():
            source_image = source / source_image_dir / image["file_name"]
            if not source_image.is_file():
                raise FileNotFoundError(source_image)
            shutil.copy2(source_image, image_output / image["file_name"])
            rows = []
            for annotation in by_image[image_id]:
                class_id = category_map[annotation["category_id"]]
                box = _normalized_box(annotation, image)
                rows.append(f"{class_id} " + " ".join(f"{value:.8f}" for value in box))
            label_path = label_output / Path(image["file_name"]).with_suffix(".txt").name
            label_path.write_text("\n".join(rows) + ("\n" if rows else ""), encoding="utf-8")

        summary[split] = {
            "images": len(images),
            "annotations": len(document["annotations"]),
            **class_counts,
        }

    yaml_path = output / "dataset.yaml"
    yaml_path.write_text(
        "\n".join(
            (
                f"path: {output.as_posix()}",
                "train: images/train",
                "val: images/val",
                "test: images/test",
                "names:",
                "  0: forklift",
                "  1: person",
                "",
            )
        ),
        encoding="utf-8",
    )
    (output / "conversion_manifest.json").write_text(
        json.dumps({"classes": list(CLASS_NAMES), "splits": summary}, indent=2) + "\n",
        encoding="utf-8",
    )
    return summary


def main() -> None:
    project_root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", type=Path, default=project_root / "datasets" / "person_forklift"
    )
    parser.add_argument(
        "--output", type=Path, default=project_root / "datasets" / "person_forklift_yolo"
    )
    args = parser.parse_args()
    summary = convert(args.source, args.output)
    for split, values in summary.items():
        print(f"{split}: {values}")
    print(f"dataset: {(args.output.resolve() / 'dataset.yaml')}")


if __name__ == "__main__":
    main()
