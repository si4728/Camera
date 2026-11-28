# GMDCSA24 small diagnostic — 2026-10-05

The previous LICENSE download failed under use_default with OS socket error 10013, not a reviewer policy rejection. A formal require_escalated download of the same official source succeeded. Commit: 5abac7693229900cf80f722e878fbb119211fc1c. Preserved original MIT LICENSE (copyright 2024 Ekram Alam), six CSV files and 12 MP4 clips: 19 files/76,674,456 bytes. Provenance and SHA256 are in data/public_video_smoke_gmdcsa24_20261005_approved/provenance.json. No NTU agreement/data or new model download occurred.

Subject 1's four clips are development diagnostics; Subjects 2/3's eight clips are held-out diagnostics. Existing thresholds were fixed; no training or tuning occurred. Explicit visually selected per-clip upright reference windows were supplied solely as experimental calibration inputs, not automatic action ground truth. This uses a calibration oracle and is not a blind field evaluation:

| Subject | Clip | Reference seconds |
|---|---|---|
| 1 | ADL 11 | 0–0.8 |
| 1 | ADL 15 | 0–0.5 |
| 1 | Fall 03 | none; starts seated |
| 1 | Fall 05 | 0–0.8 |
| 2 | ADL 04 | 0–0.4 |
| 2 | ADL 09 | 0–1.2 |
| 2 | Fall 07 | 0–0.3 |
| 2 | Fall 09 | 0–0.4 |
| 3 | ADL 05 | 0.7–1.8 |
| 3 | ADL 07 | 0–0.3 |
| 3 | Fall 03 | 0–0.6 |
| 3 | Fall 16 | 0–0.4 |

Contact sheets were visually inspected: chair sitting, forward bends, squats, falling transitions and post-fall lying are present. Source CSV categories do not form precise posture GT: Falling intervals include lying; Exercising/Standing intervals can contain torso bending. Subject 2 ADL04's source duration is 70s but decoded duration is approximately 7.84s. Subject 3 Fall16's CSV endpoint is 7s while decoded duration is approximately 6.08s. Original CSVs were retained unedited; no exact posture confusion matrix is claimed.

The local replay was corrected to use decoded presentation timestamps instead of frame-index/average-FPS timing. None of the 12 clips needed FPS fallback. Explicit reference windows also force pose probes during calibration so a short reference is not skipped by the ordinary one-second periodic probe. Regression covers timestamp preservation and this scheduling behavior; production defaults remain unchanged.

Decoded 2,214 frames; judged 391 frames at a requested 5 FPS. Tracked-person posture observations: Unknown 684, Standing 13, Walking 7, Bending 2; Sitting/Crouching/Falling/Lying 0. Counts are observations across tracks, not ground-truth frames. No confirmed Fall occurred in any of the six fall-positive clips. This fails the desired Fall-detection behavior on this small sample. Unknown includes absent periodic probes/ambiguous pose association, reference/calibration loss, ambiguous geometry and low-confidence joints; it must not be presented as a successful negative judgment.

Person detection is itself a bottleneck: development Fall03 has no person in 14/30 judged frames; Fall05 in 18/30. Visual contact sheets show a body lying in the scene in late frames. Multiple person tracks/background forklift detections also occur in these home scenes. This is domain-shift diagnostic evidence, not a forklift or PPE accuracy score. No PPE ground-truth labels or Incorrect-wear labels are supplied by this dataset.

Actual local storage: 52 images, 159 records (ROI person 42, PPE 47, Fall Unknown 42, forklift 28); every event_id remains null. All model hashes and per-run source config hashes were unchanged. Recording dropped 22 queue inputs across two development Fall clips under unpaced offline replay; this is explicitly reported, and those recordings are not lossless. Judgment input is not deduplicated or dropped by that recording queue. No operating interface/device/alarm was invoked.

Results: analysis/public_video_judgment_20261005/summary.json and per-clip frames.jsonl/report.json. Visual inspection: analysis/public_video_decode_20261005/contact_sheet_1.jpg and contact_sheet_2.jpg. The next bounded development task is to separate missing lying-person detections, pose association/probe coverage and baseline/history loss before changing classification thresholds. Use development clips for changes and retain the subject-separated diagnostic comparison; do not call the current Fall pipeline validated.
