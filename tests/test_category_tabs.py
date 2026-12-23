import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from copy import deepcopy
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt, QPropertyAnimation
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from media_categorizer.category_sets import CategorySets
from media_categorizer.settings import load_settings, save_settings
from media_categorizer_v4_5 import MediaCategorizer, CategoriesDialog


def category(name, destination='', shortcut='1'):
    return dict(name=name, action='copy' if destination else 'rename', destination=destination,
                shortcut=shortcut, color='#82d9a2', icon='film')


class CategoryTabsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {'APPDATA': str(self.root/'config')})
        self.env.start()
        self.windows = []
        save_settings(dict(categories=[category('Первый')], window_maximized=False))

    def tearDown(self):
        self.app.setProperty('reduced_motion', False)
        for window in reversed(self.windows):
            window.active_file_operation = None
            window.close()
            window.thread_pool.waitForDone()
            window.deleteLater()
        self.app.processEvents()
        self.env.stop()
        self.temp.cleanup()

    def main(self):
        main = MediaCategorizer()
        self.windows.append(main)
        main.showNormal()
        self.app.processEvents()
        return main

    def wait_for_folder(self, main):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            self.app.processEvents()
            if not main._folder_loading and main.current_file and not main.current_image.isNull():
                return
            time.sleep(.002)
        self.fail('Folder/photo load did not finish')

    def add_tab(self, main, name='Вторая', categories=None):
        main._persist_settings()
        tab = main.category_sets.create(name, categories or [category('Второй')])
        main._show_category_set(rebuild_tabs=True)
        return tab['id']

    def test_migrates_current_categories_and_all_legacy_profiles_without_aliasing(self):
        current = [category('Сейчас', 'D:/Sorted')]
        legacy = dict(categories=current, category_profiles={'Работа': [category('Работа')], 'Архив': current})
        model = CategorySets(legacy)
        self.assertEqual([t['name'] for t in model.tabs], ['Работа', 'Архив'])
        self.assertEqual(model.active['name'], 'Архив')
        model.active['categories'][0]['name'] = 'Изменено'
        self.assertEqual(current[0]['name'], 'Сейчас')
        stored = {}
        model.store(stored)
        restored = CategorySets(stored)
        self.assertEqual(restored.active, model.active)
        stored['categories'][0]['name'] = 'External'
        self.assertEqual(restored.active['categories'][0]['name'], 'Изменено')
        other = CategorySets(dict(categories=[category('Новый')], category_profiles=legacy['category_profiles']))
        self.assertEqual(other.tabs[0]['name'], 'Основные')
        self.assertEqual(len(other.tabs), 3)

    def test_copy_rename_delete_and_invalid_names_keep_sets_independent(self):
        model = CategorySets(load_settings())
        first_id = model.active_id
        categories = model.select(first_id)
        tab = model.create('Вторая', categories)
        categories[0]['name'] = 'Изменение вне набора'
        model.update_active([category('Другая', 'D:/Other')])
        self.assertEqual(model.find(first_id)['categories'][0]['name'], 'Первый')
        self.assertEqual(tab['categories'][0]['destination'], 'D:/Other')
        for name in ('', 'Основные', 'оСНОВНЫЕ', 'x'*81):
            with self.assertRaises(ValueError):
                model.rename(tab['id'], name)
        model.rename(tab['id'], 'Видео')
        model.delete(tab['id'])
        self.assertEqual(model.active_id, first_id)
        with self.assertRaises(ValueError):
            model.delete(first_id)

    def test_recovers_duplicate_ids_and_bad_active_selection(self):
        model = CategorySets(dict(active_category_tab='missing', category_tabs=[None,
            {'id':'a', 'name':'Один', 'categories':[category('A')]},
            {'id':'a', 'name':'ОДИН', 'categories':[category('B')]}]))
        self.assertEqual(len({t['id'] for t in model.tabs}), 2)
        self.assertEqual(model.active_id, 'a')
        self.assertEqual(model.tabs[1]['name'], 'ОДИН (2)')

    def test_switch_persists_categories_order_selection_and_active_shortcuts(self):
        main = self.main()
        first = main.category_sets.active_id
        second = self.add_tab(main, categories=[category('Копия', 'D:/Other'), category('Ещё', shortcut='2')])
        main.switch_category_tab(first)
        self.assertEqual(set(main.category_buttons), {'Первый'})
        self.assertEqual(len(main.category_actions), 1)
        with patch.object(main, 'process_categories') as process:
            main.category_actions[0].trigger()
            process.assert_called_once_with(['Первый'])
        main.switch_category_tab(second)
        main.reorder_category('Копия', '')
        main.switch_category_tab(first)
        main.switch_category_tab(second)
        self.assertEqual([c['name'] for c in main.categories], ['Ещё', 'Копия'])
        reopened = self.main()
        self.assertEqual(reopened.category_sets.active_id, second)
        self.assertEqual(reopened.categories, main.categories)
        self.assertEqual(reopened.categories[1]['destination'], 'D:/Other')

    def test_create_edit_copy_cancel_and_delete_use_saved_independent_tabs(self):
        main = self.main()
        first = main.category_sets.active_id
        menu = main.category_tabs.actions_menu
        self.assertEqual([a.text() for a in menu.actions() if not a.isSeparator()], [
            'Создать вкладку…', 'Изменить категории…', 'Сохранить копию вкладки…',
            'Переименовать вкладку…', 'Удалить вкладку…',
        ])
        def save_new(dialog):
            dialog.name_edit.setText('Работа')
            dialog.table.item(0, 0).setText('Рабочее')
            dialog.try_accept()
            return dialog.result()
        with patch.object(CategoriesDialog, 'exec', save_new):
            menu.actions()[0].trigger()
        second = main.category_sets.active_id
        self.assertEqual(main.categories[0]['name'], 'Рабочее')
        def save_copy(dialog):
            dialog.name_edit.setText('Личное')
            dialog.table.item(0, 0).setText('Личное')
            dialog.try_accept()
            return dialog.result()
        with patch.object(CategoriesDialog, 'exec', save_copy):
            main.copy_category_tab()
        third = main.category_sets.active_id
        self.assertEqual(main.category_sets.find(second)['categories'][0]['name'], 'Рабочее')
        main.switch_category_tab(second)
        def save_edits(dialog):
            dialog.name_edit.setText('Работа — видео')
            dialog.table.item(0, 0).setText('Рабочее видео')
            dialog.try_accept()
            return dialog.result()
        with patch.object(CategoriesDialog, 'exec', save_edits):
            main.edit_categories()
        self.assertEqual(main.category_sets.active['name'], 'Работа — видео')
        self.assertEqual(main.category_sets.find(third)['categories'][0]['name'], 'Личное')
        main.switch_category_tab(third)
        before = deepcopy(main.category_sets.tabs)
        with patch.object(CategoriesDialog, 'exec', return_value=QDialog.Rejected):
            main.create_category_tab()
            main.edit_categories()
        self.assertEqual(main.category_sets.tabs, before)
        with patch('media_categorizer_v4_5.QMessageBox.question', return_value=QMessageBox.No):
            main.delete_category_tab()
        self.assertEqual(main.category_sets.tabs, before)
        with patch('media_categorizer_v4_5.QMessageBox.question', return_value=QMessageBox.Yes):
            main.delete_category_tab()
        self.assertEqual(len(main.category_sets.tabs), 2)
        main.switch_category_tab(first)
        with patch('media_categorizer_v4_5.QInputDialog.getText', return_value=('Основной набор', True)):
            main.rename_category_tab()
        self.assertEqual(load_settings()['category_tabs'][0]['name'], 'Основной набор')

    def test_busy_switch_does_not_change_categories_or_selected_tab(self):
        main = self.main()
        first = main.category_sets.active_id
        second = self.add_tab(main)
        main.active_file_operation = {'operation': 'fixture'}
        main.update_controls()
        self.assertFalse(main.category_tabs.isEnabled())
        main.switch_category_tab(first)
        self.assertEqual(main.category_sets.active_id, second)
        self.assertEqual(main.categories[0]['name'], 'Второй')
        self.assertEqual(main.category_tabs.bar.tabData(main.category_tabs.bar.currentIndex()), second)

    def test_many_tabs_keyboard_navigation_and_reduced_motion(self):
        main = self.main()
        for i in range(15):
            main.category_sets.create('Длинное название набора ' + str(i), [category(str(i))])
        main._show_category_set(rebuild_tabs=True)
        main.resize(900, 700)
        self.app.processEvents()
        bar = main.category_tabs.bar
        self.assertLessEqual(main.width(), 900)
        bar.setFocus()
        with patch.object(main, 'previous_file') as previous:
            QTest.keyClick(bar, Qt.Key_Home)
            self.assertEqual(bar.currentIndex(), 0)
            QTest.keyClick(bar, Qt.Key_Right)
            self.assertEqual(bar.currentIndex(), 1)
            self.assertFalse(previous.called)
        self.assertEqual(bar.animation.state(), QPropertyAnimation.Stopped)
        self.app.setProperty('reduced_motion', True)
        main.switch_category_tab(main.category_sets.tabs[2]['id'])
        self.assertEqual(bar.animation.state(), QPropertyAnimation.Stopped)

    def test_rapid_tab_clicks_finish_on_latest_set_without_delaying_switch(self):
        main = self.main()
        first = main.category_sets.active_id
        second = self.add_tab(main)
        bar = main.category_tabs.bar
        with patch('media_categorizer.category_tabs.motion_enabled', return_value=True):
            QTest.mouseClick(bar, Qt.LeftButton, pos=bar.tabRect(0).center())
            self.assertEqual(main.category_sets.active_id, first)
            self.assertEqual(bar.animation.state(), QPropertyAnimation.Running)
            QTest.mouseClick(bar, Qt.LeftButton, pos=bar.tabRect(1).center())
            self.assertEqual(main.category_sets.active_id, second)
            bar.animation.setCurrentTime(bar.animation.duration())
            self.app.processEvents()
            self.assertEqual(bar.get_indicator(), bar.selected_rect())

    def test_tab_editor_rejects_duplicate_name_before_saving_categories(self):
        main = self.main()
        dialog = CategoriesDialog(main.categories, main, tab_name='Работа', existing_names=['Работа'])
        with patch('media_categorizer_v4_5.QMessageBox.warning') as warning:
            dialog.try_accept()
            self.assertTrue(warning.called)
            self.assertEqual(dialog.result(), QDialog.Rejected)
        dialog.reject()

    def test_file_actions_use_active_set_and_switch_waits_for_real_copy(self):
        image = QImage(80, 60, QImage.Format_RGB32)
        image.fill(Qt.red)
        source = self.root/'source.png'
        image.save(str(source))
        original = source.read_bytes()
        main = self.main()
        main.load_folder(self.root)
        self.wait_for_folder(main)
        first = main.category_sets.active_id
        second = self.add_tab(main, categories=[category('COPY', str(self.root/'out'))])
        main.category_actions[0].trigger()
        self.assertIsNotNone(main.active_file_operation)
        main.switch_category_tab(first)
        self.assertEqual(main.category_sets.active_id, second)
        deadline = time.monotonic()+20
        while main.active_file_operation and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertIsNone(main.active_file_operation)
        self.assertEqual((self.root/'out/source.png').read_bytes(), original)
        self.assertEqual(source.read_bytes(), original)
        main.switch_category_tab(first)
        main.load_folder(self.root)
        self.wait_for_folder(main)
        main.category_actions[0].trigger()
        renamed = self.root/'Первый_source.png'
        self.assertTrue(renamed.exists())
        self.assertEqual(renamed.read_bytes(), original)
        self.assertFalse(source.exists())
        with patch('media_categorizer_v4_5.QMessageBox.question', return_value=QMessageBox.Yes):
            main.delete_category_tab()
        self.assertTrue(renamed.exists())
        self.assertEqual((self.root/'out/source.png').read_bytes(), original)

    def test_category_applies_immediately_after_selecting_tab_with_mouse(self):
        image = QImage(80, 60, QImage.Format_RGB32)
        image.fill(Qt.red)
        source = self.root/'source.png'
        image.save(str(source))
        main = self.main()
        main.load_folder(self.root)
        self.wait_for_folder(main)
        self.add_tab(main)
        bar = main.category_tabs.bar
        QTest.mouseClick(bar, Qt.LeftButton, pos=bar.tabRect(0).center())
        QTest.keyClick(bar, Qt.Key_1)
        self.assertTrue((self.root/'Первый_source.png').exists())
        self.assertFalse(source.exists())
