"""Explicit, isolated playback verification for source and packaged app QA."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time

from PySide6.QtCore import QTimer
from PySide6.QtMultimedia import QMediaPlayer
from .settings import save_settings


def file_hash(source):
    with source.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def run(app, window_class, source, report):
    if os.environ.get('MEDIACATEGORIZER_VERIFY_PERFORMANCE') == '1':
        return run_performance(app, window_class, source, report)
    source, report = Path(source).resolve(), Path(report).resolve()
    before = file_hash(source)
    with tempfile.TemporaryDirectory(prefix='sorter-playback-check-') as folder:
        os.environ['APPDATA'] = folder
        os.environ['LOCALAPPDATA'] = folder
        os.environ['MEDIACATEGORIZER_HOME'] = folder
        save_settings(dict(smooth_video_preview=True, window_maximized=False, loop_video=False, muted=True))
        window = window_class()
        window.volume_slider.setValue(0)
        frames, beats = [], []
        window.showNormal()
        window.resize(1400, 900)
        window.files, window.current_index = [source], 0
        window.video_canvas.videoSink().videoFrameChanged.connect(
            lambda f: frames.append((time.perf_counter(), f.startTime(), f.size().width(), f.size().height()))
            if f.isValid() else None)
        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(lambda: beats.append(time.perf_counter()))
        started, cpu = time.perf_counter(), time.process_time()
        finished = False
        outcome = {'ok': False}

        def finish(timeout=False):
            nonlocal finished
            if finished:
                return
            finished = True
            timer.stop()
            player = window._active_player()
            complete = bool(player and player.mediaStatus() == QMediaPlayer.EndOfMedia)
            source_selected = bool(player and Path(player.source().toLocalFile()).resolve() == source)
            steady = [t for t in beats if frames and t > frames[0][0] + 1]
            sizes = sorted({(f[2], f[3]) for f in frames})
            unchanged = file_hash(source) == before
            ok = (not timeout and complete and source_selected and bool(frames) and unchanged and
                  window.smooth_preview_action.isChecked() and not window.preview_cache.tasks and
                  all(max(w,h) <= 1280 and min(w,h) <= 720 for w,h in sizes))
            outcome.update(ok=ok, completed=complete, original_selected=source_selected,
                           first_frame_ms=round((frames[0][0]-started)*1000,1) if frames else None,
                           original_unchanged=unchanged, frame_sizes=sizes,
                           frames=len(frames), unique_frames=len({f[1] for f in frames}),
                           wall_s=round(time.perf_counter()-started, 3),
                           cpu_s=round(time.process_time()-cpu, 3),
                           steady_max_ui_gap_ms=round(max(((b-a)*1000 for a,b in zip(steady,steady[1:])),default=0),1),
                           background_proxy_tasks=len(window.preview_cache.tasks))
            report.write_text(json.dumps(outcome, indent=2), encoding='utf-8')
            window.close()
            window.thread_pool.waitForDone()
            app.quit()

        def open_video():
            window.show_current_file()
            player = window._active_player()
            player.mediaStatusChanged.connect(lambda status: finish() if status == QMediaPlayer.EndOfMedia else None)
            QTimer.singleShot(30000, window, lambda: finish(True))

        timer.start()
        QTimer.singleShot(0, window, open_video)
        app.exec()
        if not finished:
            finish(True)
        return 0 if outcome['ok'] else 1


def run_performance(app, window_class, source, report):
    """Exercise cold open, paused 720p preload, repeat open and waveform together."""
    import shutil
    source, report = Path(source).resolve(), Path(report).resolve()
    before = file_hash(source)
    with tempfile.TemporaryDirectory(prefix='sorter-performance-') as folder:
        folder = Path(folder)
        os.environ['MEDIACATEGORIZER_HOME'] = str(folder)
        rate = float(os.environ.get('MEDIACATEGORIZER_VERIFY_RATE', '3'))
        save_settings(dict(window_maximized=False, loop_video=False, smooth_video_preview=True))
        second = folder/'next.mp4'
        shutil.copy2(source, second)
        window = window_class()
        window.showNormal()
        window.resize(1400, 900)
        window.raise_()
        window.activateWindow()
        app.processEvents()
        startup_volume = window.volume_slider.value()
        volume = int(os.environ.get('MEDIACATEGORIZER_VERIFY_VOLUME', '0'))
        window.volume_slider.setValue(volume)
        window.speed_combo.setCurrentIndex(window.speed_combo.findData(rate))
        frames = []
        window.video_canvas.videoSink().videoFrameChanged.connect(
            lambda f: frames.append((time.perf_counter(), f.startTime())) if f.isValid() else None)
        results = []
        for path in (source, second, source):
            window.files = [path, second if path == source else source]
            window.current_index = 0
            slot_id = window._find_video_slot(path)
            ready = window.video_slots[slot_id].get('ready_frame') if slot_id is not None else None
            frames.clear()
            start = time.perf_counter()
            window.show_current_file()
            immediate = bool(frames and ready is not None and
                             window.video_canvas.videoSink().videoFrame() == ready)
            player = window._active_player()
            boost = window.video_slots[window.active_video_slot]['boost']
            boosted_us = 0
            wave_first = wave_ready = None
            end = start + 20
            while time.perf_counter() < end:
                app.processEvents()
                if boost.sink is not None and boost.audio.volume() == 0:
                    boosted_us = max(boosted_us, boost.sink.processedUSecs())
                if wave_first is None and window.waveform.peaks:
                    wave_first = (time.perf_counter()-start)*1000
                if wave_ready is None and (window.waveform.peaks or window._silent_video == path) and not any(
                        key[0] == str(path) for key in window.waveform_tasks):
                    wave_ready = (time.perf_counter()-start)*1000
                if player.mediaStatus() == QMediaPlayer.EndOfMedia and wave_ready is not None:
                    break
                time.sleep(.001)
            gaps = [(b[0]-a[0])*1000 for a,b in zip(frames,frames[1:])]
            results.append(dict(first_frame_ms=round((frames[0][0]-start)*1000,1) if frames else None,
                ready_size=ready.size().toTuple() if ready is not None else None,
                immediate=immediate, first_pts_us=frames[0][1] if frames else None,
                waveform_first_ms=round(wave_first,1) if wave_first is not None else None,
                waveform_ready_ms=round(wave_ready,1) if wave_ready is not None else None,
                unique_frames=len({f[1] for f in frames}),
                max_frame_gap_ms=round(max(gaps,default=0),1),
                p95_frame_gap_ms=round(sorted(gaps)[int(len(gaps)*.95)],1) if gaps else 0,
                completed=player.mediaStatus()==QMediaPlayer.EndOfMedia,
                volume=window.volume_slider.value(), boosted_ms=round(boosted_us / 1000),
                audio_attached=player.audioOutput() is window.video_slots[window.active_video_slot]['audio'],
                audio_track=player.activeAudioTrack(), rate=player.playbackRate()))
            # Also check that background preparation stays muted and at zero.
            until = time.perf_counter()+.2
            while time.perf_counter()<until:
                app.processEvents();time.sleep(.002)
            next_index = window._find_video_slot(window.files[1])
            results[-1]['next_header_preloaded'] = bool(next_index is not None and
                window.video_slots[next_index]['player'].duration() > 0)
            standby = window.video_slots[next_index] if next_index is not None else {}
            results[-1]['next_ready'] = ('ready_frame' in standby and standby['audio'].isMuted()
                and standby['player'].playbackState() == QMediaPlayer.PausedState
                and standby['player'].position() == 0)
        unchanged = file_hash(source) == before
        prepared = all(row['next_ready'] for row in results[:-1])
        switched = all(row['immediate'] and max(row['ready_size']) <= 1280 and min(row['ready_size']) <= 720
                       for row in results[1:])
        volume_ok = startup_volume == 100 and all(row['volume'] == volume and
            (volume <= 100 or row['boosted_ms'] > 0) for row in results)
        ok = volume_ok and unchanged and prepared and switched and all(row['completed'] and row['unique_frames'] and
                               row['waveform_ready_ms'] is not None and row['audio_attached'] for row in results)
        report.write_text(json.dumps(dict(ok=ok, startup_volume=startup_volume, original_unchanged=unchanged, results=results),indent=2),encoding='utf-8')
        window.close()
        getattr(window, 'audio_pool', window.thread_pool).waitForDone()
        window.loading_pool.waitForDone()
        window.thread_pool.waitForDone()
        app.processEvents()
    return 0 if ok else 1
