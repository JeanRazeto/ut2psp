import hashlib
import os
import ssl
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from ut2psp import cli, gui, portfetch

PAYLOAD = b"runtime archive"
OVERVIEW = {"payload": {"builds": [
    {"id": 5, "status": "active", "primary_file": {"filename": "undertalepsp.zip"}},
    {"id": 9, "status": "active", "primary_file": {"filename": "undertalepsp.zip"}},
    {"id": 11, "status": "active", "primary_file": {"filename": "other.zip"}}]}}
GOOD_URL = "https://download.gamejolt.net/x/undertalepsp.zip"


def fake_json(urls):
    def reply(url, *, post=False):
        urls.append(url)
        return OVERVIEW if "overview" in url else {"payload": {"url": GOOD_URL}}
    return reply


class FetchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dest = Path(self.tmp.name) / "undertalepsp.zip"
        patcher = mock.patch.object(portfetch, "cached_path", return_value=self.dest)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_downloads_newest_matching_build_and_verifies_checksum(self):
        urls = []

        def fake_download(url, dest, log):
            self.assertEqual(url, GOOD_URL)
            dest.write_bytes(PAYLOAD)

        with mock.patch.object(portfetch, "ARCHIVE_SHA256", hashlib.sha256(PAYLOAD).hexdigest()), \
                mock.patch.object(portfetch, "_json", fake_json(urls)), \
                mock.patch.object(portfetch, "_download", fake_download):
            self.assertEqual(portfetch.download(lambda *_: None), self.dest)
        self.assertEqual(self.dest.read_bytes(), PAYLOAD)
        self.assertTrue(urls[1].endswith("/get-download-url/9"))
        self.assertFalse(self.dest.with_suffix(".part").exists())

    def test_cached_copy_is_reused_without_network(self):
        self.dest.write_bytes(PAYLOAD)
        with mock.patch.object(portfetch, "ARCHIVE_SHA256", hashlib.sha256(PAYLOAD).hexdigest()), \
                mock.patch.object(portfetch, "_json", side_effect=AssertionError("network used")):
            self.assertEqual(portfetch.download(lambda *_: None), self.dest)

    def test_checksum_mismatch_is_rejected_and_not_kept(self):
        with mock.patch.object(portfetch, "_json", fake_json([])), \
                mock.patch.object(portfetch, "_download", lambda url, dest, log: dest.write_bytes(b"tampered")):
            with self.assertRaises(portfetch.FetchError):
                portfetch.download(lambda *_: None)
        self.assertFalse(self.dest.exists())
        self.assertFalse(self.dest.with_suffix(".part").exists())

    def test_unexpected_download_host_is_rejected(self):
        def evil(url, *, post=False):
            return OVERVIEW if "overview" in url else {"payload": {"url": "https://example.com/a.zip"}}
        with mock.patch.object(portfetch, "_json", evil), \
                mock.patch.object(portfetch, "_download", side_effect=AssertionError("downloaded")):
            with self.assertRaises(portfetch.FetchError):
                portfetch.download(lambda *_: None)

    def test_network_failure_gives_manual_instructions(self):
        with mock.patch.object(portfetch, "_json", side_effect=urllib.error.URLError("offline")):
            with self.assertRaises(portfetch.FetchError) as ctx:
                portfetch.download(lambda *_: None)
        self.assertIn(portfetch.PAGE_URL, str(ctx.exception))

    def test_certificate_errors_are_recognised(self):
        self.assertTrue(portfetch._is_certificate_error(urllib.error.URLError(ssl.SSLCertVerificationError())))
        self.assertFalse(portfetch._is_certificate_error(urllib.error.URLError("offline")))

    def test_locate_port_downloads_only_when_nothing_is_found(self):
        with mock.patch.dict(os.environ, {"UT2PSP_NO_DOWNLOAD": ""}), \
                mock.patch.object(cli, "default_port_candidates", return_value=[]), \
                mock.patch.object(portfetch, "download", side_effect=portfetch.FetchError("offline")) as dl:
            with self.assertRaises(cli.UserError):
                cli.locate_port(None)
            dl.assert_called_once()
            dl.reset_mock()
            with self.assertRaises(cli.UserError):
                cli.locate_port(str(Path(self.tmp.name) / "missing.zip"))   # explicit path: never download
            dl.assert_not_called()


class UiTests(unittest.TestCase):
    def test_default_folders_resolve(self):
        self.assertIsInstance(gui.default_out_dir(), Path)
        self.assertIsInstance(gui.app_data_dir(), Path)


if __name__ == "__main__":
    unittest.main()
