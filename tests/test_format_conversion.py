import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import hashlib
from io import BytesIO
from pathlib import Path
import subprocess
import tempfile
import unittest
import threading
import time
from unittest.mock import patch
from PIL import Image
from PySide6.QtCore import Qt,QSize,QEvent
from PySide6.QtWidgets import QApplication,QMessageBox
from media_categorizer.image_io import read_image
from media_categorizer.format_conversion import perform_converted_operation,restore_converted
from media_categorizer.photo_editor import load_photo,replace_photo,fingerprint
from media_categorizer.video_export import tool,probe,CREATE_FLAGS
from media_categorizer_v4_5 import FileOperationTask
from test_gui import TestWindow,HeldQueue

class FormatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        cls.fixture=tempfile.TemporaryDirectory()
        cls.heic=Path(cls.fixture.name)/'source.heic'
        Image.new('RGB',(80,120),(40,90,180)).save(cls.heic,format='HEIF',quality=90)
        cls.mov=Path(cls.fixture.name)/'source.mov'
        subprocess.run([tool('ffmpeg'),'-v','error','-y','-f','lavfi','-i','testsrc2=size=96x64:rate=10:duration=0.5',
            '-f','lavfi','-i','sine=duration=0.5','-c:v','libx264','-threads','1','-c:a','aac',str(cls.mov)],check=True,creationflags=CREATE_FLAGS)
    @classmethod
    def tearDownClass(cls):cls.fixture.cleanup()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.env=patch.dict(os.environ,{'APPDATA':str(self.root/'config')});self.env.start()
    def tearDown(self):self.env.stop();self.temp.cleanup()
    def run_task(self,task,window):
        worker=threading.Thread(target=task.run)
        worker.start()
        deadline=time.monotonic()+30
        while (worker.is_alive() or window.active_file_operation) and time.monotonic()<deadline:
            self.app.processEvents();time.sleep(.01)
        worker.join(1);self.app.processEvents()
        self.assertFalse(worker.is_alive())
        self.assertIsNone(window.active_file_operation)
    def source(self,ext):
        path=self.root/('media'+ext)
        path.write_bytes((self.heic if ext=='.heic' else self.mov).read_bytes())
        return path
    def test_heic_view_thumbnail_and_editor_save_real_heif(self):
        source=self.source('.heic')
        image=read_image(source);self.assertEqual((image.width(),image.height()),(80,120))
        small=read_image(source,QSize(16,16));self.assertLessEqual(small.width(),16);self.assertLessEqual(small.height(),16)
        from media_categorizer.explorer import ThumbnailTask
        task=ThumbnailTask(str(source),None);thumbnails=[]
        task.signals.ready.connect(lambda path,state,image:thumbnails.append(image))
        task.run();self.assertFalse(thumbnails[0].isNull())
        edited,fmt=load_photo(source);edited.fill(Qt.red)
        replace_photo(source,edited,fmt,fingerprint(source))
        with Image.open(source) as photo:self.assertEqual(photo.format,'HEIF')
        self.assertGreater(read_image(source).pixelColor(10,10).red(),200)
    def test_mov_rename_keeps_file_identity_and_bytes_without_conversion_or_backup(self):
        source=self.source('.mov');target=source.with_suffix('.mp4')
        original=source.read_bytes();inode=source.stat().st_ino
        task=FileOperationTask('rename','rename',source,target,backup_dir=self.root/'undo')
        results=[];task.signals.finished.connect(lambda *args:results.append(args))
        with patch('media_categorizer.format_conversion.convert',side_effect=AssertionError('Unexpected transcoding')), \
             patch('media_categorizer.format_conversion.shutil.copyfileobj',side_effect=AssertionError('Unexpected backup')):
            task.run()
        self.assertTrue(results[0][1],results)
        self.assertFalse(source.exists());self.assertEqual(target.read_bytes(),original)
        self.assertEqual(target.stat().st_ino,inode)
        self.assertFalse((self.root/'undo').exists())
        self.assertEqual(probe(target)['stream']['codec_name'],'h264')
    def test_conversion_failure_collision_and_edited_result_preserve_original(self):
        source=self.source('.heic');original=source.read_bytes();target=source.with_suffix('.jpg')
        with patch('media_categorizer.format_conversion.convert',side_effect=OSError('encoder failed')):
            with self.assertRaises(OSError):perform_converted_operation('move',source,target,backup_dir=self.root/'undo')
        self.assertEqual(source.read_bytes(),original);self.assertFalse(target.exists())
        target.write_bytes(b'existing')
        with self.assertRaises(FileExistsError):perform_converted_operation('move',source,target)
        self.assertEqual(target.read_bytes(),b'existing');target.unlink()
        receipt={};perform_converted_operation('move',source,target,receipt=receipt,backup_dir=self.root/'undo')
        target.write_bytes(b'user edit')
        with self.assertRaises(OSError):restore_converted(source,target,receipt['original_backup'],receipt['result_state'],receipt['backup_state'])
        self.assertEqual(target.read_bytes(),b'user edit');self.assertFalse(source.exists())
        self.assertEqual(Path(receipt['original_backup']).read_bytes(),original)
    def test_every_category_action_normalizes_output_and_undo_restores_exact_source(self):
        for extension in ('.heic','.mov'):
            for action in ('rename','move','copy','rename_move','rename_copy'):
                with self.subTest(extension=extension,action=action):
                    source=self.source(extension);original=source.read_bytes()
                    out=self.root/'out';out.mkdir(exist_ok=True)
                    window=TestWindow();window.thread_pool=HeldQueue()
                    window.categories=[dict(name='GOOD',shortcut='1',action=action,destination=str(out))]
                    window.build_category_buttons()
                    try:
                        window.load_folder(self.root,selected=source)
                        window.process_categories(['GOOD'])
                        info=window.active_file_operation;self.assertIsNotNone(info)
                        target=info['target'];self.assertEqual(target.suffix,'.jpg' if extension=='.heic' else '.mp4')
                        task=info['task'];window.thread_pool.tasks.remove(task)
                        with patch.object(QMessageBox,'critical') as error:
                            self.run_task(task,window);self.assertFalse(error.called,error.call_args)
                        self.assertTrue(target.exists())
                        if extension=='.heic':
                            with Image.open(target) as photo:self.assertEqual(photo.format,'JPEG')
                        else:self.assertEqual(probe(target)['stream']['codec_name'],'h264')
                        self.assertEqual(source.exists(),action in ('copy','rename_copy'))
                        with patch.object(QMessageBox,'critical') as error:
                            window.undo_last_action();self.assertFalse(error.called,error.call_args)
                        self.assertEqual(source.read_bytes(),original);self.assertFalse(target.exists())
                        self.assertFalse(window.undo_stack)
                    finally:
                        window.thread_pool.tasks.clear();window.active_file_operation=None;window.file_operation_queue.clear();window.close();window.deleteLater()
                        self.app.sendPostedEvents(None,QEvent.DeferredDelete)
    def test_existing_prefix_still_converts_without_duplicate_prefix(self):
        source=self.root/'GOOD_media.heic';source.write_bytes(self.heic.read_bytes())
        w=TestWindow();w.thread_pool=HeldQueue();w.categories=[dict(name='GOOD',action='rename',shortcut='1',destination='')];w.build_category_buttons()
        try:
            w.load_folder(self.root,selected=source);w.process_categories(['GOOD'])
            info=w.active_file_operation;self.assertEqual(info['target'].name,'GOOD_media.jpg')
            self.run_task(info['task'],w);self.assertTrue(info['target'].exists())
            w.undo_last_action();self.assertTrue(source.exists())
        finally:
            w.thread_pool.tasks.clear();w.active_file_operation=None;w.file_operation_queue.clear();w.close();w.deleteLater();self.app.sendPostedEvents(None,QEvent.DeferredDelete)

if __name__=='__main__':unittest.main()
