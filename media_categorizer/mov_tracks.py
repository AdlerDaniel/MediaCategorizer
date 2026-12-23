"""Preserve opaque iPhone sample descriptions lost by FFmpeg's MOV muxer."""
from struct import pack, unpack_from


def _invalid():
    raise ValueError('Не удалось сохранить служебные дорожки MOV. Исходник сохранён.')


def _moov(path, *, last=False):
    end = path.stat().st_size
    with path.open('rb') as f:
        while f.tell() + 8 <= end:
            start = f.tell()
            size, tag = unpack_from('>I4s', f.read(8))
            if size == 1:
                size = int.from_bytes(f.read(8), 'big')
            if size < f.tell() - start or size > end - start:
                _invalid()
            if tag == b'moov':
                if size > 64 * 1024 * 1024 or (last and start + size != end):
                    _invalid()
                return start, f.read(start + size - f.tell())
            f.seek(start + size)
    _invalid()


def _children(data):
    offset = 0
    while offset < len(data):
        if len(data) - offset < 8:
            _invalid()
        size, tag = unpack_from('>I4s', data, offset)
        if not 8 <= size <= len(data) - offset:
            _invalid()
        yield tag, data[offset + 8:offset + size]
        offset += size


def _box(tag, payload):
    return pack('>I4s', len(payload) + 8, tag) + payload


def _restore(original, output, path):
    if not path:
        # Only pass through descriptions of unmodified, opaque streams.
        return original if original[12:16] in (b'apac', b'mebx') else output
    source = dict(_children(original)).get(path[0])
    if source is None:
        _invalid()
    return b''.join(_box(tag, _restore(source, body, path[1:]) if tag == path[0] else body)
                    for tag, body in _children(output))


def preserve_apple_tracks(source, destination):
    """Only modify the final moov of a new output. All media offsets stay fixed."""
    _, old = _moov(source)
    offset, new = _moov(destination, last=True)
    originals = [body for tag, body in _children(old) if tag == b'trak']
    parts = []
    index = 0
    for tag, body in _children(new):
        if tag == b'trak':
            if index >= len(originals):
                _invalid()
            body = _restore(originals[index], body, (b'mdia', b'minf', b'stbl', b'stsd'))
            index += 1
        if tag != b'meta':
            parts.append(_box(tag, body))
    if index != len(originals):
        _invalid()
    parts.extend(_box(tag, body) for tag, body in _children(old) if tag == b'meta')
    with destination.open('r+b') as f:
        f.seek(offset)
        f.write(_box(b'moov', b''.join(parts)))
        f.truncate()
