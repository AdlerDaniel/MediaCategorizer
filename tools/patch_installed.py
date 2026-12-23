"""Replace selected Python payloads in the installed EXE without rebuilding dependencies.

Preserves the bootloader, PE resources, unmodified archive entries and all DLLs.
Stages a sibling test EXE; --apply checks that the real application is closed.
"""
import argparse
import ctypes
from datetime import datetime
import hashlib
import io
import json
import marshal
from pathlib import Path
import shutil
import struct
import sys
from types import CodeType
import zlib

from PyInstaller.archive.readers import CArchiveReader
from PyInstaller.archive.writers import CArchiveWriter

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT.parent
MODULES = ('media_categorizer.playback', 'media_categorizer.video_audio',
           'media_categorizer.audio_widgets', 'media_categorizer.playback_check')


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def fingerprint(code):
    def constant(value):
        if isinstance(value, CodeType):
            return fingerprint(value)
        if isinstance(value, tuple):
            return tuple(map(constant, value))
        return value
    return (code.co_code, code.co_names, code.co_varnames, code.co_freevars, code.co_cellvars,
            code.co_argcount, code.co_kwonlyargcount, code.co_flags, tuple(map(constant, code.co_consts)))


def module_source(name):
    path = ROOT / name.replace('.', '/')
    return path / '__init__.py' if path.is_dir() else path.with_suffix('.py')


def patch(base, output, modules=MODULES, update_main=True, include=()):
    archive = CArchiveReader(str(base))
    original = base.read_bytes()
    assert archive._end_offset == len(original), 'Signed/trailed executables require a separate workflow'
    pyz = archive.open_embedded_archive('PYZ.pyz')
    raw_pyz = archive.extract('PYZ.pyz')
    pyz_file = io.BytesIO(raw_pyz[:17])
    pyz_file.seek(17)
    toc = []
    entries = dict(pyz.toc)
    for name in include:
        entries.setdefault(name, (int(module_source(name).name == '__init__.py'), 0, 0))
    modules = tuple(dict.fromkeys((*modules, *include)))
    for name, (kind, offset, length) in entries.items():
        data = raw_pyz[offset:offset+length]
        if name in modules:
            path = module_source(name)
            code = compile(path.read_text(encoding='utf-8'), name.replace('.', '/')+'.py', 'exec', dont_inherit=True)
            data = zlib.compress(marshal.dumps(code), 6)
        toc.append((name, (kind, pyz_file.tell(), len(data))))
        pyz_file.write(data)
    assert all(name in entries for name in modules), 'New modules must be explicitly included'
    toc_offset = pyz_file.tell()
    pyz_file.write(marshal.dumps(toc))
    pyz_file.seek(8)
    pyz_file.write(struct.pack('!i', toc_offset))
    replacements = {'PYZ.pyz': pyz_file.getvalue()}
    if update_main:
        replacements['media_categorizer_v4_5'] = marshal.dumps(compile(
            (ROOT/'media_categorizer_v4_5.py').read_text(encoding='utf-8'), 'media_categorizer_v4_5.py', 'exec', dont_inherit=True))
    pkg, pkg_toc = io.BytesIO(), []
    for name, (offset, length, size, compressed, kind) in archive.toc.items():
        data = original[archive._start_offset+offset:archive._start_offset+offset+length]
        if name in replacements:
            data = replacements[name]
            size = len(data)
            if compressed:
                data = zlib.compress(data, 9)
        pkg_toc.append((pkg.tell(), len(data), size, compressed, kind, name))
        pkg.write(data)
    for option in archive.options:
        pkg_toc.append((pkg.tell(), 0, 0, 0, 'o', option))
    toc_offset = pkg.tell()
    serialized = CArchiveWriter._serialize_toc(pkg_toc)
    pkg.write(serialized)
    cookie = struct.unpack(archive._COOKIE_FORMAT, original[archive._end_offset-archive._COOKIE_LENGTH:archive._end_offset])
    pkg.write(struct.pack(archive._COOKIE_FORMAT, cookie[0], pkg.tell()+archive._COOKIE_LENGTH,
                          toc_offset, len(serialized), cookie[4], cookie[5]))
    output.write_bytes(original[:archive._start_offset]+pkg.getvalue())
    check = CArchiveReader(str(output))
    assert check.toc.keys() == archive.toc.keys() and check.options == archive.options
    assert output.read_bytes()[:archive._start_offset] == original[:archive._start_offset]
    for name in archive.toc:
        if name not in replacements:
            assert check.extract(name) == archive.extract(name), name
    checked_pyz = check.open_embedded_archive('PYZ.pyz')
    assert checked_pyz.toc.keys() == entries.keys()
    for name in modules:
        path = module_source(name)
        assert fingerprint(checked_pyz.extract(name)) == fingerprint(compile(
            path.read_text(encoding='utf-8'), name, 'exec', dont_inherit=True)), name
    for name, (_kind, offset, length) in pyz.toc.items():
        if name not in modules:
            _kind, new_offset, new_length = checked_pyz.toc[name]
            assert raw_pyz[offset:offset+length] == pyz_file.getvalue()[new_offset:new_offset+new_length], name
    if update_main:
        assert fingerprint(marshal.loads(check.extract('media_categorizer_v4_5'))) == fingerprint(compile(
            (ROOT/'media_categorizer_v4_5.py').read_text(encoding='utf-8'), 'main', 'exec', dont_inherit=True))
    return dict(modules=list(modules)+(['media_categorizer_v4_5'] if update_main else []), base_sha256=sha(base), patched_sha256=sha(output),
                bootloader_preserved=True, native_dependencies_preserved=True,
                sources={str(module_source(name).relative_to(ROOT)):
                    sha(module_source(name)) for name in list(modules)+(['media_categorizer_v4_5'] if update_main else [])})


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--modules',nargs='+')
    parser.add_argument('--keep-main',action='store_true')
    parser.add_argument('--manifest',default='7786-patch.json')
    parser.add_argument('--label',default='playback-fix')
    args=parser.parse_args()
    assert TARGET.resolve() == Path('C:/Program1/MediaCategorizer').resolve()
    base = TARGET/'Sorter.exe' if (TARGET/'Sorter.exe').is_file() else TARGET/'MediaCategorizer.exe'
    staged = base.with_suffix('.test.exe')
    assert Path(args.manifest).name==args.manifest and args.manifest.endswith('.json')
    assert args.label and all(c.isalnum() or c in '-_' for c in args.label)
    manifest = ROOT/'build'/args.manifest
    if not args.apply:
        result=patch(base,staged,modules=tuple(args.modules or MODULES),update_main=not args.keep_main)
        manifest.write_text(json.dumps(result,indent=2),encoding='utf-8')
        print(json.dumps(dict(staged=str(staged),**result)))
        return
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenMutexW.argtypes=[ctypes.c_uint32,ctypes.c_bool,ctypes.c_wchar_p];kernel.OpenMutexW.restype=ctypes.c_void_p
    kernel.CloseHandle.argtypes=[ctypes.c_void_p]
    guard=kernel.OpenMutexW(0x100000,False,'MediaCategorizer.Running')
    if guard:
        kernel.CloseHandle(guard)
        raise RuntimeError('Close Sorter before applying this patch')
    result=json.loads(manifest.read_text(encoding='utf-8'))
    assert sha(base)==result['base_sha256'] and sha(staged)==result['patched_sha256']
    assert all(sha(ROOT/name)==value for name,value in result['sources'].items())
    persistent={p.name:sha(p) for p in (TARGET/'data').iterdir() if p.is_file()}
    backup=TARGET/'backups'/('before-'+args.label+'-'+datetime.now().strftime('%Y%m%d-%H%M%S'))
    backup.mkdir(parents=True)
    shutil.copy2(base,backup/base.name)
    assert sha(backup/base.name)==result['base_sha256']
    staged.replace(base)
    assert sha(base)==result['patched_sha256']
    assert all(sha(TARGET/'data'/name)==value for name,value in persistent.items())
    result.update(applied=True,backup=str(backup),settings_preserved=True,persistent=persistent)
    manifest.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k!='persistent'}))


if __name__=='__main__':main()
