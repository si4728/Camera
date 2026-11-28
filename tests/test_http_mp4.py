import io,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import cv2,numpy as np
from edge_vision.domain import CameraConfig
from edge_vision.stream import HttpMp4FrameSource,default_source_factory,StreamWorker,FrameBroker
from edge_vision.application_runtime import existing_auth_for_same_origin

class Mp4Tests(unittest.TestCase):
    def test_file_decode_pts_eof_cleanup_and_no_reconnect(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'fixture.mp4'
            writer=cv2.VideoWriter(str(path),cv2.VideoWriter_fourcc(*'mp4v'),10,(32,24))
            for value in (0,40,80):writer.write(np.full((24,32,3),value,np.uint8))
            writer.release();data=path.read_bytes()
            response=io.BytesIO(data);response.headers={'Content-Length':str(len(data))}
            camera=CameraConfig('camera2','test','http://example.test/video.mp4')
            source=default_source_factory(camera)
            with patch('edge_vision.stream.build_opener') as opener:
                opener.return_value.open.return_value=response
                source.open();temporary=source._path
                frames=[source.read() for _ in range(3)]
                self.assertEqual([f.sequence for f in frames],[1,2,3])
                self.assertAlmostEqual((frames[2].captured_at-frames[0].captured_at).total_seconds(),.2)
                with self.assertRaises(EOFError):source.read()
                source.close();self.assertFalse(Path(temporary).exists())
            class Finished:
                def open(self):pass
                def read(self):raise EOFError()
                def close(self):pass
            calls=[]
            worker=StreamWorker(camera,lambda c:(calls.append(c.id) or Finished()),FrameBroker())
            worker._run();self.assertEqual(calls,['camera2']);self.assertEqual(worker.health().reconnects,0)

    def test_approved_auth_reference_is_exact_and_ephemeral(self):
        existing=CameraConfig('camera1','one','http://user:fixture@hanjin.dvrhost.net:84/live/video1.mjpg')
        target=CameraConfig('camera2','two','http://hanjin.dvrhost.net:84/live/video2.mjpg')
        self.assertIn('user:fixture@',existing_auth_for_same_origin(target,existing).stream_url)
        self.assertNotIn('@',target.stream_url)
        other=CameraConfig('camera2','two','http://other.test/download/video2.mp4')
        self.assertEqual(existing_auth_for_same_origin(other,existing),other)

    def test_redirect_rejected_before_forwarding_auth(self):
        source=HttpMp4FrameSource(CameraConfig('camera2','test','http://user:fixture@example.test/video.mp4'))
        with patch('edge_vision.stream.build_opener') as opener:
            opener.return_value.open.side_effect=ConnectionError('MP4 redirects are disabled')
            with self.assertRaises(ConnectionError):source.open()
            handler=opener.call_args.args[0]
            with self.assertRaises(ConnectionError):handler.redirect_request(None,None,None,None,None,None)
