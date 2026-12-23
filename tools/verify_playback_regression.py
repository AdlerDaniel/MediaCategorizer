"""Read-only continuous-playback QA on a real file; compare native/raster output."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('path', type=Path)
    parser.add_argument('--output', default='build/playback-regression.json')
    args = parser.parse_args()
    os.environ['QT_QPA_PLATFORM'] = 'windows'
    from PySide6.QtCore import QTimer, QUrl, Qt
    from PySide6.QtWidgets import QApplication, QGraphicsView, QGraphicsScene
    from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput, QVideoSink
    from PySide6.QtMultimediaWidgets import QGraphicsVideoItem, QVideoWidget
    app = QApplication([])
    before = hashlib.sha256(args.path.read_bytes()).hexdigest()
    results = []
    for mode in ('raster', 'native-direct', 'native-relay'):
        if mode == 'raster':
            view = QGraphicsView()
            scene = QGraphicsScene(view)
            item = QGraphicsVideoItem()
            scene.addItem(item)
            view.setScene(scene)
            item.setSize(__import__('PySide6.QtCore', fromlist=['QSizeF']).QSizeF(2160, 3840))
            view.resize(700, 850)
            view.fitInView(scene.sceneRect(), Qt.KeepAspectRatio)
            sink = item.videoSink()
        else:
            view = QVideoWidget()
            view.resize(700, 850)
            sink = view.videoSink()
        view.show()
        app.processEvents()
        player = QMediaPlayer()
        audio = QAudioOutput()
        audio.setMuted(True)
        player.setAudioOutput(audio)
        raw = QVideoSink()
        if mode == 'native-relay':
            raw.videoFrameChanged.connect(sink.setVideoFrame)
            player.setVideoSink(raw)
        else:
            player.setVideoSink(sink)
        frames, beats = [], []
        sink.videoFrameChanged.connect(lambda f: frames.append((time.perf_counter(), f.startTime(), f.size().width(), f.size().height())) if f.isValid() else None)
        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(lambda: beats.append(time.perf_counter()))
        timer.start()
        started = time.perf_counter()
        cpu = time.process_time()
        player.setSource(QUrl.fromLocalFile(str(args.path)))
        player.play()
        end = started + 20
        while time.perf_counter() < end:
            app.processEvents()
            if player.mediaStatus() == QMediaPlayer.EndOfMedia:
                break
            time.sleep(.001)
        elapsed, used = time.perf_counter() - started, time.process_time() - cpu
        gaps = [(b-a)*1000 for a,b in zip(beats, beats[1:])]
        frame_gaps = [(b[0]-a[0])*1000 for a,b in zip(frames, frames[1:])]
        results.append(dict(mode=mode, wall_s=round(elapsed,3), cpu_s=round(used,3), frames=len(frames),
                            unique_frames=len({f[1] for f in frames}),
                            max_ui_gap_ms=round(max(gaps,default=0),1),
                            max_frame_gap_ms=round(max(frame_gaps,default=0),1),
                            frame_size=frames[-1][2:] if frames else None,
                            completed=player.mediaStatus()==QMediaPlayer.EndOfMedia))
        timer.stop()
        player.stop()
        player.setSource(QUrl())
        player.setVideoSink(None)
        view.close()
        app.processEvents()
    assert hashlib.sha256(args.path.read_bytes()).hexdigest() == before
    (ROOT / args.output).write_text(json.dumps(results, indent=2), encoding='utf-8')
    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    main()
