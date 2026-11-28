"""Approved fixed-target bounded probe. Never print source URL or exception text."""
import json,time
from pathlib import Path
from edge_vision.server import DEFAULT_CAMERA_URL
from edge_vision.domain import CameraConfig
from edge_vision.application_runtime import existing_auth_for_same_origin
from edge_vision.stream import HttpMjpegFrameSource

output=Path('analysis/camera2_mjpeg_probe_20261005_run2');output.mkdir(parents=True,exist_ok=False)
camera=CameraConfig('camera2','camera2','http://hanjin.dvrhost.net:84/live/video2.mjpg',connect_timeout_seconds=5)
existing=CameraConfig('camera1','camera1',DEFAULT_CAMERA_URL)
source=HttpMjpegFrameSource(existing_auth_for_same_origin(camera,existing),read_size=16384,max_frame_bytes=20_000_000)
start=time.monotonic();report={'camera_id':'camera2','path':'/live/video2.mjpg','authentication_persisted':False,'frames':0}
try:
    source.open()
    frame=source.read();report.update(success=True,frames=1,width=frame.width,height=frame.height,encoding=frame.codec)
    (output/'first_frame.jpg').write_bytes(frame.payload)
except Exception as exc:
    report.update(success=False,error_type=type(exc).__name__)
finally:
    source.close();report['elapsed_seconds']=time.monotonic()-start
    (output/'summary.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report))
