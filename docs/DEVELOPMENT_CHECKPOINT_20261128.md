# Development checkpoint - 2026-11-28

This is the initial source snapshot for `si4728/Camera`.

## Current implementation

- `src/edge_vision`: CPU ONNX video analysis, camera workers, web dashboard, ROI configuration, tracking, proximity risk, events and evidence, recording, labeling and incremental training.
- Primary release target: up to four active cameras, 5 AI FPS per camera and 1280 x 720 processing. Event clip defaults: 5 seconds before / 10 seconds after.
- `onvision-main`: separate FastAPI / Streamlit / Docker Compose project. It is included as existing source; its independent services and tests were not run in this checkpoint.
- Existing progress reports are retained under `docs/`. Historical results are not new field validation.
- Source development plans from the parent workspace are copied to `docs/plans/` so the checkpoint contains its planning references.

## Verification

- Initial inspection: 224 tests discovered. Offline runner attempted 217: 215 passed and two local HTTP tests were blocked by its socket guard.
- Both blocked tests passed when run separately against localhost.
- The runner exclusion list now includes these two local HTTP tests. Final rerun: 224 discovered, 215 executed, all 215 passed; 9 network-dependent tests excluded.
- `python -m pip check`: no broken requirements found.
- Real cameras, external devices, production model inference, field accuracy and the full four-channel performance gate were not revalidated.

## Outstanding work

- Camera 4 input and device/stream details.
- Sustained four-channel reception and CPU inference performance validation; earlier reports document unmet reception/performance gates.
- Product hardware/OS, PPE/fall acceptance thresholds, retention capacity and MQTT/alarm integration decisions.
- Independent installation and verification of `onvision-main`.
- Resolve duplicate OpenCV GUI/headless distributions and document reproducible CPU PyTorch installation.

## Source publication and local setup

- Actual camera credentials were removed from the built-in URL. Supply authenticated URLs via `EDGE_CAMERA1_URL` or local configuration.
- Local camera/ROI/policy configuration, videos, evidence, datasets, model weights, runtime output and caches are intentionally ignored.
- Model binaries must be provisioned separately; see `models/README.md` and `training/cpu/README.md`.
- Existing local files are retained on disk. This Git snapshot is source and documentation, not a complete backup of the workstation.
- Runtime and workflow instructions: `README.md`, `start.md` and `docs/LOCAL_RECORDING_RETRAINING.md`.
