#!/usr/bin/env python3
"""Build the release archives: Intel Mac download, source and media-tool source.

See docs/releasing.md. The port archive and media helpers are supplied on the command line;
nothing derived from a player's game data is ever included.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import stat
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.0.1"
PORT_NAME = "Undertale-PreProcess.zip"
PORT_SHA256 = "967ef86d9acc382bbcf62f033eecd5c25018f0eb0f874f65d3830bccac204b78"
# Documents copied into the Mac download: archive name -> repository path.
DOC_FILES = {"INSTALLATION.md": "docs/installation.md", "LICENSE.txt": "LICENSE",
             "THIRD_PARTY_NOTICES.txt": "THIRD_PARTY_NOTICES.txt"}
STORE_PAGE = ROOT / "packaging/store/page.md"
SOURCE_DIRS = ("ut2psp", "patches", "tools", "tests", "docs", "packaging", "scripts", ".github")
SOURCE_FILES = ("requirements.txt", "README.md", "CHANGELOG.md", "CONTRIBUTING.md", "LICENSE",
                "THIRD_PARTY_NOTICES.txt", "pyproject.toml")
FORBIDDEN = {"eboot.pbp", "data.psp", "data.psp.elf", "data.win", "game.ios",
             "game.unx", "game.droid", "undertale.iso", "icon1.pmf", "snd0.at3", "undertalepsp.zip",
             "butterscotch preprocessor.exe", "sounds.bin", "soundbnk.bin",
             "atlas.bin", "textures.bin", "clut4.bin", "clut8.bin"}
SKIP_DIRS = {"__pycache__", "local", ".venv", ".git", "build", "dist", "release"}
SKIP_SUFFIX = {".pyc", ".part", ".spec", ".hex", ".log", ".zip", ".iso", ".elf"}

def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()

def allowed(name):
    p = Path(name)
    return not (any(s in SKIP_DIRS for s in p.parts) or
                p.name == '.DS_Store' or
                p.name.lower() in FORBIDDEN or p.suffix.lower() in SKIP_SUFFIX)

def sources():
    result = []
    for name in SOURCE_FILES:
        result.append(ROOT / name)
    for name in SOURCE_DIRS:
        result.extend(p for p in (ROOT / name).rglob("*")
                      if p.is_file() and not p.is_symlink() and allowed(p.relative_to(ROOT)))
    return sorted(set(result))

def add_text(z, name, content, mode=0o644):
    zi = zipfile.ZipInfo(name, (2026, 11, 20, 0, 0, 0))
    zi.create_system = 3
    zi.external_attr = (stat.S_IFREG | mode) << 16
    z.writestr(zi, content.encode("utf-8"), zipfile.ZIP_DEFLATED)

def write_zip(path, files, texts):
    if path.exists():
        raise RuntimeError("Refusing to replace release file: " + str(path))
    part = path.with_suffix(".zip.part")
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            for arc, source in sorted(files.items()):
                if Path(arc).name.lower() in FORBIDDEN:
                    raise RuntimeError("Forbidden release content: " + arc)
                if source.is_symlink():
                    zi = zipfile.ZipInfo(arc, (2026, 11, 20, 0, 0, 0))
                    zi.create_system = 3
                    zi.external_attr = (stat.S_IFLNK | 0o777) << 16
                    z.writestr(zi, os.readlink(source).encode(), zipfile.ZIP_DEFLATED)
                else:
                    z.write(source, arc)
            for arc, value in sorted(texts.items()):
                content, mode = value if isinstance(value, tuple) else (value, 0o644)
                add_text(z, arc, content, mode)
        with zipfile.ZipFile(part) as z:
            if z.testzip():
                raise RuntimeError("Archive integrity failure")
            for name in z.namelist():
                if Path(name).name.lower() in FORBIDDEN:
                    raise RuntimeError("Forbidden release content: " + name)
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--version", default=VERSION)
    ap.add_argument("--build-dir", type=Path, default=ROOT / "build/dist/UT2PSP")
    ap.add_argument("--port", type=Path, required=True, help="PSP runtime and preprocessor archive (the supported v1.0.0 download)")
    ap.add_argument("--media-source", type=Path, required=True, help="directory of matching media source archives")
    ap.add_argument("--out", type=Path, help="output folder (default: release/<version>)")
    ap.add_argument("--selftest", choices=("passed", "blocked", "not-run"), default="not-run")
    args = ap.parse_args(argv)
    if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z._-]*", args.version):
        ap.error("invalid version")
    if sys.platform != "darwin" or platform.machine() != "x86_64":
        ap.error("this release recipe packages macOS Intel only; build other platforms separately")
    build = args.build_dir.resolve()
    if not args.port.is_file() or sha(args.port) != PORT_SHA256:
        ap.error("the port archive is not the supported v1.0.0 download (SHA-256 mismatch)")
    media_sources = sorted(args.media_source.glob("*.tar.*"))
    if not media_sources or not all((build / "media/bin" / n).is_file() for n in ("ffmpeg", "atracdenc")):
        ap.error("build both media helpers and provide their corresponding source")
    out = (args.out or ROOT / "release" / args.version).resolve()
    upload = out / "uploads"
    pages = out / "store"
    upload.mkdir(parents=True, exist_ok=True)
    pages.mkdir(parents=True, exist_ok=True)
    prefix = "UT2PSP-" + args.version
    mac_prefix = "UT2PSP-IntelMac"
    source = sources()
    code_digest = hashlib.sha256()
    for p in source:
        code_digest.update(str(p.relative_to(ROOT)).encode() + b"\0" + p.read_bytes())
    try:
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    except subprocess.CalledProcessError:
        revision = "unknown"
    manifest = dict(version=args.version, channel="preview" if "-preview" in args.version else "release",
                    platform="macOS Intel x86_64",
                    source_commit=revision, source_tree_sha256=code_digest.hexdigest(),
                    launcher_sha256=sha(ROOT / "packaging/Start.command"), selftest=args.selftest,
                    package_layout="Python 3.14 source with bundled media helpers",
                    upstream_port_sha256=PORT_SHA256,
                    tested_on="PSP-3000, firmware 6.61 with the ARK-5 cIPL (development build), Use Extra Memory set to Force MAX",
                    unverified=["physical PSP performance", "all routes", "Apple Silicon", "Windows", "Linux"])
    mt = json.dumps(manifest, indent=2) + "\n"
    texts = {mac_prefix + "/" + n: (ROOT / src).read_text() for n, src in DOC_FILES.items()}
    texts[mac_prefix + "/Start.command"] = (
        (ROOT / "packaging/Start.command").read_text(), 0o755)
    binaries = {mac_prefix + "/" + p.relative_to(ROOT).as_posix(): p for p in source
                if p.parent == ROOT / "ut2psp" or p == ROOT / "requirements.txt"}
    for p in (build / "media").rglob("*"):
        if p.is_file() and allowed(p.relative_to(build)):
            if p.is_symlink() and not p.resolve().is_relative_to(build):
                raise RuntimeError("External build symlink: " + str(p))
            binaries[mac_prefix + "/" + p.relative_to(build).as_posix()] = p
    binaries[mac_prefix + "/port/" + PORT_NAME] = args.port
    mac_zip = upload / (prefix + "-IntelMac.zip")
    write_zip(mac_zip, binaries, texts)
    source_zip = upload / (prefix + "-Source.zip")
    source_files = {prefix + "-Source/" + p.relative_to(ROOT).as_posix(): p for p in source}
    source_text = {prefix + "-Source/RELEASE_MANIFEST.json": mt}
    write_zip(source_zip, source_files, source_text)
    media_prefix = prefix + "-Media-Source/"
    media_zip = upload / (prefix + "-Media-Source.zip")
    media_files = {media_prefix + p.name: p for p in media_sources}
    for name in ("build_media_macos.sh", "media-tools.md"):
        media_files[media_prefix + name] = ROOT / "packaging" / name
    write_zip(media_zip, media_files, {})
    (pages / "page.md").write_text(STORE_PAGE.read_text())
    (pages / "CHANGELOG.md").write_text((ROOT / "CHANGELOG.md").read_text())
    (upload / "RELEASE_MANIFEST.json").write_text(mt)
    (upload / "SHA256SUMS.txt").write_text("".join(sha(p) + "  " + p.name + "\n" for p in (mac_zip, source_zip, media_zip)))
    print("Created " + str(mac_zip))
    print("Created " + str(source_zip))
    print("The download includes the original port archive; the player supplies their own Undertale.")

if __name__ == "__main__":
    main()
