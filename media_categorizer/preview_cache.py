"""Disposable short-GOP viewing copies. Never used as export inputs."""
from collections import OrderedDict
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from fractions import Fraction

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from .constants import APP_FOLDER
from .video_export import CREATE_FLAGS, ExportCancelled, VideoExport, probe, signature, tool

LIMIT = 1024 * 1024 * 1024
FILE_LIMIT = LIMIT
_ready = OrderedDict()


def cache_directory():
    from .storage import cache_directory as portable_cache
    portable = portable_cache()
    if portable is not None:
        return portable
    base = Path(os.environ.get('LOCALAPPDATA', os.environ.get('APPDATA', str(Path.home()))))
    return base / APP_FOLDER / 'preview-cache-v1'


def cache_key(path, expected):
    return hashlib.sha256(json.dumps([str(Path(path).resolve()), expected]).encode()).hexdigest()


def cached_preview(path):
    """Reuse only a validated file matching both source and cache signatures."""
    try:
        key = cache_key(path, signature(path))
        if key in _ready:
            preview, expected, info = _ready[key]
            if signature(preview) == expected:
                _ready.move_to_end(key)
                return preview, info
            del _ready[key]
    except OSError:
        pass
    return None


def needs_preview(info):
    if info['stream'].get('color_transfer') in ('smpte2084', 'arib-std-b67'):
        return False  # Preserve HDR presentation; an SDR proxy needs tone mapping.
    try:
        rate = float(Fraction(info['stream'].get('avg_frame_rate') or '0/1'))
    except (ValueError, ZeroDivisionError):
        rate = 0
    return (info['width'] * info['height'] >= 2_000_000 or rate >= 50 or
            info['stream'].get('codec_name') in ('hevc', 'av1', 'vp9'))


def prune_cache(directory, keep):
    files = []
    for path in directory.glob('*.mp4'):
        try:
            stat = path.stat()
            files.append((stat.st_mtime_ns, stat.st_size, path))
        except OSError:
            pass
    size = sum(item[1] for item in files)
    for _, count, path in sorted(files):
        if size <= LIMIT:
            break
        if path == keep:
            continue
        try:
            path.unlink(missing_ok=True)
            size -= count
        except OSError:
            pass  # Another window may currently be reading a cached preview.


class PreviewJob(VideoExport):
    def _run_probe(self, command, **options):
        # Own the probe handle as well as the encoder: cancellation must release
        # the original even if the user renames it during metadata discovery.
        self.check_cancelled()
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   creationflags=options.get('creationflags', 0) |
                                   getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0))
        self.process = process
        try:
            if self.cancelled.is_set():
                self.cancel()
            try:
                output, errors = process.communicate(timeout=options.get('timeout', 30))
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise
            self.check_cancelled()
            return subprocess.CompletedProcess(command, process.returncode, output, errors)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            process.stdout.close()
            process.stderr.close()
            self.process = None

    def sparse_keyframes(self, path):
        """Inspect a short packet prefix without decoding all video frames."""
        self.check_cancelled()
        args = [tool('ffprobe'), '-v', 'error', '-select_streams', 'v:0',
                '-read_intervals', '%+4', '-show_packets',
                '-show_entries', 'packet=pts_time,flags', '-of', 'json', str(path)]
        self.process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        creationflags=CREATE_FLAGS |
                                        getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0))
        try:
            if self.cancelled.is_set():
                self.cancel()
            try:
                output, _ = self.process.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.communicate()
                return False
            self.check_cancelled()
            if self.process.returncode:
                return False
            packets = json.loads(output).get('packets', [])
            previous = None
            for packet in packets:
                if 'pts_time' not in packet:
                    continue
                stamp = float(packet['pts_time'])
                if previous is not None and stamp - previous >= .75:
                    return True
                if 'K' in packet.get('flags', ''):
                    previous = stamp
            return False
        finally:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()
            self.process.stdout.close()
            self.process = None

    def run(self, path, expected, directory=None, prepared=lambda: None):
        path = Path(path)
        self.check_cancelled()
        if signature(path) != expected:
            raise ValueError('Видео изменилось.')
        info = probe(path, runner=self._run_probe)
        self.check_cancelled()
        if info['stream'].get('color_transfer') in ('smpte2084', 'arib-std-b67'):
            return None, info
        directory = Path(directory) if directory else cache_directory()
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / (cache_key(path, expected) + '.mp4')

        def valid(candidate):
            result = probe(candidate, runner=self._run_probe)
            return (result['stream'].get('codec_name') == 'h264' and
                    result['stream'].get('avg_frame_rate') == '30/1' and
                    min(result['width'], result['height']) <= 720 and
                    max(result['width'], result['height']) <= 1280 and
                    abs(result['duration'] - info['duration']) <= .25 and
                    bool(result['audio']) == bool(info['audio']) and
                    abs((result['width'] / result['height']) / (info['width'] / info['height']) - 1) <= .01)

        if target.exists():
            try:
                if valid(target) and signature(path) == expected:
                    target.touch()
                    return target, info
            except (OSError, ValueError):
                pass
        if not needs_preview(info) and not self.sparse_keyframes(path):
            return None, info
        prepared()
        self.check_cancelled()
        fd, name = tempfile.mkstemp(prefix=target.stem + '-', suffix='.part', dir=directory)
        os.close(fd)
        temporary = Path(name)
        try:
            # FFmpeg applies display rotation/SAR before scaling. Bake these
            # into square pixels and omit source rotation metadata afterwards.
            scale = "scale=w='min(iw*sar,if(gte(iw*sar,ih),1280,720))':h='min(ih,if(gte(iw*sar,ih),720,1280))':force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1"
            scale = "fps=30," + scale
            args = [tool('ffmpeg'), '-v', 'error', '-nostdin', '-y', '-threads', '2',
                    '-i', str(path), '-map', '0:V:0']
            if info['audio']:
                track = next((s for s in info['audio'] if s.get('disposition', {}).get('default')), info['audio'][0])
                args += ['-map', '0:' + str(track['index'])]
            args += ['-map_metadata', '-1', '-vf', scale, '-filter_threads', '1',
                     '-c:v', 'libx264', '-threads', '2', '-preset', 'veryfast', '-crf', '22',
                     '-g', '15', '-keyint_min', '15', '-sc_threshold', '0', '-bf', '0',
                     '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '160k',
                     '-movflags', '+faststart', '-fs', str(FILE_LIMIT), '-f', 'mp4', str(temporary)]
            with tempfile.TemporaryFile() as errors:
                self.process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                stderr=errors, creationflags=CREATE_FLAGS |
                                                getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0))
                if self.cancelled.is_set():
                    self.cancel()
                code = self.process.wait()
                self.check_cancelled()
                if code:
                    raise OSError('Не удалось подготовить плавный просмотр.')
            if not valid(temporary):
                raise ValueError('Проверка копии для просмотра не пройдена.')
            self.check_cancelled()
            if signature(path) != expected:
                raise ValueError('Видео изменилось во время подготовки просмотра.')
            os.replace(temporary, target)
            prune_cache(directory, target)
            return target, info
        finally:
            if self.process and self.process.poll() is None:
                self.process.kill()
                self.process.wait()
            self.process = None
            temporary.unlink(missing_ok=True)

    def cancel(self):
        super().cancel()
        # Close FFmpeg's read handle before a rename/move/export starts.
        process = self.process
        if process is not None:
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


class PreviewSignals(QObject):
    preparing = Signal(int)
    finished = Signal(int, object, object, str)


class PreviewTask(QRunnable):
    def __init__(self, token, path, expected):
        super().__init__()
        self.token, self.path, self.expected = token, path, expected
        self.job, self.signals = PreviewJob(), PreviewSignals()

    def run(self):
        try:
            result, info = self.job.run(self.path, self.expected,
                                       prepared=lambda: self.signals.preparing.emit(self.token))
            self.signals.finished.emit(self.token, result, info, '')
        except Exception as exc:
            self.signals.finished.emit(self.token, None, None, str(exc))


class PreviewCache(QObject):
    ready = Signal(object, object, object)
    status = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.token = 0
        self.path = None
        self.tasks = {}

    def cancel(self):
        self.token += 1
        self.path = None
        for task in list(self.tasks.values()):
            task.job.cancel()

    def request(self, path):
        self.cancel()
        self.path = Path(path)
        try:
            expected = signature(path)
        except OSError:
            return
        task = PreviewTask(self.token, self.path, expected)
        self.tasks[self.token] = task
        task.signals.preparing.connect(self._preparing)
        task.signals.finished.connect(self._finished)
        QThreadPool.globalInstance().start(task, -1)

    def _preparing(self, token):
        if token == self.token:
            self.status.emit('Просмотр до 720p · подготовка быстрой перемотки…')

    def _finished(self, token, result, info, error):
        task = self.tasks.pop(token, None)
        if token != self.token or not task:
            return
        if error:
            self.status.emit('Кэш перемотки недоступен. Просмотр до 720p остаётся включён.')
            return
        try:
            if signature(task.path) != task.expected:
                return
        except OSError:
            return
        if result:
            try:
                _ready[cache_key(task.path, task.expected)] = result, signature(result), info
            except OSError:
                return
            while len(_ready) > 64:
                _ready.popitem(last=False)
            self.ready.emit(task.path, result, info)
        else:
            self.status.emit('')
