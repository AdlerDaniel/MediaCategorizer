"""Isolated packaged-photo verification; never changes the supplied image."""
import hashlib,json,os,tempfile,time
from pathlib import Path
from .image_io import read_image
from .photo_editor import load_photo,replace_photo,fingerprint
from .format_conversion import perform_converted_operation
from PIL import Image
from PySide6.QtCore import QSize


def verify_tools(app, window_class, report):
    """Exercise the actual viewer and editor against a disposable asymmetric photo."""
    from PySide6.QtCore import Qt, QPointF, QEvent, QThreadPool, QTimer
    from PySide6.QtGui import QColor, QImage, QMouseEvent
    from .photo_editor import PhotoEditor, mirror_photo_file
    from .video_export import tool, CREATE_FLAGS
    import subprocess
    from .storage import application_home
    from PySide6.QtWidgets import QMessageBox
    errors = []
    def dismiss_error():
        dialog = app.activeModalWidget()
        if isinstance(dialog,QMessageBox):
            errors.append(dialog.text())
            dialog.reject()
    watchdog = QTimer()
    watchdog.timeout.connect(dismiss_error)
    watchdog.start(50)

    def wait_for(predicate):
        until = time.monotonic() + 12
        while not predicate() and time.monotonic() < until:
            app.processEvents()
            time.sleep(.005)
        assert predicate(), 'Ожидание результата превысило 12 секунд'
        assert not errors, errors

    def arrows():
        return tuple(b.mapTo(window, b.rect().center()).y()
                     for b in (window.left_nav_btn, window.right_nav_btn))

    window = window_class()
    window.showNormal()
    window.resize(1200, 800)
    app.processEvents()
    with tempfile.TemporaryDirectory(dir=application_home()) as temporary:
        path = Path(temporary) / 'Проверка.png'
        src = QImage(96,64,QImage.Format_RGB32)
        background = QColor(45,88,123)
        marker = QColor(230,40,26)
        src.fill(background)
        for y in range(20,30):
            for x in range(18,28):
                src.setPixelColor(x,y,marker)
        assert src.save(str(path))
        clip = Path(temporary) / 'Проверка.mp4'
        subprocess.run([tool('ffmpeg'), '-v', 'error', '-nostdin', '-f', 'lavfi', '-i',
                        'testsrc2=size=144x96:rate=12:duration=2', '-c:v', 'libx264', str(clip)],
                       check=True, timeout=20, creationflags=CREATE_FLAGS)
        clip_before = hashlib.sha256(clip.read_bytes()).digest()
        try:
            window.files = [path, clip]
            window.current_index = 0
            window.show_current_file()
            wait_for(lambda: not window.current_image.isNull())
            photo_y = arrows()
            window.right_nav_btn.click()
            video_sink = window.video_canvas.videoSink()
            wait_for(lambda: window.current_file == clip and video_sink.videoFrame().isValid())
            window._active_player().pause()
            assert window.video_controls_widget.isVisible()
            video_y = arrows()
            assert photo_y == video_y and photo_y[0] == photo_y[1], (photo_y,video_y)
            original_mirror = video_sink.videoFrame().mirrored()
            window.mirror_btn.click()
            wait_for(lambda: video_sink.videoFrame().isValid() and video_sink.videoFrame().mirrored() != original_mirror)
            window.mirror_btn.click()
            wait_for(lambda: video_sink.videoFrame().isValid() and video_sink.videoFrame().mirrored() == original_mirror)
            assert hashlib.sha256(clip.read_bytes()).digest() == clip_before
            window.left_nav_btn.click()
            wait_for(lambda: window.current_file == path and not window.current_image.isNull())
            window.mirror_btn.click()
            wait_for(lambda: not window.photo_mirrors)
            with Image.open(path) as reopened:
                assert reopened.convert('RGB').getpixel((73,24)) == (230,40,26)
                assert reopened.convert('RGB').getpixel((22,24)) == (45,88,123)
            assert window.current_image.pixelColor(73,24) == marker
            editor = PhotoEditor(path,window)
            editor.show()
            app.processEvents()
            editor.eraser_toggle.click()
            editor.brush.setValue(24)
            canvas = editor.canvas
            rect = canvas.image_rect()
            point = QPointF(rect.x()+rect.width()*73/96,rect.y()+rect.height()*24/64)
            for kind, buttons in ((QEvent.MouseButtonPress, Qt.LeftButton),(QEvent.MouseButtonRelease,Qt.NoButton)):
                event = QMouseEvent(kind, point, point, Qt.LeftButton, buttons, Qt.NoModifier)
                app.sendEvent(canvas, event)
            assert editor.erase_btn.isEnabled()
            editor.erase_btn.click()
            wait_for(lambda: editor.erase_task is None)
            assert canvas.image.pixelColor(73,24) == background, canvas.image.pixelColor(73,24).name()
            assert canvas.image.pixelColor(0,0) == background
            editor.undo_btn.click()
            assert canvas.image.pixelColor(73,24) == marker
            canvas.mask.start(QPointF(73,24),24)
            canvas.mask.drawing=False
            editor.update_controls()
            editor.save_btn.click()
            wait_for(lambda: not editor.isVisible())
            with Image.open(path) as reopened:
                assert set(reopened.convert('RGB').getdata()) == {(45,88,123)}
            assert set(Path(temporary).iterdir()) == {path, clip}
            # Reopen separately from the viewer, including a rotated phone JPEG.
            from PIL import ImageOps, ImageChops
            verified_formats = []
            for extension, fmt in [('jpg','JPEG'),('heic','HEIF'),('webp','WEBP')]:
                other = path.with_suffix('.'+extension)
                sample = Image.new('RGB',(64,40),(20,34,87))
                sample.paste((200,105,20),(3,2,25,14))
                exif = Image.Exif()
                exif[274] = 6 if fmt == 'JPEG' else 1
                exif[315] = 'Content manager QA'
                sample.save(other,format=fmt,quality=96,exif=exif)
                with Image.open(other) as source:
                    wanted = ImageOps.mirror(ImageOps.exif_transpose(source)).convert('RGB')
                mirror_photo_file(other)
                with Image.open(other) as stored:
                    assert stored.format == fmt and stored.getexif()[315] == 'Content manager QA'
                    actual = ImageOps.exif_transpose(stored).convert('RGB')
                    assert actual.size == wanted.size
                    histogram = ImageChops.difference(actual,wanted).histogram()
                    assert all(sum(i*n for i,n in enumerate(histogram[start:start+256])) <
                               actual.width*actual.height*6 for start in (0,256,512))
                verified_formats.append(fmt)
            from .video_export import VideoExport, ExportOptions, signature
            from gifer.converter import Converter, Options
            edit = clip.with_stem('Монтаж')
            edit.write_bytes(clip.read_bytes())
            options = ExportOptions(resolution='source', fps=24, cuts=((.4,.65),),
                                    rotation=90, mirror=True)
            video = VideoExport().run(edit,0,1.5,1,signature(edit),options=options)
            assert (video['width'], video['height']) == (96,144)
            assert abs(video['duration'] - 1.25) < .1
            gif = Converter().convert(edit,Options(fps=8,width=48))
            with Image.open(gif) as animation:
                assert animation.format == 'GIF' and animation.size == (48,72)
                assert animation.n_frames >= 9 and animation.info['loop'] == 0
            Path(report).write_text(json.dumps(dict(ok=True, disk_mirrored=True, eraser_saved=True,
                undo=True, additional_formats=verified_formats, video_mirror=True, video_export=True,
                gif_export=True, arrow_centers=[photo_y,video_y]),indent=2),encoding='utf-8')
        finally:
            window.close()
            window.loading_pool.waitForDone()
            window.audio_pool.waitForDone()
            QThreadPool.globalInstance().waitForDone()
            # Qt can still own the preloaded clip until deferred player disposal.
            window.deleteLater()
            app.sendPostedEvents(None, QEvent.DeferredDelete)
            def clip_released():
                try:
                    clip.unlink(missing_ok=True)
                except PermissionError as exc:
                    if getattr(exc, 'winerror', None) == 32:
                        return False
                    raise
                return True
            wait_for(clip_released)
    return 0

def run(app,window_class,source,report):
    source=Path(source).resolve();before=hashlib.sha256(source.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory(prefix='sorter-photo-check-') as directory:
        root=Path(directory);os.environ['APPDATA']=directory;os.environ['LOCALAPPDATA']=directory
        os.environ['MEDIACATEGORIZER_HOME']=directory
        window=window_class()
        try:
            window.files=[source];window.current_index=0;window.show_current_file()
            deadline=time.monotonic()+15
            while window.current_image.isNull() and time.monotonic()<deadline:
                app.processEvents();time.sleep(.002)
            image=window.current_image
            assert not image.isNull()
            assert not read_image(source,QSize(160,120)).isNull()
            edit=root/source.name;edit.write_bytes(source.read_bytes())
            compound = False
            if edit.suffix.lower() in ('.jpg', '.jpeg'):
                with Image.open(edit) as photo:
                    compound = photo.format == 'MPO'
                    frames = getattr(photo, 'n_frames', 1)
            if compound:
                from PySide6.QtCore import Qt, QTimer
                from PySide6.QtWidgets import QMessageBox
                errors = []
                def dismiss():
                    dialog = app.activeModalWidget()
                    if isinstance(dialog, QMessageBox):
                        errors.append(dialog.text())
                        dialog.reject()
                timer = QTimer(window)
                timer.timeout.connect(dismiss)
                timer.start(50)
                window.files = [edit]
                window.current_index = 0
                window.show_current_file()
                deadline = time.monotonic() + 15
                while window.current_image.isNull() and time.monotonic() < deadline:
                    app.processEvents()
                    time.sleep(.005)
                assert window.current_image == image
                for wanted in (image.flipped(Qt.Horizontal), image):
                    window.mirror_btn.click()
                    deadline = time.monotonic() + 30
                    while window.photo_mirrors and time.monotonic() < deadline:
                        app.processEvents()
                        time.sleep(.005)
                    assert not errors and not window.photo_mirrors, errors
                    assert window.current_image == wanted and read_image(edit) == wanted
                    with Image.open(edit) as saved:
                        assert saved.format == 'MPO' and saved.n_frames == frames
                assert hashlib.sha256(source.read_bytes()).hexdigest() == before
                Path(report).write_text(json.dumps(dict(ok=True, mpo_frames=frames,
                    button_mirrored=True, second_flip_restored=True, original_unchanged=True),
                    indent=2),encoding='utf-8')
                return 0
            edited,fmt=load_photo(edit)
            replace_photo(edit,edited,fmt,fingerprint(edit))
            assert not read_image(edit).isNull()
            target=root/'converted.jpg'
            perform_converted_operation('copy',source,target,receipt={})
            with Image.open(target) as photo:
                photo.load();assert photo.format=='JPEG'
                assert photo.size==(image.width(),image.height())
            unchanged=hashlib.sha256(source.read_bytes()).hexdigest()==before
            assert unchanged
            Path(report).write_text(json.dumps(dict(ok=True,size=[image.width(),image.height()],editor_saved=True,jpeg=True,original_unchanged=unchanged),indent=2),encoding='utf-8')
        finally:
            window.close();window.loading_pool.waitForDone();window.thread_pool.waitForDone();app.processEvents()
    return 0
