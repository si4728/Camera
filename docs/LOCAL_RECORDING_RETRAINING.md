# Actual video and local evidence training service

Two independent foreground Windows processes are implemented. No Windows service registration, credential change, firewall change, external destination, or automatic deployment is required. The operating analysis process was not restarted during implementation. Config changes take effect on its next user-controlled launch.

## Launch from CMD

In the first CMD window:

```cmd
cd /d C:\access\Camera\ai-edge-server
scripts\start_training_receiver.cmd
```

Open **http://127.0.0.1:8091** for review. In the second CMD window, at the next planned analysis launch (do not run a second copy alongside the existing server):

```cmd
cd /d C:\access\Camera\ai-edge-server
scripts\start_analysis.cmd
```

Equivalent commands:

```cmd
..\Scripts\python.exe -B -m edge_vision.training_receiver --root data\training_receiver --port 8091
..\Scripts\python.exe -B -m edge_vision.server --config config\cameras.json --port 8080
```

Ctrl+C stops either foreground process. The receiver always binds to **127.0.0.1**; there is no host/external URL setting. Both receiver and sender must use the same port if changed. No camera URL or credential should be added to the launch command.

## Recording

`config/cameras.json` now enables recording for camera1/2/3 at their next launch. `video_recording.defaults` and `video_recording.cameras.<camera-id>` retain per-camera settings, 300-second segments, nominal 30 FPS, and a bounded 32-frame asynchronous input queue. `output_format: "mp4"` selects incremental OpenCV MPEG-4 Part 2 (`mp4v`) output with no new runtime dependency. `"reference"` explicitly selects the old journal-only mode.

Each unique camera/segment directory under `data/video_recordings` contains:

- `video.mp4`: finalized, conventional playable video; written incrementally through `video.partial.mp4` while active.
- `index.json`: v1 source timestamps, frame sequence references, exact source duration, video frame count/FPS/playback duration and timing quantization.
- `journal.jsonl` and original JPEG assets: retained for previous readers and exact source-time recovery.

Odd source dimensions are padded to the next even dimension for the MP4 encoder; source dimensions and padding are explicit in the index. Status retains the most recent 128 segment paths/discontinuities to keep long-running API responses bounded; older files remain on disk.

Similar frames compare against the last stored frame, so cumulative gradual motion becomes a new frame. Repeated video frames retain elapsed time; the MP4 codec compresses repeated imagery. This does not suppress or remove inference frames. MP4 uses a fixed frame rate; playback duration rounds upward by less than one frame per segment. Source changes faster than the configured recording FPS may share a playback slot; exact accepted timestamps remain in the index. A gap larger than `maximum_gap_seconds` closes the old segment and records a discontinuity instead of fabricating footage across the outage. Resolution changes also split segments.

This is MPEG-4 Part 2 video in an MP4 container, with repeated frames **encoded at constant FPS**, not true variable-duration frames. Full segment boundaries must satisfy `segment_seconds * nominal_fps` = an integer (300 × 30 = 9000), avoiding accumulated duration drift. The final partial segment rounds upward by less than one frame; the reference index retains exact durations. Fractional misaligned segment settings fail explicitly before opening recording files. Static holds and a gradually moving object across four segments are decoded in tests.

Crashes leave partial MP4 and journal evidence intact. Partial files may not be playable before the container is finalized; they are not advertised as complete. No evidence is automatically purged. The status API `/api/v1/cameras/<camera-id>/status` reports accepted/stored/encoded frames, paths, queue drops, encoder/storage failures and discontinuities. This implementation does not include audio. MPEG-4 Part 2 availability depends on the installed OpenCV backend; an unavailable encoder is an observable failure, not a silent fallback to JPEG-only recording.

## Automatic localhost transmission

`config/evidence_pipeline.json` controls `enabled`, `receiver_port`, `queue_database`, and `max_pending`. It is loaded once at runtime creation. The background collector reads committed detection records in bounded batches, preserving event IDs, camera/frame/time/track/ROI, model versions, original prediction metadata, and raw/annotated/prediction files with SHA-256 hashes. It collects event-linked records and training candidates, including Unknown. Existing eligible records are backfilled in row order.

The SQLite queue uses FULL synchronization, durable source cursors, immutable payload snapshots, idempotency IDs, verified acknowledgements, capped exponential retries (2–256 seconds), a one-second polling interval, a five-second HTTP timeout, 1,000 pending records and a 256 MiB pending payload limit. Each request is capped at 24 MiB. Collection pauses visibly on capacity, missing/corrupt assets or oversized evidence; the source record remains intact and the cursor does not pass it. Sent queue rows and receiver originals are retained; disk retention is a manual operational policy. No proxy or HTTP redirect is permitted. Transport is hard-coded to loopback.

Recording status includes current queue depth, capacity, high-water depth, submitted frames and drops. Upload status includes attempt count and pending bytes/capacities; when SQLite cannot be read, cached values are explicitly marked stale with a status error. Disk-full tests use synthetic ENOSPC injection for file writes and an actual SQLite `max_page_count` limit in a temporary queue database, without exhausting a Windows drive or deleting existing evidence. Training setup/final-status failures release the job lock.

If the receiver is stopped, inference and recording continue; pending evidence retries after it returns. `/api/v1/cameras/<camera-id>/status` includes `evidence_transfer` queue counts, scan/send errors and worker state. Events continue to use the existing 0.70 threshold and overlays the existing 0.55 threshold. Legacy journal readers, evidence and event formats remain available. The collector requires the existing config-backed video runtime and `record_links/save_images/save_raw_images/save_predictions`; these are already enabled in the current config. Disabling these settings limits the evidence available for review/training.

## Review, correction and dataset preparation

1. Select a received record in the receiver web page and inspect its raw image and original event/PPE/fall/prediction metadata.
2. Enter a reviewer and capture `group_id`. All related frames/scenes must stay in the same group. The default keeps each camera together. At least three genuinely independent groups are needed; never invent separate groups for adjacent images of one scene.
3. Enter an object class and drag on the raw image to add corrected boxes, or edit `boxes: [{"class":"person","xyxy":[0.1,0.1,0.7,0.8]}]` directly. Correct **all** objects; remove incorrect boxes in the JSON. Coordinates are normalized left/top/right/bottom. Use `boxes: []` only for a reviewed negative. Set `labels_complete: true` only after completing the whole image. Unknown is never accepted as a supervised object class.
4. Save `status: "approved"` or `"rejected"`. Event/PPE/posture corrections may be recorded in `event_label` and `notes`; they are preserved in every revision. Approval requires a raw image. Originals and prior reviews are immutable.
5. Choose **Prepare reviewed dataset**. Only latest approved complete reviews enter an immutable dataset snapshot. Groups are assigned deterministically to train/val/test, with one independent group each reserved for validation and test. Assignments persist in the receiving database across later dataset versions and receiver restarts; newly added groups enter training. Previously prepared raw evidence cannot move groups/splits. Exact duplicate raw images in different groups are rejected. The manifest records review revisions, group/split linkage and image/label/original hashes.
6. Choose **Train prepared candidate (CPU)**. One training job per receiver may run at once. Watch `/api/jobs` for status and inspect `data/training_receiver/jobs/<job-id>/stdout.log` and `evaluation.json` for metrics. Job failure preserves the prepared dataset and all evidence.

The implemented training task is supervised **object detection with reviewed boxes**, using the existing local Ultralytics/PyTorch training environment and `yolo11n.pt`. It supports the classes explicitly reviewed into that dataset. Event type, PPE state and fall confirmation are not automatically converted into object labels or pose ground truth. Retraining a separate PPE classifier or temporal fall/pose model still requires task-specific reviewed annotations and evaluation; this detector job does not claim to update those pipelines.

Jobs verify manifest/file hashes and group separation, use CPU/2 threads/2-image batches/0 loader workers, seed 42 and deterministic settings, train for 30 epochs at 320 pixels, then evaluate both validation and held-out test sets. All outbound training network connections are blocked; local weights are mandatory. `best.pt`, logs, package versions, initial weights hash, dataset manifest hash and metrics are saved under the candidate job. There is **no model export, registry write, production-model replacement, automatic deployment or accuracy-improvement claim**.

Training runs in a receiver-owned subprocess and background job thread, with two compute threads and one PyTorch interop thread. Tests block a synthetic training subprocess while receiving operations, all 20 inference frames and actual MP4 recording continue. CPU/disk contention can still affect throughput; it remains visible in the recording and upload queue metrics. Fall/PPE original states, prediction JSON, raw images and annotated images are retained even when a review is rejected or those task-specific models are not retrained.

For a bounded standalone smoke/preflight run:

```cmd
training\cpu\.venv-cpu\Scripts\python.exe -B scripts\train_reviewed_evidence.py --dataset PATH_TO_PREPARED_DATASET --model yolo11n.pt --output NEW_JOB_DIRECTORY --check-only
training\cpu\.venv-cpu\Scripts\python.exe -B scripts\train_reviewed_evidence.py --dataset PATH_TO_PREPARED_DATASET --model yolo11n.pt --output NEW_JOB_DIRECTORY --epochs 1 --imgsz 64
```

## Verification

```cmd
..\Scripts\python.exe -B scripts\run_safe_regression.py
..\Scripts\python.exe -B -m unittest tests.test_evidence_training.EvidenceTrainingTests.test_localhost_evidence_end_to_end -v
```

The safe runner denies sockets and non-file video capture. The synthetic localhost test is explicitly excluded there and run independently. New tests cover actual MP4 decoding/duration/gradual motion/segmentation/gaps/encoder failure, original/hash preservation, duplicate uploads, durable retries/queue bounds, Unknown review gates, correction history, dataset grouping/leakage and hash preflight. No live camera, hardware interface, external upload, or production server restart is part of these checks.

Implementation smoke artifacts are under `artifacts/evidence_training_smoke_ce15cd3108`: `process_smoke.json` confirms a separately launched receiver process, three acknowledged local uploads, three human-reviewed synthetic groups, dataset preparation and two decoded 0.5-second MP4 segments. `training_smoke_final/evaluation.json` confirms a real one-epoch CPU candidate and validation/test evaluation using six synthetic images; synthetic mAP is 0.0 and provides no evidence of field accuracy or improvement. The candidate remains in the smoke artifact directory.

Final audited regression: **204/204 offline tests passed**, seven socket tests excluded; the extended synthetic loopback test passed separately, giving **205 unique passed tests out of 211 discovered**, with six original network tests unexecuted. `completion.json` contains the exact changed files, current camera/upload defaults, launch commands and audit checks. `audit_video.json` records four actual MP4 segments totaling 2.0 seconds: 20 inputs, 7 stored image inputs, 13 suppressed near-identical inputs, and 20 decoded constant-FPS video frames showing static holds followed by gradual spatial motion. `training_audit/evaluation.json` confirms the final bounded-thread training script runs and evaluates a candidate without deployment.

