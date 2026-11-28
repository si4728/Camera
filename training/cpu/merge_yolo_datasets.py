"""Merge the verified Hugging Face and Roboflow YOLO datasets without leakage."""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import yaml


TARGET_CLASSES = ("forklift", "person")
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


@dataclass(frozen=True)
class SourceSplit:
    source: str
    source_split: str
    output_split: str
    images: Path
    labels: Path
    class_names: tuple[str, ...]


def sequence_name(filename: str) -> str:
    match = re.match(r"(.+?)_(\d+)_jpg\.rf\.", filename)
    if not match:
        raise ValueError(f"cannot determine Roboflow video sequence: {filename}")
    return match.group(1)


def choose_sequence_splits(roboflow: Path) -> tuple[dict[str, str], dict[str, int]]:
    counts: dict[str, int] = {}
    for original_split in ("train", "valid", "test"):
        for image_path in (roboflow / original_split / "images").iterdir():
            if image_path.is_file() and image_path.suffix.lower() in IMAGE_SUFFIXES:
                name = sequence_name(image_path.name)
                counts[name] = counts.get(name, 0) + 1
    if len(counts) < 3:
        raise ValueError("at least three independent video sequences are required")

    total = sum(counts.values())
    external_test = min(counts, key=lambda name: abs(counts[name] - total * 0.10))
    remaining = [name for name in counts if name != external_test]
    candidates = (
        combination
        for size in range(1, len(remaining))
        for combination in itertools.combinations(remaining, size)
    )
    validation = min(
        candidates,
        key=lambda combination: abs(sum(counts[name] for name in combination) - total * 0.20),
    )
    validation_set = set(validation)
    assignments = {
        name: (
            "external_test" if name == external_test
            else "val" if name in validation_set
            else "train"
        )
        for name in counts
    }
    return assignments, counts


def read_names(yaml_path: Path) -> tuple[str, ...]:
    document = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    names = document.get("names")
    if isinstance(names, list):
        result = tuple(str(name).strip().lower() for name in names)
    elif isinstance(names, dict):
        result = tuple(str(names[index]).strip().lower() for index in sorted(names))
    else:
        raise ValueError(f"missing class names: {yaml_path}")
    if set(result) != set(TARGET_CLASSES) or len(result) != len(TARGET_CLASSES):
        raise ValueError(f"expected {TARGET_CLASSES}, got {result} in {yaml_path}")
    return result


def remap_labels(label_path: Path, class_names: tuple[str, ...]) -> tuple[str, int]:
    rows: list[str] = []
    for line_number, line in enumerate(label_path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        parts = line.split()
        if len(parts) != 5:
            raise ValueError(f"expected detection row at {label_path}:{line_number}")
        source_class = int(parts[0])
        if source_class < 0 or source_class >= len(class_names):
            raise ValueError(f"invalid class id at {label_path}:{line_number}")
        values = tuple(float(value) for value in parts[1:])
        if any(value < 0 or value > 1 for value in values) or values[2] <= 0 or values[3] <= 0:
            raise ValueError(f"invalid normalized box at {label_path}:{line_number}")
        target_class = TARGET_CLASSES.index(class_names[source_class])
        rows.append(f"{target_class} " + " ".join(f"{value:.8f}" for value in values))
    return "\n".join(rows) + ("\n" if rows else ""), len(rows)


def link_or_copy(source: Path, destination: Path) -> None:
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)


def merge(base: Path, roboflow: Path, output: Path) -> dict[str, object]:
    base, roboflow, output = base.resolve(), roboflow.resolve(), output.resolve()
    building = output.with_name(output.name + ".building")
    if output.exists() or building.exists():
        raise FileExistsError(f"output already exists: {output} or {building}")

    base_names = read_names(base / "dataset.yaml")
    roboflow_names = read_names(roboflow / "data.yaml")
    sequence_splits, sequence_counts = choose_sequence_splits(roboflow)
    sources = (
        SourceSplit("hf", "test", "test", base / "images/test", base / "labels/test", base_names),
        SourceSplit("hf", "val", "val", base / "images/val", base / "labels/val", base_names),
        SourceSplit("hf", "train", "train", base / "images/train", base / "labels/train", base_names),
        SourceSplit("rf", "test", "sequence", roboflow / "test/images", roboflow / "test/labels", roboflow_names),
        SourceSplit("rf", "valid", "sequence", roboflow / "valid/images", roboflow / "valid/labels", roboflow_names),
        SourceSplit("rf", "train", "sequence", roboflow / "train/images", roboflow / "train/labels", roboflow_names),
    )

    exact_hashes: dict[str, int] = {}
    records: list[dict[str, str]] = []
    split_counts = {split: {"images": 0, "boxes": 0} for split in ("train", "val", "test", "external_test")}
    source_counts: dict[str, dict[str, int]] = {}
    duplicates = {"exact": 0, "near": 0}

    try:
        for split in split_counts:
            (building / "images" / split).mkdir(parents=True, exist_ok=True)
            (building / "labels" / split).mkdir(parents=True, exist_ok=True)
        for source in sources:
            key = f"{source.source}:{source.source_split}"
            source_counts[key] = {"input": 0, "kept": 0, "duplicates": 0}
            image_paths = sorted(
                path for path in source.images.iterdir()
                if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
            )
            label_names = {path.stem for path in source.labels.glob("*.txt")}
            image_names = {path.stem for path in image_paths}
            if label_names != image_names:
                raise ValueError(
                    f"image/label mismatch in {key}: "
                    f"missing_labels={len(image_names-label_names)} missing_images={len(label_names-image_names)}"
                )

            for position, image_path in enumerate(image_paths, 1):
                source_counts[key]["input"] += 1
                payload = image_path.read_bytes()
                exact = hashlib.sha256(payload).hexdigest()
                duplicate_kind: str | None = "exact" if exact in exact_hashes else None
                image = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_COLOR)
                if image is None:
                    raise ValueError(f"unreadable image: {image_path}")
                if duplicate_kind is not None:
                    duplicates[duplicate_kind] += 1
                    source_counts[key]["duplicates"] += 1
                    continue

                output_split = (
                    sequence_splits[sequence_name(image_path.name)]
                    if source.source == "rf"
                    else source.output_split
                )
                labels, box_count = remap_labels(
                    source.labels / f"{image_path.stem}.txt", source.class_names
                )
                safe_stem = "".join(char if char.isalnum() or char in "-_" else "_" for char in image_path.stem)
                output_stem = f"{source.source}_{safe_stem}_{exact[:10]}"
                image_output = building / "images" / output_split
                label_output = building / "labels" / output_split
                destination_image = image_output / f"{output_stem}{image_path.suffix.lower()}"
                destination_label = label_output / f"{output_stem}.txt"
                link_or_copy(image_path, destination_image)
                destination_label.write_text(labels, encoding="utf-8")

                exact_hashes[exact] = len(exact_hashes)
                source_counts[key]["kept"] += 1
                split_counts[output_split]["images"] += 1
                split_counts[output_split]["boxes"] += box_count
                records.append({
                    "source": source.source,
                    "source_split": source.source_split,
                    "source_file": image_path.name,
                    "output_split": output_split,
                    "output_file": destination_image.name,
                    "sha256": exact,
                })
                if position % 500 == 0:
                    print(f"{key}: processed {position}/{len(image_paths)}", flush=True)

        # The staging directory is renamed atomically after validation, so YAML
        # must point at the final path rather than the temporary .building path.
        root = output.resolve().as_posix()
        common = (
            f"path: {root}\n"
            "train: images/train\n"
            "val: images/val\n"
            "names:\n  0: forklift\n  1: person\n"
        )
        (building / "dataset.yaml").write_text(
            common + "test: images/test\n", encoding="utf-8"
        )
        (building / "external_test.yaml").write_text(
            common + "test: images/external_test\n", encoding="utf-8"
        )
        manifest = {
            "classes": list(TARGET_CLASSES),
            "policy": {
                "test": "original Hugging Face test set; never used for train/val",
                "external_test": "one complete Roboflow source video; never used for train/val",
                "split_strategy": (
                    "Hugging Face splits are preserved. Roboflow frames are grouped by source "
                    "video and whole videos are assigned near 70/20/10 to prevent adjacent-frame leakage."
                ),
                "deduplication": "exact SHA-256 duplicates are removed globally",
            },
            "roboflow_sequences": {
                name: {"images": sequence_counts[name], "assigned_split": sequence_splits[name]}
                for name in sorted(sequence_counts)
            },
            "splits": split_counts,
            "sources": source_counts,
            "duplicates_removed": duplicates,
            "records": records,
        }
        (building / "merge_manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        building.rename(output)
        return manifest
    except Exception:
        # Keep the partial .building directory for diagnosis; never replace output.
        raise


def main() -> None:
    project_root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=project_root / "datasets/person_forklift_yolo")
    parser.add_argument("--roboflow", type=Path, default=project_root / "datasets/source/roboflow-forklift-v2")
    parser.add_argument("--output", type=Path, default=project_root / "datasets/person_forklift_combined")
    args = parser.parse_args()
    manifest = merge(args.base, args.roboflow, args.output)
    print(json.dumps({
        "splits": manifest["splits"],
        "duplicates_removed": manifest["duplicates_removed"],
    }, indent=2))
    print(f"combined dataset: {args.output.resolve()}")


if __name__ == "__main__":
    main()
