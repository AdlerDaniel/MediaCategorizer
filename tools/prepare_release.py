"""Generate application icon and Windows version metadata from APP_VERSION."""
import sys
import struct
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtCore import Qt, QRectF, QBuffer, QByteArray, QIODevice
from media_categorizer.constants import APP_VERSION, APP_NAME
root = Path(__file__).resolve().parents[1]
app = QApplication.instance() or QApplication([])
source = QSvgRenderer(str(root / 'media_categorizer/assets/app.svg'))
assert source.isValid(), 'Application SVG icon is missing or invalid'
preview = QImage(1024, 1024, QImage.Format_ARGB32)
preview.fill(Qt.transparent)
painter = QPainter(preview)
source.render(painter, QRectF(0, 0, 1024, 1024))
painter.end()
assert preview.save(str(root / 'media_categorizer/assets/app-source.png'))
sizes = (16, 24, 32, 48, 64, 128, 256)
frames = []
for size in sizes:
    image = QImage(size, size, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    source.render(painter, QRectF(0, 0, size, size))
    painter.end()
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    assert image.save(buffer, 'PNG')
    frames.append(bytes(data))
offset = 6 + 16*len(frames)
directory = bytearray(struct.pack('<HHH', 0, 1, len(frames)))
for size, frame in zip(sizes, frames):
    directory.extend(struct.pack('<BBBBHHII', size % 256, size % 256, 0, 0, 1, 32, len(frame), offset))
    offset += len(frame)
(root / 'media_categorizer/assets/app.ico').write_bytes(directory + b''.join(frames))
version = tuple(map(int, APP_VERSION.split('.'))) + (0,)
(root / 'installer/version.txt').write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={version}, prodvers={version}, mask=0x3f, flags=0, OS=0x40004, fileType=1, subtype=0, date=(0,0)),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('FileDescription', '{APP_NAME}'),
    StringStruct('FileVersion', '{APP_VERSION}'),
    StringStruct('ProductName', '{APP_NAME}'),
    StringStruct('ProductVersion', '{APP_VERSION}'),
    StringStruct('OriginalFilename', 'MediaCategorizer.exe')
  ])]), VarFileInfo([VarStruct('Translation', [1033,1200])])]
)
""", encoding='utf-8')
print(APP_VERSION)
