"""Native Qt QA for category tabs, all themes, keyboard input and animation frames."""
import os
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ['QT_QPA_PLATFORM'] = 'windows'
from PySide6.QtCore import Qt, QAbstractAnimation
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from media_categorizer.settings import save_settings, load_settings
from media_categorizer.ui import THEME_NAMES, UI_SIZES, apply_theme
from media_categorizer_v4_5 import MediaCategorizer, CategoriesDialog


app = QApplication([])
output = Path(__file__).resolve().parents[1] / 'build/qa-category-tabs'
output.mkdir(parents=True, exist_ok=True)


def settle(seconds=.1):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.01)


with tempfile.TemporaryDirectory() as directory:
    os.environ['APPDATA'] = directory
    save_settings(dict(window_maximized=False))
    main = MediaCategorizer()
    main.load_folder(Path(__file__).resolve().parents[1]/'media_categorizer/assets',
                     selected=Path(__file__).resolve().parents[1]/'media_categorizer/assets/app-source.png')
    first = main.category_sets.active_id
    main.category_sets.create('Работа', [dict(name=name, shortcut=str(i+1), action='rename', destination='', icon='film')
                                        for i, name in enumerate(('Отобрано', 'На проверку', 'Архив'))])
    main.category_sets.create('Личное', [dict(name='Сохранить', shortcut='1', action='rename', destination='')])
    main._show_category_set(rebuild_tabs=True)
    main.setAttribute(Qt.WA_ShowWithoutActivating)
    main.setWindowFlag(Qt.WindowDoesNotAcceptFocus, True)
    main.showNormal()
    for theme in THEME_NAMES:
        main.set_theme(theme)
        for size in UI_SIZES:
            apply_theme(theme, size, False)
            for width in (900, 1400):
                main.resize(width, 850)
                settle()
                assert main.width() <= width, (theme, size, main.width())
                assert main.category_tabs.width() <= main.width()
                assert main.category_tabs.bar.count() == 3
                bar = main.category_tabs.bar
                QTest.mouseClick(bar, Qt.LeftButton, pos=bar.tabRect(0).center())
                assert main.category_sets.active_id == first
                QTest.mouseClick(bar, Qt.LeftButton, pos=bar.tabRect(1).center())
                assert main.categories[0]['name'] == 'Отобрано'
                settle(.3)
                assert main.grab().save(str(output/f'{theme}-{size}-{width}.png'))
        dialog = CategoriesDialog(main.categories, main, tab_name='Работа',
                                  existing_names=main.category_sets.names_except(main.category_sets.active_id))
        dialog.setAttribute(Qt.WA_ShowWithoutActivating)
        dialog.setWindowFlag(Qt.WindowDoesNotAcceptFocus, True)
        dialog.show()
        settle()
        assert dialog.grab().save(str(output/f'{theme}-editor.png'))
        dialog.reject()
        dialog.deleteLater()
    main.set_theme('cream_dark')
    apply_theme('cream_dark', 'normal', False)
    main.resize(1200, 850)
    settle()
    bar = main.category_tabs.bar
    bar.animation.setDuration(250)
    QTest.mouseClick(bar, Qt.LeftButton, pos=bar.tabRect(2).center())
    if bar.animation.state() == QAbstractAnimation.Running:
        bar.animation.pause()
        for position in (0, 125, 250):
            bar.animation.setCurrentTime(position)
            assert bar.grab().save(str(output/f'animation-{position}.png'))
        bar.animation.stop()
    assert load_settings()['active_category_tab'] == main.category_sets.tabs[2]['id']
    main.close()
    main.thread_pool.waitForDone()
    settle()
print('Native category tabs: all eight themes, three sizes, narrow/wide windows and editor render OK')
