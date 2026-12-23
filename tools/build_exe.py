"""Build the Windows executable without DLLs from unrelated applications on PATH."""
import os
import shutil
import sys
import tempfile
from pathlib import Path


def main():
    from content_bundle import build_native, native_and_assets
    build_native()
    project = Path(__file__).resolve().parents[1]
    os.chdir(project)
    build_temp = project / 'build' / 'temp'
    build_temp.mkdir(parents=True, exist_ok=True)
    for variable in ('TEMP', 'TMP', 'TMPDIR'):
        os.environ[variable] = str(build_temp)
    tempfile.tempdir = str(build_temp)
    os.environ['PYINSTALLER_CONFIG_DIR'] = str(project / 'build' / 'pyinstaller-cache')
    if sys.platform == "win32":
        python = Path(sys.executable).resolve().parent
        windows = Path(os.environ["SystemRoot"])
        # PyInstaller resolves native dependencies using PATH. For example,
        # Poppler's ICU DLL has a different ABI than the Windows ICU used by Qt.
        os.environ["PATH"] = os.pathsep.join(map(str, (
            python, python / "Scripts", windows / "System32", windows,
        )))
    for name in ("ffmpeg.exe", "ffprobe.exe", "LICENSE.txt", "NOTICE.txt"):
        source = project / "media_categorizer/assets/ffmpeg" / name
        if not source.is_file():
            raise RuntimeError("Run python tools/prepare_ffmpeg.py before building.")
        destination = project / "dist/ffmpeg" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    from PyInstaller.__main__ import run
    run([
        "--noconfirm", "--clean", "--onedir", "--windowed",
        "--contents-directory", "runtime",
        "--distpath", "build/packaged",
        "--name", "Sorter", "--specpath", "build",
        "--collect-all", "pillow_heif",
        "--copy-metadata", "pillow-heif",
        "--add-data", str(project / "media_categorizer/assets/icons.json") + ";media_categorizer/assets",
        "--add-data", str(project / "media_categorizer/assets/app.ico") + ";media_categorizer/assets",
        "--add-data", str(project / "media_categorizer/assets/LUCIDE-LICENSE") + ";media_categorizer/assets",
        "--add-data", str(project / "media_categorizer/assets/themes") + ";media_categorizer/assets/themes",
        "--icon", str(project / "media_categorizer/assets/app.ico"),
        "--version-file", str(project / "installer/version.txt"),
        str(project / "media_categorizer_v4_5.py"),
    ])
    bundle = project / 'build/packaged/Sorter'
    shutil.copy2(bundle / 'Sorter.exe', project / 'dist/Sorter.exe')
    runtime = project / 'dist/runtime'
    if runtime.exists():
        assert runtime.resolve().parent == (project / 'dist').resolve()
        shutil.rmtree(runtime)
    shutil.copytree(bundle / 'runtime', runtime)
    native_and_assets(project / 'dist')


if __name__ == "__main__":
    main()
