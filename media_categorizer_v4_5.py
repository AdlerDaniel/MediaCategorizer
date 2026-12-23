# Configure storage before importing native libraries or starting child processes.
if __name__ == '__main__':
    import sys as _startup_sys
    from media_categorizer.storage import configure as _configure_storage
    _storage_error = None
    try:
        _storage = _configure_storage(migrate='--workspace-gifer' not in _startup_sys.argv, verification=any(
            arg in ('--verify-mpv', '--verify-photo', '--verify-photo-tools', '--verify-video', '--verify-storage', '--verify-rename', '--verify-audio') for arg in _startup_sys.argv[1:]))
    except (OSError, ValueError) as _error:
        _storage_error = str(_error)

import csv
import math
import hashlib
import json
import sys
import uuid
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, QTimer, QUrl, Signal, QFile, QEvent, QSignalBlocker
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QIcon,
    QColor,
    QImage,
    QImageReader,
    QKeySequence,
    QPainter,
    QPixmap,
    QTransform,
)
from PySide6.QtMultimedia import QAudioOutput, QMediaMetaData, QMediaPlayer, QVideoFrame, QVideoSink, QtVideo, QMediaDevices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QColorDialog,
    QInputDialog,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QKeySequenceEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSplitter,
    QStackedLayout,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from media_categorizer.constants import (
    APP_NAME, IMAGE_EXTENSIONS, VIDEO_EXTENSIONS, SUPPORTED_EXTENSIONS,
    ACTION_LABELS, ACTIONS_WITH_DESTINATION,
    DEFAULT_TEMPLATE, TEMPLATE_PRESETS, IMAGE_PRELOAD_FORWARD, IMAGE_PRELOAD_BACKWARD,
    IMAGE_CACHE_MAX_ITEMS, IMAGE_CACHE_MAX_BYTES, VIDEO_SLOT_COUNT,
    VIDEO_PRELOAD_COUNT, VIDEO_SCAN_AHEAD,
)
from media_categorizer.settings import load_settings, save_settings, log_path, normalize_categories, migrate_video_preview_policy
from media_categorizer.naming import safe_filename, sanitize_category, filter_duplicate_tags, render_rename
from media_categorizer.file_operations import FileReservations, perform_file_operation, rename_no_replace, rename_after_release, file_state, remove_unchanged_copy
from media_categorizer.image_io import read_image
from media_categorizer.format_conversion import needs_conversion, perform_converted_operation, restore_converted
from media_categorizer.settings import app_config_dir
from media_categorizer.viewer import ImageCanvas, MediaViewport, VideoCanvas, VideoViewport


from media_categorizer import workspace
from media_categorizer.photo_editor import PhotoEditor, MirrorPhotoTask
from media_categorizer.video_editor import VideoEditor
from media_categorizer.video_audio import WaveformTask, RemoveAudioTask
from media_categorizer.playback import PreviewSeeker, select_playable_audio
from media_categorizer.folder_loading import FolderLoadTask
from media_categorizer.preview_cache import PreviewCache, cache_key, cached_preview
from media_categorizer.preview_720 import PreviewFrames, scale_frame
from media_categorizer.audio_widgets import WaveformWidget, RenderProgress
from media_categorizer.video_export import signature as video_signature
from media_categorizer.category_sets import CategorySets, validate_tab_name
from media_categorizer.mpv_player import AVAILABLE as USE_MPV, MpvPlayer, PreloadBudget
from media_categorizer.volume_boost import PlaybackBoost, prepare_audio_math
from media_categorizer.modern_controls import VolumeControl, AppSettingsDialog, SettingsBackdrop
from media_categorizer.sounder_themes import normalize_theme
from media_categorizer.category_tabs import CategoryTabs
from media_categorizer.duplicate_cleanup import DuplicateCleanupDialog
from media_categorizer.category_widgets import CategoryButton, CategoryStrip, CategoryScrollArea
from media_categorizer.editor_widgets import ElidedLabel, EditorLayer, MediaPathLabel
from media_categorizer.ui import IconButton, ToggleSwitch, apply_theme, icon, COLORS, THEME_NAMES, is_light_theme, ui_scale

RESERVED_SHORTCUTS = {
    QKeySequence(Qt.Key_Right).toString(QKeySequence.PortableText),
    QKeySequence(Qt.Key_Left).toString(QKeySequence.PortableText),
    QKeySequence("Ctrl+Z").toString(QKeySequence.PortableText),
    QKeySequence("Enter").toString(QKeySequence.PortableText),
    QKeySequence("Return").toString(QKeySequence.PortableText),
    QKeySequence("Space").toString(QKeySequence.PortableText),
    QKeySequence("F11").toString(QKeySequence.PortableText),
    QKeySequence("Esc").toString(QKeySequence.PortableText),
    QKeySequence("Ctrl+Left").toString(QKeySequence.PortableText),
    QKeySequence("Ctrl+Right").toString(QKeySequence.PortableText),
    QKeySequence("Alt+Left").toString(QKeySequence.PortableText),
    QKeySequence("Alt+Right").toString(QKeySequence.PortableText),
    QKeySequence("Ctrl++").toString(QKeySequence.PortableText),
    QKeySequence("Ctrl+=").toString(QKeySequence.PortableText),
    QKeySequence("Ctrl+-").toString(QKeySequence.PortableText),
    QKeySequence("Ctrl+0").toString(QKeySequence.PortableText),
    QKeySequence(Qt.Key_Delete).toString(QKeySequence.PortableText),
}


def read_oriented_image(path: Path) -> QImage:
    return read_image(path)


def rotation_degrees(rotation) -> int:
    if rotation is None:
        return 0
    try:
        value = int(rotation.value)
        if value in (0, 90, 180, 270):
            return value
    except Exception:
        pass
    text = str(getattr(rotation, "name", None) or rotation)
    if "270" in text:
        return 270
    if "180" in text:
        return 180
    if "90" in text:
        return 90
    return 0


def set_video_frame_rotation(frame: QVideoFrame, degrees: int) -> bool:
    """Set presentation rotation without touching/decompressing the pixel buffer."""
    degrees = int(degrees or 0) % 360
    if degrees not in (0, 90, 180, 270):
        degrees = (round(degrees / 90) * 90) % 360

    try:
        mapping = {
            0: QtVideo.Rotation.None_,
            90: QtVideo.Rotation.Clockwise90,
            180: QtVideo.Rotation.Clockwise180,
            270: QtVideo.Rotation.Clockwise270,
        }
        frame.setRotation(mapping[degrees])
        return True
    except Exception:
        pass

    # Compatibility fallback for older Qt/PySide builds.
    try:
        enum_cls = QVideoFrame.RotationAngle
        mapping = {
            0: enum_cls.Rotation0,
            90: enum_cls.Rotation90,
            180: enum_cls.Rotation180,
            270: enum_cls.Rotation270,
        }
        frame.setRotationAngle(mapping[degrees])
        return True
    except Exception:
        return False


def rotate_and_mirror(image: QImage, degrees: int, mirrored: bool) -> QImage:
    if image.isNull():
        return image
    if degrees % 360:
        transform = QTransform()
        transform.rotate(degrees % 360)
        image = image.transformed(transform, Qt.SmoothTransformation)
    if mirrored:
        image = image.mirrored(True, False)
    return image


def oriented_video_frame_image(frame) -> QImage:
    try:
        image = frame.toImage()
    except Exception:
        return QImage()
    if image.isNull():
        return image

    # Qt toImage applies surface rotation/mirroring; only frame metadata remains.
    try:
        if hasattr(frame, "rotation"):
            frame_rotation = rotation_degrees(frame.rotation())
        elif hasattr(frame, "rotationAngle"):
            frame_rotation = rotation_degrees(frame.rotationAngle())
        else:
            frame_rotation = 0
        frame_mirror = bool(frame.mirrored()) if hasattr(frame, "mirrored") else False
        image = rotate_and_mirror(image, frame_rotation, frame_mirror)
    except Exception:
        pass

    return image


def format_millis(ms: int) -> str:
    ms = max(0, int(ms or 0))
    seconds = ms // 1000
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    if hours:
        return f"{hours:d}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


def human_size(value: int) -> str:
    value = max(0, int(value or 0))
    units = ["Б", "КБ", "МБ", "ГБ", "ТБ"]
    size = float(value)
    for unit in units:
        if size < 1024 or unit == units[-1]:
            return f"{size:.0f} {unit}" if unit == "Б" else f"{size:.2f} {unit}"
        size /= 1024.0
    return f"{value} Б"


def file_sha256(path: Path, chunk_size=8 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def difference_hash(path: Path) -> int | None:
    image = read_oriented_image(path)
    if image.isNull():
        return None
    image = image.convertToFormat(QImage.Format.Format_Grayscale8).scaled(
        9, 8, Qt.IgnoreAspectRatio, Qt.SmoothTransformation
    )
    value = 0
    bit = 0
    for y in range(8):
        for x in range(8):
            left = image.pixelColor(x, y).value()
            right = image.pixelColor(x + 1, y).value()
            if left > right:
                value |= 1 << bit
            bit += 1
    return value


def hamming_distance(a: int, b: int) -> int:
    return int(a ^ b).bit_count()



class ImageLoadSignals(QObject):
    loaded = Signal(str, QImage, int)


class ImageLoadTask(QRunnable):
    def __init__(self, path: Path, revision=0):
        super().__init__()
        self.path = Path(path)
        self.revision = revision
        self.signals = ImageLoadSignals()

    def run(self):
        self.state = None
        try:
            self.state = file_state(self.path)
            image = read_oriented_image(self.path)
            if self.state != file_state(self.path):
                image = QImage()
        except OSError:
            image = QImage()
        self.signals.loaded.emit(str(self.path), image, self.revision)


class DestinationEditor(QWidget):
    def __init__(self, value="", parent=None):
        super().__init__(parent)
        self.edit = QLineEdit(value)
        self.button = IconButton('folder-open', 'Выбрать папку назначения', compact=True)
        self.button.clicked.connect(self.browse)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(self.edit, 1)
        layout.addWidget(self.button)

    def browse(self):
        start = self.edit.text().strip() or str(Path.home())
        folder = QFileDialog.getExistingDirectory(self, "Папка назначения", start)
        if folder:
            self.edit.setText(folder)

    def text(self):
        return self.edit.text().strip()


class CategoriesDialog(QDialog):
    def __init__(self, categories, parent=None, tab_name=None, existing_names=()):
        super().__init__(parent)
        self.existing_names = existing_names
        self.name_edit = None
        self.setWindowTitle("Категории вкладки" if tab_name is not None else "Категории, клавиши и действия")
        self.resize(1160, 600)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels([
            "Категория", "Горячая клавиша", "Действие", "Папка назначения", "Цвет", "Иконка"
        ])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(round(44 * ui_scale()))
        self.table.setSelectionBehavior(QTableWidget.SelectRows)

        add_button = IconButton("plus", "Добавить категорию")
        delete_button = IconButton("trash-2", "Удалить")
        up_button = QPushButton("Выше")
        down_button = QPushButton("Ниже")
        save_button = IconButton("check", "Сохранить")
        save_button.setProperty("primary", True)
        cancel_button = IconButton("x", "Отмена")

        add_button.clicked.connect(lambda: self.add_row())
        delete_button.clicked.connect(self.delete_row)
        up_button.clicked.connect(lambda: self.move_row(-1))
        down_button.clicked.connect(lambda: self.move_row(1))
        save_button.clicked.connect(self.try_accept)
        cancel_button.clicked.connect(self.reject)

        controls = QHBoxLayout()
        controls.addWidget(add_button)
        controls.addWidget(delete_button)
        controls.addWidget(up_button)
        controls.addWidget(down_button)
        controls.addStretch()
        controls.addWidget(cancel_button)
        controls.addWidget(save_button)

        info = QLabel(
            "Для «Переименовать» папка не нужна. Для перемещения/копирования укажите папку. "
            "В режиме нескольких тегов выбранные категории должны иметь одинаковое действие и папку назначения."
        )
        info.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addWidget(info)
        layout.addWidget(self.table)
        layout.addLayout(controls)
        if tab_name is not None:
            title_row = QHBoxLayout()
            title_row.addWidget(QLabel('Название вкладки'))
            self.name_edit = QLineEdit(tab_name)
            self.name_edit.setMaxLength(80)
            self.name_edit.setPlaceholderText('Например: Работа, Личное, Путешествия')
            self.name_edit.setAccessibleName('Название вкладки с категориями')
            title_row.addWidget(self.name_edit, 1)
            layout.insertLayout(0, title_row)
            save_button.setText('Сохранить вкладку')
            save_button.setAccessibleName('Сохранить вкладку')
            self.name_edit.selectAll()
            self.name_edit.setFocus()
        self.set_categories(categories)

    def result_name(self):
        return self.name_edit.text().strip() if self.name_edit is not None else ''

    def set_categories(self, categories):
        self.table.setRowCount(0)
        for item in categories:
            self.add_row(
                item.get("name", ""),
                item.get("shortcut", ""),
                item.get("action", "rename"),
                item.get("destination", ""),
                item.get("color", "auto"), item.get("icon", "tags"),
            )

    def add_row(self, name="", shortcut="", action="rename", destination="", color="auto", icon_name="tags"):
        row = self.table.rowCount()
        self.table.insertRow(row)
        name_item = QTableWidgetItem(name)
        self.table.setItem(row, 0, name_item)

        shortcut_editor = QKeySequenceEdit(QKeySequence(shortcut))
        shortcut_editor.setClearButtonEnabled(True)
        self.table.setCellWidget(row, 1, shortcut_editor)

        action_combo = QComboBox()
        for action_id, label in ACTION_LABELS.items():
            action_combo.addItem(label, action_id)
        selected = action_combo.findData(action)
        action_combo.setCurrentIndex(max(0, selected))
        self.table.setCellWidget(row, 2, action_combo)

        dest_editor = DestinationEditor(destination)
        self.table.setCellWidget(row, 3, dest_editor)
        action_combo.currentIndexChanged.connect(
            lambda _=0, combo=action_combo, editor=dest_editor: self._sync_destination_enabled(combo, editor)
        )
        self._sync_destination_enabled(action_combo, dest_editor)

        color_button = QPushButton('Цвет')
        color_button.setProperty('categoryColor', color)
        display_color = COLORS[QApplication.instance().property('theme') or 'dark']['accent'] if color == 'auto' else color
        color_button.setStyleSheet(f'border-bottom: 4px solid {display_color};')
        def choose_color():
            chosen = QColorDialog.getColor(QColor(COLORS[QApplication.instance().property('theme') or 'dark']['accent'] if color_button.property('categoryColor') == 'auto' else color_button.property('categoryColor')), self)
            if chosen.isValid():
                color_button.setProperty('categoryColor', chosen.name())
                color_button.setStyleSheet(f'border-bottom: 4px solid {chosen.name()};')
        def use_theme_color():
            color_button.setProperty('categoryColor', 'auto')
            color_button.setStyleSheet('border-bottom: 4px solid ' + COLORS[QApplication.instance().property('theme') or 'dark']['accent'] + ';')
        color_menu = QMenu(color_button)
        color_menu.addAction('Цвет темы').triggered.connect(use_theme_color)
        color_menu.addAction('Выбрать цвет…').triggered.connect(choose_color)
        color_button.setMenu(color_menu)
        self.table.setCellWidget(row, 4, color_button)
        icons = QComboBox()
        for label, value in [('Тег','tags'), ('Галочка','check'), ('Видео','film'), ('Фото','images'), ('Папка','folder-open'), ('Информация','info'), ('Изменить','pencil')]:
            icons.addItem(label, value)
        icons.setCurrentIndex(max(0, icons.findData(icon_name)))
        self.table.setCellWidget(row, 5, icons)
        self.table.setCurrentCell(row, 0)
        if not name:
            self.table.editItem(name_item)

    def _sync_destination_enabled(self, combo, editor):
        editor.setEnabled(combo.currentData() in ACTIONS_WITH_DESTINATION)

    def delete_row(self):
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)

    def snapshot(self):
        data = []
        for row in range(self.table.rowCount()):
            name_item = self.table.item(row, 0)
            shortcut_editor = self.table.cellWidget(row, 1)
            action_combo = self.table.cellWidget(row, 2)
            dest_editor = self.table.cellWidget(row, 3)
            name = name_item.text().strip() if name_item else ""
            shortcut = shortcut_editor.keySequence().toString(QKeySequence.PortableText)
            action = action_combo.currentData() if isinstance(action_combo, QComboBox) else "rename"
            destination = dest_editor.text() if isinstance(dest_editor, DestinationEditor) else ""
            data.append({
                "name": name,
                "shortcut": shortcut,
                "action": action,
                "destination": destination,
                "color": self.table.cellWidget(row, 4).property("categoryColor"),
                "icon": self.table.cellWidget(row, 5).currentData(),
            })
        return data

    def move_row(self, delta):
        row = self.table.currentRow()
        target = row + delta
        if row < 0 or target < 0 or target >= self.table.rowCount():
            return
        data = self.snapshot()
        data[row], data[target] = data[target], data[row]
        self.set_categories(data)
        self.table.setCurrentCell(target, 0)

    def try_accept(self):
        if self.name_edit is not None:
            try:
                validate_tab_name(self.result_name(), self.existing_names)
            except ValueError as exc:
                QMessageBox.warning(self, APP_NAME, str(exc))
                self.name_edit.setFocus()
                return
        categories = self.snapshot()
        cleaned = []
        names = set()
        shortcuts = set()
        for item in categories:
            name = item["name"].strip()
            shortcut = QKeySequence(item["shortcut"]).toString(QKeySequence.PortableText)
            action = item["action"] if item["action"] in ACTION_LABELS else "rename"
            destination = item["destination"].strip()

            if not name:
                QMessageBox.warning(self, APP_NAME, "Название категории не может быть пустым.")
                return
            if name.casefold() in names:
                QMessageBox.warning(self, APP_NAME, f"Категория «{name}» указана дважды.")
                return
            names.add(name.casefold())

            if shortcut:
                if shortcut in RESERVED_SHORTCUTS:
                    QMessageBox.warning(self, APP_NAME, f"Клавиша «{shortcut}» зарезервирована интерфейсом.")
                    return
                if shortcut in shortcuts:
                    QMessageBox.warning(self, APP_NAME, f"Клавиша «{shortcut}» назначена двум категориям.")
                    return
                shortcuts.add(shortcut)

            if action in ACTIONS_WITH_DESTINATION and not destination:
                QMessageBox.warning(
                    self,
                    APP_NAME,
                    f"Для категории «{name}» с действием «{ACTION_LABELS[action]}» нужна папка назначения.",
                )
                return

            cleaned.append({
                "name": name,
                "shortcut": shortcut,
                "action": action,
                "destination": destination,
                "color": item.get("color", "auto"),
                "icon": item.get("icon", "tags"),
            })

        if not cleaned:
            QMessageBox.warning(self, APP_NAME, "Нужна хотя бы одна категория.")
            return
        self._cleaned = cleaned
        self.accept()

    def result_categories(self):
        return getattr(self, "_cleaned", self.snapshot())


class ThumbnailSignals(QObject):
    loaded = Signal(str, QImage, int)


class ThumbnailTask(QRunnable):
    def __init__(self, path: Path, size=QSize(160, 96), revision=0):
        super().__init__()
        self.path = Path(path)
        self.size = QSize(size)
        self.revision = revision
        self.signals = ThumbnailSignals()

    def run(self):
        image = QImage()
        if self.path.exists() and self.path.suffix.lower() in IMAGE_EXTENSIONS:
            image = read_image(self.path,QSize(self.size.width()*2,self.size.height()*2))
        self.signals.loaded.emit(str(self.path), image, self.revision)


class FileOperationSignals(QObject):
    progress = Signal(str, object, object)
    finished = Signal(str, bool, str, str)


class FileOperationTask(QRunnable):
    def __init__(self, op_id: str, kind: str, source: Path, target: Path, backup_dir=None):
        super().__init__()
        self.op_id = op_id
        self.kind = kind
        self.source = Path(source)
        self.target = Path(target)
        self.signals = FileOperationSignals()
        self.receipt = {}
        self.backup_dir = backup_dir

    def run(self):
        try:
            progress = lambda copied,total: self.signals.progress.emit(self.op_id,copied,total)
            if needs_conversion(self.source,self.target):
                perform_converted_operation(self.kind,self.source,self.target,progress,self.receipt,self.backup_dir)
            elif self.kind == 'rename':
                rename_after_release(self.source, self.target)
                self.receipt['result_state'] = file_state(self.target)
            else:
                perform_file_operation(self.kind,self.source,self.target,progress,receipt=self.receipt)
        except Exception as exc:
            self.signals.finished.emit(self.op_id, False, str(self.target), str(exc))
        else:
            self.signals.finished.emit(self.op_id, True, str(self.target), "")


class DuplicateScanSignals(QObject):
    progress = Signal(int, int, str)
    finished = Signal(object, object)
    failed = Signal(str)


class DuplicateScanTask(QRunnable):
    VISUAL_THRESHOLD = 8

    def __init__(self, files):
        super().__init__()
        self.files = [Path(p) for p in files if Path(p).exists()]
        self.signals = DuplicateScanSignals()

    def run(self):
        try:
            total_steps = max(1, len(self.files) * 2)
            done = 0

            # Exact duplicates: size first, SHA-256 only inside equal-size groups.
            by_size = {}
            for path in self.files:
                try:
                    by_size.setdefault(path.stat().st_size, []).append(path)
                except OSError:
                    pass
                done += 1
                self.signals.progress.emit(done, total_steps, f"Размеры: {path.name}")

            exact_groups = []
            exact_members = set()
            candidates = [g for g in by_size.values() if len(g) > 1]
            for group in candidates:
                by_hash = {}
                for path in group:
                    try:
                        digest = file_sha256(path)
                        by_hash.setdefault(digest, []).append(path)
                    except Exception:
                        pass
                for items in by_hash.values():
                    if len(items) > 1:
                        exact_groups.append(items)
                        exact_members.update(str(p) for p in items)

            # Visual similarity for images via 64-bit dHash.
            images = [p for p in self.files if p.suffix.lower() in IMAGE_EXTENSIONS]
            hashes = []
            for path in images:
                try:
                    value = difference_hash(path)
                    if value is not None:
                        hashes.append((path, value))
                except Exception:
                    pass
                done += 1
                self.signals.progress.emit(min(done, total_steps), total_steps, f"Фото: {path.name}")

            parent = list(range(len(hashes)))

            def find(x):
                while parent[x] != x:
                    parent[x] = parent[parent[x]]
                    x = parent[x]
                return x

            def union(a, b):
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[rb] = ra

            # Exact radius search in a BK-tree under Hamming distance. This avoids
            # quadratic all-pairs comparison on large photo libraries.
            tree = None

            def query_tree(node, value, radius, matches):
                if node is None:
                    return
                node_value, node_index, children = node
                distance = hamming_distance(value, node_value)
                if distance <= radius:
                    matches.append(node_index)
                low, high = distance - radius, distance + radius
                for edge, child in children.items():
                    if low <= edge <= high:
                        query_tree(child, value, radius, matches)

            def insert_tree(node, value, index):
                distance = hamming_distance(value, node[0])
                child = node[2].get(distance)
                if child is None:
                    node[2][distance] = [value, index, {}]
                else:
                    insert_tree(child, value, index)

            for i, (_path, value) in enumerate(hashes):
                if tree is None:
                    tree = [value, i, {}]
                    continue
                matches = []
                query_tree(tree, value, self.VISUAL_THRESHOLD, matches)
                for j in matches:
                    union(i, j)
                insert_tree(tree, value, i)

            groups = {}
            for i, (path, _hash) in enumerate(hashes):
                groups.setdefault(find(i), []).append(path)
            visual_groups = [items for items in groups.values() if len(items) > 1]
            visual_groups.sort(key=len, reverse=True)
            exact_groups.sort(key=len, reverse=True)
            self.signals.progress.emit(total_steps, total_steps, "Готово")
            self.signals.finished.emit(exact_groups, visual_groups)
        except Exception as exc:
            self.signals.failed.emit(str(exc))


class DuplicateDialog(QDialog):
    def __init__(self, files, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Дубликаты")
        self.resize(1050, 650)
        self.files = list(files)
        self.task = None

        self.info = QLabel(
            "Точные дубликаты сравниваются по SHA-256. Похожие фото — по perceptual dHash; "
            "это поиск визуально близких изображений, а не только одинаковых файлов."
        )
        self.info.setWordWrap(True)
        self.progress = QProgressBar()
        self.status = QLabel("Нажмите «Сканировать».")
        self.scan_btn = QPushButton("Сканировать")
        self.go_btn = QPushButton("Перейти к первому файлу группы")
        self.go_btn.setEnabled(False)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Тип", "Файлов", "Группа"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(lambda: self.go_btn.setEnabled(self.table.currentRow() >= 0))

        self.scan_btn.clicked.connect(self.start_scan)
        self.go_btn.clicked.connect(self.go_to_group)

        buttons = QHBoxLayout()
        buttons.addWidget(self.scan_btn)
        buttons.addWidget(self.go_btn)
        buttons.addStretch()

        layout = QVBoxLayout(self)
        layout.addWidget(self.info)
        layout.addWidget(self.progress)
        layout.addWidget(self.status)
        layout.addLayout(buttons)
        layout.addWidget(self.table, 1)

    def start_scan(self):
        if self.task is not None:
            return
        self.table.setRowCount(0)
        self.scan_btn.setEnabled(False)
        self.progress.setRange(0, max(1, len(self.files) * 2))
        self.progress.setValue(0)
        self.status.setText("Сканирование…")
        task = DuplicateScanTask(self.files)
        self.task = task
        task.signals.progress.connect(self.on_progress)
        task.signals.finished.connect(self.on_finished)
        task.signals.failed.connect(self.on_failed)
        task.signals.finished.connect(lambda *_args, t=task: None)
        QThreadPool.globalInstance().start(task)

    def on_progress(self, done, total, text):
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(min(done, total))
        self.status.setText(text)

    def _add_group(self, kind, paths):
        row = self.table.rowCount()
        self.table.insertRow(row)
        type_item = QTableWidgetItem(kind)
        count_item = QTableWidgetItem(str(len(paths)))
        names_item = QTableWidgetItem("  |  ".join(p.name for p in paths))
        names_item.setToolTip("\n".join(str(p) for p in paths))
        names_item.setData(Qt.UserRole, str(paths[0]))
        self.table.setItem(row, 0, type_item)
        self.table.setItem(row, 1, count_item)
        self.table.setItem(row, 2, names_item)

    def on_finished(self, exact_groups, visual_groups):
        for group in exact_groups:
            self._add_group("Точный", group)
        for group in visual_groups:
            self._add_group("Похожие фото", group)
        self.status.setText(
            f"Готово: точных групп — {len(exact_groups)}, визуально похожих — {len(visual_groups)}."
        )
        self.scan_btn.setEnabled(True)
        self.task = None

    def on_failed(self, error):
        self.status.setText(f"Ошибка: {error}")
        self.scan_btn.setEnabled(True)
        self.task = None

    def go_to_group(self):
        row = self.table.currentRow()
        if row < 0:
            return
        item = self.table.item(row, 2)
        path = Path(item.data(Qt.UserRole)) if item else None
        parent = self.parent()
        if path and parent and hasattr(parent, "navigate_to_path"):
            parent.navigate_to_path(path)
            self.accept()


class MediaCategorizer(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setAcceptDrops(True)
        self.setWindowIcon(QIcon(str(Path(__file__).parent / "media_categorizer/assets/app.ico")))
        self.resize(1400, 900)

        self.settings = load_settings()
        migrate_video_preview_policy(self.settings)
        self.settings["theme"] = normalize_theme(self.settings.get("theme", "dark"))
        self.category_sets = CategorySets(self.settings)
        self.categories = self.category_sets.select(self.category_sets.active_id)
        self.files = []
        self.current_index = -1
        self.current_file = None
        self.current_image = QImage()
        self.photo_mirrors = {}
        self.video_mirrored = False
        self.undo_stack = []
        self.active_editor = None
        self.category_buttons = {}
        self.category_actions = []
        self.fullscreen_mode = False
        self.thumbnail_cache = OrderedDict()
        self.pending_thumbnail_loads = set()
        self.ribbon_updating = False
        self._folder_generation = 0
        self._folder_task = None
        self._folder_loading = False
        self._view_folder = None
        self._loading_batch_targets = {}
        self._loading_closed = False

        # Background copy/move queue: one active disk-heavy operation at a time.
        self.file_operation_queue = []
        self.active_file_operation = None
        self.file_reservations = FileReservations()

        self.image_cache = OrderedDict()
        self.image_cache_states = {}
        self.image_cache_bytes = 0
        self.pending_image_loads = set()
        self.image_revisions = {}
        self.thread_pool = QThreadPool.globalInstance()
        self.thread_pool.setMaxThreadCount(max(2, min(4, self.thread_pool.maxThreadCount())))
        # Keep interactive folder/photo loads separate from thumbnail/waveform
        # work so a batch of slow HEIC thumbnails cannot delay the first file.
        self.loading_pool = QThreadPool(self)
        self.loading_pool.setMaxThreadCount(2)
        self.audio_pool = QThreadPool(self)
        self.audio_pool.setMaxThreadCount(1)

        self.audio_math_ready = False
        self.preload_budget = PreloadBudget() if USE_MPV else None
        self.video_slots = [self._create_video_slot(i) for i in range(VIDEO_SLOT_COUNT)]
        self.active_video_slot = 0
        self.preload_timer = QTimer(self, singleShot=True)
        self.preload_timer.timeout.connect(self._preload_video_window)
        self.wave_retry = QTimer(self)
        self.wave_retry.setSingleShot(True)
        self.wave_retry.timeout.connect(self._prefetch_next_waveform)
        self.live_frames = PreviewFrames(self)
        self.live_frames.presented.connect(self._on_active_native_video_frame)
        if not USE_MPV:
            self.media_devices = QMediaDevices(self)
            self.media_devices.audioOutputsChanged.connect(self._refresh_audio_devices)
        self.timeline_dragging = False
        self.preview_seeker = PreviewSeeker(self._active_player, self)
        self._scrub_was_playing = False
        self.preview_cache = PreviewCache(self)
        self.preview_cache.ready.connect(self._optimized_preview_ready)
        self.preview_cache.status.connect(lambda text: self.statusBar().showMessage(text, 7000))
        self.waveform_cache = OrderedDict()
        self.waveform_tasks = {}
        self.active_audio_removal = None
        self._audio_closing = False

        shared_theme = workspace.shared_theme()
        if shared_theme is not None:
            self.settings["theme"] = shared_theme
        self.settings.update(ui_size='compact', icon_labels=True, multi_tag_mode=False)
        apply_theme(self.settings['theme'], 'compact', True)
        self._build_ui()
        self._load_toggle_settings()
        self.build_category_buttons()
        self.create_global_shortcuts()
        self._update_last_folder_button()
        self.update_controls()
        self.refresh_theme()

        if not workspace.parent_handle() and bool(self.settings.get("window_maximized", True)):
            QTimer.singleShot(0, self, self.showMaximized)
        QTimer.singleShot(0, self, lambda: self.set_category_height(self.settings.get("category_height_"+self.settings.get("category_position","bottom"),220),persist=False))

    # ---------- UI ----------
    def _build_ui(self):
        self.progress_label = ElidedLabel("0 / 0 • осталось: 0")
        self.progress_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.progress_label.setMinimumWidth(144)
        self.progress_label.setMaximumWidth(240)
        self.progress_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.filename_label = MediaPathLabel("")
        self.filename_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.filename_label.setWordWrap(False)
        self.fullscreen_status_label = QLabel("0 / 0 • осталось: 0   •   F11 / Esc — выйти из полного экрана")
        self.fullscreen_status_label.setAlignment(Qt.AlignCenter)
        self.fullscreen_status_label.hide()

        brand = QLabel(APP_NAME)
        brand.setObjectName("brand")
        self.open_folder_btn = IconButton("folder-open", "Открыть папку")
        self.open_folder_btn.setProperty('primary', True)
        self.last_folder_btn = IconButton("history", "Последняя папка", compact=True)
        self.open_file_btn = IconButton("file-plus", "Открыть файл", compact=True)
        self.undo_btn = IconButton("undo-2", "Отменить (Ctrl+Z)", compact=True)
        self.fullscreen_btn = IconButton("maximize", "Полный экран (F11)", compact=True)
        self.theme_btn = IconButton("sun", "Сменить тему", compact=True)
        self.theme_btn.icon_name = "moon" if is_light_theme() else "sun"
        self.theme_btn.refresh_icon()
        self.theme_btn.setToolTip('Выбрать тему оформления')
        theme_menu = QMenu(self.theme_btn)
        self.theme_actions = {}
        theme_group = QActionGroup(self)
        theme_group.setExclusive(True)
        for theme_id, label in THEME_NAMES.items():
            action = theme_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(theme_id == QApplication.instance().property('theme'))
            action.triggered.connect(lambda checked=False, value=theme_id: self.set_theme(value))
            theme_group.addAction(action)
            self.theme_actions[theme_id] = action
        self.theme_btn.setMenu(theme_menu)
        self.menu_btn = IconButton("settings", "Настройки")
        self.smooth_preview_action = QAction(self)
        self.smooth_preview_action.setCheckable(True)
        self.smooth_preview_action.setChecked(bool(self.settings.get('smooth_video_preview', True)))
        self.smooth_preview_action.toggled.connect(self._toggle_smooth_preview)
        self.menu_btn.clicked.connect(self.show_settings)
        self.theme_btn.setParent(self)
        self.theme_btn.hide()
        self.more_btn = IconButton('ellipsis', 'Другие действия', compact=True)
        self.more_btn.setStyleSheet('QPushButton::menu-indicator { image: none; width: 0px; }')
        self.more_menu = QMenu(self.more_btn)
        self.more_btn.setMenu(self.more_menu)
        self.more_actions = []
        for symbol, label, callback in (
                ('copy','Копии',self.cleanup_duplicates),
                ('images','Библиотека',self.open_library),
                ('tags','Категории',self.edit_categories)):
            action = self.more_menu.addAction(label)
            action.triggered.connect(callback)
            self.more_actions.append((action,symbol))
        self.more_menu.addSeparator()
        self.undo_btn.setProperty('visibleLabel', 'Отменить')
        self.undo_btn.refresh_size()
        self.last_folder_btn.clicked.connect(self.open_last_folder)
        self.open_file_btn.clicked.connect(self.open_file)
        self.undo_btn.clicked.connect(self.undo_last_action)
        self.fullscreen_btn.clicked.connect(self.toggle_fullscreen)
        self.open_folder_btn.setText('Открыть')
        open_menu = QMenu(self.open_folder_btn)
        for symbol,label,callback in (('images','Проводник…',self.open_explorer),('folder-open','Папку…',self.open_folder),
                                      ('file-plus','Файл…',self.open_file),('history','Последнюю папку',self.open_last_folder)):
            action = open_menu.addAction(label)
            action.triggered.connect(callback)
            self.more_actions.append((action,symbol))
        self.open_folder_btn.setMenu(open_menu)
        for button in (self.open_file_btn,self.last_folder_btn):
            button.setParent(self)
            button.hide()
        self.loop_btn = ToggleSwitch("Повтор")
        self.edit_photo_btn = IconButton("pencil", "Изменить")
        self.edit_photo_btn.clicked.connect(self.edit_current_media)
        self.mirror_btn = IconButton('flip-horizontal-2', 'Отразить')
        self.mirror_btn.clicked.connect(self.mirror_current_media)
        self.delete_file_btn = IconButton("trash-2", "Удалить")
        self.delete_file_btn.setToolTip("Переместить файл в корзину (Del), без подтверждения")
        self.delete_file_btn.clicked.connect(self.delete_current_file)
        self.remove_audio_btn = IconButton('volume-x', 'Убрать звук')
        self.remove_audio_btn.setToolTip('Удалить все звуковые дорожки и заменить исходное видео без изменения качества')
        self.remove_audio_btn.clicked.connect(self.remove_current_video_audio)
        self.remove_audio_btn.hide()
        self.reduce_quality_btn = IconButton('collapse', 'Урезать качество')
        self.reduce_quality_btn.setToolTip('Заменить исходное видео версией до 720p с сохранением звука и частоты кадров')
        self.reduce_quality_btn.clicked.connect(lambda: self._quick_video_edit(reduce=True))
        self.reduce_quality_btn.hide()
        self.render_progress = RenderProgress(self)
        self.render_progress.hide()
        self.rotate_left_btn = IconButton("rotate-ccw", "Повернуть влево", compact=True)
        self.rotate_right_btn = IconButton("rotate-cw", "Повернуть вправо", compact=True)
        self.thumbnail_toggle_btn = IconButton("images", "Миниатюры", compact=True)
        self.thumbnail_toggle_btn.setCheckable(True)
        self.properties_toggle_btn = IconButton("info", "Параметры файла", compact=True)
        self.properties_toggle_btn.setCheckable(True)
        self.zoom_out_btn = IconButton("minus", "Уменьшить (Ctrl+−)", compact=True)
        self.zoom_in_btn = IconButton("plus", "Увеличить (Ctrl++)", compact=True)
        self.zoom_reset_btn = QPushButton("100%")
        self.zoom_reset_btn.setMinimumWidth(64)
        self.zoom_reset_btn.setCursor(Qt.PointingHandCursor)
        self.zoom_reset_btn.setAccessibleName("Сбросить масштаб до 100%")
        self.zoom_reset_btn.setToolTip("Сбросить масштаб до 100% (Ctrl+0)")
        self.zoom_slider = QSlider(Qt.Horizontal)
        self.zoom_slider.setRange(25, 400)
        self.zoom_slider.setSingleStep(5)
        self.zoom_slider.setPageStep(25)
        self.zoom_slider.setValue(100)
        self.zoom_slider.setMinimumWidth(80)
        self.zoom_slider.setToolTip("Масштаб 25–400%. 100% автоматически вписывает файл в область просмотра")

        self.loop_btn.toggled.connect(self.set_loop_video)
        self.rotate_left_btn.clicked.connect(lambda: self.rotate_current_view(-90))
        self.rotate_right_btn.clicked.connect(lambda: self.rotate_current_view(90))
        self.thumbnail_toggle_btn.toggled.connect(self.set_thumbnail_ribbon_visible)
        self.properties_toggle_btn.toggled.connect(self.set_properties_visible)
        self.zoom_out_btn.clicked.connect(lambda: self.change_zoom(-10))
        self.zoom_in_btn.clicked.connect(lambda: self.change_zoom(10))
        self.zoom_reset_btn.clicked.connect(self.reset_zoom)
        self.zoom_slider.valueChanged.connect(self.set_zoom_percent)

        for button in (self.rotate_left_btn,self.rotate_right_btn,self.thumbnail_toggle_btn,self.properties_toggle_btn):
            button.setParent(self)
            button.hide()
        # V4.5: the media viewport is now a real expanding layout container.
        # In V4.4 the canvas geometry was assigned manually; on some Windows/Qt
        # layouts that left the actual canvas close to its old minimum size
        # (about 400x260), even though the surrounding viewer looked much larger.
        # 100% zoom was therefore calculated from the wrong rectangle.
        self.media_stack = MediaViewport()
        self.media_stack.setMinimumSize(1, 1)
        self.media_stack.setContentsMargins(0, 0, 0, 0)
        self.media_stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self.media_pages = QStackedLayout(self.media_stack)
        self.media_pages.setContentsMargins(0, 0, 0, 0)
        self.media_pages.setSpacing(0)
        self.media_pages.setStackingMode(QStackedLayout.StackingMode.StackOne)

        self.image_label = ImageCanvas("Выберите папку с фото/видео")
        self.image_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        # Video keeps a dedicated expanding host because VideoCanvas changes its
        # own geometry for zoom/cropping. The host itself is what the stacked
        # layout stretches to the full free viewer area.
        self.video_host = VideoViewport()
        self.video_host.setMinimumSize(1, 1)
        self.video_host.setContentsMargins(0, 0, 0, 0)
        self.video_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.video_canvas = VideoCanvas(self.video_host.viewport())
        self.image_label.zoomChanged.connect(self.set_zoom_percent)
        self.video_canvas.zoomChanged.connect(self.set_zoom_percent)
        self.video_canvas.videoSink().videoFrameChanged.connect(self.preview_seeker.frame_ready)
        self.video_host.resized.connect(self.video_canvas.fit_to_parent)

        self.media_pages.addWidget(self.image_label)
        self.media_pages.addWidget(self.video_host)
        self.media_pages.setCurrentWidget(self.image_label)
        self.video_canvas.hide()
        self.media_stack.resized.connect(lambda: QTimer.singleShot(0,self,self._on_media_viewport_resized))

        # Large navigation arrows live immediately beside the viewed media.
        self.left_nav_btn = IconButton("chevron-left", "Предыдущий файл (←)", compact=True)
        self.right_nav_btn = IconButton("chevron-right", "Следующий файл (→)", compact=True)
        for button in (self.left_nav_btn,self.right_nav_btn):
            button.setObjectName('navArrow')
        self.left_nav_btn.setToolTip("Предыдущий файл (←)")
        self.right_nav_btn.setToolTip("Следующий файл (→)")
        self.left_nav_btn.clicked.connect(self.previous_file)
        self.right_nav_btn.clicked.connect(self.next_file)

        # Video transport controls: timeline and controls are centered directly
        # below the video instead of stretching from the left edge of the window.
        self.play_btn = IconButton("play", "Воспроизвести (Пробел)", compact=True)
        self.play_btn.setProperty("primary", True)
        self.play_btn.refresh_size()
        self.minus5_btn = IconButton("rotate-ccw", "Назад на 5 секунд", compact=True)
        self.plus5_btn = IconButton("rotate-cw", "Вперёд на 5 секунд", compact=True)
        self.frame_back_btn = IconButton("step-back", "Предыдущий кадр (Alt+←)", compact=True)
        self.frame_next_btn = IconButton("step-forward", "Следующий кадр (Alt+→)", compact=True)
        self.timeline = QSlider(Qt.Horizontal)
        self.waveform = WaveformWidget()
        self._silent_video = None
        self.waveform.seekRequested.connect(self.seek_waveform)
        self.waveform.scrubStarted.connect(self._timeline_pressed)
        self.waveform.scrubFinished.connect(self._waveform_released)
        self.timeline.setRange(0, 1000)
        self.timeline.setToolTip("Позиция воспроизведения")
        self.timeline.setMinimumWidth(90)
        self.time_label = QLabel("00:00 / 00:00")
        from media_categorizer.ui import ChoiceBox
        self.speed_combo = ChoiceBox()
        self.speed_combo.setToolTip("Скорость воспроизведения")
        for rate in (0.5, 1.0, 1.5, 2.0, 3.0):
            self.speed_combo.addItem(f"{rate:g}×", rate)
        self.volume_control = VolumeControl()
        self.volume_slider = self.volume_control.slider
        self.volume_label = self.volume_control.value_label

        self.play_btn.clicked.connect(self.toggle_play_pause)
        self.minus5_btn.clicked.connect(lambda: self.seek_relative(-5000))
        self.plus5_btn.clicked.connect(lambda: self.seek_relative(5000))
        self.frame_back_btn.clicked.connect(lambda: self.step_frame(-1))
        self.frame_next_btn.clicked.connect(lambda: self.step_frame(1))
        self.timeline.sliderPressed.connect(self._timeline_pressed)
        self.timeline.sliderReleased.connect(self._timeline_released)
        self.timeline.sliderMoved.connect(self._timeline_moved)
        self.speed_combo.currentIndexChanged.connect(self.set_playback_rate_from_combo)
        self.volume_slider.valueChanged.connect(self.set_video_volume)

        # Keep playback and zoom outside the native video surface.
        self.video_controls_widget = QWidget()
        transport = QVBoxLayout(self.video_controls_widget)
        transport.setContentsMargins(0,0,0,0)
        transport.setSpacing(6)
        transport.addWidget(self.time_label,0,Qt.AlignHCenter)
        transport.addWidget(self.timeline)
        transport.addWidget(self.waveform)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        for button in (self.minus5_btn,self.play_btn,self.plus5_btn):
            buttons.addStretch(1)
            buttons.addWidget(button)
        buttons.addStretch(1)
        transport.addLayout(buttons)
        options = QHBoxLayout()
        options.addWidget(self.speed_combo)
        options.addWidget(self.loop_btn)
        transport.addLayout(options)
        transport.addWidget(self.volume_control)
        self.video_controls_widget.hide()
        for button in (self.frame_back_btn,self.frame_next_btn):
            button.setParent(self)
            button.hide()

        self.tools_widget = QWidget()
        self.tools_widget.setObjectName('commandRail')
        rail = QVBoxLayout(self.tools_widget)
        rail.setContentsMargins(10,10,10,10)
        rail.setSpacing(8)
        self.top_widget = QWidget()
        commands = QVBoxLayout(self.top_widget)
        commands.setContentsMargins(0,0,0,0)
        commands.setSpacing(6)
        for left,right in ((self.open_folder_btn,self.more_btn),(self.menu_btn,self.undo_btn)):
            pair = QHBoxLayout()
            pair.setSpacing(6)
            pair.addWidget(left,1)
            pair.addWidget(right)
            commands.addLayout(pair)
        rail.addWidget(self.top_widget)
        self.progress_label.setObjectName('sectionTitle')
        rail.addSpacing(5)
        self.counter_row = QHBoxLayout()
        self.counter_row.addWidget(self.progress_label,1)
        rail.addLayout(self.counter_row)
        self.filename_label.setObjectName('muted')
        rail.addWidget(self.filename_label)
        rail.addSpacing(4)
        self.edit_photo_btn.setProperty('primary',True)
        rail.addWidget(self.edit_photo_btn)
        edits = QHBoxLayout()
        edits.setSpacing(6)
        edits.addWidget(self.mirror_btn)
        edits.addWidget(self.delete_file_btn)
        rail.addLayout(edits)
        self.audio_row = QHBoxLayout()
        self.audio_row.addWidget(self.remove_audio_btn, 1)
        rail.addLayout(self.audio_row)
        self.quality_row = QHBoxLayout()
        self.quality_row.addWidget(self.reduce_quality_btn, 1)
        rail.addLayout(self.quality_row)
        rail.addStretch(1)
        rail.addWidget(self.video_controls_widget)
        rail.addStretch(1)
        rail.addWidget(self.zoom_slider)
        zoom = QHBoxLayout()
        for button in (self.zoom_out_btn,self.zoom_reset_btn,self.zoom_in_btn,self.fullscreen_btn):
            zoom.addWidget(button)
        rail.addLayout(zoom)
        self.command_scroll = QScrollArea()
        self.command_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.command_scroll.setWidgetResizable(True)
        self.command_scroll.setWidget(self.tools_widget)
        self.command_scroll.setFixedWidth(246)
        self.tools_widget.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Expanding)
        self.tools_widget.setAutoFillBackground(False)

        self.viewer_row = viewer_row = QHBoxLayout()
        self.side_navigation = True
        viewer_row.setContentsMargins(0, 0, 0, 0)
        viewer_row.addWidget(self.left_nav_btn, 0, Qt.AlignVCenter)
        viewer_row.addWidget(self.media_stack,1)
        viewer_row.addWidget(self.right_nav_btn, 0, Qt.AlignVCenter)
        self.viewer_widget = QWidget()
        self.viewer_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.viewer_widget.setLayout(viewer_row)

        # Technical properties panel. Hidden by default and opened on demand.
        self.properties_group = QGroupBox("Параметры файла")
        properties_form = QFormLayout(self.properties_group)
        self.property_labels = {}
        for key, title in (
            ("type", "Тип"),
            ("size", "Размер файла"),
            ("dimensions", "Разрешение"),
            ("duration", "Длительность"),
            ("fps", "FPS"),
            ("codec", "Кодек"),
            ("format", "Формат"),
            ("created", "Создан"),
            ("modified", "Изменён"),
        ):
            label = QLabel("—")
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            label.setWordWrap(True)
            self.property_labels[key] = label
            properties_form.addRow(title + ":", label)
        self.properties_group.setFixedWidth(265)
        self.properties_group.hide()

        media_row = QHBoxLayout()
        media_row.setContentsMargins(0, 0, 0, 0)
        media_row.addWidget(self.viewer_widget, 1)
        media_row.addWidget(self.properties_group)
        self.media_row_widget = QWidget()
        self.media_row_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.media_row_widget.setLayout(media_row)

        # Horizontal thumbnail ribbon. Hidden by default and opened on demand.
        self.thumbnail_list = QListWidget()
        self.thumbnail_list.setViewMode(QListView.ViewMode.IconMode)
        self.thumbnail_list.setFlow(QListView.Flow.LeftToRight)
        self.thumbnail_list.setWrapping(False)
        self.thumbnail_list.setResizeMode(QListView.ResizeMode.Adjust)
        self.thumbnail_list.setMovement(QListView.Movement.Static)
        self.thumbnail_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.thumbnail_list.setIconSize(QSize(140, 84))
        self.thumbnail_list.setGridSize(QSize(160, 116))
        self.thumbnail_list.setFixedHeight(128)
        self.thumbnail_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.thumbnail_list.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.thumbnail_list.itemClicked.connect(self.on_thumbnail_clicked)
        self.thumbnail_list.hide()

        self.category_tabs = CategoryTabs(self)
        self.category_tabs.set_tabs(self.category_sets.tabs, self.category_sets.active_id)
        self.more_menu.addMenu(self.category_tabs.actions_menu)
        self.more_actions.append((self.category_tabs.actions_menu.menuAction(),'settings-2'))
        self.category_tabs.selected.connect(self.switch_category_tab)
        self.category_tabs.createRequested.connect(self.create_category_tab)
        self.category_tabs.copyRequested.connect(self.copy_category_tab)
        self.category_tabs.editRequested.connect(self.edit_categories)
        self.category_tabs.renameRequested.connect(self.rename_category_tab)
        self.category_tabs.deleteRequested.connect(self.delete_category_tab)

        self.category_widget = CategoryStrip()
        self.category_widget.reordered.connect(self.reorder_category)
        self.category_layout = QGridLayout(self.category_widget)
        self.category_layout.setSpacing(6)
        self.category_widget.setMinimumWidth(1)
        self.category_layout.setContentsMargins(0, 0, 0, 0)
        self.scroll = CategoryScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setMinimumHeight(70)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.category_widget)

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0,0,0,0)
        layout.setSpacing(0)
        layout.addWidget(self.fullscreen_status_label)
        self.media_content = QWidget()
        content_layout = QVBoxLayout(self.media_content)
        content_layout.setContentsMargins(0,0,0,0)
        for widget in (self.media_row_widget, self.thumbnail_list):
            content_layout.addWidget(widget, 1 if widget is self.media_row_widget else 0)
        self.media_content.setMinimumSize(180,120)
        self.category_panel = QWidget()
        panel_layout = QVBoxLayout(self.category_panel)
        panel_layout.setContentsMargins(0,0,0,0)
        panel_layout.addWidget(self.category_tabs)
        panel_layout.addWidget(self.scroll,1)
        self.category_panel.setMinimumSize(240,130)
        self.bottom_splitter = QSplitter(Qt.Vertical)
        self.bottom_splitter.addWidget(self.media_content)
        self.bottom_splitter.addWidget(self.category_panel)
        self.bottom_splitter.setChildrenCollapsible(False)
        self.bottom_splitter.setHandleWidth(3)
        self.bottom_splitter.splitterMoved.connect(self.save_category_geometry)
        self.workspace = QWidget()
        self.workspace_row = QHBoxLayout(self.workspace)
        self.workspace_row.setContentsMargins(0,0,0,0)
        self.workspace_row.setSpacing(0)
        self.left_column = QWidget()
        QVBoxLayout(self.left_column).setContentsMargins(8,0,4,6)
        self.left_column.setMinimumWidth(252)
        self.workspace_row.addWidget(self.left_column,999)
        self.workspace_row.addWidget(self.bottom_splitter,1)
        self.workspace_row.addWidget(self.command_scroll)
        self._changing_category_layout = False
        self.scroll.viewport().installEventFilter(self)
        layout.addWidget(self.workspace,1)
        self.set_category_position(self.settings.get('category_position','bottom'), persist=False)
        self.setCentralWidget(central)
        # Reuse the status signal without reserving a bottom row on first use.
        self.statusBar().hide()
        self.statusBar().messageChanged.connect(self._status_message)

    def _status_message(self, message):
        self.filename_label.setText(message or (str(self.current_file) if self.current_file else ''))

    def eventFilter(self, watched, event):
        if hasattr(self, 'scroll') and watched is self.scroll.viewport() and event.type() == QEvent.Resize:
            if not getattr(self, '_reflow_pending', False):
                self._reflow_pending = True
                QTimer.singleShot(0, self, self.reflow_categories)
        return super().eventFilter(watched, event)

    def reflow_categories(self):
        self._reflow_pending = False
        if not hasattr(self, 'category_layout'):
            return
        for row in range(self.category_layout.rowCount()):
            self.category_layout.setRowStretch(row,0)
        for column in range(self.category_layout.columnCount()):
            self.category_layout.setColumnStretch(column,0)
        while self.category_layout.count():
            self.category_layout.takeAt(0)
        width = max(1,self.scroll.viewport().width())
        button_width = min(width,round(max(100,min(600,int(self.settings.get('category_button_width',220))))*ui_scale()))
        spacing = self.category_layout.spacing()
        columns = max(1,(width+spacing)//max(1,button_width+spacing))
        if self.settings.get('category_position') == 'left':
            columns = self.category_columns()
            button_width = max(1,(width - spacing*(columns-1))//columns)
        height = round(max(48,min(180,int(self.settings.get('category_button_height',62))))*ui_scale())
        for index,button in enumerate(self.category_buttons.values()):
            button.setFixedHeight(height)
            button.setFixedWidth(button_width)
            button.setSizePolicy(QSizePolicy.Fixed,QSizePolicy.Fixed)
            self.category_layout.addWidget(button,index//columns,index%columns)
        self.category_layout.setColumnStretch(columns,1)
        rows = (len(self.category_buttons)+columns-1)//columns
        self.category_layout.setRowStretch(rows,1)
        self.category_widget.setMinimumHeight(max(1,rows*(height+spacing)-spacing))
        self.category_widget.updateGeometry()

    def set_category_button_size(self, width=None, height=None):
        if width is not None:
            self.settings['category_button_width'] = max(100,min(600,int(width)))
        if height is not None:
            self.settings['category_button_height'] = max(48,min(180,int(height)))
        self.reflow_categories()
        self._persist_settings()

    def category_columns(self):
        return 3 if self.settings.get('category_columns') == 3 else 2

    def set_category_columns(self, columns):
        self.settings['category_columns'] = 3 if columns == 3 else 2
        self.fit_category_column()
        self.reflow_categories()
        self._persist_settings()

    def fit_category_column(self):
        if self.settings.get('category_position') == 'left':
            count = self.category_columns()
            # Keep full height for a 9:16 frame whenever space permits.
            budget = self.width() - self.command_scroll.width() - math.ceil(self.height() * 9 / 16)
            width = max(252,min(count*142+24,round(self.width()*.35),budget))
            self.left_column.setMaximumWidth(width)

    def set_category_position(self, position, persist=True):
        position = position if position in ('bottom','left') else 'bottom'
        self._changing_category_layout = True
        self.settings['category_position'] = position
        if position == 'left':
            self.left_column.layout().addWidget(self.category_panel)
            self.fit_category_column()
            self.left_column.show()
        else:
            self.bottom_splitter.addWidget(self.category_panel)
            self.left_column.hide()
            self.set_category_height(self.settings.get('category_height_bottom',220),False)
        self.category_panel.setVisible(not self.fullscreen_mode)
        self._changing_category_layout = False
        self.reflow_categories()
        if persist:
            self._persist_settings()

    def set_category_height(self, height, persist=True):
        if self.settings.get('category_position') == 'left':
            return
        height = max(130,min(800,int(height)))
        self.settings['category_height_bottom'] = height
        total = self.bottom_splitter.height()
        self.bottom_splitter.setSizes([max(180,total-height),height])
        if persist and not self._changing_category_layout:
            self._persist_settings()

    def save_category_geometry(self, *_):
        if not self._changing_category_layout and self.settings.get('category_position') == 'bottom':
            self.settings['category_height_bottom'] = self.category_panel.height()
            self._persist_settings()

    def show_settings(self):
        player = self._active_player()
        playing = player and player.playbackState() == QMediaPlayer.PlayingState
        if playing:
            player.pause()
        self.settings_backdrop = SettingsBackdrop(self)
        was_visible = self.video_canvas.isVisible()
        self.video_canvas.hide()
        try:
            AppSettingsDialog(self).exec()
        finally:
            self.settings_backdrop.hide()
            self.settings_backdrop.deleteLater()
            self.settings_backdrop = None
            if was_visible:
                self.video_canvas.show()
            if playing and player is self._active_player():
                player.play()

    def toggle_theme(self):
        theme = normalize_theme(QApplication.instance().property('theme'))
        accent, mode = theme.rsplit('_',1)
        self.set_theme(accent + ('_dark' if mode == 'light' else '_light'))

    def refresh_theme(self):
        if hasattr(self, 'more_actions'):
            color = COLORS[QApplication.instance().property('theme')]['icon']
            for action, symbol in self.more_actions:
                action.setIcon(icon(symbol,color))
        if hasattr(self, 'category_panel'):
            self.reflow_categories()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and not self.active_file_operation and not self.file_operation_queue:
            if any(url.isLocalFile() and (Path(url.toLocalFile()).is_dir() or Path(url.toLocalFile()).suffix.lower() in SUPPORTED_EXTENSIONS) for url in event.mimeData().urls()):
                event.acceptProposedAction()

    def dropEvent(self, event):
        if self.active_file_operation or self.file_operation_queue:
            event.ignore()
            return
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        try:
            files = self.dropped_files(paths)
            if files:
                self.open_library_selection(files, files[0], files[0].parent)
                event.acceptProposedAction()
            else:
                QMessageBox.information(self, APP_NAME, 'В выбранных файлах и папках нет поддерживаемых фото или видео.')
        except OSError as exc:
            QMessageBox.warning(self, APP_NAME, 'Не удалось открыть файлы: '+str(exc))

    @staticmethod
    def dropped_files(paths):
        from media_categorizer.file_operations import path_key
        result = {}
        for path in paths:
            candidates = sorted(path.iterdir(), key=lambda p: p.name.casefold()) if path.is_dir() else [path]
            for candidate in candidates:
                if candidate.is_file() and candidate.suffix.lower() in SUPPORTED_EXTENSIONS:
                    result[path_key(candidate)] = candidate
        return list(result.values())

    def set_theme(self, theme, publish=True):
        theme = normalize_theme(theme)
        if publish:
            try:
                workspace.save_shared_theme(theme)
            except OSError as error:
                QMessageBox.warning(self, 'Оформление', 'Не удалось сохранить общую тему.\n' + str(error))
                for key, action in self.theme_actions.items():
                    action.setChecked(key == self.settings["theme"])
                return
        self.settings["theme"] = theme
        apply_theme(theme, "compact", True)
        self.theme_btn.icon_name = "moon" if is_light_theme(theme) else "sun"
        self.theme_btn.refresh_icon()
        self.theme_btn.setToolTip("Тема: " + THEME_NAMES[theme])
        for key, action in self.theme_actions.items():
            action.setChecked(key == theme)
        self._persist_settings()

    def _load_toggle_settings(self):
        self.loop_btn.setChecked(bool(self.settings.get("loop_video", True)))

        # V4.5 keeps sound enabled by default. Old saved mute state from
        # V4.2 must not make the first opened clip unexpectedly silent.
        self.settings["muted"] = False

        # V4.5 keeps video playback at the normal 1x startup speed.
        # An old persisted 0.5x value from V4 must not change startup behavior.
        idx = self.speed_combo.findData(1.0)
        self.speed_combo.blockSignals(True)
        self.speed_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.speed_combo.blockSignals(False)
        self.settings["playback_rate"] = 1.0

        self.zoom_slider.blockSignals(True)
        self.zoom_slider.setValue(100)
        self.zoom_slider.blockSignals(False)
        self.zoom_reset_btn.setText("100%")
        self.image_label.set_zoom_percent(100)
        self.video_canvas.set_zoom_percent(100)

        # Optional panels are closed by default on every launch.
        self.thumbnail_toggle_btn.setChecked(False)
        self.properties_toggle_btn.setChecked(False)
        self.thumbnail_list.hide()
        self.properties_group.hide()
        self._refresh_toggle_labels()

    # ---------- Settings/log ----------
    def _persist_settings(self):
        self.category_sets.update_active(self.categories)
        self.category_sets.store(self.settings)
        self.settings["loop_video"] = self.loop_btn.isChecked()
        self.settings["muted"] = False
        self.settings["playback_rate"] = 1.0
        self.settings.pop("video_volume", None)  # Playback volume belongs to this session only.
        save_settings(self.settings)

    def append_log(self, action, source, result="", status="OK", detail=""):
        record = {
            "time": datetime.now().isoformat(timespec="seconds"),
            "action": str(action),
            "source": str(source),
            "result": str(result),
            "status": str(status),
            "detail": str(detail),
        }
        try:
            with log_path().open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def load_log_records(self, limit=500):
        path = log_path()
        if not path.exists():
            return []
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
            records = []
            for line in lines:
                try:
                    value = json.loads(line)
                    if isinstance(value, dict):
                        records.append(value)
                except Exception:
                    continue
            return records
        except Exception:
            return []

    def show_updates(self):
        from media_categorizer.updates import UpdatesDialog
        UpdatesDialog(self).exec()

    def open_explorer(self):
        if self.active_file_operation is not None or self.file_operation_queue:
            QMessageBox.information(self, APP_NAME, 'Дождитесь завершения текущих операций.')
            return
        from media_categorizer.explorer import ExplorerDialog
        ExplorerDialog(self).exec()

    def open_library(self):
        if self.active_file_operation is not None or self.file_operation_queue:
            QMessageBox.information(self, APP_NAME, "Дождитесь завершения текущих операций.")
            return
        from media_categorizer.library import LibraryDialog
        LibraryDialog(self).exec()

    def open_library_selection(self, paths, selected, folder):
        self._view_folder = None
        self.stop_all_video()
        self.files = list(paths)
        self.current_index = self.files.index(selected)
        self._clear_image_cache()
        self.thumbnail_cache.clear()
        self.pending_thumbnail_loads.clear()
        self.undo_stack.clear()
        self.settings['last_folder'] = str(folder)
        self._persist_settings()
        self._update_last_folder_button()
        self.show_current_file()

    def refresh_after_batch(self, results):
        for result in results:
            if result.get('status') != 'OK':
                continue
            source, target = result['source'], result['target']
            if result['kind'] in ('rename', 'move'):
                pending = self._folder_task is not None and self._folder_task.folder == source.parent
                if pending:
                    self._loading_batch_targets[source] = target
                # A directory scan can finish between the filesystem rename
                # and this notification, after the old name already vanished.
                if (source not in self.files and target not in self.files and target.exists()
                        and ((pending and not self.files) or self._view_folder == source.parent)):
                    self.files.append(target)
                    if self.current_index < 0:
                        self.current_index = 0
                self.files = [target if path == source else path for path in self.files]
            key = str(source)
            self.image_revisions[key] = self.image_revisions.get(key, 0) + 1
        self._clear_image_cache()
        self.thumbnail_cache.clear()
        self.pending_thumbnail_loads.clear()
        self.files = [path for path in self.files if path.exists()]
        self.current_index = min(self.current_index, max(0, len(self.files)-1))
        self.show_current_file()

    def show_duplicates(self):
        if not self.files:
            QMessageBox.information(self, APP_NAME, "Сначала откройте папку с медиа.")
            return
        DuplicateDialog(self.files.copy(), self).exec()

    def cleanup_duplicates(self):
        folder = Path(self.settings.get('last_folder', ''))
        if not self.settings.get('last_folder') or not folder.is_dir():
            QMessageBox.information(self, APP_NAME, "Сначала откройте папку с файлами.")
            return
        DuplicateCleanupDialog(folder, self).exec()

    def navigate_to_path(self, path: Path):
        try:
            index = self.files.index(Path(path))
        except ValueError:
            return
        self.current_index = index
        self.show_current_file()

    def _refresh_toggle_labels(self):
        self.loop_btn.setText("Повтор")

    def _update_last_folder_button(self):
        last = str(self.settings.get("last_folder", ""))
        enabled = bool(last and Path(last).is_dir())
        self.last_folder_btn.setEnabled(enabled)
        self.last_folder_btn.setToolTip(last if enabled else "Последняя папка пока не сохранена")

    # ---------- Keyboard ----------
    def create_global_shortcuts(self):
        shortcuts = [
            (Qt.Key_Right, self.next_file),
            (Qt.Key_Left, self.previous_file),
            ("Ctrl+Z", self.undo_last_action),
            (Qt.Key_Delete, self.delete_current_file),
            ("Space", self.toggle_play_pause),
            ("Ctrl+Left", lambda: self.seek_relative(-5000)),
            ("Ctrl+Right", lambda: self.seek_relative(5000)),
            ("Alt+Left", lambda: self.step_frame(-1)),
            ("Alt+Right", lambda: self.step_frame(1)),
            ("Ctrl++", lambda: self.change_zoom(10)),
            ("Ctrl+=", lambda: self.change_zoom(10)),
            ("Ctrl+-", lambda: self.change_zoom(-10)),
            ("Ctrl+0", self.reset_zoom),
            ("F11", self.toggle_fullscreen),
            ("Esc", self.exit_fullscreen),
        ]
        for key, callback in shortcuts:
            action = QAction(self)
            action.setShortcut(QKeySequence(key))
            if key == Qt.Key_Delete:
                action.setAutoRepeat(False)
            action.triggered.connect(callback)
            self.addAction(action)

    def rebuild_category_shortcuts(self):
        for action in self.category_actions:
            self.removeAction(action)
            action.deleteLater()
        self.category_actions.clear()
        for item in self.categories:
            shortcut = item.get("shortcut", "")
            if not shortcut:
                continue
            action = QAction(self)
            action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(
                lambda checked=False, name=item["name"]: self.activate_category(name)
            )
            self.addAction(action)
            self.category_actions.append(action)

    # ---------- Fullscreen ----------
    def toggle_fullscreen(self):
        if self.fullscreen_mode:
            self.exit_fullscreen()
        else:
            self.fullscreen_mode = True
            self.command_scroll.hide()
            self.filename_label.hide()
            self.category_panel.hide()
            self.left_column.setVisible(False)
            if workspace.parent_handle():
                workspace.notify(workspace.FULLSCREEN, 1)
            else:
                self.showFullScreen()
            QTimer.singleShot(0, self, self._on_media_viewport_resized)

    def exit_fullscreen(self):
        if not self.fullscreen_mode:
            return
        self.fullscreen_mode = False
        self.command_scroll.show()
        self.filename_label.show()
        self.fullscreen_status_label.hide()
        self.category_panel.show()
        self.left_column.setVisible(self.settings.get("category_position") == "left")
        if workspace.parent_handle():
            workspace.notify(workspace.FULLSCREEN, 0)
        else:
            self.showMaximized()
        QTimer.singleShot(0, self, self._on_media_viewport_resized)

    def set_thumbnail_ribbon_visible(self, enabled):

        self.thumbnail_list.setVisible(bool(enabled))
        if enabled:
            self.refresh_thumbnail_ribbon()
        QTimer.singleShot(0, self, self._on_media_viewport_resized)

    def set_properties_visible(self, enabled):

        self.properties_group.setVisible(bool(enabled))
        if enabled:
            self.update_file_properties()
        QTimer.singleShot(0, self, self._on_media_viewport_resized)

    def edit_current_media(self):
        if self.current_file and self.current_file.suffix.lower() in VIDEO_EXTENSIONS:
            self.edit_video()
        else:
            self.edit_photo()

    # ---------- Audio preview and quick removal ----------
    def _request_waveform(self, path):
        if self._audio_closing:
            return
        try:
            expected = video_signature(path)
        except OSError as exc:
            self.waveform.set_error(str(exc))
            return
        key = (str(path), expected)
        self._silent_video = None
        self.waveform.set_loading()
        if key in self.waveform_cache:
            self.waveform_cache.move_to_end(key)
            self._silent_video = None if self.waveform_cache[key][0] else path
            self.waveform.set_data(*self.waveform_cache[key])
            QTimer.singleShot(100, self, self._prefetch_next_waveform)
            return
        for old_key, task in list(self.waveform_tasks.items()):
            if old_key != key:
                task.job.cancel()
        if key in self.waveform_tasks:
            return
        self._start_waveform_task(path, expected, key)

    def _start_waveform_task(self, path, expected, key):
        task = WaveformTask(path, expected)
        task.signals.waveform.connect(self._on_waveform_ready)
        task.signals.partial.connect(self._on_waveform_partial)
        self.waveform_tasks[key] = task
        self.audio_pool.start(task)

    def _prefetch_next_waveform(self):
        if USE_MPV and not self._audio_closing:
            player = self._active_player()
            if not player or not player.ready or self.preload_budget.busy(player):
                if player and player.mediaStatus() != QMediaPlayer.InvalidMedia:
                    self.wave_retry.start(800)
                return
        if self._audio_closing or not self.current_file or self.current_file.suffix.lower() not in VIDEO_EXTENSIONS:
            return
        for path in self.files[self.current_index+1:self.current_index+VIDEO_SCAN_AHEAD+1]:
            if path.suffix.lower() not in VIDEO_EXTENSIONS or self.file_reservations.is_busy(path):
                continue
            try:
                expected = video_signature(path)
            except OSError:
                continue
            key = (str(path), expected)
            if key not in self.waveform_cache and key not in self.waveform_tasks:
                self._start_waveform_task(path, expected, key)
            break

    def _on_waveform_partial(self, key, peaks, duration, bins):
        task = self.waveform_tasks.get(key)
        if (self._audio_closing or not task or task.job.cancelled.is_set()
                or self.current_file != Path(key[0]) or self.file_reservations.is_busy(Path(key[0]))):
            return
        try:
            if video_signature(self.current_file) != key[1]:
                return
        except OSError:
            return
        self.waveform.set_partial(peaks, duration, bins)

    def _on_waveform_ready(self, key, result, error):
        task = self.waveform_tasks.pop(key, None)
        if self._audio_closing:
            return
        removal = self.active_audio_removal
        if removal and removal['path'] == Path(key[0]) and removal['task'] is None:
            self._start_audio_removal()
            return
        if result is not None:
            self.waveform_cache[key] = result
            self.waveform_cache.move_to_end(key)
            while len(self.waveform_cache) > 24:
                self.waveform_cache.popitem(last=False)
        if self.current_file != Path(key[0]) or self.file_reservations.is_busy(Path(key[0])):
            return
        try:
            if video_signature(self.current_file) != key[1]:
                return
        except OSError:
            return
        if result is None:
            if task and task.job.cancelled.is_set():
                self._request_waveform(self.current_file)
                return
            self.waveform.set_error(error)
        else:
            self.waveform.set_data(*result, animate=True)
            self._silent_video = None if result[0] else self.current_file
            self.update_controls()
            player = self._active_player()
            if player:
                self.waveform.set_position(player.position() / 1000)
            QTimer.singleShot(100, self, self._prefetch_next_waveform)

    def seek_waveform(self, seconds):
        player = self._active_player()
        if player and not self.file_reservations.is_busy(self.current_file):
            self.preview_seeker.request(round(seconds * 1000))

    def remove_current_video_audio(self):
        self._quick_video_edit(reduce=False)

    def _quick_video_edit(self, *, reduce):
        path = self.current_file
        if self.active_audio_removal or not path or path.suffix.lower() not in VIDEO_EXTENSIONS:
            return
        operation_id = ('reduce-quality-' if reduce else 'remove-audio-') + uuid.uuid4().hex
        try:
            expected = video_signature(path)
            self.file_reservations.acquire(operation_id, path)
        except (OSError, RuntimeError) as exc:
            self.statusBar().showMessage(str(exc), 12000)
            return
        player = self._active_player()
        position = player.position() if player else 0
        playing = bool(player and player.playbackState() == QMediaPlayer.PlayingState)
        self.active_audio_removal = dict(path=path, expected=expected, operation_id=operation_id, reduce=reduce,
                                         position=position, playing=playing, task=None,
                                         preview=(player.snapshot() if isinstance(player, MpvPlayer) else
                                                  oriented_video_frame_image(self.video_canvas.videoSink().videoFrame())))
        readers = [i for i, slot in enumerate(self.video_slots) if slot['path'] == path]
        self.stop_all_video()
        # A Qt decoder can finish opening after setSource(empty), keeping
        # its read handle until destruction. Retire only affected readers.
        for index in readers:
            old = self.video_slots[index]
            if USE_MPV:
                continue
            for key in ('player', 'sink', 'audio'):
                old[key].blockSignals(True)
                old[key].deleteLater()
            self.video_slots[index] = self._create_video_slot(index)
        self.image_label.set_image(self.active_audio_removal['preview'])
        self.image_label.set_zoom_percent(100)
        self.media_pages.setCurrentWidget(self.image_label)
        self.video_canvas.hide()
        self.image_label.show()
        self.audio_row.removeWidget(self.render_progress)
        self.quality_row.removeWidget(self.render_progress)
        (self.quality_row if reduce else self.audio_row).addWidget(self.render_progress)
        self.render_progress.setAccessibleName('Уменьшение до 720p' if reduce else 'Удаление звука')
        self.render_progress.set_value(0)
        self.render_progress.show()
        self._silent_video = None
        self.waveform.set_loading()
        self.waveform.message = 'Уменьшение до 720p…' if reduce else 'Удаление звука…'
        self.waveform.update()
        self.update_controls()
        pending = [task for key, task in self.waveform_tasks.items() if key[0] == str(path)]
        for task in pending:
            task.job.cancel()
        if not pending:
            self._start_audio_removal()

    def _start_audio_removal(self):
        removal = self.active_audio_removal
        if not removal or removal['task'] is not None:
            return
        if any(key[0] == str(removal['path']) for key in self.waveform_tasks):
            return
        from media_categorizer.video_export import ReduceQuality
        task = RemoveAudioTask(removal['path'], removal['expected'], ReduceQuality() if removal['reduce'] else None)
        removal['task'] = task
        task.signals.progress.connect(self.render_progress.set_value)
        task.signals.finished.connect(self._on_audio_removed)
        self.thread_pool.start(task)

    def _on_audio_removed(self, result, error):
        removal = self.active_audio_removal
        if not removal:
            return
        path = removal['path']
        self.file_reservations.release(removal['operation_id'])
        self.active_audio_removal = None
        self.render_progress.hide()
        for key in list(self.waveform_cache):
            if key[0] == str(path):
                self.waveform_cache.pop(key, None)
        if removal['reduce']:
            if result is not None:
                self.thumbnail_cache.pop(str(path), None)
                if result.get('unchanged'):
                    message = 'Уже 720p или меньше · файл не изменён'
                else:
                    message = f"Сохранено · {int(result['width'])} × {int(result['height'])}"
                    self.append_log('REDUCE_720', path, path, detail=message)
            else:
                message = 'Файл не изменён · ' + error
                self.append_log('REDUCE_720', path, status='ERROR', detail=error)
        elif result is not None:
            self.thumbnail_cache.pop(str(path), None)
            try:
                self.waveform_cache[(str(path), video_signature(path))] = ((), result['duration'])
            except OSError:
                pass
            self.append_log('REMOVE_AUDIO', path, path, detail='Звуковые дорожки удалены; видеоряд сохранён без перекодирования')
            self.statusBar().showMessage('Звук удалён: ' + path.name, 7000)
        else:
            self.append_log('REMOVE_AUDIO', path, status='ERROR', detail=error)
            self.statusBar().showMessage('Не удалось удалить звук: ' + error, 15000)
            self.remove_audio_btn.setToolTip('Не удалось удалить звук: ' + error)
        if self.current_file == path:
            self.show_current_file()
            player = self._active_player()
            if player:
                # Loading a new source is asynchronous: restore only when loaded.
                self.video_slots[self.active_video_slot]['restore_after_audio'] = (removal['position'], removal['playing'])
                if player.mediaStatus() in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
                    self._restore_after_audio_removal(self.active_video_slot)
            if removal['reduce']:
                self.statusBar().showMessage(message, 9000)
        self.update_controls()

    def _restore_after_audio_removal(self, index):
        slot = self.video_slots[index]
        restore = slot.pop('restore_after_audio', None)
        if restore is not None:
            slot['player'].setPosition(min(slot['player'].duration(), restore[0]))
            if not restore[1]:
                slot['player'].pause()

    def run_editor(self, dialog):
        actions = [action for action in self.actions() if action.isEnabled()]
        old_focus = QApplication.focusWidget()
        layer = EditorLayer(self.centralWidget(), dialog)
        self.active_editor = dialog
        self.workspace.setEnabled(False)
        self.setAcceptDrops(False)
        self.video_canvas.hide()
        for action in actions:
            action.setEnabled(False)
        try:
            return layer.run()
        finally:
            self.active_editor = None
            self.workspace.setEnabled(True)
            self.setAcceptDrops(True)
            for action in actions:
                action.setEnabled(True)
            if old_focus and old_focus.isVisible():
                old_focus.setFocus()

    def edit_video(self):
        path = self.current_file
        if not path or path.suffix.lower() not in VIDEO_EXTENSIONS:
            return
        operation_id = 'video-editor-' + uuid.uuid4().hex
        try:
            self.file_reservations.acquire(operation_id, path)
        except RuntimeError as exc:
            QMessageBox.information(self, APP_NAME, str(exc))
            return
        dialog = None
        try:
            self.update_controls()
            self.stop_all_video()
            dialog = VideoEditor(path, self)
            if self.run_editor(dialog) == QDialog.Accepted:
                self.thumbnail_cache.pop(str(path), None)
                options = dialog.options()
                self.append_log('EDIT_VIDEO', path, path, detail=f'Монтаж; {options.resolution} / {options.fps or "исходная частота"} fps; удалено фрагментов: {len(options.cuts)}; поворот: {options.rotation}°; отражение: {options.mirror}; кадр: {options.crop_ratio or "исходный"}; нормализация: {options.normalize}')
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, 'Редактор видео', str(exc))
        finally:
            if dialog is not None:
                dialog.deleteLater()
            self.file_reservations.release(operation_id)
            self.show_current_file()

    def edit_photo(self):
        path = self.current_file
        if not path or path.suffix.lower() not in IMAGE_EXTENSIONS:
            return
        operation_id = 'editor-' + uuid.uuid4().hex
        try:
            self.file_reservations.acquire(operation_id, path)
        except RuntimeError as exc:
            QMessageBox.information(self, APP_NAME, str(exc))
            return
        dialog = None
        try:
            self.update_controls()
            dialog = PhotoEditor(path, self)
            if self.run_editor(dialog) == QDialog.Accepted:
                key = str(path)
                self.image_revisions[key] = self.image_revisions.get(key, 0) + 1
                self._drop_cache_path(path)
                self.thumbnail_cache.pop(key, None)
                image = read_oriented_image(path)
                self._cache_image(path, image)
                self._cache_thumbnail(path, image)
                self.append_log('EDIT', path, path, detail='Правки фото / обрезка / поворот; исходное фото заменено')
                if self.current_file == path:
                    self.show_current_file()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, 'Редактор фото', str(exc))
        finally:
            if dialog is not None:
                dialog.deleteLater()
            self.file_reservations.release(operation_id)
            self.update_controls()

    def mirror_current_media(self):
        path = self.current_file
        if not path or self.file_reservations.is_busy(path):
            return
        if path.suffix.lower() in VIDEO_EXTENSIONS:
            self.video_mirrored = not self.video_mirrored
            self.refresh_paused_frame()
            return
        operation = 'mirror-' + uuid.uuid4().hex
        try:
            task = MirrorPhotoTask(path, operation)
        except OSError as exc:
            QMessageBox.warning(self, 'Не удалось отразить фото', str(exc))
            return
        self.file_reservations.acquire(operation, path)
        self.photo_mirrors[operation] = task
        task.signals.finished.connect(self.photo_mirrored)
        self._display_current_image()
        self.update_controls()
        try:
            self.loading_pool.start(task, 1)
        except RuntimeError as exc:
            self.photo_mirrored(operation, QImage(), str(exc))

    def photo_mirrored(self, operation, image, error):
        path = self.photo_mirrors.pop(operation).path
        self.file_reservations.release(operation)
        if error:
            if self.current_file == path:
                self._drop_cache_path(path)
                self.show_current_file()
            QMessageBox.warning(self, 'Не удалось отразить фото', error)
        else:
            key = str(path)
            self.image_revisions[key] = self.image_revisions.get(key, 0) + 1
            self._drop_cache_path(path)
            self.thumbnail_cache.pop(key, None)
            self._cache_image(path, image)
            self._cache_thumbnail(path, image)
            self.append_log('EDIT', path, path, detail='Горизонтальное отражение фото')
            if self.current_file == path:
                self.current_image = image
                self._display_current_image()
                self.refresh_thumbnail_ribbon()
            self.statusBar().showMessage('Отражение сохранено · ' + path.name, 3500)
        self.update_controls()

    # ---------- Zoom ----------
    def set_zoom_percent(self, value):
        value = max(25, min(400, int(value)))
        if self.zoom_slider.value() != value:
            self.zoom_slider.blockSignals(True)
            self.zoom_slider.setValue(value)
            self.zoom_slider.blockSignals(False)
        self.zoom_reset_btn.setText(f"{value}%")
        self.image_label.set_zoom_percent(value)
        self.video_canvas.set_zoom_percent(value)
        if self.current_file and self.current_file.suffix.lower() in IMAGE_EXTENSIONS:
            self._display_current_image()

    def change_zoom(self, delta):
        self.set_zoom_percent(self.zoom_slider.value() + int(delta))

    def reset_zoom(self):
        self.set_zoom_percent(100)

    def _on_media_viewport_resized(self):
        # On narrow windows put navigation alongside the counter to leave
        # enough width for a full-height phone frame.
        available = self.viewer_widget.width()-2*(self.left_nav_btn.width()+self.viewer_row.spacing())
        side = self.fullscreen_mode or available >= self.viewer_widget.height()*9/16
        if side != self.side_navigation:
            self.side_navigation = side
            target = self.viewer_row if side else self.counter_row
            target.insertWidget(0,self.left_nav_btn,0,Qt.AlignVCenter)
            target.addWidget(self.right_nav_btn,0,Qt.AlignVCenter)
            self.progress_label.setMinimumWidth(0 if not side else 144)
            self.left_nav_btn.show()
            self.right_nav_btn.show()
            self.update_progress()
        # V4.5: QStackedLayout owns the image-page geometry. Do not manually
        # force ImageCanvas to an early/stale contentsRect; that was the source
        # of the tiny effective viewport seen in V4.3/V4.4.
        if self.current_file and self.current_file.suffix.lower() in IMAGE_EXTENSIONS:
            self.image_label.update()
        elif self.current_file and self.current_file.suffix.lower() in VIDEO_EXTENSIONS:
            # The dedicated video host is expanded by QStackedLayout first.
            # Queue the fit one event-loop turn later so it uses final geometry.
            QTimer.singleShot(0, self, self.video_canvas.fit_to_parent)

    # ---------- Categories ----------
    def build_category_buttons(self):
        while self.category_layout.count():
            item = self.category_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.hide()
                widget.deleteLater()
        self.category_buttons = {}

        for item in self.categories:
            name = item["name"]
            shortcut = item.get("shortcut", "")
            action_label = ACTION_LABELS.get(item.get("action", "rename"), "Переименовать")
            button = CategoryButton(item, action_label)
            button.setToolTip(name + (f"\nКлавиша: {shortcut}" if shortcut else ""))
            button.setMinimumHeight(56)
            button.clicked.connect(
                lambda checked=False, category=name: self.on_category_button(category, checked)
            )
            self.category_buttons[name] = button
        self.reflow_categories()
        self.rebuild_category_shortcuts()

    def reorder_category(self, source, before):
        moving = next((item for item in self.categories if item['name'] == source), None)
        if moving is None or source == before:
            return
        self.categories.remove(moving)
        index = next((i for i, item in enumerate(self.categories) if item['name'] == before), len(self.categories))
        self.categories.insert(index, moving)
        self.build_category_buttons()
        self._persist_settings()

    def category_config(self, name):
        for item in self.categories:
            if item["name"] == name:
                return item
        return None

    def on_category_button(self, category, checked):
        self.activate_category(category)

    def activate_category(self, category):
        self.process_categories([category])

    def set_loop_video(self, enabled):
        self._refresh_toggle_labels()
        self._persist_settings()

    def set_sound_enabled(self, enabled):
        self._refresh_toggle_labels()
        self._sync_video_audio()
        self._persist_settings()

    def set_video_volume(self, value):
        value = max(0, min(200, int(value)))
        if self.volume_slider.value() != value:
            self.volume_slider.setValue(value)
            return
        self._sync_video_audio()

    def _refresh_audio_devices(self):
        if USE_MPV:  # mpv follows the default WASAPI endpoint
            return
        device = QMediaDevices.defaultAudioOutput()
        for slot in self.video_slots:
            if slot['audio'].device() != device:
                slot['audio'].setDevice(device)
        self._sync_video_audio()

    def _sync_video_audio(self):
        for index, slot in enumerate(self.video_slots):
            active = index == self.active_video_slot and slot['path'] == self.current_file and not slot['preloading'] and slot['path'] is not None
            player, audio = slot['player'], slot['audio']
            if audio.isMuted() == active:
                audio.setMuted(not active)
            volume = self.volume_slider.value() / 100 if hasattr(self, 'volume_slider') else 1.
            if USE_MPV:
                audio.setVolume(volume)
                continue
            slot['boost'].set_gain(volume if active else min(1., volume))
            if active:
                if player.audioOutput() is not audio:
                    player.setAudioOutput(audio)
                select_playable_audio(player)

    def _category_sets_available(self):
        return not (self.active_file_operation or self.file_operation_queue or self.active_audio_removal
                    or (self.current_file and self.file_reservations.is_busy(self.current_file)))

    def _can_change_category_tab(self):
        if self._category_sets_available():
            return True
        self.statusBar().showMessage('Дождитесь завершения операции перед изменением вкладок.', 5000)
        return False

    def _show_category_set(self, rebuild_tabs=False):
        self.categories = self.category_sets.select(self.category_sets.active_id)
        self.build_category_buttons()
        self.scroll.verticalScrollBar().setValue(0)
        if rebuild_tabs:
            self.category_tabs.set_tabs(self.category_sets.tabs, self.category_sets.active_id)
        else:
            self.category_tabs.select(self.category_sets.active_id)
        self._persist_settings()
        self.update_controls()

    def switch_category_tab(self, identifier):
        if identifier == self.category_sets.active_id:
            return
        if not self._can_change_category_tab():
            self.category_tabs.bar.blockSignals(True)
            self.category_tabs.select(self.category_sets.active_id)
            self.category_tabs.bar.blockSignals(False)
            return
        self._persist_settings()
        self.category_sets.select(identifier)
        self._show_category_set()

    def _new_category_tab(self, copy_current=False):
        if not self._can_change_category_tab():
            return
        self._persist_settings()
        name = self.category_sets.unique_name(self.category_sets.active['name'] + ' — копия' if copy_current else 'Новый набор')
        categories = self.categories if copy_current else [dict(name='Категория 1', shortcut='1', action='rename', destination='')]
        dialog = CategoriesDialog(categories, self, tab_name=name, existing_names=self.category_sets.names_except())
        dialog.setWindowTitle('Сохранить копию вкладки' if copy_current else 'Новая вкладка с категориями')
        try:
            if dialog.exec():
                self.category_sets.create(dialog.result_name(), dialog.result_categories())
                self._show_category_set(rebuild_tabs=True)
        finally:
            dialog.deleteLater()

    def create_category_tab(self):
        self._new_category_tab()

    def copy_category_tab(self):
        self._new_category_tab(copy_current=True)

    def rename_category_tab(self):
        if not self._can_change_category_tab():
            return
        name, accepted = QInputDialog.getText(self, 'Переименовать вкладку', 'Название вкладки:',
                                             text=self.category_sets.active['name'])
        if not accepted:
            return
        try:
            self.category_sets.rename(self.category_sets.active_id, name)
        except ValueError as exc:
            QMessageBox.warning(self, APP_NAME, str(exc))
            return
        self._persist_settings()
        self.category_tabs.set_tabs(self.category_sets.tabs, self.category_sets.active_id)

    def delete_category_tab(self):
        if not self._can_change_category_tab() or len(self.category_sets.tabs) == 1:
            return
        name = self.category_sets.active['name']
        answer = QMessageBox.question(self, 'Удалить вкладку',
            f'Удалить вкладку «{name}» и её категории? Фото и видео останутся на месте.',
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        self.category_sets.delete(self.category_sets.active_id)
        self._show_category_set(rebuild_tabs=True)

    def edit_categories(self):
        if not self._can_change_category_tab():
            return
        tab = self.category_sets.active
        dialog = CategoriesDialog(self.categories, self, tab_name=tab['name'],
                                  existing_names=self.category_sets.names_except(tab['id']))
        try:
            if dialog.exec():
                self.categories = dialog.result_categories()
                self.category_sets.update_active(self.categories, dialog.result_name())
                self._show_category_set(rebuild_tabs=True)
        finally:
            dialog.deleteLater()

    def sanitize_category(self, category):
        return sanitize_category(category)

    def _folder_dialog_start(self):
        last = str(self.settings.get("last_folder", ""))
        return last if last and Path(last).is_dir() else str(Path.home())

    def open_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку", self._folder_dialog_start())
        if folder:
            self.load_folder(Path(folder))

    def open_last_folder(self):
        last = str(self.settings.get("last_folder", ""))
        if last and Path(last).is_dir():
            self.load_folder(Path(last))

    def open_file(self):
        filters = (
            "Media files (*.jpg *.jpeg *.png *.bmp *.gif *.webp *.tif *.tiff *.heic *.heif "
            "*.mp4 *.mov *.mkv *.avi *.wmv *.m4v *.webm *.mpeg *.mpg)"
        )
        filename, _ = QFileDialog.getOpenFileName(
            self, "Выберите файл", self._folder_dialog_start(), filters
        )
        if filename:
            selected = Path(filename)
            self.load_folder(selected.parent, selected=selected)

    def load_folder(self, folder_path: Path, selected: Path | None = None):
        if self.active_file_operation is not None or self.file_operation_queue:
            QMessageBox.information(
                self, APP_NAME,
                "Сначала дождитесь завершения фонового копирования/перемещения, затем можно открыть другую папку."
            )
            return
        if self._folder_task is not None:
            self._folder_task.cancelled.set()
        self._folder_generation += 1
        self._folder_selected = selected
        self._loading_batch_targets.clear()
        self._folder_loading = True
        self._folder_task = task = FolderLoadTask(folder_path, self._folder_generation)
        task.signals.loaded.connect(self._on_folder_loaded)
        task.signals.loaded.connect(lambda *_args, t=task: None)
        self.statusBar().showMessage('Открываем папку…')
        self.loading_pool.start(task, 1)

    def _on_folder_loaded(self, generation, folder, files, error):
        if generation != self._folder_generation or self._loading_closed:
            return
        self._folder_task = None
        self._folder_loading = False
        self.statusBar().clearMessage()
        if error:
            QMessageBox.warning(self, APP_NAME, 'Не удалось открыть папку:\n' + error)
            return
        if self.active_file_operation is not None or self.file_operation_queue:
            self.statusBar().showMessage('Открытие папки отменено: выполняется операция с файлами.', 7000)
            return
        if self._loading_batch_targets:
            renamed = self._loading_batch_targets
            files = list(dict.fromkeys([renamed.get(path, path) for path in files] +
                                       [p for p in renamed.values() if p.exists()]))
            self._folder_selected = renamed.get(self._folder_selected, self._folder_selected)
            self._loading_batch_targets = {}
        if not files:
            QMessageBox.information(self, APP_NAME, "В этой папке нет поддерживаемых фото или видео.")
            return

        selected, folder_path = self._folder_selected, Path(folder)
        self._view_folder = folder_path
        self.stop_all_video()
        self.files = files
        self._clear_image_cache()
        self.thumbnail_cache.clear()
        self.pending_thumbnail_loads.clear()
        self.undo_stack.clear()
        if selected is not None:
            try:
                self.current_index = self.files.index(selected)
            except ValueError:
                self.current_index = 0
        else:
            self.current_index = 0
        self.settings["last_folder"] = str(folder_path)
        self._persist_settings()
        self._update_last_folder_button()
        self.show_current_file()

    # ---------- Image cache / preload ----------
    def _image_bytes(self, image: QImage) -> int:
        try:
            return int(image.sizeInBytes())
        except Exception:
            return max(0, image.width() * image.height() * 4)

    def _clear_image_cache(self):
        self.image_cache.clear()
        self.image_cache_states.clear()
        self.image_cache_bytes = 0
        self.pending_image_loads.clear()

    def _cache_image(self, path: Path, image: QImage):
        if image.isNull():
            return
        key = str(path)
        if key in self.image_cache:
            old = self.image_cache.pop(key)
            self.image_cache_bytes -= self._image_bytes(old)
        try:
            state = file_state(path)
        except OSError:
            return
        self.image_cache_states[key] = state
        self.image_cache[key] = image
        self.image_cache.move_to_end(key)
        self.image_cache_bytes += self._image_bytes(image)
        while (
            len(self.image_cache) > IMAGE_CACHE_MAX_ITEMS
            or self.image_cache_bytes > IMAGE_CACHE_MAX_BYTES
        ) and self.image_cache:
            evicted_key, evicted = self.image_cache.popitem(last=False)
            self.image_cache_states.pop(evicted_key, None)
            self.image_cache_bytes -= self._image_bytes(evicted)

    def _take_cached_image(self, path: Path) -> QImage:
        key = str(path)
        try:
            valid = self.image_cache_states.get(key) == file_state(path)
        except OSError:
            valid = False
        if not valid:
            self._drop_cache_path(path)
            return QImage()
        image = self.image_cache.get(key)
        if image is None:
            return QImage()
        self.image_cache.move_to_end(key)
        return image

    def _request_image_preload(self, path: Path, foreground=False):
        key = str(path)
        if self.file_reservations.is_busy(path) or not self._take_cached_image(path).isNull() or key in self.pending_image_loads or not path.exists():
            return
        self.pending_image_loads.add(key)
        task = ImageLoadTask(path, self.image_revisions.get(key, 0))
        task.signals.loaded.connect(lambda p, image, revision, t=task:
                                    self._on_image_preloaded(p, image, revision, t.state))
        # Keep task/signals alive until the queued signal is delivered.
        task.signals.loaded.connect(lambda _p, _i, _r, t=task: None)
        (self.loading_pool if foreground else self.thread_pool).start(task)

    def _on_image_preloaded(self, path_str, image, revision=0, expected=None):
        self.pending_image_loads.discard(path_str)
        if self._loading_closed:
            return
        if revision != self.image_revisions.get(path_str, 0):
            return
        path = Path(path_str)
        try:
            if expected is not None and expected != file_state(path):
                return
        except OSError:
            return
        if not image.isNull() and path.exists():
            self._cache_image(path, image)
        if path == self.current_file and path.suffix.lower() in IMAGE_EXTENSIONS:
            self.current_image = image
            if image.isNull():
                self.image_label.setText('Не удалось открыть изображение.')
            else:
                self._display_current_image()
            self.update_file_properties()

    def _preload_window(self):
        if not self.files or self.current_index < 0:
            return

        # Images around current file.
        start = max(0, self.current_index - IMAGE_PRELOAD_BACKWARD)
        end = min(len(self.files), self.current_index + IMAGE_PRELOAD_FORWARD + 1)
        for idx in range(start, end):
            if idx == self.current_index:
                continue
            path = self.files[idx]
            if path.suffix.lower() in IMAGE_EXTENSIONS:
                self._request_image_preload(path)

    def _preload_video_window(self):
        if (self._loading_closed or not self.files or not self.current_file or self.current_index < 0
                or self.timeline_dragging or self.active_editor or self.active_audio_removal):
            return
        # Wait until the foreground decoder has delivered its first frame.
        if self.current_file.suffix.lower() in VIDEO_EXTENSIONS:
            slot = self.video_slots[self.active_video_slot]
            if slot['path'] != self.current_file or not (slot.get('native_ready') or 'presented_frame' in slot):
                return

        if USE_MPV and self.preload_budget.busy(self._active_player()):
            self.preload_timer.start(750)
            return
        upcoming = []
        scan_end = min(len(self.files), self.current_index + VIDEO_SCAN_AHEAD + 1)
        for idx in range(self.current_index + 1, scan_end):
            path = self.files[idx]
            if path.suffix.lower() in VIDEO_EXTENSIONS and path.exists() and not self.file_reservations.is_busy(path):
                upcoming.append(path)
                if len(upcoming) >= VIDEO_PRELOAD_COUNT:
                    break
        self._ensure_video_preloaded(upcoming)


    # ---------- Thumbnail ribbon ----------
    def _video_placeholder_icon(self, path: Path) -> QIcon:
        pix = QPixmap(140, 84)
        pix.fill(Qt.black)
        painter = QPainter(pix)
        painter.setPen(Qt.white)
        painter.setBrush(Qt.white)
        cx, cy = 70, 38
        points = [(cx - 12, cy - 18), (cx - 12, cy + 18), (cx + 20, cy)]
        from PySide6.QtGui import QPolygon
        from PySide6.QtCore import QPoint
        painter.drawPolygon(QPolygon([QPoint(x, y) for x, y in points]))
        painter.drawText(6, 78, path.suffix.upper().lstrip('.'))
        painter.end()
        return QIcon(pix)

    def _cache_thumbnail(self, path: Path, image: QImage):
        if image.isNull():
            return
        key = str(path)
        thumb = image.scaled(140, 84, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.thumbnail_cache[key] = thumb
        self.thumbnail_cache.move_to_end(key)
        while len(self.thumbnail_cache) > 200:
            self.thumbnail_cache.popitem(last=False)
        self._update_thumbnail_for_path(path, thumb)

    def _request_thumbnail(self, path: Path):
        key = str(path)
        if key in self.thumbnail_cache or key in self.pending_thumbnail_loads:
            return
        if path.suffix.lower() not in IMAGE_EXTENSIONS or not path.exists():
            return
        self.pending_thumbnail_loads.add(key)
        task = ThumbnailTask(path, revision=self.image_revisions.get(key, 0))
        task.signals.loaded.connect(self._on_thumbnail_loaded)
        task.signals.loaded.connect(lambda _p, _i, _r, t=task: None)
        self.thread_pool.start(task)

    def _on_thumbnail_loaded(self, path_str, image, revision=0):
        self.pending_thumbnail_loads.discard(path_str)
        if revision != self.image_revisions.get(path_str, 0):
            return
        if not image.isNull():
            self._cache_thumbnail(Path(path_str), image)

    def _update_thumbnail_for_path(self, path: Path, image: QImage):
        key = str(path)
        if not image.isNull():
            self.thumbnail_cache[key] = image.scaled(140, 84, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        for i in range(self.thumbnail_list.count()):
            item = self.thumbnail_list.item(i)
            if item.data(Qt.UserRole + 1) == key:
                cached = self.thumbnail_cache.get(key)
                if cached is not None and not cached.isNull():
                    item.setIcon(QIcon(QPixmap.fromImage(cached)))

    def refresh_thumbnail_ribbon(self):
        self.ribbon_updating = True
        self.thumbnail_list.clear()
        if not self.thumbnail_toggle_btn.isChecked():
            self.ribbon_updating = False
            return
        if not self.files or self.current_index < 0:
            self.ribbon_updating = False
            return
        start = max(0, self.current_index - 12)
        end = min(len(self.files), self.current_index + 13)
        selected_item = None
        for index in range(start, end):
            path = self.files[index]
            item = QListWidgetItem(path.name)
            item.setToolTip(str(path))
            item.setData(Qt.UserRole, index)
            item.setData(Qt.UserRole + 1, str(path))
            cached = self.thumbnail_cache.get(str(path))
            if cached is not None and not cached.isNull():
                item.setIcon(QIcon(QPixmap.fromImage(cached)))
            elif path.suffix.lower() in VIDEO_EXTENSIONS:
                item.setIcon(self._video_placeholder_icon(path))
            else:
                self._request_thumbnail(path)
            self.thumbnail_list.addItem(item)
            if index == self.current_index:
                selected_item = item
        if selected_item is not None:
            selected_item.setSelected(True)
            self.thumbnail_list.setCurrentItem(selected_item)
            self.thumbnail_list.scrollToItem(selected_item, QAbstractItemView.ScrollHint.PositionAtCenter)
        self.ribbon_updating = False

    def on_thumbnail_clicked(self, item):
        if self.ribbon_updating or item is None:
            return
        index = item.data(Qt.UserRole)
        if isinstance(index, int) and 0 <= index < len(self.files):
            self.current_index = index
            self.show_current_file()

    # ---------- Video ----------
    def _create_video_slot(self, index):
        sink = QVideoSink(self)
        if USE_MPV:
            player = MpvPlayer(self)
            audio = player.audio
            player.frameReady.connect(lambda i=index: self._mpv_ready(i))
            player.thumbnailReady.connect(lambda image, i=index: self._cache_thumbnail(
                self.video_slots[i]['path'], image) if self.video_slots[i]['path'] else None)
        else:
            player = QMediaPlayer(self)
            audio = QAudioOutput(self)
            player.setAudioOutput(audio)
            player.setVideoOutput(sink)
            player.tracksChanged.connect(self._sync_video_audio)
        audio.setVolume(1.)
        audio.setMuted(True)
        slot = {
            "player": player,
            "audio": audio,
            "boost": None if USE_MPV else PlaybackBoost(player, audio),
            "sink": sink,
            "path": None,
            "preloading": False,
            "frame_ms": 33.333,
            "last_frame_start_us": None,
            "metadata_rotation": None,
            "frame_size": QSize(),
            "observed_rotation": 0,
            "display_rotation": 0,
        }
        # Never enter Python on a decoder thread while the GUI stops a player.
        sink.videoFrameChanged.connect(
            lambda frame, i=index: self._on_video_frame(i, frame), Qt.QueuedConnection)
        player.mediaStatusChanged.connect(lambda status, i=index: self._on_media_status(i, status))
        player.positionChanged.connect(lambda pos, i=index: self._on_position_changed(i, pos))
        player.durationChanged.connect(lambda dur, i=index: self._on_duration_changed(i, dur))
        if not USE_MPV:
            player.metaDataChanged.connect(lambda i=index: self._on_metadata_changed(i))
        player.playbackStateChanged.connect(lambda state, i=index: self._on_playback_state_changed(i, state))
        player.errorOccurred.connect(lambda error, error_string, i=index: self._on_media_error(i, error, error_string))
        return slot

    def _stop_slot(self, index, clear_source=True):
        if index == self.active_video_slot:
            self.live_frames.reset()
            self.preview_seeker.cancel()
            self.timeline_dragging = False
            self._scrub_was_playing = False
        slot = self.video_slots[index]
        slot["path"] = None
        slot.pop('native_ready', None)
        if slot['boost']:
            slot['boost'].reset()
        # stop() emits LoadedMedia synchronously. Re-entering the audio
        # renderer from that callback can deadlock during rapid navigation.
        with QSignalBlocker(slot["player"]):
            slot["player"].stop()
            if clear_source:
                slot["player"].setSource(QUrl())
        slot["sink"].setVideoFrame(QVideoFrame())
        slot.pop("ready_frame", None)
        slot.pop("preload_signature", None)
        slot.pop("preview_source", None)
        slot.pop("source_info", None)
        slot.pop("restore_preview", None)
        slot.pop("pause_preview_at", None)
        slot.pop('restore_after_audio', None)
        slot["preloading"] = False
        slot.pop("presented_frame", None)
        slot.pop("source_rotations", None)
        slot["last_frame_start_us"] = None
        slot["metadata_rotation"] = None
        slot["frame_size"] = QSize()
        slot["observed_rotation"] = 0
        slot["display_rotation"] = 0
        slot["audio"].setMuted(True)

    def stop_all_video(self):
        self.preload_timer.stop()
        self.preview_cache.cancel()
        for i in range(len(self.video_slots)):
            self._stop_slot(i)
        self.video_canvas.clear()
        self._reset_timeline()

    def stop_active_video(self):
        self.preview_cache.cancel()
        self._stop_slot(self.active_video_slot)
        self.video_canvas.clear()
        self._reset_timeline()

    def _find_video_slot(self, path: Path):
        for index, slot in enumerate(self.video_slots):
            if slot["path"] == path:
                return index
        return None

    def _free_video_slot(self, protected_paths=None):
        protected_paths = set(protected_paths or [])
        for i, slot in enumerate(self.video_slots):
            if i != self.active_video_slot and slot["path"] is None:
                return i
        for i, slot in enumerate(self.video_slots):
            if i != self.active_video_slot and slot["path"] not in protected_paths:
                self._stop_slot(i)
                return i
        return None

    def _toggle_smooth_preview(self, enabled):
        self.settings['smooth_video_preview'] = bool(enabled)
        self._ensure_video_preloaded([])
        self.preload_timer.start(250)
        self._persist_settings()
        self.live_frames.reset()
        self.preview_cache.cancel()
        player = self._active_player()
        if not player:
            return
        slot = self.video_slots[self.active_video_slot]
        if not enabled and slot.get('preview_source'):
            restore = dict(position=player.position(), playing=player.playbackState() == QMediaPlayer.PlayingState)
            slot.pop('preview_source', None)
            self._switch_preview_source(self.current_file, restore)
        else:
            self.refresh_paused_frame()
            if enabled:
                self._request_optimized_preview(self.current_file)
        self.update_file_properties()

    def _request_optimized_preview(self, path):
        if USE_MPV:
            return
        if (path != self.current_file or not self._active_player() or
                not self.smooth_preview_action.isChecked() or self.file_reservations.is_busy(path) or
                self.preview_cache.path == path or self.timeline_dragging or
                self.video_slots[self.active_video_slot].get('preview_source') or
                self._active_player().playbackState() == QMediaPlayer.PlayingState):
            return
        self.preview_cache.request(path)

    def _optimized_preview_ready(self, path, preview, info):
        if self.preview_cache.path != path:
            return
        try:
            if preview.stem != cache_key(path, video_signature(path)):
                return
        except OSError:
            return
        if (path != self.current_file or not self._active_player() or
                self.file_reservations.is_busy(path) or not self.smooth_preview_action.isChecked()):
            return
        if self.timeline_dragging:
            QTimer.singleShot(200, self, lambda: self._optimized_preview_ready(path, preview, info))
            return
        slot = self.video_slots[self.active_video_slot]
        player = slot['player']
        if slot.get('preview_source') == preview:
            return
        slot['source_info'] = info
        slot['metadata_rotation'] = 0
        slot['preview_source'] = preview
        restore = dict(position=player.position(), playing=player.playbackState() == QMediaPlayer.PlayingState)
        self._switch_preview_source(preview, restore)
        self.statusBar().showMessage('Просмотр до 720p · исходник не изменён', 9000)
        self.update_file_properties()

    def _switch_preview_source(self, path, restore):
        slot = self.video_slots[self.active_video_slot]
        player = slot['player']
        if hasattr(self, 'live_frames'):
            self.live_frames.reset()
        held_frame = self.video_canvas.videoSink().videoFrame()
        self.preview_seeker.cancel()
        slot.pop('restore_preview', None)
        slot.pop('pause_preview_at', None)
        # Stop the old backend before arming restoration. Stopping buffered
        # media itself emits LoadedMedia; it must not start the old source again.
        player.stop()
        slot['restore_preview'] = restore
        player.setSource(QUrl.fromLocalFile(str(path)))
        if held_frame.isValid():
            self.video_canvas.videoSink().setVideoFrame(held_frame)

    def _mpv_ready(self, index):
        slot = self.video_slots[index]
        player = slot['player']
        if not player.ready or not slot['path']:
            return
        if slot['preloading']:
            if self.thumbnail_toggle_btn.isChecked() and str(slot['path']) not in self.thumbnail_cache:
                player.request_thumbnail()
            return
        if index != self.active_video_slot or slot['path'] != self.current_file:
            return
        if not slot.get('native_ready'):
            slot['native_ready'] = True
            slot['frame_ms'] = 1000 / (player.fps or 30.)
            self.video_canvas.set_video_geometry(player.size, player.base_rotation)
            self.refresh_paused_frame()
            player.surface.show()
            player.surface.raise_()
            self.update_file_properties()
            self.preload_timer.start(300)
        self.preview_seeker.seek_completed()

    def _video_source(self, slot, path):
        if USE_MPV:
            slot['player'].attach(self.video_canvas, self.smooth_preview_action.isChecked())
            return path
        if self.smooth_preview_action.isChecked():
            cached = cached_preview(path)
            if cached:
                slot['preview_source'], slot['source_info'] = cached
                return cached[0]
        return path

    def _start_video_fresh(self, path: Path):
        # Keep the original file identity even when playing a validated seek cache.
        self._stop_slot(self.active_video_slot)
        slot = self.video_slots[self.active_video_slot]
        # A reused accelerated player can retain the previous audio clock.
        # Recreate the audio renderer before loading the next source so video
        # does not wait for buffered audio from the previous clip.
        if not USE_MPV:
            slot['player'].setAudioOutput(None)
            slot['player'].setAudioOutput(slot['audio'])
            slot["player"].setVideoOutput(slot["sink"])
        slot["path"] = path
        slot["preloading"] = False
        slot["audio"].setMuted(False)
        slot["player"].setPlaybackRate(float(self.speed_combo.currentData() or 1.0))
        slot["player"].setSource(QUrl.fromLocalFile(str(self._video_source(slot, path))))
        self._sync_video_audio()
        slot["player"].play()

    def _activate_preloaded_video(self, index, path: Path):
        old_active = self.active_video_slot
        if old_active != index:
            # Emptying the previous FFmpeg source can block for tens of ms.
            # Silence it now and let Qt paint the new frame before releasing it.
            self._stop_slot(old_active, clear_source=False)
            old = self.video_slots[old_active]
            def release_previous():
                if self.video_slots[old_active] is old and old['path'] is None:
                    old['player'].setSource(QUrl())
            QTimer.singleShot(16, self, release_previous)
        self.active_video_slot = index
        slot = self.video_slots[index]
        slot["preloading"] = False
        slot.pop("preload_signature", None)
        if USE_MPV:
            self._mpv_ready(index)
        first = slot.pop("ready_frame", None)
        self._refresh_slot_metadata_rotation(index)
        if first is not None:
            self._on_active_native_video_frame(first)
        slot["player"].setPlaybackRate(float(self.speed_combo.currentData() or 1.0))
        self._sync_video_audio()
        slot["player"].play()
        self._on_duration_changed(index, slot["player"].duration())
        self._on_position_changed(index, slot["player"].position())

    def _preload_video(self, path: Path, protected_paths):
        existing = self._find_video_slot(path)
        if existing is not None:
            return
        index = self._free_video_slot(protected_paths)
        if index is None:
            return
        slot = self.video_slots[index]
        try:
            slot["preload_signature"] = video_signature(path)
        except OSError:
            return
        slot["path"] = path
        slot["preloading"] = True
        slot["audio"].setMuted(True)
        player = slot["player"]
        player.setPlaybackRate(float(self.speed_combo.currentData() or 1.0))
        player.setSource(QUrl.fromLocalFile(str(self._video_source(slot, path))))
        # Prime the decoder in paused state. Never run a second playback
        # clock, consume the opening audio, or seek back through the first GOP.
        player.pause()

    def _preload_matches(self, slot, path):
        try:
            return (slot["preloading"] and slot["player"].mediaStatus() != QMediaPlayer.InvalidMedia
                    and not self.file_reservations.is_busy(path)
                    and slot.get("preload_signature") == video_signature(path)
                    and (not slot.get("preview_source") or slot["preview_source"].is_file()))
        except OSError:
            return False

    def _ensure_video_preloaded(self, paths):
        protected = set(paths)
        if self.current_file and self.current_file.suffix.lower() in VIDEO_EXTENSIONS:
            protected.add(self.current_file)

        # Drop stale inactive preloaders.
        for i, slot in enumerate(self.video_slots):
            if i == self.active_video_slot:
                continue
            if slot["path"] is not None and slot["path"] not in protected:
                self._stop_slot(i)
        for path in paths:
            self._preload_video(path, protected)

    def _frame_rotations(self, frame):
        surface_rotation = 0
        frame_rotation = 0
        try:
            fmt = frame.surfaceFormat()
            if hasattr(fmt, "rotation"):
                surface_rotation = rotation_degrees(fmt.rotation())
        except Exception:
            pass
        try:
            if hasattr(frame, "rotation"):
                frame_rotation = rotation_degrees(frame.rotation())
            elif hasattr(frame, "rotationAngle"):
                frame_rotation = rotation_degrees(frame.rotationAngle())
        except Exception:
            pass
        return surface_rotation % 360, frame_rotation % 360

    def _refresh_slot_metadata_rotation(self, index):
        slot = self.video_slots[index]
        try:
            value = self._metadata_value(slot["player"].metaData(), "Orientation")
            if value is None:
                slot["metadata_rotation"] = None
            else:
                slot["metadata_rotation"] = int(value) % 360
        except Exception:
            slot["metadata_rotation"] = None

    def _corrected_rotation_for_frame(self, slot, frame):
        if slot.get('presented_frame') is not None and frame == slot['presented_frame']:
            surface_rotation, frame_rotation = slot['source_rotations']
        else:
            surface_rotation, frame_rotation = self._frame_rotations(frame)
            slot['source_rotations'] = surface_rotation, frame_rotation
        observed_total = (surface_rotation + frame_rotation) % 360
        metadata_rotation = slot.get("metadata_rotation")

        # Qt normally exposes container rotation through the frame/surface.
        # Some phone files expose it only through QMediaMetaData::Orientation;
        # use that as a fallback only when the frame itself says "0°" to avoid
        # double-rotating correctly tagged videos.
        base_total = observed_total
        if observed_total == 0 and metadata_rotation in (90, 180, 270):
            base_total = metadata_rotation

        desired_total = (base_total + self.video_canvas.manual_rotation) % 360
        desired_frame_rotation = (desired_total - surface_rotation) % 360
        return surface_rotation, frame_rotation, observed_total, desired_total, desired_frame_rotation

    def _on_active_native_video_frame(self, frame):
        if not frame or not frame.isValid():
            return
        if not self.current_file or self.current_file.suffix.lower() not in VIDEO_EXTENSIONS:
            return
        slot = self.video_slots[self.active_video_slot]
        if slot.get("path") != self.current_file or slot.get("preloading"):
            return

        size = frame.size()
        if size.isValid():
            slot["frame_size"] = QSize(size)

        # Frame duration is needed only for one-frame stepping. Avoid doing
        # timestamp arithmetic and image conversion on every decoded frame.
        try:
            rate = float(frame.streamFrameRate())
            if rate > 1.0:
                slot["frame_ms"] = 1000.0 / rate
        except Exception:
            pass

        surface_rotation, frame_rotation, observed_total, desired_total, desired_frame_rotation = \
            self._corrected_rotation_for_frame(slot, frame)
        slot["observed_rotation"] = observed_total
        slot["display_rotation"] = desired_total
        self.video_canvas.set_video_geometry(size, desired_total - self.video_canvas.manual_rotation, observed_total)

        # QVideoWidget renders the frame with Qt's native GPU video renderer.
        # QGraphicsVideoItem.paint maps it to a CPU image on every frame.
        if frame != slot.get('presented_frame'):
            slot['original_mirror'] = frame.mirrored()
        if "presented_frame" not in slot:
            self.preload_timer.start(220)
        slot['presented_frame'] = QVideoFrame(frame)
        if self.video_canvas.videoSink().videoFrame() == frame:
            # The same shared frame may be rotated while paused or at EOF.
            # Re-submit it explicitly so the native window repaints as well.
            self.video_canvas.videoSink().setVideoFrame(QVideoFrame())
        set_video_frame_rotation(frame, desired_frame_rotation)
        frame.setMirrored(slot.get('original_mirror', False) ^ self.video_mirrored)
        self.video_canvas.videoSink().setVideoFrame(frame)
        self.preview_seeker.frame_ready(frame)
        pause_at = slot.get('pause_preview_at')
        if pause_at is not None and frame.startTime() / 1000 >= pause_at - 80:
            slot.pop('pause_preview_at', None)
            slot['player'].pause()
            # Decoding a long GOP can advance the playback clock before the
            # first frame reaches the GUI. Keep a paused viewer exactly there.
            slot['player'].setPosition(pause_at)

    def _on_video_frame(self, index, frame):
        """Present active frames natively; the inactive slot only preloads."""
        if not frame.isValid() or self.video_slots[index]['sink'].videoFrame() != frame:
            return  # A newer frame or a new file replaced this queued signal.
        if index == self.active_video_slot and not self.video_slots[index].get("preloading"):
            slot = self.video_slots[index]
            if not slot["path"] or slot["path"] != self.current_file:
                return
            self.live_frames.submit(frame, self.smooth_preview_action.isChecked(),
                                    slot['player'].playbackState() == QMediaPlayer.PlayingState and
                                    not self.timeline_dragging and 'pause_preview_at' not in slot)
            return
        slot = self.video_slots[index]
        if (not slot["path"] or not slot["preloading"] or "ready_frame" in slot
                or not frame.isValid()):
            return
        first = scale_frame(frame) if self.smooth_preview_action.isChecked() else QVideoFrame(frame)
        if first.isValid():
            slot["ready_frame"] = first
            if self.thumbnail_toggle_btn.isChecked():
                self._cache_thumbnail(slot["path"], oriented_video_frame_image(first))

    def _on_media_status(self, index, status):
        if index != self.active_video_slot:
            return
        restore = self.video_slots[index].get("restore_preview")
        if status == QMediaPlayer.LoadingMedia and restore:
            restore["loading"] = True
        if status in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
            self._sync_video_audio()
            self._restore_after_audio_removal(index)
            restore = self.video_slots[index].get("restore_preview")
            # setSource can emit LoadedMedia for the OLD source while stopping
            # it. Restore only after LoadingMedia for the NEW source was seen.
            if restore and restore.get("loading"):
                self.video_slots[index].pop("restore_preview", None)
                player = self.video_slots[index]["player"]
                player.setPosition(restore["position"])
                if not restore["playing"]:
                    self.video_slots[index]["pause_preview_at"] = restore["position"]
                player.play()
        if status == QMediaPlayer.MediaStatus.EndOfMedia and self.loop_btn.isChecked():
            slot = self.video_slots[index]
            if slot["path"] == self.current_file:
                slot["player"].setPosition(0)
                slot["player"].play()

    def _on_position_changed(self, index, position):
        if index != self.active_video_slot:
            return
        slot = self.video_slots[index]
        if slot["path"] != self.current_file or slot["preloading"]:
            return
        duration = max(0, int(slot["player"].duration()))
        if duration > 0 and not self.timeline_dragging:
            value = int(max(0, min(1000, position * 1000 / duration)))
            self.timeline.blockSignals(True)
            self.timeline.setValue(value)
            self.timeline.blockSignals(False)
        self.time_label.setText(f"{format_millis(position)} / {format_millis(duration)}")
        if not self.timeline_dragging:
            self.waveform.set_position(position / 1000)

    def _on_duration_changed(self, index, duration):
        if index == self.active_video_slot:
            self._on_position_changed(index, self.video_slots[index]["player"].position())
            self.update_file_properties()

    def _on_playback_state_changed(self, index, state):
        if index != self.active_video_slot:
            return
        if state == QMediaPlayer.PlayingState:
            if self.preview_cache.tasks:
                self.preview_cache.cancel()
            self._sync_video_audio()
        elif state == QMediaPlayer.PausedState and USE_MPV:
            if self.thumbnail_toggle_btn.isChecked() and str(self.current_file) not in self.thumbnail_cache:
                self.video_slots[index]['player'].request_thumbnail()
        elif state == QMediaPlayer.PausedState:
            QTimer.singleShot(0, self, self._cache_paused_video_thumbnail)
            QTimer.singleShot(1200, self, lambda p=self.current_file: self._request_optimized_preview(p))
        self.play_btn.set_playing(state == QMediaPlayer.PlaybackState.PlayingState)

    def _cache_paused_video_thumbnail(self):
        player = self._active_player()
        if (not player or player.playbackState() != QMediaPlayer.PausedState or
                self.timeline_dragging or str(self.current_file) in self.thumbnail_cache):
            return
        # Read back at most once, while paused, never on the first playing frame.
        frame = self.video_canvas.videoSink().videoFrame()
        if frame.isValid():
            image = oriented_video_frame_image(frame)
            if not image.isNull():
                self._cache_thumbnail(self.current_file, image)

    def _on_media_error(self, index, error, error_string):
        slot = self.video_slots[index]
        if slot.get("path") is None:
            return
        # Preload errors are logged silently; active-file errors are also visible in the log.
        detail = str(error_string or error)
        self.append_log("VIDEO_OPEN", slot["path"], status="ERROR", detail=detail)
        if index == self.active_video_slot and USE_MPV:
            self.statusBar().showMessage('Не удалось открыть видео: ' + detail, 9000)
        if index == self.active_video_slot and slot.get('preview_source'):
            slot.pop('preview_source', None)
            restore = dict(position=slot['player'].position(),
                           playing=slot['player'].playbackState() == QMediaPlayer.PlayingState)
            self._switch_preview_source(slot['path'], restore)
            self.statusBar().showMessage('Кэш недоступен. Размер кадра ограничивается при воспроизведении.', 9000)

    def _active_player(self):
        if not self.current_file or self.current_file.suffix.lower() not in VIDEO_EXTENSIONS:
            return None
        slot = self.video_slots[self.active_video_slot]
        if slot["path"] != self.current_file or slot["preloading"]:
            return None
        return slot["player"]

    def toggle_play_pause(self):
        self.preview_seeker.finish()
        player = self._active_player()
        if player is None:
            return
        if player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            player.pause()
        else:
            player.play()

    def seek_relative(self, delta_ms):
        self.preview_seeker.cancel()
        player = self._active_player()
        if player is None:
            return
        target = max(0, min(player.duration(), player.position() + int(delta_ms)))
        player.setPosition(target)

    def step_frame(self, direction):
        self.preview_seeker.cancel()
        player = self._active_player()
        if player is None:
            return
        slot = self.video_slots[self.active_video_slot]
        player.pause()
        frame_ms = max(1, int(round(slot.get("frame_ms", 33.333))))
        target = max(0, min(player.duration(), player.position() + direction * frame_ms))
        player.setPosition(target)

    def _timeline_moved(self, value):
        player = self._active_player()
        if player is None or player.duration() <= 0:
            return
        position = int(player.duration() * value / 1000)
        self.time_label.setText(f"{format_millis(position)} / {format_millis(player.duration())}")
        self.waveform.set_position(position / 1000)
        self.preview_seeker.request(position)

    def _timeline_pressed(self):
        player = self._active_player()
        self.timeline_dragging = True
        self._scrub_was_playing = bool(player and player.playbackState() == QMediaPlayer.PlayingState)
        if player:
            player.pause()
        self.preload_timer.stop()

    def _waveform_released(self):
        self.preview_seeker.finish()
        self.timeline_dragging = False
        self.preload_timer.start(300)
        player = self._active_player()
        if player and self._scrub_was_playing:
            player.play()

    def _timeline_released(self):
        player = self._active_player()
        if player is not None and player.duration() > 0:
            self.preview_seeker.request(int(player.duration() * self.timeline.value() / 1000))
        self._waveform_released()

    def set_playback_rate_from_combo(self):
        rate = float(self.speed_combo.currentData() or 1.0)
        player = self._active_player()
        if player is not None:
            player.setPlaybackRate(rate)

    def _reset_timeline(self):
        self.timeline.blockSignals(True)
        self.timeline.setValue(0)
        self.timeline.blockSignals(False)
        self.time_label.setText("00:00 / 00:00")
        self.play_btn.set_playing(False)


    def _metadata_value(self, metadata, key_name):
        try:
            key = getattr(QMediaMetaData.Key, key_name)
            return metadata.value(key)
        except Exception:
            return None

    def _on_metadata_changed(self, index):
        self._refresh_slot_metadata_rotation(index)
        if index == self.active_video_slot:
            # A few phone containers publish rotation only after metadata is
            # parsed. Re-present the current frame with that correction.
            try:
                slot = self.video_slots[self.active_video_slot]
                if not slot["path"] or slot["path"] != self.current_file:
                    return
                frame = slot["sink"].videoFrame()
                if not frame.isValid():
                    frame = slot.get("presented_frame", frame)
                if frame.isValid():
                    self.live_frames.submit(frame, self.smooth_preview_action.isChecked())
            except Exception:
                pass
            self.update_file_properties()

    def update_file_properties(self):
        for label in self.property_labels.values():
            label.setText("—")
        path = self.current_file
        if not path or not path.exists():
            return
        try:
            stat = path.stat()
            self.property_labels["size"].setText(human_size(stat.st_size))
            self.property_labels["created"].setText(datetime.fromtimestamp(stat.st_ctime).strftime("%Y-%m-%d %H:%M:%S"))
            self.property_labels["modified"].setText(datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"))
        except Exception:
            pass

        ext = path.suffix.lower()
        if ext in IMAGE_EXTENSIONS:
            self.property_labels["type"].setText("Фото")
            reader = QImageReader(str(path))
            reader.setAutoTransform(True)
            size = self.current_image.size() if not self.current_image.isNull() else reader.size()
            if size.isValid():
                self.property_labels["dimensions"].setText(f"{size.width()} × {size.height()}")
            try:
                fmt = bytes(reader.format()).decode("ascii", errors="ignore").upper()
                self.property_labels["format"].setText(fmt or path.suffix.upper().lstrip('.'))
            except Exception:
                self.property_labels["format"].setText(path.suffix.upper().lstrip('.'))
        elif ext in VIDEO_EXTENSIONS:
            self.property_labels["type"].setText("Видео")
            self.property_labels["format"].setText(path.suffix.upper().lstrip('.'))
            slot = self.video_slots[self.active_video_slot]
            if slot.get("path") == path:
                player = slot["player"]
                duration = int(player.duration() or 0)
                if duration:
                    self.property_labels["duration"].setText(format_millis(duration))
                try:
                    metadata = player.metaData()
                    resolution = self._metadata_value(metadata, "Resolution")
                    if resolution is not None and hasattr(resolution, "width"):
                        self.property_labels["dimensions"].setText(f"{resolution.width()} × {resolution.height()}")
                    fps = self._metadata_value(metadata, "VideoFrameRate")
                    if fps:
                        self.property_labels["fps"].setText(f"{float(fps):.3g}")
                    codec = self._metadata_value(metadata, "VideoCodec")
                    if codec is not None:
                        name = getattr(codec, "name", None) or str(codec)
                        self.property_labels["codec"].setText(str(name))
                    file_format = self._metadata_value(metadata, "FileFormat")
                    if file_format is not None:
                        name = getattr(file_format, "name", None) or str(file_format)
                        self.property_labels["format"].setText(str(name))
                except Exception:
                    pass
                original = slot.get('source_info')
                if original:
                    self.property_labels['dimensions'].setText(f"{round(original['width'])} × {round(original['height'])}")
                    from fractions import Fraction
                    try:
                        self.property_labels['fps'].setText(f"{float(Fraction(original['stream'].get('avg_frame_rate') or '0/1')):.3g}")
                    except (ValueError, ZeroDivisionError):
                        pass
                    self.property_labels['codec'].setText(original['stream'].get('codec_name', '—'))
                    self.property_labels['format'].setText(path.suffix.upper().lstrip('.'))
                if self.smooth_preview_action.isChecked():
                    self.property_labels['type'].setText('Видео · просмотр до 720p')

    # ---------- Display ----------
    def show_current_file(self):
        self.preload_timer.stop()
        self.wave_retry.stop()
        self.image_label.reset_pan()
        self.video_canvas.reset_pan()
        self.video_canvas.reset_manual_rotation()
        self.video_mirrored = False

        while self.files and 0 <= self.current_index < len(self.files):
            if self.files[self.current_index].exists():
                break
            self.files.pop(self.current_index)

        if not self.files or self.current_index < 0:
            self.current_file = None
            self.current_image = QImage()
            self.stop_all_video()
            self.image_label.clear()
            self.image_label.setText("Нет файлов для отображения.")
            self.media_pages.setCurrentWidget(self.image_label)
            self.image_label.show()
            self.video_canvas.hide()
            self.video_controls_widget.hide()
            self.filename_label.setText("")
            self.refresh_thumbnail_ribbon()
            self.update_file_properties()
            self.update_progress()
            self.update_controls()
            return

        if self.current_index >= len(self.files):
            self.current_file = None
            self.current_image = QImage()
            self.stop_all_video()
            self.image_label.clear()
            self.image_label.setText("Готово: файлы закончились.")
            self.media_pages.setCurrentWidget(self.image_label)
            self.image_label.show()
            self.video_canvas.hide()
            self.video_controls_widget.hide()
            self.filename_label.setText("")
            self.refresh_thumbnail_ribbon()
            self.update_file_properties()
            self.update_progress(done=True)
            self.update_controls()
            return

        path = self.files[self.current_index]
        if self.preview_cache.path != path:
            self.preview_cache.cancel()
        for key, task in self.waveform_tasks.items():
            if key[0] != str(path):
                task.job.cancel()
        self.current_file = path
        self.filename_label.setText(str(path))
        self.update_progress()
        ext = path.suffix.lower()
        # QVideoWidget has a native surface above ordinary Qt children.

        if ext in IMAGE_EXTENSIONS:
            self.stop_active_video()
            self.media_pages.setCurrentWidget(self.image_label)
            self.video_canvas.hide()
            self.video_controls_widget.hide()
            self.image_label.show()
            image = self._take_cached_image(path)
            self.current_image = image
            if image.isNull():
                self.image_label.clear()
                self.image_label.setText('Загрузка фото…')
                self._request_image_preload(path, foreground=True)
            else:
                self._display_current_image()

        elif ext in VIDEO_EXTENSIONS:
            self.current_image = QImage()
            self.media_pages.setCurrentWidget(self.video_host)
            self.image_label.hide()
            self.video_canvas.show()
            self.video_controls_widget.show()
            if self.active_audio_removal and self.active_audio_removal['path'] == path:
                self.image_label.set_image(self.active_audio_removal['preview'])
                self.image_label.set_zoom_percent(100)
                self.media_pages.setCurrentWidget(self.image_label)
                self.video_canvas.hide()
                self.image_label.show()
                self.update_controls()
                return
            if not USE_MPV and not self.audio_math_ready:
                self.thread_pool.start(prepare_audio_math, -1)
                self.audio_math_ready = True
            self._request_waveform(path)
            preloaded_index = self._find_video_slot(path)
            if (preloaded_index is not None and preloaded_index != self.active_video_slot
                    and not self._preload_matches(self.video_slots[preloaded_index], path)):
                self._stop_slot(preloaded_index)
                preloaded_index = None
            if preloaded_index is not None and preloaded_index != self.active_video_slot:
                self._activate_preloaded_video(preloaded_index, path)
            elif preloaded_index == self.active_video_slot:
                slot = self.video_slots[self.active_video_slot]
                slot["preloading"] = False
                slot["audio"].setMuted(False)
                if USE_MPV:
                    self.refresh_paused_frame()
                else:
                    slot["player"].setVideoOutput(slot["sink"])
                self._refresh_slot_metadata_rotation(self.active_video_slot)
                slot["player"].play()
            else:
                self._start_video_fresh(path)

        self.refresh_thumbnail_ribbon()
        self.update_file_properties()
        self.update_controls()
        QTimer.singleShot(0, self, self._on_media_viewport_resized)
        QTimer.singleShot(0, self, self._preload_window)
        if ext in IMAGE_EXTENSIONS or "presented_frame" in self.video_slots[self.active_video_slot]:
            self.preload_timer.start(220)

    def _display_current_image(self):
        if self.current_image.isNull():
            return
        # ImageCanvas calculates the fitted rectangle from its CURRENT viewport
        # on every paint. This fixes the old QLabel/pixmap geometry issue where
        # the image could stay much smaller than the visibly free media area.
        self.image_label.set_zoom_percent(self.zoom_slider.value())
        pending = any(task.path == self.current_file for task in self.photo_mirrors.values())
        self.image_label.set_image(self.current_image, mirroring=pending)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_category_column()
        QTimer.singleShot(0, self, self._on_media_viewport_resized)

    def rotate_current_view(self, degrees):
        if not self.current_file:
            return
        if self.current_file.suffix.lower() in IMAGE_EXTENSIONS:
            if not self.current_image.isNull():
                transform = QTransform()
                transform.rotate(degrees)
                self.current_image = self.current_image.transformed(transform, Qt.SmoothTransformation)
                self._display_current_image()
        else:
            self.video_canvas.rotate_view(degrees)
            self.refresh_paused_frame()

    def refresh_paused_frame(self):
        slot = self.video_slots[self.active_video_slot]
        if USE_MPV:
            slot['player'].transform(self.video_canvas.manual_rotation, self.video_mirrored,
                                     self.smooth_preview_action.isChecked())
            return
        frame = slot['sink'].videoFrame()
        if not frame.isValid():
            frame = slot.get('presented_frame', frame)
        if frame.isValid():
            self.live_frames.submit(frame, self.smooth_preview_action.isChecked())

    def update_progress(self, done=False):
        total = len(self.files)
        if done:
            text = f"{total} / {total} • осталось: 0"
            self.progress_label.setText(text)
            self.fullscreen_status_label.setText(text + "   •   F11 / Esc — выйти из полного экрана")
            return
        if not total or self.current_index < 0:
            text = "0 / 0 • осталось: 0"
            self.progress_label.setText(text)
            self.fullscreen_status_label.setText(text + "   •   F11 / Esc — выйти из полного экрана")
            return
        shown = min(self.current_index + 1, total)
        remaining = max(total - shown, 0)
        text = f"{shown} / {total} · осталось {remaining}"
        if self.progress_label.fontMetrics().horizontalAdvance(text)>self.progress_label.width():
            text = f"{shown} / {total}"
        self.progress_label.setText(text)
        self.fullscreen_status_label.setText(text + "   •   F11 / Esc — выйти из полного экрана")


    # ---------- Background copy/move queue ----------
    def _unique_reserved_destination(self, target: Path) -> Path:
        target = Path(target)
        if not target.exists() and not self.file_reservations.is_busy(target):
            return target
        stem, suffix = target.stem, target.suffix
        number = 1
        while True:
            candidate = target.with_name(f"{stem} ({number}){suffix}")
            if not candidate.exists() and not self.file_reservations.is_busy(candidate):
                return candidate
            number += 1

    def enqueue_file_operation(self, kind, source, target, action_label, index, remove_from_list=False):
        target = self._unique_reserved_destination(Path(target))
        op_id = uuid.uuid4().hex
        info = {
            "id": op_id,
            "kind": kind,
            "source": Path(source),
            "target": target,
            "action_label": action_label,
            "index": int(index),
            "remove_from_list": bool(remove_from_list),
        }
        self.file_reservations.acquire(op_id, source, target)
        self.file_operation_queue.append(info)
        self.append_log("QUEUE", source, target, "QUEUED", action_label)
        self._start_next_file_operation()
        return target

    def _start_next_file_operation(self):
        if self.active_file_operation is not None or not self.file_operation_queue:
            return
        info = self.file_operation_queue.pop(0)
        self.active_file_operation = info
        task = FileOperationTask(info["id"], info["kind"], info["source"], info["target"],
                                 backup_dir=app_config_dir()/"format-originals")
        info["task"] = task
        task.signals.finished.connect(self._on_file_operation_finished)
        task.signals.finished.connect(lambda *_args, t=task: None)
        try:
            self.thread_pool.start(task)
        except Exception as exc:
            # Defer completion until the caller has updated its file list.
            QTimer.singleShot(0, self, lambda op=info["id"], target=str(info["target"]), error=str(exc):
                              self._on_file_operation_finished(op, False, target, error))

    def _on_file_operation_finished(self, op_id, success, result_path, error):
        info = self.active_file_operation
        if not info or info["id"] != op_id:
            return
        source = info["source"]
        target = Path(result_path)
        self.file_reservations.release(op_id)

        if success:
            self.append_log(info["action_label"], source, target, "OK", "Фоновая операция завершена")
            self.undo_stack.append({
                "kind": info["kind"],
                "source": source,
                "result": target,
                "index": info["index"],
                "result_state": info["task"].receipt.get("result_state"),
                "original_backup": info["task"].receipt.get("original_backup"),
                "backup_state": info["task"].receipt.get("backup_state"),
            })
            if info['kind']=='rename':
                if source in self.files:
                    list_index=self.files.index(source)
                    self.files[list_index]=target
                elif target not in self.files:
                    list_index=max(0,min(info['index'],len(self.files)))
                    self.files.insert(list_index,target)
                    if self.current_index>=list_index:
                        self.current_index+=1
                self._drop_cache_path(source)
                self.thumbnail_cache.pop(str(source),None)
                if self.current_file==source:
                    self.show_current_file()
                else:
                    self.refresh_thumbnail_ribbon()
        else:
            self.append_log(info["action_label"], source, target, "ERROR", error)
            if info["remove_from_list"] and source.exists() and source not in self.files:
                insert_at = max(0, min(info["index"], len(self.files)))
                self.files.insert(insert_at, source)
                if self.current_index >= insert_at:
                    self.current_index += 1
                self.refresh_thumbnail_ribbon()
            QMessageBox.critical(self, APP_NAME, f"Фоновая операция не выполнена:\n{error}")

        self.active_file_operation = None
        self.update_controls()
        self._start_next_file_operation()

    # ---------- Rename/action logic ----------
    def filter_duplicate_tags(self, path: Path, tags):
        return filter_duplicate_tags(path, tags, self.categories)

    def render_rename(self, path: Path, tags, index):
        return render_rename(path, tags, index, DEFAULT_TEMPLATE)

    def process_categories(self, category_names):
        if not self.current_file or not self.current_file.exists():
            return
        if self._warn_if_busy(self.current_file):
            return

        old_path = self.current_file
        from media_categorizer.native_engine import plan_categories
        plan = plan_categories(old_path, self.categories, category_names)
        action = plan['kind']
        if action == "conflict":
            QMessageBox.warning(
                self,
                APP_NAME,
                "Для нескольких тегов выбраны категории с разными действиями или папками назначения. "
                "Назначьте им одинаковое действие либо применяйте отдельно.",
            )
            return
        if action == 'none':
            return
        destination = plan['destination']
        new_tags, skipped_tags = plan['tags'], plan['skipped']

        if skipped_tags:
            self.append_log(
                "DUPLICATE_PREFIX",
                old_path,
                status="SKIP",
                detail="Уже присутствуют: " + ", ".join(skipped_tags),
            )

        normalize = plan['suffix']
        if action == 'skip':
            self.append_log("RENAME", old_path, old_path, "SKIP", "Все выбранные префиксы уже есть")
            self.current_index += 1
            self.show_current_file()
            return

        if old_path.suffix.lower() in VIDEO_EXTENSIONS and action in {"rename", "move", "rename_move"}:
            self.stop_active_video()

        try:
            if action == "rename":
                new_name = self.render_rename(old_path, new_tags, self.current_index) if new_tags else old_path.name
                target = old_path.with_name(new_name)
                if normalize:
                    target = target.with_suffix(normalize)
                if target == old_path:
                    self.append_log("RENAME", old_path, target, "SKIP", "Шаблон не изменил имя")
                    self.current_index += 1
                    self.show_current_file()
                    return
                if self._warn_if_busy(target):
                    self.show_current_file()
                    return
                if target.exists():
                    QMessageBox.warning(self, APP_NAME, f"Файл уже существует:\n{target.name}")
                    self.append_log("RENAME", old_path, target, "ERROR", "Имя уже занято")
                    self.show_current_file()
                    return
                if normalize:
                    self.enqueue_file_operation('rename',old_path,target,'RENAME',self.current_index)
                else:
                    rename_no_replace(old_path, target)
                    self.undo_stack.append({"kind": "rename", "source": old_path, "result": target, "index": self.current_index})
                    self.files[self.current_index] = target
                    self._rename_cache_key(old_path, target)
                    self.append_log("RENAME", old_path, target)
                self.current_index += 1

            elif action in {"move", "rename_move"}:
                dest_dir = Path(destination).expanduser()
                dest_dir.mkdir(parents=True, exist_ok=True)
                name = self.render_rename(old_path, new_tags, self.current_index) if action == "rename_move" else old_path.name
                target = dest_dir / name
                if normalize:
                    target = target.with_suffix(normalize)
                try:
                    if target.resolve() == old_path.resolve():
                        self.append_log("MOVE", old_path, target, "SKIP", "Источник и назначение совпадают")
                        self.current_index += 1
                        self.show_current_file()
                        return
                except Exception:
                    pass
                queue_index = self.current_index
                label = "RENAME+MOVE" if action == "rename_move" else "MOVE"
                self.enqueue_file_operation("move", old_path, target, label, queue_index, remove_from_list=True)
                self._drop_cache_path(old_path)
                self.thumbnail_cache.pop(str(old_path), None)
                self.files.pop(self.current_index)

            elif action in {"copy", "rename_copy"}:
                dest_dir = Path(destination).expanduser()
                dest_dir.mkdir(parents=True, exist_ok=True)
                name = self.render_rename(old_path, new_tags, self.current_index) if action == "rename_copy" else old_path.name
                target = dest_dir / name
                if normalize:
                    target = target.with_suffix(normalize)
                label = "RENAME+COPY" if action == "rename_copy" else "COPY"
                self.enqueue_file_operation("copy", old_path, target, label, self.current_index, remove_from_list=False)
                self.current_index += 1

        except Exception as exc:
            self.append_log(ACTION_LABELS.get(action, action), old_path, status="ERROR", detail=str(exc))
            QMessageBox.critical(self, APP_NAME, f"Не удалось выполнить действие:\n{exc}")

        self.show_current_file()

    def _drop_cache_path(self, path: Path):
        key = str(path)
        self.image_cache_states.pop(key, None)
        image = self.image_cache.pop(key, None)
        if image is not None:
            self.image_cache_bytes -= self._image_bytes(image)

    def _rename_cache_key(self, old_path: Path, new_path: Path):
        old_key = str(old_path)
        new_key = str(new_path)
        state = self.image_cache_states.pop(old_key, None)
        if state is not None:
            self.image_cache_states[new_key] = state
        image = self.image_cache.pop(old_key, None)
        if image is not None:
            self.image_cache[new_key] = image
        thumb = self.thumbnail_cache.pop(old_key, None)
        if thumb is not None:
            self.thumbnail_cache[new_key] = thumb

    # ---------- Undo (kept from V2, extended for new actions) ----------
    def undo_last_action(self):
        if not self.undo_stack:
            return
        action = self.undo_stack[-1]
        kind = action["kind"]
        source = Path(action["source"])
        result = Path(action["result"])
        index = int(action.get("index", 0))
        if self._warn_if_busy(source, result):
            return
        self.stop_all_video()

        try:
            if kind == "rename":
                if not result.exists():
                    raise FileNotFoundError(f"Не найден файл: {result}")
                if source.exists():
                    raise FileExistsError(f"Исходное имя уже занято: {source}")
                if action.get("original_backup"):
                    restore_converted(source,result,action["original_backup"],action["result_state"],action["backup_state"])
                else:
                    rename_no_replace(result, source)
                try:
                    list_index = self.files.index(result)
                    self.files[list_index] = source
                    self.current_index = list_index
                except ValueError:
                    self.files.append(source)
                    self.files.sort(key=lambda p: p.name.lower())
                    self.current_index = self.files.index(source)
                if action.get("original_backup"):
                    self._drop_cache_path(result)
                    self.thumbnail_cache.pop(str(result),None)
                else:
                    self._rename_cache_key(result, source)

            elif kind == "move":
                if not result.exists():
                    raise FileNotFoundError(f"Не найден перемещённый файл: {result}")
                if source.exists():
                    raise FileExistsError(f"Исходный путь уже занят: {source}")
                source.parent.mkdir(parents=True, exist_ok=True)
                if action.get("original_backup"):
                    restored = restore_converted(source,result,action["original_backup"],action["result_state"],action["backup_state"])
                else:
                    restored = perform_file_operation("move", result, source)
                insert_at = max(0, min(index, len(self.files)))
                self.files.insert(insert_at, restored)
                self.current_index = insert_at

            elif kind == "copy":
                if not result.exists():
                    raise FileNotFoundError(f"Копия уже отсутствует: {result}")
                remove_unchanged_copy(result, action.get("result_state"))
                try:
                    self.current_index = self.files.index(source)
                except ValueError:
                    self.current_index = max(0, min(index, len(self.files) - 1))

            self.undo_stack.pop()
            self.append_log("UNDO", result, source if kind != "copy" else "", "OK", kind)
            self.show_current_file()
        except Exception as exc:
            self.append_log("UNDO", result, source, "ERROR", str(exc))
            QMessageBox.critical(self, APP_NAME, f"Не удалось отменить действие:\n{exc}")

    # ---------- Navigation ----------
    def next_file(self):
        if not self.files:
            return
        if self.current_file and self.current_file.exists():
            self.append_log("SKIP", self.current_file, status="OK", detail="Ручной переход к следующему файлу")
        self.current_index += 1
        self.show_current_file()

    def previous_file(self):
        if not self.files:
            return
        self.current_index = max(0, self.current_index - 1)
        self.show_current_file()

    def delete_current_file(self):
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QKeySequenceEdit)):
            return
        if isinstance(focus, QComboBox) and focus.isEditable():
            return
        path = self.current_file
        if not path or path.suffix.lower() not in SUPPORTED_EXTENSIONS or path not in self.files:
            return
        if self._warn_if_busy(path):
            return
        self.stop_active_video()
        try:
            result = QFile.moveToTrash(str(path))
            moved = result[0] if isinstance(result, tuple) else result
            if not moved:
                raise OSError("Windows не удалось переместить файл в корзину.")
        except Exception as exc:
            QMessageBox.warning(self, "Не удалось удалить файл", str(exc))
            self.show_current_file()
            return

        key = str(path)
        self.image_revisions[key] = self.image_revisions.get(key, 0) + 1
        self.append_log("DELETE", path, detail="Файл перемещён в корзину")
        self.files.remove(path)
        self.refresh_after_batch([])

    def _warn_if_busy(self, *paths):
        if not self.file_reservations.is_busy(*paths):
            return False
        QMessageBox.information(self, APP_NAME,
                                "Файл занят копированием/перемещением. Дождитесь завершения операции.")
        return True

    def _can_undo(self):
        if not self.undo_stack:
            return False
        action = self.undo_stack[-1]
        return not self.file_reservations.is_busy(action["source"], action["result"])

    def update_controls(self):
        has_current = bool(self.current_file and self.current_file.exists())
        self.category_tabs.setEnabled(self._category_sets_available())
        self.category_tabs.actions_menu.setEnabled(self._category_sets_available())
        self.left_nav_btn.setEnabled(bool(self.files and self.current_index > 0))
        self.right_nav_btn.setEnabled(bool(self.files and has_current and self.current_index < len(self.files) - 1))
        self.undo_btn.setEnabled(self._can_undo())
        busy = has_current and self.file_reservations.is_busy(self.current_file)
        if self.open_folder_btn.property('primary') == has_current:
            self.open_folder_btn.setProperty('primary',not has_current)
        self.edit_photo_btn.setEnabled(bool(not self._folder_loading and has_current and not busy and self.current_file.suffix.lower() in SUPPORTED_EXTENSIONS))
        self.delete_file_btn.setEnabled(bool(has_current and not busy and self.current_file.suffix.lower() in SUPPORTED_EXTENSIONS))
        for button in self.category_buttons.values():
            button.setEnabled(has_current and not busy)
        self.undo_btn.setToolTip("Дождитесь завершения операции с этим файлом"
                                 if self.undo_stack and not self._can_undo() else "Отменить последнее завершённое действие")
        self.rotate_left_btn.setEnabled(has_current)
        self.rotate_right_btn.setEnabled(has_current)
        is_video = has_current and self.current_file.suffix.lower() in VIDEO_EXTENSIONS
        self.mirror_btn.setEnabled(bool(has_current and not busy))
        self.mirror_btn.setToolTip('Отразить видео при просмотре' if is_video else 'Отразить фото по горизонтали и сохранить в исходный файл')
        self.render_progress.setVisible(bool(self.active_audio_removal and
                                             self.active_audio_removal['path'] == self.current_file))
        self.reduce_quality_btn.setVisible(bool(is_video))
        self.reduce_quality_btn.setEnabled(bool(is_video and not busy and not self.active_audio_removal))
        self.remove_audio_btn.setVisible(bool(is_video))
        silent = is_video and self._silent_video == self.current_file
        self.remove_audio_btn.setEnabled(bool(is_video and not silent and not busy and not self.active_audio_removal))
        self.volume_control.setEnabled(not silent)
        self.waveform.setEnabled(bool(is_video and not busy))
        for widget in (self.play_btn, self.minus5_btn, self.plus5_btn, self.frame_back_btn, self.frame_next_btn, self.timeline, self.speed_combo):
            widget.setEnabled(bool(is_video and not (self.active_audio_removal and self.active_audio_removal['path'] == self.current_file)))

    def closeEvent(self, event):
        if self.active_editor is not None:
            event.ignore()
            workspace.notify(workspace.CLOSE_VETO)
            nested = getattr(self.active_editor,'crop_editor',None)
            if nested is not None:
                nested.reject()
            else:
                self.active_editor.reject()
            return
        if self.photo_mirrors:
            self.statusBar().showMessage('Дождитесь сохранения отражённой фотографии.', 5000)
            event.ignore()
            workspace.notify(workspace.CLOSE_VETO)
            return
        if self.active_audio_removal:
            self.statusBar().showMessage('Дождитесь окончания обработки видео.', 7000)
            event.ignore()
            workspace.notify(workspace.CLOSE_VETO)
            return
        if self.active_file_operation is not None or self.file_operation_queue:
            QMessageBox.information(
                self, APP_NAME,
                "Сейчас выполняется копирование/перемещение файлов. Дождитесь завершения фоновой очереди, "
                "чтобы не оставить неполный файл."
            )
            event.ignore()
            workspace.notify(workspace.CLOSE_VETO)
            return
        self.stop_all_video()
        self.wave_retry.stop()
        if USE_MPV:
            for slot in self.video_slots:
                slot['player'].shutdown()
        self.preview_cache.cancel()
        self._loading_closed = True
        self._folder_generation += 1
        if self._folder_task is not None:
            self._folder_task.cancelled.set()
        self.loading_pool.clear()
        self._audio_closing = True
        for task in self.waveform_tasks.values():
            task.job.cancel()
        if not workspace.parent_handle():
            self.settings["window_maximized"] = self.isMaximized() or self.fullscreen_mode
        if hasattr(self, 'startup_updates'):
            self.startup_updates.stop()
        self._persist_settings()
        super().closeEvent(event)
        if event.isAccepted():
            workspace.closed(self)


if __name__ == "__main__":
    # Keep a named mutex open so setup/update cannot replace a running app.
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.CreateMutexW.restype = ctypes.c_void_p
        _install_guard = ctypes.windll.kernel32.CreateMutexW(None, False, "MediaCategorizer.Running")
    app = QApplication(sys.argv)
    if _storage_error:
        QMessageBox.critical(None, 'Не удалось открыть папку программы',
            'Не удалось подготовить данные рядом с программой. Проверьте свободное место и доступ к папке.\n\n' + _storage_error)
        sys.exit(1)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(QIcon(str(Path(__file__).parent / "media_categorizer/assets/app.ico")))
    if len(sys.argv) == 3 and sys.argv[1] == '--verify-photo-tools':
        from media_categorizer.photo_check import verify_tools
        try:
            result = verify_tools(app, MediaCategorizer, sys.argv[2])
        except Exception:
            import traceback
            Path(sys.argv[2]).write_text(json.dumps(dict(ok=False, error=traceback.format_exc())), encoding='utf-8')
            result = 1
        sys.exit(result)
    if len(sys.argv) == 3 and sys.argv[1] == '--verify-storage':
        from media_categorizer.storage_check import run as verify_storage
        sys.exit(verify_storage(app, MediaCategorizer, _storage, sys.argv[2]))
    if len(sys.argv) == 4 and sys.argv[1] == '--verify-photo':
        from media_categorizer.photo_check import run as verify_photo
        sys.exit(verify_photo(app, MediaCategorizer, sys.argv[2], sys.argv[3]))
    if len(sys.argv) == 4 and sys.argv[1] == '--verify-mpv':
        from media_categorizer.mpv_check import run as verify_mpv
        sys.exit(verify_mpv(app, MediaCategorizer, sys.argv[2], sys.argv[3]))
    if len(sys.argv) == 4 and sys.argv[1] == '--verify-video':
        from media_categorizer.playback_check import run as verify_playback
        sys.exit(verify_playback(app, MediaCategorizer, sys.argv[2], sys.argv[3]))
    if len(sys.argv) == 4 and sys.argv[1] == '--verify-rename':
        from media_categorizer.rename_check import run as verify_rename
        sys.exit(verify_rename(app, MediaCategorizer, sys.argv[2], sys.argv[3]))
    if len(sys.argv) == 4 and sys.argv[1] == '--verify-audio':
        from media_categorizer.audio_check import run as verify_audio
        sys.exit(verify_audio(app, MediaCategorizer, sys.argv[2], sys.argv[3]))
    if '--workspace-gifer' in sys.argv:
        from gifer.app import run_embedded
        sys.exit(run_embedded(app))
    window = MediaCategorizer()
    workspace.watch_theme(window, lambda: window.settings["theme"],
                          lambda theme: window.set_theme(theme, publish=False))
    workspace.show_workspace(window)
    from media_categorizer.updates import StartupUpdates
    window.startup_updates = StartupUpdates(window)
    QTimer.singleShot(1000, window.startup_updates.start)
    _exit_code = app.exec()
    # Workers must release their subprocesses and temp handles before cleanup.
    window.loading_pool.waitForDone()
    window.audio_pool.waitForDone()
    QThreadPool.globalInstance().waitForDone()
    sys.exit(_exit_code)
