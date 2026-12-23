import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QEvent
from media_categorizer.duplicate_cleanup import scan_exact, recycle_exact, DuplicateCleanupDialog
from test_gui import TestWindow


class ExactCopyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.cancel = threading.Event()
    def tearDown(self):
        self.temp.cleanup()
    def write(self, name, data):
        path = self.root/name
        path.write_bytes(data)
        return path
    def scan(self):
        groups, errors = scan_exact(self.root.iterdir(), self.cancel)
        self.assertEqual(errors, [])
        return groups
    def test_identical_bytes_only_regardless_of_name_or_extension(self):
        original = self.write('a.mp4', b'012345')
        copy = self.write('copy.bin', b'012345')
        different = self.write('similar.mp4', b'012346')
        groups = self.scan()
        self.assertEqual([[e.path for e in g] for g in groups], [[original, copy]])
        self.assertTrue(different.exists())
    def test_zero_length_files_and_repeated_paths(self):
        original = self.write('a', b'')
        copy = self.write('copy', b'')
        groups, errors = scan_exact([copy, original, original], self.cancel)
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]), 2)
        self.assertEqual(errors, [])
    def test_recycle_leaves_one_copy_and_never_touches_similar_file(self):
        original = self.write('a.mp4', b'123')
        copies = [self.write(name, b'123') for name in ('copy.mp4', 'copy2.mov')]
        other = self.write('other.mp4', b'124')
        groups = self.scan()
        recycled = self.root/'recycled'
        recycled.mkdir()
        def trash(path):
            Path(path).rename(recycled/Path(path).name)
            return True, ''
        removed, errors = recycle_exact(groups, self.cancel, trash)
        self.assertCountEqual(removed, copies)
        self.assertEqual(errors, [])
        self.assertEqual(original.read_bytes(), b'123')
        self.assertTrue(other.exists())
    def test_changed_copy_or_missing_original_is_not_recycled(self):
        original = self.write('a', b'123')
        copy = self.write('copy', b'123')
        groups = self.scan()
        copy.write_bytes(b'124')
        with patch('media_categorizer.duplicate_cleanup.QFile.moveToTrash') as trash:
            removed, errors = recycle_exact(groups, self.cancel)
            self.assertFalse(removed)
            self.assertTrue(errors)
            trash.assert_not_called()
        copy.write_bytes(b'123')
        groups = self.scan()
        original.unlink()
        removed, errors = recycle_exact(groups, self.cancel, lambda _: self.fail('No original'))
        self.assertFalse(removed)
        self.assertTrue(errors)
        self.assertTrue(copy.exists())
    def test_failed_recycle_and_cancellation_preserve_files(self):
        original = self.write('a', b'123')
        copy = self.write('copy', b'123')
        groups = self.scan()
        removed, errors = recycle_exact(groups, self.cancel, lambda _: (False, ''))
        self.assertFalse(removed)
        self.assertTrue(errors)
        self.cancel.set()
        removed, errors = recycle_exact(groups, self.cancel, lambda _: self.fail('Cancelled'))
        self.assertFalse(removed)
        self.assertTrue(original.exists() and copy.exists())
        self.assertEqual(self.scan(), [])


class CleanupDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
    def wait(self, predicate):
        deadline = time.monotonic()+10
        while not predicate() and time.monotonic()<deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertTrue(predicate())
    def test_preview_busy_files_background_cleanup_and_list_refresh(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'APPDATA': folder+'/config'}):
            root = Path(folder)/'media'
            root.mkdir()
            original = root/'a.png'
            copy = root/'copy.png'
            from PySide6.QtGui import QImage
            from PySide6.QtCore import Qt
            image = QImage(40,30,QImage.Format_RGB32)
            image.fill(Qt.red)
            image.save(str(original))
            copy.write_bytes(original.read_bytes())
            window = TestWindow()
            dialog = DuplicateCleanupDialog(root, window)
            try:
                window.load_folder(root)
                dialog.show()
                dialog.start_scan()
                self.wait(lambda: dialog.task is None)
                self.assertEqual(dialog.table.rowCount(), 1)
                self.assertEqual(dialog.table.item(0,0).text(), 'a.png')
                self.assertTrue(dialog.delete_btn.isEnabled())
                window.file_reservations.acquire('busy', copy)
                dialog.start_remove()
                self.assertIsNone(dialog.task)
                self.assertTrue(copy.exists())
                window.file_reservations.release('busy')
                quarantine = Path(folder)/'copy.png'
                def trash(path):
                    Path(path).rename(quarantine)
                    return True, ''
                with patch('media_categorizer.duplicate_cleanup.QFile.moveToTrash', side_effect=trash):
                    dialog.start_remove()
                    self.assertTrue(window.file_reservations.is_busy(original,copy))
                    self.wait(lambda: dialog.task is None)
                self.assertEqual(window.files, [original])
                self.assertTrue(original.exists() and quarantine.exists())
                self.assertFalse(window.file_reservations.is_busy(original,copy))
                self.assertFalse(dialog.delete_btn.isEnabled())
                self.assertFalse(window.more_menu.actions()[0].icon().isNull())
            finally:
                dialog.close()
                window.close()
                window.thread_pool.waitForDone()
                dialog.deleteLater()
                window.deleteLater()
                self.app.sendPostedEvents(None,QEvent.DeferredDelete)


if __name__ == '__main__':
    unittest.main()
