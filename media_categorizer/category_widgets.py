from PySide6.QtCore import Qt, QMimeData, Signal, QEvent, QSize
from PySide6.QtGui import QDrag, QColor, QIcon
from PySide6.QtWidgets import QWidget, QApplication, QScrollArea, QLabel
from .ui import IconButton, COLORS, ui_scale

MIME = 'application/x-mediacategorizer-category'


class CategoryScrollArea(QScrollArea):
    def focusNextPrevChild(self, next):
        # QScrollArea calls ensureWidgetVisible even when disabling a button
        # transfers focus automatically. Preserve position for that transfer.
        focused = QApplication.focusWidget()
        if focused is not None and not focused.isEnabled():
            return QWidget.focusNextPrevChild(self, next)
        return super().focusNextPrevChild(next)

class CategoryButton(IconButton):
    def __init__(self, category, action_label, parent=None):
        name = category['name']
        super().__init__(category.get('icon', 'tags'), name, parent)
        self.category_name = name
        self.category_color = category.get('color', 'auto')
        self.category_shortcut = str(category.get('shortcut') or '').strip()
        self.shortcut_label = QLabel(self.category_shortcut, self)
        self.shortcut_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.shortcut_label.setVisible(bool(self.category_shortcut))
        self._title_px = 0
        self.refresh_theme()
        self.origin = None

    def refresh_theme(self):
        colors = COLORS[QApplication.instance().property('theme') or 'dark']
        self._title_px = self.title_pixels()
        color = QColor(colors['accent'] if self.category_color == 'auto' else self.category_color)
        if color.isValid():
            stripe = '' if self.category_color == 'auto' else f'border-left: 3px solid {color.name()};'
            self.setStyleSheet(f'QPushButton {{ background: {colors["surface"]}; border: 1px solid transparent; {stripe}'
                               f'font-size: {self._title_px}px; font-weight: 600; text-align: center; '
                               'padding: 0 3px; border-radius: 9px; }'
                               f'QPushButton:hover {{ background: {colors["hover"]}; }}'
                               f'QPushButton:pressed, QPushButton:focus {{ background: {colors["selected"]}; border-color: {color.name()}; }}'
                               f'QPushButton:disabled {{ color: {colors["muted"]}; background: {colors["panel"]}; }}')
        self.shortcut_label.setStyleSheet(f'color: {colors["muted"]}; background: transparent; '
                                         f'font-size: {round(9*ui_scale())}px; font-weight: 400; '
                                         'border: none; padding: 0;')
        self.refresh_icon()
        self.ensurePolished()
        self._update_title()

    def refresh_icon(self):
        # Theme changes refresh every IconButton; category titles stay icon-free.
        self.setIcon(QIcon())
        self.refresh_size()

    def title_pixels(self):
        # Use the same type scale throughout a column, including short names.
        return min(round(18*ui_scale()), max(12, self.width()//7))

    def _update_title(self):
        width = max(20, self.width()-12)
        self.setText(self.fontMetrics().elidedText(self.label, Qt.ElideRight, width))
        if hasattr(self, 'shortcut_label'):
            factor = ui_scale()
            self.shortcut_label.setGeometry(round(12*factor), round(2*factor),
                                            max(1,self.width()-round(24*factor)), round(11*factor))
            self.shortcut_label.setText(self.shortcut_label.fontMetrics().elidedText(
                self.category_shortcut, Qt.ElideRight, self.shortcut_label.width()))

    def minimumSizeHint(self):
        return QSize(80,56)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._title_px != self.title_pixels():
            self.refresh_theme()
        else:
            self._update_title()

    def mousePressEvent(self, event):
        self.origin = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.origin is not None and event.buttons() & Qt.LeftButton and (event.position().toPoint()-self.origin).manhattanLength() >= 12:
            mime = QMimeData()
            mime.setData(MIME, self.category_name.encode('utf-8'))
            drag = QDrag(self)
            drag.setMimeData(mime)
            self.setDown(False)
            self.origin = None
            drag.exec(Qt.MoveAction)
        else:
            super().mouseMoveEvent(event)

class CategoryStrip(QWidget):
    reordered = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MIME):
            event.acceptProposedAction()

    def dropEvent(self, event):
        source = bytes(event.mimeData().data(MIME)).decode('utf-8')
        target = self.childAt(event.position().toPoint())
        while target is not None and not isinstance(target, CategoryButton):
            target = target.parentWidget()
            if target is self:
                target = None
        self.reordered.emit(source, target.category_name if target else '')
        event.acceptProposedAction()
