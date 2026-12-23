"""Native playback benchmark. Measures decoded frames, never positionChanged alone.

Run separately from unit tests (requires a Windows display). Original files are
generated in build/qa-playback and never changed by the application.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from media_categorizer.video_export import tool, CREATE_FLAGS


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--editor', action='store_true')
    parser.add_argument('--proxies', action='store_true', help='Explicitly opt into lower-quality cached viewing')
    parser.add_argument('--output', default='build/qa-playback/results.json')
    args = parser.parse_args()
    directory = ROOT / 'build/qa-playback'
    directory.mkdir(parents=True, exist_ok=True)
    os.environ['APPDATA'] = str(directory / 'config')
    os.environ.pop('QT_QPA_PLATFORM', None)
    os.environ['LOCALAPPDATA'] = str(directory / 'local')
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from media_categorizer_v4_5 import MediaCategorizer

    fixtures = [('h264-long-gop', '1280x720', 30, 'libx264'),
                ('h264-1440p60', '2560x1440', 60, 'libx264'),
                ('hevc-portrait', '720x1280', 30, 'libx265')]
    paths = []
    for name, size, rate, codec in fixtures:
        path = directory / (name + '.mp4')
        if not path.exists():
            subprocess.run([tool('ffmpeg'), '-v', 'error', '-nostdin', '-y',
                            '-f', 'lavfi', '-i', f'testsrc2=size={size}:rate={rate}:duration=8',
                            '-f', 'lavfi', '-i', 'sine=duration=8',
                            '-c:v', codec, '-preset', 'ultrafast', '-threads', '2',
                            '-g', str(rate * 8), '-c:a', 'aac', str(path)],
                           check=True, timeout=180, creationflags=CREATE_FLAGS)
        paths.append(path)

    app = QApplication([])
    from media_categorizer.settings import save_settings
    save_settings(dict(window_maximized=False, smooth_video_preview=args.proxies, video_preview_policy='manual-v1'))
    window = MediaCategorizer()
    window.resize(1300, 820)
    window.showNormal()
    app.processEvents()

    def wait(predicate, timeout=8):
        end = time.perf_counter() + timeout
        while time.perf_counter() < end:
            app.processEvents()
            if predicate():
                return True
            time.sleep(.001)
        return False

    results = []
    frames = []
    window.video_canvas.videoSink().videoFrameChanged.connect(
        lambda frame: frames.append((time.perf_counter(), frame.startTime() / 1000)) if frame.isValid() else None)
    beats = []
    heartbeat = QTimer()
    heartbeat.setInterval(10)
    heartbeat.timeout.connect(lambda: beats.append(time.perf_counter()))
    heartbeat.start()
    for path in paths:
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        window.stop_all_video()
        app.processEvents()
        frames.clear()
        beats.clear()
        start = time.perf_counter()
        window.files = paths
        window.current_index = paths.index(path)
        window.show_current_file()
        if not wait(lambda: bool(frames)):
            raise RuntimeError('No first frame: ' + path.name)
        first = (frames[0][0] - start) * 1000
        wait(lambda: window._active_player().position() > 1200)
        prepare_start = time.perf_counter()
        if args.proxies and not wait(lambda: window.preview_cache.path == path and window.preview_cache.token not in window.preview_cache.tasks, timeout=120):
            raise RuntimeError('Preview inspection not completed: ' + path.name)
        wait(lambda: not window.video_slots[window.active_video_slot].get('restore_preview') and not window.video_slots[window.active_video_slot].get('pause_preview_at') and window._active_player().mediaStatus().name in ('BufferedMedia', 'LoadedMedia'))
        preparation_ms = round((time.perf_counter() - prepare_start) * 1000, 1)
        player = window._active_player()
        player.pause()
        seeks = []
        for target in (5300, 2100, 6700, 900):
            frames.clear()
            start = time.perf_counter()
            player.setPosition(target)
            found = wait(lambda: any(abs(stamp - target) < 70 for _, stamp in frames))
            assert found, (path.name, target, "No decoded seek frame")
            seeks.append(round((time.perf_counter() - start) * 1000, 1))
        # Actual main-view slider gesture, including live preview before release.
        frames.clear()
        window.timeline.sliderPressed.emit()
        for value in (100, 250, 500, 750):
            window.timeline.setValue(value)
            window.timeline.sliderMoved.emit(value)
            start = time.perf_counter()
            wait(lambda: time.perf_counter() - start >= .08, timeout=1)
        live = any(stamp >= 1900 for _, stamp in frames)
        if args.proxies:
            assert live, "No live scrubbing: " + path.name
        window.timeline.sliderReleased.emit()
        wait(lambda: any(abs(stamp - 6000) < 70 for _, stamp in frames))
        gaps = [(b - a) * 1000 for a, b in zip(beats, beats[1:])]
        results.append(dict(file=path.name, first_frame_ms=round(first, 1),
                            seek_frame_ms=seeks, live_scrub_frames=live, preparation_ms=preparation_ms,
                            max_ui_gap_ms=round(max(gaps, default=0), 1),
                            unchanged=before == hashlib.sha256(path.read_bytes()).hexdigest()))
    heartbeat.stop()
    window.stop_all_video()
    window.grab().save(str(directory / "viewer.png"))
    app.processEvents()
    if args.editor:
        from media_categorizer.video_editor import VideoEditor
        from PySide6.QtWidgets import QMessageBox
        from unittest.mock import patch
        for path in paths[1:]:
            editor = VideoEditor(path, window)
            editor.show()
            seen = []
            editor.video.videoSink().videoFrameChanged.connect(
                lambda frame: seen.append((time.perf_counter(), frame.startTime() / 1000)) if frame.isValid() else None)
            assert wait(lambda: not editor.warming_preview and (not args.proxies or editor.preview_path is not None) and not editor.preview_restore, timeout=45)
            editor.begin_scrub()
            seen.clear()
            start = time.perf_counter()
            editor.request_preview_seek(5300)
            editor.end_scrub()
            assert wait(lambda: any(abs(stamp - 5300) < 70 for _, stamp in seen))
            results.append(dict(editor=path.name, seek_frame_ms=round((time.perf_counter()-start)*1000,1)))
            assert editor.path == path  # Viewing copy is never the editor's export source.
            assert not editor.audio.isMuted()
            editor.grab().save(str(directory/(path.stem+'-editor.png')))
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.Discard):
                editor.reject()
            editor.deleteLater()
            app.processEvents()
    output = ROOT / args.output
    output.write_text(json.dumps(results, indent=2), encoding='utf-8')
    print(output.read_text(encoding='utf-8'))
    window.close()
    app.processEvents()


if __name__ == '__main__':
    main()
