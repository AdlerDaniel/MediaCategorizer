import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QImage, QKeySequence
from PySide6.QtWidgets import QApplication, QLineEdit
from PySide6.QtTest import QTest
from media_categorizer.ui import apply_theme, THEME_NAMES
from test_gui import TestWindow


class DeleteFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {'APPDATA': str(self.root/'config')})
        self.env.start()
        self.media = self.root/'media'
        self.media.mkdir()
        for name in ('a.png', 'b.png'):
            image = QImage(40, 30, QImage.Format_RGB32)
            image.fill(Qt.red)
            image.save(str(self.media/name))
        self.window = TestWindow()
        self.window.showNormal()
        self.window.resize(1400, 900)
        self.window.load_folder(self.media)
        self.app.processEvents()
        self.window.showNormal()
        self.window.resize(1400, 900)
        self.window.activateWindow()
        self.window.setFocus()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.thread_pool.waitForDone()
        self.window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.env.stop()
        self.temp.cleanup()

    def recycle(self, path):
        Path(path).replace(self.root/Path(path).name)
        return True, str(self.root)

    def test_del_recycles_without_confirmation_and_selects_next_file(self):
        source = self.window.current_file
        with patch('media_categorizer_v4_5.QFile.moveToTrash', side_effect=self.recycle) as trash, patch('media_categorizer_v4_5.QMessageBox.question') as confirm:
            QTest.keyClick(self.window, Qt.Key_Delete)
            self.app.processEvents()
            trash.assert_called_once_with(str(source))
            confirm.assert_not_called()
        self.assertFalse(source.exists())
        self.assertNotIn(source, self.window.files)
        self.assertEqual(len(self.window.files), 1)
        self.assertTrue(self.window.current_file.exists())
        self.assertTrue(self.window.delete_file_btn.isEnabled())
        action = next(a for a in self.window.actions() if a.shortcut() == QKeySequence(Qt.Key_Delete))
        self.assertFalse(action.autoRepeat())

    def test_button_can_recycle_video_without_confirmation(self):
        video = self.media/'video.mp4'
        video.write_bytes(b'test-video')
        self.window.files = [video]
        self.window.current_index = 0
        self.window.current_file = video
        self.window.update_controls()
        with patch('media_categorizer_v4_5.QFile.moveToTrash', side_effect=self.recycle) as trash, patch('media_categorizer_v4_5.QMessageBox.question') as confirm:
            self.window.delete_file_btn.click()
            trash.assert_called_once_with(str(video))
            confirm.assert_not_called()
        self.assertEqual(self.window.files, [])
        self.assertFalse(self.window.delete_file_btn.isEnabled())

    def test_del_in_text_field_does_not_delete_file(self):
        field = QLineEdit('category', self.window)
        field.show()
        field.setFocus()
        field.setCursorPosition(0)
        self.app.processEvents()
        with patch('media_categorizer_v4_5.QFile.moveToTrash') as trash:
            QTest.keyClick(field, Qt.Key_Delete)
            trash.assert_not_called()
        self.assertTrue(self.window.current_file.exists())
        field.deleteLater()

    def test_busy_file_and_recycle_failure_leave_file_in_list(self):
        source = self.window.current_file
        with patch.object(self.window.file_reservations, 'is_busy', return_value=True), patch('media_categorizer_v4_5.QMessageBox.information'), patch('media_categorizer_v4_5.QFile.moveToTrash') as trash:
            self.window.update_controls()
            self.assertFalse(self.window.delete_file_btn.isEnabled())
            self.window.delete_current_file()
            trash.assert_not_called()
        self.window.update_controls()
        with patch('media_categorizer_v4_5.QFile.moveToTrash', return_value=(False, '')), patch('media_categorizer_v4_5.QMessageBox.warning') as warning:
            self.window.delete_file_btn.click()
            warning.assert_called_once()
        self.assertTrue(source.exists())
        self.assertIn(source, self.window.files)
        self.assertEqual(self.window.current_file, source)

    def test_delete_button_fits_toolbar_in_all_themes(self):
        from PySide6.QtGui import QFontDatabase
        if os.name == 'nt':
            for face in ('segoeui','seguisb','segoeuib'):
                QFontDatabase.addApplicationFont(str(Path(os.environ['WINDIR'])/'Fonts'/(face+'.ttf')))
        button = self.window.delete_file_btn
        for theme in THEME_NAMES:
            self.window.set_theme(theme)
            self.window.refresh_theme()
            self.app.processEvents()
            self.assertTrue(button.isVisible(), theme)
            self.assertFalse(button.icon().isNull(), theme)
            self.assertGreaterEqual(button.width(), button.sizeHint().width(), theme)
            self.assertGreater(button.x(), self.window.edit_photo_btn.x(), theme)
            self.assertFalse(button.geometry().intersects(self.window.edit_photo_btn.geometry()), theme)
            self.assertEqual(self.window.command_scroll.horizontalScrollBar().maximum(), 0, theme)


if __name__ == '__main__':
    unittest.main()
