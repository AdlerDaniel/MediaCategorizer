"""Exact duplicate cleanup: preview first, revalidate before recycling."""
from dataclasses import dataclass
from pathlib import Path
import threading

from PySide6.QtCore import QFile, QObject, QRunnable, QThreadPool, Qt, Signal
from PySide6.QtWidgets import (QDialog, QLabel, QProgressBar, QTableWidget,
    QTableWidgetItem, QHeaderView, QAbstractItemView, QVBoxLayout, QHBoxLayout)
from .file_operations import file_state, guarded_source
from .native_engine import digest_locked
from .ui import IconButton

@dataclass(frozen=True)
class Copy:
    path: Path
    state: tuple
    digest: bytes


def scan_exact(files, cancel, progress=lambda *_: None):
    sizes, groups, errors, seen = {}, [], [], set()
    files = sorted(map(Path, files), key=lambda p: (len(p.name), p.name.casefold(), str(p)))
    for path in files:
        if cancel.is_set():
            return [], errors
        key = str(path.absolute()).casefold()
        if key in seen or path.is_symlink() or not path.is_file():
            continue
        seen.add(key)
        try:
            state = file_state(path)
            sizes.setdefault(state[2], []).append((path, state))
        except OSError as exc:
            errors.append(f'{path.name}: {exc}')
    candidates = [item for group in sizes.values() if len(group) > 1 for item in group]
    hashes = {}
    for i, (path, state) in enumerate(candidates):
        if cancel.is_set():
            return [], errors
        try:
            with guarded_source(path) as stream:
                digest = digest_locked(stream,cancel)
                if digest is None:
                    return [], errors
                if file_state(path) != state:
                    raise OSError('Файл изменился во время проверки')
            entry = Copy(path, state, digest)
            hashes.setdefault((state[2], entry.digest), []).append(entry)
        except OSError as exc:
            errors.append(f'{path.name}: {exc}')
        progress(i+1, len(candidates), f'Проверка: {path.name}')
    groups = [group for group in hashes.values() if len(group) > 1]
    return groups, errors


def recycle_exact(groups, cancel, recycle=None, progress=lambda *_: None):
    recycle = recycle or QFile.moveToTrash
    removed, errors = [], []
    total = sum(len(group)-1 for group in groups)
    done = 0
    for group in groups:
        keeper = group[0]
        for copy in group[1:]:
            if cancel.is_set():
                return removed, errors
            try:
                if keeper.path.is_symlink() or copy.path.is_symlink():
                    raise OSError('Файл заменён ссылкой — копия сохранена')
                # Keep the retained original protected from writes/deletion.
                with guarded_source(keeper.path) as original:
                    if file_state(keeper.path) != keeper.state or file_state(copy.path) != copy.state:
                        raise OSError('Файл изменён после проверки — копия сохранена')
                    with guarded_source(copy.path) as duplicate:
                        digest = digest_locked(original,cancel,duplicate)
                        if digest is None:
                            return removed, errors
                        if digest != keeper.digest:
                            raise OSError('Содержимое изменилось — копия сохранена')
                    if file_state(copy.path) != copy.state:
                        raise OSError('Копия изменена — файл сохранён')
                    result = recycle(str(copy.path))
                    if not (result[0] if isinstance(result, tuple) else result):
                        raise OSError('Не удалось переместить в корзину')
                    removed.append(copy.path)
            except OSError as exc:
                errors.append(f'{copy.path.name}: {exc}')
            done += 1
            progress(done, total, f'Удаление: {copy.path.name}')
    return removed, errors


class Signals(QObject):
    progress = Signal(int, int, str)
    finished = Signal(object, object)


class Task(QRunnable):
    def __init__(self, work):
        super().__init__()
        self.work = work
        self.cancel = threading.Event()
        self.signals = Signals()

    def run(self):
        try:
            result, errors = self.work(self.cancel, self.signals.progress.emit)
        except Exception as exc:
            result, errors = [], [str(exc)]
        self.signals.finished.emit(result, errors)


class DuplicateCleanupDialog(QDialog):
    def __init__(self, folder, parent):
        super().__init__(parent)
        self.folder = Path(folder)
        self.groups, self.task = [], None
        self.removing = False
        self.reservation = f'duplicate-cleanup-{id(self)}'
        self.setWindowTitle('Удаление дубликатов')
        self.resize(960, 620)
        self.info = QLabel('Только полностью одинаковые файлы. Один экземпляр в каждой группе останется, остальные отправятся в корзину. Вложенные папки не проверяются.')
        self.info.setWordWrap(True)
        self.folder_label = QLabel(str(self.folder))
        self.folder_label.setTextFormat(Qt.PlainText)
        self.folder_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.status = QLabel('Нажмите «Найти копии».')
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setValue(0)
        self.scan_btn = IconButton('copy', 'Найти копии')
        self.delete_btn = IconButton('trash-2', 'Удалить копии')
        self.delete_btn.setEnabled(False)
        self.close_btn = IconButton('x', 'Закрыть')
        self.scan_btn.clicked.connect(self.start_scan)
        self.delete_btn.clicked.connect(self.start_remove)
        self.close_btn.clicked.connect(self.reject)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(['Останется', 'В корзину', 'Размер копий'])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        for column in (0, 1):
            self.table.horizontalHeader().setSectionResizeMode(column, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        row = QHBoxLayout()
        row.addWidget(self.scan_btn)
        row.addStretch()
        row.addWidget(self.delete_btn)
        row.addWidget(self.close_btn)
        layout = QVBoxLayout(self)
        for widget in (self.info, self.folder_label, self.status, self.progress, self.table):
            layout.addWidget(widget, 1 if widget is self.table else 0)
        layout.addLayout(row)

    def _start(self, task):
        self.task = task
        self.scan_btn.setEnabled(False)
        self.delete_btn.setEnabled(False)
        self.close_btn.setText('Отменить')
        self.progress.setRange(0, 0)
        task.signals.progress.connect(self.on_progress)
        task.signals.finished.connect(self.on_finished)
        try:
            QThreadPool.globalInstance().start(task)
        except RuntimeError as exc:
            self.on_finished([], [str(exc)])

    def start_scan(self):
        if self.task:
            return
        self.groups = []
        self.table.setRowCount(0)
        try:
            files = list(self.folder.iterdir())
        except OSError as exc:
            self.status.setText(str(exc))
            return
        self.status.setText('Поиск точных копий…')
        self.removing = False
        self._start(Task(lambda cancel, progress: scan_exact(files, cancel, progress)))

    def start_remove(self):
        if self.task or not self.groups:
            return
        owner = self.parent()
        paths = [entry.path for group in self.groups for entry in group]
        try:
            owner.file_reservations.acquire(self.reservation, *paths)
        except RuntimeError as exc:
            self.status.setText(str(exc))
            return
        owner.stop_all_video()
        owner.update_controls()
        self.removing = True
        self.status.setText('Перемещение копий в корзину…')
        self._start(Task(lambda cancel, progress: recycle_exact(self.groups, cancel, progress=progress)))

    def on_progress(self, done, total, text):
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)
        self.status.setText(text)

    def on_finished(self, result, errors):
        cancelled = self.task.cancel.is_set()
        self.task = None
        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        self.scan_btn.setEnabled(True)
        self.close_btn.setText('Закрыть')
        if self.removing:
            owner = self.parent()
            owner.file_reservations.release(self.reservation)
            for path in result:
                key = str(path)
                owner.image_revisions[key] = owner.image_revisions.get(key, 0) + 1
                owner.append_log('DELETE', path, detail='Точная копия перемещена в корзину')
            owner.refresh_after_batch([])
            self.groups = []
            self.table.setRowCount(0)
            message = f'В корзину перемещено: {len(result)}. Для повторной проверки нажмите «Найти копии».'
        else:
            self.groups = result
            self.table.setRowCount(len(result))
            for row, group in enumerate(result):
                values = [group[0].path.name, '\n'.join(entry.path.name for entry in group[1:]),
                          f'{sum(entry.state[2] for entry in group[1:])/1024/1024:.2f} МБ']
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setToolTip(str(group[0].path) if column == 0 else '\n'.join(str(e.path) for e in group[1:]))
                    self.table.setItem(row, column, item)
            self.table.resizeRowsToContents()
            count = sum(len(group)-1 for group in result)
            message = f'Найдено групп: {len(result)}. Лишних копий: {count}.' if result else 'Точных дубликатов не найдено.'
            self.delete_btn.setEnabled(bool(count))
        if cancelled:
            message = 'Операция остановлена. ' + message
        if errors:
            message += f' Пропущено с ошибкой: {len(errors)}.'
        self.status.setText(message)
        self.status.setToolTip('\n'.join(errors))
        self.removing = False

    def reject(self):
        if self.task:
            self.task.cancel.set()
            self.status.setText('Остановка после текущей операции…')
            return
        super().reject()

    def closeEvent(self, event):
        if self.task:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)
