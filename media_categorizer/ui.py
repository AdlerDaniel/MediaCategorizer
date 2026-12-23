"""Shared Lucide controls and application-wide light/dark appearance."""
import json
import sys
import re
from pathlib import Path
from xml.sax.saxutils import quoteattr
from PySide6.QtCore import Qt, QSize, QRectF, QEvent, QObject
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap, QFont
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QComboBox, QApplication, QPushButton, QWidget, QSpinBox, QDoubleSpinBox, QStyleOptionSpinBox, QStyle, QAbstractSpinBox

UI_SIZES = {'compact': ('Компактный', .9), 'normal': ('Обычный', 1.), 'large': ('Крупный', 1.2)}

def ui_scale():
    return UI_SIZES.get(QApplication.instance().property('ui_size'), UI_SIZES['normal'])[1]


class ChoiceBox(QComboBox):
    """Draw our chevron instead of relying on the platform combo arrow."""
    def __init__(self,parent=None):
        super().__init__(parent)
        self.setStyleSheet('QComboBox::down-arrow { image: none; width:0; height:0; }')

    def paintEvent(self,event):
        super().paintEvent(event)
        theme = QApplication.instance().property('theme') or 'dark'
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        from PySide6.QtGui import QPen
        painter.setPen(QPen(QColor(COLORS[theme]['muted']),1.5,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
        x,y = self.width()-14,self.height()//2
        painter.drawLine(x-3,y-1,x,y+2)
        painter.drawLine(x,y+2,x+3,y-1)
        painter.end()


class SpinMarks:
    """Draw legible step marks when Qt's stylesheet omits native spin glyphs."""
    def paintEvent(self, event):
        super().paintEvent(event)
        option = QStyleOptionSpinBox()
        self.initStyleOption(option)
        painter = QPainter(self)
        c = COLORS[QApplication.instance().property('theme') or 'dark']
        radius = max(3, round(3*ui_scale()))
        for control, flag, plus in ((QStyle.SC_SpinBoxUp, QAbstractSpinBox.StepUpEnabled, True),
                                    (QStyle.SC_SpinBoxDown, QAbstractSpinBox.StepDownEnabled, False)):
            rect = self.style().subControlRect(QStyle.CC_SpinBox, option, control, self)
            center = rect.center()
            painter.setPen(QColor(c['text'] if self.isEnabled() and self.stepEnabled() & flag else c['muted']))
            painter.drawLine(center.x()-radius, center.y(), center.x()+radius, center.y())
            if plus:
                painter.drawLine(center.x(), center.y()-radius, center.x(), center.y()+radius)
        painter.end()


class IntegerSpinBox(SpinMarks, QSpinBox):
    pass


class DecimalSpinBox(SpinMarks, QDoubleSpinBox):
    pass


class TimeSpinBox(DecimalSpinBox):
    def textFromValue(self,value):
        return self.locale().toString(value,'f',3)

NODES = json.loads((Path(__file__).parent / 'assets/icons.json').read_text())
from .sounder_themes import COLORS, THEME_NAMES, normalize_theme

def is_light_theme(theme=None):
    theme = theme or QApplication.instance().property('theme') or 'dark'
    return QColor(COLORS.get(theme, COLORS['dark'])['bg']).lightness() > 127


def theme_window_frame(widget):
    if sys.platform != 'win32' or not widget.isWindow() or not widget.testAttribute(Qt.WA_WState_Created):
        return
    import ctypes
    theme = QApplication.instance().property('theme') or 'dark'
    colors = COLORS[theme]
    handle = ctypes.c_void_p(int(widget.winId()))
    setter = ctypes.windll.dwmapi.DwmSetWindowAttribute
    dark = ctypes.c_int(not is_light_theme(theme))
    setter(handle, 20, ctypes.byref(dark), ctypes.sizeof(dark))
    # Caption colors are supported on Windows 11; Windows 10 retains its dark/light frame.
    for attribute, key in ((34, 'border'), (35, 'bg'), (36, 'text')):
        color = QColor(colors[key])
        value = ctypes.c_uint(color.red() | color.green() << 8 | color.blue() << 16)
        setter(handle, attribute, ctypes.byref(value), ctypes.sizeof(value))

class ThemeWindows(QObject):
    def eventFilter(self, watched, event):
        if event.type() == QEvent.Show and isinstance(watched, QWidget):
            theme_window_frame(watched)
        return False

def icon(name, color):
    body = ''.join('<' + tag + ' ' + ' '.join(k + '=' + quoteattr(str(v)) for k, v in attrs.items() if k != 'key') + '/>' for tag, attrs in NODES[name])
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="' + color + '" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' + body + '</svg>').encode()
    pix = QPixmap(48, 48)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    QSvgRenderer(svg).render(painter)
    painter.end()
    pix.setDevicePixelRatio(2)
    return QIcon(pix)

class IconButton(QPushButton):
    def event(self, event):
        if (event.type() == QEvent.DynamicPropertyChange and
                event.propertyName() == b'primary' and hasattr(self, 'icon_name')):
            self.refresh_icon()
            if self.testAttribute(Qt.WA_WState_Polished):
                self.style().unpolish(self)
                self.style().polish(self)
                self.update()
        return super().event(event)

    def __init__(self, name, label, parent=None, compact=False):
        super().__init__('' if compact else label, parent)
        self.icon_name = name
        self.compact = compact
        self.label = label
        self.setToolTip(label)
        self.setAccessibleName(label)
        self.setCursor(Qt.PointingHandCursor)
        self.setIconSize(QSize(20, 20))
        if compact:
            self.setFixedSize(38, 38)
        self.refresh_icon()

    def refresh_size(self):
        factor = ui_scale()
        self.setIconSize(QSize(round(20*factor), round(20*factor)))
        if self.compact:
            label = self.property('visibleLabel')
            show = bool(label and QApplication.instance().property('icon_labels'))
            self.setText(str(label) if show else '')
            self.setFixedHeight(round(38*factor))
            if show:
                self.setMinimumWidth(0)
                self.setMaximumWidth(16777215)
            else:
                # A compact button with a menu also needs room for Qt's menu
                # arrow; keeping it at 38px makes the arrow collide with icons.
                self.setFixedWidth(round((48 if self.menu() else 38)*factor))

    def refresh_icon(self):
        theme = QApplication.instance().property('theme') or 'dark'
        c = COLORS[theme]
        mark = icon(self.icon_name, c['on_accent'] if self.property('primary') else c['icon'])
        if self.property('primary'):
            mark.addPixmap(icon(self.icon_name,c['disabled']).pixmap(32,32),QIcon.Disabled)
        self.setIcon(mark)
        self.refresh_size()

    def set_playing(self, playing):
        self.icon_name = 'pause' if playing else 'play'
        self.setToolTip('Пауза (Пробел)' if playing else 'Воспроизвести (Пробел)')
        self.setAccessibleName(self.toolTip())
        self.refresh_icon()

class ToggleSwitch(QPushButton):
    """Keyboard-accessible checkable button with a custom painted switch."""
    def __init__(self, text='', parent=None):
        super().__init__(text, parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(round(38*ui_scale()))
        self.toggled.connect(self.update)

    def event(self, event):
        if event.type() == QEvent.ShortcutOverride and event.key() == Qt.Key_Space:
            event.accept()
            return True
        return super().event(event)

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self.text()) + round(66*ui_scale()), round(38*ui_scale()))

    def paintEvent(self, event):
        c = COLORS[QApplication.instance().property('theme') or 'dark']
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        factor = ui_scale()
        painter.scale(factor, factor)
        height = self.height()/factor
        if not self.isEnabled():
            painter.setOpacity(.4)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(c['accent'] if self.isChecked() else c['border']))
        painter.drawRoundedRect(QRectF(4, (height-22)/2, 38, 22), 11, 11)
        painter.setBrush(QColor(c['bg'] if self.isChecked() else c['text']))
        painter.drawEllipse(QRectF(24 if self.isChecked() else 8, (height-14)/2, 14, 14))
        painter.resetTransform()
        painter.setPen(QColor(c['text']))
        painter.drawText(self.rect().adjusted(round(52*factor), 0, -4, 0), Qt.AlignVCenter, self.text())
        if self.hasFocus():
            painter.setPen(QColor(c['accent']))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -2, -2), 6, 6)
        painter.end()

def apply_theme(theme, size=None, labels=None):
    app = QApplication.instance()
    if size is not None:
        app.setProperty('ui_size', size if size in UI_SIZES else 'normal')
    if labels is not None:
        app.setProperty('icon_labels', bool(labels))
    app.setAttribute(Qt.AA_DontUseNativeDialogs, True)
    theme = normalize_theme(theme)
    app.setProperty('theme', theme)
    if not hasattr(app, '_theme_windows'):
        app._theme_windows = ThemeWindows(app)
        app.installEventFilter(app._theme_windows)
    app.setStyle('Fusion')
    app.setFont(QFont('Segoe UI', round(10*ui_scale())))
    c = COLORS[theme]
    palette = QPalette()
    for role, key in [(QPalette.Window,'bg'), (QPalette.WindowText,'text'), (QPalette.Base,'surface'), (QPalette.AlternateBase,'bg'), (QPalette.Text,'text'), (QPalette.Button,'panel'), (QPalette.ButtonText,'text'), (QPalette.Highlight,'selected'), (QPalette.HighlightedText,'text'), (QPalette.ToolTipBase,'panel'), (QPalette.ToolTipText,'text')]:
        palette.setColor(role, QColor(c[key]))
    for role in (QPalette.Light, QPalette.Midlight, QPalette.Mid, QPalette.Dark, QPalette.Shadow):
        palette.setColor(role, QColor(c['border']))
    palette.setColor(QPalette.Link, QColor(c['accent']))
    palette.setColor(QPalette.LinkVisited, QColor(c['muted']))
    palette.setColor(QPalette.PlaceholderText, QColor(c['muted']))
    palette.setColor(QPalette.Accent, QColor(c['accent']))
    palette.setColor(QPalette.Disabled, QPalette.Text, QColor(c['muted']))
    palette.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(c['muted']))
    app.setPalette(palette)
    stylesheet = '''
        QWidget { color: %(text)s; font-family: "Segoe UI"; font-size: 13px; }
        QMainWindow, QDialog { background: %(bg)s; border: none; }
        QPushButton { background: %(surface)s; border: 1px solid %(border)s; border-radius: 8px; padding: 8px 12px; }
        QPushButton:hover { background: %(hover)s; border-color: %(accent)s; }
        QPushButton:pressed, QPushButton:checked { background: %(selected)s; border-color: %(accent)s; }
        QPushButton:focus { border: 2px solid %(accent)s; }
        QPushButton:disabled { color: %(muted)s; background: %(bg)s; }
        QPushButton[primary="true"] { background: %(accent)s; color: %(on_accent)s; border-color: %(accent)s; font-weight: 600; }
        QPushButton[primary="true"]:hover { background: %(accent_hover)s; }
        QPushButton[destructive="true"] { border-style: dashed; color: %(text)s; }
        QPushButton[destructive="true"]:hover { border-color: %(accent)s; background: %(selected)s; }
        QPushButton::menu-indicator { subcontrol-origin: padding; subcontrol-position: right center; width: 10px; }
        QWidget#commandRail, QWidget#inspector { background: %(bg)s; }
        QPushButton#navArrow { border: 0; background: %(panel)s; padding: 0; }
        QPushButton#navArrow:hover { background: %(hover)s; }
        QPushButton#navArrow:disabled { background: transparent; }
        QWidget#editorLayer { background: %(bg)s; }
        QDialog#embeddedEditor { background: %(bg)s; border-radius: 14px; }
        QWidget#commandRail QPushButton, QDialog#embeddedEditor QPushButton, QDialog#workspaceSettings QPushButton {
            background: %(surface)s; border: 1px solid transparent; border-radius: 9px;
            padding: 0 7px; min-height: 36px; max-height: 36px;
        }
        QWidget#commandRail QPushButton:hover, QDialog#embeddedEditor QPushButton:hover, QDialog#workspaceSettings QPushButton:hover {
            background: %(hover)s;
        }
        QWidget#commandRail QPushButton:focus, QDialog#embeddedEditor QPushButton:focus, QDialog#workspaceSettings QPushButton:focus {
            border-color: %(accent)s;
        }
        QWidget#commandRail QPushButton:pressed, QDialog#embeddedEditor QPushButton:pressed, QDialog#embeddedEditor QPushButton:checked {
            background: %(selected)s; border-color: %(accent)s;
        }
        QWidget#commandRail QPushButton[primary="true"], QDialog#embeddedEditor QPushButton[primary="true"], QDialog#workspaceSettings QPushButton[primary="true"] {
            background: %(accent)s; color: %(on_accent)s; font-weight: 600;
        }
        QWidget#commandRail QPushButton[primary="true"]:hover, QDialog#embeddedEditor QPushButton[primary="true"]:hover,
        QDialog#workspaceSettings QPushButton[primary="true"]:hover { background: %(accent_hover)s; }
        QWidget#commandRail QPushButton:disabled, QDialog#embeddedEditor QPushButton:disabled,
        QWidget#commandRail QPushButton[primary="true"]:disabled, QDialog#embeddedEditor QPushButton[primary="true"]:disabled {
            background: %(panel)s; color: %(disabled)s; border-color: transparent;
        }
        QWidget#commandRail QComboBox, QDialog#embeddedEditor QComboBox, QDialog#embeddedEditor QSpinBox,
        QDialog#embeddedEditor QDoubleSpinBox, QDialog#workspaceSettings QComboBox, QDialog#workspaceSettings QSpinBox {
            background: %(surface)s; border: 1px solid transparent; border-radius: 8px; padding: 0 7px;
            min-height: 36px; max-height: 36px;
        }
        QDialog#embeddedEditor QAbstractSpinBox::up-button, QDialog#embeddedEditor QAbstractSpinBox::down-button,
        QDialog#workspaceSettings QAbstractSpinBox::up-button, QDialog#workspaceSettings QAbstractSpinBox::down-button {
            background: transparent; border: none;
        }
        QDialog#embeddedEditor QAbstractSpinBox::up-button:hover, QDialog#embeddedEditor QAbstractSpinBox::down-button:hover {
            background: %(hover)s;
        }
        QLabel#sectionTitle { font-size: 16px; font-weight: 600; }
        QFrame#floatingBar { background: %(panel)s; border: 1px solid %(border)s; border-radius: 12px; }
        QStackedWidget#toolPanel { background: %(panel)s; border-radius: 10px; }
        QLabel#brand { font-size: 18px; font-weight: 650; }
        QLabel#muted { color: %(muted)s; }
        QGroupBox { background: %(panel)s; border: 1px solid %(border)s; border-radius: 10px; margin-top: 14px; padding: 16px 10px 10px; }
        QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; }
        QComboBox, QLineEdit, QKeySequenceEdit, QDoubleSpinBox, QSpinBox { background: %(surface)s; border: 1px solid %(border)s; border-radius: 6px; padding: 7px; min-height: 20px; selection-background-color: %(selected)s; selection-color: %(text)s; }
        QTextEdit, QPlainTextEdit, QAbstractItemView { background: %(panel)s; alternate-background-color: %(bg)s; border: 1px solid %(border)s; selection-background-color: %(selected)s; selection-color: %(text)s; }
        QComboBox QAbstractItemView { background: %(panel)s; selection-background-color: %(selected)s; selection-color: %(text)s; }
        QComboBox::drop-down { border: none; width: 20px; }
        QAbstractSpinBox::up-button, QAbstractSpinBox::down-button { width: 20px; background: %(hover)s; border-left: 1px solid %(border)s; }
        QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover { background: %(selected)s; }
        QMenu { background: %(panel)s; border: 1px solid %(border)s; padding: 6px; }
        QMenu::item { padding: 9px 14px; border-radius: 5px; }
        QMenu::item:selected { background: %(selected)s; }
        QMenu::separator { height: 1px; margin: 5px 8px; background: %(line)s; }
        QSlider::groove:vertical { width: 5px; background: %(track)s; border-radius: 2px; }
        QSlider::add-page:vertical { background: %(accent)s; border-radius: 2px; }
        QSlider::handle:vertical { background: %(thumb)s; border: 2px solid %(accent)s; height: 13px; margin: 0 -6px; border-radius: 8px; }
        QSplitter::handle { background: %(line)s; border-radius: 3px; }
        QSplitter::handle:hover { background: %(accent)s; }
        QSlider::groove:horizontal { height: 5px; background: %(track)s; border-radius: 2px; }
        QSlider::sub-page:horizontal { background: %(accent)s; border-radius: 2px; }
        QSlider::handle:horizontal { background: %(thumb)s; border: 2px solid %(accent)s; width: 13px; margin: -6px 0; border-radius: 8px; }
        QScrollArea { background: transparent; border: none; border-radius: 0; }
        QListWidget, QTableWidget { background: %(panel)s; border: 1px solid %(border)s; border-radius: 8px; }
        QListWidget::item:selected { background: %(selected)s; border: 1px solid %(accent)s; border-radius: 6px; }
        QHeaderView::section { background: %(panel)s; padding: 8px; border: none; border-bottom: 1px solid %(border)s; }
        QScrollBar:horizontal { background: %(bg)s; height: 10px; }
        QScrollBar:vertical { background: %(bg)s; width: 10px; }
        QScrollBar::handle { background: %(border)s; border-radius: 4px; min-width: 24px; min-height: 24px; }
        QScrollBar::handle:hover { background: %(accent)s; }
        QScrollBar::add-page, QScrollBar::sub-page { background: %(bg)s; }
        QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
        QProgressBar { border: none; border-radius: 4px; background: %(border)s; text-align: center; max-height: 18px; }
        QProgressBar::chunk { background: %(selected)s; border: 1px solid %(accent)s; border-radius: 4px; }
        QToolTip { background: %(panel)s; color: %(text)s; border: 1px solid %(border)s; padding: 6px; }
        QTabWidget::pane { border: 1px solid %(border)s; background: %(bg)s; }
        QTabBar::tab { background: %(panel)s; color: %(muted)s; padding: 8px 16px; border-bottom: 2px solid %(border)s; }
        QTabBar::tab:selected { background: %(selected)s; color: %(text)s; border-color: %(accent)s; }
    ''' % c
    app.setStyleSheet(re.sub(r'(\d+)px', lambda m: str(max(1, round(int(m[1])*ui_scale())))+'px', stylesheet))
    for widget in app.allWidgets():
        if isinstance(widget, IconButton):
            widget.refresh_icon()
        if isinstance(widget, ToggleSwitch):
            widget.setMinimumHeight(round(38*ui_scale()))
            widget.updateGeometry()
        theme_window_frame(widget)
        if hasattr(widget, 'refresh_theme'):
            widget.refresh_theme()
        color = widget.property('categoryColor')
        if color is not None:
            color = c['accent'] if color == 'auto' else color
            widget.setStyleSheet(f'border-bottom: 4px solid {color};')
        widget.update()
