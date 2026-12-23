"""Photo editing with full-resolution crops and atomic replacement of the original."""
from .native_engine import digest_locked
import math
from pathlib import Path
from PySide6.QtCore import Qt, QRect, QRectF, QPointF, QSaveFile, QIODevice, QThreadPool, QRunnable, QObject, Signal
from PySide6.QtGui import QColor, QImage, QImageReader, QImageWriter, QPainter, QPen, QTransform
from PySide6.QtWidgets import QDialog, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QMessageBox, QComboBox, QSpinBox, QDoubleSpinBox, QAbstractSpinBox, QGridLayout
from .image_io import HEIF_EXTENSIONS, read_image, encode_heif
from .eraser import BrushMask, EraseTask
from .ui import IconButton, COLORS
from .ui import IntegerSpinBox as QSpinBox, DecimalSpinBox as QDoubleSpinBox
from .editor_widgets import Inspector, RatioCards, PreviewHost, ElidedLabel, field, ZoomReset
from PySide6.QtWidgets import QApplication, QSlider


def fingerprint(path):
    path = Path(path)
    stat = path.stat()
    with path.open('rb') as source:
        digest = digest_locked(source)
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, digest


def load_photo(path):
    if Path(path).suffix.lower() in HEIF_EXTENSIONS:
        from PIL import Image
        with Image.open(path) as photo:
            if getattr(photo,'n_frames',1)>1:
                raise ValueError('Редактор поддерживает только одиночные фотографии HEIC.')
        image=read_image(path)
        if image.isNull():
            raise ValueError('Не удалось открыть HEIC')
        return image,b'heif'
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    if reader.supportsAnimation() or reader.imageCount() > 1:
        raise ValueError('Анимация и многостраничные изображения пока не поддерживаются редактором.')
    fmt = bytes(reader.format()).lower()
    if fmt not in [bytes(value).lower() for value in QImageWriter.supportedImageFormats()]:
        raise ValueError('Для этого формата недоступно сохранение. Оригинал оставлен без изменений.')
    image = reader.read()
    if image.isNull():
        raise ValueError('Не удалось открыть фото: ' + reader.errorString())
    return image, fmt


def replace_photo(path, image, fmt, expected):
    """QSaveFile writes beside the original; commit publishes only a complete file."""
    if image.isNull():
        raise ValueError('Нельзя сохранить пустое изображение.')
    def encode(target):
        if fmt == b'heif':
            encoded=encode_heif(image)
            if target.write(encoded)!=len(encoded):
                raise OSError(target.errorString())
        else:
            writer = QImageWriter(target, fmt)
            writer.setQuality(95)
            if not writer.write(image):
                raise OSError(writer.errorString())
    _publish_photo(path, expected, encode)


def _publish_photo(path, expected, encode, *, just_checked=False):
    if not just_checked and fingerprint(path) != expected:
        raise ValueError('Фото изменено другой программой. Откройте его заново.')
    target = QSaveFile(str(path))
    target.setDirectWriteFallback(False)
    if not target.open(QIODevice.WriteOnly):
        raise OSError(target.errorString())
    try:
        encode(target)
        if fingerprint(path) != expected:
            raise ValueError('Фото изменилось во время сохранения. Оригинал не заменён.')
        if not target.commit():
            raise OSError(target.errorString())
    finally:
        if target.isOpen():
            target.cancelWriting()
            target.commit()  # Close and discard staging immediately, even while traceback retains objects.


def _tiff_directory(data):
    """Bounds-checked first directory shared by JPEG EXIF and MPF."""
    order = {b'II': 'little', b'MM': 'big'}.get(data[:2])
    if not order or len(data) < 8 or int.from_bytes(data[2:4], order) != 42:
        raise ValueError('Некорректный заголовок метаданных JPEG.')
    offset = int.from_bytes(data[4:8], order)
    count = int.from_bytes(data[offset:offset+2], order)
    if offset < 8 or offset + 2 + count*12 + 4 > len(data):
        raise ValueError('Повреждены метаданные JPEG.')
    entries = {int.from_bytes(data[i:i+2], order): i
               for i in range(offset+2, offset+2+count*12, 12)}
    return order, entries


def _mirror_mpo(path, source):
    """Reflect a phone JPEG without recompressing or discarding its auxiliary images."""
    from io import BytesIO
    from PIL import Image

    data = bytearray(Path(path).read_bytes())
    exif = source.info.get('exif', b'')
    orientation = source.getexif().get(274, 1)
    if orientation not in range(1, 9):
        raise ValueError('Некорректная ориентация JPEG.')
    # Horizontal reflection in display coordinates pairs EXIF 1/2, 3/4, 5/6, 7/8.
    reflected = ((orientation - 1) ^ 1) + 1
    if exif:
        start = data.index(b'\xff\xe1' + (len(exif)+2).to_bytes(2, 'big') + exif)
        tiff = exif[6:]
        order, tags = _tiff_directory(tiff)
    else:
        start, tags = 2, {}

    if 274 in tags:
        pos = tags[274]
        if (int.from_bytes(tiff[pos+2:pos+4], order) != 3 or
                int.from_bytes(tiff[pos+4:pos+8], order) != 1):
            raise ValueError('Некорректное поле ориентации JPEG.')
        # Edit only the inline SHORT. All offsets, MakerNotes, gain maps and
        # compressed pixels stay intact, even for files with multiple masks.
        value = start + 4 + 6 + pos + 8
        data[value:value+2] = reflected.to_bytes(2, order)
    else:
        # If orientation is missing, add it before the MP index. Everything
        # after that index moves together, so only the primary size changes.
        mp = source.info['mp']
        mp_start = data.index(b'\xff\xe2' + (len(mp)+6).to_bytes(2, 'big') + b'MPF\0' + mp) + 8
        order_mp, index = _tiff_directory(mp)
        if 0xb002 not in index or start >= mp_start:
            raise ValueError('Не удалось безопасно обновить индекс JPEG.')
        field = index[0xb002] + 8
        first = int.from_bytes(mp[field:field+4], order_mp)
        if first + 16 * source.n_frames > len(mp):
            raise ValueError('Повреждён индекс JPEG.')
        size = int.from_bytes(mp[first+4:first+8], order_mp)
        if exif:
            # Append a new IFD pointing to the existing data, keeping all
            # offsets inside EXIF (including embedded thumbnails) unchanged.
            old = int.from_bytes(tiff[4:8], order)
            end = old + 2 + len(tags)*12
            entry = (274).to_bytes(2, order) + (3).to_bytes(2, order) + (1).to_bytes(4, order)
            entry += reflected.to_bytes(2, order) + b'\0\0'
            entries = {k: tiff[i:i+12] for k, i in tags.items()}
            entries[274] = entry
            offset = len(tiff) + len(tiff) % 2
            new = tiff[:4] + offset.to_bytes(4, order) + tiff[8:].ljust(offset-8, b'\0')
            new += len(entries).to_bytes(2, order) + b''.join(entries[k] for k in sorted(entries))
            payload = b'Exif\0\0' + new + tiff[end:end+4]
        else:
            metadata = Image.Exif()
            metadata[274] = reflected
            payload = metadata.tobytes()
        if len(payload) > 65533:
            raise ValueError('Недостаточно места в метаданных JPEG.')
        segment = b'\xff\xe1' + (len(payload)+2).to_bytes(2, 'big') + payload
        old_len = len(exif)+4 if exif else 0
        size_pos = mp_start + first + 4
        data[size_pos:size_pos+4] = (size + len(segment) - old_len).to_bytes(4, order_mp)
        data[start:start+old_len] = segment

    with Image.open(BytesIO(data)) as check:
        if (check.format != 'MPO' or check.n_frames != source.n_frames or
                check.getexif().get(274) != reflected):
            raise ValueError('Не удалось проверить отражение JPEG. Исходник сохранён.')
    return data


def mirror_photo_file(path, expected_state=None):
    """Reflect the displayed photo, preserving compound phone JPEGs losslessly."""
    from io import BytesIO
    from PIL import Image, ImageOps, JpegImagePlugin, PngImagePlugin, UnidentifiedImageError
    expected = fingerprint(path)
    if expected_state is not None and expected[:4] != expected_state:
        raise ValueError('Фото изменилось до начала сохранения. Откройте его заново.')
    preview = None

    def encode(target):
        nonlocal preview
        with Image.open(path) as source:
            if source.format == 'MPO':
                data = _mirror_mpo(path, source)
                if target.write(data) != len(data):
                    raise OSError(target.errorString())
                return
            if getattr(source, 'n_frames', 1) != 1:
                raise ValueError('В этом файле несколько кадров или страниц. Отражение не выполнено, чтобы их не потерять.')
            fmt = source.format
            # Avoid a redundant full-resolution copy for upright images.
            options = {k: source.info[k] for k in ('icc_profile','dpi','comment') if k in source.info}
            if fmt == 'JPEG':
                options['qtables'] = source.quantization
                options['subsampling'] = JpegImagePlugin.get_sampling(source)
                options['progressive'] = source.info.get('progressive', False)
            ImageOps.exif_transpose(source, in_place=True)
            flipped = source.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            exif = source.getexif()
            if exif and fmt in ('JPEG', 'PNG', 'WEBP', 'HEIF', 'TIFF'):
                options['exif'] = exif.tobytes()
            if fmt == 'PNG':
                options['compress_level'] = 1
                metadata = PngImagePlugin.PngInfo()
                for name, value in source.info.items():
                    if isinstance(value, str):
                        metadata.add_text(name,value)
                options['pnginfo'] = metadata
            elif fmt == 'WEBP':
                # In lossless mode quality sets compression effort, not fidelity.
                options['lossless'] = True
                options['method'] = 0
                options['quality'] = 0
                options['exact'] = True
            elif fmt == 'HEIF':
                options['quality'] = 95
                options['enc_params'] = {'preset': 'ultrafast'}
            if 'transparency' in source.info and fmt in ('GIF', 'PNG'):
                options['transparency'] = source.info['transparency']
            if fmt in ('JPEG','WEBP','HEIF') and source.info.get('xmp'):
                options['xmp'] = source.info['xmp']
            with BytesIO() as output:
                flipped.save(output, format=fmt, **options)
                data = output.getvalue()
                if target.write(data) != len(data):
                    raise OSError(target.errorString())
            if flipped.mode in ('RGB', 'RGBA') and 'transparency' not in source.info:
                # Keep the already decoded pixels. A detached QImage can safely
                # leave the worker without retaining the Pillow buffer.
                rgba = flipped.mode == 'RGBA'
                raw = flipped.tobytes()
                preview = QImage(raw, flipped.width, flipped.height, flipped.width * (4 if rgba else 3),
                                 QImage.Format_RGBA8888 if rgba else QImage.Format_RGB888).copy()

    try:
        _publish_photo(path, expected, encode, just_checked=True)
    except UnidentifiedImageError:
        image, fmt = load_photo(path)
        preview = image.flipped(Qt.Horizontal)
        replace_photo(path, preview, fmt, expected)
    return preview if preview is not None else read_image(path)


def photo_state(path):
    stat = Path(path).stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


class MirrorSignals(QObject):
    finished = Signal(str, QImage, str)


class MirrorPhotoTask(QRunnable):
    def __init__(self, path, operation):
        super().__init__()
        self.path = path
        self.expected_state = photo_state(path)
        self.operation = operation
        self.signals = MirrorSignals()

    def run(self):
        try:
            image = mirror_photo_file(self.path, self.expected_state)
            self.signals.finished.emit(self.operation, image, '')
        except Exception as exc:
            self.signals.finished.emit(self.operation, QImage(), str(exc))


class CropCanvas(QWidget):
    selectionChanged = Signal()
    zoomChanged = Signal(float)

    def __init__(self, image, parent=None):
        super().__init__(parent)
        self.image = image
        self.selection = self.image.rect()
        self.start = None
        self.ratio = None
        self.drag_mode = "new"
        self.drag_rect = QRect()
        self.zoom = 1.
        self.pan = QPointF()
        self.pan_start = None
        self.horizon = 0.
        self.horizon_visible = False
        self.crop_enabled = True
        self.erasing = False
        self.brush_size = 32
        self.brush_cursor = None
        self.mask = BrushMask()
        self.setMouseTracking(True)
        self.setMinimumSize(320, 220)
        self.setCursor(Qt.CrossCursor)
        self.setAccessibleName('Область обрезки фотографии')

    def image_rect(self):
        space = 2*getattr(self,'inset',0)
        scale = min(max(1,self.width()-space)/self.image.width(),max(1,self.height()-space)/self.image.height())*self.zoom
        width, height = self.image.width() * scale, self.image.height() * scale
        return QRectF((self.width()-width)/2+self.pan.x(), (self.height()-height)/2+self.pan.y(), width, height)

    def set_zoom(self, value):
        self.zoom = max(1., min(16., value))
        if self.zoom == 1:
            self.pan = QPointF()
        self.update()
        self.zoomChanged.emit(self.zoom)

    def set_horizon(self, value):
        self.horizon = value
        self.update()

    def set_horizon_visible(self, value):
        self.horizon_visible = value
        self.crop_enabled = not value
        self.update()

    def wheelEvent(self, event):
        self.set_zoom(self.zoom*(1.25 if event.angleDelta().y() > 0 else .8))
        event.accept()

    def source_point(self, point):
        rect = self.image_rect()
        return QPointF(max(0, min(self.image.width(), (point.x()-rect.x()) * self.image.width()/rect.width())),
                       max(0, min(self.image.height(), (point.y()-rect.y()) * self.image.height()/rect.height())))

    def clear_selection(self):
        self.selection = self.image.rect()
        self.start = None
        self.ratio = None
        self.update()
        self.selectionChanged.emit()

    def set_ratio(self, ratio):
        self.ratio = ratio
        if ratio:
            width = min(self.image.width(), self.image.height()*ratio)
            height = width/ratio
            width,height = max(1,round(width)),max(1,round(height))
            self.selection = QRect((self.image.width()-width)//2,(self.image.height()-height)//2,width,height)
            self.selectionChanged.emit()
            self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MiddleButton or (event.button() == Qt.LeftButton and event.modifiers() & Qt.ControlModifier):
            self.pan_start = event.position()
            event.accept()
            return
        if self.erasing and event.button() == Qt.LeftButton and self.image_rect().contains(event.position()):
            self.brush_cursor = event.position()
            self.mask.start(self.source_point(event.position()), self.brush_size)
            self.update()
            self.selectionChanged.emit()
            return
        if not self.crop_enabled or event.button() != Qt.LeftButton or not self.image_rect().adjusted(-6,-6,6,6).contains(event.position()):
            return
        point = self.source_point(event.position())
        self.press_position = event.position()
        self.drag_mode = 'new'
        self.drag_rect = QRect(self.selection)
        if not self.selection.isEmpty():
            r = self.selection
            threshold = 12*self.image.width()/self.image_rect().width()
            corners = [(r.x(), r.y(), r.x()+r.width(), r.y()+r.height()),
                       (r.x()+r.width(), r.y(), r.x(), r.y()+r.height()),
                       (r.x(), r.y()+r.height(), r.x()+r.width(), r.y()),
                       (r.x()+r.width(), r.y()+r.height(), r.x(), r.y())]
            for x, y, opposite_x, opposite_y in corners:
                if abs(point.x()-x) <= threshold and abs(point.y()-y) <= threshold:
                    self.start = QPointF(opposite_x, opposite_y)
                    return
            for side, coordinate, value, low, high in (
                ('left',point.x(),r.x(),r.y(),r.y()+r.height()),
                ('right',point.x(),r.x()+r.width(),r.y(),r.y()+r.height()),
                ('top',point.y(),r.y(),r.x(),r.x()+r.width()),
                ('bottom',point.y(),r.y()+r.height(),r.x(),r.x()+r.width())):
                other = point.y() if side in ('left','right') else point.x()
                if abs(coordinate-value) <= threshold and low <= other <= high:
                    self.drag_mode = side
                    self.start = point
                    return
            if r != self.image.rect() and r.contains(point.toPoint()):
                self.drag_mode = 'move'
                self.start = point
                return
        self.start = point
        event.accept()

    def mouseMoveEvent(self, event):
        if self.pan_start is not None:
            self.pan += event.position()-self.pan_start
            self.pan_start = event.position()
            # Keep at least the image center reachable; Fit always resets panning.
            rect = self.image_rect()
            self.pan.setX(max(-rect.width()/2, min(rect.width()/2, self.pan.x())))
            self.pan.setY(max(-rect.height()/2, min(rect.height()/2, self.pan.y())))
            self.update()
            return
        if self.erasing:
            self.brush_cursor = event.position()
            self.mask.move(self.source_point(event.position()))
            self.update()
            return
        if self.start is None:
            if self.crop_enabled:
                p = event.position()
                box = self.image_rect()
                scale = box.width()/self.image.width()
                r = self.selection
                px,py = p.x()-box.x(),p.y()-box.y()
                l,t = r.x()*scale,r.y()*scale
                x2,y2 = l+r.width()*scale,t+r.height()*scale
                left,right = abs(px-l)<10,abs(px-x2)<10
                top,bottom = abs(py-t)<10,abs(py-y2)<10
                cursor = Qt.CrossCursor
                if l-10 <= px <= x2+10 and t-10 <= py <= y2+10:
                    if (left and top) or (right and bottom):
                        cursor = Qt.SizeFDiagCursor
                    elif (left and bottom) or (right and top):
                        cursor = Qt.SizeBDiagCursor
                    elif left or right:
                        cursor = Qt.SizeHorCursor
                    elif top or bottom:
                        cursor = Qt.SizeVerCursor
                    elif r != self.image.rect():
                        cursor = Qt.SizeAllCursor
                self.setCursor(cursor)
            return
        end = self.source_point(event.position())
        if self.drag_mode in ('left','right','top','bottom'):
            r = self.drag_rect
            left,top,right,bottom = r.x(),r.y(),r.x()+r.width(),r.y()+r.height()
            if self.drag_mode == 'left': left = min(right-1,round(end.x()))
            if self.drag_mode == 'right': right = max(left+1,round(end.x()))
            if self.drag_mode == 'top': top = min(bottom-1,round(end.y()))
            if self.drag_mode == 'bottom': bottom = max(top+1,round(end.y()))
            if self.ratio:
                if self.drag_mode in ('left','right'):
                    height = min(self.image.height(),(right-left)/self.ratio)
                    width = height*self.ratio
                    left,right = (right-width,right) if self.drag_mode=='left' else (left,left+width)
                    top = max(0,min(self.image.height()-height,r.center().y()-height/2))
                    bottom = top+height
                else:
                    width = min(self.image.width(),(bottom-top)*self.ratio)
                    height = width/self.ratio
                    top,bottom = (bottom-height,bottom) if self.drag_mode=='top' else (top,top+height)
                    left = max(0,min(self.image.width()-width,r.center().x()-width/2))
                    right = left+width
            self.selection = QRect(round(left),round(top),round(right-left),round(bottom-top)).intersected(self.image.rect())
        elif self.drag_mode == 'move':
            r = self.drag_rect
            x = max(0, min(self.image.width()-r.width(), r.x()+round(end.x()-self.start.x())))
            y = max(0, min(self.image.height()-r.height(), r.y()+round(end.y()-self.start.y())))
            self.selection = QRect(x, y, r.width(), r.height())
        else:
            dx, dy = end.x()-self.start.x(), end.y()-self.start.y()
            if self.ratio:
                sx, sy = (1 if dx >= 0 else -1), (1 if dy >= 0 else -1)
                width = max(abs(dx), abs(dy)*self.ratio)
                available_x = self.image.width()-self.start.x() if sx > 0 else self.start.x()
                available_y = self.image.height()-self.start.y() if sy > 0 else self.start.y()
                width = min(width, available_x, available_y*self.ratio)
                end = self.start + QPointF(sx*width, sy*width/self.ratio)
            left, top = math.floor(min(self.start.x(), end.x())), math.floor(min(self.start.y(), end.y()))
            right, bottom = math.ceil(max(self.start.x(), end.x())), math.ceil(max(self.start.y(), end.y()))
            self.selection = QRect(left, top, right-left, bottom-top).intersected(self.image.rect())
        self.update()
        self.selectionChanged.emit()

    def mouseReleaseEvent(self, event):
        if self.mask.drawing and event.button() == Qt.LeftButton:
            self.mask.move(self.source_point(event.position()))
            self.mask.drawing = False
            self.update()
            return
        if self.pan_start is not None:
            self.pan_start = None
            return
        if event.button() == Qt.LeftButton and self.start is not None:
            clicked = (event.position() - self.press_position).manhattanLength() < 3
            if not clicked:
                self.mouseMoveEvent(event)
            self.start = None
            if clicked or self.selection.isEmpty():
                self.selection = self.drag_rect if not self.drag_rect.isEmpty() else self.image.rect()
                self.selectionChanged.emit()
                self.update()

    def leaveEvent(self, event):
        self.brush_cursor = None
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        c = COLORS[QApplication.instance().property('theme') or 'dark']
        painter.fillRect(self.rect(), QColor(c['canvas']))
        rect = self.image_rect()
        painter.drawImage(rect, self.image)
        if self.erasing:
            scale = rect.width() / self.image.width()
            painter.save()
            painter.setClipRect(rect)
            painter.translate(rect.topLeft())
            painter.scale(scale, scale)
            overlay = QColor(c['accent'])
            overlay.setAlpha(120)
            self.mask.paint(painter, overlay)
            painter.restore()
            if self.brush_cursor is not None and rect.contains(self.brush_cursor):
                radius = self.brush_size * scale / 2
                for color, line in ((Qt.black, 3), (Qt.white, 1)):
                    painter.setPen(QPen(color, line))
                    painter.drawEllipse(self.brush_cursor, radius, radius)
        if self.crop_enabled and not self.selection.isEmpty():
            scale = rect.width()/self.image.width()
            selected = QRectF(rect.x()+self.selection.x()*scale, rect.y()+self.selection.y()*scale,
                              self.selection.width()*scale, self.selection.height()*scale)
            if self.selection != self.image.rect():
                painter.fillRect(rect, QColor(0, 0, 0, 130))
                painter.drawImage(selected, self.image, QRectF(self.selection))
            # Dual contrast keeps the grid legible on snow, sky and shadows.
            painter.setRenderHint(QPainter.Antialiasing)
            for color, thickness in ((QColor(0,0,0,90), 2.5), (QColor(255,255,255,195), 1)):
                painter.setPen(QPen(color, thickness))
                for part in (1/3,2/3):
                    x = selected.x()+selected.width()*part
                    y = selected.y()+selected.height()*part
                    painter.drawLine(QPointF(x, selected.top()), QPointF(x, selected.bottom()))
                    painter.drawLine(QPointF(selected.left(), y), QPointF(selected.right(), y))
            for color, thickness in ((QColor(0,0,0,145),3), (QColor(255,255,255,230),1.25)):
                painter.setPen(QPen(color, thickness))
                painter.drawRect(selected)
            painter.setPen(QPen(QColor(0,0,0,160), 1))
            painter.setBrush(Qt.white)
            for x in (selected.left(), selected.center().x(), selected.right()):
                for y in (selected.top(), selected.center().y(), selected.bottom()):
                    if x == selected.center().x() and y == selected.center().y():
                        continue
                    painter.drawRoundedRect(QRectF(x-4.5, y-4.5, 9, 9), 2, 2)
            painter.setBrush(Qt.NoBrush)
        if self.horizon_visible:
            painter.save()
            painter.translate(rect.center())
            painter.rotate(0)
            painter.setPen(QPen(QColor(c['accent']),2))
            length = min(self.width()*.35,rect.width()*.45)
            painter.drawLine(QPointF(-length,0),QPointF(length,0))
            painter.drawLine(QPointF(0,-10),QPointF(0,10))
            painter.restore()
            label = f'{self.horizon:+.2f}°'
            box = QRectF(rect.center().x()-45,rect.center().y()+16,90,28)
            painter.fillRect(box,QColor(c['panel']))
            painter.setPen(QColor(c['text']))
            painter.drawText(box,Qt.AlignCenter,label)
        painter.end()


class PhotoEditor(QDialog):
    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.setObjectName('embeddedEditor')
        self.path = Path(path)
        self.expected = fingerprint(self.path)
        self.original, self.format = load_photo(self.path)
        if fingerprint(self.path) != self.expected:
            raise ValueError('Фото изменилось во время открытия. Попробуйте ещё раз.')
        self.dirty = False
        self.history = []
        self.erase_task = None
        self.setWindowTitle('Изменить фото — ' + self.path.name)
        self.resize(1000, 760)
        self.canvas = CropCanvas(QImage(self.original))
        self.canvas.inset = 7
        self.flip_h_btn = IconButton('flip-horizontal-2', 'Отразить ↔')
        self.flip_v_btn = IconButton('flip-vertical-2', 'Отразить ↕')
        self.crop_btn = IconButton('crop', 'Обрезать')
        self.reset_btn = IconButton('reset', 'Сбросить')
        self.undo_btn = IconButton('undo-2', 'Отменить правку')
        self.undo_btn.clicked.connect(self.undo)
        self.rotate_left = IconButton('rotate-ccw', 'Повернуть −90°', compact=True)
        self.rotate_right = IconButton('rotate-cw', 'Повернуть +90°', compact=True)
        self.rotate_left.clicked.connect(lambda: self.rotate(-90))
        self.rotate_right.clicked.connect(lambda: self.rotate(90))
        self.aspect = QComboBox()
        for label, ratio in [('Свободно', None), ('1:1', 1), ('2:3',2/3), ('3:2',3/2), ('4:3',4/3), ('3:4',3/4), ('4:5', .8), ('9:16', 9/16), ('16:9', 16/9)]:
            self.aspect.addItem(label, ratio)
        self.aspect.currentIndexChanged.connect(lambda: self.canvas.set_ratio(self.aspect.currentData()))
        self.save_btn = IconButton('check', 'Сохранить')
        self.save_btn.setProperty('primary', True)
        self.cancel_btn = IconButton('x', 'Отмена')
        self.flip_h_btn.clicked.connect(lambda: self.flip(True))
        self.flip_v_btn.clicked.connect(lambda: self.flip(False))
        self.crop_btn.clicked.connect(self.crop)
        self.reset_btn.clicked.connect(self.reset)
        self.save_btn.clicked.connect(self.save)
        self.cancel_btn.clicked.connect(self.reject)
        self.canvas.selectionChanged.connect(self.update_controls)
        self.status = QLabel()
        self.crop_fields = []
        self.zoom_out = IconButton('minus', 'Уменьшить', compact=True)
        self.zoom_in = IconButton('plus', 'Увеличить', compact=True)
        self.zoom_fit = IconButton('fit-image', 'Вписать')
        self.zoom_label = ZoomReset(self.canvas.set_zoom)
        self.zoom_out.clicked.connect(lambda: self.canvas.set_zoom(self.canvas.zoom/1.25))
        self.zoom_in.clicked.connect(lambda: self.canvas.set_zoom(self.canvas.zoom*1.25))
        self.zoom_fit.clicked.connect(lambda: self.canvas.set_zoom(1))
        self.canvas.zoomChanged.connect(lambda value: self.zoom_label.setText(f'{value*100:.0f}%'))
        self.angle = QDoubleSpinBox()
        self.angle.setButtonSymbols(QAbstractSpinBox.PlusMinus)
        self.angle.setRange(-45,45)
        self.angle.setDecimals(2)
        self.angle.setSingleStep(.1)
        self.angle.setSuffix('°')
        self.angle.setAccessibleName('Угол выравнивания горизонта')
        self.horizon_source = None
        self.angle.valueChanged.connect(self.preview_horizon)
        self.straighten_btn = IconButton('horizon','Выровнять')
        self.straighten_btn.clicked.connect(self.straighten)
        self.tools = Inspector()
        column = self.tools.column
        self.tools.section('Кадрирование')
        self.aspect.setParent(self)
        self.aspect.hide()
        self.ratio_cards = RatioCards(self.aspect)
        column.addWidget(self.ratio_cards)
        self.coordinates = QWidget()
        coordinates = QGridLayout(self.coordinates)
        coordinates.setContentsMargins(0,0,0,0)
        coordinates.setColumnStretch(1,1)
        coordinates.setColumnStretch(3,1)
        for i,label in enumerate(('X','Y','Ширина','Высота')):
            spin = QSpinBox()
            spin.setButtonSymbols(QAbstractSpinBox.PlusMinus)
            spin.setRange(0,1000000)
            spin.setSuffix(' px')
            spin.setAccessibleName('Обрезка: '+label)
            spin.valueChanged.connect(self.exact_crop)
            caption = QLabel(('X','Y','Ш','В')[i])
            caption.setToolTip(label)
            coordinates.addWidget(caption,i//2,(i%2)*2)
            coordinates.addWidget(spin,i//2,(i%2)*2+1)
            spin.setMinimumWidth(75)
            self.crop_fields.append(spin)
        column.addWidget(self.coordinates)
        column.addWidget(self.crop_btn)
        self.tools.section('Поворот и отражение')
        rotations = QHBoxLayout()
        for button in (self.rotate_left,self.rotate_right,self.flip_h_btn,self.flip_v_btn):
            button.compact = True
            button.refresh_size()
            rotations.addWidget(button)
        self.flip_h_btn.setToolTip('Отразить по горизонтали')
        self.flip_v_btn.setToolTip('Отразить по вертикали')
        column.addLayout(rotations)
        self.tools.section('Горизонт')
        horizon = QHBoxLayout()
        horizon.addWidget(self.angle,1)
        horizon.addWidget(self.straighten_btn)
        column.addLayout(horizon)
        self.eraser_toggle = IconButton('eraser','Ластик')
        self.eraser_toggle.setCheckable(True)
        self.eraser_toggle.setToolTip('Закрасьте объект целиком, включая края и тень')
        self.eraser_toggle.toggled.connect(self.change_tool)
        column.addSpacing(6)
        column.addWidget(self.eraser_toggle)
        self.eraser_options = QWidget()
        eraser_layout = QVBoxLayout(self.eraser_options)
        eraser_layout.setContentsMargins(0,0,0,0)
        from .ui import ChoiceBox
        self.method = ChoiceBox()
        self.method.addItems(['Автоподбор фона','Сохранить текстуру','Гладкий фон'])
        eraser_layout.addWidget(self.method)
        self.brush = QSlider(Qt.Horizontal)
        self.brush.setAccessibleName('Размер кисти')
        self.brush.setRange(1, max(64,min(1200,max(self.original.width(),self.original.height())//4)))
        self.brush.setValue(self.canvas.brush_size)
        self.brush.valueChanged.connect(self.set_brush_size)
        field(eraser_layout,'Размер кисти',self.brush)
        self.erase_btn = IconButton('eraser', 'Убрать объект')
        self.erase_btn.setProperty('primary',True)
        self.erase_btn.clicked.connect(lambda: self.apply_eraser())
        self.clear_mask_btn = IconButton('x', 'Очистить')
        self.clear_mask_btn.clicked.connect(self.clear_mask)
        brush_actions = QHBoxLayout()
        brush_actions.addWidget(self.erase_btn,1)
        brush_actions.addWidget(self.clear_mask_btn)
        eraser_layout.addLayout(brush_actions)
        column.addWidget(self.eraser_options)
        self.eraser_options.hide()
        self.transforms = (self.ratio_cards,*self.crop_fields,self.angle,self.rotate_left,self.rotate_right,
                           self.flip_h_btn,self.flip_v_btn,self.straighten_btn)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12,10,12,10)
        layout.setSpacing(8)
        header = QHBoxLayout()
        title = ElidedLabel('Фото · '+self.path.name)
        title.setObjectName('sectionTitle')
        from .editor_widgets import ToolSymbol
        header.addWidget(ToolSymbol('images'))
        header.addWidget(title,1)
        header.addWidget(self.undo_btn)
        header.addWidget(self.reset_btn)
        layout.addLayout(header)
        workspace = QHBoxLayout()
        self.preview_host = PreviewHost(self.canvas,(self.zoom_out,self.zoom_label,self.zoom_in,self.zoom_fit), floating=False)
        workspace.setContentsMargins(0,0,0,0)
        workspace.addWidget(self.preview_host,1)
        workspace.addWidget(self.tools)
        container = QWidget()
        container.setLayout(workspace)
        layout.addWidget(container,1)
        footer = QHBoxLayout()
        footer.addWidget(self.status,1)
        footer.addWidget(self.cancel_btn)
        footer.addWidget(self.save_btn)
        layout.addLayout(footer)
        self.update_controls()

    def update_controls(self):
        selection = self.canvas.selection
        selected = not selection.isEmpty() and selection != self.canvas.image.rect()
        tilted = bool(self.angle.value())
        if self.canvas.ratio is None and self.aspect.currentIndex() != 0:
            self.aspect.setCurrentIndex(0)
        marked = bool(self.canvas.mask.strokes)
        self.erase_btn.setEnabled(marked)
        self.clear_mask_btn.setEnabled(marked)
        self.undo_btn.setEnabled(bool(self.history) or marked or selected or tilted)
        self.crop_btn.setEnabled(selected and not self.canvas.erasing)
        self.save_btn.setEnabled(self.dirty or selected or marked or tilted)
        self.reset_btn.setEnabled(self.dirty or selected or marked or tilted)
        size = selection.size() if selected else self.canvas.image.size()
        self.status.setText(('Выделено: ' if selected else 'Размер: ') + f'{size.width()} × {size.height()} px')
        if hasattr(self, 'crop_fields'):
            rect = selection if selected else self.canvas.image.rect()
            for spin in self.crop_fields:
                spin.blockSignals(True)
            w, h = self.canvas.image.width(), self.canvas.image.height()
            for spin, maximum, value in zip(self.crop_fields, (w-1, h-1, w-rect.x(), h-rect.y()), (rect.x(), rect.y(), rect.width(), rect.height())):
                spin.setMaximum(maximum)
                spin.setValue(value)
                spin.blockSignals(False)

    def exact_crop(self):
        if len(self.crop_fields) != 4:
            return
        x, y, width, height = [spin.value() for spin in self.crop_fields]
        width = max(1, min(width, self.canvas.image.width()-x))
        height = max(1, min(height, self.canvas.image.height()-y))
        self.aspect.blockSignals(True)
        self.aspect.setCurrentIndex(0)
        self.aspect.blockSignals(False)
        self.ratio_cards.sync()
        self.canvas.ratio = None
        self.canvas.selection = QRect(x, y, width, height)
        self.canvas.update()
        self.update_controls()

    def change_tool(self, active):
        if active:
            self.straighten()
            self.crop()
        elif self.canvas.mask.strokes:
            self.apply_eraser()
        self.canvas.erasing = active
        self.canvas.crop_enabled = not active
        self.canvas.setCursor(Qt.CrossCursor)
        self.canvas.setAccessibleName('Кисть ластика' if active else 'Область обрезки фотографии')
        self.coordinates.setVisible(not active)
        self.crop_btn.setVisible(not active)
        self.eraser_options.setVisible(active)
        for widget in self.transforms:
            widget.setEnabled(not active)
        if active:
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0,self,lambda: self.tools.ensureWidgetVisible(self.clear_mask_btn,0,8))
        self.canvas.update()
        self.update_controls()

    def set_brush_size(self, value):
        self.canvas.brush_size = value
        self.canvas.update()

    def clear_mask(self):
        self.canvas.mask.clear()
        self.canvas.update()
        self.update_controls()

    def apply_eraser(self, save_after=False):
        if self.erase_task or not self.canvas.mask.strokes:
            return
        self.erase_bounds, mask = self.canvas.mask.snapshot(self.canvas.image)
        self.erase_task = EraseTask(self.canvas.image.copy(self.erase_bounds), mask, self.method.currentIndex())
        self.save_after_erase = save_after
        self.erase_task.signals.finished.connect(self.finish_eraser)
        self.status.setText('Восстановление фона…')
        self.setEnabled(False)
        try:
            QThreadPool.globalInstance().start(self.erase_task)
        except RuntimeError as exc:
            self.finish_eraser(QImage(), str(exc))

    def finish_eraser(self, patch, error):
        mask = self.erase_task.mask
        self.erase_task = None
        self.setEnabled(True)
        if error:
            self.eraser_toggle.setChecked(True)
            self.update_controls()
            QMessageBox.warning(self, 'Ластик', error)
            return
        self.remember()
        # Draw only the marked pixels even for wide-gamut or high-depth originals.
        if self.canvas.image.format() in (QImage.Format_Indexed8, QImage.Format_Mono, QImage.Format_MonoLSB):
            self.canvas.image = self.canvas.image.convertToFormat(QImage.Format_ARGB32)
        painter = QPainter(self.canvas.image)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        from PySide6.QtGui import QRegion, QBitmap
        marked = QRegion(QBitmap.fromImage(mask.createMaskFromColor(QColor('black').rgb(), Qt.MaskInColor)))
        painter.setClipRegion(marked.translated(self.erase_bounds.topLeft()))
        painter.drawImage(self.erase_bounds.topLeft(), patch)
        painter.end()
        self.dirty = True
        self.clear_mask()
        if self.save_after_erase:
            self.save()

    def preview_horizon(self, angle):
        if self.horizon_source is None:
            self.crop()
            self.horizon_source = QImage(self.canvas.image)
        source = self.horizon_source
        self.canvas.horizon_visible = bool(angle)
        self.canvas.horizon = angle
        rotated = source.transformed(QTransform().rotate(angle), Qt.SmoothTransformation)
        radians = math.radians(abs(angle))
        w,h = source.width(),source.height()
        factor = min(w/(w*math.cos(radians)+h*math.sin(radians)),h/(w*math.sin(radians)+h*math.cos(radians)))
        cw,ch = max(1,int(w*factor)-2),max(1,int(h*factor)-2)
        self.canvas.image = source.copy() if not angle else rotated.copy((rotated.width()-cw)//2,(rotated.height()-ch)//2,cw,ch)
        self.canvas.clear_selection()
        if not angle:
            self.horizon_source = None
        self.update_controls()

    def straighten(self):
        if self.horizon_source is None:
            return
        self.remember(self.horizon_source)
        self.dirty = True
        self.horizon_source = None
        self.reset_angle()
        self.canvas.set_zoom(1)
        self.update_controls()

    def reset_angle(self):
        self.angle.blockSignals(True)
        self.angle.setValue(0)
        self.angle.blockSignals(False)
        self.canvas.horizon = 0
        self.canvas.horizon_visible = False
        self.canvas.update()

    def remember(self, image=None):
        self.history.append(QImage(self.canvas.image if image is None else image))
        # Bound memory retained for full-resolution images.
        while len(self.history) > 1 and sum(image.sizeInBytes() for image in self.history) > 256*1024*1024:
            self.history.pop(0)

    def undo(self):
        if self.canvas.mask.strokes:
            self.canvas.mask.strokes.pop()
            self.canvas.update()
            self.update_controls()
            return
        if self.canvas.selection != self.canvas.image.rect():
            self.canvas.clear_selection()
            return
        if self.horizon_source is not None:
            self.canvas.image = self.horizon_source
            self.horizon_source = None
            self.reset_angle()
            self.canvas.clear_selection()
            return
        if self.history:
            self.canvas.image = self.history.pop()
            self.dirty = self.canvas.image != self.original
            self.canvas.clear_selection()

    def rotate(self, angle):
        self.straighten()
        self.crop()
        self.remember()
        self.canvas.image = self.canvas.image.transformed(QTransform().rotate(angle))
        self.dirty = True
        self.canvas.clear_selection()

    def flip(self, horizontal):
        self.straighten()
        self.crop()
        self.remember()
        self.canvas.image = self.canvas.image.flipped(Qt.Horizontal if horizontal else Qt.Vertical)
        self.dirty = True
        self.canvas.clear_selection()

    def crop(self):
        if self.canvas.selection.isEmpty() or self.canvas.selection == self.canvas.image.rect():
            return
        if self.horizon_source is not None:
            self.straighten()
        self.remember()
        self.canvas.image = self.canvas.image.copy(self.canvas.selection)
        self.canvas.set_zoom(1)
        self.dirty = True
        self.canvas.clear_selection()

    def reset(self):
        self.clear_mask()
        self.horizon_source = None
        self.reset_angle()
        self.remember()
        self.canvas.image = QImage(self.original)
        self.dirty = False
        self.canvas.clear_selection()

    def save(self):
        if self.canvas.mask.strokes:
            self.apply_eraser(save_after=True)
            return
        self.straighten()
        if not self.dirty and self.canvas.selection == self.canvas.image.rect():
            return
        self.crop()
        try:
            replace_photo(self.path, self.canvas.image, self.format, self.expected)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, 'Не удалось сохранить фото', str(exc))
            return
        self.dirty = False
        self.accept()

    def reject(self):
        if self.erase_task:
            return
        if self.dirty or self.angle.value() or self.canvas.selection != self.canvas.image.rect() or self.canvas.mask.strokes:
            answer = QMessageBox.question(self, 'Несохранённые правки', 'Закрыть редактор без сохранения?',
                                          QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Cancel)
            if answer != QMessageBox.Discard:
                return
        super().reject()
