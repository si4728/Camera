import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from edge_vision.config import JsonConfigStore
from edge_vision.domain import CameraConfig
from edge_vision.stream import default_source_factory,FFmpegFrameSource,HttpMjpegFrameSource
from edge_vision.youtube_source import YouTubeFrameSource,is_youtube_url


class YouTubeSourceTests(unittest.TestCase):
    def test_host_matching_and_factory(self):
        for url in ('https://www.youtube.com/watch?v=test','https://youtu.be/test','https://www.youtube.com/live/test'):
            self.assertTrue(is_youtube_url(url))
            self.assertIsInstance(default_source_factory(CameraConfig('camera5','YouTube',url)),YouTubeFrameSource)
        self.assertFalse(is_youtube_url('https://youtube.com.example.test/a'))
        self.assertIsInstance(default_source_factory(CameraConfig('a','A','http://example.test/a.mjpg')),HttpMjpegFrameSource)

    def test_resolution_refreshes_and_does_not_replace_original_page_url(self):
        camera=CameraConfig('camera5','YouTube','https://www.youtube.com/watch?v=test')
        source=YouTubeFrameSource(camera)
        with patch('edge_vision.youtube_source.subprocess.run',return_value=Mock(returncode=0,stdout='https://media.example.test/first\n')) as resolve,patch.object(FFmpegFrameSource,'open') as opened:
            source.open()
            self.assertEqual(source.camera.stream_url,'https://media.example.test/first')
            self.assertEqual(camera.stream_url,'https://www.youtube.com/watch?v=test')
            resolve.return_value.stdout='https://media.example.test/second\n'
            source.open()
            self.assertEqual(source.camera.stream_url,'https://media.example.test/second')
            self.assertEqual(opened.call_count,2)
            self.assertIn('--no-playlist',resolve.call_args.args[0])

    def test_failure_and_timeout_do_not_open_decoder(self):
        source=YouTubeFrameSource(CameraConfig('camera5','YouTube','https://youtu.be/test'))
        with patch('edge_vision.youtube_source.subprocess.run',return_value=Mock(returncode=1,stdout='')),patch.object(FFmpegFrameSource,'open') as opened:
            with self.assertRaises(ConnectionError):source.open()
            opened.assert_not_called()
        with patch('edge_vision.youtube_source.subprocess.run',side_effect=subprocess.TimeoutExpired('yt-dlp',45)):
            with self.assertRaises(ConnectionError):source.open()

    def test_quarter_speed_paces_frames_without_skipping(self):
        source=YouTubeFrameSource(CameraConfig('camera5','YouTube','https://youtu.be/test'))
        source.source_fps=20
        first=Mock();second=Mock()
        with patch.object(FFmpegFrameSource,'read',side_effect=[first,second]) as read,patch('edge_vision.youtube_source.time.monotonic',return_value=100),patch.object(source._playback_stop,'wait',return_value=False) as wait:
            self.assertIs(source.read(),first)
            self.assertIs(source.read(),second)
            self.assertAlmostEqual(wait.call_args.args[0],.2)
            self.assertEqual(read.call_count,2)

    def test_speed_validation_and_normal_speed(self):
        for speed in (0,.1,3,float('nan'),True):
            with self.assertRaises(ValueError):CameraConfig('a','A','https://youtu.be/test',youtube_playback_speed=speed).validate()
        source=YouTubeFrameSource(CameraConfig('camera5','YouTube','https://youtu.be/test',youtube_playback_speed=1))
        source.source_fps=20
        with patch.object(FFmpegFrameSource,'read'),patch('edge_vision.youtube_source.time.monotonic',return_value=100),patch.object(source._playback_stop,'wait',return_value=False) as wait:
            source.read();source.read()
            self.assertAlmostEqual(wait.call_args.args[0],.05)
        source.close()
        with self.assertRaises(EOFError):source.read()

    def test_six_card_dashboard_uses_finite_previews_and_keeps_controls(self):
        import io
        from edge_vision.web import WebApplication
        from edge_vision.stream import StreamSupervisor
        for count in (5,6):
            cameras=[CameraConfig(f'camera{i}',f'Camera {i}',f'rtsp://example.test/{i}') for i in range(1,count+1)]
            handler_type=WebApplication(cameras,StreamSupervisor(lambda c:None)).handler_type()
            handler=handler_type.__new__(handler_type)
            handler._headers=Mock();handler.wfile=io.BytesIO()
            handler._dashboard()
            page=handler.wfile.getvalue().decode('utf-8')
            if count==6:
                self.assertIn('src="/api/v1/cameras/camera6/snapshot"',page)
                self.assertEqual(page.count('data-snapshot-mode="true"'),6)
            else:self.assertIn('src="/api/v1/cameras/camera5/snapshot"',page)
            self.assertEqual(page.count('class="roi-toggle"'),count)
            self.assertEqual(page.count('class="recording-toggle"'),count)

    def test_six_cameras_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            store=JsonConfigStore(Path(directory)/'cameras.json')
            cameras=[CameraConfig(f'camera{i}',f'Camera {i}',f'rtsp://example.test/{i}') for i in range(1,5)]
            cameras.append(CameraConfig('camera5','YouTube','https://www.youtube.com/watch?v=wkH1sC6pJe4'))
            cameras.append(CameraConfig('camera6','YouTube Shorts','https://www.youtube.com/shorts/i32dmMugh94'))
            store.save_cameras(cameras)
            self.assertEqual(len(store.load_cameras()),6)
