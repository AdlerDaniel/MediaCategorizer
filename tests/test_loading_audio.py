import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QMediaFormat, QMediaMetaData
from PySide6.QtWidgets import QApplication

from media_categorizer.folder_loading import FolderLoadTask
from media_categorizer.playback import select_playable_audio
from media_categorizer_v4_5 import MediaCategorizer


class AudioSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def player(self, codecs, active):
        tracks = []
        for codec in codecs:
            metadata = QMediaMetaData()
            metadata.insert(QMediaMetaData.AudioCodec, codec)
            tracks.append(metadata)
        selected = []
        return SimpleNamespace(audioTracks=lambda: tracks, activeAudioTrack=lambda: active,
                               setActiveAudioTrack=selected.append), selected

    def test_iphone_unknown_default_switches_to_aac(self):
        player, selected = self.player([QMediaFormat.AudioCodec.AAC, QMediaFormat.AudioCodec.Unspecified], 1)
        select_playable_audio(player)
        self.assertEqual(selected, [0])

    def test_keeps_supported_active_track_and_handles_no_known_codec(self):
        for codecs, active in (([QMediaFormat.AudioCodec.AAC, QMediaFormat.AudioCodec.AAC], 1),
                               ([QMediaFormat.AudioCodec.Unspecified], 0), ([], -1)):
            player, selected = self.player(codecs, active)
            select_playable_audio(player)
            self.assertEqual(selected, [])

    def test_disabled_track_is_enabled_when_aac_exists(self):
        player, selected = self.player([QMediaFormat.AudioCodec.AAC], -1)
        select_playable_audio(player)
        self.assertEqual(selected, [0])


class LoadingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {'APPDATA': str(self.root/'config')})
        self.env.start()
        self.window = MediaCategorizer()
        self.window._preload_window = lambda: None
        self.window._preload_video_window = lambda: None
        self.window.showNormal()

    def tearDown(self):
        self.window.close()
        self.window.loading_pool.waitForDone()
        self.window.thread_pool.waitForDone()
        self.app.processEvents()
        self.window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.env.stop()
        self.temp.cleanup()

    def wait(self, predicate):
        deadline = time.monotonic() + 6
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.002)
        self.assertTrue(predicate())

    def photo(self, folder, name):
        folder.mkdir(exist_ok=True)
        image = QImage(160, 100, QImage.Format_RGB32)
        image.fill(Qt.red)
        image.save(str(folder/name))
        return folder/name

    def test_scan_filters_sorts_and_handles_missing_folder(self):
        folder = self.root/'media'
        a = self.photo(folder, 'A.PNG')
        b = self.photo(folder, 'b.jpg')
        (folder/'fake.mp4').mkdir()
        (folder/'ignore.txt').write_text('ignored')
        reports = []
        task = FolderLoadTask(folder, 7)
        task.signals.loaded.connect(lambda *args: reports.append(args))
        task.run()
        self.assertEqual(reports[0][2], [a, b])
        self.assertEqual(reports[0][3], '')
        task = FolderLoadTask(folder/'missing', 8)
        task.signals.loaded.connect(lambda *args: reports.append(args))
        task.run()
        self.assertTrue(reports[-1][3])

    def test_slow_scan_keeps_ui_responsive_and_newer_folder_wins(self):
        first, second = self.root/'one', self.root/'two'
        self.photo(first, 'a.png')
        chosen = self.photo(second, 'b.jpg')
        started, release = threading.Event(), threading.Event()
        original = FolderLoadTask.run
        def slow(task):
            if task.folder == first:
                started.set()
                release.wait(4)
            original(task)
        with patch.object(FolderLoadTask, 'run', slow):
            self.window.load_folder(first)
            self.wait(started.is_set)
            beats = []
            QTimer.singleShot(0, lambda: beats.append(True))
            self.wait(lambda: bool(beats))
            self.assertTrue(self.window._folder_loading)
            self.window.load_folder(second)
            self.wait(lambda: self.window.current_file == chosen and not self.window.current_image.isNull())
            release.set()
            self.window.loading_pool.waitForDone()
            self.app.processEvents()
            self.assertEqual(self.window.current_file, chosen)

    def test_slow_first_photo_does_not_block_ui_or_replace_next_photo(self):
        folder = self.root/'media'
        first, second = self.photo(folder, 'a.png'), self.photo(folder, 'b.jpg')
        from media_categorizer_v4_5 import read_oriented_image
        started, release = threading.Event(), threading.Event()
        def slow(path):
            if path == first:
                started.set()
                release.wait(4)
            return read_oriented_image(path)
        with patch('media_categorizer_v4_5.read_oriented_image', slow):
            self.window.load_folder(folder)
            self.wait(started.is_set)
            self.assertEqual(self.window.current_file, first)
            self.assertTrue(self.window.current_image.isNull())
            self.window.current_index = 1
            self.window.show_current_file()
            self.wait(lambda: not self.window.current_image.isNull())
            self.assertEqual(self.window.current_file, second)
            release.set()
            self.window.loading_pool.waitForDone()
            self.app.processEvents()
            self.assertEqual(self.window.current_file, second)


if __name__ == '__main__':
    unittest.main()
