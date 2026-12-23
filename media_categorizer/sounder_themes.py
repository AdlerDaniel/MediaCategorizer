"""Semantic theme tokens shared by QSS, native painters and SVG icons."""
from functools import lru_cache
import json
from pathlib import Path
from PySide6.QtGui import QColor,QPalette

ACCENTS={'neutral':('Обычная','#ababab'),'violet':('Фиолетовая','#8873df'),'brown':('Коричневая','#aa7953'),
    'red':('Красная','#df3d32'),'blue':('Синяя','#3985dc'),'green':('Зелёная','#279568'),
    'yellow':('Жёлтая','#d5a724'),'sky':('Голубая','#4da9c3'),
    'orange':('Оранжевая','#e07937'),'rose':('Розовая','#d464a0')}
_accent='violet'
_dark=True
_RADIX=json.loads((Path(__file__).parent/'assets/themes/radix-colors.json').read_text(encoding='utf-8'))['scales']
_SCALE_NAMES={'violet':'violet','brown':'brown','red':'tomato','blue':'blue','green':'jade','yellow':'amber'}

def luminance(value):
    c=QColor(value)
    def f(v):return v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4
    return .2126*f(c.redF())+.7152*f(c.greenF())+.0722*f(c.blueF())

def contrast(a,b):
    a,b=sorted((luminance(a),luminance(b)))
    return (b+.05)/(a+.05)

def blend(a,b,amount):
    a,b=QColor(a),QColor(b)
    return QColor.fromRgbF(*(x+(y-x)*amount for x,y in zip(a.getRgbF()[:3],b.getRgbF()[:3]))).name()

# Exact extra Playerium palettes, shared by its installed 1.7.64 and GitHub main.
# https://github.com/AdlerDaniel/Playerium/blob/main/js/playerium-palettes.js
_EXTRA_PALETTES = {
    "neutral_dark": {
        "bg": "#161616",
        "panel": "#1e1e1e",
        "surface": "#292929",
        "hover": "#353535",
        "selection": "#414141",
        "line": "#4b4b4b",
        "border": "#5b5b5b",
        "track": "#737373",
        "text": "#f4f4f4",
        "muted": "#b8b8b8",
        "disabled": "#939393",
        "accent": "#dedede",
        "accent_base": "#ababab",
        "on_accent": "#161616",
        "accent_hover": "#ededed",
        "thumb": "#f4f4f4",
        "wave": "#737373",
        "tooltip": "#292929",
        "icon": "#b8b8b8",
        "wave_bg": "#1e1e1e",
        "cursor": "#f4f4f4"
    },
    "neutral_light": {
        "bg": "#f4f4f4",
        "panel": "#fafafa",
        "surface": "#ebebeb",
        "hover": "#e2e2e2",
        "selection": "#d8d8d8",
        "line": "#c9c9c9",
        "border": "#b8b8b8",
        "track": "#858585",
        "text": "#161616",
        "muted": "#4d4d4d",
        "disabled": "#686868",
        "accent": "#303030",
        "accent_base": "#ababab",
        "on_accent": "#f4f4f4",
        "accent_hover": "#202020",
        "thumb": "#f4f4f4",
        "wave": "#858585",
        "tooltip": "#ebebeb",
        "icon": "#4d4d4d",
        "wave_bg": "#fafafa",
        "cursor": "#161616"
    },
    "sky_dark": {
        "bg": "#10191e",
        "panel": "#132129",
        "surface": "#173240",
        "hover": "#1a3e50",
        "selection": "#234b5e",
        "line": "#2b5c70",
        "border": "#397189",
        "track": "#4c899f",
        "text": "#def6ff",
        "muted": "#a3d7eb",
        "disabled": "#7ba5b5",
        "accent": "#99dae9",
        "accent_base": "#4da9c3",
        "on_accent": "#10232a",
        "accent_hover": "#ade4f0",
        "thumb": "#f4f4f4",
        "wave": "#4c899f",
        "tooltip": "#173240",
        "icon": "#a3d7eb",
        "wave_bg": "#132129",
        "cursor": "#def6ff"
    },
    "sky_light": {
        "bg": "#f9fdfe",
        "panel": "#f0faff",
        "surface": "#e0f3fa",
        "hover": "#ccecf7",
        "selection": "#bae3f1",
        "line": "#a6d7e9",
        "border": "#8ac8dd",
        "track": "#56a6be",
        "text": "#133746",
        "muted": "#286177",
        "disabled": "#587d8a",
        "accent": "#21677b",
        "accent_base": "#4da9c3",
        "on_accent": "#f5fcff",
        "accent_hover": "#19576a",
        "thumb": "#f4f4f4",
        "wave": "#56a6be",
        "tooltip": "#e0f3fa",
        "icon": "#286177",
        "wave_bg": "#f0faff",
        "cursor": "#133746"
    },
    "orange_dark": {
        "bg": "#1b130e",
        "panel": "#231810",
        "surface": "#392414",
        "hover": "#4b2c15",
        "selection": "#59361a",
        "line": "#70441f",
        "border": "#8c5728",
        "track": "#ad6c34",
        "text": "#ffe6ce",
        "muted": "#f8b47e",
        "disabled": "#bc8159",
        "accent": "#ed9e60",
        "accent_base": "#e07937",
        "on_accent": "#1b130e",
        "accent_hover": "#f4af7b",
        "thumb": "#f4f4f4",
        "wave": "#ad6c34",
        "tooltip": "#392414",
        "icon": "#f8b47e",
        "wave_bg": "#231810",
        "cursor": "#ffe6ce"
    },
    "orange_light": {
        "bg": "#fffcfa",
        "panel": "#fff7ef",
        "surface": "#ffecd9",
        "hover": "#ffe1c5",
        "selection": "#fbd2aa",
        "line": "#f0bf95",
        "border": "#e5a773",
        "track": "#cf8b52",
        "text": "#522d18",
        "muted": "#863f1a",
        "disabled": "#ad7655",
        "accent": "#a64a17",
        "accent_base": "#e07937",
        "on_accent": "#fffaf5",
        "accent_hover": "#8f3d12",
        "thumb": "#f4f4f4",
        "wave": "#cf8b52",
        "tooltip": "#ffecd9",
        "icon": "#863f1a",
        "wave_bg": "#fff7ef",
        "cursor": "#522d18"
    },
    "rose_dark": {
        "bg": "#1c1219",
        "panel": "#241620",
        "surface": "#382032",
        "hover": "#48253e",
        "selection": "#572b4a",
        "line": "#6a365c",
        "border": "#854572",
        "track": "#a4588d",
        "text": "#ffe2f0",
        "muted": "#f6aacd",
        "disabled": "#ba779d",
        "accent": "#eca0c8",
        "accent_base": "#d464a0",
        "on_accent": "#1c1219",
        "accent_hover": "#f3b2d5",
        "thumb": "#f4f4f4",
        "wave": "#a4588d",
        "tooltip": "#382032",
        "icon": "#f6aacd",
        "wave_bg": "#241620",
        "cursor": "#ffe2f0"
    },
    "rose_light": {
        "bg": "#fffbfd",
        "panel": "#fff5fa",
        "surface": "#fae8f2",
        "hover": "#f6dcec",
        "selection": "#f1cce2",
        "line": "#e9b7d6",
        "border": "#dfa2c6",
        "track": "#c77da7",
        "text": "#502639",
        "muted": "#81345b",
        "disabled": "#aa6c8d",
        "accent": "#9d3c6d",
        "accent_base": "#d464a0",
        "on_accent": "#fff9fc",
        "accent_hover": "#87315c",
        "thumb": "#f4f4f4",
        "wave": "#c77da7",
        "tooltip": "#fae8f2",
        "icon": "#81345b",
        "wave_bg": "#fff5fa",
        "cursor": "#502639"
    }
}

@lru_cache(maxsize=20)
def tokens(accent='violet',dark=True):
    if accent not in ACCENTS:accent='violet'
    extra = _EXTRA_PALETTES.get(accent + ('_dark' if dark else '_light'))
    if extra is not None:
        return extra.copy()
    base=ACCENTS.get(accent,ACCENTS['violet'])[1]
    # Official Radix use cases: 1-2 backgrounds, 3-5 controls, 6-8 borders,
    # 11-12 text. The entire surface family follows the selected hue.
    scale=_RADIX[_SCALE_NAMES[accent]]['dark' if dark else 'light']
    p=dict(bg=scale[0],panel=scale[1],surface=scale[2],hover=scale[3],selection=scale[4],
        line=scale[5],border=scale[6],track=scale[7],text=scale[11],muted=scale[10],
        disabled=blend(scale[10],scale[2],.3),thumb='#ffffff',wave=scale[7],tooltip=scale[2])
    # Warm red needs less whitening than the other accents to avoid pink.
    accent_color=blend(base,'#ffffff',.23 if accent=='red' else .42) if dark else base
    if not dark:
        while contrast(accent_color,'#ffffff')<4.5:accent_color=blend(accent_color,'#000000',.04)
    p.update(accent=accent_color,accent_base=base,on_accent=scale[0] if dark else '#ffffff',
        accent_hover=blend(accent_color,'#ffffff' if dark else '#000000',.12),
        icon=p['muted'],wave_bg=p['panel'],cursor=p['text'])
    return p


# Sounder and Playerium palette IDs: ten accents in light and dark mode.
THEME_NAMES = {f'{accent}_{mode}': label + (' · тёмная' if mode == 'dark' else ' · светлая')
               for accent, (label, _) in ACCENTS.items() for mode in ('dark', 'light')}
LEGACY = {'dark':'blue_dark', 'light':'blue_light', 'green':'green_dark',
          'brown':'brown_dark', 'yellow':'yellow_dark', 'purple':'violet_dark',
          'cream_dark':'brown_dark', 'cream_light':'brown_light'}
def normalize_theme(theme):
    theme = LEGACY.get(theme, theme)
    if isinstance(theme, str):
        theme = theme.replace('-', '_')
    return theme if theme in THEME_NAMES else 'blue_dark'
class ThemeColors(dict):
    def __getitem__(self, key):
        return super().__getitem__(normalize_theme(key))
    def get(self, key, default=None):
        return self[key]
COLORS = ThemeColors()
for identifier in THEME_NAMES:
    accent, mode = identifier.rsplit('_', 1)
    p = tokens(accent, mode == 'dark').copy()
    p.update(selected=p['selection'], canvas=p['bg'])
    COLORS[identifier] = p
