"""Cross-check saved connection test results and record the verified source hashes."""
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit


def main():
    artifacts = Path('artifacts')
    raw = (artifacts/'camera_connection_full_tests_261203.log').read_bytes()
    log = raw.decode('utf-16') if raw.startswith(b'\xff\xfe') else raw.decode('utf-8-sig')
    matches = list(re.finditer(r'Ran (\d+) tests in ([\d.]+)s', log))
    assert matches and log.rstrip().endswith('OK'), 'full suite did not pass'
    # PowerShell can include the command's -W flag in its native stderr wrapper.
    # Match an actual warning message, not the flag text or negative-test names.
    assert not re.search(r'ResourceWarning:|Traceback \(most recent|^FAILED\b', log, re.MULTILINE)
    count, seconds = int(matches[-1][1]), float(matches[-1][2])
    offline = json.loads((artifacts/'camera_connection_safe_regression_261203.json').read_text(encoding='utf-8'))
    live = json.loads((artifacts/'camera_connection_live_authenticated_261203.json').read_text(encoding='utf-8'))
    assert offline['discovered'] == count and offline['passed'] == offline['executed']
    assert not offline['failures'] and not offline['errors'] and not offline['skipped']
    assert all(r['success'] and r['frames'] == 3 for r in live['results'])
    assert all(not urlsplit(r['connection']['selected_url']).username and not urlsplit(r['connection']['selected_url']).query for r in live['results'])
    files = ['domain.py', 'stream.py', 'web.py', 'camera_connect.py', 'connection_config.py',
             'connection_runtime.py', 'connection_ui.py', 'onvif_client.py']
    report = {
        'date': '2026-12-03', 'timezone': 'Asia/Seoul',
        'stages_implemented': ['ONVIF Media/Media2 and WS-Discovery', 'candidate selection and watchdog recovery',
            'HTTP media detection and FFmpeg protocol adapters', 'CLI and Dashboard diagnostics and verified registration'],
        'full_suite': {'executed': count, 'passed': count, 'seconds': seconds, 'failures': 0, 'errors': 0, 'skipped': 0},
        'offline_suite': {'executed': offline['executed'], 'passed': offline['passed'], 'excluded_loopback': len(offline['excluded_network_tests'])},
        'live_camera_results': [{'camera_id': r['camera_id'], 'success': r['success'], 'frames': r['frames'],
            'width': r['connection']['width'], 'height': r['connection']['height']} for r in live['results']],
        'javascript_syntax': 'passed', 'whitespace_check': 'passed',
        'local_ws_discovery': {'executed': True, 'devices_found': 0},
        'production_restart_performed': False,
        'remaining_validation': ['physical ONVIF/RTSPS and manufacturer interoperability',
            'physical RTMP/SRT and proprietary SDK/P2P/WebRTC signaling', 'sustained multichannel and recovery performance'],
        'source_sha256': {name: hashlib.sha256((Path('src/edge_vision')/name).read_bytes()).hexdigest() for name in files},
    }
    target = artifacts/'camera_connection_verification_261203.json'
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(json.dumps({'full_suite': report['full_suite'], 'offline_suite': report['offline_suite'],
        'live_cameras_passed': len(report['live_camera_results']), 'report': str(target)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
