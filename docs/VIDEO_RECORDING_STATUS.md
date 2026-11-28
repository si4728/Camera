# Camera video recording and offline execution — 2026-10-05

Existing schema-v1 config now supports `video_recording.defaults` and `video_recording.cameras.<camera_id>` overrides. Camera CRUD and detection_storage settings are preserved. No operating camera, service restart, network device, alarm or external interface was used.

Development defaults (existing values are never replaced automatically):

```json
{"enabled":false,"output_directory":"../data/video_recordings","segment_seconds":300,
 "mean_difference_threshold":0.00784313725490196,"changed_pixel_threshold":0.0196078431372549,
 "changed_fraction_threshold":0.02,"maximum_hold_seconds":10,"maximum_gap_seconds":2,
 "nominal_fps":30,"jpeg_quality":92,"comparison_width":64,"queue_capacity":32}
```

Set camera-specific options through JsonConfigStore.save_video_recording(settings, camera_id="camera-id"), or the `video_recording.cameras` map. load_video_recording(camera_id) merges that map over defaults. Relative output directories resolve against the config directory. The committed development camera map is empty and default recording is OFF.

Recording uses `edge-frame-reference-v1`: segment folders contain changed/forced JPEG frames, index.json and an incremental journal.jsonl. A complete index records original start_epoch, exact duration_seconds, camera identity, dimensions, configuration, keyframe PTS and every accepted input PTS/sequence/frame_reference. A duplicate sample keeps the previous stored frame reference. Comparison is against the last saved image, so small differences accumulate until a new frame is warranted. Forced keyframes bound stationary holds. Segment boundaries store a first frame, including a carried prior frame when no input arrives exactly at the boundary. Backward timestamps/sequences and missing timestamps are rejected. Size changes and long missing intervals split the recording and surface discontinuities; missing intervals are not represented as confidently observed video.

This is an indexed recording, **not a native MP4 or VFR video file**. It meets the duplicate-storage requirement by actually omitting repeated image assets. timed_frames(index_path) decodes the unique images with exact hold durations. A conventional OpenCV MJPEG AVI playback copy can be generated explicitly:

```powershell
..\Scripts\python.exe -B -m edge_vision.video_recording --index COMPLETE_SEGMENT_INDEX --output NEW_PLAYBACK.avi --fps 30
```

The export generates repeated frames only for the compatibility copy, preserving time within one output frame interval. AVI copies can use more disk space. No extra library was installed; FFmpeg/PyAV was unavailable.

AsyncVideoRecorder has a bounded, nonblocking submission queue separate from inference. Queue saturation drops recording inputs and increments queue_dropped; it does not drop or suppress inference input. failures/last_error expose codec/storage errors. FrameBroker supports a separate recording_consumer; AsyncVideoRecorder.from_config_store loads per-camera settings. An incomplete segment is preserved after a crash/failure and is rejected by the completed-segment reader. Restart uses fresh unique segment directories; it does not append to or delete old recordings. The journal aids later inspection, but is not guaranteed fsync-durable for every frame. No retention, capacity quota, automatic cleanup or seven-day operating claim is introduced.

The executable local-file path is:

```powershell
..\Scripts\python.exe -B -m edge_vision.offline_video --input LOCAL_VIDEO --output NEW_EXPERIMENT --config config/cameras.json --sample-fps 5 --full-frame-roi --record-video
```

It rejects URLs before decoder access, loads current config, creates an isolated storage_config.json/images/records.db/segments output, and leaves the source config unchanged. --record-video enables only the experiment. Recording sees all decoded inputs before inference sampling; duplicate suppression is never applied to object/PPE/Pose judgments. The diagnostic full-frame ROI is explicit and does not alter operational ROIs. Current Fall replay intentionally supplies no verified upright reference and therefore leaves ambiguous postures Unknown. Experimental thresholds are fixed existing values, not tuned on public evaluation clips. Replay calendar timestamps use a fixed synthetic origin; seconds/sequence retain source timing.

Validation includes stationary frames, noise, accumulated slow changes, large changes, boundary alignment/carry, forced keyframes, final duration, PTS errors, camera/size/gap isolation, codec/storage failure, bounded queue overflow, restart and OFF/config override cases. A generated 0.6-second segment was exported and decoded as exactly six frames at 10 FPS; change positions matched source timing.

Measured synthetic scenarios: 60 frames, 64x48, six seconds. Static/noise stored one JPEG instead of 60; slow drift stored seven; large change stored two. Including both indexes and journal, initial measurements were 14,826 / 14,826 / 19,622 / 15,601 bytes versus 40,500 bytes for separate JPEGs for all frames. Recording thread CPU was 0.03125s in each short measurement; timer resolution is coarse. This comparison is against JPEG-per-frame, not modern compressed MP4, and does not establish factory CCTV performance.

Final safe regression: 131 passed in 4.522s; seven network-related tests excluded and listed explicitly in analysis/local_video_storage_20261005_final3/report.json. Recording tests also prove separate broker consumption does not remove inference frames.

Real CPU CLI smoke on a repeated existing project snapshot: 24 decoded frames/2s, six judged frames, 10 detection records and one shared annotated image, with 18 Unknown posture observations. Recording accepted 24, stored one, suppressed 23, dropped zero, reported zero failures, and took 0.609375s of thread CPU at 2560x1440. Three model hashes and source config hash were unchanged. The recording occupied 589,323 bytes including index/journal (583,416 JPEG bytes). Playback export was decoded as 24 frames at 12 FPS, exactly 2s at original dimensions. Results: analysis/offline_cli_snapshot_20261005_final/report.json and playback_verification.json. This is an integration/storage smoke, not temporal or PPE accuracy evidence.

Public GMDCSA24 12-clip smoke remains blocked: the first HTTPS request for the fixed commit LICENSE from raw.githubusercontent.com was denied by Windows socket permission error 10013. No license bytes or public video clips were retrieved. The attempt was not retried. No NTU agreement/download was attempted. Subject 1 development / Subjects 2–3 held-out diagnostics remains the intended split if authorized network access later becomes available.
