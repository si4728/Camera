"""Bounded read-only probes of named configured cameras. No AI, recording, events or alarms."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
import sys
import re

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from edge_vision.camera_connect import probe_camera
from edge_vision.config import JsonConfigStore
from edge_vision.application_runtime import existing_auth_for_same_origin


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=Path('config/cameras.json'))
    parser.add_argument('--camera-id', action='append', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--auth-from-launch-file', type=Path, help='Read only camera URL assignments; never execute the file')
    args = parser.parse_args()
    cameras = {c.id: c for c in JsonConfigStore(args.config).load_cameras()}
    auth_camera = cameras.get('camera1')
    if args.auth_from_launch_file:
        content = args.auth_from_launch_file.read_text(encoding='utf-8-sig')
        values = dict(re.findall(r'(?im)^\s*@?set\s+"(EDGE_(?:LOCAL_CAMERA_URL|CAMERA1_URL))=([^"\r\n]*)"\s*$', content))
        values.update(dict(re.findall(r'(?im)^\s*@?set\s+(EDGE_(?:LOCAL_CAMERA_URL|CAMERA1_URL))=([^\r\n]*)$', content)))
        url = (values.get('EDGE_CAMERA1_URL') or values.get('EDGE_LOCAL_CAMERA_URL', '')).replace('%EDGE_LOCAL_CAMERA_URL%', values.get('EDGE_LOCAL_CAMERA_URL', '')).strip()
        if not url.startswith(('http://', 'https://', 'rtsp://', 'rtsps://')):
            raise ValueError('launch camera URL assignment unavailable')
        auth_camera = replace(cameras['camera1'], stream_url=url)
        auth_camera.validate()
    results = []
    for camera_id in args.camera_id:
        camera = cameras[camera_id]
        if auth_camera:
            camera = existing_auth_for_same_origin(camera, auth_camera)
        camera = replace(camera, connect_timeout_seconds=4, connection={**camera.connection,
            'enabled': True, 'read_timeout_seconds': 5, 'attempt_timeout_seconds': 12, 'transport_fallback': False})
        result = probe_camera(camera)
        results.append(result)
        print(json.dumps(result, ensure_ascii=False), flush=True)
    report = {'scope': 'configured_sources_short_read_only_probe', 'results': results,
        'limits': ['not a sustained performance test', 'no production restart or model change', 'no recording/event/alarm output']}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    return 0 if all(r['success'] for r in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
