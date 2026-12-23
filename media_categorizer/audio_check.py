"""Read-only audio regression check, explicitly invoked in an isolated profile."""
import array
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QAudioBufferOutput, QAudioFormat, QMediaPlayer


def run(app, window_class, source, report):
    source, report = Path(source).resolve(), Path(report).resolve()
    def digest():
        with source.open('rb') as stream:
            return hashlib.file_digest(stream, 'sha256').hexdigest()
    before = digest()
    window = window_class()
    window.showNormal()
    window.resize(1200, 800)
    window.loop_btn.setChecked(False)
    window.volume_slider.setValue(75)
    rows, buffers, errors = [], [], []
    def receive(player, buffer):
        if player is not window._active_player() or not buffer.isValid() or buffer.byteCount() == 0:
            return
        try:
            fmt = buffer.format().sampleFormat()
            code = {QAudioFormat.Float: 'f', QAudioFormat.Int16: 'h',
                    QAudioFormat.Int32: 'i', QAudioFormat.UInt8: 'B'}[fmt]
            values = array.array(code)
            values.frombytes(bytes(buffer.constData()))
            if sys.byteorder != 'little' and code != 'B':
                values.byteswap()
            peak = max(map(abs, values), default=0)
            buffers.append((buffer.byteCount(), peak))
        except Exception as exc:
            errors.append(str(exc))
    for slot in window.video_slots:
        output = QAudioBufferOutput(window)
        slot['player'].setAudioBufferOutput(output)
        output.audioBufferReceived.connect(lambda buffer, p=slot['player']: receive(p, buffer))

    def wait(predicate, timeout=6):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            app.processEvents()
            if predicate():
                return True
            time.sleep(.002)
        return False

    for mode, rate in (('fresh', 1.), ('fresh', 3.), ('preloaded', 3.), ('speed-change', 1.), ('seek', 3.)):
        window.stop_all_video()
        window.speed_combo.setCurrentIndex(window.speed_combo.findData(rate))
        window.current_file = None
        window.files, window.current_index = [source], 0
        buffers.clear()
        if mode == 'preloaded':
            window._preload_video(source, {source})
            index = window._find_video_slot(source)
            wait(lambda: 'ready_frame' in window.video_slots[index])
        window.show_current_file()
        player = window._active_player()
        started = time.monotonic()
        if mode == 'speed-change':
            wait(lambda: player.position() >= 500)
            buffers.clear()
            window.speed_combo.setCurrentIndex(window.speed_combo.findData(3.))
        elif mode == 'seek':
            wait(lambda: player.position() >= 300)
            buffers.clear()
            player.setPosition(4000)
        wait(lambda: len(buffers) >= 30)
        slot = window.video_slots[window.active_video_slot]
        rows.append(dict(mode=mode, rate=player.playbackRate(), track=player.activeAudioTrack(),
                         decoded_buffers=len(buffers), decoded_bytes=sum(b[0] for b in buffers),
                         nonzero_audio=any(b[1] > 0 for b in buffers), muted=slot['audio'].isMuted(),
                         audio_attached=player.audioOutput() is slot['audio'], volume=slot['audio'].volume(),
                         wall_s=round(time.monotonic()-started, 3)))

    # Editor has the same policy and must not reselect the unknown default.
    window.stop_all_video()
    from .video_editor import VideoEditor
    editor = VideoEditor(source, window)
    editor.showNormal()
    wait(lambda: not editor.warming_preview)
    app.processEvents()  # Deliver the queued warm-up pause before pressing play.
    output = QAudioBufferOutput(editor)
    editor.player.setAudioBufferOutput(output)
    editor_buffers = []
    output.audioBufferReceived.connect(lambda b: editor_buffers.append(b.byteCount()) if b.isValid() else None)
    editor.player.play()
    wait(lambda: len(editor_buffers) >= 20)
    rows.append(dict(mode='editor', track=editor.player.activeAudioTrack(), decoded_buffers=len(editor_buffers),
                     nonzero_audio=bool(sum(editor_buffers)), muted=editor.audio.isMuted(),
                     audio_attached=editor.player.audioOutput() is editor.audio, volume=editor.audio.volume()))
    editor.close()
    editor.deleteLater()

    with tempfile.TemporaryDirectory(prefix='sorter-folder-check-') as folder:
        folder = Path(folder)
        for i in range(3000):
            (folder/f'ignore-{i}.txt').touch()
        photo = QImage(2000, 1500, QImage.Format_RGB32)
        photo.fill(Qt.red)
        photo.save(str(folder/'a.jpg'))
        started = time.monotonic()
        window.load_folder(folder)
        returned = time.monotonic()-started
        loaded = wait(lambda: window.current_file == folder/'a.jpg' and not window.current_image.isNull())
        loading = dict(ok=loaded, entries=3001, ui_return_ms=round(returned*1000, 1),
                       first_photo_ms=round((time.monotonic()-started)*1000, 1))
    unchanged = before == digest()
    ok = bool(unchanged and not errors and loading['ok'] and
              all(row['decoded_buffers'] >= 20 and row['nonzero_audio'] and
                  not row['muted'] and row['audio_attached'] and row['volume'] > 0 for row in rows))
    result = dict(ok=ok, audio=rows, folder=loading, input_unchanged=unchanged, errors=errors)
    report.write_text(json.dumps(result, indent=2), encoding='utf-8')
    window.close()
    window.loading_pool.waitForDone()
    window.thread_pool.waitForDone()
    app.processEvents()
    return 0 if ok else 1
