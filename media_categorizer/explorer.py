"""Themed tabbed file browser. Filesystem enumeration runs in QFileSystemModel."""
import os
import ctypes
from math import gcd
from pathlib import Path
from threading import Event

from PIL import Image
from PySide6.QtCore import (Qt, QDir, QUrl, QSize, QSettings, QStandardPaths,
    QSortFilterProxyModel, QMimeData, QThread, Signal, QFile, QItemSelectionModel,
    QObject, QRunnable, QThreadPool, QTimer, QModelIndex, QProcess)
from PySide6.QtGui import QAction, QKeySequence, QDesktopServices, QPixmap, QIcon, QImage
from PySide6.QtWidgets import (QFileSystemModel, QApplication, QDialog, QVBoxLayout, QHBoxLayout,
    QLineEdit, QLabel, QTreeView, QListView, QListWidget, QListWidgetItem,
    QTabWidget, QStackedWidget, QSplitter, QWidget, QMenu, QInputDialog,
    QMessageBox, QAbstractItemView, QHeaderView, QToolButton, QTabBar, QPushButton)
from .image_io import read_image
from .ui import IconButton, COLORS, THEME_NAMES, icon
from .settings import app_config_dir
from .constants import APP_NAME, SUPPORTED_EXTENSIONS, IMAGE_EXTENSIONS, VIDEO_EXTENSIONS
from .file_operations import rename_no_replace


NAME, SIZE, TYPE, MODIFIED, FORMAT = range(5)
MEDIA_FILTERS = {'Все файлы': None, 'Медиа': SUPPORTED_EXTENSIONS,
                 'Фото': IMAGE_EXTENSIONS, 'Видео': VIDEO_EXTENSIONS}


def image_dimensions(path):
    """Read the stored dimensions and EXIF orientation without decoding pixels."""
    try:
        with Image.open(path) as photo:
            width, height = photo.size
            return (height, width) if photo.getexif().get(274) in (5, 6, 7, 8) else (width, height)
    except (OSError, ValueError, SyntaxError, RuntimeError, Image.DecompressionBombError):
        return None


def aspect_label(width, height):
    divisor = gcd(width, height)
    w, h = width // divisor, height // divisor
    if max(w, h) <= 32:
        return f'{w}:{h}'
    ratio = f'{max(width, height)/min(width, height):.3f}'.rstrip('0').rstrip('.').replace('.', ',')
    return f'{ratio}:1' if width > height else f'1:{ratio}'


class FormatTask(QRunnable):
    class Signals(QObject):
        progress = Signal(object, object)
        finished = Signal(object)

    def __init__(self, entries):
        super().__init__()
        self.entries = entries
        self.cancelled = Event()
        self.signals = self.Signals()

    def run(self):
        batch = {}
        try:
            for path, state in self.entries:
                if self.cancelled.is_set():
                    return
                batch[path] = state, image_dimensions(path)
                if len(batch) == 48:
                    self.signals.progress.emit(self.cancelled, batch)
                    batch = {}
            if batch:
                self.signals.progress.emit(self.cancelled, batch)
        finally:
            self.signals.finished.emit(self.cancelled)


def valid_name(name):
    if (not name.strip() or name in ('.','..') or name.endswith(('.', ' ')) or
        any(ord(c)<32 or c in '<>:"/\\|?*' for c in name) or
        name.split('.')[0].upper() in {'CON','PRN','AUX','NUL',
            *(f'COM{i}' for i in range(1,10)),*(f'LPT{i}' for i in range(1,10))}):
        raise ValueError('Недопустимое имя файла или папки.')
    return name


def shell_transfer(paths, destination, move=False):
    """Windows handles recursive folder transfers and collision renaming."""
    from ctypes import wintypes
    if os.name!='nt':raise OSError('Эта операция доступна на Windows.')
    target=Path(destination).absolute()
    if not target.is_dir():raise OSError('Папка назначения недоступна.')
    paths=[str(Path(p).absolute()) for p in paths]
    for value in paths:
        source=Path(value)
        if not source.exists():raise OSError(f'Источник недоступен: {source}')
        if source.is_dir() and (target.resolve()==source.resolve() or source.resolve() in target.resolve().parents):
            raise ValueError('Нельзя скопировать папку внутрь неё самой.')
        if move and source.parent.resolve()==target.resolve():raise ValueError('Элемент уже находится в этой папке.')
    if not paths:return
    class Operation(ctypes.Structure):
        _fields_=[('hwnd',wintypes.HWND),('wFunc',wintypes.UINT),('pFrom',wintypes.LPCWSTR),
            ('pTo',wintypes.LPCWSTR),('flags',wintypes.WORD),('aborted',wintypes.BOOL),
            ('mapping',ctypes.c_void_p),('title',wintypes.LPCWSTR)]
    sources=ctypes.create_unicode_buffer('\0'.join(paths)+'\0\0')
    destination_buffer=ctypes.create_unicode_buffer(str(target)+'\0\0')
    operation=Operation(None,1 if move else 2,ctypes.cast(sources,wintypes.LPCWSTR),
        ctypes.cast(destination_buffer,wintypes.LPCWSTR),0x0004|0x0008|0x0200|0x0400,False,None,None)
    shell=ctypes.WinDLL('shell32',use_last_error=True)
    call=shell.SHFileOperationW;call.argtypes=[ctypes.POINTER(Operation)];call.restype=ctypes.c_int
    result=call(ctypes.byref(operation))
    if result or operation.aborted:
        raise OSError(f'Операция не завершена (код {result}). Часть элементов могла быть обработана; проверьте папку назначения.')


class TransferThread(QThread):
    def __init__(self,paths,destination,move,parent):
        super().__init__(parent);self.paths=paths;self.destination=destination;self.move=move;self.error=''
    def run(self):
        try:shell_transfer(self.paths,self.destination,self.move)
        except Exception as exc:self.error=str(exc)


class ThumbnailSignals(QObject):
    ready=Signal(str,object,QImage)


class ThumbnailTask(QRunnable):
    def __init__(self,path,state):
        super().__init__();self.path=path;self.state=state;self.signals=ThumbnailSignals()
    def run(self):
        image=read_image(self.path,QSize(160,120))
        try:self.signals.ready.emit(self.path,self.state,image)
        except RuntimeError:pass  # Browser closed while decoding.


class BrowserModel(QFileSystemModel):
    def __init__(self,parent):
        super().__init__(parent);self.thumbnails={};self.pending={};self.folder_icon=QIcon()
        self.formats = {}

    def columnCount(self, parent=QModelIndex()):
        return super().columnCount(parent) + 1

    def headerData(self,section,orientation,role=Qt.DisplayRole):
        if orientation == Qt.Horizontal:
            if role == Qt.DisplayRole and 0 <= section <= FORMAT:
                return ('Имя', 'Размер', 'Тип', 'Дата изменения', 'Формат')[section]
            if section == FORMAT and role == Qt.ToolTipRole:
                return 'Пропорции фото. Нажмите, чтобы изменить порядок от вертикальных к горизонтальным или обратно.'
        return super().headerData(section,orientation,role)

    def image_state(self, index):
        info = self.fileInfo(index)
        return info.size(), info.lastModified().toMSecsSinceEpoch()

    def dimensions(self, index):
        cached = self.formats.get(self.filePath(index))
        if cached is not None and cached[0] == self.image_state(index):
            return cached[1]
        return None

    def data(self,index,role=Qt.DisplayRole):
        if index.isValid() and index.column() == FORMAT:
            if role in (Qt.DisplayRole, Qt.ToolTipRole):
                dimensions = self.dimensions(index)
                if not dimensions:
                    return None
                w, h = dimensions
                return aspect_label(w, h) if role == Qt.DisplayRole else f'{w} × {h} пикселей'
            if role == Qt.TextAlignmentRole:
                return Qt.AlignCenter
            return None
        if index.isValid() and role==Qt.DecorationRole and index.column()==0:
            if self.isDir(index) and not self.folder_icon.isNull():return self.folder_icon
            path=self.filePath(index)
            if Path(path).suffix.lower() in IMAGE_EXTENSIONS:
                info=self.fileInfo(index);state=(info.size(),info.lastModified().toMSecsSinceEpoch())
                cached=self.thumbnails.get(path)
                if cached and cached[0]==state:
                    if not cached[1].isNull():return cached[1]
                elif path not in self.pending:
                    task=ThumbnailTask(path,state);self.pending[path]=task
                    task.signals.ready.connect(self.thumbnail_ready);QThreadPool.globalInstance().start(task)
        if index.isValid() and role==Qt.DisplayRole and index.column()==2:
            return 'Папка' if self.isDir(index) else (Path(self.filePath(index)).suffix.lstrip('.').upper()+' — файл' or 'Файл')
        return super().data(index,role)
    def thumbnail_ready(self,path,state,image):
        self.pending.pop(path,None)
        self.thumbnails[path]=(state,QIcon(QPixmap.fromImage(image)) if not image.isNull() else QIcon())
        while len(self.thumbnails)>256:self.thumbnails.pop(next(iter(self.thumbnails)))
        index=self.index(path)
        if index.isValid():self.dataChanged.emit(index,index,[Qt.DecorationRole])


class FolderFilter(QSortFilterProxyModel):
    def __init__(self,parent):
        super().__init__(parent);self.folder='';self.query=''
        self.media = None
        self.setSortCaseSensitivity(Qt.CaseInsensitive);self.setDynamicSortFilter(True)
    def filterAcceptsRow(self,row,parent):
        model=self.sourceModel()
        if model.filePath(parent) != self.folder:
            return True
        index = model.index(row, NAME, parent)
        name = model.fileName(index)
        if self.query.casefold() not in name.casefold():
            return False
        return self.media is None or model.isDir(index) or Path(name).suffix.lower() in self.media

    def lessThan(self, left, right):
        if left.column() not in (FORMAT, SIZE, MODIFIED):
            return super().lessThan(left, right)
        source = self.sourceModel()
        descending = self.sortOrder() == Qt.DescendingOrder
        left_dir, right_dir = source.isDir(left), source.isDir(right)
        if left_dir != right_dir:
            return left_dir != descending
        if not left_dir:
            if left.column() == FORMAT:
                a, b = source.dimensions(left), source.dimensions(right)
                if bool(a) != bool(b):
                    return bool(a) != descending
                # Compare exact ratios even if their labels round to the same value.
                values = (a[0]*b[1], b[0]*a[1]) if a and b else (0, 0)
            elif left.column() == SIZE:
                values = source.size(left), source.size(right)
            else:
                values = (source.fileInfo(left).lastModified().toMSecsSinceEpoch(),
                          source.fileInfo(right).lastModified().toMSecsSinceEpoch())
            if values[0] != values[1]:
                return values[0] < values[1]
        return super().lessThan(left.siblingAtColumn(NAME), right.siblingAtColumn(NAME))

    def show_media(self, extensions):
        self.beginFilterChange()
        self.media = extensions
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
    def search(self,text):
        self.beginFilterChange();self.query=text;self.endFilterChange(QSortFilterProxyModel.Direction.Rows)


class FolderTab(QWidget):
    changed=Signal()
    opened=Signal(str)
    menuRequested=Signal(object)
    def __init__(self,folder,parent):
        super().__init__(parent);self.history=[];self.position=-1;self.folder=Path(folder)
        self.model=BrowserModel(self);self.model.setReadOnly(True)
        self.model.setFilter(QDir.AllEntries|QDir.NoDotAndDotDot|QDir.AllDirs)
        self.proxy=FolderFilter(self);self.proxy.setSourceModel(self.model)
        self.format_task = None
        self.format_timer = QTimer(self)
        self.format_timer.setSingleShot(True)
        self.format_timer.setInterval(45)
        self.format_timer.timeout.connect(self.scan_formats)
        self.tree=QTreeView();self.tree.setRootIsDecorated(False);self.tree.setItemsExpandable(False)
        self.tree.setSortingEnabled(True);self.tree.setUniformRowHeights(True)
        self.tiles=QListView();self.tiles.setViewMode(QListView.IconMode);self.tiles.setResizeMode(QListView.Adjust)
        self.tiles.setMovement(QListView.Static);self.tiles.setWordWrap(True)
        self.tiles.setIconSize(QSize(64,64));self.tiles.setGridSize(QSize(132,116))
        self.stack=QStackedWidget();self.stack.addWidget(self.tree);self.stack.addWidget(self.tiles)
        layout=QVBoxLayout(self);layout.setContentsMargins(0,0,0,0);layout.addWidget(self.stack)
        for view in (self.tree,self.tiles):
            view.setModel(self.proxy);view.setSelectionMode(QAbstractItemView.ExtendedSelection)
            view.setSelectionBehavior(QAbstractItemView.SelectRows)
            view.setEditTriggers(QAbstractItemView.NoEditTriggers);view.setContextMenuPolicy(Qt.CustomContextMenu)
            view.customContextMenuRequested.connect(self.request_menu)
            view.activated.connect(lambda index:self.opened.emit(self.model.filePath(self.proxy.mapToSource(index.siblingAtColumn(0)))))
            view.selectionModel().selectionChanged.connect(lambda *_:self.changed.emit())
        self.tree.sortByColumn(0,Qt.AscendingOrder);self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0,QHeaderView.Stretch)
        self.tree.header().moveSection(self.tree.header().visualIndex(FORMAT), self.tree.header().visualIndex(SIZE))
        for col,width in ((FORMAT,96),(SIZE,98),(TYPE,102),(MODIFIED,152)):
            self.tree.setColumnWidth(col,width)
        self.model.directoryLoaded.connect(lambda *_:self.changed.emit())
        self.model.directoryLoaded.connect(self.schedule_formats)
        self.model.rowsInserted.connect(self.schedule_formats)
        self.model.rowsRemoved.connect(self.schedule_formats)
        self.model.dataChanged.connect(self.file_changed)
        self.proxy.rowsInserted.connect(lambda *_:self.changed.emit())
        self.navigate(folder)

    def file_changed(self, first, last, roles):
        if first.column() != FORMAT and roles != [Qt.DecorationRole]:
            self.schedule_formats()

    def schedule_formats(self, *_):
        if not self.format_timer.isActive():
            self.format_timer.start()

    def cancel_formats(self):
        self.format_timer.stop()
        if self.format_task is not None:
            self.format_task.cancelled.set()
            self.format_task = None

    def scan_formats(self):
        if self.format_task is not None:
            return
        root = self.model.index(str(self.folder))
        entries = {}
        for row in range(self.model.rowCount(root)):
            index = self.model.index(row, NAME, root)
            path = self.model.filePath(index)
            if Path(path).suffix.lower() in IMAGE_EXTENSIONS and not self.model.isDir(index):
                entries[path] = self.model.image_state(index)
        self.model.formats = {p: value for p, value in self.model.formats.items() if p in entries}
        pending = [(p, state) for p, state in entries.items()
                   if p not in self.model.formats or self.model.formats[p][0] != state]
        if pending:
            self.format_task = FormatTask(pending)
            self.format_task.signals.progress.connect(self.formats_ready)
            self.format_task.signals.finished.connect(self.formats_finished)
            QThreadPool.globalInstance().start(self.format_task)

    def formats_ready(self, token, batch):
        if self.format_task is None or token is not self.format_task.cancelled:
            return
        self.model.formats.update(batch)
        root = self.model.index(str(self.folder))
        first = self.model.index(0, FORMAT, root)
        last = self.model.index(self.model.rowCount(root)-1, FORMAT, root)
        if first.isValid() and last.isValid():
            self.model.dataChanged.emit(first, last, [Qt.DisplayRole, Qt.ToolTipRole])

    def formats_finished(self, token):
        if self.format_task is not None and token is self.format_task.cancelled:
            self.format_task = None
            self.schedule_formats()

    def request_menu(self, point):
        view = self.view()
        index = view.indexAt(point)
        if not index.isValid():
            view.clearSelection()
        elif not view.selectionModel().isSelected(index.siblingAtColumn(NAME)):
            view.selectionModel().setCurrentIndex(index, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
        self.menuRequested.emit(view.viewport().mapToGlobal(point))

    def view(self):return self.stack.currentWidget()
    def selected(self):return [Path(self.model.filePath(self.proxy.mapToSource(i))) for i in self.view().selectionModel().selectedRows(0)]
    def navigate(self,path,record=True):
        path=Path(os.path.abspath(os.path.expandvars(os.path.expanduser(str(path)))))
        if not path.is_dir():raise OSError('Папка не найдена: '+str(path))
        with os.scandir(path):pass
        if path != self.folder:
            self.cancel_formats()
            self.model.formats.clear()
        self.folder=path
        source_root = self.model.setRootPath(str(path))
        self.proxy.folder = self.model.filePath(source_root)
        self.proxy.search('')
        index=self.proxy.mapFromSource(source_root)
        for view in (self.tree,self.tiles):view.setRootIndex(index);view.clearSelection()
        if record and (self.position<0 or self.history[self.position]!=path):
            self.history=self.history[:self.position+1]+[path];self.position=len(self.history)-1
        self.schedule_formats()
        self.changed.emit()
    def travel(self,step):
        position=self.position+step
        if 0<=position<len(self.history):
            self.navigate(self.history[position],False);self.position=position;self.changed.emit()
    def set_mode(self,tiles):
        selected=self.view().selectionModel().selectedRows(0);self.stack.setCurrentIndex(int(tiles))
        self.view().clearSelection()
        for index in selected:self.view().selectionModel().select(index,QItemSelectionModel.Select|QItemSelectionModel.Rows)
        self.changed.emit()


class ExplorerDialog(QDialog):
    def __init__(self,main):
        super().__init__(main);self.main=main;self.worker=None;self.hidden=False
        self.setWindowTitle('Проводник · ' + APP_NAME)
        self.setWindowModality(Qt.WindowModal)
        self.setWindowFlags(self.windowFlags()|Qt.WindowMinimizeButtonHint|Qt.WindowMaximizeButtonHint)
        self.resize(1180,760)
        self.preferences=QSettings(str(app_config_dir()/'explorer.ini'),QSettings.IniFormat)
        self.tabs=QTabWidget();self.tabs.setDocumentMode(True);self.tabs.setTabsClosable(True);self.tabs.setMovable(True)
        self.tabs.tabCloseRequested.connect(self.close_tab);self.tabs.currentChanged.connect(self.sync)
        self.back=IconButton('chevron-left','Назад',compact=True);self.forward=IconButton('chevron-right','Вперёд',compact=True)
        self.up=IconButton('folder-open','На уровень выше',compact=True);self.reload=IconButton('rotate-cw','Обновить',compact=True)
        self.address=QLineEdit();self.address.setPlaceholderText('Путь к папке');self.address.setAccessibleName('Адрес папки')
        self.search=QLineEdit();self.search.setPlaceholderText('Поиск в текущей папке');self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(230);self.search.setMaximumWidth(300);self.search.setAccessibleName('Поиск в текущей папке')
        self.back.clicked.connect(lambda:self.travel(-1));self.forward.clicked.connect(lambda:self.travel(1))
        self.up.clicked.connect(lambda:self.navigate(self.current().folder.parent));self.reload.clicked.connect(self.refresh)
        self.address.returnPressed.connect(lambda:self.navigate(self.address.text()));self.search.textChanged.connect(self.filter_files)
        self.sidebar=QListWidget();self.sidebar.setMinimumWidth(170);self.sidebar.setMaximumWidth(240)
        self.sidebar.itemClicked.connect(lambda item:self.navigate(item.data(Qt.UserRole)) if item.data(Qt.UserRole) else None)
        self.status=QLabel();self.status.setObjectName('muted');self.status.setWordWrap(True)
        title=QLabel('Проводник');title.setObjectName('sectionTitle')
        self.new_tab=IconButton('plus','Новая вкладка',compact=True);self.new_tab.clicked.connect(lambda:self.add_tab(self.current().folder))
        self.theme=IconButton('moon','Тема',compact=True);menu=QMenu(self.theme)
        for key,label in THEME_NAMES.items():menu.addAction(label).triggered.connect(lambda checked=False,k=key:self.change_theme(k))
        self.theme.setMenu(menu)
        self.create=IconButton('file-plus','Создать папку');self.cut=IconButton('scissors','Вырезать',compact=True)
        self.copy=IconButton('copy','Копировать',compact=True);self.paste=IconButton('copy','Вставить',compact=True)
        self.rename=IconButton('pencil','Переименовать',compact=True);self.delete=IconButton('trash-2','В корзину',compact=True)
        self.view_button=IconButton('images','Вид');self.open_button=IconButton('play','Открыть в программе')
        self.open_button.setProperty('primary',True)
        self.create.clicked.connect(self.create_folder);self.cut.clicked.connect(lambda:self.copy_selection(True))
        self.copy.clicked.connect(lambda:self.copy_selection(False));self.paste.clicked.connect(self.paste_selection)
        self.rename.clicked.connect(self.rename_selection);self.delete.clicked.connect(self.trash_selection);self.open_button.clicked.connect(self.open_selected)
        view_menu=QMenu(self.view_button)
        view_menu.addAction('Таблица').triggered.connect(lambda:self.set_mode(False))
        view_menu.addAction('Крупные значки').triggered.connect(lambda:self.set_mode(True))
        view_menu.addSeparator()
        view_menu.addMenu(self.sort_menu(view_menu))
        view_menu.addMenu(self.filter_menu(view_menu))
        view_menu.addSeparator();hidden=view_menu.addAction('Скрытые файлы');hidden.setCheckable(True);hidden.toggled.connect(self.show_hidden)
        self.view_button.setMenu(view_menu)
        layout=QVBoxLayout(self);layout.setSpacing(10)
        top=QHBoxLayout();top.addWidget(title);top.addStretch();top.addWidget(self.new_tab);top.addWidget(self.theme);layout.addLayout(top)
        navigation=QHBoxLayout()
        for widget in (self.back,self.forward,self.up,self.reload,self.address,self.search):navigation.addWidget(widget,1 if widget is self.address else 0)
        layout.addLayout(navigation);commands=QHBoxLayout()
        for widget in (self.create,self.cut,self.copy,self.paste,self.rename,self.delete):commands.addWidget(widget)
        commands.addStretch();commands.addWidget(self.view_button);commands.addWidget(self.open_button);layout.addLayout(commands)
        splitter=QSplitter();splitter.addWidget(self.sidebar);splitter.addWidget(self.tabs);splitter.setStretchFactor(1,1)
        layout.addWidget(splitter,1);layout.addWidget(self.status);self.populate_sidebar()
        initial=main.settings.get('last_folder') or str(Path.home())
        self.add_tab(initial if Path(initial).is_dir() else Path.home())
        self.set_mode(self.preferences.value('tiles',False,type=bool))
        geometry=self.preferences.value('geometry')
        if geometry:self.restoreGeometry(geometry)
        for keys,callback in [('Alt+Left',lambda:self.travel(-1)),('Alt+Right',lambda:self.travel(1)),
            ('Alt+Up',lambda:self.navigate(self.current().folder.parent)),('Ctrl+L',self.focus_address),('Ctrl+F',self.search.setFocus),
            ('Ctrl+T',lambda:self.add_tab(self.current().folder)),('Ctrl+W',lambda:self.close_tab(self.tabs.currentIndex())),
            ('F5',self.refresh),('Ctrl+C',lambda:self.copy_selection(False)),('Ctrl+X',lambda:self.copy_selection(True)),
            ('Ctrl+V',self.paste_selection),('F2',self.rename_selection),('Delete',self.trash_selection),
            ('Ctrl+Shift+N',self.create_folder)]:
            action=QAction(self);action.setShortcut(QKeySequence(keys));action.triggered.connect(callback);self.addAction(action)
        for button in self.findChildren(QPushButton):button.setAutoDefault(False);button.setDefault(False)
        QApplication.clipboard().dataChanged.connect(self.sync);self.refresh_theme()
    def current(self):return self.tabs.currentWidget()
    def focus_address(self):self.address.setFocus();self.address.selectAll()
    def editing_text(self):return isinstance(QApplication.focusWidget(),QLineEdit)
    def populate_sidebar(self):
        entries=[('Быстрый доступ',None),('Главная',str(Path.home()))]
        for label,kind in [('Рабочий стол',QStandardPaths.DesktopLocation),('Загрузки',QStandardPaths.DownloadLocation),
            ('Документы',QStandardPaths.DocumentsLocation),('Изображения',QStandardPaths.PicturesLocation),('Видео',QStandardPaths.MoviesLocation),('Музыка',QStandardPaths.MusicLocation)]:
            path=QStandardPaths.writableLocation(kind)
            if path and Path(path).is_dir():entries.append((label,path))
        entries.append(('Этот компьютер',None));entries.extend((d.absoluteFilePath(),d.absoluteFilePath()) for d in QDir.drives())
        for title,path in entries:
            item=QListWidgetItem(title);item.setData(Qt.UserRole,path)
            if not path:item.setFlags(Qt.NoItemFlags)
            self.sidebar.addItem(item)
    def refresh_theme(self):
        if not hasattr(self,'sidebar'):return
        c=COLORS[QApplication.instance().property('theme') or 'dark']
        self.sidebar.setStyleSheet(f'QListWidget {{ background: {c["bg"]}; border: none; }} QListWidget::item {{ padding: 10px 8px; border-radius: 6px; }} QListWidget::item:selected {{ background: {c["selected"]}; border-left: 3px solid {c["accent"]}; }}')
        for i in range(self.sidebar.count()):
            item=self.sidebar.item(i)
            if item.data(Qt.UserRole):item.setIcon(icon('folder-open',c['accent']))
        self.tabs.setStyleSheet('QTreeView::item { min-height: 30px; padding: 3px; } QListView::item { padding: 6px; }')
        for i in range(self.tabs.count()):
            tab=self.tabs.widget(i);tab.model.folder_icon=icon('folder-open',c['accent'])
            tab.tree.viewport().update();tab.tiles.viewport().update()
            button=self.tabs.tabBar().tabButton(i,QTabBar.ButtonPosition.RightSide)
            if isinstance(button,QToolButton):button.setIcon(icon('x',c['muted']))
    def change_theme(self,key):self.main.theme_actions[key].trigger();self.refresh_theme()
    def add_tab(self,folder):
        if self.worker:return
        try:tab=FolderTab(folder,self)
        except OSError as exc:self.error(exc);return
        tab.changed.connect(self.sync);tab.opened.connect(self.open_path);tab.menuRequested.connect(self.context_menu)
        index=self.tabs.addTab(tab,tab.folder.name or str(tab.folder));self.tabs.setCurrentIndex(index)
        close=QToolButton();close.setAutoRaise(True);close.setFixedSize(26,26);close.setToolTip('Закрыть вкладку')
        close.clicked.connect(lambda:self.close_tab(self.tabs.indexOf(tab)))
        self.tabs.tabBar().setTabButton(index,QTabBar.ButtonPosition.RightSide,close)
        self.show_hidden(self.hidden);self.sync();self.refresh_theme()
    def close_tab(self,index):
        if self.worker:return
        if self.tabs.count()==1:self.reject();return
        tab=self.tabs.widget(index)
        tab.cancel_formats()
        self.tabs.removeTab(index)
        tab.deleteLater()
        self.sync()
    def navigate(self,path):
        if self.worker:return
        try:self.current().navigate(path);self.address.setText(str(self.current().folder));self.search.clear();self.sync()
        except (OSError,ValueError) as exc:self.error(exc);self.sync()
    def travel(self,step):
        if self.worker:return
        try:self.current().travel(step);self.search.clear();self.sync()
        except OSError as exc:self.error(exc)
    def refresh(self):
        if self.current():self.navigate(self.current().folder)
    def filter_files(self,text):
        if self.current():self.current().proxy.search(text);self.sync_status()
    def set_mode(self,tiles):
        if self.current():self.current().set_mode(tiles)
        self.preferences.setValue('tiles',tiles)
    def show_hidden(self,visible):
        self.hidden=visible
        for i in range(self.tabs.count()):self.tabs.widget(i).model.setFilter(QDir.AllEntries|QDir.AllDirs|QDir.NoDotAndDotDot|(QDir.Hidden if visible else QDir.Filter(0)))
    def sync(self,*_):
        tab=self.current()
        if tab is None:return
        # Do not erase a path the user is currently typing on directoryLoaded.
        if not self.address.hasFocus():self.address.setText(str(tab.folder))
        self.search.blockSignals(True);self.search.setText(tab.proxy.query);self.search.blockSignals(False)
        self.tabs.setTabText(self.tabs.currentIndex(),tab.folder.name or str(tab.folder));self.tabs.setTabToolTip(self.tabs.currentIndex(),str(tab.folder))
        busy=self.worker is not None;selection=tab.selected()
        self.back.setEnabled(not busy and tab.position>0);self.forward.setEnabled(not busy and tab.position<len(tab.history)-1)
        self.up.setEnabled(not busy and tab.folder.parent!=tab.folder)
        for widget in (self.copy,self.cut,self.delete):widget.setEnabled(not busy and bool(selection))
        self.rename.setEnabled(not busy and len(selection)==1);self.open_button.setEnabled(not busy and bool(selection))
        mime=QApplication.clipboard().mimeData();self.paste.setEnabled(not busy and mime is not None and mime.hasUrls())
        for widget in (self.create,self.address,self.reload,self.new_tab,self.sidebar):widget.setEnabled(not busy)
        self.sync_status()
    def sync_status(self):
        tab=self.current()
        if tab and not self.worker:
            self.status.setText(f'Элементов: {tab.proxy.rowCount(tab.view().rootIndex())}   ·   Выбрано: {len(tab.selected())}' + ('   ·   Поиск только в этой папке' if tab.proxy.query else ''))
    def error(self,message):QMessageBox.warning(self,'Проводник',str(message))
    def open_path(self,path):
        if self.worker:return
        path=Path(path)
        if path.is_dir():self.navigate(path);return
        if path.suffix.lower() in SUPPORTED_EXTENSIONS:
            try:self.main.load_folder(path.parent,selected=path);self.accept()
            except OSError as exc:self.error(exc)
        else:QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
    def open_selected(self):
        if self.editing_text() or self.worker:return
        paths=self.current().selected()
        if len(paths)==1:self.open_path(paths[0])
        elif paths:
            media=[p for p in paths if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS]
            if media:self.main.open_library_selection(media,media[0],self.current().folder);self.accept()
    def create_folder(self):
        if self.worker:return
        name,ok=QInputDialog.getText(self,'Создать папку','Имя папки:',text='Новая папка')
        if ok:
            try:(self.current().folder/valid_name(name)).mkdir();self.refresh()
            except (OSError,ValueError) as exc:self.error(exc)
    def rename_selection(self):
        if self.editing_text() or self.worker:return
        paths=self.current().selected()
        if len(paths)!=1:return
        path=paths[0];name,ok=QInputDialog.getText(self,'Переименовать','Новое имя:',text=path.name)
        if ok:
            try:
                target=path.with_name(valid_name(name))
                if target==path:return
                self.main.stop_all_video();rename_no_replace(path,target)
                self.main.refresh_after_batch([dict(status='OK',kind='rename',source=path,target=target)]);self.refresh()
            except (OSError,ValueError) as exc:self.error(exc)
    def copy_selection(self,move):
        if self.editing_text() or self.worker:return
        paths=self.current().selected()
        if not paths:return
        mime=QMimeData();mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        mime.setData('Preferred DropEffect',(2 if move else 1).to_bytes(4,'little'));QApplication.clipboard().setMimeData(mime)
        self.status.setText(f'{"Вырезано" if move else "Скопировано"}: {len(paths)}. Откройте папку назначения и нажмите «Вставить».')
    def paste_selection(self):
        if self.editing_text() or self.worker:return
        mime=QApplication.clipboard().mimeData()
        if mime is None:return
        paths=[Path(url.toLocalFile()) for url in mime.urls() if url.isLocalFile()]
        if not paths:return
        effect=mime.data('Preferred DropEffect')
        if not effect:effect=mime.data('application/x-qt-windows-mime;value="Preferred DropEffect"')
        move=int.from_bytes(bytes(effect)[:4],'little')==2
        self.main.stop_all_video();self.worker=TransferThread(paths,self.current().folder,move,self)
        self.worker.finished.connect(self.transfer_finished);self.worker.start();self.sync()
        self.status.setText('Перемещение…' if move else 'Копирование…')
    def transfer_finished(self):
        worker=self.worker;self.worker=None
        if not worker.error and worker.move:
            mime=QApplication.clipboard().mimeData()
            if mime and [Path(u.toLocalFile()) for u in mime.urls() if u.isLocalFile()]==worker.paths:QApplication.clipboard().clear()
        self.main.refresh_after_batch([]);self.refresh()
        if worker.error:self.error(worker.error)
        else:self.status.setText('Операция завершена. Совпадающие имена сохранены как отдельные копии.')
        worker.deleteLater()
    def trash_selection(self):
        if self.editing_text() or self.worker:return
        paths=self.current().selected()
        if not paths:return
        if QMessageBox.question(self,'Переместить в корзину',f'Переместить выбранные элементы ({len(paths)}) в корзину?',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        self.main.stop_all_video();errors=[]
        for path in paths:
            result=QFile.moveToTrash(str(path));success=result[0] if isinstance(result,tuple) else result
            if not success:errors.append(str(path))
        self.main.refresh_after_batch([]);self.refresh()
        if errors:self.error('Не удалось переместить в корзину:\n'+'\n'.join(errors))
    def action(self, menu, symbol, text, callback, enabled=True, shortcut=''):
        palette = COLORS[QApplication.instance().property('theme') or 'dark']
        action = menu.addAction(icon(symbol, palette['text']), text + ('\t' + shortcut if shortcut else ''))
        action.setEnabled(enabled)
        action.triggered.connect(callback)
        return action

    def sort_menu(self, parent):
        menu = QMenu('Сортировать', parent)
        menu.aboutToShow.connect(lambda: self.fill_sort_menu(menu))
        return menu

    def fill_sort_menu(self, menu):
        menu.clear()
        tree = self.current().tree
        for text, column, order in (
            ('Имя · А–Я', NAME, Qt.AscendingOrder),
            ('Формат · от широких к вертикальным', FORMAT, Qt.DescendingOrder),
            ('Формат · от вертикальных к широким', FORMAT, Qt.AscendingOrder),
            ('Размер · сначала крупные', SIZE, Qt.DescendingOrder),
            ('Дата изменения · сначала новые', MODIFIED, Qt.DescendingOrder),
        ):
            action = menu.addAction(text)
            action.setCheckable(True)
            action.setChecked(tree.header().sortIndicatorSection() == column and tree.header().sortIndicatorOrder() == order)
            action.triggered.connect(lambda checked=False, c=column, o=order: tree.sortByColumn(c, o))

    def filter_menu(self, parent):
        menu = QMenu('Показывать', parent)
        menu.aboutToShow.connect(lambda: self.fill_filter_menu(menu))
        return menu

    def fill_filter_menu(self, menu):
        menu.clear()
        tab = self.current()
        for label, extensions in MEDIA_FILTERS.items():
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(tab.proxy.media == extensions)
            action.triggered.connect(lambda checked=False, e=extensions: self.filter_media(e))

    def filter_media(self, extensions):
        self.current().proxy.show_media(extensions)
        self.sync()

    def open_default(self, path):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.error('Не удалось открыть файл в приложении Windows.')

    def open_with(self, path):
        from ctypes import wintypes

        class OpenAsInfo(ctypes.Structure):
            _fields_ = [('path', wintypes.LPCWSTR), ('class_name', wintypes.LPCWSTR), ('flags', wintypes.DWORD)]

        dialog = ctypes.windll.shell32.SHOpenWithDialog
        dialog.argtypes = [wintypes.HWND, ctypes.POINTER(OpenAsInfo)]
        dialog.restype = wintypes.LONG
        result = dialog(int(self.winId()), ctypes.byref(OpenAsInfo(str(path), None, 4)))
        if result < 0 and result & 0xffffffff != 0x800704c7:
            self.error('Не удалось открыть выбор приложения Windows.')

    def show_in_windows(self, path):
        process = QProcess(self)
        process.setProgram(str(Path(os.environ['SystemRoot']) / 'explorer.exe'))
        process.setNativeArguments(f'/select,"{path}"')
        started, _ = process.startDetached()
        process.deleteLater()
        if not started:
            self.error('Не удалось открыть Проводник Windows.')

    def edit_path(self, path):
        if not path.is_file():
            self.error('Файл больше не доступен.')
            return
        tab = self.current()
        root = tab.view().rootIndex()
        paths = []
        for row in range(tab.proxy.rowCount(root)):
            index = tab.proxy.mapToSource(tab.proxy.index(row, NAME, root))
            file = Path(tab.model.filePath(index))
            if file.suffix.lower() in SUPPORTED_EXTENSIONS and not tab.model.isDir(index):
                paths.append(file)
        if path not in paths:
            paths = [path]
        self.main.open_library_selection(paths, path, tab.folder)
        self.accept()
        QTimer.singleShot(0, self.main, self.main.edit_current_media)

    def build_context_menu(self):
        tab = self.current()
        paths = tab.selected()
        has_selection, idle = bool(paths), self.worker is None
        one = paths[0] if len(paths) == 1 else None
        has_media = any(p.suffix.lower() in SUPPORTED_EXTENSIONS and p.is_file() for p in paths)
        palette = COLORS[QApplication.instance().property('theme') or 'dark']
        menu = QMenu(self)
        menu.setStyleSheet(f'''
            QMenu {{ background: {palette['panel']}; border: 1px solid {palette['border']}; padding: 6px; }}
            QMenu::item {{ color: {palette['text']}; padding: 7px 24px 7px 30px; min-height: 18px; border-radius: 6px; }}
            QMenu::item:selected {{ background-color: {palette['selected']}; }}
            QMenu::item:disabled {{ color: {palette['muted']}; }}
            QMenu::separator {{ height: 1px; background: {palette['line']}; margin: 5px 5px; }}
            QMenu::icon {{ left: 7px; }}
        ''')
        if has_selection:
            opening = 'Открыть в программе' if has_media else 'Открыть'
            self.action(menu, 'play' if has_media else 'folder-open', opening, self.open_selected,
                        idle and (one is not None or has_media), 'Enter')
            if one is not None and one.is_dir():
                self.action(menu, 'folder-open', 'Открыть в новой вкладке', lambda: self.add_tab(one), idle)
            elif one is not None and has_media:
                self.action(menu, 'pencil', 'Изменить в программе', lambda: self.edit_path(one), idle)
                self.action(menu, 'maximize', 'Открыть в приложении по умолчанию', lambda: self.open_default(one), idle)
                if os.name == 'nt':
                    self.action(menu, 'images', 'Открыть с помощью…', lambda: self.open_with(one), idle)
            menu.addSeparator()
            self.action(menu, 'scissors', 'Вырезать', lambda: self.copy_selection(True), idle, 'Ctrl+X')
            self.action(menu, 'copy', 'Копировать', lambda: self.copy_selection(False), idle, 'Ctrl+C')
            self.action(menu, 'pencil', 'Переименовать', self.rename_selection, idle and one is not None, 'F2')
            self.action(menu, 'trash-2', 'В корзину', self.trash_selection, idle, 'Del')
        else:
            self.action(menu, 'file-plus', 'Создать папку', self.create_folder, idle)
            self.action(menu, 'rotate-cw', 'Обновить', self.refresh, idle, 'F5')
        self.action(menu, 'copy', 'Вставить', self.paste_selection, self.paste.isEnabled(), 'Ctrl+V')
        menu.addSeparator()
        for submenu, symbol in ((self.sort_menu(menu), 'settings-2'), (self.filter_menu(menu), 'images')):
            submenu.setIcon(icon(symbol, palette['text']))
            menu.addMenu(submenu)
        menu.addSeparator()
        self.action(menu, 'copy', 'Копировать путь', lambda: QApplication.clipboard().setText(
            '\n'.join(map(str, paths or [tab.folder]))))
        if os.name == 'nt' and (one is not None or not has_selection):
            self.action(menu, 'folder-open', 'Показать в Проводнике Windows',
                        lambda: self.show_in_windows(one or tab.folder))
        self.action(menu, 'info', 'Свойства', self.properties)
        return menu

    def context_menu(self, point):
        menu = self.build_context_menu()
        try:
            menu.exec(point)
        finally:
            menu.deleteLater()
    def properties(self):
        paths=self.current().selected() or [self.current().folder]
        lines=[]
        for path in paths[:20]:
            try:
                from datetime import datetime
                st=path.stat()
                tab = self.current()
                dimensions = tab.model.dimensions(tab.model.index(str(path))) if path.suffix.lower() in IMAGE_EXTENSIONS else None
                detail = f'\nИзображение: {dimensions[0]} × {dimensions[1]} пикселей ({aspect_label(*dimensions)})' if dimensions else ''
                lines.append(f'{path.name or path}\n{path}\n' + ('Папка' if path.is_dir() else f'{st.st_size:,} байт') +
                             '\nИзменён: '+datetime.fromtimestamp(st.st_mtime).strftime('%d.%m.%Y %H:%M') + detail)
            except OSError:lines.append(str(path)+' — недоступен')
        QMessageBox.information(self,'Свойства', '\n\n'.join(lines))

    def done(self,result):
        if self.worker:self.error('Дождитесь завершения файловой операции.');return
        for index in range(self.tabs.count()):
            self.tabs.widget(index).cancel_formats()
        self.preferences.setValue('geometry',self.saveGeometry());self.preferences.sync();super().done(result)
