from dataclasses import replace
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import tempfile,threading,unittest
import errno
from unittest.mock import patch
import cv2
import numpy as np
from edge_vision.domain import Frame
from edge_vision.field_capture import frame_as_jpeg
from edge_vision.config import JsonConfigStore
from edge_vision.stream import FrameBroker
from edge_vision.video_recording import VideoRecordingConfig,ReferenceSegmentRecorder,RealVideoSegmentRecorder,AsyncVideoRecorder,timed_frames,export_segment


ORIGIN=datetime(2026,10,5,tzinfo=timezone.utc)
def frame(t,value=0,camera="a",width=64):
    rgb=np.full((48,width,3),value,np.uint8)
    return Frame(camera,round(t*1000),ORIGIN+timedelta(seconds=t),rgb.tobytes(),width,48,"rgb24")


class VideoRecordingTests(unittest.TestCase):
    def test_real_spatial_gradual_motion_and_static_holds_across_four_segments(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder=RealVideoSegmentRecorder(VideoRecordingConfig(enabled=True,nominal_fps=10,segment_seconds=.5),directory,camera_id='a')
            for i in range(20):
                image=np.full((120,160,3),220,np.uint8)
                x=20+max(0,i-5);image[35:65,x:x+20]=20
                recorder.consume(Frame('a',i,ORIGIN+timedelta(seconds=i/10),image.tobytes(),160,120,'rgb24'))
            recorder.close(ORIGIN.timestamp()+2)
            positions=[];duration=0
            for path in recorder.video_paths:
                cap=cv2.VideoCapture(path);duration+=cap.get(cv2.CAP_PROP_FRAME_COUNT)/cap.get(cv2.CAP_PROP_FPS)
                while True:
                    ok,image=cap.read()
                    if not ok:break
                    pixels=np.where(image.mean(axis=2)<80);positions.append(float(pixels[1].mean()))
                cap.release()
            self.assertEqual(len(recorder.video_paths),4);self.assertEqual(len(positions),20);self.assertAlmostEqual(duration,2)
            self.assertGreater(recorder.suppressed,5);self.assertLess(max(positions[:5])-min(positions[:5]),1)
            self.assertGreater(positions[-1]-positions[0],10)
            self.assertTrue(all(b>=a-1 for a,b in zip(positions,positions[1:])))
    def test_mp4_non_aligned_boundaries_are_rejected_without_drift(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError,'boundary drift'):
                RealVideoSegmentRecorder(VideoRecordingConfig(enabled=True,nominal_fps=10,segment_seconds=.25),directory,camera_id='a')
            self.assertFalse(list(Path(directory).iterdir()))

    def test_sustained_backpressure_keeps_all_inference_frames_and_metrics(self):
        with tempfile.TemporaryDirectory() as directory:
            entered=threading.Event();release=threading.Event()
            recorder=RealVideoSegmentRecorder(VideoRecordingConfig(enabled=True,nominal_fps=10,queue_capacity=4),directory,camera_id='a')
            original=recorder.consume
            def blocked(item):entered.set();release.wait(3);original(item)
            recorder.consume=blocked;worker=AsyncVideoRecorder(recorder);broker=FrameBroker(capacity=1100,recording_consumer=worker)
            broker.publish(frame(0));self.assertTrue(entered.wait(1))
            for i in range(1,1000):broker.publish(frame(i/1000))
            self.assertEqual([broker.take().sequence for _ in range(1000)],list(range(1000)))
            status=worker.status();self.assertEqual(status['queue_depth'],4);self.assertEqual(status['queue_high_water'],4)
            self.assertEqual(status['submitted_frames']+status['queue_dropped'],1000)
            self.assertEqual(status['queue_dropped'],995)
            release.set();worker.close();self.assertEqual(worker.status()['queue_depth'],0)
            self.assertEqual(worker.status()['accepted_frames'],5)

    def test_disk_full_is_observable_and_preserves_partial_then_recovers(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);sentinel=root/'existing.txt';sentinel.write_text('keep')
            recorder=RealVideoSegmentRecorder(VideoRecordingConfig(enabled=True,nominal_fps=10),root,camera_id='a')
            worker=AsyncVideoRecorder(recorder)
            with patch('edge_vision.video_recording.Path.write_bytes',side_effect=OSError(errno.ENOSPC,'synthetic disk full')):
                worker.submit(frame(0));worker.queue.join()
            self.assertEqual(worker.status()['failures'],1);self.assertEqual(worker.status()['last_error'],'OSError')
            incomplete=list(root.rglob('index.json'));self.assertEqual(len(incomplete),1)
            self.assertFalse(json.loads(incomplete[0].read_text())['complete'])
            self.assertTrue((incomplete[0].parent/'video.partial.mp4').exists())
            worker.submit(frame(.1,100));worker.close()
            self.assertEqual(len(recorder.video_paths),1);self.assertEqual(sentinel.read_text(),'keep')
            self.assertTrue(incomplete[0].exists())
    def test_real_mp4_duration_gradual_motion_and_segmentation(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder=RealVideoSegmentRecorder(VideoRecordingConfig(enabled=True,nominal_fps=10,segment_seconds=.5),directory,camera_id='a')
            for i in range(10):recorder.consume(frame(i/10,i))
            recorder.close(ORIGIN.timestamp()+1)
            self.assertEqual(len(recorder.video_paths),2)
            values=[];duration=0
            for path in recorder.video_paths:
                cap=cv2.VideoCapture(path);duration+=cap.get(cv2.CAP_PROP_FRAME_COUNT)/cap.get(cv2.CAP_PROP_FPS)
                while True:
                    ok,image=cap.read()
                    if not ok:break
                    values.append(float(image.mean()))
                cap.release()
            self.assertAlmostEqual(duration,1);self.assertEqual(len(values),10)
            # MPEG-4 is lossy at these very dark values, but cumulative motion
            # must remain visible after suppressing near-identical inputs.
            self.assertGreater(values[-1]-values[0],3)
            self.assertGreater(recorder.suppressed,0)
            self.assertTrue(all(b>=a-1 for a,b in zip(values,values[1:])))
            self.assertGreaterEqual(len(list(timed_frames(recorder.segment_paths[0]))),2)

    def test_real_mp4_gap_and_encoder_failure_preserve_incomplete(self):
        with tempfile.TemporaryDirectory() as directory:
            settings=VideoRecordingConfig(enabled=True,nominal_fps=10)
            recorder=RealVideoSegmentRecorder(settings,directory,camera_id='a')
            recorder.consume(frame(0));recorder.consume(frame(4,100));recorder.close()
            self.assertEqual(len(recorder.video_paths),2)
            self.assertEqual(recorder.discontinuities[0]['reason'],'missing_time_interval')
            self.assertEqual(recorder.video_frames,2)
            failed=RealVideoSegmentRecorder(settings,Path(directory)/'failed',camera_id='a')
            with patch('edge_vision.video_recording.cv2.VideoWriter') as writer:
                writer.return_value.isOpened.return_value=False
                with self.assertRaises(RuntimeError):failed.consume(frame(0))
            index=next((Path(directory)/'failed').rglob('index.json'))
            self.assertFalse(json.loads(index.read_text())['complete'])

    def test_real_mp4_odd_resolution_is_padded_without_cropping(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder=RealVideoSegmentRecorder(VideoRecordingConfig(enabled=True,nominal_fps=10),directory,camera_id='a')
            recorder.consume(frame(0,100,width=65));recorder.close()
            cap=cv2.VideoCapture(recorder.video_paths[0]);ok,image=cap.read();cap.release()
            self.assertTrue(ok);self.assertEqual(image.shape[:2],(48,66))
            index=json.loads(Path(recorder.segment_paths[0]).read_text())
            self.assertEqual(index['width'],65);self.assertEqual(index['video']['width'],66)
    def test_broker_recording_consumer_does_not_remove_inference_frames(self):
        with tempfile.TemporaryDirectory() as directory:
            store=JsonConfigStore(Path(directory)/"config.json")
            store.save_video_recording(VideoRecordingConfig(enabled=True,output_directory="segments"),camera_id="a")
            recorder=AsyncVideoRecorder.from_config_store(store,"a");broker=FrameBroker(capacity=3,recording_consumer=recorder)
            for t in (0,.1,.2):broker.publish(frame(t))
            self.assertEqual([broker.take().sequence for _ in range(3)],[0,100,200])
            recorder.close();self.assertEqual(recorder.status()["accepted_frames"],3)
            self.assertEqual(recorder.status()["stored_frames"],1)
            class Failure:
                def submit(self,f):raise OSError("fixture")
            broken=FrameBroker(recording_consumer=Failure());broken.publish(frame(0))
            self.assertEqual(broken.take().sequence,0);self.assertEqual(broken.last_recording_error,"OSError")
    def recorder(self,root,**values):return ReferenceSegmentRecorder(VideoRecordingConfig(enabled=True,nominal_fps=10,**values),root,camera_id="a")

    def test_static_noise_slow_change_large_change_and_exact_hold_decode(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);recorder=self.recorder(root)
            for t,value in ((0,0),(.1,0),(.2,1),(.3,2),(.4,3),(.5,100)):
                recorder.consume(frame(t,value))
            recorder.close(ORIGIN.timestamp()+.6)
            self.assertEqual((recorder.accepted,recorder.stored,recorder.suppressed),(6,3,3))
            index=Path(recorder.segment_paths[0]);decoded=list(timed_frames(index))
            self.assertEqual(len(decoded),3);self.assertAlmostEqual(sum(d for _,d,_ in decoded),.6,places=5)
            self.assertAlmostEqual(decoded[1][0],.4,places=5)
            export=root/"playback.avi";result=export_segment(index,export,10)
            self.assertEqual(result["frame_count"],6)
            capture=cv2.VideoCapture(str(export));values=[]
            while True:
                ok,image=capture.read()
                if not ok:break
                values.append(float(image.mean()))
            capture.release();self.assertEqual(len(values),6)
            self.assertLess(values[3],2);self.assertGreater(values[4],2);self.assertGreater(values[5],90)

    def test_boundaries_first_frame_force_keyframe_tail_and_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);recorder=self.recorder(root,segment_seconds=.3,maximum_hold_seconds=.15)
            for t in (0,.1,.2,.3,.4,.5):recorder.consume(frame(t))
            recorder.close(ORIGIN.timestamp()+.6)
            self.assertEqual(len(recorder.segment_paths),2)
            for path in recorder.segment_paths:
                index=json.loads(Path(path).read_text());self.assertAlmostEqual(index["duration_seconds"],.3,places=5)
                self.assertEqual(index["keyframes"][0]["pts"],0)
                self.assertTrue(all(b["pts"]>a["pts"] for a,b in zip(index["samples"],index["samples"][1:])))
            old=set(recorder.segment_paths);restart=self.recorder(root);restart.consume(frame(0));restart.close()
            self.assertTrue(old.isdisjoint(restart.segment_paths));self.assertTrue(all(Path(p).exists() for p in old))

    def test_non_aligned_boundary_carries_previous_frame_without_acceleration(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder=self.recorder(Path(directory),segment_seconds=.25)
            recorder.consume(frame(0,0));recorder.consume(frame(.2,100));recorder.consume(frame(.4,200));recorder.close(ORIGIN.timestamp()+.5)
            durations=[sum(d for _,d,_ in timed_frames(p)) for p in recorder.segment_paths]
            self.assertEqual(len(durations),2);self.assertAlmostEqual(sum(durations),.5,places=5)
            self.assertEqual(recorder.status()["stored_boundary_frames"],1)
            self.assertEqual(recorder.status()["stored_input_frames"]+recorder.suppressed,recorder.accepted)
            last=list(timed_frames(recorder.segment_paths[1]));self.assertEqual(last[0][0],0)
            self.assertGreater(last[0][2].mean(),90);self.assertLess(last[0][2].mean(),110)

    def test_bad_pts_missing_timestamp_size_change_gap_and_camera_isolation(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder=self.recorder(Path(directory));recorder.consume(frame(0))
            for invalid in (frame(0),frame(-.1),frame(.1,camera="b"),replace(frame(.1),captured_at=ORIGIN.replace(tzinfo=None))):
                with self.assertRaises(ValueError):recorder.consume(invalid)
            recorder.consume(frame(.1,width=80));recorder.consume(frame(4,width=80));recorder.close()
            self.assertEqual([d["reason"] for d in recorder.discontinuities],["size_change","missing_time_interval"])
            self.assertEqual(len(recorder.segment_paths),3)
            second=ReferenceSegmentRecorder(VideoRecordingConfig(enabled=True),Path(directory),camera_id="b")
            second.consume(frame(0,camera="b"));second.close();self.assertNotEqual(Path(second.segment_paths[0]).parent.parent,Path(recorder.segment_paths[0]).parent.parent)

    def test_codec_storage_failure_and_incomplete_restart_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);recorder=self.recorder(root)
            encoded=replace(frame(0),payload=frame_as_jpeg(frame(0)),codec="mjpeg")
            with patch("edge_vision.video_recording.cv2.imencode",return_value=(False,None)):
                with self.assertRaises(RuntimeError):recorder.consume(encoded)
            incomplete=list(root.rglob("index.json"));self.assertEqual(len(incomplete),1)
            with self.assertRaises(ValueError):list(timed_frames(incomplete[0]))
            recorder.consume(frame(.1));recorder.close();self.assertTrue(incomplete[0].exists())
            blocker=root/"blocked";blocker.write_text("file")
            broken=self.recorder(blocker)
            with self.assertRaises(OSError):broken.consume(frame(0))

    def test_bounded_async_queue_failure_and_off(self):
        with tempfile.TemporaryDirectory() as directory:
            entered=threading.Event();release=threading.Event()
            recorder=self.recorder(Path(directory),queue_capacity=1);original=recorder.consume
            def blocked(f):entered.set();release.wait(2);original(f)
            recorder.consume=blocked;worker=AsyncVideoRecorder(recorder)
            self.assertTrue(worker.submit(frame(0)));self.assertTrue(entered.wait(1))
            self.assertTrue(worker.submit(frame(.1)));self.assertFalse(worker.submit(frame(.2)))
            release.set();worker.close();self.assertEqual(worker.status()["queue_dropped"],1)
            self.assertEqual(worker.status()["accepted_frames"],2)
            disabled=AsyncVideoRecorder(ReferenceSegmentRecorder(VideoRecordingConfig(),Path(directory)/"off",camera_id="a"))
            self.assertFalse(disabled.submit(frame(0)));disabled.close();self.assertFalse((Path(directory)/"off").exists())
            broken=self.recorder(Path(directory)/"bad")
            broken.consume=lambda f:(_ for _ in ()).throw(RuntimeError("encoder failed"))
            failing=AsyncVideoRecorder(broken);failing.submit(frame(0));failing.close()
            self.assertEqual(failing.status()["failures"],1);self.assertEqual(failing.status()["last_error"],"RuntimeError")

    def test_config_camera_overrides_preserve_other_sections(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"cameras.json";path.write_text(json.dumps({"schema_version":1,"cameras":[],"custom":7}))
            store=JsonConfigStore(path);store.save_video_recording(VideoRecordingConfig())
            store.save_video_recording(VideoRecordingConfig(enabled=True,segment_seconds=60),camera_id="a")
            self.assertTrue(store.load_video_recording("a").enabled);self.assertFalse(store.load_video_recording("b").enabled)
            self.assertEqual(store.load_video_recording("a").segment_seconds,60);self.assertEqual(json.loads(path.read_text())["custom"],7)
        for values in ({"enabled":1},{"segment_seconds":0},{"queue_capacity":0},{"mean_difference_threshold":2}):
            with self.assertRaises(ValueError):VideoRecordingConfig(**values)
