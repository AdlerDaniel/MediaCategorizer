"""Scene-based video framing: GPU video output with the same centered crop as export."""
from math import log2

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QTransform, QColor
from PySide6.QtWidgets import QGraphicsView, QGraphicsScene, QApplication, QWidget
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from .ui import COLORS


class VideoPreview(QGraphicsView):
    def __init__(self, info, parent=None):
        super().__init__(parent)
        self.info = info
        self.options = None
        self.native_player = None
        self._layout_busy = False
        self._framing = None
        self._mpv_view = {}
        self.view_zoom = 1.
        self.scene = QGraphicsScene(self)
        self.setScene(self.scene)
        self.item = QGraphicsVideoItem()
        self.scene.addItem(self.item)
        self.item.nativeSizeChanged.connect(lambda _: self.update_geometry())
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMinimumSize(240, 110)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.refresh_theme()

    def videoSink(self):
        return self.item.videoSink()

    def refresh_theme(self):
        self.setBackgroundBrush(QColor(COLORS[QApplication.instance().property('theme') or 'dark']['canvas']))

    def set_options(self, options):
        self.options = options
        # The timeline also emits updates during a drag. A cut, a new bitrate
        # or an audio change must never reset the viewport or resize the HWND.
        framing = (options.rotation, options.mirror, options.crop_ratio, options.crop_rect)
        if framing != self._framing:
            self._framing = framing
            self.update_geometry()

    def set_zoom(self,value):
        self.view_zoom = max(1.,min(8.,value))
        self.update_geometry()

    def update_geometry(self):
        # fitInView temporarily restores 1:1 scale and moves both scrollbars.
        # Publish only the final transform, never those intermediate sizes.
        if self._layout_busy:
            return
        self._layout_busy = True
        try:
            self._fit_scene()
        finally:
            self._layout_busy = False
        self.place_surface()
        self.viewport().update()

    def _fit_scene(self):
        from PySide6.QtCore import QSizeF
        self.item.setAspectRatioMode(Qt.IgnoreAspectRatio)
        self.item.setSize(QSizeF(self.info['width'], self.info['height']))
        transform = QTransform()
        if self.options:
            # Scale before rotate in matrix composition = horizontal mirror in output space.
            transform.scale(-1 if self.options.mirror else 1, 1)
            transform.rotate(self.options.rotation)
        self.item.setTransform(transform)
        rect = self.item.sceneBoundingRect()
        if self.options and (self.options.crop_ratio or self.options.crop_rect):
            width,height,x,y = self.options.crop_geometry(self.info)
            rect = QRectF(rect.left()+x,rect.top()+y,width,height)
        self.setSceneRect(rect)
        self.fitInView(rect, Qt.KeepAspectRatio)
        self.scale(self.view_zoom,self.view_zoom)

    def attach(self, player, limit):
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.clip = QWidget(self.viewport())
        self.clip.setAttribute(Qt.WA_NativeWindow)
        self.clip.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.clip.setGeometry(self._visible_crop())
        player.attach(self.clip, limit)
        self.native_player = player
        self.place_surface()
        self.clip.show()

    def _visible_crop(self):
        crop = self.viewportTransform().mapRect(self.sceneRect()).toRect()
        return crop.intersected(self.viewport().rect())

    def place_surface(self):
        player = getattr(self, 'native_player', None)
        if not player or not self.options or self._layout_busy:
            return
        clip = self._visible_crop()
        full = self.viewportTransform().mapRect(self.item.sceneBoundingRect()).toRect()
        if clip.isEmpty() or full.isEmpty():
            return

        player.transform(self.options.rotation, self.options.mirror, player.limit)
        # Keep the native swapchain inside the visible crop, even at 800%.
        # mpv zoom is logarithmic relative to aspect-fit. Pan is measured in
        # fractions of the scaled frame, in display coordinates after rotation.
        zoom = max(1., full.width()/clip.width(), full.height()/clip.height())
        offset = QRectF(full).center() - QRectF(clip).center()
        view = {'video-zoom': log2(zoom), 'video-pan-x': offset.x()/full.width(),
                'video-pan-y': offset.y()/full.height()}
        for name, value in view.items():
            if self._mpv_view.get(name, 0.) != value:
                player.set(name, value)
                self._mpv_view[name] = value
        self.clip.setGeometry(clip)
        player.surface.setGeometry(self.clip.rect())

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        self.place_surface()

    def drawForeground(self, painter, rect):
        from PySide6.QtGui import QPainterPath
        visible = self.mapToScene(self.viewport().rect()).boundingRect()
        outside = QPainterPath()
        outside.addRect(visible)
        inside = QPainterPath()
        inside.addRect(self.sceneRect())
        painter.fillPath(outside.subtracted(inside), self.backgroundBrush())

    def resizeEvent(self, event):
        busy = getattr(self, "_layout_busy", False)
        self._layout_busy = True
        try:
            super().resizeEvent(event)
        finally:
            self._layout_busy = busy
        if hasattr(self, 'item'):
            self.update_geometry()
