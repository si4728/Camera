from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from .labeling import LabelingStore


TRAINING_JOB_SCHEMA_VERSION = 1
MINIMUM_LABELED_IMAGES = 5


class IncrementalTrainingManager:
    """Builds immutable labeling snapshots and runs one bounded fine-tuning job at a time."""

    def __init__(
        self,
        project_root: Path,
        labeling_store: LabelingStore,
        *,
        process_factory: Callable[..., Any] = subprocess.Popen,
    ):
        self.project_root = Path(project_root).resolve()
        self.labeling_store = labeling_store
        self.jobs_root = self.project_root / "training" / "incremental" / "jobs"
        self.python = self.project_root / "training" / "cpu" / ".venv-cpu" / "Scripts" / "python.exe"
        self.trainer = self.project_root / "training" / "cpu" / "train_cpu.py"
        self.checkpoint = (
            self.project_root
            / "training"
            / "cpu"
            / "runs"
            / "person_forklift_combined"
            / "weights"
            / "best.pt"
        )
        self._process_factory = process_factory
        self._processes: dict[str, Any] = {}
        self._lock = threading.RLock()

    def summary(self) -> dict[str, Any]:
        with self._lock:
            labeled = self.labeling_store.captures("labeled")
            classes = self.labeling_store.classes()
            latest = self._latest_job()
            if latest is not None:
                latest = self._refresh(latest)
            return {
                "schema_version": TRAINING_JOB_SCHEMA_VERSION,
                "labeled_images": len(labeled),
                "minimum_labeled_images": MINIMUM_LABELED_IMAGES,
                "classes": classes,
                "class_order_compatible": classes[:2] == ["forklift", "person"],
                "checkpoint": str(self.checkpoint.relative_to(self.project_root)),
                "checkpoint_available": self.checkpoint.is_file(),
                "training_runtime_available": self.python.is_file() and self.trainer.is_file(),
                "latest_job": latest,
            }

    def start(self, options: dict[str, Any]) -> dict[str, Any]:
        epochs = self._bounded_int(options.get("epochs", 10), "epochs", 1, 100)
        batch = self._bounded_int(options.get("batch", 2), "batch", 1, 32)
        image_size = self._bounded_int(options.get("imgsz", 320), "imgsz", 320, 640)
        if image_size not in {320, 416, 512, 640}:
            raise ValueError("imgsz must be 320, 416, 512, or 640")
        device = options.get("device", "auto")
        if device not in {"auto", "cpu", "cuda", "cuda:0"}:
            raise ValueError("device must be auto, cpu, cuda, or cuda:0")
        with self._lock:
            active = self._active_job()
            if active is not None:
                raise RuntimeError(f"training job is already running: {active['job_id']}")
            classes = self.labeling_store.classes()
            if classes[:2] != ["forklift", "person"]:
                raise ValueError("existing checkpoint requires class order 0=forklift, 1=person")
            captures = self.labeling_store.captures("labeled")
            if len(captures) < MINIMUM_LABELED_IMAGES:
                raise ValueError(
                    f"at least {MINIMUM_LABELED_IMAGES} labeled images are required; got {len(captures)}"
                )
            if not self.checkpoint.is_file():
                raise FileNotFoundError("existing best.pt checkpoint is missing")
            if not self.python.is_file() or not self.trainer.is_file():
                raise FileNotFoundError("training runtime is not installed")
            job_id = uuid.uuid4().hex
            job_root = self.jobs_root / job_id
            data_yaml, counts = self._prepare_dataset(job_root, captures, classes)
            report = {
                "schema_version": TRAINING_JOB_SCHEMA_VERSION,
                "job_id": job_id,
                "status": "starting",
                "created_at": datetime.now(UTC).isoformat(),
                "classes": classes,
                "dataset": counts,
                "options": {"epochs": epochs, "batch": batch, "imgsz": image_size, "device": device},
                "base_checkpoint": str(self.checkpoint.relative_to(self.project_root)),
                "log": "training.log",
                "candidate_onnx": "candidate.onnx",
            }
            self._write_json(job_root / "job.json", report)
            command = [
                str(self.python),
                str(self.trainer),
                "--model", str(self.checkpoint),
                "--data-yaml", str(data_yaml),
                "--device", device,
                "--epochs", str(epochs),
                "--imgsz", str(image_size),
                "--batch", str(batch),
                "--name", "candidate",
                "--runs", str(job_root / "runs"),
                "--deploy-output", str(job_root / "candidate.onnx"),
                "--overwrite",
            ]
            log_path = job_root / "training.log"
            with log_path.open("wb") as log:
                process = self._process_factory(
                    command,
                    cwd=str(self.project_root),
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            self._processes[job_id] = process
            report.update(status="running", started_at=datetime.now(UTC).isoformat(), pid=process.pid)
            self._write_json(job_root / "job.json", report)
            return report

    def job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            report = self._read_job(job_id)
            return self._refresh(report)

    def log_tail(self, job_id: str, maximum_bytes: int = 24_000) -> str:
        report = self._read_job(job_id)
        path = self.jobs_root / report["job_id"] / "training.log"
        if not path.is_file():
            return ""
        with path.open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            size = stream.tell()
            stream.seek(max(0, size - maximum_bytes))
            return stream.read().decode("utf-8", errors="replace")

    def _prepare_dataset(
        self, job_root: Path, captures: list[dict[str, Any]], classes: list[str]
    ) -> tuple[Path, dict[str, int]]:
        ordered = sorted(
            captures,
            key=lambda item: hashlib.sha256(item["capture_id"].encode("ascii")).digest(),
        )
        validation_count = max(1, round(len(ordered) * 0.2))
        validation_ids = {item["capture_id"] for item in ordered[:validation_count]}
        counts = {"train": 0, "val": 0, "total": len(ordered)}
        dataset = job_root / "dataset"
        for capture in ordered:
            capture_id = capture["capture_id"]
            split = "val" if capture_id in validation_ids else "train"
            for box in capture.get("boxes", []):
                if box.get("class_name") not in classes:
                    raise ValueError(
                        f"capture {capture_id} uses a class missing from the current class list"
                    )
            image_target = dataset / "images" / split / f"{capture_id}.jpg"
            label_target = dataset / "labels" / split / f"{capture_id}.txt"
            image_target.parent.mkdir(parents=True, exist_ok=True)
            label_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.labeling_store.image_path(capture_id), image_target)
            lines = []
            for box in capture.get("boxes", []):
                width, height = box["x2"] - box["x1"], box["y2"] - box["y1"]
                center_x, center_y = box["x1"] + width / 2, box["y1"] + height / 2
                lines.append(
                    f"{classes.index(box['class_name'])} {center_x:.8f} {center_y:.8f} "
                    f"{width:.8f} {height:.8f}"
                )
            label_target.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
            counts[split] += 1
        yaml_path = dataset / "dataset.yaml"
        names = "".join(f"  {index}: {name}\n" for index, name in enumerate(classes))
        yaml_path.write_text(
            f"path: {dataset.resolve().as_posix()}\n"
            "train: images/train\nval: images/val\ntest: images/val\n"
            f"names:\n{names}",
            encoding="utf-8",
        )
        return yaml_path, counts

    def _active_job(self) -> dict[str, Any] | None:
        latest = self._latest_job()
        if latest is None:
            return None
        latest = self._refresh(latest)
        return latest if latest["status"] in {"starting", "running"} else None

    def _latest_job(self) -> dict[str, Any] | None:
        if not self.jobs_root.exists():
            return None
        paths = sorted(self.jobs_root.glob("*/job.json"), key=lambda path: path.stat().st_mtime, reverse=True)
        return json.loads(paths[0].read_text(encoding="utf-8")) if paths else None

    def _refresh(self, report: dict[str, Any]) -> dict[str, Any]:
        if report.get("status") not in {"starting", "running"}:
            return report
        process = self._processes.get(report["job_id"])
        if process is None:
            return report
        exit_code = process.poll()
        if exit_code is None:
            return report
        job_root = self.jobs_root / report["job_id"]
        deployment_report = job_root / "runs" / "candidate" / "deployment_report.json"
        candidate = job_root / "candidate.onnx"
        completed = exit_code == 0 and deployment_report.is_file() and candidate.is_file()
        report.update(
            status="completed" if completed else "failed",
            ended_at=datetime.now(UTC).isoformat(),
            exit_code=exit_code,
            deployment_report=(str(deployment_report.relative_to(job_root)) if deployment_report.is_file() else None),
            candidate_available=candidate.is_file(),
        )
        self._write_json(job_root / "job.json", report)
        self._processes.pop(report["job_id"], None)
        return report

    def _read_job(self, job_id: str) -> dict[str, Any]:
        try:
            normalized = uuid.UUID(job_id).hex
        except (ValueError, AttributeError) as exc:
            raise KeyError(job_id) from exc
        path = self.jobs_root / normalized / "job.json"
        if normalized != job_id or not path.is_file():
            raise KeyError(job_id)
        return json.loads(path.read_text(encoding="utf-8"))

    @staticmethod
    def _bounded_int(value: Any, name: str, minimum: int, maximum: int) -> int:
        if isinstance(value, bool):
            raise ValueError(f"{name} must be an integer")
        try:
            result = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{name} must be an integer") from exc
        if result < minimum or result > maximum:
            raise ValueError(f"{name} must be between {minimum} and {maximum}")
        return result

    @staticmethod
    def _write_json(path: Path, value: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(value, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
