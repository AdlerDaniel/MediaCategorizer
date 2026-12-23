"""libmpv owns the playback clock, audio device and Direct3D swapchain.
Qt only handles controls, window geometry and coalesced player notifications.
"""
import ctypes as C
from functools import lru_cache
import os
from pathlib import Path
import sys
import time

from PySide6.QtCore import QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QMediaPlayer as Player, QMediaMetaData
from PySide6.QtWidgets import QWidget

ROOT = Path(__file__).resolve().parents[1]
DLL = (Path(sys.executable).parent if getattr(sys, 'frozen', False)
       else ROOT / 'build/mpvqa') / 'libmpv-2.dll'
if not DLL.is_file() and getattr(sys, 'frozen', False):
    DLL = ROOT / DLL.name
AVAILABLE = (sys.platform == 'win32' and DLL.is_file()
             and os.getenv('QT_QPA_PLATFORM', 'windows') not in ('offscreen', 'minimal')
             and os.getenv('KM_VIDEO_ENGINE') != 'qt'
             # Legacy diagnostics tap QVideoSink and QAudioBufferOutput.
             and not {'--verify-video', '--verify-audio'}.intersection(sys.argv))
SHADERS = Path(__file__).parent / 'assets' / 'mpv'


class Event(C.Structure):
    _fields_ = [('id', C.c_int), ('error', C.c_int), ('tag', C.c_uint64), ('data', C.c_void_p)]


class Property(C.Structure):
    _fields_ = [('name', C.c_char_p), ('format', C.c_int), ('value', C.c_void_p)]


class ByteArray(C.Structure):
    _fields_ = [('data', C.c_void_p), ('size', C.c_size_t)]


class Node(C.Structure):
    # mpv_node's union is 64 bits on x64. Only maps, byte arrays and ints
    # are used below. The caller owns the buffers until the copy completes.
    _fields_ = [('value', C.c_uint64), ('format', C.c_int)]


class NodeList(C.Structure):
    _fields_ = [('count', C.c_int), ('values', C.POINTER(Node)), ('keys', C.POINTER(C.c_char_p))]


def screenshot(node, thumbnail=False):
    if node.format != 8 or not node.value:
        return QImage()
    values = NodeList.from_address(node.value)
    fields = {values.keys[i]: values.values[i] for i in range(values.count)}
    if not all(name in fields and fields[name].format == 4 for name in (b'w', b'h', b'stride')):
        return QImage()
    if b'data' not in fields or fields[b'data'].format != 9:
        return QImage()
    width, height, stride = (fields[name].value for name in (b'w', b'h', b'stride'))
    data = ByteArray.from_address(fields[b'data'].value)
    if not data.data or not width or not height or stride < width*4 or stride*height > data.size:
        return QImage()
    raw = (C.c_ubyte * data.size).from_address(data.data)
    image = QImage(raw, width, height, stride, QImage.Format_RGB32)
    if thumbnail:
        return image.scaled(140, 84, Qt.KeepAspectRatio).copy()
    return image.copy()


@lru_cache(maxsize=1)
def library():
    lib = C.CDLL(str(DLL))
    ptr, text, num, tag = C.c_void_p, C.c_char_p, C.c_int, C.c_uint64
    def bind(name, result, *args):
        method = getattr(lib, 'mpv_' + name)
        method.argtypes, method.restype = args, result
        setattr(lib, name, method)
    bind('create', ptr)
    bind('initialize', num, ptr)
    bind('set_option_string', num, ptr, text, text)
    bind('set_property_string', num, ptr, text, text)
    bind('get_property_string', ptr, ptr, text)
    bind('observe_property', num, ptr, tag, text, num)
    bind('command', num, ptr, C.POINTER(text))
    bind('command_ret', num, ptr, C.POINTER(text), C.POINTER(Node))
    bind('free_node_contents', None, C.POINTER(Node))
    bind('command_async', num, ptr, tag, C.POINTER(text))
    bind('wait_event', C.POINTER(Event), ptr, C.c_double)
    bind('error_string', text, num)
    bind('terminate_destroy', None, ptr)
    bind('free', None, ptr)
    return lib


class PreloadBudget:
    """Defer background work during CPU contention or late video presentation."""
    def __init__(self):
        self.sample = self.times()
        self.checked = time.monotonic()
        self.busy_until = 0.

    @staticmethod
    def times():
        idle, kernel, user = C.c_uint64(), C.c_uint64(), C.c_uint64()
        if C.windll.kernel32.GetSystemTimes(C.byref(idle), C.byref(kernel), C.byref(user)):
            return idle.value, kernel.value + user.value
        return 0, 0

    def busy(self, player):
        now = time.monotonic()
        if now - self.checked >= .15:
            idle, total = self.times()
            elapsed = total - self.sample[1]
            if elapsed > 0 and idle - self.sample[0] < .18 * elapsed:
                self.busy_until = now + .65
            self.sample, self.checked = (idle, total), now
        return now < self.busy_until or (player is not None and now < player.late_until)


class MpvAudio:
    def __init__(self, player):
        self.player = player
        self.level = 1.
        self.muted = False

    def volume(self):
        return self.level

    def setVolume(self, value):
        if self.level == value:
            return
        self.level = min(2., max(0., value))
        self.player.set('volume', self.level * 100)

    def isMuted(self):
        return self.muted

    def setMuted(self, muted):
        if self.muted == muted:
            return
        self.muted = muted
        self.player.set('mute', 'yes' if muted else 'no')


class MpvPlayer(QObject):
    mediaStatusChanged = Signal(object)
    playbackStateChanged = Signal(object)
    durationChanged = Signal(int)
    positionChanged = Signal(int)
    errorOccurred = Signal(object, str)
    frameReady = Signal()
    thumbnailReady = Signal(QImage)

    def __init__(self, parent):
        super().__init__(parent)
        self.audio = MpvAudio(self)
        self.handle = self.surface = None
        self.url = QUrl()
        self.generation = 0
        self.speed = 1.
        self.state, self.status = Player.StoppedState, Player.NoMedia
        self.timer = QTimer(self)
        self.timer.setInterval(20)
        self.timer.timeout.connect(self.poll)
        self.reset()
        parent.destroyed.connect(self.shutdown)

    def reset(self):
        self.generation += 1
        self.ms = self.length = self.drops = 0
        self.late_until = self.last_drop = 0.
        self.loaded = self.ready = self.rotating = False
        self.size = QSize()
        self.fps = 0.
        self.codec = ''
        self.pending_seek = None
        self.base_rotation = 0

    def attach(self, parent, limit):
        if self.surface is None:
            self.surface = QWidget(parent)
            self.surface.setAttribute(Qt.WA_NativeWindow)
            self.surface.setAttribute(Qt.WA_TransparentForMouseEvents)
            self.surface.setGeometry(parent.rect())
            self.surface.hide()
        if self.handle:
            # Reuse the idle swapchain instead of rebuilding D3D on each file.
            self.transform(0, False, limit)
            return
        self.api = library()
        self.handle = self.api.create()
        if not self.handle:
            raise RuntimeError('mpv_create failed')
        self.rotation, self.mirror, self.limit = 0, False, limit
        options = {
            'wid': str(int(self.surface.winId())), 'config': 'no', 'load-scripts': 'no',
            'osc': 'no', 'ytdl': 'no', 'input-default-bindings': 'no',
            'input-vo-keyboard': 'no', 'input-cursor': 'no', 'input-cursor-passthrough': 'yes',
            'osd-level': '0', 'sub-auto': 'no', 'audio-file-auto': 'no', 'sid': 'no',
            'vo': 'gpu', 'gpu-api': 'd3d11', 'gpu-context': 'd3d11',
            'hwdec': 'd3d11va', 'hwdec-software-fallback': 'yes',
            'scale': 'bilinear', 'dscale': 'bilinear', 'framedrop': 'vo',
            'force-window': 'yes', 'keep-open': 'yes', 'idle': 'yes', 'pause': 'yes', 'stop-screensaver': 'no',
            'volume-max': '200', 'volume': str(self.audio.level * 100),
            'mute': 'yes' if self.audio.muted else 'no', 'speed': str(self.speed),
        }
        if limit:
            options['glsl-shaders'] = (SHADERS / 'preview.glsl').as_posix()
        if '--verify-mpv' in sys.argv:
            options['ao'] = 'null'
        try:
            for key, value in options.items():
                self.check(self.api.set_option_string(self.handle, key.encode(), value.encode()), key)
            self.check(self.api.initialize(self.handle), 'init')
            for i, (name, fmt) in enumerate(((b'time-pos', 5), (b'duration', 5),
                                             (b'eof-reached', 3), (b'frame-drop-count', 4)), 1):
                self.check(self.api.observe_property(self.handle, i, name, fmt), name)
        except Exception:
            self.shutdown()
            raise

    def check(self, code, name):
        if code < 0:
            raise RuntimeError(f'{name}: {self.api.error_string(code).decode()}')

    def get(self, name, default=''):
        if not self.handle:
            return default
        value = self.api.get_property_string(self.handle, name.encode())
        if not value:
            return default
        try:
            return C.string_at(value).decode(errors='replace')
        finally:
            self.api.free(value)

    def set(self, name, value):
        if self.handle:
            self.check(self.api.set_property_string(self.handle, name.encode(), str(value).encode()), name)

    def command(self, *args, sync=False):
        argv = (C.c_char_p * (len(args)+1))(*(str(a).encode() for a in args))
        if sync:
            return self.api.command(self.handle, argv)
        return self.api.command_async(self.handle, 0, argv)

    def transform(self, rotation, mirror, limit):
        if not self.handle:
            return
        if self.rotation != rotation:
            self.set('video-rotate', rotation % 360)
            # Changing video-rotate updates metadata immediately. With a paused
            # decoder the displayed frame (and crop screenshot) can still have
            # the previous orientation. Ask for the same timestamp again.
            if self.ready and self.state == Player.PausedState:
                self.rotating = True
                self.setPosition(self.ms)
        # vo=gpu rotates before the MAIN hook, including phone orientation tags.
        if (self.limit, self.mirror) != (limit, mirror):
            paths = ['preview'] if limit else []
            if mirror:
                paths.append('mirror')
            self.set('glsl-shaders', ';'.join((SHADERS / (p+'.glsl')).as_posix() for p in paths))
        self.rotation, self.mirror, self.limit = rotation, mirror, limit

    def snapshot(self, mode='video'):
        if not self.ready or self.rotating:
            return QImage()
        node = Node()
        argv = (C.c_char_p * 3)(b'screenshot-raw', mode.encode(), None)
        if self.api.command_ret(self.handle, argv, C.byref(node)) < 0:
            return QImage()
        try:
            return screenshot(node)
        finally:
            self.api.free_node_contents(C.byref(node))

    def request_thumbnail(self):
        if self.ready:
            argv = (C.c_char_p * 3)(b'screenshot-raw', b'video', None)
            self.api.command_async(self.handle, self.generation, argv)

    def source(self):
        return self.url

    def duration(self):
        return self.length

    def position(self):
        return self.ms

    def mediaStatus(self):
        return self.status

    def playbackState(self):
        return self.state

    def playbackRate(self):
        return self.speed

    def setPlaybackRate(self, rate):
        if rate == self.speed:
            return
        self.speed = rate
        self.set('speed', rate)

    def metaData(self):
        data = QMediaMetaData()
        data.insert(QMediaMetaData.Resolution, self.size)
        data.insert(QMediaMetaData.VideoFrameRate, self.fps)
        data.insert(QMediaMetaData.VideoCodec, self.codec)
        return data

    def setPosition(self, target):
        if not self.loaded:
            self.pending_seek = int(target)
            return
        if self.status == Player.EndOfMedia:
            self.status = Player.LoadedMedia
        self.command('seek', max(0, int(target))/1000., 'absolute+exact')

    def set_state(self, state):
        if self.state != state:
            self.state = state
            self.playbackStateChanged.emit(state)

    def play(self):
        if self.status == Player.EndOfMedia:
            self.setPosition(0)
        self.set('pause', 'no')
        self.set_state(Player.PlayingState)

    def pause(self):
        self.set('pause', 'yes')
        self.set_state(Player.PausedState)

    def stop(self):
        self.timer.stop()
        if self.handle and not self.url.isEmpty():
            self.surface.hide()
            self.command('stop', sync=True)
            self.set('pause', 'yes')
            while self.api.wait_event(self.handle, 0).contents.id:
                pass
        self.url = QUrl()
        self.status = Player.NoMedia
        self.reset()
        self.set_state(Player.StoppedState)

    def shutdown(self):
        self.timer.stop()
        if self.handle:
            handle, self.handle = self.handle, None
            self.api.terminate_destroy(handle)

    def setSource(self, url):
        self.stop()
        if url.isEmpty():
            return
        self.url = url
        self.status = Player.LoadingMedia
        self.mediaStatusChanged.emit(self.status)
        self.set_state(Player.PausedState)
        self.check(self.command('loadfile', url.toLocalFile()), 'loadfile')
        self.timer.start()

    def on_load(self):
        self.loaded = True
        self.length = round(float(self.get('duration', '0')) * 1000)
        self.durationChanged.emit(self.length)
        self.fps = float(self.get('container-fps', '0'))
        self.codec = self.get('video-format') or self.get('video-codec')
        # An unsupported default audio track can coexist with a playable AAC track.
        tracks = {}
        for i in range(int(self.get('track-list/count', '0'))):
            prefix = f'track-list/{i}/'
            if self.get(prefix+'type') == 'audio':
                tracks[self.get(prefix+'id')] = self.get(prefix+'codec')
        if tracks.get(self.get('aid')) in ('', 'none', 'unknown', 'apac', None):
            for aid, codec in tracks.items():
                if codec in ('aac', 'mp3', 'opus', 'flac', 'ac3', 'vorbis') or codec.startswith('pcm_'):
                    self.set('aid', aid)
                    break
        self.status = Player.LoadedMedia
        if self.pending_seek is not None:
            self.setPosition(self.pending_seek)
            self.pending_seek = None
        self.mediaStatusChanged.emit(self.status)

    def on_property(self, tag, prop):
        if not self.loaded or not prop.value:
            return
        if tag in (1, 2) and prop.format == 5:
            ms = max(0, round(C.c_double.from_address(prop.value).value * 1000))
            if tag == 1:
                self.ms = ms
                self.positionChanged.emit(ms)
            else:
                self.length = ms
                self.durationChanged.emit(ms)
        elif tag == 3 and prop.format == 3 and C.c_int.from_address(prop.value).value:
            self.status = Player.EndOfMedia
            self.set_state(Player.PausedState)
            self.mediaStatusChanged.emit(self.status)
        elif tag == 4 and prop.format == 4:
            drops = C.c_int64.from_address(prop.value).value
            if drops > self.drops:
                now = time.monotonic()
                if drops - self.drops >= 2 or now - self.last_drop < .5:
                    self.late_until = now + 1.
                self.last_drop = now
            self.drops = drops

    def poll(self):
        for _ in range(64):
            if not self.handle or not self.timer.isActive():
                break
            event = self.api.wait_event(self.handle, 0).contents
            if not event.id:
                break
            if event.id == 5 and event.tag == self.generation and event.error >= 0:
                self.thumbnailReady.emit(screenshot(Node.from_address(event.data), True))
            elif event.id == 8:  # FILE_LOADED
                self.on_load()
            elif event.id == 21 and self.loaded:  # PLAYBACK_RESTART after first frame / seek
                if not self.ready:
                    self.size = QSize(int(self.get('dwidth', '0')), int(self.get('dheight', '0')))
                    self.base_rotation = (int(self.get('video-params/rotate', '0')) - self.rotation) % 360
                    self.ready = True
                if self.rotating:
                    expected = (self.base_rotation + self.rotation) % 360
                    if int(self.get('video-params/rotate', '0')) == expected:
                        self.rotating = False
                self.frameReady.emit()
            elif event.id == 22:
                self.on_property(event.tag, Property.from_address(event.data))
            elif event.id == 7 and C.c_int.from_address(event.data).value == 4:
                error = C.c_int.from_address(event.data + 4).value
                self.status = Player.InvalidMedia
                self.set_state(Player.StoppedState)
                self.errorOccurred.emit(Player.ResourceError, self.api.error_string(error).decode())
