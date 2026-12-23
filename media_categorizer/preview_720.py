"""Bound the presented frame, independently of any on-disk seek cache."""
import ctypes as C
from functools import lru_cache
from pathlib import Path
import time

import PySide6
from PySide6.QtCore import QObject, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtMultimedia import QVideoFrame, QVideoFrameFormat


def fit_720(width, height):
    scale = min(1., 1280 / max(width, height), 720 / min(width, height))
    if scale == 1:
        return int(width), int(height)
    return tuple(max(2, round(value * scale / 2) * 2) for value in (width, height))


# Reuse Qt Multimedia's bundled FFmpeg scaler. Keep YUV in its native format,
# avoiding a full-resolution RGB readback and preserving HDR colour metadata.
_FORMATS = {'Format_NV12': 'nv12', 'Format_NV21': 'nv21', 'Format_YUV420P': 'yuv420p',
            'Format_YUV420P10': 'yuv420p10le', 'Format_P010': 'p010le', 'Format_P016': 'p016le'}
_Planes = C.c_void_p * 4
_Strides = C.c_int * 4


@lru_cache(maxsize=1)
def _libraries():
    directory = Path(PySide6.__file__).parent
    try:
        util = C.CDLL(str(directory / 'avutil-59.dll'))
        sws = C.CDLL(str(directory / 'swscale-8.dll'))
        util.av_get_pix_fmt.argtypes = [C.c_char_p]
        sws.sws_getContext.argtypes = [C.c_int] * 7 + [C.c_void_p] * 3
        sws.sws_getContext.restype = C.c_void_p
        sws.sws_scale.argtypes = [C.c_void_p, _Planes, _Strides, C.c_int, C.c_int, _Planes, _Strides]
        sws.sws_freeContext.argtypes = [C.c_void_p]
        sws.sws_freeContext.restype = None
        return util, sws
    except (AttributeError, OSError):
        return None


def _planes(frame, fmt):
    count = 3 if fmt.startswith('yuv') else 2
    if frame.planeCount() != count:
        raise ValueError('Unexpected plane count')
    addresses, strides = _Planes(), _Strides()
    for i in range(count):
        stride = frame.bytesPerLine(i)
        rows = (frame.height() + 1) // 2 if i else frame.height()
        cols = (frame.width() + 1) // 2 if i else frame.width()
        size = 2 if fmt.endswith('le') else 1
        if i and count == 2:
            size *= 2
        if stride < cols * size or frame.mappedBytes(i) < rows * stride:
            raise ValueError('Invalid video stride')
        addresses[i] = C.addressof(C.c_ubyte.from_buffer(frame.bits(i)))
        strides[i] = stride
    return addresses, strides


@lru_cache(maxsize=1)
def _plane_filter():
    from .native_engine import library
    try:
        resize = library().preview_plane
    except (OSError, AttributeError):
        return None
    resize.argtypes = [C.c_void_p, C.c_size_t, C.c_size_t] * 2 + [C.c_size_t] * 4
    resize.restype = C.c_bool
    return resize


def _direct(frame, result, src, src_stride, dst, dst_stride, fmt):
    if fmt not in ('nv12', 'nv21', 'yuv420p'):
        return False
    divisor = 1 if frame.width() == result.width() * 3 else 2
    if (frame.width() * divisor != result.width() * 3 or
            frame.height() * divisor != result.height() * 3):
        return False
    resize = _plane_filter()
    if not resize:
        return False
    for i in range(frame.planeCount()):
        step = 2 if i and frame.planeCount() == 2 else 1
        if not resize(src[i], frame.mappedBytes(i), src_stride[i],
                      dst[i], result.mappedBytes(i), dst_stride[i],
                      result.width() >> bool(i), result.height() >> bool(i), step, divisor):
            return False
    return True


def _yuv(frame, size):
    fmt = _FORMATS.get(frame.pixelFormat().name)
    if not fmt or not _libraries():
        return None
    util, sws = _libraries()
    code = util.av_get_pix_fmt(fmt.encode())
    if code < 0 or not frame.map(QVideoFrame.ReadOnly):
        return None
    try:
        surface = QVideoFrameFormat(frame.surfaceFormat())
        surface.setFrameSize(size)
        surface.setViewport(QRect(0, 0, size.width(), size.height()))
        result = QVideoFrame(surface)
        if not result.map(QVideoFrame.WriteOnly):
            return None
        try:
            src, src_stride = _planes(frame, fmt)
            dst, dst_stride = _planes(result, fmt)
            if not _direct(frame, result, src, src_stride, dst, dst_stride, fmt):
                context = sws.sws_getContext(frame.width(), frame.height(), code,
                                             size.width(), size.height(), code, 2, None, None, None)
                if not context:
                    return None
                try:
                    if sws.sws_scale(context, src, src_stride, 0, frame.height(), dst, dst_stride) != size.height():
                        return None
                finally:
                    sws.sws_freeContext(context)
        finally:
            result.unmap()
    finally:
        frame.unmap()
    result.setRotation(frame.rotation())
    result.setMirrored(frame.mirrored())
    return result


def scale_frame(frame):
    if not frame.isValid():
        return frame
    size = QSize(*fit_720(frame.width(), frame.height()))
    if size == frame.size():
        return frame
    try:
        result = _yuv(frame, size)
    except (ValueError, TypeError, BufferError):
        result = None
    if result is None:
        # toImage applies the presentation transform; apply it only once.
        image = frame.toImage()
        if image.isNull():
            return QVideoFrame()
        if (image.width() > image.height()) != (frame.width() > frame.height()):
            size.transpose()
        result = QVideoFrame(image.scaled(size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
    result.setStartTime(frame.startTime())
    result.setEndTime(frame.endTime())
    result.setStreamFrameRate(frame.streamFrameRate())
    return result


class PreviewFrames(QObject):
    """Keep texture mapping on the Qt video thread. Coalesce queued frames."""
    presented = Signal(object)

    def __init__(self, parent):
        super().__init__(parent)
        self.pending = None
        self.last = 0.
        self.timer = QTimer(self, singleShot=True)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self._present)

    def reset(self):
        self.timer.stop()
        self.pending = None
        self.last = 0.

    def submit(self, frame, enabled=True, playing=False):
        if not frame.isValid():
            return
        if not enabled or frame.size().toTuple() == fit_720(frame.width(), frame.height()):
            self.reset()
            self.presented.emit(frame)
            return
        self.pending = QVideoFrame(frame)
        if not playing:
            self.timer.stop()
            self._present()
        elif not self.timer.isActive():
            # A slow renderer must never build a FIFO of obsolete 4K textures.
            self.timer.start(max(0, round(1000 * (self.last + 1/30 - time.monotonic()))))

    def _present(self):
        frame, self.pending = self.pending, None
        if frame is None:
            return
        self.last = time.monotonic()
        result = scale_frame(frame)
        if result.isValid():
            self.presented.emit(result)
