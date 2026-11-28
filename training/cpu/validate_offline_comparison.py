"""Run tests, compare offline candidates, then enforce evidence consistency gates."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from compare_person_candidates import ROOT, sha256


def verify(output: Path) -> dict:
    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    issues = []
    expected = {"full_320", "tiled_320_2x2", "full_640_same_weights"}
    if set(summary["candidates"]) != expected:
        issues.append("One or more requested candidates are missing")
    if summary["parity"]["status"] != "passed":
        issues.append("PyTorch/ONNX parity did not pass")
    if summary["blockers"]:
        issues.extend(summary["blockers"])
    reproduction = summary["historical_reproduction"]
    if set(reproduction) != {"full_320", "tiled_320_2x2"} or not all(r["counts_match"] for r in reproduction.values()):
        issues.append("Historical count reproduction missing or differs; investigate before accepting")
    for name, candidate in summary["candidates"].items():
        if sha256(Path(candidate["model"])) != candidate["sha256"]:
            issues.append(f"Model hash changed: {name}")
        for threshold, metrics in candidate["accuracy"].items():
            if metrics["all"]["tp"] + metrics["all"]["fn"] != summary["dataset"]["persons"]:
                issues.append(f"GT accounting mismatch: {name} {threshold}")
            if metrics["small_lt32"]["tp"] + metrics["small_lt32"]["fn"] != sum(summary["dataset"]["gt_size_counts"].get(k, 0) for k in ("tiny_lt16", "small_16_32")):
                issues.append(f"Small GT accounting mismatch: {name} {threshold}")
        for threshold, latency in candidate["latency"]["by_threshold"].items():
            if latency["samples"] != summary["dataset"]["images"] * summary["configuration"]["repeats"]:
                issues.append(f"Timing sample count mismatch: {name} {threshold}")
    checkpoint = summary["checkpoint"]
    if checkpoint and sha256(Path(checkpoint["path"])) != checkpoint["sha256"]:
        issues.append("Checkpoint hash changed")
    for reproduction_record in reproduction.values():
        if sha256(Path(reproduction_record["old_summary"])) != reproduction_record["old_summary_sha256"]:
            issues.append("Historical summary changed")
    source_dirs = [Path(__file__).parent, ROOT / "src/edge_vision"]
    for name, recorded_hash in summary["source_sha256"].items():
        path = next((directory / name for directory in source_dirs if (directory / name).is_file()), None)
        if path is None or sha256(path) != recorded_hash:
            issues.append(f"Evaluation source changed: {name}")
    return dict(status="passed" if not issues else "failed", issues=issues,
                scope="Offline evidence consistency only. No product accuracy threshold, deployment, hardware or multi-channel approval.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-existing", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--skip-cpu-tuning", action="store_true", help="Full-run budget override; core evidence gates still run")
    args, comparison_args = parser.parse_known_args()
    if args.verify_existing:
        if args.output or comparison_args:
            parser.error("--verify-existing cannot be combined with comparison arguments")
        output = args.verify_existing
    else:
        if args.output is None:
            parser.error("--output is required for a full run")
        output = args.output
        if output.exists():
            parser.error("output must not exist")
        # Preserve a test transcript even if tests fail before comparison begins.
        output.parent.mkdir(parents=True, exist_ok=True)
        test_log = output.with_name(output.name + "_tests.log")
        with test_log.open("x", encoding="utf-8") as stream:
            process = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"],
                                     cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT)
        if process.returncode:
            print(f"Unit tests failed: {test_log}")
            return process.returncode
        process = subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("compare_person_candidates.py")),
                                  "--output", str(output.resolve()), *comparison_args], cwd=ROOT)
        if process.returncode:
            print(f"Comparison failed; partial artifacts preserved at {output}")
            return process.returncode
        if not args.skip_cpu_tuning:
            process = subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("audit_and_tune_cpu.py")),
                                      "--comparison", str(output.resolve()), "--output", str((output / "development_cpu").resolve())], cwd=ROOT)
            if process.returncode:
                print(f"Development split audit/CPU tuning failed; partial artifacts preserved at {output}")
                return process.returncode
    result = verify(output)
    (output / "validation.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
