import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from media_categorizer import storage


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.base = Path(self.directory.name)

    def test_migration_verifies_and_retains_conflicting_settings(self):
        old, new = self.base / 'old', self.base / 'new'
        old.mkdir(); new.mkdir()
        (old / 'settings.json').write_bytes(b'old settings')
        (new / 'settings.json').write_bytes(b'current settings')
        (old / 'format-originals').mkdir()
        (old / 'format-originals/original.mov').write_bytes(b'original bytes')
        self.assertEqual(storage.migrate_directory(old, new), 2)
        self.assertFalse(old.exists())
        self.assertEqual((new / 'settings.json').read_bytes(), b'current settings')
        self.assertEqual([p.read_bytes() for p in new.glob('migration-conflicts/*/settings.json')], [b'old settings'])
        self.assertEqual((new / 'format-originals/original.mov').read_bytes(), b'original bytes')

    def test_settings_retry_transient_windows_lock(self):
        from media_categorizer import settings
        target = self.base / 'settings.json'
        target.write_text('{}')
        locked = PermissionError()
        locked.winerror = 5
        replace = os.replace
        attempts = []
        def transient(source, dest):
            attempts.append(dest)
            if len(attempts) == 1:
                raise locked
            replace(source, dest)
        with patch.object(settings, 'settings_path', return_value=target), patch.object(os, 'replace', transient):
            settings.save_settings({'category_columns': 3})
        self.assertEqual(attempts, [target, target])
        self.assertEqual(settings.json.loads(target.read_text()), {'category_columns': 3})
        self.assertFalse(list(self.base.glob('*.tmp')))

    def test_failed_copy_keeps_legacy_source(self):
        old = self.base / 'old'; old.mkdir()
        source = old / 'settings.json'; source.write_bytes(b'categories')
        with patch.object(storage.shutil, 'copy2', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                storage.migrate_directory(old, self.base / 'new')
        self.assertEqual(source.read_bytes(), b'categories')
        self.assertFalse(list((self.base / 'new').glob('*.migrating-*')))

    def test_exit_removes_temp_cache_and_originals_but_keeps_settings_and_media(self):
        home = self.base / 'app'
        runtime = storage.RuntimeStorage(home)
        for name in ('cache/preview-cache-v1/test.mp4', 'data/format-originals/original.mov',
                     'data/updates/download.exe', 'data/settings_v4.json', 'data/processing_log_v4.jsonl',
                     'photos/keep.jpg'):
            path = home / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(b'keep')
        (runtime.temp / 'work.tmp').write_bytes(b'temp')
        runtime.cleanup(); runtime.cleanup()
        for name in ('cache', 'data/format-originals', 'data/updates', str(runtime.temp.relative_to(home))):
            self.assertFalse((home / name).exists(), name)
        for name in ('data/settings_v4.json', 'data/processing_log_v4.jsonl', 'photos/keep.jpg'):
            self.assertEqual((home / name).read_bytes(), b'keep')

    def test_another_instance_keeps_undo_until_last_exit(self):
        home = self.base / 'app'
        first, second = storage.RuntimeStorage(home), storage.RuntimeStorage(home)
        original = home / 'data/format-originals/original.mov'
        original.parent.mkdir(parents=True); original.write_bytes(b'undo')
        first.cleanup()
        self.assertTrue(second.temp.exists())
        self.assertTrue(original.exists())
        second.cleanup()
        self.assertFalse(original.exists())

    def test_pending_update_survives_exit(self):
        runtime = storage.RuntimeStorage(self.base / 'app')
        update = runtime.home / 'data/updates/update.exe'
        update.parent.mkdir(parents=True); update.write_bytes(b'installer')
        with patch.object(storage, '_update_pending', True):
            runtime.cleanup()
        self.assertTrue(update.exists())
        next_run = storage.RuntimeStorage(runtime.home)
        next_run.cleanup()
        self.assertFalse(update.exists())

    def test_bootstrap_and_atexit_with_real_subprocess(self):
        home, legacy, local = self.base / 'app', self.base / 'roaming', self.base / 'local'
        old = legacy / 'MediaCategorizer'; old.mkdir(parents=True)
        (old / 'settings_v4.json').write_text('{"categories":["saved"]}')
        env = dict(os.environ, APPDATA=str(legacy), LOCALAPPDATA=str(local),
                   MEDIACATEGORIZER_HOME=str(home), PYTHONDONTWRITEBYTECODE='1')
        script = """
from pathlib import Path
import os,tempfile
from media_categorizer.storage import configure
r=configure()
assert Path(tempfile.gettempdir()).is_relative_to(r.home)
for key in ('TEMP','TMP','APPDATA','LOCALAPPDATA'):
    assert Path(os.environ[key]).is_relative_to(r.home)
with tempfile.NamedTemporaryFile() as f: f.write(b'test')
(r.temp/'abandoned.tmp').write_bytes(b'test')
"""
        subprocess.run([sys.executable, '-B', '-c', script], env=env, check=True, timeout=30)
        self.assertEqual((home / 'data/settings_v4.json').read_text(), '{"categories":["saved"]}')
        self.assertFalse(old.exists())
        self.assertFalse(list((home / 'temp').glob('session-*')))
