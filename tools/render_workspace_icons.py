"""Build transparent Windows tab icons from the vector marks."""
import os
from pathlib import Path
import struct

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer


def icon_data(svg):
    renderer = QSvgRenderer(QByteArray(svg.encode('utf-8')))
    assert renderer.isValid()
    sizes = (16, 20, 24, 28, 30, 32, 36, 40, 42, 48, 54, 60, 64, 72, 96)
    directory, frames = [], []
    offset = 6 + 16 * len(sizes)
    for size in sizes:
        image = QImage(size*4, size*4, QImage.Format_ARGB32)
        image.fill(0)
        painter = QPainter(image)
        renderer.render(painter)
        painter.end()
        from PySide6.QtCore import Qt
        image = image.scaled(size, size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        output = QBuffer()
        output.open(QIODevice.WriteOnly)
        assert image.save(output, 'PNG')
        frame = bytes(output.data())
        frames.append(frame)
        directory.append(struct.pack('<BBBBHHII', size, size, 0, 0, 1, 32, len(frame), offset))
        offset += len(frame)
    return struct.pack('<HHH', 0, 1, len(sizes)) + b''.join(directory + frames)


if __name__ == '__main__':
    app = QGuiApplication([])
    assets = Path(__file__).resolve().parents[1] / 'native/tab-icons'
    for source in assets.glob('*.svg'):
        svg = source.read_text(encoding='utf-8')
        for mode, foreground in [('dark', '#F5EBDA'), ('light', '#37312C')]:
            source.with_suffix(f'.{mode}.ico').write_bytes(icon_data(svg.replace('currentColor', foreground)))
