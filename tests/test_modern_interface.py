import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtCore import Qt,QEvent,QTimer,QPoint,QPointF
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QGraphicsBlurEffect
from media_categorizer.ui import COLORS,THEME_NAMES,apply_theme
from media_categorizer.sounder_themes import tokens,ACCENTS
from media_categorizer.modern_controls import AppSettingsDialog
from test_gui import TestWindow

class ModernInterfaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'APPDATA':self.temp.name});self.env.start()
        self.window=TestWindow();self.window.showNormal();self.app.processEvents();self.window.resize(1400,900);self.app.processEvents()
    def tearDown(self):
        self.window.close();self.window.thread_pool.waitForDone();self.window.deleteLater()
        self.app.sendPostedEvents(None,QEvent.DeferredDelete);self.env.stop();self.temp.cleanup()
    def test_all_playerium_accents_have_light_and_dark_modes(self):
        self.assertEqual(len(ACCENTS),10)
        self.assertEqual(len(THEME_NAMES),20)
        for accent in ACCENTS:
            for mode in ('light','dark'):
                colors=COLORS[accent+'_'+mode]
                for key,value in tokens(accent,mode=='dark').items():self.assertEqual(colors[key],value)
    def test_volume_below_transport_matches_zoom_and_resets_for_next_session(self):
        w=self.window
        w.video_controls_widget.show();self.app.processEvents()
        self.assertGreater(w.volume_control.y(),w.speed_combo.geometry().bottom())
        self.assertFalse(w.frame_back_btn.isVisible());self.assertFalse(w.frame_next_btn.isVisible())
        self.assertEqual(w.minus5_btn.text(),'');self.assertEqual(w.plus5_btn.text(),'')
        self.assertFalse(hasattr(w,'sound_btn'))
        self.assertEqual(w.volume_slider.orientation(),Qt.Horizontal)
        self.assertEqual(w.volume_slider.width(), w.zoom_slider.width())
        self.assertEqual(w.volume_slider.value(),100)
        self.assertEqual(w.volume_slider.maximum(),200)
        w.volume_slider.setValue(150)
        w.volume_control.button.click()
        self.assertEqual(w.volume_slider.value(),0)
        w.volume_control.button.click()
        self.assertEqual(w.volume_slider.value(),150)
        w.volume_label.click()
        self.assertEqual(w.volume_slider.value(),100)
        w.volume_slider.setValue(37)
        for slot in w.video_slots:self.assertAlmostEqual(slot['audio'].volume(),.37,places=2)
        self.assertEqual(w.volume_label.text(),'37%')
        w._persist_settings();self.assertFalse(w.settings['muted'])
        self.assertNotIn('video_volume',w.settings)
        other=TestWindow()
        try:
            self.assertEqual(other.volume_slider.value(),100)
        finally:
            other.close()
            other.deleteLater()

    def test_volume_wheel_handles_partial_steps_clamps_and_updates_audio_without_zooming(self):
        w=self.window;w.video_controls_widget.show();self.app.processEvents()
        button=w.volume_control.button
        def wheel(angle=0,pixels=0):
            local=QPointF(button.rect().center())
            event=QWheelEvent(local,QPointF(button.mapToGlobal(button.rect().center())),
                QPoint(0,pixels),QPoint(0,angle),Qt.NoButton,Qt.NoModifier,Qt.NoScrollPhase,False)
            self.app.sendEvent(button,event)
        zoom=w.image_label.view.percent
        w.volume_slider.setValue(37)
        wheel(60);self.assertEqual(w.volume_slider.value(),37)
        wheel(60);self.assertEqual(w.volume_slider.value(),42)
        wheel(-240);self.assertEqual(w.volume_slider.value(),32)
        wheel(pixels=40);self.assertEqual(w.volume_slider.value(),37)
        w.volume_slider.setValue(1);wheel(-120)
        self.assertEqual(w.volume_slider.value(),0)
        self.assertEqual(button.icon_name,'volume-x')
        w.volume_slider.setValue(199);wheel(120)
        self.assertEqual(w.volume_slider.value(),200)
        self.assertEqual(w.volume_label.text(),'200%')
        for slot in w.video_slots:self.assertAlmostEqual(slot['audio'].volume(),1.,places=2)
        self.assertEqual(w.image_label.view.percent,zoom)
        self.assertTrue(w.volume_slider.isVisible())
    def test_sidebar_resizes_reflows_and_persists_without_changing_categories(self):
        w=self.window
        original=[dict(c) for c in w.categories]
        w.set_category_position('left')
        w.set_category_columns(3)
        self.app.processEvents()
        self.assertEqual(w.category_panel.height(), w.left_column.contentsRect().height()-6)
        self.assertEqual(w.category_layout.getItemPosition(2)[1],2)
        self.assertIs(w.category_panel.parentWidget(),w.left_column)
        self.assertTrue(w.left_column.isVisible())
        self.assertEqual(w.category_layout.getItemPosition(1)[1],1)
        self.assertEqual(w.categories,original)
        w.set_category_position('bottom');w.set_category_height(260);self.app.processEvents()
        self.assertFalse(w.left_column.isVisible())
        self.assertIs(w.category_panel.parentWidget(),w.bottom_splitter)
        self.assertGreater(w.category_layout.getItemPosition(1)[1],0)
        w.set_category_position('left');w.save_category_geometry()
        other=TestWindow()
        try:
            self.assertEqual(other.settings['category_position'],'left')
            self.assertEqual(other.category_columns(),3)
            self.assertEqual(other.categories,original)
        finally:other.close();other.deleteLater()
    def test_settings_use_dialog_blur_and_themes_only_inside_settings(self):
        w=self.window
        self.assertIsNone(w.menu_btn.menu());self.assertFalse(w.theme_btn.isVisible())
        def inspect(dialog):
            self.assertIsInstance(w.settings_backdrop.graphicsEffect(),QGraphicsBlurEffect)
            self.assertTrue(w.settings_backdrop.isVisible())
            self.assertEqual(len(dialog.theme_picker.cards),10)
            self.assertEqual(dialog.windowModality(),Qt.WindowModal)
            self.assertFalse(dialog.windowFlags() & Qt.WindowStaysOnTopHint)
            dialog.dark_switch.setChecked(False)
            dialog.theme_picker.cards['red'].click()
            self.assertEqual(w.settings['theme'],'red_light')
            return 0
        with patch.object(AppSettingsDialog,'exec',inspect):w.show_settings()
        self.assertIsNone(w.settings_backdrop)
        self.assertEqual(w.video_host.viewport().palette().window().color().name(),COLORS['red_light']['bg'])
    def test_theme_cards_and_dark_switch_preserve_accent_and_saved_mode(self):
        w=self.window;dialog=AppSettingsDialog(w)
        try:
            for accent in ACCENTS:
                dialog.theme_picker.cards[accent].click()
                for dark in (False,True):
                    dialog.dark_switch.setChecked(dark)
                    expected=accent+('_dark' if dark else '_light')
                    self.assertEqual(w.settings['theme'],expected)
                    self.assertEqual(dialog.theme_picker.current_accent(),accent)
                    self.assertTrue(dialog.theme_picker.cards[accent].isChecked())
                    self.assertEqual(sum(card.isChecked() for card in dialog.theme_picker.cards.values()),1)
                    self.assertTrue(all(card.dark==dark for card in dialog.theme_picker.cards.values()))
            from media_categorizer.settings import load_settings
            self.assertEqual(load_settings()['theme'],w.settings['theme'])
        finally:dialog.close();dialog.deleteLater()

    def test_category_button_width_and_height_resize_and_persist_in_both_positions(self):
        w=self.window;dialog=AppSettingsDialog(w)
        original=[dict(c) for c in w.categories]
        try:
            for position in ('bottom','left'):
                w.set_category_position(position)
                for width,height in ((120,48),(300,100),(600,180)):
                    dialog.category_width_spin.setValue(width)
                    dialog.category_height_spin.setValue(height)
                    QTest.qWait(40)  # Let the vertical scrollbar and wrapping settle.
                    for button in w.category_buttons.values():
                        self.assertEqual(button.height(),round(height*.9))
                        available=w.scroll.viewport().width()
                        expected=(available-w.category_layout.spacing())//2 if position=='left' else min(round(width*.9),available)
                        self.assertEqual(button.width(),expected)
                    self.assertEqual(w.scroll.horizontalScrollBar().maximum(),0)
                self.assertEqual(w.categories,original)
            other=TestWindow()
            try:
                self.assertEqual(other.settings['category_button_width'],600)
                self.assertEqual(other.settings['category_button_height'],180)
                self.assertEqual(other.categories,original)
            finally:other.close();other.deleteLater()
        finally:dialog.close();dialog.deleteLater()

    def test_controls_and_settings_render_in_all_themes(self):
        w=self.window;dialog=AppSettingsDialog(w)
        try:
            for theme in THEME_NAMES:
                apply_theme(theme)
                for widget in (dialog,w.volume_control):self.assertFalse(widget.grab().isNull(),theme)
        finally:dialog.close();dialog.deleteLater()

if __name__=='__main__':unittest.main()
