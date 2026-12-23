"""Explicit packaged QA for portable paths and shutdown cleanup."""
import json
import os
from pathlib import Path
import tempfile
from PySide6.QtCore import QStandardPaths
from .settings import app_config_dir
from .preview_cache import cache_directory


def run(app, window_class, storage, report):
    if os.environ.get('MEDIACATEGORIZER_VERIFY_THEMES') == '1':
        from .theme_picker import verify_playerium_themes
        return verify_playerium_themes(app, window_class, storage, report)
    window = window_class()
    window.showNormal()
    app.processEvents()
    paths = dict(settings=app_config_dir(), cache=cache_directory(),
                 temp=Path(tempfile.gettempdir()),
                 qt_temp=Path(QStandardPaths.writableLocation(QStandardPaths.TempLocation)))
    assert all(path.resolve().is_relative_to(storage.home) for path in paths.values()), paths
    assert os.environ.get('QT_DISABLE_SHADER_DISK_CACHE') == '1'
    for path in (cache_directory(), app_config_dir() / 'format-originals', app_config_dir() / 'updates'):
        path.mkdir(parents=True, exist_ok=True)
        (path / 'cleanup-sentinel').write_bytes(b'QA')
    (storage.temp / 'cleanup-sentinel').write_bytes(b'QA')
    window.close()
    window.thread_pool.waitForDone()
    app.processEvents()
    Path(report).write_text(json.dumps(dict(ok=True, home=str(storage.home),
        paths={key: str(path) for key, path in paths.items()}), indent=2), encoding='utf-8')
    return 0
