"""Cancellable directory enumeration without per-entry UI-thread stat calls."""
import os
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QRunnable, Signal

from .constants import SUPPORTED_EXTENSIONS


class FolderSignals(QObject):
    loaded = Signal(int, str, object, str)


class FolderLoadTask(QRunnable):
    def __init__(self, folder, generation):
        super().__init__()
        self.folder = Path(folder)
        self.generation = generation
        self.cancelled = Event()
        self.signals = FolderSignals()

    def run(self):
        files, error = [], ''
        try:
            if os.name == 'nt':
                from .native_engine import scan
                files = scan(self.folder, SUPPORTED_EXTENSIONS, self.cancelled)
            else:
                for path in self.folder.iterdir():
                    if self.cancelled.is_set():
                        return
                    if path.suffix.lower() in SUPPORTED_EXTENSIONS and path.is_file():
                        files.append(path)
                files.sort(key=lambda path: path.name.lower())
        except OSError as exc:
            error = str(exc)
        if not self.cancelled.is_set():
            self.signals.loaded.emit(self.generation, str(self.folder), files, error)
