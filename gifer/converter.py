"""Bounded-memory, cancellable GIF conversion with atomic output publication."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".mpg", ".mpeg", ".wmv", ".mts", ".m2ts", ".3gp", ".ogv", ".ts", ".flv", ".vob", ".mxf"}


class ConversionError(Exception):
    pass


class Cancelled(ConversionError):
    pass


def _remove_temporary(path: Path):
    # Windows can briefly retain a share lock just after FFmpeg exits.
    for attempt in range(12):
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError as error:
            if getattr(error, "winerror", None) not in (32, 33) or attempt == 11:
                raise
            time.sleep(0.08)


@dataclass(frozen=True)
class Options:
    trim: bool = False
    fps: int = 15
    width: int = 640  # Maximum width; never upscale.
    quality: str = "balanced"
    loop: bool = True


def resource_root() -> Path:
    return Path(__file__).resolve().parent


def find_ffmpeg() -> str:
    from media_categorizer.video_export import tool
    try:
        return tool("ffmpeg")
    except OSError:
        pass
    for candidate in (resource_root() / "bin" / "ffmpeg.exe", resource_root() / "bin" / "ffmpeg"):
        if candidate.is_file():
            return str(candidate)
    executable = shutil.which("ffmpeg")
    if executable:
        return executable
    raise ConversionError("Не найден FFmpeg. Восстановите папку приложения из архива.")


def _publish(temporary: Path, source: Path) -> Path:
    """Never overwrite a pre-existing GIF, including one created concurrently."""
    index = 0
    while True:
        suffix = "" if index == 0 else f" ({index})"
        output = source.with_name(f"{source.stem}{suffix}.gif")
        try:
            if os.name == "nt":
                os.rename(temporary, output)  # Windows rename refuses existing targets.
            else:
                os.link(temporary, output)
                temporary.unlink()
            return output
        except FileExistsError:
            index += 1


class Converter:
    def __init__(self, ffmpeg: str | None = None):
        self.ffmpeg = ffmpeg or find_ffmpeg()
        self.cancelled = threading.Event()
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None

    def cancel(self):
        self.cancelled.set()
        with self._lock:
            process = self._process
            if process is not None and process.poll() is None:
                try:
                    process.terminate()
                except OSError:
                    pass

    def _check(self):
        if self.cancelled.is_set():
            raise Cancelled("Остановлено")

    def _run(self, arguments: list[str], duration: float, progress: Callable[[float], None]):
        self._check()
        command = [self.ffmpeg, "-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-stats_period", "0.2", "-progress", "pipe:1", *arguments]
        from media_categorizer.native_engine import run_encoder
        try:
            run_encoder(command, self.cancelled, lambda us: progress(
                min(.99, max(0., us / 1_000_000 / duration))) if duration > 0 else None)
        except OSError as exc:
            raise ConversionError(str(exc)) from exc
        self._check()
        progress(1.0)

    def _duration(self, source: Path) -> float:
        """FFmpeg can inspect duration without shipping a second 100 MB executable."""
        self._check()
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        with self._lock:
            self._check()
            process = subprocess.Popen([self.ffmpeg, "-hide_banner", "-nostdin", "-protocol_whitelist", "file,pipe", "-i", str(source)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=flags)
            self._process = process
        try:
            try:
                _, stderr = process.communicate(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise ConversionError("Не удалось прочитать видео за 20 секунд.")
            self._check()
            text = stderr.decode("utf-8", "replace")
            match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
            return sum(float(x) * factor for x, factor in zip(match.groups(), (3600, 60, 1))) if match else 0.0
        finally:
            with self._lock:
                self._process = None

    def convert(self, source: Path, options: Options, progress: Callable[[float, str], None] = lambda *_: None) -> Path:
        source = Path(source).resolve()
        if not source.is_file():
            raise ConversionError("Исходное видео не найдено.")
        if not 1 <= options.fps <= 60 or options.width < 0:
            raise ConversionError("Некорректные параметры GIF.")
        self._check()
        progress(0, "Читаю видео")
        duration = self._duration(source)
        if options.trim:
            duration = min(duration, 15) if duration else 15
        filters = f"fps={options.fps}"
        if options.width:
            filters += f",scale=w='min({options.width},iw)':h=-1:flags=lanczos"
        filters += ",setsar=1"
        colors = {"small": 128, "balanced": 256, "best": 256}.get(options.quality, 256)
        dither = {"small": "bayer:bayer_scale=5", "balanced": "bayer:bayer_scale=3", "best": "sierra2_4a"}.get(options.quality, "sierra2_4a")
        input_args = ["-threads", "4", "-protocol_whitelist", "file,pipe"]
        if options.trim:
            input_args += ["-t", "15"]
        input_args += ["-i", str(source)]
        common = ["-an", "-sn", "-dn", "-filter_threads", "2", "-filter_complex_threads", "2"]
        output_temp: Path | None = None
        try:
            # Two passes avoid buffering the whole video in a split/palettegen graph.
            with tempfile.TemporaryDirectory(prefix="gifer-palette-") as temp:
                palette = Path(temp) / "palette.png"
                self._run([*input_args, *common, "-vf", f"{filters},palettegen=max_colors={colors}:reserve_transparent=0:stats_mode=diff", "-frames:v", "1", "-update", "1", str(palette)], duration, lambda p: progress(p * 0.4, "Подбираю палитру"))
                self._check()
                handle, name = tempfile.mkstemp(prefix=".gifer-", suffix=".part.gif", dir=source.parent)
                os.close(handle)
                output_temp = Path(name)
                # Limit input BEFORE decoding/palette generation, then cap GIF output too.
                second_input = [*input_args, "-i", str(palette)]
                if options.trim:
                    second_input += ["-t", "15"]
                graph = f"[0:v:0]{filters}[v];[v][1:v]paletteuse=dither={dither}:diff_mode=rectangle[out]"
                self._run([*second_input, *common, "-filter_complex", graph, "-map", "[out]", "-loop", "0" if options.loop else "-1", str(output_temp)], duration, lambda p: progress(0.4 + p * 0.59, "Создаю GIF"))
                self._check()
                if output_temp.stat().st_size == 0:
                    raise ConversionError("Видео не содержит кадров для GIF.")
                result = _publish(output_temp, source)
                output_temp = None
                progress(1, "Готово")
                return result
        except PermissionError as error:
            raise ConversionError("Нет доступа для записи GIF рядом с видео. Проверьте права на исходную папку.") from error
        finally:
            if output_temp is not None:
                _remove_temporary(output_temp)
