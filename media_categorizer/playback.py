"""Bounded, frame-aware seeking shared by the viewer and video editor."""
import time
from PySide6.QtCore import QObject, QTimer
from PySide6.QtMultimedia import QMediaFormat, QMediaMetaData


def select_playable_audio(player):
    """Skip unknown default tracks (e.g. iPhone APAC) when AAC is available.

    Qt exposes these tracks even when its FFmpeg backend has no decoder. Keep
    a recognized active track, and never guess an index when no codec is known.
    Querying all supported formats here also discovers Windows encoders and
    can block the UI for seconds; the loaded tracks already carry codec IDs.
    """
    tracks = player.audioTracks()
    playable = []
    for index, track in enumerate(tracks):
        codec = track.value(QMediaMetaData.AudioCodec)
        if codec is not None and codec != QMediaFormat.AudioCodec.Unspecified:
            playable.append(index)
    if playable and player.activeAudioTrack() not in playable:
        player.setActiveAudioTrack(playable[0])


class PreviewSeeker(QObject):
    """Keep only the latest mouse target, rather than queueing decoder work.

    A decoder may not deliver a frame (end of file, damaged media, source
    change), so a bounded watchdog also allows the next target through.
    """
    def __init__(self, player, parent=None):
        super().__init__(parent)
        self.player = player
        self.pending = None
        self.in_flight = None
        self.sent_at = 0.
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._dispatch)

    def cancel(self):
        self.timer.stop()
        self.pending = self.in_flight = None
        self.sent_at = 0.

    def request(self, position):
        player = self.player()
        if player is None:
            self.cancel()
            return
        self.pending = max(0, min(int(player.duration()), int(position)))
        self._dispatch()

    def _dispatch(self, force=False):
        if self.pending is None:
            return
        player = self.player()
        if player is None:
            self.cancel()
            return
        elapsed = (time.monotonic() - self.sent_at) * 1000
        delay = (250 if self.in_flight is not None else 40) - elapsed
        if not force and delay > 0:
            self.timer.start(max(1, round(delay)))
            return
        self.timer.stop()
        target, self.pending = self.pending, None
        self.in_flight = target
        self.sent_at = time.monotonic()
        player.setPosition(target)

    def frame_ready(self, frame):
        if self.in_flight is None or not frame.isValid():
            return
        start, end = frame.startTime() / 1000, frame.endTime() / 1000
        # A VFR frame can span the requested position. Ignore delayed frames
        # from the old position, and let the watchdog handle missing timestamps.
        if start >= 0 and start - 80 <= self.in_flight <= max(start + 80, end):
            self.seek_completed()

    def seek_completed(self):
        self.in_flight = None
        if self.pending is not None:
            self._dispatch()

    def finish(self):
        # Mouse release must always commit the final target immediately.
        self._dispatch(force=True)
