"""Qt image loading with bundled HEIC/HEIF decoding via libheif."""
from io import BytesIO
from pathlib import Path
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener
from PySide6.QtGui import QImage, QImageReader
from PySide6.QtCore import Qt, QBuffer, QByteArray, QIODevice

register_heif_opener()
HEIF_EXTENSIONS = {'.heic','.heif'}

def pillow_photo(path):
    with Image.open(path) as photo:
        return ImageOps.exif_transpose(photo).convert('RGB')

def read_image(path, size=None):
    path = Path(path)
    if path.suffix.lower() not in HEIF_EXTENSIONS:
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        raw = reader.size()
        if size is not None and raw.isValid():
            reader.setScaledSize(raw.scaled(size,Qt.KeepAspectRatio))
        image = reader.read()
        if not image.isNull():
            return image
    try:
        photo = pillow_photo(path)
        if size is not None:
            photo.thumbnail((size.width(),size.height()),Image.Resampling.LANCZOS)
        data = photo.tobytes()
        return QImage(data,photo.width,photo.height,photo.width*3,QImage.Format_RGB888).copy()
    except (OSError,ValueError):
        return QImage()

def encode_heif(image):
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    if not image.save(buffer,'PNG'):
        raise OSError('Не удалось подготовить фото для сохранения HEIC')
    with Image.open(BytesIO(bytes(data))) as photo:
        output = BytesIO()
        photo.convert('RGB').save(output,format='HEIF',quality=95)
        return output.getvalue()
