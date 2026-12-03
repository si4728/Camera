from dataclasses import replace
import math,tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import Mock
import cv2,numpy as np
from edge_vision.vehicle_detection import VEHICLE_CLASS_IDS,VEHICLE_CLASSES,VehicleDetectionConfig,YoloXVehicleDetector,VehicleAugmentedDetector
from edge_vision.person_detection import YoloXPersonDetector
from edge_vision.domain import Frame,CameraConfig,utc_now
from edge_vision.inference import BoundingBox,Detection
from edge_vision.config import JsonConfigStore
from edge_vision.application_runtime import VideoApplicationRuntime
from tests.test_application_runtime import Model,Source


class VehicleTests(unittest.TestCase):
    def test_coco_class_mapping_and_postprocessing_for_all_vehicle_classes(self):
        detector=YoloXVehicleDetector.__new__(YoloXVehicleDetector)
        detector.input_size=416;detector.confidence=.25;detector.nms_threshold=.45
        detector.class_ids=VEHICLE_CLASS_IDS;detector._input_name='images';detector._lock=threading.Lock()
        detector._grids,detector._strides=YoloXPersonDetector._make_grids(416)
        raw=np.zeros((1,len(detector._grids),85),np.float32)
        for i,class_id in enumerate(VEHICLE_CLASS_IDS):
            raw[0,i,:4]=[(35+70*i)/8-i,100/8,math.log(20/8),math.log(40/8)]
            raw[0,i,4]=.9;raw[0,i,5+class_id]=.9
        detector._session=Mock();detector._session.run.return_value=[raw]
        jpeg=cv2.imencode('.jpg',np.zeros((416,416,3),np.uint8))[1].tobytes()
        result=detector.infer(Frame('a',1,utc_now(),jpeg,416,416,'mjpeg'))
        self.assertEqual({d.class_name for d in result},set(VEHICLE_CLASSES))
        self.assertTrue(all(abs(d.confidence-.81)<.001 for d in result))
        self.assertTrue(all(0<=d.box.x1<d.box.x2<=1 for d in result))

    def test_combination_preserves_people_forklifts_and_base_class_authority(self):
        base=Model('objects');base._descriptor=base.descriptor
        base.infer=Mock(return_value=[Detection('person',.9,BoundingBox(.1,.1,.2,.2)),Detection('forklift',.8,BoundingBox(.3,.3,.4,.4))])
        vehicles=Mock();vehicles.descriptor=replace(base.descriptor,labels=VEHICLE_CLASSES)
        vehicles.infer.return_value=[Detection('car',.8,BoundingBox(.5,.5,.7,.7))]
        combined=VehicleAugmentedDetector(base,vehicles)
        self.assertEqual([d.class_name for d in combined.infer(None)],['person','forklift','car'])
        self.assertIn('truck',combined.descriptor.labels)

    def test_vehicle_model_is_shared_across_cameras_and_flows_through_runtime(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=JsonConfigStore(root/'config/cameras.json')
            cameras=[CameraConfig(f'camera{i}',f'Camera {i}',f'http://example.test/{i}') for i in (1,2)]
            store.save_cameras(cameras)
            doc=store._document();doc['vehicle_detection']={'enabled':True};store._write_document(doc)
            kinds=[]
            class Vehicles(Model):
                @property
                def descriptor(self):return replace(super().descriptor,labels=VEHICLE_CLASSES)
                def infer(self,frame):return [Detection('car',.9,BoundingBox(.1,.1,.4,.4))]
            def factory(kind,path):
                kinds.append(kind);return Vehicles(kind) if kind=='vehicles' else Model(kind)
            runtime=VideoApplicationRuntime(store,root,cameras,existing_camera=cameras[0],source_factory=Source,model_factory=factory)
            runtime.start()
            try:
                deadline=time.monotonic()+2
                while any(runtime.results.get(c.id) is None for c in cameras) and time.monotonic()<deadline:time.sleep(.01)
                self.assertEqual(kinds.count('vehicles'),1)
                for camera in cameras:
                    self.assertIn('car',[d.class_name for d in runtime.results.get(camera.id).detections])
                    self.assertIn('car',runtime.judgments[camera.id].classes)
            finally:runtime.close()

    def test_config_validation_and_legacy_default(self):
        for data in ({'enabled':'yes'},{'confidence':float('nan')},{'confidence':0},{'confidence':True},{'model_path':''}):
            with self.assertRaises(ValueError):VehicleDetectionConfig(**data)
        with tempfile.TemporaryDirectory() as directory:
            self.assertFalse(JsonConfigStore(Path(directory)/'cameras.json').load_vehicle_detection().enabled)

    def test_actual_coco_vehicle_model_blank_frame(self):
        model=YoloXVehicleDetector(Path(__file__).parents[1]/'models/yolox_tiny.onnx')
        try:
            jpeg=cv2.imencode('.jpg',np.zeros((416,416,3),np.uint8))[1].tobytes()
            self.assertEqual(model.infer(Frame('a',1,utc_now(),jpeg,416,416,'mjpeg')),[])
        finally:model.close()
