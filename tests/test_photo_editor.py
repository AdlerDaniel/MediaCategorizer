import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtCore import Qt, QRect, QPoint
from PySide6.QtGui import QImage, QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox
from media_categorizer.photo_editor import (PhotoEditor, CropCanvas, fingerprint, load_photo,
                                            mirror_photo_file, photo_state, replace_photo)

class EditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'фото.png'
        image = QImage(80, 60, QImage.Format_ARGB32)
        image.fill(Qt.transparent)
        for y in range(60):
            for x in range(80):
                image.setPixelColor(x, y, QColor(x*3, y*4, 90, 180))
        self.assertTrue(image.save(str(self.path)))
        self.original = self.path.read_bytes()

    def tearDown(self):
        self.temp.cleanup()

    def test_quick_mirror_preserves_pixels_and_alpha_without_rereading(self):
        from PIL import Image, ImageOps
        for suffix in ('png', 'webp'):
            path = self.path.with_suffix('.' + suffix)
            if suffix == 'webp':
                with Image.open(self.path) as source:
                    source.save(path, lossless=True)
            with Image.open(path) as source:
                wanted = ImageOps.mirror(source.convert('RGBA'))
            with patch('media_categorizer.photo_editor.read_image', side_effect=AssertionError):
                result = mirror_photo_file(path, photo_state(path))
            self.assertEqual(result.pixelColor(0, 0).getRgb(), wanted.getpixel((0, 0)))
            with Image.open(path) as saved:
                self.assertEqual(saved.convert('RGBA').tobytes(), wanted.tobytes())

    def test_quick_mirror_rejects_replaced_or_changed_photo(self):
        state = photo_state(self.path)
        self.path.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            mirror_photo_file(self.path, state)
        self.assertEqual(self.path.read_bytes(), b'changed')
        self.path.write_bytes(self.original)
        from PIL import Image
        save = Image.Image.save
        def change_during_save(photo, *args, **kwargs):
            save(photo, *args, **kwargs)
            self.path.write_bytes(b'external')
        with patch.object(Image.Image, 'save', change_during_save):
            with self.assertRaises(ValueError):
                mirror_photo_file(self.path)
        self.assertEqual(self.path.read_bytes(), b'external')
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_phone_jpeg_mirrors_in_display_coordinates_without_losing_maps(self):
        from PIL import Image, ImageOps
        from media_categorizer.image_io import read_image
        path = self.path.with_suffix('.jpg')
        main = Image.new('RGB', (96, 64), 'green')
        main.paste('blue', (4, 8, 24, 45))
        aux = Image.new('L', (48, 32), 90)
        for orientation in (None, 0, *range(1, 9)):
            with self.subTest(orientation=orientation):
                exif = Image.Exif()
                if orientation is not None:
                    exif[315] = 'Camera'
                if orientation:
                    exif[274] = orientation
                main.save(path, format='MPO', save_all=True, append_images=[aux, aux],
                          **({'exif': exif} if exif else {}))
                original = path.read_bytes()
                before = read_image(path)
                with Image.open(path) as source:
                    expected = ImageOps.mirror(ImageOps.exif_transpose(source))
                    primary = source.mpinfo[0xb002][0]['Size']
                preview = mirror_photo_file(path, photo_state(path))
                self.assertEqual(preview, before.flipped(Qt.Horizontal))
                with Image.open(path) as saved:
                    self.assertEqual(saved.n_frames, 3)
                    self.assertEqual(ImageOps.exif_transpose(saved).tobytes(), expected.tobytes())
                    self.assertEqual(saved.getexif().get(315), 'Camera' if exif else None)
                    size = saved.mpinfo[0xb002][0]['Size']
                    self.assertEqual(path.read_bytes()[size:], original[primary:])
                    for frame in (1, 2):
                        saved.seek(frame)
                        saved.load()
                        self.assertEqual(saved.size, aux.size)
                mirror_photo_file(path)
                self.assertEqual(read_image(path), before)
                if orientation:
                    self.assertEqual(path.read_bytes(), original)

    def test_mirror_never_flattens_an_animation(self):
        from PIL import Image
        path = self.path.with_suffix('.gif')
        Image.new('RGB', (16, 16), 'red').save(path, save_all=True,
            append_images=[Image.new('RGB', (16, 16), 'blue')], duration=100)
        original = path.read_bytes()
        with self.assertRaises(ValueError):
            mirror_photo_file(path)
        self.assertEqual(path.read_bytes(), original)

    def test_reflections_crop_and_atomic_replacement(self):
        editor = PhotoEditor(self.path)
        initial = QImage(editor.original)
        editor.flip(True)
        self.assertEqual(editor.canvas.image.pixelColor(0, 0), initial.pixelColor(79, 0))
        editor.flip(False)
        self.assertEqual(editor.canvas.image.pixelColor(0, 0), initial.pixelColor(79, 59))
        editor.canvas.selection = QRect(10, 12, 30, 20)
        expected = editor.canvas.image.pixelColor(10, 12)
        editor.save()  # Pending crop is included when Save is pressed.
        self.assertEqual(editor.result(), PhotoEditor.Accepted)
        saved = QImage(str(self.path))
        self.assertEqual((saved.width(), saved.height()), (30, 20))
        self.assertEqual(saved.pixelColor(0, 0), expected)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        editor.deleteLater()

    def test_reset_and_cancel_leave_original_untouched(self):
        editor = PhotoEditor(self.path)
        editor.flip(True)
        editor.reset()
        self.assertEqual(editor.canvas.image, editor.original)
        self.assertFalse(editor.save_btn.isEnabled())
        editor.flip(False)
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Cancel):
            editor.reject()
            self.assertTrue(editor.dirty)
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Discard):
            editor.reject()
        self.assertEqual(self.path.read_bytes(), self.original)
        editor.deleteLater()

    def test_failed_encoder_preserves_original_and_removes_staging(self):
        image, fmt = load_photo(self.path)
        with patch('media_categorizer.photo_editor.QImageWriter') as writer:
            writer.return_value.write.return_value = False
            writer.return_value.errorString.return_value = 'Disk full'
            with self.assertRaises(OSError):
                replace_photo(self.path, image, fmt, fingerprint(self.path))
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_external_change_blocks_replacement(self):
        image, fmt = load_photo(self.path)
        expected = fingerprint(self.path)
        replacement = QImage(3, 4, QImage.Format_RGB32)
        replacement.fill(Qt.green)
        replacement.save(str(self.path))
        external = self.path.read_bytes()
        with self.assertRaises(ValueError):
            replace_photo(self.path, image, fmt, expected)
        self.assertEqual(self.path.read_bytes(), external)

    def test_jpeg_keeps_format_and_requested_dimensions(self):
        jpeg = self.path.with_suffix('.jpg')
        QImage(str(self.path)).save(str(jpeg))
        image, fmt = load_photo(jpeg)
        replace_photo(jpeg, image.copy(QRect(2, 3, 20, 15)), fmt, fingerprint(jpeg))
        self.assertTrue(jpeg.read_bytes().startswith(bytes([255, 216])))
        saved, saved_fmt = load_photo(jpeg)
        self.assertEqual(saved_fmt, fmt)
        self.assertEqual((saved.width(), saved.height()), (20, 15))

    def test_crop_maps_letterboxed_preview_to_source_pixels(self):
        canvas = CropCanvas(QImage(str(self.path)))
        canvas.resize(400, 400)  # 80x60 fits at y=50 with scale=5.
        canvas.show()
        self.app.processEvents()
        QTest.mousePress(canvas, Qt.LeftButton, pos=QPoint(350, 300))
        QTest.mouseRelease(canvas, Qt.LeftButton, pos=QPoint(50, 100))
        self.assertEqual(canvas.selection, QRect(10, 10, 60, 40))
        canvas.resize(800, 600)
        self.assertEqual(canvas.selection, QRect(10, 10, 60, 40))
        canvas.close()
        canvas.deleteLater()
