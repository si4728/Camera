"""Offline regression and bounded synthetic recording measurements."""
import argparse,hashlib,json,sys,time,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import cv2,numpy as np
from edge_vision.video_recording import VideoRecordingConfig,ReferenceSegmentRecorder
from edge_vision.field_capture import frame_as_jpeg
from tests.test_video_recording import frame,ORIGIN

p=argparse.ArgumentParser();p.add_argument("--output",type=Path,required=True);a=p.parse_args()
a.output.mkdir(parents=True,exist_ok=False)
def flatten(suite):
    for item in suite:
        if isinstance(item,unittest.TestSuite):yield from flatten(item)
        else:yield item
all_tests=list(flatten(unittest.defaultTestLoader.discover("tests",top_level_dir=".")))
excluded=[t for t in all_tests if ".test_web." in t.id() or t.id().endswith("test_http_mjpeg_with_basic_auth") or t.id().endswith("test_actual_worker_to_rest_and_recovers_model_failure")]
selected=[t for t in all_tests if t not in excluded]
with (a.output/"tests.log").open("w",encoding="utf-8") as log:
    result=unittest.TextTestRunner(stream=log,verbosity=2).run(unittest.TestSuite(selected))
report={"tests_run":result.testsRun,"failures":len(result.failures),"errors":len(result.errors),"excluded_network_tests":[t.id() for t in excluded]}
measurements=[]
for name,values in (("static",[0]*60),("noise",[i%2 for i in range(60)]),("slow_drift",[i//3 for i in range(60)]),("large_change",[0]*30+[180]*30)):
    root=a.output/name;recorder=ReferenceSegmentRecorder(VideoRecordingConfig(enabled=True,nominal_fps=10),root,camera_id="a")
    full_jpeg_bytes=0;start=time.perf_counter()
    for index,value in enumerate(values):
        sample=frame(index/10,value);full_jpeg_bytes+=len(frame_as_jpeg(sample));recorder.consume(sample)
    recorder.close(ORIGIN.timestamp()+6)
    stored_bytes=sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
    measurements.append({"scenario":name,**recorder.status(),"all_frame_jpeg_bytes":full_jpeg_bytes,"recording_total_bytes_including_indexes":stored_bytes,
        "stored_asset_bytes":sum(p.stat().st_size for p in root.rglob("*.jpg")),"elapsed_seconds":time.perf_counter()-start,
        "scope":"60 synthetic 64x48 RGB frames, 6 seconds; comparison against JPEG-per-frame, not codec-compressed MP4"})
report["measurements"]=measurements
(a.output/"report.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
print(json.dumps(report,indent=2))
if not result.wasSuccessful():sys.exit(1)
