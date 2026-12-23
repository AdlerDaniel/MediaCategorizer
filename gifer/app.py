from __future__ import annotations

from dataclasses import dataclass, field
from collections import deque
from pathlib import Path
import json
import os
import sys
import uuid

from PySide6.QtCore import Qt, QThread, Signal, QUrl, QTimer, QProcess
from PySide6.QtGui import QColor, QIcon, QPixmap, QFont, QDesktopServices, QShortcut, QKeySequence
from PySide6.QtWidgets import QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame, QFileDialog, QScrollArea, QProgressBar, QDialog, QGridLayout, QMessageBox

from .converter import Converter, Options, Cancelled, VIDEO_EXTENSIONS, resource_root, find_ffmpeg, ConversionError
from media_categorizer import workspace
from media_categorizer.editor_widgets import ElidedLabel, ToolSymbol
from media_categorizer.ui import ChoiceBox, IconButton, ToggleSwitch, apply_theme as apply_manager_theme
from media_categorizer.sounder_themes import COLORS as MANAGER_COLORS, THEME_NAMES


def display_name():
    return 'Гифки' if workspace.theme_path() is not None or workspace.parent_handle() else 'GIFER'

COLORS = [("violet", "Фиолетовый"), ("brown", "Коричневый"), ("tomato", "Красный"), ("blue", "Синий"), ("jade", "Зелёный"), ("amber", "Жёлтый")]


def label(text, name="", wrap=False):
    widget = QLabel(text)
    widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def button(text, callback, symbol=None, *, primary=False, compact=False):
    widget = IconButton(symbol, text, compact=compact) if symbol else QPushButton(text)
    if primary:
        widget.setProperty("primary", True)
    widget.clicked.connect(callback)
    return widget


def elided(text, name="muted"):
    widget = ElidedLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setObjectName(name)
    return widget


def size_text(size: int) -> str:
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if size < 1024 or unit == "ГБ":
            return f"{size:.1f} {unit}" if unit != "Б" else f"{size} Б"
        size /= 1024


class Settings:
    DEFAULTS = {"color": "violet", "dark": True, "fps": 15, "width": 640, "quality": "balanced", "loop": True, "auto": True, "last_dir": ""}

    def __init__(self):
        root = os.environ.get("GIFER_DATA_DIR") or str(Path(os.environ.get("LOCALAPPDATA", Path.home())) / "GIFER")
        self.path = Path(root) / "settings.json"
        self.values = dict(self.DEFAULTS)
        try:
            values = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(values, dict):
                self.values.update({k: v for k, v in values.items() if k in self.DEFAULTS})
        except (OSError, ValueError):
            pass
        if self.values["color"] not in dict(COLORS):
            self.values["color"] = "violet"
        for key, allowed in {"fps": (10, 15, 20, 24, 30), "width": (0, 320, 480, 640, 960, 1280), "quality": ("small", "balanced", "best")}.items():
            if self.values[key] not in allowed:
                self.values[key] = self.DEFAULTS[key]
        for key in ("dark", "loop", "auto"):
            if type(self.values[key]) is not bool:
                self.values[key] = self.DEFAULTS[key]
        if not isinstance(self.values["last_dir"], str):
            self.values["last_dir"] = ""

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(self.values, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, self.path)

    def options(self, trim=False):
        return Options(trim, self.values["fps"], self.values["width"], self.values["quality"], self.values["loop"])


class Toggle(ToggleSwitch):
    def __init__(self, accessible_name, checked=False):
        super().__init__()
        self.setAccessibleName(accessible_name)
        self.setFixedWidth(44)
        self.setChecked(checked)


def apply_theme(settings):
    app = QApplication.instance()
    shared = workspace.shared_theme()
    color = settings.values["color"]
    accent = {"tomato": "red", "jade": "green", "amber": "yellow"}.get(color, color)
    theme = shared or accent + ("_dark" if settings.values["dark"] else "_light")
    c = MANAGER_COLORS[theme]
    app.setProperty("workspace_theme", shared)
    apply_manager_theme(theme, "compact", True)
    app.setStyleSheet(app.styleSheet() + f"""
        QFrame#drop, QFrame#row {{ background:{c['panel']}; border:0; border-radius:10px; }}
        QFrame#drop[dragging="true"] {{ background:{c['selection']}; border:2px dashed {c['accent']}; }}
        QLabel#dropTitle {{ font-size:17px; font-weight:600; }}
        QLabel#section {{ font-size:13px; font-weight:600; }}
        QLabel#muted {{ color:{c['muted']}; }}
        QLabel#success {{ color:{c['accent']}; font-weight:600; }}
        QScrollArea#jobs, QScrollArea#jobs QWidget#list {{ background:transparent; border:0; }}
        QFrame#row QProgressBar {{ min-height:4px; max-height:4px; padding:0; background:{c['track']}; border:0; border-radius:2px; }}
        QFrame#row QProgressBar::chunk {{ background:{c['accent']}; border:0; border-radius:2px; }}
    """)


class DropZone(QFrame):
    files = Signal(list)
    browse = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("drop")
        self.setProperty("dragging", False)
        self.setAcceptDrops(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)
        layout.addStretch()
        for widget in (ToolSymbol("film"), label("Перетащите видео сюда", "dropTitle"),
                       label("MP4 · MOV · MKV · WEBM · AVI и другие", "muted"),
                       button("Выбрать видео", self.browse.emit, "folder-open", primary=True)):
            layout.addWidget(widget, alignment=Qt.AlignHCenter)
        layout.addStretch()

    def set_dragging(self, value):
        self.setProperty("dragging", value)
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()
            self.set_dragging(True)

    def dragLeaveEvent(self, event):
        self.set_dragging(False)

    def dropEvent(self, event):
        self.set_dragging(False)
        self.files.emit([url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()])
        event.acceptProposedAction()


@dataclass
class Job:
    source: Path
    options: Options
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    status: str = "pending"
    output: Path | None = None


class Worker(QThread):
    progress = Signal(str, float, str)
    result = Signal(str, str, str)

    def __init__(self, job):
        super().__init__()
        self.job = job
        self.converter = None
        self.stop_requested = False

    def cancel(self):
        self.stop_requested = True
        if self.converter:
            self.converter.cancel()

    def run(self):
        try:
            self.converter = Converter()
            if self.stop_requested:
                self.converter.cancel()
            output = self.converter.convert(self.job.source, self.job.options, lambda p, text: self.progress.emit(self.job.id, p, text))
            self.result.emit(self.job.id, "done", str(output))
        except Cancelled:
            self.result.emit(self.job.id, "cancelled", "Остановлено")
        except Exception as error:
            self.result.emit(self.job.id, "error", str(error))


class JobRow(QFrame):
    remove_requested = Signal(str)

    def __init__(self, job):
        super().__init__()
        self.job = job
        self.setObjectName("row")
        outer = QHBoxLayout(self)
        self.setFixedHeight(92)
        outer.setContentsMargins(12, 8, 12, 8)
        outer.setSpacing(12)
        self.poster = QLabel()
        self.poster.setFixedSize(84, 64)
        self.poster.setAlignment(Qt.AlignCenter)
        self.poster.setText(job.source.suffix[1:].upper())
        outer.addWidget(self.poster)
        words = QVBoxLayout()
        words.setSpacing(3)
        file = elided(job.source.name, "section")
        file.setToolTip(str(job.source))
        words.addWidget(file)
        width = f"до {job.options.width} px" if job.options.width else "исходный размер"
        trim = "первые 15 с" if job.options.trim else "всё видео"
        self.detail = elided(f"{job.source.suffix[1:].upper()} → GIF  ·  {job.options.fps} кадр/с  ·  {width}  ·  {trim}")
        words.addWidget(self.detail)
        self.state = elided("В очереди")
        words.addWidget(self.state)
        self.progress = QProgressBar()
        policy = self.progress.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.progress.setSizePolicy(policy)
        self.progress.setFixedHeight(4)
        self.progress.hide()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress.setValue(0)
        words.addWidget(self.progress)
        outer.addLayout(words, 1)
        self.action = button("Убрать из очереди", self.action_clicked, "x", compact=True)
        outer.addWidget(self.action)

    def set_action(self, symbol, hint):
        self.action.icon_name = symbol
        self.action.setAccessibleName(hint)
        self.action.setToolTip(hint)
        self.action.refresh_icon()

    def action_clicked(self):
        if self.job.output:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.job.output.parent)))
        else:
            self.remove_requested.emit(self.job.id)

    def update_progress(self, value, text):
        self.progress.setVisible(0 < value < 1)
        self.progress.setValue(int(value * 1000))
        self.state.setText(f"{text} · {int(value * 100)}%")


class SettingsDialog(QDialog):
    def __init__(self, settings, parent):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle(f"Настройки · {display_name()}")
        self.setObjectName("workspaceSettings")
        self.setMinimumWidth(490)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(8)
        heading = QHBoxLayout()
        heading.addWidget(ToolSymbol("settings"))
        heading.addWidget(label("Настройки", "dropTitle"), 1)
        layout.addLayout(heading)
        if workspace.theme_path() is not None:
            layout.addWidget(label("Оформление всех вкладок", "section"))
            self.shared_choice = ChoiceBox()
            self.shared_choice.setAccessibleName("Общая тема")
            for identifier, name in THEME_NAMES.items():
                swatch = QPixmap(16, 16)
                swatch.fill(QColor(MANAGER_COLORS[identifier]['accent']))
                self.shared_choice.addItem(QIcon(swatch), name, identifier)
            self.refresh_shared_choice()
            self.shared_choice.currentIndexChanged.connect(self.change_shared_theme)
            workspace.watch_theme(self, self.shared_choice.currentData, lambda _: self.refresh_shared_choice())
            layout.addWidget(self.shared_choice)
        else:
            self.add_standalone_theme(layout, settings)
        layout.addWidget(label("Параметры новых GIF", "section"))
        self.add_combo(layout, "Частота кадров", "fps", [(f"{x} кадр/с", x) for x in (10, 15, 20, 24, 30)])
        self.add_combo(layout, "Максимальная ширина", "width", [(f"{x} px", x) for x in (320, 480, 640, 960, 1280)] + [("Исходный размер", 0)])
        self.add_combo(layout, "Палитра и сжатие", "quality", [("Меньше размер · 128 цветов", "small"), ("Баланс · 256 цветов", "balanced"), ("Качество · 256 цветов", "best")])
        self.add_toggle(layout, "Бесконечное повторение GIF", "loop")
        self.add_toggle(layout, "Начинать после добавления видео", "auto")
        layout.addWidget(label("GIF сохраняется рядом с исходным видео. Параметры применяются к новым файлам в очереди.", "muted", True))
        layout.addWidget(button("Готово", self.accept, "check", primary=True), alignment=Qt.AlignRight)

    def refresh_shared_choice(self):
        self.shared_choice.blockSignals(True)
        self.shared_choice.setCurrentIndex(self.shared_choice.findData(workspace.shared_theme()))
        self.shared_choice.blockSignals(False)

    def change_shared_theme(self, _):
        try:
            workspace.save_shared_theme(self.shared_choice.currentData())
        except OSError as error:
            QMessageBox.warning(self, 'Оформление', 'Не удалось сохранить общую тему.\n' + str(error))
            self.refresh_shared_choice()
            return
        apply_theme(self.settings)

    def add_standalone_theme(self, layout, settings):
        layout.addWidget(label("Оформление", "section"))
        self.theme_buttons = {}
        grid = QGridLayout()
        for index, (key, text) in enumerate(COLORS):
            choice = button(text, lambda checked=False, key=key: self.set_color(key))
            choice.setCheckable(True)
            swatch = QPixmap(16, 16)
            swatch.fill(QColor({"violet":"#6e56cf", "brown":"#ad7f58", "tomato":"#e54d2e", "blue":"#0090ff", "jade":"#29a383", "amber":"#ffc53d"}[key]))
            choice.setIcon(QIcon(swatch))
            choice.setChecked(settings.values["color"] == key)
            choice.setAccessibleName(f"Цвет темы: {text}")
            grid.addWidget(choice, index // 3, index % 3)
            self.theme_buttons[key] = choice
        layout.addLayout(grid)
        self.add_toggle(layout, "Тёмная тема", "dark", True)

    def update_value(self, key, value, theme=False):
        self.settings.values[key] = value
        try:
            self.settings.save()
        except OSError:
            QMessageBox.warning(self, "Настройки", "Настройки применены, но их не удалось сохранить на диск.")
        if theme:
            apply_theme(self.settings)
        self.parent().update_summary()

    def set_color(self, key):
        self.update_value("color", key, True)
        for color, choice in self.theme_buttons.items():
            choice.setChecked(color == key)

    def add_toggle(self, layout, text, key, theme=False):
        row = QHBoxLayout()
        row.addWidget(label(text), 1)
        toggle = Toggle(text, self.settings.values[key])
        toggle.toggled.connect(lambda value: self.update_value(key, value, theme))
        row.addWidget(toggle)
        layout.addLayout(row)

    def add_combo(self, layout, text, key, choices):
        row = QHBoxLayout()
        row.addWidget(label(text), 1)
        combo = ChoiceBox()
        combo.setMinimumWidth(238)
        combo.setAccessibleName(text)
        for caption, value in choices:
            combo.addItem(caption, value)
        combo.setCurrentIndex(combo.findData(self.settings.values[key]))
        combo.currentIndexChanged.connect(lambda _: self.update_value(key, combo.currentData()))
        row.addWidget(combo)
        layout.addLayout(row)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = Settings()
        self.jobs: list[Job] = []
        self.rows: dict[str, JobRow] = {}
        self.worker: Worker | None = None
        self.paused = False
        self.setWindowTitle(display_name())
        self.resize(960, 800)
        self.setMinimumSize(610, 380)
        self.posters = QProcess(self)
        self.poster_queue = deque()
        self.poster_id = None
        self.poster_timeout = QTimer(self, singleShot=True, interval=30000)
        self.poster_timeout.timeout.connect(self.posters.kill)
        self.posters.finished.connect(self.finish_poster)
        self.posters.errorOccurred.connect(self.poster_error)
        self.setAcceptDrops(True)
        icon = resource_root() / "assets" / "app-icon.png"
        if icon.exists():
            self.setWindowIcon(QIcon(str(icon)))
        page = QWidget()
        page.setObjectName("commandRail")
        self.setCentralWidget(page)
        page.setFocusPolicy(Qt.ClickFocus)
        page.setFocus()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 10, 14, 12)
        layout.setSpacing(10)
        header = QHBoxLayout()
        header.addWidget(ToolSymbol("film"))
        header.addWidget(label("Видео в GIF", "dropTitle"))
        self.queue_title = elided("")
        header.addWidget(self.queue_title, 1)
        self.add_button = button("Добавить видео", self.browse, "plus")
        header.addWidget(self.add_button)
        header.addWidget(button("Настройки", self.open_settings, "settings"))
        layout.addLayout(header)

        options = QHBoxLayout()
        self.trim = ToggleSwitch("Первые 15 секунд")
        self.trim.setToolTip("Применяется к новым видео в очереди")
        options.addWidget(self.trim)
        self.summary = elided("")
        options.addWidget(self.summary, 1)
        self.clear_button = button("Убрать завершённые", self.clear_finished, "check")
        options.addWidget(self.clear_button)
        layout.addLayout(options)

        self.drop = DropZone()
        self.drop.files.connect(self.add_files)
        self.drop.browse.connect(self.browse)
        layout.addWidget(self.drop, 1)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("jobs")
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.NoFrame)
        container = QWidget()
        container.setObjectName("list")
        self.queue_layout = QVBoxLayout(container)
        self.queue_layout.setContentsMargins(0, 0, 0, 0)
        self.queue_layout.setSpacing(8)
        self.queue_layout.addStretch(1)
        self.scroll.setWidget(container)
        layout.addWidget(self.scroll, 1)
        footer = QHBoxLayout()
        self.message = elided("GIF сохраняются рядом с исходными видео")
        self.message.setMinimumHeight(34)
        footer.addWidget(self.message, 1)
        self.stop_button = button("Остановить", self.stop, "x")
        self.start_button = button("Конвертировать", self.start_queue, "play", primary=True)
        footer.addWidget(self.stop_button)
        footer.addWidget(self.start_button)
        layout.addLayout(footer)
        QShortcut(QKeySequence("Ctrl+O"), self, activated=self.browse)
        QShortcut(QKeySequence("Ctrl+,"), self, activated=self.open_settings)
        apply_theme(self.settings)
        self.update_summary()
        self.update_controls()

    def update_summary(self):
        v = self.settings.values
        width = f"до {v['width']} px" if v['width'] else "оригинал"
        mode = "автозапуск" if v["auto"] else "вручную"
        self.summary.setText(f"{v['fps']} кадр/с  ·  {width}  ·  {mode}")
        self.summary.setToolTip("Для новых GIF — " + self.summary.text())

    def open_settings(self):
        dialog = SettingsDialog(self.settings, self)
        QTimer.singleShot(0, lambda: apply_theme(self.settings))
        dialog.exec()
        if self.settings.values["auto"] and not self.paused:
            self.start_queue()

    def browse(self):
        pattern = " ".join(f"*{x}" for x in sorted(VIDEO_EXTENSIONS))
        files, _ = QFileDialog.getOpenFileNames(self, "Выберите видео", self.settings.values["last_dir"], f"Видео ({pattern});;Все файлы (*)")
        if files:
            self.settings.values["last_dir"] = str(Path(files[0]).parent)
            try:
                self.settings.save()
            except OSError:
                pass
            self.add_files(files)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.add_files([url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()])
        event.acceptProposedAction()

    def next_poster(self):
        # One bounded decoder, no temporary files and no work on the UI thread.
        if self.poster_id is not None:
            return
        while self.poster_queue:
            job_id, self.poster_at = self.poster_queue.popleft()
            if job_id not in self.rows:
                continue
            try:
                ffmpeg = find_ffmpeg()
            except ConversionError:
                self.poster_queue.clear()
                return
            self.poster_id = job_id
            source = self.rows[job_id].job.source
            self.poster_timeout.start()
            self.posters.start(str(ffmpeg), [
                "-nostdin", "-v", "error", "-threads", "2", "-protocol_whitelist", "file",
                "-ss", self.poster_at, "-i", str(source), "-map", "0:V:0", "-frames:v", "1", "-an", "-sn",
                "-vf", "scale=168:128:force_original_aspect_ratio=decrease:reset_sar=1",
                "-pix_fmt", "bgr24", "-threads:v", "1", "-c:v", "bmp", "-f", "image2pipe", "pipe:1"])
            break

    def poster_error(self, error):
        if error == QProcess.FailedToStart:
            self.finish_poster()

    def finish_poster(self):
        self.poster_timeout.stop()
        job_id, self.poster_id = self.poster_id, None
        row = self.rows.get(job_id)
        data = self.posters.readAllStandardOutput()
        self.posters.readAllStandardError()
        image = QPixmap()
        if row and image.loadFromData(data, "BMP"):
            ratio = row.devicePixelRatioF()
            image = image.scaled(row.poster.size() * ratio, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            image.setDevicePixelRatio(ratio)
            row.poster.setPixmap(image)
        elif row and self.poster_at != "0" and self.posters.exitStatus() == QProcess.NormalExit and self.posters.exitCode() == 0:
            # Clips shorter than one second may finish without a frame.
            self.poster_queue.appendleft((job_id, "0"))
        QTimer.singleShot(0, self.next_poster)

    def add_files(self, files):
        existing = {os.path.normcase(str(job.source)) for job in self.jobs}
        skipped = []
        count = 0
        for name in files:
            path = Path(name).resolve()
            if not path.is_file() or path.suffix.lower() not in VIDEO_EXTENSIONS:
                skipped.append(path.name)
                continue
            key = os.path.normcase(str(path))
            if key in existing:
                continue
            existing.add(key)
            job = Job(path, self.settings.options(self.trim.isChecked()))
            self.jobs.append(job)
            row = JobRow(job)
            row.remove_requested.connect(self.remove_job)
            self.rows[job.id] = row
            self.poster_queue.append((job.id, "1"))
            self.queue_layout.insertWidget(self.queue_layout.count() - 1, row)
            count += 1
        self.next_poster()
        if skipped:
            self.message.setText("Пропущены папки или неподдерживаемые файлы: " + ", ".join(skipped[:3]))
        elif count:
            self.message.setText("GIF сохраняются рядом с исходными видео")
        self.update_controls()
        if count and self.settings.values["auto"]:
            self.paused = False
            QTimer.singleShot(0, self.start_next)

    def start_queue(self):
        self.paused = False
        self.message.setText("GIF сохраняются рядом с исходными видео")
        self.start_next()

    def start_next(self):
        if self.worker is not None or self.paused:
            return
        job = next((job for job in self.jobs if job.status == "pending"), None)
        if job is None:
            self.update_controls()
            return
        job.status = "active"
        self.rows[job.id].action.setEnabled(False)
        self.rows[job.id].state.setText("Подготовка…")
        self.worker = Worker(job)
        self.worker.progress.connect(self.on_progress)
        self.worker.result.connect(self.on_result)
        self.worker.finished.connect(self.worker_finished)
        self.worker.start()
        self.update_controls()

    def on_progress(self, job_id, value, text):
        if job_id in self.rows:
            self.rows[job_id].update_progress(value, text)

    def on_result(self, job_id, status, detail):
        row = self.rows.get(job_id)
        if not row:
            return
        job = row.job
        job.status = status
        row.progress.hide()
        row.action.setEnabled(True)
        if status == "done":
            job.output = Path(detail)
            row.progress.setValue(1000)
            row.state.setText(f"Готово · {job.output.name} · {size_text(job.output.stat().st_size)}")
            row.state.setToolTip(str(job.output))
            row.set_action("folder-open", "Открыть папку")
            row.state.setObjectName("success")
            row.state.style().polish(row.state)
        elif status == "cancelled":
            row.state.setText("Остановлено · исходное видео сохранено")
        else:
            row.state.setText("Ошибка конвертации · подробности справа")
            row.state.setToolTip(detail)
            row.set_action("info", "Причина ошибки")
            row.action.clicked.disconnect()
            row.action.clicked.connect(lambda checked=False, detail=detail: QMessageBox.warning(self, "Не удалось создать GIF", detail))
        self.update_controls()

    def worker_finished(self):
        worker = self.worker
        self.worker = None
        if worker:
            worker.deleteLater()
        self.update_controls()
        QTimer.singleShot(0, self.start_next)

    def stop(self):
        self.paused = True
        if self.worker:
            self.worker.cancel()
        self.message.setText("Конвертация остановлена. Оставшуюся очередь можно запустить снова.")
        self.update_controls()

    def remove_job(self, job_id):
        row = self.rows.get(job_id)
        if row and row.job.status != "active":
            self.jobs.remove(row.job)
            del self.rows[job_id]
            self.queue_layout.removeWidget(row)
            row.deleteLater()
            self.update_controls()

    def clear_finished(self):
        for job in list(self.jobs):
            if job.status not in ("active", "pending"):
                self.remove_job(job.id)

    def update_controls(self):
        active = self.worker is not None
        pending = sum(job.status == "pending" for job in self.jobs)
        done = sum(job.status == "done" for job in self.jobs)
        self.queue_title.setText(f"Готово {done} из {len(self.jobs)}" if self.jobs else "")
        self.scroll.setVisible(bool(self.jobs))
        self.drop.setVisible(not self.jobs)
        self.add_button.setVisible(bool(self.jobs))
        self.start_button.setVisible(not active and bool(pending))
        self.stop_button.setVisible(active)
        self.clear_button.setVisible(any(job.status not in ("pending", "active") for job in self.jobs))
        self.start_button.setEnabled(bool(pending) and not active)
        self.start_button.setText("Продолжить" if self.paused else "Конвертировать")
        self.start_button.setAccessibleName(self.start_button.text())
        self.start_button.setToolTip(self.start_button.text())
        self.stop_button.setEnabled(active and not self.paused)

    def closeEvent(self, event):
        from media_categorizer import workspace
        if self.worker is not None and self.worker.isRunning():
            answer = QMessageBox.question(self, f"Закрыть «{display_name()}»?", "Видео ещё конвертируется. Остановить конвертацию и закрыть вкладку?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                workspace.notify(workspace.CLOSE_VETO)
                return
            self.paused = True
            self.worker.cancel()
            if not self.worker.wait(5000):
                event.ignore()
                workspace.notify(workspace.CLOSE_VETO)
                return
        self.poster_queue.clear()
        self.poster_id = None
        if self.posters.state() != QProcess.NotRunning:
            self.posters.kill()
            self.posters.waitForFinished(1500)
        event.accept()
        workspace.closed(self)


def run_embedded(app):
    app.setApplicationName(display_name())
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))
    window = MainWindow()
    workspace.watch_theme(window, lambda: app.property('workspace_theme'),
                          lambda _: apply_theme(window.settings))
    workspace.show_workspace(window)
    return app.exec()


def main():
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DEJIUPUYM.GIFER.1")
        except (OSError, AttributeError):
            pass
    app = QApplication(sys.argv)
    app.setApplicationName("GIFER")
    app.setOrganizationName("GIFER")
    app.setApplicationVersion("1.0.0")
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))
    window = MainWindow()
    window.show()
    QTimer.singleShot(0, lambda: apply_theme(window.settings))
    paths = [arg for arg in sys.argv[1:] if Path(arg).is_file()]
    if paths:
        QTimer.singleShot(0, lambda: window.add_files(paths))
    return app.exec()
