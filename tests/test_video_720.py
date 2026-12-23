import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QSize
from PySide6.QtMultimedia import QMediaPlayer, QVideoFrame, QVideoFrameFormat
from PySide6.QtWidgets import QApplication
from media_categorizer.preview_720 import fit_720, scale_frame
from media_categorizer.video_export import CREATE_FLAGS, ExportCancelled, ReduceQuality, probe, signature, tool
from media_categorizer.video_editor import VideoEditor
from media_categorizer_v4_5 import MediaCategorizer


def ffmpeg(*args):
    return subprocess.run([tool('ffmpeg'), '-v', 'error', '-nostdin', '-y', *map(str, args)],
                          check=True, capture_output=True, timeout=60, creationflags=CREATE_FLAGS).stdout


class Video720Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = tempfile.TemporaryDirectory()
        cls.folder = Path(cls.tmp.name)
        cls.source = cls.folder / 'source.mp4'
        ffmpeg('-f', 'lavfi', '-i', 'testsrc2=size=1920x1080:rate=24000/1001:duration=1',
               '-f', 'lavfi', '-i', 'sine=frequency=250:duration=1', '-map', '0:v', '-map', '1:a',
               '-map', '1:a', '-c:v', 'libx264', '-threads', '2', '-preset', 'ultrafast',
               '-metadata', 'title=Clip', '-c:a', 'aac', cls.source)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.path = self.folder / 'Копия.mp4'
        shutil.copyfile(self.source, self.path)

    def test_fit_does_not_upscale_or_stretch(self):
        for size, result in [((640, 480), (640, 480)), ((1920,1080), (1280,720)),
                             ((2160,3840), (720,1280)), ((1440,1080), (960,720)),
                             ((1080,1080), (720,720)), ((2560,1080), (1280,540))]:
            self.assertEqual(fit_720(*size), result)

    def test_native_preview_keeps_yuv_channels_time_and_orientation(self):
        for size in ((3840,2160),(1920,1080),(2160,3840),(1600,900)):
            fmt = QVideoFrameFormat(QSize(*size), QVideoFrameFormat.Format_NV12)
            src = QVideoFrame(fmt)
            src.setStartTime(123456)
            src.setEndTime(163456)
            src.setMirrored(True)
            self.assertTrue(src.map(QVideoFrame.WriteOnly))
            try:
                src.bits(0)[:] = bytes([80]) * src.mappedBytes(0)
                src.bits(1)[:] = bytes([90,200]) * (src.mappedBytes(1)//2)
            finally:
                src.unmap()
            out = scale_frame(src)
            self.assertEqual(out.size().toTuple(), fit_720(*size))
            self.assertEqual((out.startTime(), out.endTime()), (123456, 163456))
            self.assertTrue(out.mirrored())
            self.assertTrue(out.map(QVideoFrame.ReadOnly))
            try:
                self.assertEqual(out.bits(0)[20], 80)
                self.assertEqual(bytes(out.bits(1)[:4]), bytes([90,200,90,200]))
            finally:
                out.unmap()

    def test_rotation_tracks_and_second_click_are_lossless_for_audio(self):
        target = self.folder / 'Поворот.mov'
        ffmpeg('-display_rotation', '90', '-i', self.path, '-map', '0', '-c', 'copy', target)
        def audio():
            return ffmpeg('-i', target, '-map', '0:a', '-c', 'copy', '-f', 'streamhash', 'pipe:1')
        before, data = audio(), probe(target)
        result = ReduceQuality().run(target, signature(target))
        self.assertEqual((result['width'], result['height']), (720,1280))
        self.assertEqual(len(result['audio']), 2)
        self.assertEqual(audio(), before)
        self.assertEqual(result['stream']['avg_frame_rate'], data['stream']['avg_frame_rate'])
        self.assertEqual(result['container']['tags']['title'], 'Clip')
        stat = signature(target)
        self.assertTrue(ReduceQuality().run(target, stat)['unchanged'])
        self.assertEqual(signature(target), stat)

    def test_write_failures_and_changed_source_never_replace_file(self):
        expected = signature(self.path)
        with patch('media_categorizer.video_export.os.replace', side_effect=PermissionError('locked')):
            with self.assertRaises(PermissionError):
                ReduceQuality().run(self.path, expected)
        self.assertEqual(self.source.read_bytes(), self.path.read_bytes())
        self.assertFalse(list(self.folder.glob('*.part')))
        job = ReduceQuality()
        job.cancel()
        with self.assertRaises(ExportCancelled):
            job.run(self.path, expected)
        self.path.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            ReduceQuality().run(self.path, expected)
        self.assertEqual(self.path.read_bytes(), b'changed')

    def wait_until(self, ready):
        deadline = time.monotonic() + 40
        while not ready() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(ready())

    def test_preload_stays_silent_and_presents_frame_before_next_event(self):
        with patch.dict(os.environ, {'MEDIACATEGORIZER_HOME': str(self.folder / 'preload-cfg')}):
            window = MediaCategorizer()
            window.files, window.current_index = [self.path, self.source], 0
            try:
                window.showNormal()
                window.show_current_file()
                standby = window.video_slots[1 - window.active_video_slot]
                self.wait_until(lambda: 'ready_frame' in standby)
                first = standby['ready_frame']
                self.assertEqual(first.size(), QSize(1280,720))
                self.assertEqual(first.startTime(), 0)
                self.assertTrue(standby['audio'].isMuted())
                self.assertEqual(standby['player'].playbackState(), QMediaPlayer.PausedState)
                self.assertEqual(standby['player'].position(), 0)
                self.assertTrue(window._preload_matches(standby, self.source))
                with patch('media_categorizer_v4_5.video_signature', return_value=('changed',)):
                    self.assertFalse(window._preload_matches(standby, self.source))
                window.speed_combo.setCurrentIndex(window.speed_combo.findData(3.0))
                window.next_file()
                self.assertIs(window._active_player(), standby['player'])
                self.assertEqual(window.video_canvas.videoSink().videoFrame(), first)
                self.assertEqual(window.current_file, self.source)
                self.assertFalse(standby['audio'].isMuted())
                self.assertEqual(standby['player'].playbackRate(), 3.)
                self.wait_until(lambda: standby['player'].position() > 0)
                self.assertEqual(self.source.read_bytes(), self.path.read_bytes())
                window.previous_file()
                standby = window.video_slots[1 - window.active_video_slot]
                self.wait_until(lambda: 'ready_frame' in standby)
                window.stop_all_video()
                self.assertFalse(window.preload_timer.isActive())
                self.assertNotIn('ready_frame', standby)
                self.assertTrue(standby['player'].source().isEmpty())
            finally:
                self.dispose_window(window)

    def dispose_window(self, window):
        from PySide6.QtCore import QEvent
        window.close()
        window.audio_pool.waitForDone()
        window.loading_pool.waitForDone()
        window.thread_pool.waitForDone()
        window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def test_live_view_editor_and_explicit_replacement(self):
        with patch.dict(os.environ, {'MEDIACATEGORIZER_HOME': str(self.folder / 'cfg')}):
            window = MediaCategorizer()
            window.files, window.current_index = [self.path], 0
            try:
                window.showNormal()
                window.show_current_file()
                sink = window.video_canvas.videoSink()
                self.wait_until(lambda: sink.videoFrame().isValid())
                self.assertEqual(sink.videoFrame().size(), QSize(1280,720))
                self.assertEqual(window.current_file, self.path)
                self.assertTrue(window.reduce_quality_btn.isVisible())
                window.stop_all_video()
                editor = VideoEditor(self.path, window)
                try:
                    self.wait_until(lambda: editor.video.videoSink().videoFrame().isValid())
                    self.assertEqual(editor.video.videoSink().videoFrame().size(), QSize(1280,720))
                    self.assertEqual(editor.info['width'], 1920)
                    self.assertEqual(editor.path, self.path)
                finally:
                    editor.reject()
                    editor.deleteLater()
                    self.app.processEvents()
                self.assertEqual(self.path.read_bytes(), self.source.read_bytes())
                window.show_current_file()
                window.reduce_quality_btn.click()
                self.assertTrue(window.file_reservations.is_busy(self.path))
                self.assertFalse(window.remove_audio_btn.isEnabled())
                self.assertTrue(window.render_progress.isVisible())
                self.wait_until(lambda: window.active_audio_removal is None)
                self.assertEqual(probe(self.path)['width'],1280,window.statusBar().currentMessage())
                self.assertEqual(len(probe(self.path)['audio']),2)
                self.assertFalse(window.file_reservations.is_busy(self.path))
                self.wait_until(lambda: sink.videoFrame().isValid())
                self.assertEqual(sink.videoFrame().size(), QSize(1280,720))
            finally:
                self.dispose_window(window)
