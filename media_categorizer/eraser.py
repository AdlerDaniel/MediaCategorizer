"""A full-resolution brush mask and background restoration worker."""
import ctypes
from .native_engine import library

from PySide6.QtCore import QObject, QRunnable, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen


class BrushMask:
    def __init__(self):
        self.strokes = []
        self.drawing = False

    def start(self, point, diameter):
        self.strokes.append((QPainterPath(point), diameter))
        self.drawing = True

    def move(self, point):
        if self.drawing:
            self.strokes[-1][0].lineTo(point)

    def clear(self):
        self.strokes.clear()
        self.drawing = False

    def paint(self, painter, color):
        for path, diameter in self.strokes:
            pen = QPen(color, diameter, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(pen)
            if path.elementCount() == 1:
                painter.drawPoint(path.currentPosition())
            else:
                painter.drawPath(path)

    def snapshot(self, image):
        bounds = None
        for path, diameter in self.strokes:
            radius = diameter / 2 + 2
            rect = path.boundingRect().adjusted(-radius,-radius,radius,radius).toAlignedRect()
            bounds = rect if bounds is None else bounds.united(rect)
        # Only allocate buffers for the affected region and its sample border.
        margin = min(640, max(48, bounds.width()+12, bounds.height()+12))
        bounds = bounds.adjusted(-margin,-margin,margin,margin).intersected(image.rect())
        mask = QImage(bounds.size(), QImage.Format_Grayscale8)
        mask.fill(0)
        painter = QPainter(mask)
        painter.translate(-bounds.topLeft())
        self.paint(painter, QColor('white'))
        painter.end()
        return bounds, mask


class EraseSignals(QObject):
    finished = Signal(QImage, str)


class EraseTask(QRunnable):
    def __init__(self, image, mask, mode=0):
        self.mode = mode
        super().__init__()
        self.image = image
        self.mask = mask
        self.signals = EraseSignals()

    def run(self):
        try:
            pixels = self.image.convertToFormat(QImage.Format_RGBA8888)
            width, height = pixels.width(), pixels.height()
            if pixels.isNull():
                raise ValueError('Не удалось подготовить выделенную область.')
            # Grayscale scanlines may include padding; the Rust mask is packed.
            packed = bytearray(width * height)
            raw = self.mask.constBits()
            stride = self.mask.bytesPerLine()
            for y in range(height):
                packed[y*width:(y+1)*width] = raw[y*stride:y*stride+width]
            pointer = ctypes.c_ubyte.from_buffer(pixels.bits())
            selection = ctypes.c_ubyte.from_buffer(packed)
            result = library().erase_with_mode(ctypes.addressof(pointer), pixels.sizeInBytes(),
                              ctypes.addressof(selection), len(packed), width, height, self.mode)
            if result:
                raise ValueError('Оставьте вокруг объекта немного фона для восстановления.')
            self.signals.finished.emit(pixels, '')
        except Exception as exc:
            self.signals.finished.emit(QImage(), str(exc))
