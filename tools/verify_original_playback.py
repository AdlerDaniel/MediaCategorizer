"""Verify the complete viewer on an unchanged user-provided file, in isolation."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('path', type=Path)
    args = parser.parse_args()
    os.environ['QT_QPA_PLATFORM'] = 'windows'
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from PySide6.QtMultimedia import QMediaPlayer
    from media_categorizer.settings import save_settings
    from media_categorizer_v4_5 import MediaCategorizer
    app = QApplication([])
    original = hashlib.sha256(args.path.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory() as folder:
        os.environ['APPDATA'] = folder
        os.environ['LOCALAPPDATA'] = folder
        # Simulate settings left by 6.9.0, including an enabled legacy proxy.
        save_settings(dict(smooth_video_preview=True, window_maximized=False, loop_video=False, muted=True))
        window = MediaCategorizer()
        window.showNormal()
        window.resize(1400, 900)
        assert not window.smooth_preview_action.isChecked()
        window.files, window.current_index = [args.path], 0
        samples, beats = [], []
        window.video_canvas.videoSink().videoFrameChanged.connect(
            lambda f: samples.append((time.perf_counter(), f.startTime(), f.size().width(), f.size().height())) if f.isValid() else None)
        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(lambda: beats.append(time.perf_counter()))
        timer.start()
        start, cpu = time.perf_counter(), time.process_time()
        window.show_current_file()
        player = window._active_player()
        deadline = start + 20
        while time.perf_counter() < deadline:
            app.processEvents()
            assert player.source().toLocalFile().replace('\\', '/') == str(args.path).replace('\\', '/')
            assert not window.preview_cache.tasks
            if player.mediaStatus() == QMediaPlayer.EndOfMedia:
                break
            time.sleep(.001)
        assert player.mediaStatus() == QMediaPlayer.EndOfMedia
        report = dict(wall_s=round(time.perf_counter()-start,3), cpu_s=round(time.process_time()-cpu,3),
                      frames=len(samples), unique_frames=len({s[1] for s in samples}),
                      sizes=sorted({(s[2],s[3]) for s in samples}), proxy_tasks=0)
        # Exclude decoder initialization from steady-state UI/renderer measurements.
        settled = [t for t in beats if samples and t > samples[0][0]+1]
        report['steady_max_ui_gap_ms'] = round(max(((b-a)*1000 for a,b in zip(settled,settled[1:])),default=0),1)
        for angle in (90, 180, 270, 0):
            window.rotate_current_view(90)
            app.processEvents()
            assert window.video_canvas.manual_rotation == angle
            frame = window.video_canvas.videoSink().videoFrame()
            assert frame.rotation().value == angle, (frame.rotation(), angle)
        report['rotation_four_turns'] = True
        report['original_unchanged'] = hashlib.sha256(args.path.read_bytes()).hexdigest() == original
        assert report['original_unchanged']
        timer.stop()
        window.close()
        window.thread_pool.waitForDone()
        app.processEvents()
        (ROOT/'build/original-playback-verified.json').write_text(json.dumps(report, indent=2),encoding='utf-8')
        print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
