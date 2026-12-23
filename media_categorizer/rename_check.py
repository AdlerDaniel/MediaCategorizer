"""Explicit isolated QA: MOV rename must leave the next video playing."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtMultimedia import QMediaPlayer
from .file_operations import rename_after_release
from .video_export import tool, CREATE_FLAGS


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def run(app, window_class, source, report):
    source, report = Path(source).resolve(), Path(report).resolve()
    before = digest(source)
    outcome = {'ok': False}
    with tempfile.TemporaryDirectory(prefix='sorter-rename-check-') as folder:
        folder = Path(folder)
        os.environ['MEDIACATEGORIZER_HOME'] = str(folder / 'profile')
        mov, next_video = folder / 'first.MOV', folder / 'next.mp4'
        subprocess.run([tool('ffmpeg'), '-v', 'error', '-nostdin', '-y', '-i', str(source),
                        '-map', '0:v:0', '-c', 'copy', str(mov)], check=True, creationflags=CREATE_FLAGS)
        next_video.write_bytes(source.read_bytes())
        original, inode = digest(mov), mov.stat().st_ino
        entered, release = threading.Event(), threading.Event()
        timings, frames, beats = {}, [], []

        def held_rename(old, new):
            entered.set()
            if not release.wait(10):
                raise TimeoutError('QA gate timed out')
            started = time.perf_counter()
            rename_after_release(old, new)
            timings['rename_ms'] = (time.perf_counter() - started)*1000

        window = window_class()
        window.categories = [dict(name='FAST', shortcut='1', action='rename', destination='')]
        window.build_category_buttons()
        window.showNormal()
        window.resize(1400, 900)
        window.files, window.current_index = [mov, next_video], 0
        window.video_canvas.videoSink().videoFrameChanged.connect(
            lambda frame: frames.append(window.current_file) if frame.isValid() else None)
        window.show_current_file()
        phase, started, released_at = 0, time.perf_counter(), None
        timer = QTimer()
        timer.setInterval(10)

        def finish(error=None):
            timer.stop()
            if error:
                outcome['error'] = str(error)
            release.set()
            app.quit()

        def poll():
            nonlocal phase, released_at
            beats.append(time.perf_counter())
            try:
                if time.perf_counter()-started > 15:
                    raise TimeoutError(f'Playback QA timed out in phase {phase}')
                if phase == 0 and frames.count(mov) >= 2:
                    window.process_categories(['FAST'])
                    phase = 1
                elif phase == 1 and entered.is_set() and frames.count(next_video) >= 8:
                    assert window.active_file_operation is not None
                    assert window.current_file == next_video
                    assert window._active_player().playbackState() == QMediaPlayer.PlayingState
                    outcome['frames_while_rename_pending'] = frames.count(next_video)
                    release.set()
                    released_at = time.perf_counter()
                    phase = 2
                elif phase == 2 and window.active_file_operation is None and time.perf_counter()-released_at > .3:
                    target = mov.with_name('FAST_first.mp4')
                    assert target.exists() and not mov.exists()
                    assert digest(target) == original and target.stat().st_ino == inode
                    assert window.current_file == next_video
                    assert window._active_player().playbackState() == QMediaPlayer.PlayingState
                    assert Path(window._active_player().source().toLocalFile()) == next_video
                    assert frames.count(next_video) > outcome['frames_while_rename_pending']
                    assert not (folder / 'profile/data/format-originals').exists()
                    outcome.update(ok=True, **timings, file_identity_preserved=True,
                        video_bytes_unchanged=True, next_video_continued=True,
                        max_ui_gap_ms=round(max(b-a for a,b in zip(beats,beats[1:]))*1000,1))
                    finish()
            except Exception as exc:
                finish(exc)

        timer.timeout.connect(poll)
        with patch.object(sys.modules[window_class.__module__], 'rename_after_release', held_rename):
            timer.start()
            app.exec()
            release.set()
            window.thread_pool.waitForDone()
            app.processEvents()
        window.close()
        app.processEvents()
        outcome['input_unchanged'] = digest(source) == before
    report.write_text(json.dumps(outcome, indent=2), encoding='utf-8')
    return 0 if outcome['ok'] and outcome['input_unchanged'] else 1
