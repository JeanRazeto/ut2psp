"""Checks that release archives never contain game data or the original runner; no proprietary fixtures."""
import importlib.util
from pathlib import Path
import tempfile
import os
import stat
import unittest
import zipfile

P = Path(__file__).resolve().parents[1] / 'packaging/make_release.py'
spec = importlib.util.spec_from_file_location('release_builder', P)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class ReleaseTests(unittest.TestCase):
    def test_source_allowlist_excludes_game_assets(self):
        files = [p.relative_to(release.ROOT).as_posix() for p in release.sources()]
        self.assertIn('ut2psp/cli.py', files)
        self.assertIn('patches/battle_analog.s', files)
        self.assertIn('tools/inspect_eboot.py', files)
        self.assertIn('docs/installation.md', files)
        self.assertFalse(any(p.startswith(('out/', 'dist/', '.venv/')) for p in files))
        self.assertFalse(any(Path(p).name.lower() in release.FORBIDDEN for p in files))

    def test_zip_has_executable_start_permission(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / 'test.zip'
            release.write_zip(path, {}, {'UT2PSP/Start.command': ('#!/bin/sh\n', 0o755)})
            with zipfile.ZipFile(path) as z:
                self.assertEqual(z.getinfo('UT2PSP/Start.command').external_attr >> 16 & 0o777, 0o755)
                self.assertIsNone(z.testzip())

    def test_archive_rejects_original_runner(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / 'runner'
            path.write_bytes(b'fixture')
            with self.assertRaises(RuntimeError):
                release.write_zip(Path(t) / 'bad.zip', {'UT2PSP/EBOOT.PBP':path}, {})
            self.assertFalse((Path(t) / 'bad.zip').exists())

    def test_framework_symlink_is_preserved_in_archive(self):
        with tempfile.TemporaryDirectory() as t:
            source = Path(t) / 'Python'
            source.symlink_to('Python.framework/Versions/3.14/Python')
            dest = Path(t) / 'test.zip'
            release.write_zip(dest, {'app/_internal/Python':source}, {})
            with zipfile.ZipFile(dest) as z:
                info = z.getinfo('app/_internal/Python')
                self.assertTrue(stat.S_ISLNK(info.external_attr >> 16))
                self.assertEqual(z.read(info), os.readlink(source).encode())

    def test_existing_upload_is_not_silently_replaced(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / 'test.zip'
            path.write_bytes(b'previous-release')
            with self.assertRaises(RuntimeError):
                release.write_zip(path, {}, {})
            self.assertEqual(path.read_bytes(), b'previous-release')


if __name__ == '__main__':
    unittest.main()
