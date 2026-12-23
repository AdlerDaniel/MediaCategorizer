# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all
from PyInstaller.utils.hooks import copy_metadata

datas = [('media_categorizer/assets/icons.json', 'media_categorizer/assets'), ('media_categorizer/assets/app.ico', 'media_categorizer/assets'), ('media_categorizer/assets/LUCIDE-LICENSE', 'media_categorizer/assets'), ('media_categorizer/assets/themes', 'media_categorizer/assets/themes')]
import sys
sys.path.insert(0, str(SPECPATH) + '/tools')
from prepare_mpv import prepare
datas += [(str(prepare()), '.'), ('media_categorizer/assets/mpv', 'media_categorizer/assets/mpv'),
          ('licenses/mpv*', 'licenses')]
binaries = []
hiddenimports = []
datas += copy_metadata('pillow-heif')
tmp_ret = collect_all('pillow_heif')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['media_categorizer_v4_5.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Sorter',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version='installer/version.txt',
    icon=['media_categorizer/assets/app.ico'],
    contents_directory='runtime',
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Sorter',
)
