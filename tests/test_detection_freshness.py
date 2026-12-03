from dataclasses import replace
from datetime import timedelta
import time
import unittest
from unittest.mock import patch
import cv2
import numpy as np
from edge_vision.domain import Frame,utc_now
from edge_vision.inference import BoundingBox,Detection
from edge_vision.person_detection import DetectionSnapshot,DetectionResultStore,PersonDetectionWorker
from edge_vision.roi_config import MemoryRoiStore
from edge_vision.stream import FrameBroker
from edge_vision.web import WebApplication
from tests.test_person_detection import FakePersonDetector


class DetectionFreshnessTests(unittest.TestCase):
    def test_stale_result_frame_lag_and_disconnect_hide_boxes(self):
        now=utc_now()
        detection=Detection('person',.9,BoundingBox(.1,.1,.4,.8))
        snap=DetectionSnapshot('cam',1,(detection,),10,'test','test',source_captured_at=now,updated_monotonic=100)
        frame=Frame('cam',2,now,b'',100,100,'mjpeg')
        web=WebApplication([],None)
        with patch('edge_vision.web.time.monotonic',return_value=100.5):
            self.assertEqual(len(web.visible_detections(snap,current_frame=frame)),1)
            self.assertEqual(web.visible_detections(snap,current_frame=replace(frame,captured_at=now+timedelta(seconds=2))),[])
            self.assertEqual(web.visible_detections(snap,current_frame=replace(frame,captured_at=now-timedelta(seconds=1))),[])
            self.assertEqual(web.visible_detections(snap,streaming=False),[])
        with patch('edge_vision.web.time.monotonic',return_value=101.01):
            self.assertEqual(web.visible_detections(snap,current_frame=frame),[])

    def test_worker_clears_boxes_after_person_leaves_and_on_inference_error(self):
        detector=FakePersonDetector()
        detection=Detection('person',.9,BoundingBox(.1,.1,.4,.8))
        broker=FrameBroker();results=DetectionResultStore()
        worker=PersonDetectionWorker('cam',broker,detector,results,MemoryRoiStore(),ai_fps=100)
        ok,jpeg=cv2.imencode('.jpg',np.zeros((90,160,3),np.uint8))
        self.assertTrue(ok)
        def publish(sequence):
            time.sleep(.02)
            broker.publish(Frame('cam',sequence,utc_now(),jpeg.tobytes(),160,90,'mjpeg'))
        def wait_for(predicate):
            deadline=time.monotonic()+2
            while not predicate() and time.monotonic()<deadline:time.sleep(.005)
            self.assertTrue(predicate())
        with patch.object(detector,'infer',side_effect=[[detection],[],[detection],RuntimeError('inference failed')]):
            worker.start()
            try:
                publish(1);wait_for(lambda:results.get('cam') is not None)
                self.assertEqual(len(results.get('cam').detections),1)
                self.assertIsNotNone(results.get('cam').source_captured_at)
                publish(2);wait_for(lambda:results.get('cam') is not None and results.get('cam').frame_sequence==2)
                self.assertEqual(results.get('cam').detections,())
                publish(3);wait_for(lambda:results.get('cam') is not None and results.get('cam').frame_sequence==3)
                publish(4);wait_for(lambda:results.get('cam') is None)
            finally:worker.stop()
