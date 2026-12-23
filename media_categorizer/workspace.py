"""Attach this Qt workspace to the native content manager on Windows."""
import ctypes
import os
from ctypes import wintypes
from pathlib import Path
from PySide6.QtCore import QEvent, QIODevice, QObject, QSaveFile, Qt, QTimer
from PySide6.QtGui import QWindow
from PySide6.QtWidgets import QApplication, QDialog
from .sounder_themes import THEME_NAMES

READY, FULLSCREEN, CLOSE_VETO, CLOSING = 0x8015, 0x8017, 0x8018, 0x8019


def parent_handle():
    return int(os.environ.get('CONTENT_MANAGER_PARENT', '0'))


def notify(message, item=0, value=0):
    parent = parent_handle()
    if parent:
        ctypes.windll.user32.PostMessageW(wintypes.HWND(parent), message,
                                        wintypes.WPARAM(item), wintypes.LPARAM(value))


def theme_path():
    path = os.environ.get('CONTENT_MANAGER_THEME_FILE')
    return Path(path) if path else None


def shared_theme():
    path = theme_path()
    if path is None:
        return None
    try:
        theme = path.read_text(encoding='utf-8').strip()
        if theme in THEME_NAMES:
            return theme
    except (OSError, UnicodeError):
        pass
    fallback = os.environ.get('CONTENT_MANAGER_INITIAL_THEME')
    return fallback if fallback in THEME_NAMES else 'blue_dark'


def save_shared_theme(theme):
    path = theme_path()
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    target = QSaveFile(str(path))
    data = (theme + '\n').encode('ascii')
    if not target.open(QIODevice.WriteOnly) or target.write(data) != len(data) or not target.commit():
        raise OSError(target.errorString())


def watch_theme(window, current, apply):
    if theme_path() is None:
        return

    def refresh():
        theme = shared_theme()
        if theme != current():
            apply(theme)

    timer = QTimer(window)
    timer.timeout.connect(refresh)
    timer.start(180)


class _Visibility(QObject):
    def eventFilter(self, window, event):
        if event.type() == QEvent.Hide and hasattr(window, '_active_player'):
            player = window._active_player()
            if player is not None:
                player.pause()
        return False


class _OwnedDialogs(QObject):
    """Keep the Windows owner chain above the embedded child surface."""

    def __init__(self, window, manager):
        super().__init__(window)
        self.manager = manager
        self.user32 = ctypes.windll.user32
        self.get_style = self.user32.GetWindowLongPtrW
        self.get_style.argtypes = [wintypes.HWND, ctypes.c_int]
        self.get_style.restype = ctypes.c_ssize_t
        self.set_style = self.user32.SetWindowLongPtrW
        self.set_style.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        self.set_style.restype = ctypes.c_ssize_t
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        self.user32.GetAncestor.restype = wintypes.HWND
        self.user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
        self.user32.GetWindow.restype = wintypes.HWND
        self.user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                            ctypes.c_int, ctypes.c_int, wintypes.UINT]

    def eventFilter(self, dialog, event):
        if event.type() != QEvent.Show or not isinstance(dialog, QDialog) or not dialog.isWindow():
            return False
        hwnd = int(dialog.winId())
        native = dialog.windowHandle()
        owner = self.manager
        parent = dialog.parentWidget()
        if parent is not None:
            window = parent.window()
            if isinstance(window, QDialog) and window.isVisible():
                owner = window.windowHandle() or owner
        native.setTransientParent(owner)
        owner_handle = int(owner.winId())
        if self.user32.GetWindow(hwnd, 4) != owner_handle:  # GW_OWNER
            self.set_style(hwnd, -8, owner_handle)  # GWLP_HWNDPARENT for a top-level window
        extended = self.get_style(hwnd, -20)
        if extended & 0x40000:  # WS_EX_APPWINDOW forces a separate taskbar button.
            self.set_style(hwnd, -20, extended & ~0x40000)
            self.user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x37)  # Frame changed, no move or activation.
        QTimer.singleShot(0, dialog, lambda: self.raise_dialog(dialog))
        return False

    def raise_dialog(self, dialog):
        if not dialog.isVisible():
            return
        if not (dialog.isMaximized() or dialog.isFullScreen()):
            frame = dialog.frameGeometry()
            areas = [screen.availableGeometry() & frame for screen in QApplication.screens()]
            if not any(area.width() >= 80 and area.height() >= 60 for area in areas):
                screen = self.manager.screen() or QApplication.primaryScreen()
                frame.moveCenter(screen.availableGeometry().center())
                dialog.move(frame.topLeft())
        foreground = self.user32.GetForegroundWindow()
        if (foreground and self.user32.GetAncestor(foreground, 3) == int(self.manager.winId())
                and QApplication.activeModalWidget() in (None, dialog)):
            dialog.raise_()
            dialog.activateWindow()


def show_workspace(window):
    parent = parent_handle()
    if not parent:
        window.show()
        return
    window.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
    window.winId()
    foreign = QWindow.fromWinId(parent)
    if foreign is None:
        raise RuntimeError('Не удалось открыть вкладку в окне контент менеджера.')
    window._host_window = foreign
    window.windowHandle().setParent(foreign)
    app = QApplication.instance()
    app.setAttribute(Qt.AA_DontUseNativeDialogs)
    window._owned_dialogs = _OwnedDialogs(window, foreign)
    app.installEventFilter(window._owned_dialogs)
    window._visibility = _Visibility(window)
    window.installEventFilter(window._visibility)
    window.show()
    notify(READY, 0, int(window.winId()))


def closed(window):
    if parent_handle():
        notify(CLOSING, 0, int(window.winId()))
        QTimer.singleShot(0, QApplication.instance().quit)
