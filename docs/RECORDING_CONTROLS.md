# Per-camera recording controls

Each camera view shows recording status and an ON/OFF switch at the top right.
Changes are persisted in the camera-specific video_recording configuration.

OFF saves enabled=false and stops accepting new recording frames without waiting
for the encoder. Already accepted frames drain in the background; the MP4 is
finalized and verified before the state changes from finalizing to off.
The switch stays disabled during finalization. Errors remain visible as a file
save error. Keep the server running until finalization completes.

If configuration saving fails, the runtime setting remains unchanged. ON requests
are rejected during finalization without changing the saved OFF setting.
Shutdown still waits for recording finalization to preserve accepted video.

## Per-camera config ownership

`config/cameras.json` stores shared settings under `video_recording.defaults`
and overrides keyed by camera ID under `video_recording.cameras`.
For example, `"camera5": {"nominal_fps": 0.1, "enabled": true}` sets one frame
per ten seconds for camera5. Existing complete per-camera entries remain supported.

Web UI FPS controls accept 0.1 through 60 in 0.1 increments while recording is OFF.
UI changes update only the requested camera field; ON/OFF updates only `enabled`.
Other camera overrides, defaults and manual edits are preserved. Each new recording
session loads the latest file settings. Editing a file does not change a running
MP4 segment: stop recording, wait for finalization, then start it again to apply.
Startup also loads these settings. Invalid settings or a failed config write prevent
the requested state change. Config writes use atomic replacement.
