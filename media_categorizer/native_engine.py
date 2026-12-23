"""Typed interface to the Rust media and filesystem engine."""
import ctypes
import json
from functools import lru_cache
import os
from pathlib import Path
import sys

_entries = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t)
_progress = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_uint64)
_encoder_poll = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int64)
_ready = ctypes.CFUNCTYPE(ctypes.c_int)


@lru_cache(maxsize=1)
def library():
    root = (Path(sys.executable).parent if getattr(sys, 'frozen', False)
            else Path(__file__).resolve().parents[1] / 'build/rust/release')
    dll = ctypes.CDLL(str(root / 'content_engine.dll'))
    dll.erase_rgba.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
                               ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t]
    dll.erase_with_mode.argtypes = [*dll.erase_rgba.argtypes, ctypes.c_uint32]
    dll.scan_media.argtypes = [ctypes.c_wchar_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t, _entries]
    dll.publish_file.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    dll.copy_locked.argtypes = [ctypes.c_void_p, ctypes.c_void_p, _progress, ctypes.POINTER(ctypes.c_uint64)]
    dll.digest_locked.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, _ready]
    dll.category_plan.argtypes = [ctypes.c_char_p]
    dll.category_plan.restype = ctypes.c_void_p
    dll.montage_plan.argtypes = [ctypes.c_char_p]
    dll.montage_plan.restype = ctypes.c_void_p
    dll.run_encoder.argtypes = [ctypes.c_char_p, _encoder_poll]
    dll.run_encoder.restype = ctypes.c_void_p
    dll.free_plan.argtypes = [ctypes.c_void_p]
    dll.free_plan.restype = None
    return dll


def plan_categories(path, categories, selected):
    from .naming import sanitize_category
    entries = []
    for category in categories:
        name = category['name']
        tag = sanitize_category(name)
        destination = str(category.get('destination','')).strip()
        entries.append(dict(name=name, tag=tag, key=tag.casefold(), action=category.get('action','rename'),
                            destination=destination, destination_key=os.path.normcase(str(Path(destination)))))
    return _json_call(library().category_plan,
                      dict(stem=path.stem.casefold(), extension=path.suffix.lower(),
                           selected=selected, categories=entries))


def _json_call(function, payload, *args):
    result = function(json.dumps(payload, allow_nan=False).encode(), *args)
    if not result:
        raise ValueError('Не удалось прочитать параметры операции.')
    try:
        return json.loads(ctypes.string_at(result))
    finally:
        library().free_plan(result)


def montage(operation, edit=None, **fields):
    if edit is not None:
        fields['edit'] = vars(edit)
    result = _json_call(library().montage_plan, dict(op=operation, **fields))
    if 'error' in result:
        raise ValueError(result['error'])
    return result['value']


def run_encoder(command, cancelled, progress):
    """Report encoded microseconds. The worker can cancel even between FFmpeg messages."""
    errors = []
    previous = -1

    def poll(position):
        nonlocal previous
        try:
            if position >= 0 and previous != position and not cancelled.is_set():
                previous = position
                progress(position)
            return int(not cancelled.is_set())
        except BaseException as exc:
            errors.append(exc)
            return 0

    reply = _json_call(library().run_encoder, list(map(str, command)), _encoder_poll(poll))
    if errors:
        raise errors[0]
    if 'error' in reply:
        raise OSError(reply['error'])
    return not reply.get('cancelled', False)


def scan(folder, extensions, cancelled):
    names = []
    def receive(data, count):
        if cancelled.is_set():
            return 0
        if count:
            batch = ctypes.string_at(data,count*2).decode('utf-16-le', errors='surrogatepass')
            names.extend(folder / name for name in batch[:-1].split('\0'))
        return 1
    text = str(folder)
    supported = ';'.join(sorted(ext[1:] for ext in extensions)).encode('ascii')
    error = library().scan_media(text, len(text.encode('utf-16-le','surrogatepass'))//2,
                                 supported, len(supported), _entries(receive))
    if error:
        raise ctypes.WinError(error)
    return names


def _long_path(path):
    path = os.path.abspath(path)
    if path.startswith(('\\\\?\\', '\\\\.\\')):
        return path
    return '\\\\?\\UNC\\' + path[2:] if path.startswith('\\\\') else '\\\\?\\' + path


def publish_file(source, target):
    error = library().publish_file(_long_path(source), _long_path(target))
    if error:
        raise ctypes.WinError(error)


def digest_locked(source, cancelled=None, other=None):
    """Return SHA-256, or None on cancellation. Compare the full second stream when supplied."""
    if os.name != 'nt':
        import hashlib
        digest = hashlib.sha256()
        while cancelled is None or not cancelled.is_set():
            block = source.read(1024 * 1024)
            if other is not None and other.read(len(block) or 1) != block:
                raise OSError('Содержимое различается — копия сохранена')
            if not block:
                return digest.digest()
            digest.update(block)
        return None

    import msvcrt
    data = (ctypes.c_ubyte * 32)()
    result = library().digest_locked(msvcrt.get_osfhandle(source.fileno()),
                                     msvcrt.get_osfhandle(other.fileno()) if other else None,
                                     data, _ready(lambda: cancelled is None or not cancelled.is_set()))
    if result == -2:
        return None
    if result == -1:
        raise OSError('Содержимое различается — копия сохранена')
    if result:
        raise ctypes.WinError(result)
    return bytes(data)


def copy_locked(source, target, progress, total):
    import msvcrt
    errors = []
    def advanced(done):
        try:
            if progress:
                progress(done,total)
        except Exception as exc:
            errors.append(exc)
            return 0
        return 1
    copied = ctypes.c_uint64()
    error = library().copy_locked(msvcrt.get_osfhandle(source.fileno()), msvcrt.get_osfhandle(target.fileno()),
                                  _progress(advanced), ctypes.byref(copied))
    if errors:
        raise errors[0]
    if error:
        raise ctypes.WinError(error)
    return copied.value
