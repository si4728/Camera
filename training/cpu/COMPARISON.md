# Offline person accuracy / CPU comparison

Run from the project root using the existing runtime Python. PyTorch export and
parity run in the separate existing training environment; no installs are made.

```powershell
..\Scripts\python.exe -B training\cpu\compare_person_candidates.py `
  --output analysis\comparison_new_run --threads 4 --warmup 10 --repeats 2
```

The output directory must be new. Existing analysis, deployment models, dataset,
checkpoint, security configuration and server runtime code are not overwritten.
`rerun.ps1` generated in the output repeats the arguments with a fresh timestamp.
Supply `--model-640 path.onnx` to evaluate a pre-existing fixed 640 candidate.
Without it, a copy of the existing 320-trained checkpoint is exported locally at
640 into the new run directory. This does not constitute 640 retraining.

Artifacts: `summary.json`, Korean `REPORT.md`, `latency_samples.csv`, per-candidate
person prediction and failure CSVs, exported candidate, PyTorch/ONNX parity
inputs/outputs, and worker log. Summary records hashes of model/checkpoint,
dataset image/label content, and evaluation/detector source files. Missing or
malformed labels and unreadable images fail the run instead of being skipped.

All candidates use RGB float32 /255, gray-114 centered square letterbox,
class-specific NMS IoU 0.45 and the existing detector. Accuracy uses confidence
floor 0.001 and sweeps 0.10–0.50 after NMS, reproducing the existing analyzer.
Latency separately runs actual confidence 0.25 and 0.40. Tiling uses existing
20%-overlap 2x2 JPEG crop inference plus global class-specific NMS.

Matching is the existing analyzer's greedy descending positive-IoU one-to-one
matching, with TP IoU >=0.50. Each missed GT counts FN and each non-TP prediction
counts FP. The diagnostic strict-FN/low-IoU split is <0.10 / [0.10,0.50).
Size is always GT height at full-frame **320 letterbox**, independent of candidate:
tiny <16px; small [16,32); combined small <32. Subset recall counts its GTs; subset
FP classifies unmatched predictions by their predicted height at the same 320
reference, after matching against all GT. Thus subset precision is a size-stratified
prediction statistic, not a separate independent-subset evaluation.

Timing includes JPEG decode, preprocessing, ONNX and NMS (including tile encoding
and merging). File reads, capture, tracking, events and Web are excluded. Warmups
are discarded; candidate/threshold order rotates by image and repeat. ORT intra-op
threads are explicit, inter-op=1, sequential; OpenCV=1. Serial images/second is
not measured multi-channel capacity. CPU model/core inventory remains unavailable
because access was denied; do not probe it again.

Parity uses evenly spaced real images, the exact detector's RGB letterbox tensor,
fused CPU PyTorch raw outputs and ONNX raw outputs, with atol=rtol=0.001. It checks
export consistency; it does not independently verify Ultralytics preprocessing or
NMS. Export/parity failure is reported separately and does not fabricate a 640
result. All person GTs in the current external split belong to one sequence;
threshold selection on this split needs independent-sequence validation.

Tests:

```powershell
..\Scripts\python.exe -B -m unittest discover -s tests -v
```

For one-command regression → export/parity → full evaluation → evidence gates:

```powershell
..\Scripts\python.exe -B training\cpu\validate_offline_comparison.py `
  --output analysis\comparison_next_run --threads 4 --warmup 10 --repeats 2
```

After comparison, the orchestrator audits encoded-file/known-video sequence
leakage across train/val/test/external_test and measures threads 1/2/4 on 64
development (`val`) images; all external_test images remain outside tuning.
`--skip-cpu-tuning` explicitly omits this additional finite benchmark when needed.
The orchestrator stops on test/comparison/tuning failure, preserves logs and partial
artifacts, and returns a nonzero exit code if a requested candidate/parity is
missing, historical counts differ, hashes change, or GT/timing accounting fails.
It deliberately does not invent product acceptance thresholds. To validate an
existing completed run without rerunning inference:

```powershell
..\Scripts\python.exe -B training\cpu\validate_offline_comparison.py `
  --verify-existing analysis\comparison_20261005_run2
```

The already completed development CPU run can be repeated independently:

```powershell
..\Scripts\python.exe -B training\cpu\audit_and_tune_cpu.py `
  --comparison analysis\comparison_20261005_run2 `
  --output analysis\cpu_tuning_new_run --samples 64 --warmup 10 --repeats 2
```

Recommendations are experimental, limited to measured thread settings, and
never applied to the operating server automatically. Prediction equivalence
against four threads is checked on the development timing sample. Hash audit
does not rule out transformed/re-encoded/perceptual duplicates.
