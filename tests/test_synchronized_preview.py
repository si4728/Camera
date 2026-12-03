import base64
from dataclasses import replace
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch
from urllib.request import urlopen
import cv2
import numpy as np
from edge_vision.domain import CameraConfig,Frame,utc_now
from edge_vision.inference import Detection,BoundingBox
from edge_vision.person_detection import DetectionSnapshot,DetectionResultStore
from edge_vision.web import WebApplication,ManagementServer


class SynchronizedPreviewTests(unittest.TestCase):
    def setup_preview(self):
        now=utc_now()
        def jpeg(value):return cv2.imencode('.jpg',np.full((90,160,3),value,np.uint8))[1].tobytes()
        old=jpeg(20);latest=jpeg(220)
        frame=Frame('cam',11,now,latest,160,90,'mjpeg')
        supervisor=Mock();supervisor.broker.return_value.latest.return_value=frame
        supervisor.health.return_value=[SimpleNamespace(camera_id='cam',state='streaming')]
        results=DetectionResultStore()
        snap=DetectionSnapshot('cam',10,(Detection('person',.9,BoundingBox(.1,.1,.5,.8)),),10,'test','test',160,90,source_captured_at=now,updated_monotonic=100,preview_jpeg=old)
        results.put(snap)
        app=WebApplication([CameraConfig('cam','Test','rtsp://example.test/a')],supervisor,detection_results=results)
        return app,results,snap,old,latest

    def test_latest_video_does_not_get_previous_frames_boxes(self):
        app,results,snap,old,latest=self.setup_preview()
        with patch('edge_vision.web.time.monotonic',return_value=100.2):
            preview=app.preview('cam')
            self.assertEqual(preview['frame_sequence'],10)
            self.assertEqual(base64.b64decode(preview['image_jpeg']),old)
            self.assertEqual(len(preview['detections']),1)
            results.put(replace(snap,frame_sequence=11,detections=(),preview_jpeg=latest))
            preview=app.preview('cam')
            self.assertEqual(preview['frame_sequence'],11)
            self.assertEqual(base64.b64decode(preview['image_jpeg']),latest)
            self.assertEqual(preview['detections'],[])

    def test_stale_results_fall_back_to_latest_image_without_boxes(self):
        app,results,snap,old,latest=self.setup_preview()
        with patch('edge_vision.web.time.monotonic',return_value=102):
            preview=app.preview('cam')
            self.assertFalse(preview['synchronized'])
            self.assertEqual(base64.b64decode(preview['image_jpeg']),latest)
            self.assertEqual(preview['detections'],[])
        results.discard('cam')
        self.assertEqual(app.preview('cam')['detections'],[])

    def test_slow_inference_displays_its_own_boxes_despite_newer_live_frame(self):
        from datetime import timedelta
        app,results,snap,old,latest=self.setup_preview()
        snap=replace(snap,inference_ms=4500,source_captured_at=snap.source_captured_at-timedelta(seconds=5))
        results.put(snap)
        with patch('edge_vision.web.time.monotonic',return_value=104):
            preview=app.preview('cam')
            self.assertTrue(preview['synchronized'])
            self.assertEqual(preview['frame_sequence'],10)
            self.assertEqual(base64.b64decode(preview['image_jpeg']),old)
            self.assertEqual(len(preview['detections']),1)
            self.assertEqual(preview['frame_age_seconds'],5)
        with patch('edge_vision.web.time.monotonic',return_value=110):
            preview=app.preview('cam')
            self.assertFalse(preview['synchronized'])
            self.assertEqual(preview['detections'],[])

    def test_reconnection_sequence_reset_rejects_previous_session_boxes(self):
        app,results,snap,old,latest=self.setup_preview()
        frame=app.supervisor.broker('cam').latest()
        app.supervisor.broker('cam').latest.return_value=replace(frame,sequence=1)
        with patch('edge_vision.web.time.monotonic',return_value=100.2):
            self.assertFalse(app.preview('cam')['synchronized'])

    def test_http_preview_pairs_image_and_detection_sequence(self):
        app,results,snap,old,latest=self.setup_preview()
        # This real HTTP test uses current monotonic time.
        import time
        results.put(replace(snap,updated_monotonic=time.monotonic()))
        server=ManagementServer(app,port=0);server.start()
        try:
            with urlopen(f'http://127.0.0.1:{server.address[1]}/api/v1/cameras/cam/preview',timeout=2) as response:
                preview=json.load(response)
            self.assertEqual(preview['frame_sequence'],10)
            self.assertEqual(base64.b64decode(preview['image_jpeg']),old)
            self.assertEqual(len(preview['detections']),1)
        finally:server.stop()
