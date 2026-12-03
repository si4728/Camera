# YouTube camera input

Camera 5 is configured in the local config/cameras.json:
https://www.youtube.com/watch?v=wkH1sC6pJe4

The active camera limit is six. Existing four camera inputs are preserved.
Camera 5 recording is initially OFF and can be enabled with its dashboard switch.
Restart the server to load changes to camera configuration.

YouTube URLs are resolved by yt-dlp at connection time; FFmpeg decodes the selected
video stream in real time. Expiring media URLs are not saved to configuration.
YouTube inputs prefer at most 720p and reconnect using the original page URL.
Install optional support using python -m pip install -e ".[youtube]", or install
the pinned requirements. ffmpeg and ffprobe must be available on PATH.

Verification: first frame received at 1280x720 RGB24 in 8.1 seconds for the above
URL. This confirms input connectivity, not sustained five-channel AI throughput.
Unit tests cover host routing, URL refresh, resolver errors, and five-camera config.

Playback defaults to 0.25x (four times slower). Set youtube_playback_speed in the
camera entry to a value from 0.25 to 2.0. This applies only to YouTube inputs.
Frames are paced using the source frame rate; frames are retained, not skipped.
Live inputs will accumulate delay at slower playback speeds.

Camera 6: https://www.youtube.com/shorts/i32dmMugh94
Configured enabled, playback 0.25x, recording OFF. First-frame verification passed:
360x640 RGB24 in 3.71 seconds. Camera 6 has the same ROI and recording controls.
With six or more dashboard cards, preview images refresh about every 500 ms after
load instead of holding six MJPEG connections, leaving HTTP connections available
for status, recording, and ROI requests. Backend AI/recording input is unchanged.
Six-channel sustained AI performance has not been validated.
