"""ut2psp: native macOS converter / installer for Undertale PSP.

    ut2psp detect
    ut2psp convert [--game PATH] [--port PATH] [--out DIR] [--swap-ox]
    ut2psp install  --target /Volumes/MEMORYCARD [--out DIR]
"""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

from . import audio as audio_stage
from . import gamedata
from . import elfpatch, portfetch, xmb
from .audio_bank import validate_audio_bank
from .gamedata import GameDataError
from .pyz_loader import ExeFormatError, PreprocessorExe

OUTPUT_FILES = ["ATLAS.BIN", "CLUT4.BIN", "CLUT8.BIN", "CONFIG.JSN", "credits.txt", "data.win",
                "linearfilter.txt", "SOUNDBNK.BIN", "SOUNDS.BIN", "TEXTURES.BIN", "EBOOT.PBP"]
DEFAULT_OUT = Path("out")
DEFAULT_AUDIO = "lookahead"
GAME_DIRNAME = "UNDERTALE"
CONTROL_LAYOUTS = ("psp3000", "psp3000-circle", "original")


def configure_controls(config, layout, debug_overlay=False):
    if layout == "original" and not debug_overlay:
        return config
    settings = json.loads(config)
    if layout != "original":
        # The v1.0.0 runner dispatches per button, so each key must be unique.
        circle_confirm = layout == "psp3000-circle"
        settings["controllerMappings"] = {
            "16": 38, "32": 39, "64": 40, "128": 37,  # D-pad → arrows
            "16384": 88 if circle_confirm else 90,     # Cross → X or Z
            "8192": 90 if circle_confirm else 88,      # Circle → Z or X
            "4096": 67, "1": 27,                      # Triangle → C, Select → Esc
        }
    if debug_overlay:
        settings["debugOverlayEnabled"] = True
    return json.dumps(settings, separators=(",", ":"))


KNOWN_EXE_SHA256 = {"6ba01dea6c8980e78cfe4c5b2b211c13a957e42b1c64e86b21a9363f2c03b65a"}   # GameJolt release v1.0.0 preprocessor (code from it is executed in memory)
PORT_ARCHIVE = "Undertale-PreProcess.zip"


def _atomic_write(path: Path, data: bytes):
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)


class UserError(Exception):
    """A problem the user can fix; the message is shown as-is (CLI prints it, GUI displays it)."""


def die(msg, code=1):
    raise UserError(str(msg))


# ---- port release (EBOOT.PBP + PSPreprocessor/) ------------------------------------------------
def bundled_port():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / "port" / PORT_ARCHIVE
    path = Path(__file__).resolve().parent.parent / "port" / PORT_ARCHIVE
    return path if path.is_file() else None


def default_port_candidates():
    """Likely places for the GameJolt release (folder or zip)."""
    here = Path.cwd()
    names = ("undertalepsp", "UndertalePSP", "undertale_psp")
    bundled = bundled_port()
    cands = [bundled] if bundled else []
    cands.append(portfetch.cached_path())
    for base in (here, here.parent, Path.home() / "Downloads", Path.home() / "Desktop", Path.home() / "Documents"):
        for n in names:
            cands += [base / n, base / f"{n}.zip"]
        if base.is_dir():
            try:
                cands += sorted(p for p in base.iterdir()
                                if p.suffix.lower() == ".zip" and "undertale" in p.name.lower() and "psp" in p.name.lower())
            except OSError:
                pass
    seen, out = set(), []
    for c in cands:
        if str(c) not in seen:
            seen.add(str(c)); out.append(c)
    return out


def _port_root(base: Path):
    for root in [base] + sorted(p for p in base.iterdir() if p.is_dir()):
        if (root / "EBOOT.PBP").is_file():
            return root
    return None


def locate_port(manual):
    """Return (dir containing EBOOT.PBP and PSPreprocessor/, tempdir-or-None). Unreadable or unrelated
    candidates are skipped, never fatal."""
    cands = [Path(manual).expanduser()] if manual else default_port_candidates()
    for c in cands:
        try:
            if c.is_dir() and _port_root(c):
                return _port_root(c), None
            if c.is_file() and c.suffix.lower() == ".zip":
                with zipfile.ZipFile(c) as z:
                    names = z.namelist()
                    if not any(n.endswith("EBOOT.PBP") for n in names):
                        continue
                    if any(n.startswith("/") or ".." in Path(n).parts for n in names):
                        continue                                   # zip-slip: skip, do not trust
                    tmp = Path(tempfile.mkdtemp(prefix="ut2psp-port-"))
                    z.extractall(tmp)
                root = _port_root(tmp)
                if root:
                    return root, tmp
                shutil.rmtree(tmp, ignore_errors=True)
        except (OSError, zipfile.BadZipFile):
            continue
    if not manual and not os.environ.get("UT2PSP_NO_DOWNLOAD"):
        try:
            return locate_port(str(portfetch.download(print)))
        except portfetch.FetchError as exc:
            die(exc)
    die("Could not find the GameJolt release (EBOOT.PBP + PSPreprocessor/).\n"
        "Download it from https://gamejolt.com/games/undertale_psp/1069252 and keep the zip in Downloads, "
        "or point to it explicitly.")


def find_exe(port: Path):
    exes = [p for p in (port / "PSPreprocessor").glob("*.exe")] if (port / "PSPreprocessor").is_dir() else []
    if not exes:
        die(f"No preprocessor .exe in {port / 'PSPreprocessor'}")
    return exes[0]


# ---- commands ----------------------------------------------------------------------------------
def cmd_detect(a):
    try:
        g = gamedata.locate_game(a.game)
    except GameDataError as e:
        die(e)
    print(f"source:    {g.source}")
    print(f"folder:    {g.root}")
    print(f"data file: {g.data_file.name} ({g.data_file.stat().st_size:,} bytes), bytecode v{g.bytecode}, "
          f"name {g.game_name!r}")
    print(f"credits:   {g.credits.name if g.credits else 'MISSING'}")
    print(f"audio:     {len(g.ogg_files)} external .ogg/.wav files")
    print(f"chunks:    {', '.join(g.chunks)}")
    return 0


def cmd_convert(a):
    try:
        g = gamedata.locate_game(a.game)
    except GameDataError as e:
        die(e)
    if g.credits is None:
        die(f"credits.txt not found next to {g.data_file.name} in {g.root}")
    port, tmp = locate_port(a.port)
    audio_context = ExitStack()
    try:
        exe = find_exe(port)
        if not getattr(a, "allow_unknown_exe", False) and hashlib.sha256(exe.read_bytes()).hexdigest() not in KNOWN_EXE_SHA256:
            die(f"{exe.name} is not the verified v1.0.0 preprocessor, and this tool runs code from it. "
                "If you trust this download, run the command line with --allow-unknown-exe.")
        try:
            pre = PreprocessorExe(exe)
        except ExeFormatError as e:
            die(e)
        import butterscotch.pipeline as pipeline
        import butterscotch.replacements as replacements
        consts = pre.gui_constants()
        final = Path(a.out).expanduser() / GAME_DIRNAME
        if final.exists() and any(final.iterdir()) and not (a.force or a.audio_only):
            die(f"{final} already exists and is not empty (use --force to rebuild).")
        # full builds are assembled in a scratch folder and swapped in only after verification, so a crash
        # can never leave a SOUNDBNK.BIN from one build next to a SOUNDS.BIN from another
        out = final if a.audio_only else final.with_name(".UNDERTALE.building")
        if not a.audio_only:
            shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True, exist_ok=True)

        t_start = time.time()

        def log(m):
            e = int(time.time() - t_start)
            print(f"[{e // 60:02d}:{e % 60:02d}] {m}", flush=True)

        log(f"Game:   {g.data_file} ({g.source})")
        log(f"Runner: {port / 'EBOOT.PBP'}")
        repl_dir = port / "PSPreprocessor/replacement"
        repl = replacements.load_replacements(str(repl_dir), log=log)
        ext, missing, from_audo = gamedata.resolve_external_audio(g)
        log(f"External audio: {len(ext) - len(from_audo)} files matched, "
            f"{len(from_audo)} recovered from the data file ({', '.join(from_audo) or '-'}), {len(missing)} missing")
        if missing:
            log("  WARNING: no file in the install for: " + ", ".join(missing) +
                " (these sounds will be silent unless Windows data is used)")
        summary = None
        if a.audio in ("balanced", "lookahead"):
            import os as _os
            import butterscotch.audio as audio_mod
            prof = audio_stage.AudioProfile(gain_db=a.gain_db, music_ceiling_db=a.music_ceiling_db,
                                            music_lookahead=a.audio == "lookahead")
            music = {hashlib.sha1(b).digest() for n, b in ext.items()
                     if n.lower().startswith("mus_") and not n.lower().startswith("mus_sfx")}
            blobs = {}
            for b in list(ext.values()) + list(gamedata.all_audo_blobs(g.data_file.read_bytes())):
                dg = hashlib.sha1(b).digest()
                blobs.setdefault(dg, (b, dg in music))
            cache = audio_stage.precompute(blobs, prof, max(1, min(8, (_os.cpu_count() or 2) - 1)), log)
            summary = audio_context.enter_context(audio_stage.install(audio_mod, ext, prof, log, cache))
        if a.audio_only:
            import butterscotch.data_win as data_win
            if not (out / "TEXTURES.BIN").is_file():
                die(f"--audio-only needs a previous full build in {out}")
            dw = data_win.parse(g.data_file.read_bytes())
            soundbnk, blob = pipeline._build_audio_bins(dw, ext, log)
            problems = validate_audio_bank(soundbnk, len(blob))
            if problems:
                die("audio verification failed:\n  " + "\n  ".join(problems))
            _atomic_write(out / "SOUNDS.BIN", blob)          # payload first, index last
            _atomic_write(out / "SOUNDBNK.BIN", soundbnk)
            if summary:
                summary()
            print(f"\nOK: rebuilt SOUNDBNK.BIN + SOUNDS.BIN ({len(blob):,} audio bytes) in {out}")
            return 0
        t0 = time.time()
        res = pipeline.process_data_win(g.data_file.read_bytes(), log=log, replacements=repl,
                                        external_audio_files=ext)
        log(f"Converted in {time.time() - t0:.0f}s: {res.game_name}")
        for name, blob in (("CLUT4.BIN", res.clut4_bin), ("CLUT8.BIN", res.clut8_bin),
                           ("TEXTURES.BIN", res.textures_bin), ("ATLAS.BIN", res.atlas_bin),
                           ("SOUNDBNK.BIN", res.soundbnk_bin), ("SOUNDS.BIN", res.sounds_bin)):
            (out / name).write_bytes(blob)
        cfg = consts["CONFIG_JSN_SWAPPED"] if a.swap_ox else consts["CONFIG_JSN_DEFAULT"]
        layout = getattr(a, "controls", "psp3000")
        if a.swap_ox and layout == "psp3000":
            layout = "psp3000-circle"
        cfg = configure_controls(cfg, layout, a.debug_overlay)
        (out / "CONFIG.JSN").write_text(cfg, encoding="utf-8", newline="")
        (out / "linearfilter.txt").write_text(consts["LINEARFILTER_TXT"], encoding="utf-8", newline="\n")
        shutil.copy2(g.credits, out / "credits.txt")
        shutil.copy2(g.data_file, out / "data.win")   # runner reads the stock data file directly
        shutil.copy2(port / "EBOOT.PBP", out / "EBOOT.PBP")
        if summary:
            summary()
        problems = verify_output(out)
        if problems:
            die("output verification failed:\n  " + "\n  ".join(problems))
        shutil.rmtree(final, ignore_errors=True)
        out.rename(final)
        out = final
        print(f"\nOK: {out}")
        for n in OUTPUT_FILES:
            print(f"  {n:18s}{(out / n).stat().st_size:>14,}")
        print("\nNext: ut2psp install --target /Volumes/<your PSP memory card>")
        return 0
    finally:
        audio_context.close()
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def verify_output(out: Path):
    bad = []
    for n in OUTPUT_FILES:
        f = out / n
        if not f.is_file():
            bad.append(f"missing {n}")
        elif f.stat().st_size == 0:
            bad.append(f"empty {n}")
    if not bad:
        if (out / "EBOOT.PBP").read_bytes()[:4] != b"\0PBP":
            bad.append("EBOOT.PBP is not a PBP file")
        try:
            json.loads((out / "CONFIG.JSN").read_text("utf-8"))
        except ValueError as e:
            bad.append(f"CONFIG.JSN invalid JSON: {e}")
        bad.extend(validate_audio_bank((out / "SOUNDBNK.BIN").read_bytes(),
                                       (out / "SOUNDS.BIN").stat().st_size))
    return bad


def find_psp_game_dir(target: Path):
    t = target.expanduser()
    if not t.is_dir():
        die(f"{t} is not a mounted directory. Insert the memory card (or enable USB mode) and check /Volumes.")
    if t.name.upper() == "GAME" and t.parent.name.upper() == "PSP":
        return t
    if (t / "PSP").is_dir():
        return t / "PSP/GAME"
    die(f"{t} has no PSP/ folder - is this a PSP memory card? Format it from the PSP "
        "(Settings > System Settings > Format Memory Stick) or create PSP/GAME manually.")


def cmd_install(a):
    src = Path(a.out).expanduser() / GAME_DIRNAME
    problems = verify_output(src) if src.is_dir() else ["not built yet - run `ut2psp convert` first"]
    if problems:
        die("\n".join(problems))
    game_dir = find_psp_game_dir(Path(a.target))
    if a.name in ("", ".", "..") or any(c in a.name for c in "/\\:"):
        die("The PSP folder name must be a single folder name.")
    dst = game_dir / a.name
    for stale in ("butterscotch", "BCOTCH"):   # runner probes these (case-insensitively) before its own folder
        sd = game_dir / stale
        if sd.name.lower() != a.name.lower() and any(f.name.lower() == "data.win" for f in (sd.iterdir() if sd.is_dir() else [])):
            print(f"WARNING: {sd} contains a data.win. The runner checks butterscotch/Butterscotch/BCOTCH "
                  f"BEFORE its own folder, so that older copy would load instead of {a.name}. "
                  f"Remove or rename it.", file=sys.stderr)
    game_dir.mkdir(parents=True, exist_ok=True)
    if dst.resolve() == src.resolve():
        die("The source is already at the selected PSP location.")
    if dst.is_symlink() or (dst.exists() and not dst.is_dir()):
        die(f"Cannot install over {dst}. Choose a different destination.")
    if dst.is_dir() and all((dst / name).is_file() and
            _sha(dst / name) == _sha(src / name) for name in OUTPUT_FILES):
        print(f"Already installed at {dst}. Eject the card before unplugging.")
        return 0
    try:
        with tempfile.TemporaryDirectory(prefix=".ut2psp-install-", dir=game_dir.parent) as work:
            work = Path(work)
            staged = work / GAME_DIRNAME
            staged.mkdir()
            assets = {name.casefold() for name in OUTPUT_FILES}
            if dst.is_dir():
                ignore_metadata = shutil.ignore_patterns(".DS_Store", "._*")
                for item in dst.iterdir():
                    if item.name.casefold() in assets or ignore_metadata(dst, [item.name]):
                        continue
                    if item.is_dir():
                        shutil.copytree(item, staged / item.name, ignore=ignore_metadata)
                    else:
                        shutil.copyfile(item, staged / item.name)
            for name in OUTPUT_FILES:
                print(f"copy {name} ...", flush=True)
                shutil.copyfile(src / name, staged / name)
                if _sha(src / name) != _sha(staged / name):
                    die(f"Checksum mismatch after copying {name}. Try reconnecting the PSP.")
            bad = verify_output(staged)
            if bad:
                die("Installed copy failed verification:\n  " + "\n  ".join(bad))
            if not dst.exists():
                staged.rename(dst)
            else:
                # Keep the backup outside GAME so a USB disconnect cannot cause data loss.
                backup = Path(tempfile.mkdtemp(prefix="UT2PSP-backup-", dir=game_dir.parent))
                previous = backup / dst.name
                try:
                    dst.rename(previous)
                    staged.rename(dst)
                except OSError:
                    if previous.exists() and not dst.exists():
                        previous.rename(dst)
                    backup.rmdir()
                    raise
                print(f"Previous PSP folder backed up at {previous}")
    except OSError as exc:
        die(f"Could not install to {dst}: {exc}")
    print(f"\nInstalled to {dst}. Eject the card from your computer before removing it.")
    return 0


def cmd_folder(a):
    from .folderboot import tuned_pbp

    src = Path(a.out).expanduser() / GAME_DIRNAME
    problems = verify_output(src)
    if problems:
        die("Cannot prepare the converted game folder:\n  " + "\n  ".join(problems))
    dest = Path(a.dest).expanduser() / GAME_DIRNAME
    if dest.exists() or dest.is_symlink():
        die(f"{dest} already exists. Choose another destination to preserve the existing folder and saves.")
    try:
        pbp = tuned_pbp((src / "EBOOT.PBP").read_bytes())
        if getattr(a, "xmb", False):
            pbp = _preview_pbp(pbp, getattr(a, "game", None))
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".ut2psp-folder-", dir=dest.parent) as tmp:
            staging = Path(tmp) / GAME_DIRNAME
            staging.mkdir()
            for name in OUTPUT_FILES:
                if name == "EBOOT.PBP":
                    (staging / name).write_bytes(pbp)
                else:
                    shutil.copyfile(src / name, staging / name)
            problems = verify_output(staging)
            if problems:
                die("Folder verification failed:\n  " + "\n  ".join(problems))
            staging.rename(dest)
    except (OSError, elfpatch.PatchError) as e:
        die(f"Could not prepare the tuned EBOOT folder: {e}")
    print(f"OK: {dest}\nCopy this UNDERTALE folder into PSP/GAME on your Memory Stick.")
    return 0


def _preview_pbp(pbp, game_path, *, audio_mode=xmb.DEFAULT_AUDIO_MODE):
    try:
        game = gamedata.locate_game(game_path)
        return xmb.with_preview(pbp, *xmb.build_preview(game, audio_mode=audio_mode))
    except (xmb.PreviewError, GameDataError, OSError, ValueError) as exc:
        print(f"XMB preview skipped. {exc}")
        return pbp


def cmd_preview(a):
    folder = Path(a.out).expanduser() / GAME_DIRNAME
    problems = verify_output(folder)
    if problems:
        die("Cannot update the XMB preview:\n  " + "\n  ".join(problems))
    path = folder / "EBOOT.PBP"
    original = path.read_bytes()
    updated = _preview_pbp(original, a.game, audio_mode=getattr(a, "xmb_audio", xmb.DEFAULT_AUDIO_MODE))
    if updated != original:
        _atomic_write(path, updated)
        print(f"Updated XMB media in {path}")
    return 0


def cmd_setup(a):
    out = Path(a.out).expanduser().resolve()
    dest = out / GAME_DIRNAME
    if dest.exists() or dest.is_symlink():
        die(f"{dest} already exists. Choose a new output folder, or install the existing build.")
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ut2psp-convert-", dir=out) as scratch:
        options = SimpleNamespace(game=a.game, port=a.port, out=scratch, swap_ox=a.swap_ox,
                                  force=False, audio=DEFAULT_AUDIO, gain_db=0.0, music_ceiling_db=None,
                                  debug_overlay=False, audio_only=False)
        cmd_convert(options)
        print("Preparing tuned EBOOT ...")
        cmd_folder(SimpleNamespace(out=scratch, dest=out, xmb=True, game=a.game))
    return 0


def cmd_selftest(a):
    """Check that the bundled libraries work (used to verify packaged builds)."""
    import io
    import numpy as np
    import soundfile as sf
    from PIL import Image
    buf = io.BytesIO()
    sf.write(buf, (np.sin(np.arange(44100) / 20) * 0.5).astype("float32"), 44100, format="OGG", subtype="VORBIS")
    buf.seek(0)
    pcm, sr = sf.read(buf, dtype="float32", always_2d=True)
    assert sr == 44100 and len(pcm) > 40000, "Ogg Vorbis decode failed"
    img = Image.new("RGBA", (4, 4), (1, 2, 3, 255)); b = io.BytesIO(); img.save(b, "PNG")
    assert Image.open(io.BytesIO(b.getvalue())).getpixel((0, 0)) == (1, 2, 3, 255)
    print(f"selftest OK: python {sys.version.split()[0]}, numpy {np.__version__}, soundfile {sf.__version__}, "
          f"libsndfile {sf.__libsndfile_version__}, Pillow {Image.__version__}")
    return 0


def _sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ut2psp", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("detect", help="find the Steam Undertale install and validate it")
    d.add_argument("--game")
    d.set_defaults(fn=cmd_detect)
    c = sub.add_parser("convert", help="produce the PSP game folder")
    c.add_argument("--game", help="Steam folder, UNDERTALE.app, or folder with data.win/game.ios")
    c.add_argument("--port", help="GameJolt release folder or zip (EBOOT.PBP + PSPreprocessor/)")
    c.add_argument("--out", default=str(DEFAULT_OUT))
    c.add_argument("--swap-ox", action="store_true", help="swap Circle/Cross mapping (CONFIG.JSN)")
    c.add_argument("--controls", choices=CONTROL_LAYOUTS, default="psp3000",
                   help="PSP layout (default: Cross confirm, Triangle menu, Select for Escape)")
    c.add_argument("--force", action="store_true")
    c.add_argument("--allow-unknown-exe", action="store_true",
                   help="run code from a preprocessor exe other than the verified v1.0.0 one (at your own risk)")
    c.add_argument("--audio", choices=["balanced", "lookahead", "original"], default=DEFAULT_AUDIO,
                   help="Lookahead improves music encoding (default). Balanced uses the earlier "
                        "filtered encoder. Original uses stock preprocessor audio.")
    c.add_argument("--gain-db", type=float, default=0.0, help="gain applied to all sounds in dB (default 0 = original level)")
    c.add_argument("--music-ceiling-db", type=float, default=None,
                   help="optional: max RMS dBFS for music tracks; louder ones are pulled down (off by default)")
    c.add_argument("--debug-overlay", action="store_true",
                   help="write debugOverlayEnabled=true to CONFIG.JSN (on-screen runner stats; "
                        "PPSSPP numbers are not PSP hardware numbers)")
    c.add_argument("--audio-only", action="store_true",
                   help="rebuild SOUNDS.BIN and SOUNDBNK.BIN in an existing --out folder")
    c.set_defaults(fn=cmd_convert)
    i = sub.add_parser("install", help="copy the built folder to a PSP memory card")
    i.add_argument("--target", required=True, help="card mount point (e.g. /Volumes/PSP) or its PSP/GAME dir")
    i.add_argument("--out", default=str(DEFAULT_OUT))
    i.add_argument("--name", default=GAME_DIRNAME, help="folder name under PSP/GAME")
    i.set_defaults(fn=cmd_install)
    f = sub.add_parser("folder", help="prepare a native EBOOT folder with tuned audio and analog movement in battles")
    f.add_argument("--out", default=str(DEFAULT_OUT), help="parent of the converted UNDERTALE source folder")
    f.add_argument("--dest", required=True, help="parent directory for the new UNDERTALE folder")
    f.add_argument("--xmb", action="store_true", help="add preview media from the original game")
    f.add_argument("--game", help="original Undertale install, if not autodetected")
    f.set_defaults(fn=cmd_folder)
    p = sub.add_parser("preview", help="update XMB media in an already built folder")
    p.add_argument("--out", default=str(DEFAULT_OUT))
    p.add_argument("--game", help="original Undertale install, if not autodetected")
    p.add_argument("--xmb-audio", choices=tuple(xmb.ATRAC3_MODES), default=xmb.DEFAULT_AUDIO_MODE,
                   help="ATRAC3 preview audio mode (default lp2 at 132 kbps, lp4 at 66 kbps)")
    p.set_defaults(fn=cmd_preview)
    s = sub.add_parser("setup", help="convert and prepare the tuned EBOOT folder in one step")
    s.add_argument("--out", default=str(DEFAULT_OUT))
    s.add_argument("--game", help="original Undertale install, if not autodetected")
    s.add_argument("--port", help="Game Jolt port ZIP or extracted folder")
    s.add_argument("--swap-ox", action="store_true", help="use Circle to confirm")
    s.set_defaults(fn=cmd_setup)
    t = sub.add_parser("selftest", help="check bundled libraries")
    t.set_defaults(fn=cmd_selftest)
    a = ap.parse_args(argv)
    try:
        return a.fn(a)
    except (UserError, GameDataError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
