"""Repeatable offline accuracy and CPU latency comparison; never opens cameras."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

from analyze_person_failures import (
    Box, IMAGE_SUFFIXES, iou, load_labels, match_boxes, sequence_name, size_name,
)
from edge_vision.domain import Frame, utc_now
from edge_vision.object_detection import YoloObjectDetector
from edge_vision.tiled_detection import TiledYoloObjectDetector

ROOT = Path(__file__).resolve().parents[2]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def reference_size(box: Box, width: int, height: int) -> str:
    """Candidate-independent size: GT height under a 320 square letterbox."""
    return size_name((box.y2 - box.y1) * height * min(320 / width, 320 / height))


def counts_metrics(tp: int, fp: int, fn: int) -> dict:
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return dict(tp=tp, fp=fp, fn=fn, precision=precision, recall=recall,
                f1=2 * precision * recall / (precision + recall) if precision + recall else 0.0)


def validated_labels(path: Path):
    if not path.is_file():
        raise FileNotFoundError(path)
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        fields = line.split()
        if len(fields) != 5 or fields[0] not in {"0", "1"}:
            raise ValueError(f"invalid label {path}:{number}")
        values = np.asarray(list(map(float, fields[1:])))
        if not np.all(np.isfinite(values)) or np.any(values < 0) or np.any(values > 1) or np.any(values[2:] <= 0):
            raise ValueError(f"invalid label coordinates {path}:{number}")
    return load_labels(path)


def score_image(gt, predictions, width, height, threshold, match_iou=0.5):
    operating = [p for p in predictions if p[1] >= threshold]
    matches = match_boxes(gt, operating)
    good = {g: p for g, p in matches.items() if iou(gt[g], operating[p][0]) >= match_iou}
    used = set(good.values())
    result = {"all": counts_metrics(len(good), len(operating) - len(good), len(gt) - len(good))}
    for name in ("tiny_lt16", "small_16_32", "medium_32_64", "large_ge64", "small_lt32"):
        def belongs(box):
            size = reference_size(box, width, height)
            return size in {"tiny_lt16", "small_16_32"} if name == "small_lt32" else size == name
        indexes = {index for index, box in enumerate(gt) if belongs(box)}
        tp = len(indexes & good.keys())
        fp = sum(index not in used and belongs(box) for index, (box, _) in enumerate(operating))
        result[name] = counts_metrics(tp, fp, len(indexes) - tp)
    failures = []
    for index, box in enumerate(gt):
        if index in good:
            continue
        pred_index = matches.get(index)
        overlap = iou(box, operating[pred_index][0]) if pred_index is not None else 0.0
        failures.append(dict(person_index=index, status="fn" if overlap < .1 else "low_iou",
                             iou=overlap, size=reference_size(box, width, height)))
    return result, failures


def latency_stats(values):
    return dict(samples=len(values), mean_ms=float(np.mean(values)),
                p50_ms=float(np.percentile(values, 50)), p95_ms=float(np.percentile(values, 95)),
                p99_ms=float(np.percentile(values, 99)),
                serial_images_per_second=1000 / float(np.mean(values)))


class MeasuredDetector(YoloObjectDetector):
    def __init__(self, path, size, threads):
        super().__init__(path, confidence=.001, input_size=size, color_order="rgb")
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        self._session = ort.InferenceSession(str(path), sess_options=options,
                                             providers=["CPUExecutionProvider"])
        shape = self._session.get_inputs()[0].shape
        if shape != [1, 3, size, size]:
            raise ValueError(f"expected fixed input [1,3,{size},{size}], got {shape}")


def run_worker(args, *worker_args):
    process = subprocess.run([str(args.torch_python), "-B", str(Path(__file__).with_name("comparison_torch.py")),
                              *map(str, worker_args), "--threads", str(args.threads)],
                             capture_output=True, text=True, encoding="utf-8", errors="replace")
    with (args.output / "torch_worker.log").open("a", encoding="utf-8") as stream:
        stream.write(process.stdout + process.stderr)
    if process.returncode:
        raise RuntimeError(f"PyTorch worker exit {process.returncode}; see torch_worker.log")


def parity(args, detectors, images):
    tensors = {}
    selected = [images[i] for i in np.linspace(0, len(images) - 1, min(args.parity_samples, len(images)), dtype=int)]
    for name, detector in detectors.items():
        for index, path in enumerate(selected):
            tensors[f"{name}__{index}"] = detector._preprocess(cv2.imread(str(path)))[0]
    np.savez(args.output / "parity_inputs.npz", **tensors)
    run_worker(args, "parity", "--checkpoint", args.checkpoint, "--input", args.output / "parity_inputs.npz",
               "--output", args.output / "parity_torch.npz")
    rows = []
    with np.load(args.output / "parity_torch.npz") as torch_outputs:
        for name, detector in detectors.items():
            for index, path in enumerate(selected):
                key = f"{name}__{index}"
                expected = torch_outputs[key]
                actual = detector._session.run([detector._output_name], {detector._input_name: tensors[key]})[0]
                same_shape = actual.shape == expected.shape
                rows.append(dict(candidate=name, image=path.name, shape=list(actual.shape),
                                 max_abs_error=float(np.max(np.abs(actual - expected))) if same_shape else None,
                                 passed=bool(same_shape and np.allclose(actual, expected, rtol=1e-3, atol=1e-3))))
        versions = {k: str(torch_outputs[k]) for k in ("torch_version", "ultralytics_version")}
    return dict(status="passed" if all(r["passed"] for r in rows) else "failed", rtol=.001, atol=.001,
                scope="Same RGB letterbox tensor; fused PyTorch raw output vs ONNX, before shared NMS. Not independent Ultralytics preprocessing/NMS parity.",
                samples=rows, **versions)


def write_report(args, summary):
    lines = ["# 작은 사람 검출 / CPU 오프라인 비교", "", f"생성: {summary['created_at']}", "",
             "CPU 모델·코어: 권한 제한으로 확인하지 못함. 하드웨어 조회 재시도 없음.", "",
             f"데이터: {summary['dataset']['images']}장, 사람 {summary['dataset']['persons']}개. "
             f"ORT intra-op {args.threads}, inter-op 1, sequential; OpenCV 1 thread. 워밍업 후보당 {args.warmup}회, 측정 반복 {args.repeats}회.", "",
             "작은 사람: 원본 GT 높이를 **320×320 letterbox 기준**으로 환산해 <32px; tiny <16px. 640/타일도 같은 GT 분류 사용.",
             "동일 클래스 양의 IoU를 내림차순으로 greedy 1:1 매칭; TP IoU≥0.50. 미달 GT는 FN, 미달 예측은 FP. 분석용 strict FN은 IoU<0.10, low-IoU는 0.10≤IoU<0.50.",
             "하위집합 precision의 FP는 전체 GT 매칭 후 미매칭 예측을 같은 320 기준 예측 높이로 분류한 값이다. GT 집합 recall과 함께 해석해야 한다.", "",
             "|후보|conf|P|R|TP|FP|FN|작은 사람 R|작은 사람 FP|p50 ms|p95 ms|순차 img/s|",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for name, candidate in summary["candidates"].items():
        for threshold, scores in candidate["accuracy"].items():
            if threshold not in {"0.25", "0.40"}:
                continue
            a, small, t = scores["all"], scores["small_lt32"], candidate["latency"]["by_threshold"][threshold]
            lines.append(f"|{name}|{threshold}|{a['precision']:.3f}|{a['recall']:.3f}|{a['tp']}|{a['fp']}|{a['fn']}|{small['recall']:.3f}|{small['fp']}|{t['p50_ms']:.1f}|{t['p95_ms']:.1f}|{t['serial_images_per_second']:.1f}|")
    lines += ["", "정확도는 confidence floor 0.001에서 NMS 후 threshold sweep; 속도는 각 operating threshold 0.25/0.40로 실제 infer를 별도 실행한 측정이다.",
              "속도 범위: 메모리에 읽은 JPEG → decode → RGB letterbox → CPU ONNX → NMS. 타일은 crop JPEG 재인코딩·4회 decode/추론·전역 NMS 포함. 디스크 읽기, 카메라 수신, 추적/이벤트/Web 제외.",
              "후보·threshold 실행 순서를 이미지/반복별 회전. batch=1, 동시 추론 없음. 순차 img/s는 4/8채널 용량 또는 종단 간 지연을 보장하지 않는다.",
              "640 후보는 **320으로 학습된 같은 체크포인트를 640 입력으로 export**한 실험이며 640 재학습 모델이 아니다.",
              "외부 시험의 모든 사람 GT는 단일 영상 시퀀스에 속한다. 이 시험에서 threshold를 고른 결과는 독립 검증이 아니므로 별도 시퀀스로 확인해야 한다.", "",
              f"PyTorch/ONNX parity: {summary['parity']['status']} (동일 전처리 tensor raw output, rtol/atol=0.001). 상세는 summary.json.",
              "", "## 기존 결과 재현", "", "```json", json.dumps(summary["historical_reproduction"], ensure_ascii=False, indent=2), "```",
              "", "## 모델·환경·재실행", "", "모델/체크포인트 SHA-256, 데이터 content hash, 라이브러리 버전, 상세 크기별 지표 및 실패 CSV는 summary.json과 후보별 디렉터리에 저장.",
              "`rerun.ps1`은 동일 인수와 새 타임스탬프 출력 경로로 재실행한다. 기존 출력 디렉터리는 덮어쓰지 않는다.", ""]
    if summary["blockers"]:
        lines += ["## 미실행/제한", "", *summary["blockers"]]
    (args.output / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-root", type=Path, default=ROOT / "datasets/person_forklift_combined")
    parser.add_argument("--split", default="external_test")
    parser.add_argument("--model", type=Path, default=ROOT / "models/person_forklift_combined.onnx")
    parser.add_argument("--checkpoint", type=Path, default=ROOT / "training/cpu/runs/person_forklift_combined/weights/best.pt")
    parser.add_argument("--torch-python", type=Path, default=ROOT / "training/cpu/.venv-cpu/Scripts/python.exe")
    parser.add_argument("--model-640", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--warmup", type=int, default=10)
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--parity-samples", type=int, default=8)
    args = parser.parse_args()
    if min(args.threads, args.warmup, args.repeats, args.parity_samples) < 1:
        parser.error("threads, warmup, repeats and parity-samples must be positive")
    images = sorted(p for p in (args.dataset_root / "images" / args.split).iterdir() if p.suffix.lower() in IMAGE_SUFFIXES)
    if not images:
        parser.error("no images")
    args.output.mkdir(parents=True, exist_ok=False)
    cv2.setNumThreads(1)
    blockers = []
    model640 = args.model_640
    if model640 is None:
        try:
            export_dir = args.output / "export_640"
            export_dir.mkdir()
            copied = export_dir / "best.pt"
            shutil.copy2(args.checkpoint, copied)
            run_worker(args, "export", "--checkpoint", copied)
            model640 = copied.with_suffix(".onnx")
            if not model640.exists():
                raise FileNotFoundError(model640)
        except Exception as exc:
            blockers.append(f"640 export not run/completed: {exc}")
            model640 = None
    bases = {"full_320": MeasuredDetector(args.model, 320, args.threads)}
    if model640:
        try:
            bases["full_640_same_weights"] = MeasuredDetector(model640, 640, args.threads)
        except Exception as exc:
            blockers.append(f"640 candidate not evaluated: {exc}")
    try:
        parity_result = parity(args, bases, images)
    except Exception as exc:
        parity_result = dict(status="not_completed", reason=str(exc))
        blockers.append(f"PyTorch parity: {exc}")
    specs = {"full_320": (bases["full_320"], bases["full_320"]),
             "tiled_320_2x2": (TiledYoloObjectDetector(bases["full_320"], overlap=.2), bases["full_320"])}
    if "full_640_same_weights" in bases:
        specs["full_640_same_weights"] = (bases["full_640_same_weights"], bases["full_640_same_weights"])
    thresholds = (.10, .15, .20, .25, .30, .40, .50)
    totals = {name: {t: {s: Counter() for s in ("all", "tiny_lt16", "small_16_32", "medium_32_64", "large_ge64", "small_lt32")} for t in thresholds} for name in specs}
    failures = {name: [] for name in specs}
    prediction_rows = {name: [] for name in specs}
    latencies = {name: {t: [] for t in (.25, .40)} for name in specs}
    timing_rows = []
    dataset_hash = hashlib.sha256()
    persons = instances = 0
    sizes, sequences = Counter(), Counter()
    first = images[0]
    first_image = cv2.imread(str(first))
    if first_image is None:
        raise ValueError(f"undecodable image: {first}")
    frame = Frame("offline", 0, utc_now(), first.read_bytes(), first_image.shape[1], first_image.shape[0], "jpeg")
    for name, (detector, base) in specs.items():
        for operating_threshold in (.001, .25, .40):
            base.confidence = operating_threshold
            for _ in range(args.warmup):
                detector.infer(frame)
        print(f"warmup completed: {name}", flush=True)
    for image_index, path in enumerate(images):
        payload = path.read_bytes()
        decoded = cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_COLOR)
        if decoded is None:
            raise ValueError(f"undecodable image: {path}")
        height, width = decoded.shape[:2]
        label_path = args.dataset_root / "labels" / args.split / f"{path.stem}.txt"
        labels = validated_labels(label_path)
        gt = labels[1]
        persons += len(gt)
        instances += sum(len(boxes) for boxes in labels.values())
        sizes.update(reference_size(box, width, height) for box in gt)
        sequences[sequence_name(path.name)] += len(gt)
        for content in (path.name.encode(), payload, label_path.read_bytes()):
            dataset_hash.update(len(content).to_bytes(8, "little"))
            dataset_hash.update(content)
        frame = Frame("offline", image_index, utc_now(), payload, width, height, "jpeg")
        for name, (detector, base) in specs.items():
            base.confidence = .001
            detections = detector.infer(frame)
            predictions = [(Box(d.box.x1, d.box.y1, d.box.x2, d.box.y2), d.confidence) for d in detections if d.class_name == "person"]
            prediction_rows[name].extend(dict(image=path.name, confidence=score, x1=box.x1, y1=box.y1, x2=box.x2, y2=box.y2) for box, score in predictions)
            for threshold in thresholds:
                scores, failed = score_image(gt, predictions, width, height, threshold)
                for size, counts in scores.items():
                    totals[name][threshold][size].update({k: counts[k] for k in ("tp", "fp", "fn")})
                if threshold == .25:
                    failures[name].extend(dict(image=path.name, **row) for row in failed)
        jobs = [(name, threshold) for name in specs for threshold in (.25, .40)]
        for repeat in range(args.repeats):
            offset = (image_index + repeat) % len(jobs)
            for name, threshold in jobs[offset:] + jobs[:offset]:
                detector, base = specs[name]
                base.confidence = threshold
                start = time.perf_counter_ns()
                detector.infer(frame)
                duration = (time.perf_counter_ns() - start) / 1e6
                latencies[name][threshold].append(duration)
                timing_rows.append(dict(image=path.name, candidate=name, confidence=threshold, repeat=repeat, ms=duration))
        if (image_index + 1) % 50 == 0 or image_index + 1 == len(images):
            print(f"evaluated {image_index + 1}/{len(images)}", flush=True)
    candidates = {}
    reproduction = {}
    for name, (_, base) in specs.items():
        accuracy = {f"{t:.2f}": {size: counts_metrics(**dict(counts)) for size, counts in metrics.items()} for t, metrics in totals[name].items()}
        candidates[name] = dict(model=str(base.model_path.resolve()), sha256=sha256(base.model_path), input_size=base.input_size,
                                onnx_input=base._session.get_inputs()[0].shape, providers=base._session.get_providers(),
                                preprocess=base.descriptor.preprocess_version, nms=.45, tile_overlap=.2 if name.startswith("tiled") else None,
                                accuracy=accuracy, latency=dict(by_threshold={f"{t:.2f}": latency_stats(v) for t, v in latencies[name].items()}))
        directory = args.output / name
        directory.mkdir()
        with (directory / "person_predictions_floor0001.csv").open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=["image", "confidence", "x1", "y1", "x2", "y2"])
            writer.writeheader()
            writer.writerows(prediction_rows[name])
        with (directory / "failure_cases_conf025.csv").open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=["image", "person_index", "status", "iou", "size"])
            writer.writeheader()
            writer.writerows(failures[name])
        old_name = {"full_320": "person_failure_external_test", "tiled_320_2x2": "person_failure_external_test_tiled_2x2"}.get(name)
        if old_name:
            old_path = ROOT / "analysis" / old_name / "summary.json"
            if old_path.exists():
                old = json.loads(old_path.read_text())
                historical = old["confidence_breakdown_at_iou_0_50"]["0.25"]
                new = accuracy["0.25"]["all"]
                reproduction[name] = dict(old_summary=str(old_path), old_summary_sha256=sha256(old_path),
                                          counts_match=all(new[k] == historical[k] for k in ("tp", "fp", "fn")),
                                          old_counts={k: historical[k] for k in ("tp", "fp", "fn")}, new_counts={k: new[k] for k in ("tp", "fp", "fn")},
                                          strict_status_counts=dict(Counter(row["status"] for row in failures[name])))
    summary = dict(created_at=datetime.now(timezone.utc).isoformat(), command=sys.argv,
                   source_sha256={p.name: sha256(p) for p in (Path(__file__), Path(__file__).with_name("comparison_torch.py"), Path(__file__).with_name("analyze_person_failures.py"), ROOT / "src/edge_vision/object_detection.py", ROOT / "src/edge_vision/tiled_detection.py")},
                   hardware="CPU model/core count not inspected: permission denied; no retry",
                   environment=dict(python=sys.version, os=platform.system(), ort=ort.__version__, numpy=np.__version__, opencv=cv2.__version__),
                   configuration=dict(threads=args.threads, inter_op_threads=1, execution="sequential", opencv_threads=1, batch=1,
                                      warmup_per_candidate_per_threshold=args.warmup, repeats=args.repeats, inference_floor=.001,
                                      confidence_thresholds=thresholds, timing_thresholds=[.25, .40], nms=.45,
                                      matching="class-specific greedy descending positive IoU, one-to-one; TP IoU >= .50",
                                      size_reference="GT height after full-frame 320 letterbox; tiny <16px; small <32px"),
                   checkpoint=dict(path=str(args.checkpoint), sha256=sha256(args.checkpoint)) if args.checkpoint.exists() else None,
                   dataset=dict(path=str(args.dataset_root), split=args.split, images=len(images), persons=persons, instances=instances,
                                content_sha256=dataset_hash.hexdigest(), gt_size_counts=dict(sizes), person_sequence_counts=dict(sequences)),
                   candidates=candidates, parity=parity_result, historical_reproduction=reproduction, blockers=blockers)
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    with (args.output / "latency_samples.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=["image", "candidate", "confidence", "repeat", "ms"])
        writer.writeheader()
        writer.writerows(timing_rows)
    def quote(value):
        return "'" + str(value).replace("'", "''") + "'"
    command = "& " + quote(sys.executable) + " -B " + quote(Path(__file__).resolve())
    for key in ("dataset_root", "split", "model", "checkpoint", "torch_python", "threads", "warmup", "repeats", "parity_samples"):
        command += " --" + key.replace("_", "-") + " " + quote(getattr(args, key))
    if args.model_640:
        command += " --model-640 " + quote(args.model_640)
    command += " --output (Join-Path " + quote(args.output.parent.resolve()) + " ('comparison_' + (Get-Date -Format 'yyyyMMdd_HHmmss_fff')))"
    (args.output / "rerun.ps1").write_text(command + "\n", encoding="utf-8")
    write_report(args, summary)
    print(f"report: {args.output / 'REPORT.md'}", flush=True)


if __name__ == "__main__":
    main()
