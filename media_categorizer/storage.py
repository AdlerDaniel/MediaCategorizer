"""Application-owned files live beside the EXE, including process temp files.

User-selected media paths are never relocated or included in cleanup.
"""
import atexit
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile
import uuid

HOME_VARIABLE = 'MEDIACATEGORIZER_HOME'
_runtime = None
_update_pending = False


def application_home():
    value = os.environ.get(HOME_VARIABLE)
    return Path(value).resolve() if value else None


def data_directory():
    home = application_home()
    if home is not None:
        path = home / 'data'
        path.mkdir(parents=True, exist_ok=True)
        return path


def cache_directory():
    home = application_home()
    if home is not None:
        return home / 'cache' / 'preview-cache-v1'


def preserve_update_on_exit():
    # The updater waits for this process to exit before opening its installer.
    global _update_pending
    if _runtime is not None:
        _update_pending = True


def _digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').digest()


def migrate_directory(source, destination):
    """Copy and verify every file before removing its old copy; never overwrite."""
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if source == destination or not source.is_dir():
        return 0
    if source in destination.parents or destination in source.parents:
        raise ValueError('Migration directories must be separate')
    count = 0
    for path in sorted(source.rglob('*')):
        if path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction()):
            raise OSError(f'Cannot migrate a linked path: {path}')
        if not path.is_file():
            continue
        target = destination / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and _digest(target) != _digest(path):
            target = destination / 'migration-conflicts' / uuid.uuid4().hex / path.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            temporary = target.with_name(target.name + '.migrating-' + uuid.uuid4().hex)
            try:
                shutil.copy2(path, temporary)
                if _digest(temporary) != _digest(path):
                    raise OSError(f'Migration verification failed: {path}')
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
        if _digest(target) != _digest(path):
            raise OSError(f'Migration verification failed: {path}')
        path.unlink()
        count += 1
    for folder in sorted(source.rglob('*'), key=lambda p: len(p.parts), reverse=True):
        if folder.is_dir():
            try:
                folder.rmdir()
            except OSError:
                pass
    try:
        source.rmdir()
    except OSError:
        pass
    return count


def _lock(stream):
    stream.seek(0)
    if os.name == 'nt':
        import msvcrt
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _remove_owned(path, parent):
    # Never follow a configured path out of its explicitly owned directory.
    if path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction()):
        return
    if not path.resolve().is_relative_to(parent.resolve()) or path == parent:
        raise ValueError('Cleanup path escaped its application directory')
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


class RuntimeStorage:
    def __init__(self, home, verification=False):
        self.home = Path(home).resolve()
        self.verification = verification
        self.closed = False
        self.temp = self.home / 'temp' / ('session-' + uuid.uuid4().hex)
        self.temp.mkdir(parents=True, exist_ok=True)
        self.owner = (self.temp / '.owner').open('w+b')
        self.owner.write(b'1')
        self.owner.flush()
        _lock(self.owner)

    def cleanup(self):
        if self.closed:
            return
        self.closed = True
        self.owner.close()
        active = False
        # A second running window must retain its own temp files and undo data.
        for folder in (self.home / 'temp').glob('session-*'):
            try:
                with (folder / '.owner').open('a+b') as stream:
                    _lock(stream)
                _remove_owned(folder, self.home / 'temp')
            except OSError:
                active = True
        if not active:
            paths = [self.home / 'cache', self.home / 'data' / 'format-originals']
            if not _update_pending:
                paths.append(self.home / 'data' / 'updates')
                paths.append(self.home / 'temp' / 'update-work')
            for path in paths:
                try:
                    _remove_owned(path, self.home)
                except OSError:
                    pass  # A locked file is retried after the next normal exit.
        if self.verification:
            try:
                shutil.rmtree(self.home)
            except OSError:
                pass


def configure(home=None, *, verification=False, migrate=True):
    """Call before Qt/Pillow imports so native libraries inherit C-only temp."""
    global _runtime
    if _runtime is not None:
        return _runtime
    legacy_data = Path(os.environ.get('APPDATA', Path.home())) / 'MediaCategorizer'
    legacy_cache = Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'MediaCategorizer'
    default = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[1] / 'runtime-data'
    home = Path(home or os.environ.get(HOME_VARIABLE) or default).resolve()
    if verification:
        home = home / 'temp' / ('verify-' + uuid.uuid4().hex)
    runtime = RuntimeStorage(home, verification)
    os.environ[HOME_VARIABLE] = str(home)
    for key in ('TEMP', 'TMP', 'TMPDIR'):
        os.environ[key] = str(runtime.temp)
    tempfile.tempdir = str(runtime.temp)
    # Qt, FFmpeg and child processes also receive application-local locations.
    for key in ('APPDATA', 'LOCALAPPDATA', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME'):
        os.environ[key] = str(home / 'cache' / 'platform')
    # Windows Known Folder APIs ignore APPDATA overrides. Disable Qt's implicit
    # disk shader cache rather than allow a hidden cache in the system profile.
    os.environ['QT_DISABLE_SHADER_DISK_CACHE'] = '1'
    os.environ['QML_DISABLE_DISK_CACHE'] = '1'
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
    sys.dont_write_bytecode = True
    _runtime = runtime
    atexit.register(runtime.cleanup)
    if migrate and not verification:
        migrate_directory(legacy_data, home / 'data')
        migrate_directory(legacy_cache, home / 'cache')
    return runtime
