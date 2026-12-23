"""Fetch the pinned 64-bit Windows libmpv, verifying archive AND library."""
from hashlib import file_digest
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
URL = ('https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/'
       '20261210/mpv-dev-x86_64-20261210-git-afd386480c.7z')
ARCHIVE_SHA = '9f7cb0c52e4e1297aa5ab2e33fe59273b81646a8d93b9361042d8d4c875d3af5'
DLL_SHA = '0cdea144d82472c0fa7b74e6184d30cbea123d2bcad9f4f8dec9bded4fccb62a'


def matches(path, digest):
    if not path.is_file():
        return False
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest() == digest


def prepare():
    directory = ROOT / 'build/mpvqa'
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / 'libmpv-2.dll'
    if matches(target, DLL_SHA):
        return target
    with tempfile.TemporaryDirectory(dir=directory) as folder:
        archive = Path(folder) / 'mpv.7z'
        with urlopen(URL, timeout=90) as response, archive.open('wb') as out:
            shutil.copyfileobj(response, out)
        if not matches(archive, ARCHIVE_SHA):
            raise ValueError('Invalid mpv archive checksum')
        subprocess.run(['tar.exe', '-xf', str(archive), '-C', folder, target.name], check=True)
        dll = Path(folder) / target.name
        if not matches(dll, DLL_SHA):
            raise ValueError('Invalid libmpv checksum')
        dll.replace(target)
    return target


if __name__ == '__main__':
    print(prepare())
