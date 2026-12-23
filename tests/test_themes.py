import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import tempfile
import unittest
import json
from unittest.mock import patch
from PySide6.QtGui import QImage, QColor, QPalette
from PySide6.QtWidgets import QApplication, QTextEdit
from media_categorizer.ui import COLORS, THEME_NAMES, apply_theme, ToggleSwitch
from media_categorizer.category_widgets import CategoryButton
from media_categorizer.settings import load_settings, normalize_categories
from media_categorizer.timeline import RangeTimeline
from media_categorizer.photo_editor import PhotoEditor
from media_categorizer.updates import UpdatePrompt
from media_categorizer_v4_5 import MediaCategorizer


def luminance(hex_color):
    c = QColor(hex_color)
    rgb = [v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4 for v in (c.redF(),c.greenF(),c.blueF())]
    return sum(v*k for v,k in zip(rgb,(.2126,.7152,.0722)))


class ThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        apply_theme('dark')

    def test_all_twenty_palettes_match_playerium_exactly(self):
        from media_categorizer.sounder_themes import normalize_theme, tokens, ACCENTS
        reference = json.loads((Path(__file__).parent/'fixtures/playerium-palettes.json').read_text(encoding='utf-8'))
        self.assertEqual(len(reference),20)
        self.assertEqual(set(COLORS),{item['id'].replace('-','_') for item in reference})
        self.assertEqual(set(ACCENTS),{item['accent'] for item in reference})
        for item in reference:
            identifier = item['id'].replace('-','_')
            self.assertEqual(normalize_theme(item['id']),identifier)
            self.assertEqual(tokens(item['accent'],item['scheme']=='dark'),item['tokens'],identifier)
            self.assertEqual({key:COLORS[identifier][key] for key in item['tokens']},item['tokens'],identifier)

    def test_gif_queue_fits_compact_workspace_and_survives_theme_change(self):
        from gifer.app import MainWindow, apply_theme as apply_gifer_theme
        from media_categorizer import workspace
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            'GIFER_DATA_DIR': folder, 'CONTENT_MANAGER_THEME_FILE': str(Path(folder)/'theme.txt'),
        }), patch.object(MainWindow, 'next_poster'):
            workspace.save_shared_theme('neutral_dark')
            window = MainWindow()
            window.settings.values['auto'] = False
            try:
                window.resize(610, 380)
                window.show()
                self.app.processEvents()
                self.assertTrue(window.drop.isVisible())
                paths = [Path(folder)/(str(i) + ' Длинное имя' * 8 + '.mp4') for i in range(2)]
                for path in paths:
                    path.touch()
                window.add_files(paths)
                for theme in ('neutral_dark', 'brown_light'):
                    workspace.save_shared_theme(theme)
                    apply_gifer_theme(window.settings)
                    self.app.processEvents()
                    self.assertFalse(window.drop.isVisible())
                    self.assertTrue(window.scroll.isVisible())
                    self.assertLessEqual(window.width(), 610)
                    self.assertLessEqual(window.height(), 380)
                    self.assertEqual(window.scroll.horizontalScrollBar().maximum(), 0)
                    self.assertEqual(window.scroll.verticalScrollBar().maximum(), 0)
                    for row in window.rows.values():
                        self.assertTrue(row.action.isVisible())
                        self.assertFalse(row.action.icon().isNull())
                        self.assertFalse(row.progress.isVisible())
                        self.assertLessEqual(row.width(), window.scroll.viewport().width())
                for job in list(window.jobs):
                    window.remove_job(job.id)
                self.app.processEvents()
                self.assertTrue(window.drop.isVisible())
                self.assertFalse(window.scroll.isVisible())
            finally:
                window.close()
                window.deleteLater()

    def test_shared_theme_bidirectional_and_uses_exact_colors_in_gifer(self):
        from PySide6.QtTest import QTest
        from gifer.app import MainWindow, SettingsDialog, apply_theme as apply_gifer_theme
        from media_categorizer import workspace

        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            'APPDATA': folder, 'GIFER_DATA_DIR': folder,
            'CONTENT_MANAGER_THEME_FILE': str(Path(folder)/'workspace-theme.txt'),
            'CONTENT_MANAGER_INITIAL_THEME': 'brown_dark',
        }):
            sorter = MediaCategorizer()
            self.assertEqual(sorter.settings['theme'], 'brown_dark')
            workspace.watch_theme(sorter, lambda: sorter.settings['theme'],
                                  lambda theme: sorter.set_theme(theme, publish=False))
            gif = MainWindow()
            workspace.watch_theme(gif, lambda: self.app.property('workspace_theme'),
                                  lambda _: apply_gifer_theme(gif.settings))
            chooser = SettingsDialog(gif.settings, gif)
            try:
                self.assertEqual(chooser.shared_choice.count(), len(THEME_NAMES))
                sorter.set_theme('green_light')
                QTest.qWait(260)
                self.assertEqual(chooser.shared_choice.currentData(), 'green_light')
                self.assertEqual(self.app.property('workspace_theme'), 'green_light')
                self.assertEqual(self.app.palette().color(QPalette.Window).name(), COLORS['green_light']['bg'])

                chooser.shared_choice.setCurrentIndex(chooser.shared_choice.findData('rose_dark'))
                QTest.qWait(260)
                self.assertEqual(sorter.settings['theme'], 'rose_dark')
                self.assertTrue(sorter.theme_actions['rose_dark'].isChecked())
                self.assertEqual(workspace.shared_theme(), 'rose_dark')
                self.assertEqual(workspace.theme_path().read_text().strip(), 'rose_dark')
            finally:
                chooser.deleteLater()
                gif.close()
                gif.deleteLater()
                sorter.close()
                sorter.deleteLater()

    def test_theme_preview_cards_fit_every_row_at_narrow_and_wide_sizes(self):
        from media_categorizer.theme_picker import ThemePicker
        picker = ThemePicker('neutral')
        try:
            for width,columns in ((356,3),(580,3),(600,5),(760,5)):
                picker.resize(width,462)
                picker.show()
                self.app.processEvents()
                picker.grid.activate()
                self.assertEqual(picker._columns,columns)
                self.assertEqual(len(picker.cards),10)
                rects=[card.geometry() for card in picker.cards.values()]
                for index,rect in enumerate(rects):
                    self.assertTrue(picker.rect().contains(rect),(width,index,rect))
                    for other in rects[index+1:]:self.assertFalse(rect.intersects(other),(width,rect,other))
        finally:
            picker.close();picker.deleteLater()

    def test_palette_text_contrast_and_complete_roles(self):
        self.assertEqual(set(THEME_NAMES), set(COLORS))
        for name, colors in COLORS.items():
            self.assertEqual(set(colors), set(COLORS['dark']))
            for background in ('bg','panel','selected','border'):
                l1,l2 = sorted((luminance(colors['text']),luminance(colors[background])))
                self.assertGreaterEqual((l2+.05)/(l1+.05), 4.5, (name,background))
            apply_theme(name)
            self.assertEqual(self.app.palette().color(QPalette.Window).name(), colors['bg'])
            self.assertEqual(self.app.palette().color(QPalette.Link).name(), colors['accent'])
            edit = QTextEdit()
            self.assertEqual(edit.palette().color(QPalette.Text).name(), colors['text'])
            edit.deleteLater()

    def test_selection_persists_and_reloads_all_themes(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'APPDATA':directory}):
            main = MediaCategorizer()
            try:
                for theme in THEME_NAMES:
                    main.theme_actions[theme].trigger()
                    self.assertEqual(load_settings()['theme'], theme)
                    self.assertTrue(main.theme_actions[theme].isChecked())
                    self.assertEqual(sum(a.isChecked() for a in main.theme_actions.values()), 1)
                for current, opposite in (('brown_dark', 'brown_light'), ('brown_light', 'brown_dark')):
                    main.set_theme(current)
                    main.toggle_theme()
                    self.assertEqual(load_settings()['theme'], opposite)
                    self.assertTrue(main.theme_actions[opposite].isChecked())
                    self.assertEqual(main.theme_btn.icon_name, 'moon' if opposite == 'brown_light' else 'sun')
                main.set_theme('violet_dark')
                other = MediaCategorizer()
                self.assertEqual(self.app.property('theme'), 'violet_dark')
                self.assertTrue(other.theme_actions['violet_dark'].isChecked())
                other.close()
            finally:
                main.close()

    def test_category_theme_color_changes_but_custom_color_remains(self):
        auto = CategoryButton({'name':'Auto'}, 'Action')
        custom = CategoryButton({'name':'Custom','color':'#ff0000'}, 'Action')
        for theme in THEME_NAMES:
            apply_theme(theme)
            self.assertIn(COLORS[theme]['accent'], auto.styleSheet())
            self.assertIn('#ff0000', custom.styleSheet())
            self.assertTrue(auto.icon().isNull())
            self.assertTrue(custom.icon().isNull())
            self.assertEqual(auto.text(), 'Auto')
            self.assertNotIn('Action', auto.text())
            self.assertIn('font-size: 18px', auto.styleSheet())
        self.assertEqual(normalize_categories([{'name':'Auto','color':'auto'}])[0]['color'], 'auto')
        auto.deleteLater()
        custom.deleteLater()

    def test_editors_and_update_prompt_render_in_every_theme(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'APPDATA':directory}):
            path = Path(directory)/'photo.png'
            image = QImage(80,60,QImage.Format_RGB32)
            image.fill(QColor('gray'))
            image.save(str(path))
            main = MediaCategorizer()
            photo = PhotoEditor(path, main)
            timeline = RangeTimeline(10)
            timeline.resize(400,152)
            timeline.waveform = QImage(100,20,QImage.Format_ARGB32)
            timeline.waveform.fill(QColor(255,255,255,80))
            prompt = UpdatePrompt(main, {'version':'99.0.0','notes':'New version'})
            toggle = ToggleSwitch('Switch')
            toggle.setChecked(True)
            try:
                for theme in THEME_NAMES:
                    apply_theme(theme)
                    for widget in (photo,timeline,prompt,toggle):
                        self.assertFalse(widget.grab().isNull(), theme)
            finally:
                photo.reject()
                prompt.reject()
                timeline.close()
                toggle.close()
                main.close()

    def test_unknown_saved_theme_falls_back_to_blue(self):
        apply_theme('missing')
        self.assertEqual(self.app.property('theme'), 'blue_dark')
