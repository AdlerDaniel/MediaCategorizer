"""Build the native workspace and stage an in-place upgrade with the existing Qt runtime."""
import argparse
import ctypes
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from patch_installed import ROOT, patch, sha
from prepare_mpv import prepare

NATIVE = ('MediaCategorizer.exe', 'Kadr.exe', 'content_engine.dll')
MODULES = ('media_categorizer.audio_check', 'media_categorizer.preview_cache', 'media_categorizer.playback_check', 'media_categorizer.timeline', 'media_categorizer.audio_widgets', 'media_categorizer.settings', 'media_categorizer.category_widgets', 'media_categorizer.ui', 'media_categorizer.modern_controls', 'media_categorizer.video_editor',
           'media_categorizer.video_crop', 'media_categorizer.constants', 'media_categorizer.photo_editor', 'media_categorizer.folder_loading', 'media_categorizer.file_operations',
           'media_categorizer.storage','media_categorizer.updates','media_categorizer.video_export','media_categorizer.video_audio',
           'media_categorizer.viewer', 'media_categorizer.video_preview', 'media_categorizer.playback',
           'media_categorizer.duplicate_cleanup', 'media_categorizer.explorer', 'media_categorizer.category_tabs',
           'media_categorizer.editor_widgets', 'media_categorizer.update_launch', 'media_categorizer.photo_check')
INCLUDE = ('media_categorizer.mpv_player', 'media_categorizer.mpv_check', 'media_categorizer.volume_boost', 'media_categorizer.mov_tracks', 'media_categorizer.preview_720', 'media_categorizer.eraser', 'media_categorizer.workspace', 'media_categorizer.native_engine',
           'gifer', 'gifer.app', 'gifer.converter')


def build_native():
    sys.path.insert(0, str(ROOT))
    from media_categorizer.sounder_themes import COLORS, THEME_NAMES

    roles = ('bg', 'panel', 'surface', 'hover', 'selection', 'border', 'track',
             'text', 'muted', 'accent', 'on_accent')
    values = ''.join('\t'.join([identifier, label.split(' · ')[0], *(COLORS[identifier][role] for role in roles)]) + '\n'
                     for identifier, label in THEME_NAMES.items())
    table = ROOT / 'native/workspace-palettes.tsv'
    if not table.exists() or table.read_text(encoding='utf-8') != values:
        table.write_text(values, encoding='utf-8', newline='\n')
    cargo = shutil.which('cargo') or str(Path.home() / '.cargo/bin/cargo.exe')
    subprocess.run([cargo, 'build', '--release', '--workspace', '--locked',
                    '--manifest-path', ROOT / 'native/Cargo.toml',
                    '--target-dir', ROOT / 'build/rust'], check=True)


def native_and_assets(destination):
    for name in NATIVE:
        shutil.copy2(ROOT / 'build/rust/release' / name, destination / name)
    shutil.copytree(ROOT / 'gifer/assets', destination / 'runtime/gifer/assets', dirs_exist_ok=True)
    licenses = destination / 'licenses'
    licenses.mkdir(exist_ok=True)
    shutil.copy2(prepare(), destination / 'libmpv-2.dll')
    assets = Path('media_categorizer/assets/mpv')
    shutil.copytree(ROOT / assets, destination / 'runtime' / assets, dirs_exist_ok=True)
    for name in ('mpv.md', 'mpv-GPL.txt', 'mpv-GPLv3.txt'):
        shutil.copy2(ROOT / 'licenses' / name, licenses / name)
    shutil.copy2(ROOT / 'gifer/THIRD_PARTY.md', licenses / 'GIFER.md')
    shutil.copy2(ROOT / 'native/kadr/assets/LICENSE-Radix.txt', licenses / 'Radix.txt')


def stage(installed, destination):
    if destination == installed or installed.is_relative_to(destination):
        raise ValueError('Staging requires a separate directory')
    destination.mkdir(parents=True, exist_ok=True)
    runtime = destination / 'runtime'
    # Read-only runtime files may share storage. Replaced assets are private copies.
    if not runtime.is_dir():
        shutil.copytree(installed / 'runtime', runtime, copy_function=os.link,
                        ignore=shutil.ignore_patterns('icons.json', 'gifer', 'mpv'))
    shutil.copy2(ROOT / 'media_categorizer/assets/icons.json', runtime / 'media_categorizer/assets/icons.json')
    if not (destination / 'ffmpeg').is_dir():
        shutil.copytree(installed / 'ffmpeg', destination / 'ffmpeg', copy_function=os.link)
    original = installed / 'Sorter.exe'
    if not original.is_file():
        original = installed / 'MediaCategorizer.exe'
    manifest = patch(original, destination / 'Sorter.exe', MODULES, include=INCLUDE)
    native_and_assets(destination)
    assets = Path('media_categorizer/assets/mpv')
    files = ['libmpv-2.dll', 'licenses/mpv.md', 'licenses/mpv-GPL.txt', 'licenses/mpv-GPLv3.txt',
             *[(Path('runtime') / assets / p.name).as_posix() for p in (ROOT/assets).glob('*.glsl')],
             'Sorter.exe', 'Kadr.exe', 'content_engine.dll', 'runtime/media_categorizer/assets/icons.json',
             *[p.relative_to(destination).as_posix() for p in (destination/'runtime/gifer/assets').iterdir() if p.is_file()],
             'licenses/GIFER.md', 'licenses/Radix.txt', 'MediaCategorizer.exe']
    manifest['files'] = {name: sha(destination / name) for name in files}
    manifest['base_name'] = original.name
    (destination / 'content-bundle.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')


def replace_copy(source, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp = tempfile.mkstemp(prefix='.content-update-', dir=path.parent)
    os.close(descriptor)
    temp = Path(temp)
    try:
        shutil.copy2(source,temp)
        if sha(temp) != sha(source):
            raise IOError(f'Не удалось проверить {path.name}')
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def apply(installed, stage_dir):
    if installed != ROOT.parent.resolve() or not (installed/'runtime/python314.dll').is_file():
        raise ValueError('Нужна установленная копия рядом с исходниками.')
    manifest = json.loads((stage_dir/'content-bundle.json').read_text(encoding='utf-8'))
    files = list(manifest['files'])
    if files[-1] != 'MediaCategorizer.exe' or any(not (installed/name).resolve().is_relative_to(installed) for name in files):
        raise ValueError('Недопустимый путь пакета.')
    if sha(installed/manifest['base_name']) != manifest['base_sha256']:
        raise ValueError('Установленная версия изменилась после подготовки обновления.')
    for name, digest in manifest['files'].items():
        if sha(stage_dir/name) != digest:
            raise ValueError(f'Проверка не пройдена: {name}')
    for name, digest in manifest['sources'].items():
        if sha(ROOT/name) != digest:
            raise ValueError(f'Исходники изменены: {name}')
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p,ctypes.c_int,ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    mutex = kernel.CreateMutexW(None, False, 'MediaCategorizer.Running')
    last_error = ctypes.get_last_error()
    if not mutex:
        raise ctypes.WinError(last_error)
    try:
        if last_error == 183:
            raise RuntimeError('Закройте программу перед обновлением.')
        backup = installed / 'backups' / ('before-content-manager-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
        backup.mkdir(parents=True, exist_ok=False)
        data = installed / 'data'
        before = {p.name:sha(p) for p in data.iterdir() if p.is_file()}
        updated = []
        try:
            for name in files:
                dest = installed/name
                saved = backup/name
                if dest.exists():
                    if sha(dest) == manifest['files'][name]:
                        continue
                    replace_copy(dest,saved)
                replace_copy(stage_dir/name,dest)
                updated.append(name)
            if any(sha(data/name)!=digest for name,digest in before.items()):
                raise RuntimeError('Данные изменились во время обновления.')
        except BaseException:
            for name in reversed(updated):
                if (backup/name).exists():
                    replace_copy(backup/name, installed/name)
                else:
                    (installed/name).unlink(missing_ok=True)
            raise
        (backup/'content-bundle.json').write_text(json.dumps(dict(replaced=updated, data=before,
            installed=manifest['files']),indent=2),encoding='utf-8')
        return backup
    finally:
        kernel.CloseHandle(mutex)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--base', type=Path, default=ROOT.parent)
    parser.add_argument('--stage', type=Path, default=ROOT / 'build/content-manager')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if args.apply:
        print(apply(args.base.resolve(), args.stage.resolve()))
    else:
        build_native()
        stage(args.base.resolve(), args.stage.resolve())
