"""Inline volume control and application settings."""
from PySide6.QtCore import Qt, QEvent
from PySide6.QtWidgets import (QApplication, QWidget, QFrame, QDialog, QLabel, QSlider,
    QVBoxLayout, QHBoxLayout, QFormLayout, QComboBox, QGroupBox, QGridLayout, QSpinBox, QPushButton,
    QGraphicsBlurEffect, QScrollArea)
from .theme_picker import ThemePicker
from .sounder_themes import normalize_theme
from .ui import IconButton, ToggleSwitch, COLORS, THEME_NAMES, IntegerSpinBox, ChoiceBox


class VolumeControl(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._wheel_remainder = 0
        self._last_volume = 100
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 200)
        self.slider.setValue(100)
        self.slider.setPageStep(10)
        self.slider.setMinimumWidth(80)
        self.slider.setAccessibleName('Громкость видео')
        self.slider.setToolTip('Громкость видео от 0 до 200%. Выше 100% звук усиливается')
        self.button = IconButton('volume-2', 'Выключить звук', compact=True)
        self.lower_btn = IconButton('minus', 'Уменьшить громкость на 5%', compact=True)
        self.raise_btn = IconButton('plus', 'Увеличить громкость на 5%', compact=True)
        self.value_label = QPushButton('100%')
        self.value_label.setMinimumWidth(64)
        self.value_label.setCursor(Qt.PointingHandCursor)
        self.value_label.setToolTip('Вернуть громкость к 100%')
        self.value_label.setAccessibleName('Вернуть громкость к 100%')
        self.lower_btn.clicked.connect(lambda: self.slider.setValue(self.slider.value() - 5))
        self.raise_btn.clicked.connect(lambda: self.slider.setValue(self.slider.value() + 5))
        self.value_label.clicked.connect(lambda: self.slider.setValue(100))
        self.button.clicked.connect(self.toggle_mute)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self.slider)
        row = QHBoxLayout()
        for button in (self.lower_btn, self.value_label, self.raise_btn, self.button):
            row.addWidget(button)
            button.installEventFilter(self)
        self.slider.installEventFilter(self)
        layout.addLayout(row)
        self.slider.valueChanged.connect(self.update_volume)
        self.update_volume(100)

    def toggle_mute(self):
        self.slider.setValue(0 if self.slider.value() else self._last_volume)

    def update_volume(self, value):
        if value:
            self._last_volume = value
        self.value_label.setText(f'{value}%')
        self.button.icon_name = 'volume-x' if value == 0 else 'volume-2'
        self.button.refresh_icon()
        action = 'Выключить звук' if value else 'Включить звук'
        self.button.setToolTip(action + ' · Колесо меняет громкость')
        self.button.setAccessibleName(action)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Wheel:
            return self.adjust_volume_wheel(event)
        if watched is self.button and event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Up, Qt.Key_Down):
                self.slider.setValue(self.slider.value() + (5 if event.key() == Qt.Key_Up else -5))
                return True
        return super().eventFilter(watched, event)

    def adjust_volume_wheel(self, event):
        delta = event.angleDelta().y() or event.pixelDelta().y()*3
        if not self.isEnabled() or not delta:
            event.ignore()
            return False
        self._wheel_remainder += delta
        steps = int(self._wheel_remainder / 120)
        self._wheel_remainder -= steps*120
        if steps:
            self.slider.setValue(self.slider.value() + steps*5)
        event.accept()
        return True


class AppSettingsDialog(QDialog):
    def __init__(self, owner):
        super().__init__(owner, Qt.Dialog)
        self.setObjectName('workspaceSettings')
        self.setWindowTitle('Настройки')
        self.setWindowModality(Qt.WindowModal)
        self.resize(752,min(780,self.screen().availableGeometry().height()-76))
        title = QLabel('Настройки')
        title.setObjectName('sectionTitle')
        accent, mode = normalize_theme(QApplication.instance().property('theme')).rsplit('_',1)
        self.theme_picker = ThemePicker(accent,mode=='dark')
        self.dark_switch = ToggleSwitch('Тёмная тема')
        self.dark_switch.setChecked(mode=='dark')
        self.theme_picker.accentChanged.connect(self.change_theme)
        self.dark_switch.toggled.connect(self.change_theme)
        self.position_combo = ChoiceBox()
        self.position_combo.addItem('Снизу','bottom')
        self.position_combo.addItem('Слева','left')
        self.position_combo.setCurrentIndex(self.position_combo.findData(owner.settings.get('category_position','bottom')))
        self.position_combo.currentIndexChanged.connect(lambda:owner.set_category_position(self.position_combo.currentData()))
        self.height_spin = IntegerSpinBox()
        self.height_spin.setRange(130,800)
        self.height_spin.setSuffix(' px')
        self.height_spin.setValue(owner.settings.get('category_height_'+owner.settings.get('category_position','bottom'),220))
        self.height_spin.valueChanged.connect(owner.set_category_height)
        self.position_combo.currentIndexChanged.connect(self.sync_height)
        self.category_width_spin = IntegerSpinBox()
        self.category_width_spin.setRange(100,600)
        self.category_width_spin.setSuffix(' px')
        self.category_width_spin.setValue(owner.settings.get('category_button_width',220))
        self.category_height_spin = IntegerSpinBox()
        self.category_height_spin.setRange(48,180)
        self.category_height_spin.setSuffix(' px')
        self.category_height_spin.setValue(owner.settings.get('category_button_height',62))
        self.category_width_spin.valueChanged.connect(lambda value:owner.set_category_button_size(width=value))
        self.category_height_spin.valueChanged.connect(lambda value:owner.set_category_button_size(height=value))
        self.column_combo = ChoiceBox()
        for count in (2,3):
            self.column_combo.addItem(str(count),count)
        self.column_combo.setCurrentIndex(owner.category_columns()-2)
        self.column_combo.currentIndexChanged.connect(lambda: owner.set_category_columns(self.column_combo.currentData()))
        self.category_form = form = QFormLayout()
        form.addRow('Панель категорий',self.position_combo)
        form.addRow('Колонки категорий',self.column_combo)
        form.addRow('Высота панели',self.height_spin)
        form.addRow('Ширина кнопок категорий',self.category_width_spin)
        form.addRow('Высота кнопок категорий',self.category_height_spin)
        self.sync_height()
        self.preview_quality = ToggleSwitch('Просмотр и монтаж до 720p')
        self.preview_quality.setToolTip('Ограничивает разрешение предпросмотра в Сортировке и редакторе. Исходные файлы не меняются.')
        self.preview_quality.setChecked(owner.smooth_preview_action.isChecked())
        self.preview_quality.toggled.connect(owner.smooth_preview_action.setChecked)
        tools = QGridLayout()
        for i,(name,label,callback) in enumerate((('copy','Поиск похожих файлов',owner.show_duplicates),('info','О программе и обновления',owner.show_updates))):
            button = IconButton(name,label)
            button.clicked.connect(lambda checked=False, callback=callback: self.open_tool(callback))
            tools.addWidget(button,i//2,i%2)
        close = IconButton('check','Готово')
        close.setProperty('primary',True)
        close.clicked.connect(self.accept)
        content = QWidget()
        column = QVBoxLayout(content)
        column.setSpacing(16)
        theme_title = QLabel('Цветовая тема')
        theme_title.setObjectName('sectionTitle')
        column.addWidget(theme_title)
        column.addWidget(self.theme_picker)
        column.addWidget(self.dark_switch)
        column.addLayout(form)
        column.addWidget(self.preview_quality)
        column.addLayout(tools)
        column.addStretch()
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(content)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22,20,22,20)
        layout.setSpacing(16)
        layout.addWidget(title)
        layout.addWidget(area,1)
        layout.addWidget(close,0,Qt.AlignRight)

    def change_theme(self, *_):
        mode = 'dark' if self.dark_switch.isChecked() else 'light'
        self.parent().set_theme(self.theme_picker.current_accent()+'_'+mode)

    def refresh_theme(self):
        if hasattr(self,'dark_switch'):
            mode = normalize_theme(QApplication.instance().property('theme')).rsplit('_',1)[1]
            self.dark_switch.blockSignals(True)
            self.dark_switch.setChecked(mode=='dark')
            self.dark_switch.blockSignals(False)

    def open_tool(self, callback):
        self.hide()
        try:
            callback()
        finally:
            self.show()
            self.raise_()
            self.activateWindow()

    def sync_height(self):
        left = self.position_combo.currentData() == 'left'
        for control in (self.height_spin,self.category_width_spin):
            self.category_form.setRowVisible(control,not left)
        self.category_form.setRowVisible(self.column_combo,left)
        self.height_spin.blockSignals(True)
        self.height_spin.setValue(self.parent().settings.get('category_height_'+self.position_combo.currentData(),220))
        self.height_spin.blockSignals(False)


class SettingsBackdrop(QLabel):
    def __init__(self, owner):
        super().__init__(owner.centralWidget())
        self.setPixmap(owner.centralWidget().grab())
        self.setScaledContents(True)
        self.setGeometry(owner.centralWidget().rect())
        blur = QGraphicsBlurEffect(self)
        blur.setBlurRadius(18)
        self.setGraphicsEffect(blur)
        self.parentWidget().installEventFilter(self)
        self.show()
        self.raise_()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize:
            self.setGeometry(watched.rect())
        return super().eventFilter(watched,event)
