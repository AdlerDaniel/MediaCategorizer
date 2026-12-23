import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import hashlib
from pathlib import Path
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from media_categorizer.playback import PreviewSeeker
from media_categorizer.preview_cache import PreviewJob, PreviewCache, cache_key, needs_preview, prune_cache
from media_categorizer.video_export import ExportCancelled, probe, signature, tool, CREATE_FLAGS


class OriginalQualityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_live_720_enabled_once_and_explicit_opt_out_persists(self):
        from media_categorizer.settings import migrate_video_preview_policy
        for settings in ({}, {'smooth_video_preview': True}, {'smooth_video_preview': False}):
            settings['categories'] = [{'name': 'KEEP'}]
            migrate_video_preview_policy(settings)
            self.assertTrue(settings['smooth_video_preview'])
            self.assertEqual(settings['categories'], [{'name': 'KEEP'}])
        settings = dict(video_preview_policy='live-720-v2', smooth_video_preview=False)
        migrate_video_preview_policy(settings)
        self.assertFalse(settings['smooth_video_preview'])

    def test_native_viewer_preserves_source_and_rotation_without_compounding(self):
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QImage
        from PySide6.QtMultimedia import QVideoFrame
        from PySide6.QtMultimediaWidgets import QVideoWidget
        from media_categorizer.settings import save_settings
        from media_categorizer_v4_5 import MediaCategorizer
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'APPDATA': folder}):
            save_settings(dict(window_maximized=False, smooth_video_preview=True))
            window = MediaCategorizer()
            try:
                self.assertIsInstance(window.video_canvas, QVideoWidget)
                self.assertTrue(window.smooth_preview_action.isChecked())
                path = Path(folder) / 'video.mp4'
                window.current_file = path
                slot = window.video_slots[window.active_video_slot]
                slot['path'] = path
                slot['preloading'] = False
                frame = QVideoFrame(QImage(160, 90, QImage.Format_RGB32))
                window._on_active_native_video_frame(frame)
                with patch.object(window.preview_cache, 'request') as request:
                    window._request_optimized_preview(path)
                    request.assert_called_once_with(path)
                for angle in (90, 180, 270, 0):
                    window.rotate_current_view(90)
                    current = window.video_canvas.videoSink().videoFrame()
                    self.assertEqual(current.rotation().value, angle)
                    self.assertEqual(current.size(), QSize(160, 90))
                    window._on_metadata_changed(window.active_video_slot)
                    self.assertEqual(window.video_canvas.videoSink().videoFrame().rotation().value, angle)
                self.assertEqual(slot['source_rotations'], (0, 0))
            finally:
                window.close()
                window.deleteLater()
                self.app.processEvents()


class SeekTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.positions = []
        self.player = SimpleNamespace(duration=lambda: 10000, setPosition=self.positions.append)
        self.seeker = PreviewSeeker(lambda: self.player)

    def tearDown(self):
        self.seeker.cancel()

    def frame(self, stamp):
        return SimpleNamespace(isValid=lambda: True, startTime=lambda: stamp * 1000,
                               endTime=lambda: (stamp + 33) * 1000)

    def test_rapid_seeks_wait_for_frame_and_keep_only_latest(self):
        self.seeker.request(1000)
        for stamp in (2000, 3000, 7000):
            self.seeker.request(stamp)
        self.assertEqual(self.positions, [1000])
        self.seeker.frame_ready(self.frame(0))  # stale frame must not unlock decoder
        self.assertEqual(self.positions, [1000])
        self.seeker.sent_at -= .05
        self.seeker.frame_ready(self.frame(1000))
        self.assertEqual(self.positions, [1000, 7000])

    def test_release_commits_final_target_and_cancel_drops_old_file_seek(self):
        self.seeker.request(1000)
        self.seeker.request(9000)
        self.seeker.finish()
        self.assertEqual(self.positions, [1000, 9000])
        self.seeker.request(3000)
        self.seeker.cancel()
        self.seeker._dispatch()
        self.assertEqual(self.positions, [1000, 9000])
        self.assertFalse(self.seeker.timer.isActive())

    def test_missing_frame_has_bounded_watchdog_and_targets_are_clamped(self):
        self.seeker.request(-100)
        self.seeker.request(20000)
        self.seeker.sent_at -= .3
        self.seeker._dispatch()
        self.assertEqual(self.positions, [0, 10000])

    def test_frame_wait_uses_real_vfr_timestamp_span(self):
        self.seeker.request(3000)
        self.seeker.frame_ready(SimpleNamespace(isValid=lambda: True,
                                               startTime=lambda: 2800000, endTime=lambda: 3200000))
        self.assertIsNone(self.seeker.in_flight)

    def test_editor_uses_same_scheduler(self):
        from media_categorizer.video_editor import VideoEditor
        editor = SimpleNamespace(scrubbing=True, preview_seeker=self.seeker)
        VideoEditor.request_preview_seek(editor, 120)
        VideoEditor.request_preview_seek(editor, 480)
        VideoEditor.end_scrub(editor)
        self.assertEqual(self.positions, [120, 480])
        self.assertFalse(editor.scrubbing)

    def test_viewer_restore_waits_for_loading_new_source(self):
        from PySide6.QtMultimedia import QMediaPlayer
        from media_categorizer_v4_5 import MediaCategorizer
        events = []
        slot = dict(player=SimpleNamespace(setPosition=lambda p: events.append(p),
                                          play=lambda: events.append('play')),
                    restore_preview=dict(position=1400, playing=False))
        viewer = SimpleNamespace(active_video_slot=0, video_slots=[slot],
                                 _sync_video_audio=lambda: None,
                                 _restore_after_audio_removal=lambda _: None)
        # Qt emits the old media's Loaded status while stopping it in setSource.
        MediaCategorizer._on_media_status(viewer, 0, QMediaPlayer.LoadedMedia)
        self.assertEqual(events, [])
        self.assertIn('restore_preview', slot)
        MediaCategorizer._on_media_status(viewer, 0, QMediaPlayer.LoadingMedia)
        MediaCategorizer._on_media_status(viewer, 0, QMediaPlayer.LoadedMedia)
        MediaCategorizer._on_media_status(viewer, 0, QMediaPlayer.BufferedMedia)
        self.assertEqual(events, [1400, 'play'])
        self.assertEqual(slot['pause_preview_at'], 1400)

    def test_editor_restore_ignores_old_loaded_status(self):
        from PySide6.QtMultimedia import QMediaPlayer
        from media_categorizer.video_editor import VideoEditor
        events = []
        editor = SimpleNamespace(preview_restore=dict(position=2400, playing=True), warming_preview=False,
                                 player=SimpleNamespace(setPosition=events.append,
                                                        play=lambda: events.append('play')))
        VideoEditor.warm_status(editor, QMediaPlayer.LoadedMedia)
        self.assertEqual(events, [])
        VideoEditor.warm_status(editor, QMediaPlayer.LoadingMedia)
        VideoEditor.warm_status(editor, QMediaPlayer.LoadedMedia)
        self.assertEqual(events, [2400, 'play'])

    def test_editor_transition_keeps_loading_until_new_frame_without_rewinding(self):
        from media_categorizer.video_editor import VideoEditor
        events = []
        editor = SimpleNamespace(preview_restore=dict(position=2400, playing=False), warming_preview=True,
                                 player=SimpleNamespace(pause=lambda: events.append('pause'), setPosition=events.append))
        VideoEditor.warm_frame(editor, self.frame(2400))  # held frame from old source
        self.assertTrue(editor.warming_preview)
        self.assertEqual(events, [])
        editor.preview_restore['started'] = True
        VideoEditor.warm_frame(editor, self.frame(0))
        self.assertTrue(editor.warming_preview)
        VideoEditor.warm_frame(editor, self.frame(2400))
        self.assertFalse(editor.warming_preview)
        self.assertIsNone(editor.preview_restore)
        self.assertEqual(events, ['pause', 2400])

    def test_source_switch_stops_old_backend_before_arming_restore(self):
        from PySide6.QtMultimedia import QMediaPlayer
        from media_categorizer_v4_5 import MediaCategorizer
        from media_categorizer.video_editor import VideoEditor
        frame = SimpleNamespace(isValid=lambda: False)
        sink = SimpleNamespace(videoFrame=lambda: frame)
        events = []
        player = SimpleNamespace(setPosition=events.append, play=lambda: events.append('play'))
        slot = dict(player=player, restore_preview=dict(position=999, playing=True))
        viewer = SimpleNamespace(active_video_slot=0, video_slots=[slot],
                                 video_canvas=SimpleNamespace(videoSink=lambda: sink),
                                 preview_seeker=SimpleNamespace(cancel=lambda: None),
                                 _sync_video_audio=lambda: None,
                                 _restore_after_audio_removal=lambda _: None)
        def stop():
            events.append('stop')
            self.assertNotIn('restore_preview', slot)
            MediaCategorizer._on_media_status(viewer, 0, QMediaPlayer.LoadedMedia)
        def source(url):
            events.append('source')
            MediaCategorizer._on_media_status(viewer, 0, QMediaPlayer.LoadingMedia)
            MediaCategorizer._on_media_status(viewer, 0, QMediaPlayer.LoadedMedia)
        player.stop, player.setSource = stop, source
        MediaCategorizer._switch_preview_source(viewer, Path('preview.mp4'), dict(position=2400, playing=True))
        self.assertEqual(events, ['stop', 'source', 2400, 'play'])
        editor = SimpleNamespace(player=player, video=viewer.video_canvas,
                                 preview_seeker=viewer.preview_seeker, preview_restore=None, warming_preview=True)
        def editor_stop():
            self.assertIsNone(editor.preview_restore)
            self.assertFalse(editor.warming_preview)
        player.stop = editor_stop
        player.setSource = lambda url: None
        VideoEditor.switch_preview_source(editor, Path('preview.mp4'), dict(position=2400, playing=False))
        self.assertEqual(editor.preview_restore['position'], 2400)
        self.assertTrue(editor.warming_preview)


class PreviewCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.source = cls.root / 'source.mp4'
        cls.ffmpeg('-f', 'lavfi', '-i', 'testsrc2=size=480x270:rate=60:duration=2',
                   '-f', 'lavfi', '-i', 'sine=duration=2', '-c:v', 'libx264',
                   '-threads', '2', '-c:a', 'aac', cls.source)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    @staticmethod
    def ffmpeg(*args):
        subprocess.run([tool('ffmpeg'), '-v', 'error', '-nostdin', '-y', *map(str, args)],
                       check=True, capture_output=True, timeout=45, creationflags=CREATE_FLAGS)

    def test_cached_copy_preserves_source_audio_duration_and_reuses_valid_output(self):
        before = hashlib.sha256(self.source.read_bytes()).hexdigest()
        folder = self.root / 'cache'
        result, info = PreviewJob().run(self.source, signature(self.source), folder)
        data = probe(result)
        self.assertEqual(data['stream']['avg_frame_rate'], '30/1')
        self.assertTrue(data['audio'])
        self.assertAlmostEqual(data['duration'], info['duration'], delta=.05)
        self.assertEqual((data['width'], data['height']), (480, 270))
        self.assertEqual(before, hashlib.sha256(self.source.read_bytes()).hexdigest())
        with patch('media_categorizer.preview_cache.subprocess.Popen', side_effect=AssertionError('Re-encoded')):
            # probe uses its own module's subprocess.run, which calls Popen too;
            # patch probe here so this assertion applies only to the encoder.
            with patch('media_categorizer.preview_cache.probe', side_effect=[info, data]):
                again, _ = PreviewJob().run(self.source, signature(self.source), folder)
        self.assertEqual(result, again)
        self.assertFalse(list(folder.glob('*.part')))

    def test_cancel_and_changed_source_never_publish_or_touch_original(self):
        folder = self.root / 'cancelled'
        before = self.source.read_bytes()
        job = PreviewJob()
        with self.assertRaises(ExportCancelled):
            job.run(self.source, signature(self.source), folder, prepared=job.cancel)
        self.assertFalse(list(folder.glob('*.mp4')))
        self.assertFalse(list(folder.glob('*.part')))
        self.assertEqual(before, self.source.read_bytes())
        with self.assertRaises(ValueError):
            PreviewJob().run(self.source, (0, 0, 0, 0), folder)

    def test_rotation_and_anamorphic_pixels_keep_display_aspect(self):
        rotated = self.root / 'rotated.mp4'
        self.ffmpeg('-display_rotation', '90', '-i', self.source, '-c', 'copy', rotated)
        result, info = PreviewJob().run(rotated, signature(rotated), self.root / 'rotated-cache')
        data = probe(result)
        self.assertLess(data['width'], data['height'])
        self.assertAlmostEqual(data['width'] / data['height'], info['width'] / info['height'], delta=.01)
        anamorphic = self.root / 'anamorphic.mp4'
        self.ffmpeg('-i', self.source, '-vf', 'setsar=2', '-c:v', 'libx264', '-threads', '2',
                    '-c:a', 'copy', anamorphic)
        result, info = PreviewJob().run(anamorphic, signature(anamorphic), self.root / 'sar-cache')
        data = probe(result)
        self.assertEqual(data['stream']['sample_aspect_ratio'], '1:1')
        self.assertAlmostEqual((data['width'] / data['height']) / (info['width'] / info['height']), 1., delta=.01)

    def test_preview_selection_preserves_hdr_and_small_normal_video(self):
        info = probe(self.source)
        self.assertTrue(needs_preview(info))
        info['stream']['avg_frame_rate'] = '30/1'
        self.assertFalse(needs_preview(info))
        info['stream']['codec_name'] = 'hevc'
        self.assertTrue(needs_preview(info))
        info['stream']['color_transfer'] = 'smpte2084'
        self.assertFalse(needs_preview(info))

    def test_small_long_gop_video_is_optimized_but_short_gop_is_left_alone(self):
        for name, gop, expected in [('sparse', 120, True), ('frequent', 6, False)]:
            path = self.root / (name + '.mp4')
            self.ffmpeg('-i', self.source, '-r', '30', '-c:v', 'libx264', '-threads', '2',
                        '-g', str(gop), '-sc_threshold', '0', '-an', path)
            self.assertFalse(needs_preview(probe(path)))
            result, _ = PreviewJob().run(path, signature(path), self.root / (name + '-cache'))
            self.assertEqual(result is not None, expected)

    def test_replacement_changes_cache_key_and_stale_result_is_ignored(self):
        state = signature(self.source)
        self.assertNotEqual(cache_key(self.source, state), cache_key(self.source, (*state[:-1], state[-1] + 1)))
        manager = PreviewCache()
        results = []
        manager.ready.connect(lambda *args: results.append(args))
        manager.tasks[0] = SimpleNamespace(path=self.source, expected=state, job=SimpleNamespace(cancel=lambda: None))
        manager.cancel()
        manager._finished(0, self.root / 'old.mp4', probe(self.source), '')
        self.assertEqual(results, [])

    def test_silent_preview_stays_silent_and_failed_encoder_keeps_source(self):
        silent = self.root / 'silent.mp4'
        self.ffmpeg('-i', self.source, '-map', '0:v:0', '-c', 'copy', silent)
        original = silent.read_bytes()
        result, _ = PreviewJob().run(silent, signature(silent), self.root / 'silent-cache')
        self.assertFalse(probe(result)['audio'])
        with patch('media_categorizer.preview_cache.tool', return_value=tool('ffprobe')):
            with self.assertRaises(OSError):
                PreviewJob().run(silent, signature(silent), self.root / 'failed-cache')
        self.assertEqual(silent.read_bytes(), original)
        self.assertFalse(list((self.root / 'failed-cache').glob('*')))

    def test_cancel_running_encoder_releases_source_before_rename(self):
        source = self.root / 'cancel-running.mp4'
        source.write_bytes(self.source.read_bytes())
        job, errors = PreviewJob(), []
        directory = self.root / 'cancel-running-cache'
        def encode():
            try:
                job.run(source, signature(source), directory)
            except Exception as exc:
                errors.append(exc)
        thread = threading.Thread(target=encode)
        thread.start()
        end = time.monotonic() + 5
        while job.process is None and thread.is_alive() and time.monotonic() < end:
            time.sleep(.001)
        self.assertIsNotNone(job.process)
        job.cancel()
        renamed = source.with_name('renamed-after-cancel.mp4')
        source.rename(renamed)
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertTrue(any(isinstance(exc, ExportCancelled) for exc in errors), errors)
        self.assertEqual(renamed.read_bytes(), self.source.read_bytes())
        self.assertFalse(list(directory.glob('*.part')))
        self.assertFalse(list(directory.glob('*.mp4')))

    def test_cache_evicts_oldest_without_removing_current_preview(self):
        directory = self.root / 'eviction'
        directory.mkdir()
        files = [directory / (str(i) + '.mp4') for i in range(3)]
        for i, path in enumerate(files):
            path.write_bytes(b'x' * 10)
            os.utime(path, (100 + i, 100 + i))
        with patch('media_categorizer.preview_cache.LIMIT', 20):
            prune_cache(directory, files[-1])
        self.assertFalse(files[0].exists())
        self.assertTrue(files[1].exists())
        self.assertTrue(files[2].exists())


if __name__ == '__main__':
    unittest.main()
