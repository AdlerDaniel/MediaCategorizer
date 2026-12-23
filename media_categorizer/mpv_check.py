"""Exercise the real Windows player in an isolated profile, with a null audio sink."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
import traceback

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtMultimedia import QMediaPlayer
from .settings import save_settings
from .playback_check import file_hash
from .mpv_player import AVAILABLE


class SurfaceMonitor(QObject):
    """Catch transient native resizes, even when the final geometry looks correct."""
    def __init__(self, preview):
        super().__init__(preview)
        self.preview = preview
        self.resizes = 0
        self.overflow = False
        for widget in (preview.clip, preview.native_player.surface):
            widget.installEventFilter(self)

    def eventFilter(self, widget, event):
        if event.type() == QEvent.Resize:
            self.resizes += 1
            if event.size().isEmpty() or not widget.parentWidget().rect().contains(widget.geometry()):
                self.overflow = True
        return False


def run(app, window_class, source, report):
    source, report = Path(source).resolve(), Path(report).resolve()
    result = {'ok': False, 'errors': []}
    def record(**values):
        result.update(values)
        report.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
    def error(*args):
        result['errors'].append(''.join(traceback.format_exception(*args)))
        record(ok=False)
        app.exit(1)
    sys.excepthook = error
    if not AVAILABLE:
        record(error='libmpv unavailable')
        return 1
    before = file_hash(source)
    with tempfile.TemporaryDirectory() as temp:
        second = Path(temp) / ('Копия' + source.suffix)
        shutil.copyfile(source, second)
        save_settings(dict(smooth_video_preview=True, window_maximized=False, loop_video=False))
        window = window_class()
        window.move(-8000, -8000)
        window.resize(1350, 900)
        window.showNormal()
        window.loop_btn.setChecked(False)
        window.files, window.current_index = [source, second], 0
        record(stage='opening', initial_volume=window.volume_slider.value())
        start = time.perf_counter()
        window.show_current_file()
        player = window._active_player()
        player.errorOccurred.connect(lambda _, message: record(error=message))
        timer = QTimer(window)
        timer.setInterval(40)

        def finish():
            timer.stop()
            window.stop_all_video()
            second.rename(second.with_name('released' + source.suffix))
            record(unchanged=file_hash(source) == before, released=True,
                   proxies=len(window.preview_cache.tasks))
            record(ok=bool(not result['errors'] and result.get('unchanged') and not result['proxies']
                           and result.get('clock_delta_ms', 0) > 0 and result.get('initial_volume') == 100
                           and result.get('switched_volume') == 175 and result.get('editor_seek')
                           and result.get('editor_ready') and result.get('completed')
                           and result.get('max_volume') == 200 and result.get('second_playing')
                           and result.get('rotation_ok') and result.get('crop_ok')
                           and result.get('shader_off') and result.get('replay') and not result.get('timeout')
                           and result.get('timeline_resizes') == 0 and result.get('bounded_preview')))
            window.close()
            window.thread_pool.waitForDone()
            app.exit(0 if result['ok'] else 1)

        def check():
            if result["stage"] == "done":
                return
            if time.perf_counter() - start > 24:
                record(timeout=True)
                if window.active_editor:
                    timer.stop()
                    window.active_editor.stop_assets()
                    window.active_editor.done(0)
                else:
                    finish()
                return
            stage = result['stage']
            if stage == 'opening' and player.ready:
                record(stage='playing', first_ms=round((time.perf_counter()-start)*1000),
                       vo=player.get('current-vo'), hw=player.get('hwdec-current'),
                       size=player.size.toTuple(), rotation=player.base_rotation,
                       canvas=window.video_canvas.size().toTuple(), fps=player.fps,
                       audio=player.get('audio-codec-name'), duration=player.duration(),
                       shaders=player.get('glsl-shaders'))
                window.set_video_volume(200)
                record(max_volume=float(player.get('volume')))
                window.set_video_volume(175)
            elif stage == 'playing' and player.position() > 350:
                pos = float(player.get('time-pos'))
                time.sleep(.22)  # Deliberately stall Qt; native playback must continue.
                delta = round(1000*(float(player.get('time-pos'))-pos))
                record(stage='waiting', clock_delta_ms=delta)
            elif stage == 'waiting' and player.mediaStatus() == QMediaPlayer.EndOfMedia:
                standby = window.video_slots[1-window.active_video_slot]['player']
                passes = json.loads(player.get('vo-passes', '{}')).get('fresh', [])
                record(stage='switching', completed=True, drops=player.drops,
                       decoder_drops=player.get('decoder-frame-drop-count'),
                       rendered=player.get('estimated-frame-number'), passes=[p['desc'] for p in passes],
                       standby_ready=standby.ready, standby_mute=standby.get('mute'),
                       standby_ms=standby.position())
                player.play()
                return
            elif stage == 'switching':
                if not 0 < player.position() < player.duration() // 2:
                    return
                record(stage='handoff', replay=True)
                window.current_index = 1
                t = time.perf_counter()
                window.show_current_file()
                record(switch_ms=round((time.perf_counter()-t)*1000))
            elif stage == 'handoff':
                active = window._active_player()
                if not active.ready or active.position() < 150:
                    return
                active.pause()
                active.setPlaybackRate(3.)
                window.smooth_preview_action.setChecked(False)
                record(stage='original', shader_off=not active.get('glsl-shaders'),
                       switched_volume=float(active.get('volume')),
                       second_playing=active.get('mute') == 'no', speed=active.get('speed'))
            elif stage == 'original':
                window.smooth_preview_action.setChecked(True)
                record(stage='editor')
                def edit():
                    window.edit_video()
                    finish()
                QTimer.singleShot(0, window, edit)
            elif stage == 'editor':
                editor = window.active_editor
                if editor and editor.player.ready and not editor.warming_preview:
                    record(stage='seek', editor_ready=editor.player.surface.isVisible(),
                           editor_size=editor.player.surface.size().toTuple(),
                           editor_hw=editor.player.get('hwdec-current'))
                    editor.request_preview_seek(800)
                    editor.preview_seeker.finish()
            elif stage == 'seek':
                editor = window.active_editor
                if abs(editor.player.position()-800) < 85 and editor.preview_seeker.in_flight is None:
                    monitor = SurfaceMonitor(editor.video)
                    editor.surface_monitor = monitor
                    for i in range(10):
                        editor.range_changed(i / 100, editor.info['duration'])
                    editor.range_changed(0, editor.info['duration'])
                    editor.split_fragment()
                    editor.splits.clear()
                    editor.refresh_cuts()
                    record(stage='transform', editor_seek=True, timeline_resizes=monitor.resizes)
                    editor.set_view_zoom(8)
                    editor.set_view_zoom(1)
                    editor.mirror.setChecked(True)
                    editor.rotation.setCurrentIndex(1)
                    editor.crop_ratio.setCurrentIndex(3)
                    editor.update_controls()
            elif stage == 'transform':
                editor = window.active_editor
                if editor.player.rotating or editor.player.get('video-rotate') != '90':
                    return
                if (int(editor.player.get('video-params/rotate','0'))-editor.player.base_rotation)%360 != 90:
                    return
                frame = editor.player.snapshot()
                clip = editor.video.clip.size()
                record(rotated_frame=frame.size().toTuple(), editor_shaders=editor.player.get('glsl-shaders'),
                       info_size=(editor.info['width'],editor.info['height']),mirror=editor.mirror.isChecked(),
                       original_angle=editor.player.base_rotation, angle=editor.player.get('video-params/rotate'))
                record(bounded_preview=(not editor.surface_monitor.overflow
                       and editor.player.get('fullscreen') == 'no'
                       and editor.player.surface.geometry() == editor.video.clip.rect()
                       and editor.video.viewport().rect().contains(editor.video.clip.geometry())))
                record(stage='done', crop_ok=abs(clip.width()-clip.height()) < 4 and clip.width() > 5,
                       rotation_ok=(not frame.isNull() and
                                    (frame.width() > frame.height()) == (editor.info['height'] > editor.info['width'])
                                    and 'mirror.glsl' in editor.player.get('glsl-shaders')))
                editor.rotation.setCurrentIndex(0)
                editor.crop_ratio.setCurrentIndex(0)
                editor.mirror.setChecked(False)
                editor.reject()

        timer.timeout.connect(check)
        timer.start()
        return app.exec()
