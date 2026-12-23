"""Playback-only gain above the Qt audio output's unity limit."""
from PySide6.QtCore import QObject, QTimer, Qt, Slot
from PySide6.QtMultimedia import QAudioBuffer, QAudioBufferOutput, QAudioFormat, QAudioSink, QMediaPlayer


def prepare_audio_math():
    # Keep the first NumPy import off the playback thread.
    import numpy


class Tempo:
    """Keep pitch when the player delivers unscaled PCM at a different speed."""

    def __init__(self, sample_rate, speed):
        import numpy as np
        self.speed = speed
        self.hop = 2 * round(sample_rate / 200)  # 10 ms, even at half speed
        self.step = round(self.hop * speed)
        self.fade = np.linspace(0, 1, self.hop, dtype='f', endpoint=False)[:, None]
        self.data = np.empty((0, 2), dtype='f')
        self.tail = None
        self.offset = 0

    def process(self, samples):
        if self.speed == 1:
            return samples
        import numpy as np
        # Overlap-add at the best matching waveform within +/- 5 ms. Advance
        # the nominal input position independently to avoid cumulative drift.
        self.data = np.concatenate((self.data, samples))
        out = []
        h = self.hop
        while len(self.data) >= self.offset + 2*h + h//2:
            pos = self.offset
            if self.tail is None:
                out.append(self.data[:h])
            else:
                left = max(0, pos - h//2)
                region = self.data[left:pos + h + h//2]
                mono = region.mean(1)
                corr = np.correlate(mono, self.tail.mean(1), mode='valid')
                power = np.concatenate(([0.], np.cumsum(mono*mono, dtype='d')))
                score = corr / np.sqrt(power[h:] - power[:-h] + 1e-10)
                pos = left + int(score.argmax())
                out.append(self.tail + self.fade * (self.data[pos:pos+h] - self.tail))
            self.tail = self.data[pos+h:pos+2*h]
            self.offset += self.step
        trim = max(0, self.offset - h//2)
        self.data = self.data[trim:]
        self.offset -= trim
        return np.concatenate(out) if out else self.data[:0]


def amplify(samples, gain):
    import numpy as np
    return np.clip(samples * gain, -1., 1.)


class PlaybackBoost(QObject):
    """Use decoded audio from the same player, keeping Qt's clock and tracks."""

    def __init__(self, player, audio):
        super().__init__(player)
        self.player, self.audio = player, audio
        self.tap = self.sink = self.stream = self.tempo = None
        self.gain = 1.
        self.expected_us = None
        self.timeout = QTimer(self, singleShot=True)
        self.timeout.timeout.connect(self._fallback)
        player.playbackStateChanged.connect(self._state_changed)
        player.playbackRateChanged.connect(self.reset)
        player.sourceChanged.connect(self.reset)
        audio.deviceChanged.connect(self.reset)

    def set_gain(self, gain):
        self.gain = gain
        if gain <= 1:
            self.reset()
        elif self.tap is None:
            fmt = QAudioFormat()
            fmt.setChannelCount(2)
            fmt.setSampleFormat(QAudioFormat.Float)
            fmt.setSampleRate(48000)
            self.tap = QAudioBufferOutput(fmt, self)
            self.tap.audioBufferReceived.connect(self._receive, Qt.QueuedConnection)
            self.player.setAudioBufferOutput(self.tap)
        if gain <= 1 or self.stream is not None:
            self._level()

    def _level(self):
        # Keep the regular output until a boosted buffer has actually been
        # accepted. A missing or unsupported sink must never silence the clip.
        level = 0. if self.stream is not None else min(1., self.gain)
        if abs(self.audio.volume() - level) > .0001:
            self.audio.setVolume(level)

    def _state_changed(self, state):
        if state != QMediaPlayer.PlayingState:
            self.reset()

    def _fallback(self):
        self.reset()
        self.timeout.stop()
        self._level()

    def reset(self):
        # Called from Qt's playbackStateChanged, including EOF. The FFmpeg
        # backend may still hold its renderer lock here. Do not setVolume.
        if self.sink is None:
            return
        self.timeout.stop()
        self.sink.reset()
        self.sink.deleteLater()
        self.sink = self.stream = self.tempo = None
        self.expected_us = None
        if self.gain > 1:
            self.timeout.start(350)

    @Slot(QAudioBuffer)
    def _receive(self, buffer):
        if (self.gain <= 1 or self.audio.isMuted() or not buffer.isValid() or
                self.player.playbackState() != QMediaPlayer.PlayingState):
            return
        import numpy as np
        fmt = buffer.format()
        if fmt.sampleFormat() != QAudioFormat.Float or fmt.channelCount() != 2:
            return
        stamp = buffer.startTime()
        if stamp >= 0 and self.expected_us is not None and abs(stamp - self.expected_us) > 5000:
            self.reset()
        self.expected_us = stamp + buffer.duration() if stamp >= 0 else None
        if self.sink is None:
            self.sink = QAudioSink(self.audio.device(), fmt, self)
            self.sink.setBufferSize(fmt.bytesForDuration(100000))
            self.stream = self.sink.start()
            if self.stream is None:
                self._fallback()
                return
            self.tempo = Tempo(fmt.sampleRate(), self.player.playbackRate())
        raw = np.frombuffer(buffer.constData(), dtype='f').reshape(-1, 2)
        samples = self.tempo.process(raw)
        if not len(samples):
            return
        pcm = amplify(samples, self.gain).tobytes()
        written = self.stream.write(pcm)
        if written < 0:
            self._fallback()
            return
        if written:
            self._level()
            self.timeout.start(350)
