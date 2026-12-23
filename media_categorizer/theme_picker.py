"""Native preview-card selector using the app's actual palette tokens."""
from PySide6.QtCore import Qt,Signal,QSize,QRectF
from PySide6.QtGui import QColor,QPainter,QPen,QPainterPath
from PySide6.QtWidgets import QWidget,QAbstractButton,QButtonGroup,QGridLayout,QSizePolicy,QLayout,QApplication
from .sounder_themes import ACCENTS,tokens,normalize_theme
from .ui import COLORS

def palette():
    return COLORS[QApplication.instance().property('theme') or 'blue_dark']

class ThemeCard(QAbstractButton):
    def __init__(self,accent,dark,parent=None):
        super().__init__(parent);self.accent=accent;self.dark=dark;self.keyboard_focus=False
        self.setText(ACCENTS[accent][0]);self.setAccessibleName(self.text()+' тема')
        self.setToolTip(self.text());self.setCheckable(True);self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus);self.setMinimumSize(112,108);self.setMaximumWidth(176)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
    def sizeHint(self):return QSize(132,108)
    def focusInEvent(self,event):
        self.keyboard_focus=event.reason() in (Qt.FocusReason.TabFocusReason,Qt.FocusReason.BacktabFocusReason)
        super().focusInEvent(event);self.update()
    def mousePressEvent(self,event):
        self.keyboard_focus=False;super().mousePressEvent(event)
    def keyPressEvent(self,event):
        self.keyboard_focus=True;super().keyPressEvent(event)
    def enterEvent(self,event):super().enterEvent(event);self.update()
    def leaveEvent(self,event):super().leaveEvent(event);self.update()
    def paintEvent(self,event):
        own=tokens(self.accent,self.dark);current=palette();p=QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        border=own['accent'] if self.isChecked() or self.underMouse() else current['border']
        p.setPen(QPen(QColor(border),2 if self.isChecked() else 1));p.setBrush(QColor(current['panel']))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1,1,-1,-1),10,10)
        preview=QRectF(9,9,self.width()-18,62)
        clip=QPainterPath();clip.addRoundedRect(preview,5,5);p.save();p.setClipPath(clip)
        p.fillRect(preview,QColor(own['bg']))
        p.fillRect(QRectF(9,9,preview.width(),8),QColor(own['surface']))
        side=preview.width()*.25;p.fillRect(QRectF(9,17,side,54),QColor(own['panel']))
        p.fillRect(QRectF(13,25,side-8,6),QColor(own['selection']))
        x=14+side;width=preview.width()-side-10
        p.fillRect(QRectF(x,23,width,7),QColor(own['surface']))
        for y in (35,46,57):
            p.fillRect(QRectF(x,y,width,7),QColor(own['panel'] if y!=46 else own['surface']))
            p.fillRect(QRectF(x+4,y+2,3,3),QColor(own['accent']))
            p.fillRect(QRectF(x+12,y+3,max(5,width*.4),1),QColor(own['muted']))
        p.restore();p.setPen(QColor(current['text']))
        font=p.font();font.setPixelSize(12);p.setFont(font)
        p.drawText(QRectF(9,78,self.width()-30,21),Qt.AlignmentFlag.AlignVCenter|Qt.AlignmentFlag.AlignLeft,self.text())
        if self.isChecked():
            x=self.width()-19;y=87;p.setPen(QPen(QColor(own['accent']),2,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap,Qt.PenJoinStyle.RoundJoin))
            p.drawLine(x-4,y,x-1,y+3);p.drawLine(x-1,y+3,x+5,y-4)
        if self.hasFocus() and self.keyboard_focus:
            p.setBrush(Qt.BrushStyle.NoBrush);p.setPen(QPen(QColor(current['accent']),1))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(4,4,-4,-4),7,7)

class ThemePicker(QWidget):
    accentChanged=Signal(str)
    def __init__(self,accent='violet',dark=True,parent=None):
        super().__init__(parent);self._accent=accent;self._columns=0
        self.setAccessibleName('Превью цветовых тем')
        self.grid=QGridLayout(self);self.grid.setContentsMargins(0,0,0,0);self.grid.setSpacing(10)
        self.grid.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.group=QButtonGroup(self);self.cards={}
        for key in ACCENTS:
            card=ThemeCard(key,dark,self);self.cards[key]=card;self.group.addButton(card)
            card.clicked.connect(lambda checked=False,key=key:self.select(key))
        self.select(accent,emit=False);self._layout_cards(3)
    def refresh_theme(self):
        accent,mode=normalize_theme(QApplication.instance().property('theme')).rsplit('_',1)
        self.select(accent,emit=False)
        self.set_dark(mode=='dark')
        self.update()
    def minimumSizeHint(self):return QSize(356,self.minimumHeight())
    def current_accent(self):return self._accent
    def select(self,accent,emit=True):
        if accent not in self.cards:accent='violet'
        self._accent=accent;self.cards[accent].setChecked(True)
        if emit:self.accentChanged.emit(accent)
    def set_dark(self,dark):
        for card in self.cards.values():card.dark=dark;card.update()
    def _layout_cards(self,columns):
        if columns==self._columns:return
        while self.grid.count():self.grid.takeAt(0)
        self._columns=columns
        for i,card in enumerate(self.cards.values()):self.grid.addWidget(card,i//columns,i%columns)
        for column in range(6):self.grid.setColumnStretch(column,1 if column<columns else 0)
        rows=(len(self.cards)+columns-1)//columns
        self.setFixedHeight(rows*108+max(0,rows-1)*self.grid.spacing())
        self.updateGeometry()
    def resizeEvent(self,event):
        super().resizeEvent(event);self._layout_cards(5 if self.width()>=600 else 3)


def verify_playerium_themes(app, window_class, storage, report):
    """Explicit isolated QA entry point for source and installed theme patches."""
    import json
    import os
    from pathlib import Path
    from PySide6.QtGui import QPalette
    from .modern_controls import AppSettingsDialog
    from .settings import save_settings, load_settings, app_config_dir
    reference=json.loads(Path(os.environ['MEDIACATEGORIZER_THEME_REFERENCE']).read_text(encoding='utf-8'))
    assert app_config_dir().resolve().is_relative_to(storage.home)
    save_settings(dict(window_maximized=False,ui_size='normal'))
    window=window_class()
    window.showNormal()
    window.resize(1400,900)
    app.processEvents()
    dialog=AppSettingsDialog(window)
    dialog.show()
    app.processEvents()
    screenshots=Path(report).with_suffix('')
    screenshots.mkdir(parents=True,exist_ok=True)
    count=0
    try:
        assert len(dialog.theme_picker.cards)==10
        for item in reference:
            accent,mode=item['accent'],item['scheme']
            identifier=accent+'_'+mode
            dialog.theme_picker.cards[accent].click()
            dialog.dark_switch.setChecked(mode=='dark')
            app.processEvents()
            actual=tokens(accent,mode=='dark')
            assert actual==item['tokens'],identifier
            assert app.property('theme')==identifier
            assert app.palette().color(QPalette.Window).name()==actual['bg']
            assert app.palette().color(QPalette.Link).name()==actual['accent']
            assert window.settings['theme']==identifier
            assert load_settings()['theme']==identifier
            assert all(card.dark==(mode=='dark') for card in dialog.theme_picker.cards.values())
            assert sum(card.isChecked() for card in dialog.theme_picker.cards.values())==1
            assert window.theme_actions[identifier].isChecked()
            rects=[card.geometry() for card in dialog.theme_picker.cards.values()]
            for index,rect in enumerate(rects):
                assert dialog.theme_picker.rect().contains(rect),(identifier,index,rect)
                assert all(not rect.intersects(other) for other in rects[index+1:])
            count+=len(actual)
            if accent in ('neutral','sky','orange','rose'):
                assert dialog.grab().save(str(screenshots/(identifier+'.png')))
        window.set_theme('sky_light')
        restored=window_class()
        try:
            assert restored.settings['theme']=='sky_light'
            assert restored.theme_actions['sky_light'].isChecked()
        finally:
            restored.close();restored.deleteLater()
        Path(report).write_text(json.dumps(dict(ok=True,themes=len(reference),accents=list(ACCENTS),
            exact_token_matches=count,settings_roundtrip=True,all_cards_fit=True,
            home=str(storage.home),screenshots=str(screenshots)),indent=2),encoding='utf-8')
    finally:
        dialog.close();dialog.deleteLater()
        window.close()
        for name in ('loading_pool','audio_pool','thread_pool'):
            pool=getattr(window,name,None)
            if pool is not None:pool.waitForDone()
        app.processEvents()
    return 0
