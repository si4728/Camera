"""Offline regression runner: no sockets or device/URL capture allowed."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import json
import argparse
import socket
import unittest
from unittest.mock import patch
import cv2

NETWORK_TESTS={
 'test_incremental_training_status_start_job_and_log_api',
 'test_labeling_capture_class_edit_image_and_annotation_api',
 'test_localhost_evidence_end_to_end',
 'test_http_mjpeg_with_basic_auth',
 'test_actual_worker_to_rest_and_recovers_model_failure',
 'test_rtsp_rgb_frame_is_encoded_for_snapshot_and_live_without_devices',
 'test_http_preview_pairs_image_and_detection_sequence',
 'test_health_camera_snapshot_and_dashboard',
 'test_event_list_and_evidence_image_api',
 'test_roi_api_persists_and_validates_polygons',
}

def flatten(suite):
    for item in suite:
        if isinstance(item,unittest.TestSuite):yield from flatten(item)
        else:yield item

def denied(*args,**kwargs):raise RuntimeError('offline regression forbids network access')
original_capture=cv2.VideoCapture

def local_capture(source,*args,**kwargs):
    if not isinstance(source,(str,Path)) or not Path(source).is_file():
        raise RuntimeError('offline regression permits only existing local capture files')
    return original_capture(str(source),*args,**kwargs)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=Path('artifacts/distance_policy_safe_regression.json'))
    args=parser.parse_args()
    suite=unittest.defaultTestLoader.discover('tests',top_level_dir='.')
    loopback_modules={'tests.test_camera_connection_loopback','tests.test_protocol_loopback','tests.test_camera_enabled_loopback'}
    tests=list(flatten(suite));excluded=[t.id() for t in tests if t._testMethodName in NETWORK_TESTS or type(t).__module__ in loopback_modules]
    selected=unittest.TestSuite(t for t in tests if t.id() not in excluded)
    with patch.object(socket.socket,'connect',denied),patch.object(socket.socket,'connect_ex',denied),patch.object(socket.socket,'bind',denied),patch.object(socket,'create_connection',denied),patch.object(socket,'getaddrinfo',denied),patch.object(cv2,'VideoCapture',local_capture):
        result=unittest.TextTestRunner(verbosity=1).run(selected)
    report={'discovered':len(tests),'executed':result.testsRun,'passed':result.testsRun-len(result.failures)-len(result.errors)-len(result.skipped),
            'excluded_network_tests':excluded,'skipped':[(t.id(),reason) for t,reason in result.skipped],
            'failures':[t.id() for t,_ in result.failures],'errors':[t.id() for t,_ in result.errors],
            'not_run_live':['real cameras','external devices','network integration','production model inference','metric calibration/field accuracy'],
            'guards':['socket connect/connect_ex/bind/create_connection/DNS denied','VideoCapture existing local files only']}
    target=args.output;target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,indent=2))
    sys.exit(0 if result.wasSuccessful() else 1)
