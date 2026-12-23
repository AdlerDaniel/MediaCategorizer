"""Shared editor workspace, illustrated ratios and unobtrusive preview controls."""
from PySide6.QtCore import Qt, QSize, QRectF, Signal, QEvent, QTimer, QPropertyAnimation
from PySide6.QtGui import QColor, QCursor, QPainter, QPen, QPainterPath, QRegion
from PySide6.QtWidgets import (QWidget, QLabel, QPushButton, QVBoxLayout, QHBoxLayout,
    QGridLayout, QStackedWidget, QScrollArea, QButtonGroup, QApplication, QSizePolicy,
    QFrame, QGraphicsOpacityEffect, QDialog)
from .ui import IconButton, COLORS, ui_scale, icon
from PySide6.QtCore import QEventLoop
from PySide6.QtWidgets import QGraphicsBlurEffect


class EditorLayer(QWidget):
    """Keep the editor within its workspace, including on resize and tab switch."""
    def __init__(self, host, editor):
        super().__init__(host)
        self.setGeometry(host.rect())
        self.blur = QLabel(self)
        self.blur.setScaledContents(True)
        self.blur.setPixmap(host.grab().scaled(max(1,host.width()//3),max(1,host.height()//3),
                                               Qt.IgnoreAspectRatio,Qt.SmoothTransformation))
        effect = QGraphicsBlurEffect(self.blur)
        effect.setBlurRadius(16)
        self.blur.setGraphicsEffect(effect)
        self.setAttribute(Qt.WA_StyledBackground)
        self.setObjectName('editorLayer')
        self.editor = editor
        editor.setParent(self, Qt.Widget)
        editor.setObjectName('embeddedEditor')
        for button in editor.findChildren(QPushButton):
            button.setAutoDefault(False)
        editor.setAttribute(Qt.WA_StyledBackground)
        editor.setFocusPolicy(Qt.StrongFocus)
        self.layout_editor()
        host.installEventFilter(self)

    def layout_editor(self):
        self.blur.setGeometry(self.rect().adjusted(-10,-10,10,10))
        margin = max(6,min(26,min(self.width(),self.height())//38))
        self.editor.setGeometry(self.rect().adjusted(margin,margin,-margin,-margin))
        outline = QPainterPath()
        outline.addRoundedRect(QRectF(self.editor.rect()),14,14)
        self.editor.setMask(QRegion(outline.toFillPolygon().toPolygon()))

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize:
            self.setGeometry(watched.rect())
            self.layout_editor()
        return False

    def run(self):
        loop = QEventLoop(self)
        self.editor.finished.connect(loop.quit)
        self.show()
        self.raise_()
        self.editor.show()
        self.layout_editor()
        self.editor.setFocus()
        try:
            loop.exec()
            return self.editor.result()
        finally:
            self.parentWidget().removeEventFilter(self)
            self.hide()
            self.deleteLater()


class ToolSymbol(QLabel):
    def __init__(self, symbol):
        super().__init__()
        self.symbol = symbol
        self.setFixedSize(20,20)
        self.setAlignment(Qt.AlignCenter)
        self.refresh_theme()

    def refresh_theme(self):
        c = COLORS[QApplication.instance().property('theme') or 'dark']
        self.setPixmap(icon(self.symbol,c['accent']).pixmap(QSize(18,18),self.devicePixelRatioF()))


class Inspector(QScrollArea):
    """One scrolling tools column shared by both editors."""
    def __init__(self):
        super().__init__()
        self.setFixedWidth(302)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setWidgetResizable(True)
        panel = QWidget()
        panel.setObjectName('inspector')
        self.column = QVBoxLayout(panel)
        self.column.setContentsMargins(10,4,8,10)
        self.column.setSpacing(8)
        self.column.setAlignment(Qt.AlignTop)
        self.setWidget(panel)
        panel.setAutoFillBackground(False)

    def section(self, text):
        symbols = {'Кадрирование':'crop', 'Монтаж':'scissors', 'Звук':'volume-2',
                   'Экспорт':'film', 'Поворот и отражение':'rotate-cw', 'Горизонт':'horizon'}
        row = QHBoxLayout()
        row.setSpacing(7)
        row.addWidget(ToolSymbol(symbols[text]))
        title = QLabel(text)
        title.setObjectName('sectionTitle')
        row.addWidget(title,1)
        if self.column.count():
            self.column.addSpacing(8)
        self.column.addLayout(row)


class ElidedLabel(QLabel):
    def __init__(self, text='', parent=None):
        super().__init__(text, parent)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setToolTip(text)

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().windowText().color())
        painter.drawText(self.contentsRect(), Qt.AlignVCenter | Qt.AlignLeft,
                         self.fontMetrics().elidedText(self.text(), Qt.ElideMiddle, self.contentsRect().width()))


class MediaPathLabel(ElidedLabel):
    """Keep the original path available to selection, copying and tooltips."""
    def visible_text(self):
        text = self.text()
        width = self.contentsRect().width()
        fm = self.fontMetrics()
        if fm.horizontalAdvance(text) > width:
            from pathlib import PureWindowsPath
            path = PureWindowsPath(text)
            if path.is_absolute():
                name = path.name
                if fm.horizontalAdvance(name) <= width:
                    return fm.elidedText(text, Qt.ElideLeft, width) if fm.horizontalAdvance('…' + name) <= width else name
                return fm.elidedText(name, Qt.ElideMiddle, width)
        return fm.elidedText(text, Qt.ElideRight, width)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().windowText().color())
        painter.drawText(self.contentsRect(), Qt.AlignVCenter | Qt.AlignLeft, self.visible_text())


class ZoomReset(QPushButton):
    def __init__(self, reset):
        super().__init__('100%')
        self.setFixedWidth(max(60, self.fontMetrics().horizontalAdvance('1600%')+20))
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName('Сбросить масштаб до 100%')
        self.setToolTip(self.accessibleName())
        self.clicked.connect(lambda: reset(1))


class RatioCard(QPushButton):
    def __init__(self, label, ratio, parent=None):
        super().__init__(parent)
        self.label, self.ratio = label, ratio or 1.4
        self.setCheckable(True)
        self.setToolTip(label)
        self.setAccessibleName(label)
        self.setCursor(Qt.PointingHandCursor)
        self.setObjectName('ratioChoice')
        self.setStyleSheet('QPushButton#ratioChoice { min-height:54px; max-height:54px; padding:0; }')
        self.setMinimumSize(64, 54)
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)

    def sizeHint(self):
        return QSize(round(76*ui_scale()), 56)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        c = COLORS[QApplication.instance().property('theme') or 'dark']
        painter.setOpacity(1 if self.isEnabled() else .45)
        painter.setBrush(QColor(c['selected'] if self.isChecked() else c['hover'] if self.underMouse() else c['surface']))
        painter.setPen(QPen(QColor(c['accent']), 1.5) if self.isChecked() or self.hasFocus() else Qt.NoPen)
        painter.drawRoundedRect(QRectF(self.rect().adjusted(2,2,-2,-2)), 9,9)
        w, h = min(24.,24*self.ratio), min(24.,24/self.ratio)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(c['accent'] if self.isChecked() else c['muted']),1.5))
        painter.drawRoundedRect(QRectF((self.width()-w)/2, (36-h)/2, w, h), 2,2)
        painter.setPen(QColor(c['text']))
        painter.drawText(self.rect().adjusted(1,32,-1,-3), Qt.AlignCenter, self.label)
        painter.end()


class RatioCards(QWidget):
    def __init__(self, combo, parent=None):
        super().__init__(parent)
        self.combo = combo
        self.buttons = []
        grid = QGridLayout(self)
        grid.setContentsMargins(0,0,0,0)
        grid.setSpacing(1)
        group = QButtonGroup(self)
        group.setExclusive(True)
        for i in range(combo.count()):
            value = combo.itemData(i)
            if isinstance(value, str) and ':' in value:
                a,b = map(float,value.split(':'))
                ratio = a/b
            else:
                ratio = value if isinstance(value,(int,float)) else None
            label = combo.itemText(i).replace('Квадрат ', '').replace('Без обрезки','Исходный')
            button = RatioCard(label, ratio)
            group.addButton(button, i)
            button.clicked.connect(lambda checked=False, index=i: combo.setCurrentIndex(index))
            if combo.count() % 3 == 1 and i == 0:
                grid.addWidget(button,0,0,1,3)
            else:
                index = i + (2 if combo.count()%3==1 else 0)
                grid.addWidget(button,index//3,index%3)
            self.buttons.append(button)
        combo.currentIndexChanged.connect(self.sync)
        self.sync()

    def sync(self):
        for i, button in enumerate(self.buttons):
            button.setChecked(i == self.combo.currentIndex())


def field(layout, label, widget):
    title = QLabel(label)
    title.setWordWrap(True)
    title.setObjectName('muted')
    layout.addWidget(title)
    layout.addWidget(widget)


class PreviewHost(QWidget):
    def __init__(self, preview, controls=(), parent=None, floating=True):
        super().__init__(parent)
        self.floating = floating
        self.preview = preview
        self.fullscreen = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0,0,0,0)
        layout.addWidget(preview,1)
        self.bar = QFrame(self)
        self.bar.setObjectName('floatingBar' if floating else 'editorBar')
        self.bar.setAttribute(Qt.WA_TranslucentBackground, floating)
        if not floating:
            self.bar.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
            layout.addWidget(self.bar)
        row = QHBoxLayout(self.bar)
        row.setContentsMargins(9,6,9,6)
        row.setSpacing(5)
        if not floating: row.addStretch()
        for widget in controls:
            if not floating: widget.setSizePolicy(QSizePolicy.Maximum,QSizePolicy.Fixed)
            row.addWidget(widget)
        self.full_button = IconButton('expand','Развернуть предпросмотр',compact=True)
        self.full_button.clicked.connect(self.toggle_fullscreen)
        row.addWidget(self.full_button)
        if not floating: row.addStretch()
        self.effect = QGraphicsOpacityEffect(self.bar)
        self.bar.setGraphicsEffect(self.effect)
        self.animation = QPropertyAnimation(self.effect,b'opacity',self)
        self.animation.setDuration(220)
        self.animation.finished.connect(self.finish_fade)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(2200)
        self.timer.timeout.connect(self.fade)
        for widget in [self,self.bar,preview,*self.bar.findChildren(QWidget),*preview.findChildren(QWidget)]:
            widget.installEventFilter(self)
            widget.setMouseTracking(True)
        self.reveal()

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.MouseMove,QEvent.Enter,QEvent.FocusIn,QEvent.KeyPress,
                            QEvent.MouseButtonPress,QEvent.MouseButtonRelease) and isinstance(watched,QWidget) and (watched is self or self.isAncestorOf(watched)):
            self.reveal()
        return False

    def set_floating(self, floating):
        if self.floating == floating:
            return
        self.floating = floating
        self.bar.setObjectName('floatingBar' if floating else 'editorBar')
        self.bar.setAttribute(Qt.WA_TranslucentBackground, floating)
        if floating:
            self.layout().removeWidget(self.bar)
        else:
            self.bar.clearMask()
            self.layout().addWidget(self.bar, 0, Qt.AlignHCenter)
        self.bar.style().unpolish(self.bar)
        self.bar.style().polish(self.bar)
        self.reveal()

    def reveal(self):
        self.animation.stop()
        self.effect.setOpacity(.5 if self.floating else 1.)
        self.bar.show()
        self.bar.raise_()
        self.position_bar()
        if self.floating:
            self.timer.start()
        else:
            self.timer.stop()

    def fade(self):
        if not self.floating:
            return
        focused = QApplication.focusWidget()
        grabber = QWidget.mouseGrabber()
        pointer_on_bar = self.bar.rect().contains(self.bar.mapFromGlobal(QCursor.pos()))
        if (pointer_on_bar or focused and self.bar.isAncestorOf(focused)
                or grabber and self.bar.isAncestorOf(grabber)):
            self.timer.start()
            return
        self.animation.setStartValue(self.effect.opacity())
        self.animation.setEndValue(0.)
        self.animation.start()

    def finish_fade(self):
        if not self.floating:
            return
        if self.effect.opacity() == 0:
            self.bar.hide()

    def position_bar(self):
        if not self.floating:
            return
        self.bar.adjustSize()
        outline = QPainterPath()
        outline.addRoundedRect(QRectF(self.bar.rect()),12,12)
        self.bar.setMask(QRegion(outline.toFillPolygon().toPolygon()))
        self.bar.move(max(0,(self.width()-self.bar.width())//2),max(0,self.height()-self.bar.height()-12))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.position_bar()

    def refresh_theme(self):
        if hasattr(self,'bar'):
            QTimer.singleShot(0,self,self.position_bar)

    def toggle_fullscreen(self):
        # Embedded editors must not create another top-level window.
        editor = self.parentWidget()
        while editor and not isinstance(editor,QDialog):
            editor = editor.parentWidget()
        if editor and isinstance(editor.parentWidget(),EditorLayer):
            panel = editor.findChild(Inspector)
            if panel:
                expand = not panel.isHidden()
                panel.setVisible(not expand)
                self.full_button.icon_name = 'collapse' if expand else 'expand'
                self.full_button.setToolTip('Вернуть инструменты' if expand else 'Развернуть предпросмотр')
                self.full_button.refresh_icon()
            return
        if self.fullscreen:
            self.fullscreen.reject()
            return
        host = self
        original_parent = self.parentWidget()
        original_layout = original_parent.layout()
        index = original_layout.indexOf(self)
        class Fullscreen(QDialog):
            def reject(dialog):
                dialog.layout().removeWidget(host)
                host.setParent(original_parent)
                original_layout.insertWidget(index,host,1)
                host.fullscreen = None
                host.show()
                super().reject()
                dialog.deleteLater()
        dialog = Fullscreen(self.window())
        dialog.setWindowModality(Qt.WindowModal)
        dialog.setWindowTitle('Предпросмотр · Esc — выйти')
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(0,0,0,0)
        layout.addWidget(self)
        self.fullscreen = dialog
        dialog.showFullScreen()
        self.reveal()
