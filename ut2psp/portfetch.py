"""Download the PSP runtime archive from its Game Jolt page when the player has not supplied one.

The archive is verified against a pinned SHA-256 before it is used, so a changed or corrupted
download is rejected instead of being run. Nothing is downloaded when a copy is already available.
"""
import hashlib
import json
import os
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

GAME_ID = 1069252
PAGE_URL = "https://gamejolt.com/games/undertale_psp/1069252"
API = "https://gamejolt.com/site-api/web/discover/games"
ARCHIVE_NAME = "undertalepsp.zip"
ARCHIVE_SHA256 = "967ef86d9acc382bbcf62f033eecd5c25018f0eb0f874f65d3830bccac204b78"
ALLOWED_HOSTS = ("gamejolt.net", "gjcdn.net")


class FetchError(Exception):
    """The runtime could not be downloaded; the message tells the player what to do instead."""


def app_data_dir() -> Path:
    if sys.platform == "darwin":
        base = Path.home() / "Library/Application Support"
    elif sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming"))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    d = base / "ut2psp"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cached_path() -> Path:
    return app_data_dir() / ARCHIVE_NAME


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _is_certificate_error(exc) -> bool:
    return isinstance(getattr(exc, "reason", exc), ssl.SSLCertVerificationError)


def _curl(url, *, post=False, dest=None):
    """Fallback for Pythons without root certificates (python.org builds on macOS): use the system curl."""
    cmd = ["curl", "-fsSL", "--max-time", "600"]
    if post:
        cmd += ["-X", "POST", "-H", "Content-Type: application/json", "-d", "{}"]
    if dest:
        cmd += ["-o", str(dest)]
    proc = subprocess.run(cmd + [url], capture_output=True, timeout=660)
    if proc.returncode:
        raise FetchError("Could not reach Game Jolt: " + (proc.stderr.decode(errors="replace").strip() or "curl failed"))
    return proc.stdout


def _request(url, post):
    return urllib.request.Request(url, data=b"{}" if post else None, method="POST" if post else "GET",
                                  headers={"Accept": "application/json", "Content-Type": "application/json",
                                           "User-Agent": "ut2psp"})


def _json(url, *, post=False):
    try:
        with urllib.request.urlopen(_request(url, post), timeout=30) as response:
            return json.loads(response.read())
    except urllib.error.URLError as exc:
        if _is_certificate_error(exc):
            return json.loads(_curl(url, post=post))
        raise


def _download(url, dest: Path, log):
    try:
        with urllib.request.urlopen(_request(url, False), timeout=30) as response, dest.open("wb") as out:
            total = int(response.headers.get("Content-Length") or 0)
            done, shown = 0, -1
            for block in iter(lambda: response.read(1 << 20), b""):
                out.write(block)
                done += len(block)
                if total and done * 10 // total != shown:
                    shown = done * 10 // total
                    log(f"  {done * 100 // total}% ({done // (1 << 20)} of {total // (1 << 20)} MB)")
    except urllib.error.URLError as exc:
        if not _is_certificate_error(exc):
            raise
        _curl(url, dest=dest)


def _manual_hint():
    return (f"Download undertalepsp.zip from {PAGE_URL}, keep it in your Downloads folder "
            "(or pass its path), and try again.")


def download(log=print) -> Path:
    """Return a verified copy of the runtime archive, downloading it first if needed."""
    dest = cached_path()
    if dest.is_file() and sha256(dest) == ARCHIVE_SHA256:
        return dest
    log("Downloading the PSP runtime from Game Jolt (about 32 MB) ...")
    part = dest.with_suffix(".part")
    try:
        overview = _json(f"{API}/overview/{GAME_ID}")["payload"]
        builds = [b for b in overview.get("builds", [])
                  if (b.get("primary_file") or {}).get("filename") == ARCHIVE_NAME and b.get("status") == "active"]
        if not builds:
            raise FetchError("The Game Jolt page no longer lists the expected download. " + _manual_hint())
        build = max(builds, key=lambda b: b["id"])
        url = _json(f"{API}/builds/get-download-url/{build['id']}", post=True)["payload"]["url"]
        parts = urllib.parse.urlparse(url)
        if parts.scheme != "https" or not (parts.hostname or "").endswith(ALLOWED_HOSTS):
            raise FetchError("Game Jolt returned an unexpected download address. " + _manual_hint())
        _download(url, part, log)
        if sha256(part) != ARCHIVE_SHA256:
            raise FetchError("The downloaded file is not the supported v1.0.0 release (checksum mismatch); "
                             "the page may have been updated. " + _manual_hint())
        part.replace(dest)
    except (urllib.error.URLError, OSError, TimeoutError, subprocess.TimeoutExpired) as exc:
        raise FetchError(f"Could not download the PSP runtime ({getattr(exc, 'reason', exc)}). "
                         "Check your internet connection. " + _manual_hint()) from exc
    except (KeyError, ValueError, TypeError) as exc:
        raise FetchError("Game Jolt gave an unexpected reply. " + _manual_hint()) from exc
    finally:
        part.unlink(missing_ok=True)
    log("Download verified.")
    return dest
