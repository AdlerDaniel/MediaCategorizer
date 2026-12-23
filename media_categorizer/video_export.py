"""Cancellable FFmpeg export; original is replaced only after validation."""
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from fractions import Fraction
from .native_engine import montage, run_encoder

CREATE_FLAGS = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0


def tool(name):
    directory = Path(sys.executable).parent / 'ffmpeg' if getattr(sys, 'frozen', False) else Path(__file__).parent / 'assets/ffmpeg'
    path = directory / (name + '.exe')
    if not path.is_file():
        raise OSError('Не найден кодировщик ' + name + '. Установите полный пакет обновления программы.')
    return str(path)


def signature(path):
    stat = Path(path).stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def probe(path, runner=None):
    try:
        result = (runner or subprocess.run)([tool('ffprobe'), '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)],
                                           capture_output=True, timeout=30, creationflags=CREATE_FLAGS)
    except subprocess.TimeoutExpired as exc:
        raise OSError("Не удалось прочитать параметры видео за 30 секунд.") from exc
    if result.returncode:
        raise OSError(result.stderr.decode('utf-8', errors='replace')[-1500:])
    data = json.loads(result.stdout)
    videos = [s for s in data.get('streams', []) if s.get('codec_type') == 'video' and not s.get('disposition', {}).get('attached_pic')]
    if not videos:
        raise ValueError('В файле нет видеодорожки.')
    video = videos[0]
    duration = float(video.get('duration') or data.get('format', {}).get('duration') or 0)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError('Не удалось определить длительность видео.')
    rotation = float(video.get('tags', {}).get('rotate', 0))
    for side in video.get('side_data_list', []):
        rotation = float(side.get('rotation', rotation))
    width, height = int(video['width']), int(video['height'])
    sar = video.get('sample_aspect_ratio', '1:1')
    try:
        width *= float(Fraction(sar.replace(':', '/')))
    except (ValueError, ZeroDivisionError):
        pass
    if round(rotation) % 180:
        width, height = height, width
    # Some containers expose placeholder audio streams (ffprobe reports
    # codec_name="none"). Passing these into atrim makes FFmpeg fail before
    # it can start the export because there is no decoder for that stream.
    audio = [s for s in data['streams']
             if s.get('codec_type') == 'audio' and s.get('codec_name') not in (None, '', 'none')]
    return dict(duration=duration, width=width, height=height, stream=video, audio=audio,
                streams=data['streams'], container=data.get('format', {}))


def encoding(suffix):
    mux, codecs = montage('encoding', suffix=suffix)
    return mux, codecs


@dataclass(frozen=True)
class ExportOptions:
    resolution: str = '720'
    fps: int = 30
    quality: str = 'balanced'
    cuts: tuple = ()
    rotation: int = 0
    mirror: bool = False
    crop_ratio: str = ''
    normalize: bool = False
    crop_rect: tuple = ()

    def _geometry(self, info):
        return montage('geometry', self, source=[info['width'], info['height']])

    def geometry(self, info):
        crop, _ = self._geometry(info)
        return tuple(crop[:2])

    def segments(self, start, end):
        return [tuple(segment) for segment in montage('segments', self, range=[start, end])]

    def dimensions(self, info):
        _, output = self._geometry(info)
        return tuple(output)

    def crop_geometry(self, info):
        crop, _ = self._geometry(info)
        return tuple(crop)

    def validate(self):
        montage('validate', self)

    def estimate_bytes(self, info, duration):
        width, height = self.dimensions(info)
        try:
            fps = self.fps or float(Fraction(info['stream'].get('avg_frame_rate') or '30/1')) or 30
        except (ValueError, ZeroDivisionError):
            fps = 30
        bitrate = width*height*fps*{'high':.12, 'balanced':.08, 'compact':.045}[self.quality]
        return duration*(bitrate+192000*len(info['audio']))/8


class ExportCancelled(Exception):
    pass


class VideoExport:
    def __init__(self):
        self.cancelled = threading.Event()
        self.process = None

    def cancel(self):
        self.cancelled.set()
        process = self.process
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass

    def check_cancelled(self):
        if self.cancelled.is_set():
            raise ExportCancelled('Сохранение отменено. Исходное видео не изменено.')

    def encode(self, args, duration, progress, limit):
        run_encoder(args, self.cancelled,
                    lambda us: progress(min(limit, max(0, int(us * limit / (duration * 1000000))))))
        self.check_cancelled()

    def run(self, path, start, end, volume, expected, progress=lambda value: None, options=None):
        path = Path(path)
        options = options or ExportOptions()
        options.validate()
        if not all(math.isfinite(v) for v in (start, end, volume)) or start < 0 or end <= start or not 0 <= volume <= 2:
            raise ValueError('Проверьте начало, конец и громкость видео.')
        self.check_cancelled()
        if signature(path) != expected:
            raise ValueError('Исходное видео изменилось. Откройте редактор заново.')
        info = probe(path)
        if end > info['duration'] + .05 or end-start < 1/30:
            raise ValueError('Выберите отрезок не короче одного кадра в пределах видео.')
        plan = montage('export', options, source=[info['width'], info['height']],
                       range=[start, end], volume=volume, suffix=path.suffix.lower(),
                       video_stream=info['stream']['index'], audio_streams=[s['index'] for s in info['audio']])
        width, height = plan['size']
        duration, mux = plan['duration'], plan['mux']
        fd, name = tempfile.mkstemp(prefix='.mediacategorizer-video-', suffix='.part', dir=path.parent)
        os.close(fd)
        temporary = Path(name)
        try:
            args = [tool('ffmpeg'), '-hide_banner', '-nostdin', '-y', '-v', 'error', '-ss', f'{start:.6f}', '-i', str(path),
                    '-t', f'{duration:.6f}', '-filter_complex', plan['graph'], *plan['maps'], *plan['codecs'], '-pix_fmt', 'yuv420p',
                    '-metadata:s:v:0', 'rotate=0', '-fps_mode', 'cfr' if options.fps else 'vfr', '-progress', 'pipe:1', '-nostats']
            if mux in ('mp4', 'mov'):
                args += ['-movflags', '+faststart']
            args += ['-f', mux, str(temporary)]
            self.encode(args, duration, progress, 95)
            progress(96)
            result = probe(temporary)
            fps = float(Fraction(result['stream']['avg_frame_rate']))
            if (result['stream']['width'], result['stream']['height']) != (width, height) or (options.fps and abs(fps-options.fps) > .01):
                raise OSError('Проверка готового видео не пройдена: разрешение или частота кадров.')
            if abs(result['duration']-duration) > max(.25, duration*.01) or len(result['audio']) != len(info['audio']):
                raise OSError('Проверка длительности или звуковых дорожек не пройдена.')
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


class ReduceQuality(VideoExport):
    '''Resize only the primary video stream. Never replace on partial success.'''
    def _passthrough_hashes(self, path):
        # Validate even opaque Apple tracks for which ffprobe has no codec ID.
        self.check_cancelled()
        cmd = [tool('ffmpeg'), '-v', 'error', '-nostdin', '-i', str(path),
               '-map', '0', '-map', '-0:V:0', '-c', 'copy', '-f', 'streamhash',
               '-hash', 'sha256', 'pipe:1']
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              creationflags=CREATE_FLAGS) as process:
            self.process = process
            try:
                if self.cancelled.is_set():
                    process.terminate()
                hashes, error = process.communicate()
                self.check_cancelled()
                if process.returncode or not hashes:
                    raise OSError('Не удалось проверить сопутствующие дорожки. Исходник сохранён.')
                return hashes
            finally:
                self.process = None

    def run(self, path, expected, progress=lambda value: None):
        from .preview_720 import fit_720
        path = Path(path)
        self.check_cancelled()
        if signature(path) != expected:
            raise ValueError('Видео изменилось. Файл не заменён.')
        info = probe(path)
        w, h = fit_720(info['width'], info['height'])
        if max(info['width'], info['height']) <= 1280 and min(info['width'], info['height']) <= 720:
            progress(100)
            return dict(info, unchanged=True)

        stream = info['stream']
        idx = stream['index']
        mux, _ = encoding(path.suffix.lower())
        # MOV files can have an mp4 extension after categorization.
        if mux in ('mov', 'mp4'):
            mux = 'mov' if info['container'].get('tags', {}).get('major_brand', '').strip() == 'qt' else mux
        codec = {'webm':'libvpx-vp9', 'asf':'wmv2', 'mpeg':'mpeg2video'}.get(mux, 'libx264')
        ten_bit = '10' in stream.get('pix_fmt', '') or stream.get('color_transfer') in ('smpte2084', 'arib-std-b67')
        if codec == 'libx264' and (stream.get('codec_name') == 'hevc' or ten_bit):
            codec = 'libx265'
        args = [tool('ffmpeg'), '-hide_banner', '-nostdin', '-y', '-v', 'error', '-xerror',
                '-i', str(path), '-map', '0', '-map_metadata', '0', '-map_chapters', '0',
                '-c', 'copy', f'-c:{idx}', codec, f'-filter:{idx}', f'scale={w}:{h}:flags=lanczos,setsar=1',
                f'-fps_mode:{idx}', 'passthrough', f'-pix_fmt:{idx}', 'yuv420p10le' if ten_bit else 'yuv420p']
        if codec in ('libx264','libx265'):
            args += [f'-preset:{idx}', 'fast', f'-crf:{idx}', '19']
            if codec == 'libx265':
                args += ['-x265-params', 'log-level=error:pools=4']
                if mux in ('mp4','mov'):
                    args += [f'-tag:{idx}', 'hvc1']
        elif codec == 'libvpx-vp9':
            args += [f'-b:{idx}', '0', f'-crf:{idx}', '26', '-cpu-used', '4']
        else:
            args += [f'-q:{idx}', '3']
        apple_tracks = mux == 'mov' and any(s.get('codec_tag_string') in ('apac', 'mebx')
                                             for s in info['streams'])
        if mux in ('mp4','mov') and not apple_tracks:
            args += ['-movflags', '+faststart']
        fd, name = tempfile.mkstemp(prefix='.mediacategorizer-720-', suffix='.part', dir=path.parent)
        os.close(fd)
        temp = Path(name)
        try:
            self.check_cancelled()
            self.encode(args + ['-progress', 'pipe:1', '-nostats', '-f', mux, str(temp)],
                        info['duration'], progress, 95)
            self.check_cancelled()
            if apple_tracks:
                from .mov_tracks import preserve_apple_tracks
                preserve_apple_tracks(path, temp)
            result = probe(temp)
            def other_tracks(data):
                return [(s.get('codec_type'), s.get('codec_name'), s.get('channels'), s.get('sample_rate'),
                         s.get('codec_tag_string') if apple_tracks else None)
                        for s in data['streams'] if s['index'] != data['stream']['index']]
            if (result['width'], result['height']) != (w, h) or other_tracks(info) != other_tracks(result):
                raise OSError('Не удалось сохранить размеры или сопутствующие дорожки. Исходник сохранён.')
            if abs(result['duration'] - info['duration']) > .15:
                raise OSError('Изменилась длительность. Исходник сохранён.')
            for key in ('nb_frames', 'color_transfer', 'color_primaries'):
                before, after = stream.get(key), result['stream'].get(key)
                if before and after != before:
                    raise OSError('Изменились параметры видео. Исходник сохранён.')
            rates = [data.get('avg_frame_rate') for data in (stream, result['stream'])]
            if all(rate and rate != '0/0' for rate in rates) and abs(Fraction(rates[0]) - Fraction(rates[1])) > .1:
                raise OSError('Частота кадров изменилась. Исходник сохранён.')
            if apple_tracks:
                progress(96)
                if self._passthrough_hashes(path) != self._passthrough_hashes(temp):
                    raise OSError('Сопутствующие дорожки изменились. Исходник сохранён.')
            progress(99)
            with temp.open('r+b') as complete:
                os.fsync(complete.fileno())
            # Windows may retain a short-lived decoder/indexer lock. Recheck
            # identity on every retry and never delete the original first.
            for attempt in range(21):
                self.check_cancelled()
                if signature(path) != expected:
                    raise ValueError('Файл изменился во время обработки. Он не заменён.')
                try:
                    os.replace(temp, path)
                    break
                except PermissionError as exc:
                    if getattr(exc, 'winerror', None) not in (5, 32, 33) or attempt == 20:
                        raise
                    self.cancelled.wait(.1)
            progress(100)
            return result
        finally:
            temp.unlink(missing_ok=True)
