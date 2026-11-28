# Config-backed Web video runtime — 2026-10-05

The user approved storing the verified /live/video1.mjpg source as camera1.stream_url. It is now saved without credentials; existing auth is referenced only in memory for the same camera1/origin. Other config sections were preserved, and no network request was used to apply it. The setting.cgi address was not used. Camera2 was also requested, but its verified source and own existing auth reference are not yet available. A disabled camera2 draft is saved with an empty stream_url and the same effective image/recording settings; no video2/channels1 URL or credential transfer is inferred. Empty source is valid only while disabled, and is rejected when enabled. Mock tests prove that the pending draft does not open a source or load models. Camera2 is not connected or complete.

The normal server entry point now loads config/cameras.json (or --config PATH). `video_judgment.enabled=true` selects the experimental video runtime. Configured cameras take precedence over the fallback source unless an explicit URL or populated URL environment variable is supplied. No default source or credentials are written into the camera registry. An absent/false video_judgment flag preserves the legacy runtime.

The new runtime connects object tracking, PPE/Pose, image/Unknown/link records and per-camera asynchronous video recording. Status API and dashboard show the experimental judgment and recording counts. The new runtime does not instantiate Event stores, risk rules, evidence/clip event writers, MQTT or relay clients. No operating service was started for this integration.

```powershell
cd C:\access\Camera\ai-edge-server
..\Scripts\python.exe -m edge_vision.server --config config\cameras.json --port 8080
```

UI: http://127.0.0.1:8080. Stop with Ctrl+C in that terminal. Existing loopback-only binding and security checks remain unchanged. Current config enables video judgment and image/link/Unknown records; video recording still defaults OFF and camera-specific overrides control it. Live Pose lacks a verified upright calibration and remains experimental; Incorrect PPE is not supported by the existing eight-label model.

Existing camera1 authentication can be referenced in memory only for the same scheme/host/port and camera identity. It is not copied into config, reports or new credential storage. Other origins/identities do not inherit it. An authenticated configured URL retains its own existing value. The newly supplied credential-free setting.cgi address matches the default source's host/port but differs in path/query. It was not requested over the network or written into config; its video-input role is not established by the earlier successful live-video test.

Mock tests exercise the actual server main branch, fake source, real worker/processor/local stores, dashboard status data, queue recording, config preservation, no Event generation, source/model cleanup and ephemeral auth origin/identity limits. Final safe regression: 136 passed in 6.646s, seven network-related tests excluded and listed in analysis/server_video_integration_20261005/report.json. No real camera, CGI request or Web listener was started during these tests.
