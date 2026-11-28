from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import cv2
import numpy as np
from edge_vision.offline_video import local_video,replay
from edge_vision.inference import PolygonRoi
from edge_vision.detection_images import DetectionImageRecorder
from edge_vision.detection_storage_config import DetectionStorageConfig
from tests.test_video_judgment import video_processor
from tests.test_safety_pipelines import person


class OfflineVideoTests(unittest.TestCase):
    def test_decoded_presentation_timestamps_are_preserved(self):
        class Capture:
            index=0
            def isOpened(self):return True
            def get(self,key):return 10 if key==cv2.CAP_PROP_FPS else (0,150,350)[max(0,self.index-1)]
            def read(self):
                if self.index>=3:return False,None
                self.index+=1;return True,np.zeros((100,100,3),np.uint8)
            def release(self):pass
        class Objects:
            def infer(self,f):return [person()]
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=root/"local.mp4";path.write_bytes(b"fixture")
            with patch("edge_vision.offline_video.cv2.VideoCapture",return_value=Capture()):
                report=replay(path,root/"frames.jsonl",video_processor(),Objects(),camera_id="a",sample_fps=100)
            self.assertAlmostEqual(report["duration_seconds"],.45)
            self.assertAlmostEqual(report["frame_count_over_fps_seconds"],.3)
            self.assertEqual(report["timestamp_fallback_frames"],0)

    def test_local_decoder_to_judgment_and_actual_storage(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=root/"input.avi"
            writer=cv2.VideoWriter(str(path),cv2.VideoWriter_fourcc(*"MJPG"),10,(100,100))
            self.assertTrue(writer.isOpened())
            for _ in range(12):writer.write(np.zeros((100,100,3),np.uint8))
            writer.release();video=video_processor()
            video.image_recorder=DetectionImageRecorder(DetectionStorageConfig(save_images=True,record_links=True),image_directory=root/"images",record_database=root/"records.db")
            class Objects:
                def infer(self,f):return [person()]
            report=replay(path,root/"frames.jsonl",video,Objects(),camera_id="a",
                rois=[PolygonRoi("whole",((0,0),(1,0),(1,1),(0,1)))],sample_fps=5)
            self.assertEqual(report["decoded_frames"],12);self.assertEqual(report["processed_frames"],6)
            self.assertEqual(report["saved_records"]["roi_person"],1)
            self.assertTrue(list((root/"images").rglob("*.jpg")))
            self.assertTrue((root/"records.db").exists())
    def test_url_and_missing_file_rejected_before_decoder(self):
        for path in ("rtsp://example.test/live","https://example.test/movie.mp4","missing-file.mp4"):
            with self.assertRaises(ValueError):local_video(path)
