"""Auto-selecting GPU/CPU forklift-person training, evaluation, and ONNX export."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from convert_coco_to_yolo import convert


def build_parser() -> argparse.ArgumentParser:
    project_root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="yolo11n.pt", help="pretrained model name or local .pt")
    parser.add_argument(
        "--device",
        default="auto",
        help="auto, cpu, cuda, or a CUDA device such as cuda:0 (default: auto)",
    )
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--imgsz", type=int, default=320, choices=(320, 416, 512, 640))
    parser.add_argument("--batch", type=int, default=4)
    parser.add_argument("--threads", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    parser.add_argument("--workers", type=int, default=0)
    parser.add_argument("--freeze", type=int, default=10, help="number of early layers to freeze; 0 disables")
    parser.add_argument("--patience", type=int, default=10)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--name", default="person_forklift_cpu")
    parser.add_argument("--source", type=Path, default=project_root / "datasets" / "person_forklift")
    parser.add_argument("--dataset", type=Path, default=project_root / "datasets" / "person_forklift_yolo")
    parser.add_argument(
        "--data-yaml",
        type=Path,
        help="use an already prepared YOLO dataset YAML instead of converting --source",
    )
    parser.add_argument(
        "--external-test-yaml",
        type=Path,
        help="optional second dataset YAML whose test split is evaluated after training",
    )
    parser.add_argument("--runs", type=Path, default=project_root / "training" / "cpu" / "runs")
    parser.add_argument(
        "--deploy-output", type=Path, default=project_root / "models" / "person_forklift_cpu.onnx"
    )
    parser.add_argument("--overwrite", action="store_true", help="replace an existing deploy ONNX")
    parser.add_argument("--check-only", action="store_true", help="validate runtime/data without training")
    parser.add_argument("--skip-test", action="store_true")
    parser.add_argument("--skip-export", action="store_true")
    return parser


def _positive(name: str, value: int) -> int:
    if value <= 0:
        raise ValueError(f"{name} must be greater than zero")
    return value


def resolve_device(torch_module: object, requested: str) -> str:
    value = requested.strip().lower()
    cuda = getattr(torch_module, "cuda")
    if value == "auto":
        return "cuda:0" if cuda.is_available() else "cpu"
    if value == "cpu":
        return "cpu"
    if value == "cuda":
        value = "cuda:0"
    if value.startswith("cuda:"):
        if not cuda.is_available():
            raise RuntimeError(
                "CUDA was requested but this PyTorch runtime cannot use it. "
                "Run setup_training.ps1 -Device Cuda or use --device cpu."
            )
        try:
            index = int(value.split(":", 1)[1])
        except ValueError as error:
            raise ValueError(f"invalid CUDA device: {requested}") from error
        if index < 0 or index >= cuda.device_count():
            raise ValueError(
                f"CUDA device {index} is unavailable; detected {cuda.device_count()} device(s)"
            )
        return value
    raise ValueError("--device must be auto, cpu, cuda, or cuda:N")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    _positive("epochs", args.epochs)
    _positive("batch", args.batch)
    _positive("threads", args.threads)
    if args.workers < 0 or args.freeze < 0 or args.patience < 0:
        raise ValueError("workers, freeze, and patience cannot be negative")

    if args.data_yaml:
        data_yaml = args.data_yaml.resolve()
        if not data_yaml.is_file():
            raise FileNotFoundError(data_yaml)
        summary: dict[str, object] = {"prepared_dataset": str(data_yaml)}
    else:
        summary = convert(args.source, args.dataset)
        data_yaml = args.dataset.resolve() / "dataset.yaml"
    external_test_yaml = args.external_test_yaml.resolve() if args.external_test_yaml else None
    if external_test_yaml is None:
        candidate = data_yaml.parent / "external_test.yaml"
        external_test_yaml = candidate if candidate.is_file() else None
    if external_test_yaml is not None and not external_test_yaml.is_file():
        raise FileNotFoundError(external_test_yaml)
    try:
        import torch
        import ultralytics
        from ultralytics import YOLO
        from ultralytics.data.utils import check_det_dataset
    except ImportError as error:
        raise RuntimeError(
            "CPU training packages are missing. Run training\\cpu\\setup_cpu_training.ps1 first."
        ) from error

    device = resolve_device(torch, args.device)
    if device == "cpu":
        torch.set_num_threads(args.threads)
        try:
            torch.set_num_interop_threads(max(1, min(4, args.threads // 2)))
        except RuntimeError:
            pass
    gpu_name = torch.cuda.get_device_name(int(device.split(":")[1])) if device.startswith("cuda:") else None
    print(
        f"runtime: python={sys.version.split()[0]} torch={torch.__version__} "
        f"ultralytics={ultralytics.__version__} threads={torch.get_num_threads()} "
        f"device={device}" + (f" gpu={gpu_name}" if gpu_name else "")
    )
    checked_dataset = check_det_dataset(str(data_yaml), autodownload=False)
    checked_names = checked_dataset.get("names", {})
    if isinstance(checked_names, dict):
        training_classes = [checked_names[index] for index in sorted(checked_names)]
    else:
        training_classes = list(checked_names)
    print(
        "dataset paths: "
        f"train={checked_dataset.get('train')} val={checked_dataset.get('val')} "
        f"test={checked_dataset.get('test')}"
    )
    if external_test_yaml is not None:
        checked_external = check_det_dataset(str(external_test_yaml), autodownload=False)
        print(f"external test path: {checked_external.get('test')}")
    print(f"dataset: {summary}")
    if args.check_only:
        print("check complete; training was not started")
        return 0

    run_root = args.runs.resolve()
    run_root.mkdir(parents=True, exist_ok=True)
    model = YOLO(args.model)
    model.train(
        data=str(data_yaml),
        device=device,
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        workers=args.workers,
        freeze=args.freeze,
        patience=args.patience,
        amp=device.startswith("cuda:"),
        cache=False,
        pretrained=True,
        deterministic=True,
        seed=args.seed,
        project=str(run_root),
        name=args.name,
        exist_ok=False,
        plots=True,
        verbose=True,
    )
    save_dir = Path(model.trainer.save_dir)
    best_pt = save_dir / "weights" / "best.pt"
    if not best_pt.is_file():
        raise RuntimeError(f"training completed without best checkpoint: {best_pt}")

    best_model = YOLO(str(best_pt))
    metrics: dict[str, object] = {}
    external_metrics: dict[str, object] = {}
    if not args.skip_test:
        validation = best_model.val(
            data=str(data_yaml),
            split="test",
            device=device,
            imgsz=args.imgsz,
            batch=args.batch,
            workers=args.workers,
            plots=True,
        )
        metrics = {
            "map50_95": float(validation.box.map),
            "map50": float(validation.box.map50),
            "map75": float(validation.box.map75),
            "per_class_map50_95": [float(value) for value in validation.box.maps],
        }
        if external_test_yaml is not None:
            external_validation = best_model.val(
                data=str(external_test_yaml),
                split="test",
                device=device,
                imgsz=args.imgsz,
                batch=args.batch,
                workers=args.workers,
                plots=True,
            )
            external_metrics = {
                "map50_95": float(external_validation.box.map),
                "map50": float(external_validation.box.map50),
                "map75": float(external_validation.box.map75),
                "per_class_map50_95": [float(value) for value in external_validation.box.maps],
            }

    deployed_onnx: str | None = None
    if not args.skip_export:
        exported = Path(
            best_model.export(
                format="onnx",
                device=device,
                imgsz=args.imgsz,
                batch=1,
                dynamic=False,
                simplify=False,
                opset=17,
                nms=False,
            )
        )
        deploy_output = args.deploy_output.resolve()
        if deploy_output.exists() and not args.overwrite:
            raise FileExistsError(
                f"deploy model already exists: {deploy_output}; use --overwrite to replace it"
            )
        deploy_output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(exported, deploy_output)
        deployed_onnx = str(deploy_output)

    report = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "device": device,
        "gpu": gpu_name,
        "classes": training_classes,
        "model": args.model,
        "epochs": args.epochs,
        "imgsz": args.imgsz,
        "batch": args.batch,
        "best_checkpoint": str(best_pt.resolve()),
        "onnx": deployed_onnx,
        "data_yaml": str(data_yaml),
        "test_metrics": metrics,
        "external_test_metrics": external_metrics,
    }
    report_path = save_dir / "deployment_report.json"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"report: {report_path}")
    if deployed_onnx:
        print(f"deploy model: {deployed_onnx}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
