"""Theme-aware category tabs with one interruptible sliding selection indicator."""
import sys

from PySide6.QtCore import Qt, QRectF, QSize, QPointF, Property, QPropertyAnimation, QEasingCurve, Signal, QEvent
from PySide6.QtGui import QColor, QPainter, QPen, QCursor
from PySide6.QtWidgets import QApplication, QWidget, QTabBar, QHBoxLayout, QMenu, QLabel, QScrollArea, QSizePolicy

from .ui import COLORS, IconButton, icon, ui_scale


def motion_enabled():
    app = QApplication.instance()
    if app.property('reduced_motion'):
        return False
    if sys.platform == 'win32':
        import ctypes
        enabled = ctypes.c_int(1)
        if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0):
            return bool(enabled.value)
    return True


class CategoryTabBar(QTabBar):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName('Вкладки с наборами категорий')
        self.setExpanding(False)
        self.setUsesScrollButtons(False)
        self._wheel_delta = 0
        self.setElideMode(Qt.ElideRight)
        self.setDrawBase(False)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self._indicator = QRectF()
        self._target = QRectF()
        self._keyboard = False
        self.animation = QPropertyAnimation(self, b'indicator', self)
        self.animation.setDuration(250)
        curve = QEasingCurve(QEasingCurve.BezierSpline)
        curve.addCubicBezierSegment(QPointF(.77, 0), QPointF(.175, 1), QPointF(1, 1))
        self.animation.setEasingCurve(curve)
        self.currentChanged.connect(self._select)
        self.refresh_theme()

    def get_indicator(self):
        return self._indicator

    def set_indicator(self, rect):
        self._indicator = rect
        self.update()

    indicator = Property(QRectF, get_indicator, set_indicator)

    def selected_rect(self):
        return QRectF(self.tabRect(self.currentIndex())).adjusted(3, 3, -3, -3) if self.currentIndex() >= 0 else QRectF()

    def _select(self, index):
        self.animation.stop()
        target = self.selected_rect()
        self._target = target
        if self.isVisible() and not self._indicator.isEmpty() and not self._keyboard and motion_enabled():
            self.animation.setStartValue(self._indicator)
            self.animation.setEndValue(target)
            self.animation.start()
        else:
            self.set_indicator(target)

    def tabSizeHint(self, index):
        factor = ui_scale()
        width = self.fontMetrics().horizontalAdvance(self.tabText(index)) + round(40 * factor)
        return QSize(max(round(116*factor), min(round(270*factor), width)), round(42*factor))

    def minimumTabSizeHint(self, index):
        return self.tabSizeHint(index)

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.angleDelta().x()
        if event.pixelDelta().isNull():
            self._wheel_delta += delta
        else:
            self._wheel_delta += 3*(event.pixelDelta().y() or event.pixelDelta().x())
        steps = int(self._wheel_delta/120)
        self._wheel_delta -= steps*120
        if steps and self.count():
            self.setCurrentIndex(max(0,min(self.count()-1,self.currentIndex()-steps)))
        event.accept()

    def keyPressEvent(self, event):
        self._keyboard = True
        try:
            if event.key() in (Qt.Key_Home, Qt.Key_End) and self.count():
                self.setCurrentIndex(0 if event.key() == Qt.Key_Home else self.count()-1)
                event.accept()
            else:
                super().keyPressEvent(event)
        finally:
            self._keyboard = False

    def event(self, event):
        if (event.type() == QEvent.ShortcutOverride and not event.modifiers()
                and event.key() in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Home, Qt.Key_End,
                                    Qt.Key_Delete)):
            event.accept()
            return True
        return super().event(event)

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def refresh_theme(self):
        self.animation.stop()
        self.setFixedHeight(round(42 * ui_scale()))
        c = COLORS[QApplication.instance().property('theme') or 'dark']
        self.setStyleSheet('QTabBar::tab { padding: 0; border: none; } '
                          f'QTabBar QToolButton {{ background: {c["panel"]}; color: {c["text"]}; '
                          f'border: 1px solid {c["border"]}; border-radius: 6px; }}')
        self.updateGeometry()
        self.set_indicator(self.selected_rect())

    def paintEvent(self, event):
        c = COLORS[QApplication.instance().property('theme') or 'dark']
        target = self.selected_rect()
        if self.animation.state() == QPropertyAnimation.Stopped or target != self._target:
            if target != self._target:
                self.animation.stop()
                self._target = target
            self._indicator = target
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(.5)
        hovered = self.tabAt(self.mapFromGlobal(QCursor.pos())) if self.isEnabled() and self.underMouse() else -1
        painter.setPen(Qt.NoPen)
        if hovered >= 0 and hovered != self.currentIndex():
            painter.setBrush(QColor(c['hover']))
            painter.drawRoundedRect(QRectF(self.tabRect(hovered)).adjusted(3, 3, -3, -3), 8, 8)
        painter.setBrush(QColor(c['selected']))
        painter.drawRoundedRect(self._indicator, 8, 8)
        for index in range(self.count()):
            rect = self.tabRect(index).adjusted(round(15*ui_scale()), 0, -round(15*ui_scale()), 0)
            text = self.fontMetrics().elidedText(self.tabText(index), Qt.ElideRight, rect.width())
            painter.setPen(QColor(c['muted']))
            painter.drawText(rect, Qt.AlignCenter, text)
            painter.save()
            painter.setClipRect(self._indicator)
            painter.setPen(QColor(c['text']))
            painter.drawText(rect, Qt.AlignCenter, text)
            painter.restore()
        if self.hasFocus() and self._keyboard:
            painter.setPen(QPen(QColor(c['accent']), 2, Qt.DotLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(target.adjusted(3, 3, -3, -3), 6, 6)
        painter.end()


class CategoryTabs(QWidget):
    selected = Signal(str)
    createRequested = Signal()
    copyRequested = Signal()
    editRequested = Signal()
    renameRequested = Signal()
    deleteRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.label = QLabel('Категории')
        self.label.setObjectName('muted')
        self.bar = CategoryTabBar()
        self.bar.setMinimumWidth(0)
        self.bar.currentChanged.connect(self._selected)
        self.bar.tabBarDoubleClicked.connect(lambda index: self.editRequested.emit() if index >= 0 else None)
        self.viewport = QScrollArea()
        self.viewport.viewport().setAutoFillBackground(False)
        self.viewport.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        self.viewport.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.viewport.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.viewport.setWidget(self.bar)
        self.bar.setAutoFillBackground(False)
        self.viewport.viewport().installEventFilter(self)
        self.actions_menu = menu = QMenu('Вкладки категорий',self)
        self.bar.setContextMenuPolicy(Qt.CustomContextMenu)
        self.bar.customContextMenuRequested.connect(self.open_context)
        self.menu_actions = []
        for symbol, text, callback in (
            ('plus', 'Создать вкладку…', self.createRequested),
            ('pencil', 'Изменить категории…', self.editRequested),
            ('copy', 'Сохранить копию вкладки…', self.copyRequested),
            ('text-cursor-input', 'Переименовать вкладку…', self.renameRequested),
        ):
            action = menu.addAction(text)
            action.triggered.connect(callback)
            self.menu_actions.append((action, symbol))
        menu.addSeparator()
        self.delete_action = menu.addAction('Удалить вкладку…')
        self.delete_action.triggered.connect(self.deleteRequested)
        self.menu_actions.append((self.delete_action, 'trash-2'))
        layout.addWidget(self.label)
        layout.addWidget(self.viewport,1)
        self.refresh_theme()

    def open_context(self, position):
        index = self.bar.tabAt(position)
        if index >= 0:
            self.bar.setCurrentIndex(index)
        self.actions_menu.popup(self.bar.mapToGlobal(position))

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Wheel:
            self.bar.wheelEvent(event)
            return True
        return super().eventFilter(watched,event)

    def sync_view(self):
        self.viewport.setFixedHeight(self.bar.height())
        self.bar.resize(max(self.viewport.width(),self.bar.sizeHint().width()),self.bar.height())
        selected = self.bar.tabRect(self.bar.currentIndex())
        self.viewport.ensureVisible(selected.center().x(),0,selected.width()//2,0)

    def _selected(self, index):
        if index >= 0:
            self.sync_view()
            self.selected.emit(self.bar.tabData(index))

    def set_tabs(self, tabs, active_id):
        self.bar.animation.stop()
        self.bar.blockSignals(True)
        try:
            while self.bar.count():
                self.bar.removeTab(0)
            for tab in tabs:
                index = self.bar.addTab(f'{tab["name"]}  ·  {len(tab["categories"])}')
                self.bar.setTabData(index, tab['id'])
                self.bar.setTabToolTip(index, f'{tab["name"]} — категорий: {len(tab["categories"])}. Двойное нажатие — редактировать.')
                if tab['id'] == active_id:
                    self.bar.setCurrentIndex(index)
        finally:
            self.bar.blockSignals(False)
        self.delete_action.setEnabled(len(tabs) > 1)
        self.bar.set_indicator(self.bar.selected_rect())
        self.sync_view()

    def select(self, identifier):
        for index in range(self.bar.count()):
            if self.bar.tabData(index) == identifier:
                self.bar.setCurrentIndex(index)
                return

    def refresh_theme(self):
        self.label.setVisible(self.width() >= round(780 * ui_scale()))
        self.bar.refresh_theme()
        color = COLORS[QApplication.instance().property('theme') or 'dark']['text']
        for action, symbol in self.menu_actions:
            action.setIcon(icon(symbol, color))
        self.sync_view()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.label.setVisible(self.width() >= round(780 * ui_scale()))
        self.sync_view()
