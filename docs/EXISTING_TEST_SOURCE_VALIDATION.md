# Existing camera1 test source — 2026-10-05

The user authorized reuse of the existing test URL. The source was identified as the existing server default camera1 HTTP MJPEG endpoint, with existing stored credentials. No URL or credentials were printed, copied into reports, or changed.

The first sandbox-default attempt failed at source.open with Windows socket PermissionError 10013. A formal exec_command require_escalated request was then executed successfully: the first 2560x1440 MJPEG frame arrived in 0.322s and the source was closed. This was a formal execution-permission path, not a firewall, credential, endpoint or security change.

A separately reviewed bounded five-second live read used the same source and existing camera1 ROI. It received and judged 18 frames in 5.148s including completion of the last inference. Observation counts across frames: forklift 36, person 43, posture Unknown 43. These are observations, not unique identities or accuracy measurements. No verified upright reference or staged Fall ground truth was supplied.

Local storage produced three annotated JPEGs and 11 detection records: forklift 2, ROI person 3, PPE 3, Fall Unknown review candidates 3. Every event_id remained null. Unknown Fall records were marked pending_human_review/training_candidate=true, ground_truth_label=null and alarm_eligible=false. No Event was invented, no automatic training labels were applied, and no model was trained.

Only the isolated experiment config enabled recording and changed segment_seconds to 2; source config retained its 300-second default and recording OFF. Recording accepted 18 inputs: stored_input_frames=1, suppressed_input_frames=17, stored_boundary_frames=2. The three JPEG assets include carried images at segment boundaries; stored_frames is therefore not directly additive with suppressed input count. Reporting counters were clarified in code and covered by regression.

The three completed reference segments have durations 2.0, 2.0 and 0.649272s; sample PTS are strictly increasing. Their AVI playback copies decoded as 60, 60 and 19 frames at 30 FPS, giving 2.0, 2.0 and 0.633333s. Final duration quantization error is 0.015939s, below one output frame interval. The exact indexed timeline is 4.649272s. Timestamps are receiver UTC times supplied by the existing HTTP MJPEG source; camera encoder PTS are unavailable, so this does not establish original camera frame timing.

Recording queue drops=0, failures=0, discontinuities=0; recording thread CPU=0.34375s. Source config and all three model hashes remained unchanged. The source, recording thread and model sessions were closed; the command process exited. No operating service, alarm, MQTT/relay, device-control or security/retention setting was changed.

Final safe regression after the reporting correction: 131 tests passed in 4.765s, seven network-related tests explicitly excluded. No new network connection was used for this regression. Results:

- analysis/existing_test_source_approved_probe_20261005/report.json
- analysis/existing_test_source_live_20261005/report.json
- analysis/existing_test_source_live_20261005/playback_and_record_verification.json
- analysis/local_video_storage_20261005_live_final/report.json and tests.log

The earlier public-dataset download block remains separate and was not retried. This successful existing-source smoke establishes live read, processing and local recording integration; it does not establish Fall/PPE accuracy or long-duration operating performance.
