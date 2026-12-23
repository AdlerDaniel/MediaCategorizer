"""Range timeline with asynchronously decoded thumbnails and audio waveform."""
import math
import os
from pathlib import Path
import subprocess
import threading
import time
from .video_audio import AudioWaveform
from .audio_widgets import WaveformWidget
from PySide6.QtCore import Qt, Signal, QThread, QRectF, QPointF
from PySide6.QtGui import QImage, QColor, QPainter, QPen, QPainterPath, QPolygonF
from PySide6.QtWidgets import QWidget, QApplication
from .ui import COLORS
from .video_export import tool, CREATE_FLAGS, signature, ExportCancelled

class TimelineAssets(QThread):
    decoded = Signal(object, QImage)

    def __init__(self, path, duration, audio, parent=None, offset=0., span=None, count=12, stream=None):
        super().__init__(parent)
        self.path, self.duration, self.audio = path, duration, audio
        self.images, self.waveform = [], QImage()
        self.offset,self.span,self.count = offset,span or duration,count
        self.process = None
        self.wave_job = AudioWaveform()
        self.stream = stream or {}
        self.stopped = False

    def stop(self):
        self.stopped = True
        self.requestInterruption()
        self.wave_job.cancel()
        if self.process and self.process.poll() is None:
            try:
                self.process.terminate()
            except OSError:
                pass

    @staticmethod
    def peak_image(peaks):
        if not peaks:
            return QImage()
        image = QImage(len(peaks), 64, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        painter.setPen(Qt.white)
        for x, peak in enumerate(peaks):
            radius = round(WaveformWidget.amplitude(peak) * 30)
            painter.drawLine(x, 31-radius, x, 32+radius)
        painter.end()
        return image

    def thumbnail_decoder(self):
        # Reduce full-resolution frame transfers for large phone videos. The
        # decoder sees sensor dimensions, before FFmpeg applies rotation.
        codec = self.stream.get('codec_name')
        w, h = self.stream.get('width', 0), self.stream.get('height', 0)
        if (codec not in ('h264', 'hevc') or not min(w,h) or max(w,h) < 1920
                or os.name != 'nt' or not (Path(os.environ.get('WINDIR',''))/'System32/nvcuvid.dll').is_file()):
            return []
        scale = max(320/max(w,h), 160/min(w,h))
        size = f'{2*round(w*scale/2)}x{2*round(h*scale/2)}'
        return ['-c:v', codec+'_cuvid', '-resize', size]

    def run(self):
        if self.stopped:
            return
        if self.audio:
            try:
                peaks, _ = self.wave_job.run(self.path, signature(self.path))
                self.waveform = self.peak_image(peaks)
                self.decoded.emit((), self.waveform)
            except (OSError, ValueError, ExportCancelled, subprocess.SubprocessError):
                pass
        if self.stopped:
            return
        decoder = self.thumbnail_decoder()
        if decoder:
            self.decode_frames(decoder)
        if not self.stopped and not self.images:
            self.decode_frames(['-threads', '4'])

    def decode_frames(self, decoder):
        # Small uncompressed frames in one pipe avoid writing dozens of files.
        try:
            executable = tool('ffmpeg')
        except OSError:
            return
        args = [executable, '-v', 'error', '-nostdin', *decoder,
                '-filter_threads', '1', '-ss', str(self.offset), '-i', str(self.path),
                '-t', str(self.span), '-an', '-vf',
                f'fps={self.count/max(.001,self.span)},scale=160:90:force_original_aspect_ratio=decrease',
                '-frames:v', str(self.count), '-c:v', 'bmp', '-f', 'image2pipe', 'pipe:1']
        try:
            self.process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=CREATE_FLAGS | getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0))
            timeout = threading.Timer(120, self.process.kill)
            timeout.start()
            try:
                stream = self.process.stdout
                last_sent = 0.
                while not self.stopped:
                    header = stream.read(6)
                    if len(header) != 6 or header[:2] != b'BM':
                        break
                    size = int.from_bytes(header[2:], 'little')
                    if not 54 <= size <= 160*90*4+4096:
                        break
                    frame = QImage.fromData(header + stream.read(size-6), 'BMP')
                    if frame.isNull():
                        break
                    self.images.append(frame)
                    if time.monotonic() - last_sent >= .12:
                        self.decoded.emit(tuple(self.images), self.waveform)
                        last_sent = time.monotonic()
            finally:
                timeout.cancel()
                if self.process.poll() is None:
                    self.process.kill()
                self.process.wait()
                self.process.stdout.close()
        except (OSError, ValueError):
            pass


class RangeTimeline(QWidget):
    rangeChanged = Signal(float, float)
    seekRequested = Signal(int)
    scrubStarted = Signal()
    scrubFinished = Signal()
    viewChanged = Signal()
    segmentSelected = Signal(int)

    def __init__(self, duration, parent=None):
        super().__init__(parent)
        self.duration = max(.001, duration)
        self.start, self.end, self.position = 0., self.duration, 0.
        self.images, self.waveform = [], QImage()
        self.mode = None
        self.zoom = 1.
        self.offset = 0.
        self.frame_rate = 30.
        self.cuts = ()
        self.splits = []
        self.selected = -1
        self.image_offset = 0.
        self.image_span = self.duration
        self.image_count = 0
        self.has_audio = True
        self.setFixedHeight(146)
        self.setMinimumWidth(320)
        self.setAccessibleName('Диапазон обрезки видео; точные границы доступны в полях начала и конца')
        self.setToolTip('Перетащите левую или правую границу. Щелчок по фрагменту — выделение. Колесо — прокрутка; Ctrl + колесо — масштаб.')

    def track_rect(self):
        return QRectF(12, 30, self.width()-24, self.height()-(34 if self.height()<130 else 56))

    def tile_height(self):
        return self.track_rect().height()-18-(25 if self.has_audio else 0)

    def tile_width(self, aspect):
        return max(16., self.tile_height()*aspect)

    def x(self, seconds):
        return 12+(self.width()-24)*(seconds-self.offset)/(self.duration/self.zoom)

    def seconds(self, x):
        value = max(0, min(self.duration, self.offset+(x-12)/max(1,self.width()-24)*self.duration/self.zoom))
        return min(self.duration, round(value*self.frame_rate)/self.frame_rate)

    def set_zoom(self, zoom, anchor=None):
        anchor = self.position if anchor is None else anchor
        fraction = (anchor-self.offset)/(self.duration/self.zoom)
        self.zoom = max(1., min(64., zoom))
        self.offset = max(0., min(self.duration-self.duration/self.zoom, anchor-fraction*self.duration/self.zoom))
        self.update()
        self.viewChanged.emit()

    def set_offset(self, fraction):
        self.offset = fraction*max(0, self.duration-self.duration/self.zoom)
        self.update()

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.angleDelta().x() or event.pixelDelta().y()*3
        if event.modifiers() & Qt.ControlModifier:
            self.set_zoom(self.zoom*1.5**(delta/120),self.seconds(event.position().x()))
        else:
            self.offset = max(0,min(self.duration-self.duration/self.zoom,self.offset-delta/120*self.duration/self.zoom*.12))
            self.viewChanged.emit()
            self.update()
        event.accept()

    def fragments(self):
        from .video_export import ExportOptions
        result=[]
        for a,b in ExportOptions(cuts=self.cuts).segments(self.start,self.end):
            points=[a]+sorted(p for p in self.splits if a<p<b)+[b]
            result.extend(zip(points,points[1:]))
        return result


    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.viewChanged.emit()

    def set_range(self, start, end):
        self.start, self.end = start, end
        self.update()

    def set_position(self, value):
        self.position = value/1000
        if not self.offset <= self.position <= self.offset+self.duration/self.zoom:
            self.offset = max(0, min(self.duration-self.duration/self.zoom, self.position-self.duration/self.zoom/2))
            self.viewChanged.emit()
        self.update()

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        x = event.position().x()
        if event.position().y() >= 30:
            seconds = self.seconds(x)
            self.selected = next((i for i,(a,b) in enumerate(self.fragments()) if a<=seconds<b),-1)
            self.segmentSelected.emit(self.selected)
            self.update()
        if abs(x-self.x(self.start)) <= 12:
            self.mode = 'start'
        elif abs(x-self.x(self.end)) <= 12:
            self.mode = 'end'
        else:
            self.mode = 'seek'
            self.scrubStarted.emit()
        self.mouseMoveEvent(event)

    def mouseMoveEvent(self, event):
        if not self.mode:
            return
        seconds = self.seconds(event.position().x())
        if self.mode == 'start':
            self.start = min(seconds, max(0,self.end-1/self.frame_rate))
        elif self.mode == 'end':
            self.end = max(seconds, min(self.duration,self.start+1/self.frame_rate))
        else:
            self.seekRequested.emit(round(seconds*1000))
            return
        self.rangeChanged.emit(self.start, self.end)
        self.update()

    def mouseReleaseEvent(self, event):
        self.mouseMoveEvent(event)
        was_seeking = self.mode == 'seek'
        self.mode = None
        if was_seeking:
            self.scrubFinished.emit()

    def paintEvent(self,event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        c = COLORS[QApplication.instance().property('theme') or 'dark']
        area = self.track_rect()
        painter.fillRect(self.rect(),QColor(c['bg']))
        painter.fillRect(area,QColor(c['canvas']))
        # Choose human-friendly intervals from visible duration and label width.
        target = self.duration/self.zoom/max(1,area.width()/95)
        power = 10**math.floor(math.log10(max(.001,target)))
        step = next(v*power for v in (1,2,5,10) if v*power >= target)
        value = math.ceil(self.offset/step)*step
        painter.setPen(QColor(c['muted']))
        while value <= self.offset+self.duration/self.zoom+.00001:
            x = self.x(value)
            painter.drawLine(QPointF(x,22),QPointF(x,29))
            label = f'{int(value//60):02}:{value%60:06.3f}'
            painter.drawText(QRectF(max(0,min(self.width()-86,x-43)),2,86,18),Qt.AlignCenter,label)
            for fraction in (.25,.5,.75):
                minor = self.x(value+step*fraction)
                if 12 <= minor <= self.width()-12:
                    painter.drawLine(QPointF(minor,26),QPointF(minor,29))
            value += step
        painter.save()
        painter.setClipRect(area)
        thumb_height = self.tile_height()
        top = area.top()+18
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        if self.images:
            # Fixed-size tiles; zoom requests denser samples for the visible interval.
            tile = self.tile_width(self.images[0].width()/max(1,self.images[0].height()))
            first = math.floor((self.x(self.image_offset)-12)/tile)*tile+12
            x = max(12,first)
            while x < area.right():
                t = self.offset+(min(x+tile/2,area.right()-.01)-12)/area.width()*self.duration/self.zoom
                index = int((min(t,self.duration)-self.image_offset)/self.image_span*(self.image_count or len(self.images)))
                if 0 <= index < len(self.images):
                    painter.drawImage(QRectF(x,top,tile,thumb_height),self.images[index])
                x += tile
        if self.has_audio and not self.waveform.isNull():
            # Only draw the visible slice, even at 64x zoom.
            waveform_rect = QRectF(area.left(), top+thumb_height+2, area.width(), 21)
            source = QRectF(self.offset/self.duration*self.waveform.width(), 0,
                            self.waveform.width()/self.zoom, self.waveform.height())
            if getattr(self, '_wave_key', None) != (self.waveform.cacheKey(), c['accent']):
                self._wave_tint = self.waveform.convertToFormat(QImage.Format_ARGB32_Premultiplied)
                tint = QPainter(self._wave_tint)
                tint.setCompositionMode(QPainter.CompositionMode_SourceIn)
                tint.fillRect(self._wave_tint.rect(), QColor(c['accent']))
                tint.end()
                self._wave_key = self.waveform.cacheKey(), c['accent']
            # Match the spacing of the viewer waveform at any zoom. Without
            # gaps, quiet clips can look like a second horizontal slider.
            if getattr(self, '_bar_rect', None) != waveform_rect:
                self._bar_rect = waveform_rect
                self._bars = QPainterPath()
                for x in range(int(waveform_rect.left()), int(waveform_rect.right()), 3):
                    self._bars.addRect(x, waveform_rect.top(), 2, waveform_rect.height())
            painter.save()
            painter.setClipPath(self._bars, Qt.IntersectClip)
            painter.drawImage(waveform_rect, self._wave_tint, source)
            painter.restore()
        left,right = self.x(self.start),self.x(self.end)
        for a,b in self.cuts:
            cut = QRectF(self.x(a),30,self.x(b)-self.x(a),area.height())
            painter.fillRect(cut,QColor(c['bg']))
        painter.fillRect(QRectF(12,30,max(0,left-12),area.height()),QColor(0,0,0,160))
        painter.fillRect(QRectF(right,30,max(0,self.width()-12-right),area.height()),QColor(0,0,0,160))
        for i,(a,b) in enumerate(self.fragments()):
            fragment = QRectF(self.x(a),30,self.x(b)-self.x(a),area.height())
            visible = fragment.intersected(area)
            if visible.isEmpty():
                continue
            active = i == self.selected
            tag = QRectF(visible.left(),30,visible.width(),18)
            painter.fillRect(tag, QColor(c['accent'] if active else c['selected']))
            painter.setPen(QColor(c['on_accent'] if active else c['text']))
            label = f'{i+1} · {b-a:.2f} с'
            inset = 11 if a == self.start else 5
            text_rect = tag.adjusted(inset,0,-10,0)
            if text_rect.width() < self.fontMetrics().horizontalAdvance(label):
                label = str(i+1)
            if text_rect.width() >= self.fontMetrics().horizontalAdvance(label):
                painter.drawText(text_rect,Qt.AlignLeft | Qt.AlignVCenter,label)
            painter.setPen(QPen(QColor(c['accent']), 3 if active else 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(fragment.adjusted(.5,.5,-.5,-.5))
        painter.restore()
        for x in (left,right):
            if 12 <= x <= self.width()-12:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(c['accent']))
                painter.drawRoundedRect(QRectF(x-7,29,14,area.height()+2),4,4)
                painter.setPen(QPen(QColor(c['bg']),2))
                painter.drawLine(QPointF(x-2,area.center().y()-7),QPointF(x-2,area.center().y()+7))
                painter.drawLine(QPointF(x+2,area.center().y()-7),QPointF(x+2,area.center().y()+7))
        x = self.x(self.position)
        if 12 <= x <= self.width()-12:
            painter.setPen(QPen(QColor(c['bg']),4))
            painter.drawLine(QPointF(x,27),QPointF(x,area.bottom()+3))
            painter.setPen(QPen(QColor(c['text']),2))
            painter.drawLine(QPointF(x,25),QPointF(x,area.bottom()+3))
            painter.setBrush(QColor(c['text']))
            painter.drawPolygon(QPolygonF([QPointF(x-5,20),QPointF(x+5,20),QPointF(x,27)]))
        if self.height() >= 130:
            painter.setPen(QColor(c['muted']))
            painter.drawText(12,self.height()-6,f'Начало {self.start:.3f} с')
            end_label = f'Конец {self.end:.3f} с'
            painter.drawText(self.width()-12-self.fontMetrics().horizontalAdvance(end_label),self.height()-6,end_label)
        painter.end()
