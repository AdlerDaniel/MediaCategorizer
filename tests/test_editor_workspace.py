"""Regression checks for the embedded editors and compact workspace."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer, QRect
from PySide6.QtGui import QImage, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QSlider, QGraphicsBlurEffect
from media_categorizer.photo_editor import PhotoEditor
from media_categorizer.settings import save_settings
from media_categorizer.video_export import ExportOptions
from media_categorizer.modern_controls import AppSettingsDialog
from test_gui import TestWindow


class WorkspaceChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {'APPDATA':str(self.root)})
        self.env.start()
        self.path = self.root/'portrait.png'
        image = QImage(540,960,QImage.Format_RGB32)
        image.fill(Qt.red)
        self.assertTrue(image.save(str(self.path)))
        save_settings(dict(category_position='left',category_columns=3,window_maximized=False,
                           multi_tag_mode=True,ui_size='large',icon_labels=False))
        self.w = TestWindow()
        self.w.resize(840,550)
        self.w.showNormal()
        self.w.load_folder(self.root)
        QTest.qWait(30)

    def tearDown(self):
        self.w.close()
        self.w.thread_pool.waitForDone()
        self.w.deleteLater()
        self.app.sendPostedEvents(None,QEvent.DeferredDelete)
        self.env.stop()
        self.temp.cleanup()

    def test_inline_editor_captures_shortcuts_and_resizes(self):
        w = self.w
        original = self.path.read_bytes()
        checks = []
        def check():
            editor = w.active_editor
            try:
                checks.extend([not editor.isWindow(),not w.workspace.isEnabled(),
                    isinstance(editor.parentWidget().blur.graphicsEffect(),QGraphicsBlurEffect),
                    editor.canvas.selection==editor.canvas.image.rect(),not editor.save_btn.isEnabled(),
                    isinstance(editor.brush,QSlider)])
                QTest.keyClick(editor,Qt.Key_Delete)
                QTest.keyClick(editor,Qt.Key_1)
                checks.append(self.path.exists())
                before=editor.size()
                w.resize(1220,820)
                self.app.processEvents()
                checks.extend([editor.width()>before.width(),editor.height()>before.height(),
                    editor.parentWidget().rect().contains(editor.geometry())])
                editor.eraser_toggle.click()
                editor.brush.setValue(45)
                checks.extend([editor.canvas.erasing,editor.canvas.brush_size==45])
                editor.preview_host.full_button.click()
                checks.append(editor.tools.isHidden())
                editor.preview_host.full_button.click()
                checks.append(editor.tools.isVisible())
            finally:
                editor.reject()
        QTimer.singleShot(30,check)
        w.edit_current_media()
        self.assertEqual(checks,[True]*14)
        self.assertTrue(w.workspace.isEnabled())
        self.assertIsNone(w.active_editor)
        self.assertEqual(self.path.read_bytes(),original)

    def test_long_path_keeps_filename_and_editor_resets_zoom(self):
        label = self.w.filename_label
        long_path = 'C:/' + 'Длинное имя папки/'*8 + 'Фото 531.jpg'
        label.setText(long_path)
        self.assertTrue(label.visible_text().endswith('Фото 531.jpg'))
        self.assertEqual(label.toolTip(), long_path)
        editor = PhotoEditor(self.path)
        editor.canvas.set_zoom(2)
        self.assertEqual(editor.zoom_label.text(), '200%')
        editor.zoom_label.click()
        self.assertEqual(editor.canvas.zoom, 1)
        editor.reject()
        editor.deleteLater()

    def test_first_edge_drag_and_aspect_presets(self):
        editor=PhotoEditor(self.path)
        editor.show()
        self.app.processEvents()
        canvas=editor.canvas
        rect=canvas.image_rect()
        QTest.mouseClick(canvas,Qt.LeftButton,pos=rect.center().toPoint()+QPoint(5,7))
        self.assertEqual(canvas.selection,canvas.image.rect())
        self.assertFalse(editor.save_btn.isEnabled())
        start=QPoint(round(rect.left()),round(rect.center().y()))
        QTest.mousePress(canvas,Qt.LeftButton,pos=start)
        QTest.mouseRelease(canvas,Qt.LeftButton,pos=start+QPoint(24,0))
        self.assertGreater(canvas.selection.x(),0)
        self.assertEqual(canvas.selection.right(),canvas.image.rect().right())
        self.assertEqual(canvas.selection.height(),960)
        editor.undo()
        self.assertFalse(editor.save_btn.isEnabled())
        for label in ('2:3','3:2','4:3','4:5','3:4'):
            editor.aspect.setCurrentText(label)
            x,y=map(int,label.split(':'))
            r=canvas.selection
            self.assertAlmostEqual(r.width()/r.height(),x/y,delta=.005)
            options=ExportOptions(crop_ratio=label)
            options.validate()
            width,height,_,_=options.crop_geometry(dict(width=540,height=960))
            self.assertAlmostEqual(width/height,x/y,delta=.01)
        canvas.clear_selection()
        editor.reject()
        editor.deleteLater()

    def test_left_columns_wheel_and_portrait_fit(self):
        w=self.w
        for width,height in [(1260,810),(840,550)]:
            w.resize(width,height)
            self.app.processEvents()
            self.assertEqual(w.width(),width)
        self.assertEqual(w.media_stack.height(),w.centralWidget().height())
        self.assertGreaterEqual(w.media_stack.width(),w.media_stack.height()*9/16)
        self.assertEqual(w.command_scroll.verticalScrollBar().maximum(),0)
        self.assertEqual(w.scroll.horizontalScrollBar().maximum(),0)
        self.assertFalse(w.settings['multi_tag_mode'])
        self.assertFalse(w.category_tabs.bar.usesScrollButtons())
        d=AppSettingsDialog(w)
        d.show()
        self.app.processEvents()
        self.assertTrue(d.column_combo.isVisible())
        self.assertFalse(d.height_spin.isVisible())
        d.column_combo.setCurrentIndex(0)
        self.assertEqual(w.category_columns(),2)
        d.close()
        for i in range(6):
            w.category_sets.create('Категории '+str(i),[dict(name=str(i))])
        w._show_category_set(rebuild_tabs=True)
        bar=w.category_tabs.bar
        index=bar.currentIndex()
        event=QWheelEvent(QPointF(10,10),QPointF(10,10),QPoint(),QPoint(0,120),
                          Qt.NoButton,Qt.NoModifier,Qt.NoScrollPhase,False)
        self.app.sendEvent(bar,event)
        self.assertEqual(bar.currentIndex(),index-1)
        self.assertEqual(bar.tabData(index-1),w.category_sets.active_id)
        self.assertTrue(bar.visibleRegion().contains(bar.tabRect(index-1).center()))
