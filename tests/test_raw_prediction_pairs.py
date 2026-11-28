from dataclasses import replace
import hashlib,json,tempfile,unittest
from pathlib import Path
import cv2,numpy as np
from edge_vision.detection_images import DetectionImageRecorder
from edge_vision.detection_storage_config import DetectionStorageConfig
from edge_vision.video_judgment import VideoJudgment
from tests.test_detection_images import sample

class PairTests(unittest.TestCase):
    def recorder(self,root,**settings):
        return DetectionImageRecorder(DetectionStorageConfig(**settings),image_directory=root/'images',record_database=root/'records.db')

    def test_lossless_raw_overlay_copy_one_frame_and_restarted_links(self):
        f,j=sample();rgb=np.arange(30000,dtype=np.uint8).reshape(100,100,3);f=replace(f,payload=rgb.tobytes())
        j=replace(j,prediction_trace={'settings':{'confidence':.25,'nms_threshold':.45},'transform':{'ratio':3.2,'pad_x':0,'pad_y':0},'pre_nms_candidates':[]})
        original=f.payload
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);settings=dict(save_images=True,save_raw_images=True,save_predictions=True,record_links=True)
            records=self.recorder(root,**settings).record(f,j);self.assertEqual(len(records),4)
            assets=records[0]['metadata']['frame_assets'];self.assertEqual(len({r['metadata']['frame_id'] for r in records}),1)
            self.assertEqual(len(list((root/'images').rglob('*_raw.png'))),1)
            raw=cv2.imread(str(root/'images'/assets['raw_path']));np.testing.assert_array_equal(raw,cv2.cvtColor(rgb,cv2.COLOR_RGB2BGR))
            annotated=cv2.imread(str(root/'images'/assets['annotated_path']));self.assertFalse(np.array_equal(raw,annotated))
            self.assertEqual(original,f.payload);self.assertEqual(hashlib.sha256(raw.tobytes()).hexdigest(),assets['raw_pixel_sha256'])
            sidecar=json.loads((root/'images'/assets['prediction_path']).read_text(encoding='utf-8'))
            self.assertEqual(sidecar['frame_id'],assets['frame_id']);self.assertEqual(sidecar['source']['sequence'],f.sequence)
            restarted=self.recorder(root,**settings);stored=json.loads(restarted.get_frame(assets['frame_id'])['assets_json'])
            self.assertEqual(stored['prediction_sha256'],hashlib.sha256((root/'images'/stored['prediction_path']).read_bytes()).hexdigest())
            self.assertEqual(json.loads(restarted.get(records[0]['detection_id'])['metadata_json'])['frame_id'],assets['frame_id'])
            self.assertEqual(restarted.record(f,j),[])

    def test_toggle_combinations(self):
        combinations=[({},0,0,0),({'save_images':True},0,1,0),({'save_images':True,'save_raw_images':True,'annotated':False},1,0,0),
            ({'save_predictions':True},0,0,1),({'save_images':False,'save_raw_images':True,'record_links':True},0,0,0),
            ({'save_images':True,'save_raw_images':True,'save_predictions':True},1,1,1)]
        for settings,raw,annotated,predictions in combinations:
            with tempfile.TemporaryDirectory() as directory:
                root=Path(directory);self.recorder(root,**settings).record(*sample())
                self.assertEqual(len(list(root.rglob('*_raw.png'))),raw)
                self.assertEqual(len(list(root.rglob('*_annotated.jpg'))),annotated)
                self.assertEqual(len(list(root.rglob('*_predictions.json'))),predictions)

    def test_bounded_empty_diagnostics_restart_and_no_negative_label(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);settings=dict(save_images=True,save_raw_images=True,save_predictions=True,record_links=True,
                diagnostic_frames=True,diagnostic_max_frames_per_camera=2,cooldown_seconds=30,minimum_interval_seconds=5)
            f,j=sample();empty=replace(j,objects=(),ppe=(),postures=())
            records=self.recorder(root,**settings).record(f,empty);self.assertEqual(len(records),1);self.assertEqual(records[0]['state'],'EmptyPredictions')
            self.assertIsNone(records[0]['event_id']);self.assertIsNone(records[0]['metadata']['ground_truth_label'])
            restarted=self.recorder(root,**settings);f1,j1=sample(1);self.assertEqual(restarted.record(f1,replace(empty,frame_sequence=1)),[])
            f30,j30=sample(30);self.assertEqual(len(restarted.record(f30,replace(empty,frame_sequence=30))),1)
            f60,j60=sample(60);self.assertEqual(restarted.record(f60,replace(empty,frame_sequence=60)),[])

    def test_raw_write_failure_does_not_block_annotated_or_record(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);recorder=self.recorder(root,save_images=True,save_raw_images=True,save_predictions=True,record_links=True)
            original=Path.write_bytes
            def fail_raw(path,data):
                if '_raw.png' in path.name:raise OSError('fixture raw failure')
                return original(path,data)
            with patch.object(Path,'write_bytes',fail_raw):records=recorder.record(*sample())
            assets=records[0]['metadata']['frame_assets'];self.assertEqual(assets['raw_status'],'failed')
            self.assertEqual(assets['annotated_status'],'saved');self.assertEqual(assets['prediction_status'],'saved')
            self.assertIsNotNone(recorder.get(records[0]['detection_id']))

    def test_original_jpeg_decoded_pixels_preserved_in_raw_png(self):
        f,j=sample();image=np.full((100,100,3),(20,70,130),np.uint8);ok,jpeg=cv2.imencode('.jpg',image)
        f=replace(f,codec='mjpeg',payload=jpeg.tobytes());expected=cv2.imdecode(jpeg,cv2.IMREAD_COLOR)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);record=self.recorder(root,save_images=True,save_raw_images=True).record(f,j)[0]
            np.testing.assert_array_equal(cv2.imread(str(root/'images'/record['metadata']['frame_assets']['raw_path'])),expected)
