"""Theme-aware audio waveform and compact circular processing indicator."""
import math
from PySide6.QtCore import Qt, QRectF, QSize, Signal, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QPainterPath, QPixmap
from PySide6.QtWidgets import QApplication, QWidget
from .ui import COLORS, ui_scale


class WaveformWidget(QWidget):
    seekRequested = Signal(float)
    scrubStarted = Signal()
    scrubFinished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.peaks = ()
        self.duration = 0.
        self.position = 0.
        self.message = ''
        self.total_bins = 0
        self.visible_bins = 0.
        self._wave_path = QPainterPath()
        self._wave_dirty = True
        self._wave_images = None
        self._wave_image_key = None
        self.reveal_timer = QTimer(self)
        self.reveal_timer.setInterval(16)
        self.reveal_timer.timeout.connect(self._reveal)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName('Аудиограмма видео — нажмите для перемотки')
        self.refresh_theme()

    def sizeHint(self):
        return QSize(400, round(62 * ui_scale()))

    def refresh_theme(self):
        self.setFixedHeight(round(62 * ui_scale()))
        self.update()

    def set_loading(self):
        self._wave_dirty = True
        self.reveal_timer.stop()
        self.peaks, self.duration, self.position = (), 0., 0.
        self.total_bins, self.visible_bins = 0, 0.
        self.message = ''
        self.setToolTip('Громкость звука по времени · нажмите для перемотки')
        self.update()

    def set_partial(self, peaks, duration, total_bins):
        self._wave_dirty = True
        self.peaks = tuple(peaks)
        self.duration = max(0., float(duration))
        self.total_bins = max(len(self.peaks), int(total_bins))
        self.message = ''
        self.reveal_timer.start()
        self.update()

    def _reveal(self):
        self.visible_bins = min(len(self.peaks), self.visible_bins + max(1., self.total_bins * .045))
        if self.visible_bins >= len(self.peaks):
            self.reveal_timer.stop()
        self.update()

    def set_data(self, peaks, duration, animate=False):
        self._wave_dirty = True
        self.peaks = tuple(peaks)
        self.total_bins = len(self.peaks)
        self.duration = max(0., float(duration))
        self.message = '' if peaks else 'В видео нет звуковой дорожки'
        if animate and peaks:
            self.reveal_timer.start()
        else:
            self.reveal_timer.stop()
            self.visible_bins = float(len(self.peaks))
        self.setToolTip('Громкость звука по времени · нажмите или перетащите для перемотки' if peaks else self.message)
        self.update()

    @staticmethod
    def amplitude(peak):
        # Fixed decibel scale: quiet audio stays visible without changing an
        # already decoded prefix when a louder section arrives later.
        if peak <= 0 or not math.isfinite(peak):
            return 0.
        return max(0., min(1., (20 * math.log10(peak) + 72) / 72))

    def set_error(self, error):
        self._wave_dirty = True
        self.reveal_timer.stop()
        self.peaks = ()
        self.message = 'Не удалось построить аудиограмму'
        self.setToolTip(error)
        self.update()

    def set_position(self, seconds):
        self.position = max(0., float(seconds))
        self.update()

    def waveform_rect(self):
        return QRectF(self.rect()).adjusted(9, 6, -9, -6)

    def resizeEvent(self, event):
        self._wave_dirty = True
        super().resizeEvent(event)

    def _cached_wave_path(self, rect):
        if self._wave_dirty:
            path = QPainterPath()
            bars = max(1, int(rect.width() / 3))
            for i in range(bars):
                left = i * self.total_bins // bars
                if left >= len(self.peaks):
                    break
                right = min(len(self.peaks), max(left + 1, (i + 1) * self.total_bins // bars))
                height = max(.65, self.amplitude(max(self.peaks[left:right] or (0.,))) * rect.height() / 2)
                x = rect.left() + (i + .5) * rect.width() / bars
                path.moveTo(x, rect.center().y() - height)
                path.lineTo(x, rect.center().y() + height)
            self._wave_path = path
            self._wave_dirty = False
        return self._wave_path

    def _cached_wave_images(self, rect, accent):
        dpr = self.devicePixelRatioF()
        key = (self.width(), self.height(), dpr, accent)
        if self._wave_dirty or self._wave_images is None or self._wave_image_key != key:
            path = self._cached_wave_path(rect)
            images = []
            for alpha in (125, 230):
                image = QPixmap(max(1, round(self.width()*dpr)), max(1, round(self.height()*dpr)))
                image.setDevicePixelRatio(dpr)
                image.fill(Qt.transparent)
                painter = QPainter(image)
                painter.setRenderHint(QPainter.Antialiasing)
                color = QColor(accent)
                color.setAlpha(alpha)
                painter.setPen(QPen(color, 1.6, Qt.SolidLine, Qt.RoundCap))
                painter.drawPath(path)
                painter.end()
                images.append(image)
            self._wave_images, self._wave_image_key = images, key
        return self._wave_images

    def _seek(self, x):
        rect = self.waveform_rect()
        if self.duration > 0 and rect.width() > 0:
            ratio = max(0., min(1., (x - rect.left()) / rect.width()))
            self.set_position(self.duration * ratio)
            self.seekRequested.emit(self.position)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.scrubStarted.emit()
            self._seek(event.position().x())
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self._seek(event.position().x())
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._seek(event.position().x())
            self.scrubFinished.emit()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Left, Qt.Key_Right):
            self._seek(self.waveform_rect().left() + self.waveform_rect().width() *
                       max(0., min(1., (self.position + (-1 if event.key() == Qt.Key_Left else 1)) / max(.001, self.duration))))
            event.accept()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        c = COLORS[QApplication.instance().property('theme') or 'dark']
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c['panel']))
        p.drawRoundedRect(QRectF(self.rect()), 8, 8)
        rect = self.waveform_rect()
        center = rect.center().y()
        if not self.message:
            p.setPen(QColor(c['border']))
            p.drawLine(rect.left(), center, rect.right(), center)
        if self.peaks:
            p.save()
            p.setClipRect(QRectF(rect.left(), rect.top(),
                                rect.width() * self.visible_bins / max(1, self.total_bins), rect.height()))
            unplayed, played = self._cached_wave_images(rect, c['accent'])
            p.drawPixmap(0, 0, unplayed)
            p.setClipRect(QRectF(rect.left(), rect.top(),
                                rect.width() * min(1., self.position / max(.001, self.duration)), rect.height()), Qt.IntersectClip)
            p.drawPixmap(0, 0, played)
            p.restore()
        if self.message:
            p.setPen(QColor(c['muted']))
            p.drawText(self.rect().adjusted(6,0,-6,0), Qt.AlignCenter | Qt.TextWordWrap, self.message)
        if self.duration > 0 and not self.message:
            x = rect.left() + min(1., self.position / self.duration) * rect.width()
            p.setPen(QPen(QColor(c['text']), 1.5))
            p.drawLine(x, rect.top(), x, rect.bottom())
        if self.hasFocus():
            p.setPen(QPen(QColor(c['accent']), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)
        p.end()


class RenderProgress(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.value, self.angle = 0, 0
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._tick)
        self.setAccessibleName('Удаление звука — прогресс обработки')
        self.refresh_theme()

    def refresh_theme(self):
        self.setFixedSize(round(42 * ui_scale()), round(42 * ui_scale()))
        self.update()

    def _tick(self):
        self.angle = (self.angle + 12) % 360
        self.update()

    def showEvent(self, event):
        self.timer.start()
        super().showEvent(event)

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def set_value(self, value):
        self.value = max(0, min(100, int(value)))
        self.setToolTip(f'Удаление звука: {self.value}%')
        self.update()

    def paintEvent(self, event):
        c = COLORS[QApplication.instance().property('theme') or 'dark']
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        p.setPen(QPen(QColor(c['border']), 3))
        p.drawEllipse(rect)
        p.setPen(QPen(QColor(c['accent']), 3, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(rect, (90 - self.angle if not self.value else 90) * 16,
                  -max(60, round(self.value * 3.6)) * 16)
        p.setPen(QColor(c['text']))
        p.drawText(self.rect(), Qt.AlignCenter, str(self.value) + '%')
        p.end()
