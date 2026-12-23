"""Bounded audio previews and lossless, validated removal of audio tracks."""
import math
import os
from pathlib import Path
import subprocess
import tempfile
import time

from PySide6.QtCore import QObject, QRunnable, Signal

from .video_export import CREATE_FLAGS, VideoExport, encoding, probe, signature, tool


class AudioWaveform(VideoExport):
    def _probe_process(self, args, *, capture_output, timeout, creationflags):
        self.check_cancelled()
        self.process = process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                  stdin=subprocess.DEVNULL, creationflags=creationflags)
        deadline = time.monotonic() + timeout
        try:
            while True:
                self.check_cancelled()
                try:
                    stdout, stderr = process.communicate(timeout=.1)
                    self.check_cancelled()
                    return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        raise
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate()
            self.process = None

    def run(self, path, expected, bins=2048, partial=None):
        path = Path(path)
        self.check_cancelled()
        if signature(path) != expected:
            raise ValueError('Видео изменилось во время загрузки аудиограммы.')
        info = probe(path, runner=self._probe_process)
        self.check_cancelled()
        if not info['audio']:
            return (), info['duration']
        track = next((s for s in info['audio'] if s.get('disposition', {}).get('default')), info['audio'][0])
        channels = max(1, int(track.get('channels', 1)))
        rate = max(8000, min(192000, int(track.get('sample_rate') or 48000)))
        samples_per_bin = max(1, math.ceil(info['duration'] * rate / bins))
        peaks = [0.] * bins
        completed = 0
        last_emitted, last_update = 0, 0.
        video_start = float(info['stream'].get('start_time') or 0)
        args = [tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', '-threads', '1', '-copyts', '-i', str(path),
                '-map', '0:' + str(track['index']), '-vn', '-af',
                f'asetpts=PTS-{video_start:.9f}/TB,aresample={rate}:async=1:first_pts=0,'
                f'atrim=duration={info["duration"]},asetnsamples=n={samples_per_bin}:p=0,'
                'astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=Peak_level,'
                'ametadata=mode=print:key=lavfi.astats.Overall.Peak_level:file=-:direct=1',
                '-ac', str(channels), '-threads', '1', '-filter_threads', '1', '-f', 'null', '-']
        try:
            with tempfile.TemporaryFile() as errors:
                self.process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=errors,
                                                stdin=subprocess.DEVNULL, creationflags=CREATE_FLAGS)
                if self.cancelled.is_set():
                    self.cancel()
                # Let FFmpeg calculate exact peaks across all channels. Moving
                # millions of PCM samples through Python competes for the GIL
                # with native-video callbacks, especially at 60 fps / 3x.
                for line in self.process.stdout:
                    self.check_cancelled()
                    if not line.startswith(b'lavfi.astats.Overall.Peak_level='):
                        continue
                    level = float(line.split(b'=', 1)[1])
                    peak = min(1., 10 ** (level / 20)) if math.isfinite(level) else 0.
                    bucket = min(bins - 1, completed)
                    peaks[bucket] = max(peaks[bucket], peak)
                    completed += 1
                    now = time.monotonic()
                    if partial and completed < bins and completed > last_emitted and now - last_update >= .04:
                        partial(tuple(peaks[:completed]), info['duration'], bins)
                        last_emitted, last_update = completed, now
                code = self.process.wait()
                self.check_cancelled()
                if code:
                    errors.seek(0)
                    raise OSError(errors.read(3000).decode('utf-8', errors='replace'))
            if signature(path) != expected:
                raise ValueError('Видео изменилось во время загрузки аудиограммы.')
            return tuple(peaks), info['duration']
        finally:
            if self.process is not None:
                if self.process.poll() is None:
                    self.process.kill()
                    self.process.wait()
                self.process.stdout.close()
                self.process = None


class RemoveAudio(VideoExport):
    def run(self, path, expected, progress=lambda value: None):
        path = Path(path)
        self.check_cancelled()
        if signature(path) != expected:
            raise ValueError('Исходное видео изменилось. Звук не удалён.')
        info = probe(path)
        self.check_cancelled()
        if not info['audio']:
            progress(100)
            return info
        mux, _ = encoding(path.suffix.lower())
        fd, name = tempfile.mkstemp(prefix='.mediacategorizer-muted-', suffix='.part', dir=path.parent)
        os.close(fd)
        temporary = Path(name)
        try:
            args = [tool('ffmpeg'), '-hide_banner', '-nostdin', '-y', '-v', 'error', '-i', str(path),
                    '-map', '0:V', '-c:v', 'copy', '-an', '-map_metadata', '0', '-map_chapters', '0',
                    '-progress', 'pipe:1', '-nostats']
            if mux in ('mp4', 'mov'):
                args += ['-movflags', '+faststart']
            args += ['-f', mux, str(temporary)]
            self.encode(args, info['duration'], progress, 94)
            progress(96)
            result = probe(temporary)
            before, after = info['stream'], result['stream']
            if result['audio'] or abs(result['duration'] - info['duration']) > max(.25, info['duration'] * .01):
                raise OSError('Проверка длительности или удаления звука не пройдена.')
            for key in ('codec_name', 'width', 'height', 'avg_frame_rate'):
                if before.get(key) != after.get(key):
                    raise OSError('Параметры видеоряда изменились. Исходное видео сохранено.')
            if (info['width'], info['height']) != (result['width'], result['height']):
                raise OSError('Ориентация видео изменилась. Исходное видео сохранено.')
            self.check_cancelled()
            if signature(path) != expected:
                raise ValueError('Исходное видео изменилось во время обработки. Оно не заменено.')
            with temporary.open('r+b') as complete:
                os.fsync(complete.fileno())
            self.check_cancelled()
            os.replace(temporary, path)
            progress(100)
            return result
        finally:
            temporary.unlink(missing_ok=True)


class AudioTaskSignals(QObject):
    waveform = Signal(object, object, str)
    partial = Signal(object, object, float, int)
    progress = Signal(int)
    finished = Signal(object, str)


class WaveformTask(QRunnable):
    def __init__(self, path, expected):
        super().__init__()
        self.path, self.expected = Path(path), expected
        self.job = AudioWaveform()
        self.signals = AudioTaskSignals()

    def run(self):
        try:
            result = self.job.run(self.path, self.expected, partial=lambda peaks, duration, bins:
                                  self.signals.partial.emit((str(self.path), self.expected), peaks, duration, bins))
            self.signals.waveform.emit((str(self.path), self.expected), result, '')
        except Exception as exc:
            self.signals.waveform.emit((str(self.path), self.expected), None, str(exc))


class RemoveAudioTask(QRunnable):
    def __init__(self, path, expected, job=None):
        super().__init__()
        self.path, self.expected = Path(path), expected
        self.job = job or RemoveAudio()
        self.signals = AudioTaskSignals()

    def run(self):
        try:
            result = self.job.run(self.path, self.expected, self.signals.progress.emit)
            self.signals.finished.emit(result, '')
        except Exception as exc:
            self.signals.finished.emit(None, str(exc))
