# Drum false positives and first Fall gates — 2026-10-05

Camera1's approved verified input is now persisted credential-free. Existing same-origin/camera1 auth is referenced at runtime only. Camera2 is a disabled/empty-input draft awaiting a verified full source and own auth reference; no connection is attempted.

Two existing original camera1 snapshots were inferred and visually inspected; no new capture was needed. Seven person-box crops were extracted, confidence 0.257–0.561 and height 69–299 source pixels. Five crops visibly contain drums/containers, including the left blue drum and right blue container. Other crops and all full-frame human GT remain pending review. Hard-negative preparation is at analysis/drum_person_diagnostic_20261005_run2/review_manifest.json and candidate_sheet.jpg. No automatic empty YOLO labels were written, no training occurred, no external-test leakage, ROI mask, threshold increase or pose-based removal of primary person detections was applied. Small-person recall and actual false-positive reduction after retraining cannot be measured until the reviewed candidate set and a detector change exist.

The current deployment ONNX has a fixed 320x320 input. A diagnostic 640 input failed; this is distinct from earlier PyTorch/checkpoint 640 experiments. The adapter now rejects a mismatched static ONNX input at construction, before camera streaming/worker inference, with regression coverage. No re-export, weight change or operating input-size change occurred.

Subject-1 actual-frame diagnostics at analysis/public_pose_stage_diagnostic_20261005 include raw end-to-end 300x57 pose rows, letterbox ratio/padding, decoded joints, object/pose boxes, association IoUs, selection, and before/after classifier histories. Overlays were visually inspected: green joints/pose boxes align with the body, including lying; primary red person boxes disappear after falling. No raw-coordinate/letterbox/class-order mismatch was found in these frames.

| Development clip | Judged frames | No primary person | Pose exists without primary person | Selected / associated |
|---|---:|---:|---:|---:|
| ADL11 | 47 | 0 | 0 | 12 / 12 |
| ADL15 | 36 | 0 | 0 | 9 / 9 |
| Fall03 | 30 | 14 | 13 | 4 / 3 |
| Fall05 | 30 | 18 | 18 | 5 / 5 |

31/32 missing-primary-person frames still have positive pose detections. Thus primary person gating prevents most post-fall pose processing. Among the four development clips, 82 person observations were intentionally not probed by the periodic selector and one selected candidate failed association; these must be distinguished from an evaluated Unknown. The earlier 684 Unknown total also includes this non-probed category, not 684 failed pose-model inferences.

Cached real-pose isolation removes the primary-person gate and gives one continuous pose track per clip, but still no confirmed Fall. Dense probes improve ADL15 Bending from 0 to 3 observations without changing geometry thresholds, yet Fall05 still fails. At t=2.2083s, measured hip descent is 1.3632 baseline lengths/s (threshold 1), but foot drift is 0.3413 (limit 0.25). The foot-drift gate deletes the baseline before later support-axis rotation. Original periodic processing already deletes it at t=1.8081 (foot drift 0.4524). After the calibration window closes at 0.8s, reference reacquisition is prohibited; later frames are necessarily Unknown even with good pose. Fall03 starts seated with no supplied upright reference and is unsupported by this calibration method; it remains a miss in the six-fall diagnostic, not excluded to improve statistics.

This is a concrete input/specification problem, not evidence that looser scores solve Fall: independent positive Pose proposals/continuous tracking and a verified scene-motion reference are needed before foot motion can be treated as body motion rather than invalidated camera/reference motion. The existing foot-drift, fast-squat/bending protection and two-second lying confirmation have not been weakened. No real alarm is enabled. Current Fall remains 0/6 on already inspected diagnostic material; this is not a new independent acceptance set or a validated detector.
