"""Audit split leakage and tune explicit CPU threads on development images only."""
from __future__ import annotations

import argparse
import csv
import json
import time
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

from compare_person_candidates import (
    ROOT, IMAGE_SUFFIXES, MeasuredDetector, TiledYoloObjectDetector, Frame, utc_now,
    sha256, latency_stats, sequence_name,
)


def audit(root):
    by_hash = defaultdict(list)
    sequences = defaultdict(set)
    counts = {}
    for split in ("train", "val", "test", "external_test"):
        paths = sorted(p for p in (root / "images" / split).iterdir() if p.suffix.lower() in IMAGE_SUFFIXES)
        counts[split] = len(paths)
        for path in paths:
            by_hash[sha256(path)].append(dict(split=split, image=path.name))
            name = sequence_name(path.name)
            if name != "unknown":
                sequences[split].add(name)
    duplicates = [values for values in by_hash.values() if len({v["split"] for v in values}) > 1]
    intersections = {f"{a}__{b}": sorted(sequences[a] & sequences[b])
                     for a in counts for b in counts if a < b}
    return dict(image_counts=counts, cross_split_exact_duplicates=duplicates,
                known_sequence_intersections=intersections,
                limitation="Exact encoded-byte hashes and recognized RF video filenames only. Re-encodes, perceptual duplicates and unrecognized sequences are not ruled out.")


def detection_array(detections):
    rows = [(d.class_name, d.box.x1, d.box.y1, d.box.x2, d.box.y2, d.confidence) for d in detections]
    return sorted(rows)


def same_predictions(a, b):
    if len(a) != len(b):
        return False
    return all(x[0] == y[0] and np.allclose(x[1:], y[1:], rtol=1e-5, atol=1e-5) for x, y in zip(a, b))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comparison", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=64)
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--warmup", type=int, default=10)
    args = parser.parse_args()
    if min(args.samples, args.repeats, args.warmup) < 1:
        parser.error("samples, repeats, warmup must be positive")
    args.output.mkdir(parents=True, exist_ok=False)
    comparison = json.loads((args.comparison / "summary.json").read_text(encoding="utf-8"))
    root = Path(comparison["dataset"]["path"])
    audit_result = audit(root)
    (args.output / "split_audit.json").write_text(json.dumps(audit_result, indent=2), encoding="utf-8")
    if audit_result["cross_split_exact_duplicates"] or any(audit_result["known_sequence_intersections"].values()):
        raise RuntimeError("Cross-split duplicates/sequences found; inspect split_audit.json before tuning")
    images = sorted(p for p in (root / "images/val").iterdir() if p.suffix.lower() in IMAGE_SUFFIXES)
    selected = [images[i] for i in np.linspace(0, len(images) - 1, min(args.samples, len(images)), dtype=int)]
    frames = []
    for index, path in enumerate(selected):
        payload = path.read_bytes()
        decoded = cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_COLOR)
        if decoded is None:
            raise ValueError(path)
        frames.append(Frame("development", index, utc_now(), payload, decoded.shape[1], decoded.shape[0], "jpeg"))
    cv2.setNumThreads(1)
    specs, times, accuracy = {}, {}, {}
    for name, candidate in comparison["candidates"].items():
        path = Path(candidate["model"])
        if sha256(path) != candidate["sha256"]:
            raise ValueError(f"model changed: {name}")
        for threads in (1, 2, 4):
            base = MeasuredDetector(path, candidate["input_size"], threads)
            base.confidence = .25
            detector = TiledYoloObjectDetector(base, overlap=.2) if name.startswith("tiled") else base
            key = f"{name}__threads{threads}"
            specs[key] = detector
            times[key] = []
            accuracy[key] = []
            for _ in range(args.warmup):
                detector.infer(frames[0])
    print(f"split audit passed; timing {len(frames)} validation images, threads 1/2/4", flush=True)
    samples = []
    jobs = list(specs)
    for index, frame in enumerate(frames):
        for repeat in range(args.repeats):
            offset = (index + repeat) % len(jobs)
            for key in jobs[offset:] + jobs[:offset]:
                start = time.perf_counter_ns()
                result = specs[key].infer(frame)
                duration = (time.perf_counter_ns() - start) / 1e6
                times[key].append(duration)
                samples.append(dict(image=selected[index].name, candidate=key, repeat=repeat, ms=duration))
                if repeat == 0:
                    accuracy[key].append(detection_array(result))
        if (index + 1) % 16 == 0:
            print(f"development timing {index + 1}/{len(frames)}", flush=True)
    results, recommendations = {}, {}
    for name in comparison["candidates"]:
        baseline = accuracy[f"{name}__threads4"]
        for threads in (1, 2, 4):
            key = f"{name}__threads{threads}"
            results[key] = dict(**latency_stats(times[key]),
                               predictions_equal_to_threads4=all(same_predictions(a, b) for a, b in zip(accuracy[key], baseline)))
        eligible = [t for t in (1, 2, 4) if results[f"{name}__threads{t}"]["predictions_equal_to_threads4"]]
        best = min(eligible, key=lambda t: results[f"{name}__threads{t}"]["p95_ms"])
        recommendations[name] = best
    report = dict(comparison=str(args.comparison.resolve()), source_sha256=sha256(Path(__file__)),
                  hardware="Not inspected: permission restriction", split="val", samples=len(frames),
                  sample_selection="Evenly spaced sorted validation files; explicit finite development timing sample",
                  image_sha256={p.name: sha256(p) for p in selected}, confidence=.25, nms=.45,
                  thread_candidates=[1, 2, 4], inter_op=1, opencv_threads=1, warmup=args.warmup, repeats=args.repeats,
                  results=results, recommended_threads_by_candidate=recommendations,
                  limitation="Best p95 among tested thread counts on 64 development images; no multi-channel capacity, accuracy threshold selection, retraining, or production change.")
    (args.output / "cpu_tuning.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    with (args.output / "latency_samples.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=["image", "candidate", "repeat", "ms"])
        writer.writeheader()
        writer.writerows(samples)
    lines = ["# Development CPU thread comparison", "", "Validation 표본만 사용; external_test로 설정을 선택하지 않음.", "",
             "|Candidate|Threads|p50 ms|p95 ms|Serial img/s|Prediction parity with 4 threads|",
             "|---|---:|---:|---:|---:|---|"]
    for key, result in results.items():
        name, threads = key.split("__threads")
        lines.append(f"|{name}|{threads}|{result['p50_ms']:.1f}|{result['p95_ms']:.1f}|{result['serial_images_per_second']:.1f}|{result['predictions_equal_to_threads4']}|")
    lines += ["", "Recommended within measured candidates: " + json.dumps(recommendations), "", report["limitation"], "",
              "데이터 감사: encoded SHA-256 동일 이미지 및 알려진 영상 시퀀스의 split 간 중복 없음. 재인코딩·perceptual duplicate는 추가 검수가 필요함."]
    (args.output / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"report: {args.output / 'REPORT.md'}", flush=True)


if __name__ == "__main__":
    main()
