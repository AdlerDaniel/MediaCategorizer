"""Native QA: change preview mode without losing position, pause or volume."""
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
directory = ROOT / 'build/qa-playback'
os.environ['APPDATA'] = str(directory / 'controls-config')
os.environ['LOCALAPPDATA'] = str(directory / 'local')
os.environ['QT_QPA_PLATFORM'] = 'windows'
from PySide6.QtWidgets import QApplication
from PySide6.QtMultimedia import QMediaPlayer
from media_categorizer_v4_5 import MediaCategorizer

app = QApplication([])
from media_categorizer.settings import save_settings
save_settings(dict(window_maximized=False, smooth_video_preview=True, video_preview_policy='manual-v1', muted=False, video_volume=100))
window = MediaCategorizer()
window.showNormal()
window.resize(1300, 850)


def wait(predicate, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(.003)
    current = window._active_player()
    print('TIMEOUT', current.playbackState() if current else None, current.position() if current else None, flush=True)
    raise AssertionError('Native control timeout')


path = directory / 'h264-1440p60.mp4'
window.files, window.current_index = [path], 0
window.show_current_file()
slot = window.video_slots[window.active_video_slot]
wait(lambda: slot.get('preview_source') and not slot.get('restore_preview'))
player = window._active_player()
wait(lambda: player.position() >= 1400)
player.pause()
window.volume_slider.setValue(22)
window.set_sound_enabled(True)
position = player.position()
window.video_canvas.rotate_view(90)
for enabled in (False, True):
    window.smooth_preview_action.setChecked(enabled)
    wait(lambda: bool(slot.get('preview_source')) == enabled and not slot.get('restore_preview')
         and not slot.get('pause_preview_at') and player.playbackState() == QMediaPlayer.PausedState)
    assert abs(player.position() - position) <= 150, (position, player.position())
    assert not slot['audio'].isMuted()
    assert abs(slot['audio'].volume() - .22) <= .001
    assert window.video_canvas.manual_rotation == 90
    assert window.property_labels['dimensions'].text() == '2560 × 1440'
window.set_theme('cream_dark')
app.processEvents()
assert window.grab().save(str(directory / 'controls-cream-dark.png'))
window.close()
app.processEvents()
print('Native controls OK: original/cache switching, position, pause, volume, rotation, source metadata')
