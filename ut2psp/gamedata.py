"""Find and validate the user's Undertale install (read-only; never writes to it)."""
import os
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

STEAM_APPID = "391540"
DATA_NAMES = ("data.win", "game.ios", "game.unx", "game.droid")
REQUIRED_CHUNKS = ("GEN8", "SPRT", "TPAG", "CODE", "TXTR", "AUDO", "SOND", "FONT", "OBJT", "ROOM")
SUPPORTED_BYTECODE = (16,)  # Undertale 1.08 (GameMaker: Studio 1.4.x)


class GameDataError(Exception):
    """User-facing error with an actionable message."""


@dataclass
class GameInfo:
    root: Path                      # directory holding the data file + external audio
    data_file: Path
    credits: Path | None
    ogg_files: list = field(default_factory=list)
    bytecode: int = 0
    game_name: str = ""
    display_name: str = ""
    chunks: dict = field(default_factory=dict)
    source: str = ""


def _windows_steam_paths():
    out = []
    try:
        import winreg
        for hive, key, val in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                               (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
                               (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath")):
            try:
                with winreg.OpenKey(hive, key) as k:
                    out.append(Path(winreg.QueryValueEx(k, val)[0]))
            except OSError:
                pass
    except ImportError:
        pass
    return out


def steam_roots():
    home = Path.home()
    cands = [home / "Library/Application Support/Steam",   # macOS
             home / ".steam/steam", home / ".local/share/Steam",  # Linux
             home / ".var/app/com.valvesoftware.Steam/.local/share/Steam",  # Linux Flatpak
             Path("C:/Program Files (x86)/Steam"), Path("C:/Program Files/Steam")] + _windows_steam_paths()
    return [c for c in cands if c.is_dir()]


def other_store_candidates():
    """Non-Steam installs (GOG etc.) - only used when no Steam copy is found."""
    return [Path(p) for p in ("C:/GOG Games/Undertale", "C:/Program Files (x86)/GOG Galaxy/Games/Undertale",
                              "C:/Program Files/GOG Galaxy/Games/Undertale") if Path(p).is_dir()]


def steam_libraries():
    libs = []
    for root in steam_roots():
        libs.append(root)
        vdf = root / "steamapps/libraryfolders.vdf"
        if vdf.is_file():
            for m in re.finditer(r'"path"\s+"([^"]+)"', vdf.read_text("utf-8", "replace")):
                libs.append(Path(m.group(1).replace("\\\\", "\\")))
    seen, out = set(), []
    for p in libs:
        if str(p) not in seen:
            seen.add(str(p))
            out.append(p)
    return out


def find_steam_install():
    """Return the Undertale install dir (Steam's `common/Undertale`) or None."""
    for lib in steam_libraries():
        manifest = lib / f"steamapps/appmanifest_{STEAM_APPID}.acf"
        common = lib / "steamapps/common"
        m = re.search(r'"installdir"\s+"([^"]+)"', manifest.read_text("utf-8", "replace")) if manifest.is_file() else None
        for name in ([m.group(1)] if m else []) + ["Undertale", "UNDERTALE"]:
            d = common / name
            if d.is_dir():
                return d
    return None


def _resolve_root(path: Path) -> Path:
    """Accept an install dir, a .app bundle, a Resources dir, or a dir with the data file."""
    path = Path(str(path).strip().strip('"').strip("'")).expanduser()   # "Copy as path" adds quotes
    if not path.exists():
        raise GameDataError(f"Path does not exist: {path}")
    cands = [path, path / "Contents/Resources", path / "assets"]   # assets/ = Linux Steam layout
    cands += sorted(path.glob("*.app/Contents/Resources"))
    for c in cands:
        for n in DATA_NAMES:
            for f in (c.iterdir() if c.is_dir() else []):
                if f.is_file() and f.name.lower() == n:
                    return c
    raise GameDataError(
        f"No Undertale data file ({' / '.join(DATA_NAMES)}) found in {path}.\n"
        "Point --game at the Steam folder (…/steamapps/common/Undertale), the UNDERTALE.app bundle, "
        "or the folder that contains data.win / game.ios.")


def read_gen8(data_path: Path):
    """Parse enough of FORM/GEN8 to identify the build. Raises GameDataError if not a GM data file."""
    with open(data_path, "rb") as f:
        head = f.read(8)
        if head[:4] != b"FORM":
            raise GameDataError(f"{data_path.name} is not a GameMaker data file (no FORM header).")
        (total,) = struct.unpack("<I", head[4:])
        size = os.path.getsize(data_path)
        if total + 8 != size:
            raise GameDataError(
                f"{data_path.name} is truncated or modified (header says {total + 8} bytes, file is {size}). "
                "Verify the game files in Steam and try again.")
        chunks, pos = {}, 8
        while pos < size:
            f.seek(pos)
            h = f.read(8)
            if len(h) < 8:
                break
            name = h[:4].decode("ascii", "replace")
            (ln,) = struct.unpack("<I", h[4:])
            chunks[name] = (pos, ln)
            pos += 8 + ln
        missing = [c for c in REQUIRED_CHUNKS if c not in chunks]
        if missing:
            raise GameDataError(f"{data_path.name} is missing chunks {missing}; not a full Undertale data file.")
        gpos, glen = chunks["GEN8"]
        f.seek(gpos + 8)
        g = f.read(glen)

        def cstr(ptr):
            f.seek(ptr)
            buf = f.read(256)
            return buf.split(b"\0")[0].decode("utf-8", "replace")

        bytecode = g[1]
        name = cstr(struct.unpack("<I", g[40:44])[0]) if len(g) >= 44 else ""
        # offsets per GEN8 layout: ... GameID(4) GUID(16) Name(4)
        display = ""
        return bytecode, name, display, chunks


def inspect_game(path: Path, source="manual") -> GameInfo:
    root = _resolve_root(path)
    data_file = next(f for f in root.iterdir() if f.is_file() and f.name.lower() in DATA_NAMES)
    bytecode, name, display, chunks = read_gen8(data_file)
    if bytecode not in SUPPORTED_BYTECODE:
        raise GameDataError(
            f"Unsupported GameMaker bytecode version {bytecode} in {data_file.name} "
            f"(the PSP port is built for {SUPPORTED_BYTECODE}). Use the unmodified Steam v1.08 files.")
    credits = next((f for f in root.iterdir() if f.name.lower() == "credits.txt"), None)
    ogg = sorted(f for f in root.iterdir() if f.is_file() and f.suffix.lower() in (".ogg", ".wav"))
    return GameInfo(root=root, data_file=data_file, credits=credits, ogg_files=ogg,
                    bytecode=bytecode, game_name=name, display_name=display, chunks=chunks, source=source)


def locate_game(manual: str | None) -> GameInfo:
    if manual:
        return inspect_game(Path(manual), "manual")
    steam = find_steam_install()
    if not steam:
        for c in other_store_candidates():
            try:
                return inspect_game(c, "other store")
            except GameDataError:
                pass
    if not steam:
        raise GameDataError(
            "Could not find a Steam install of Undertale (app 391540).\n"
            "Pass the location explicitly: ut2psp convert --game '/path/to/Undertale'")
    return inspect_game(steam, "steam")


def _chunk_pos(d: bytes, name: bytes) -> int:
    """Offset of a top-level FORM chunk's data (walks chunk headers; never matches bytes inside other chunks)."""
    pos = 8
    while pos + 8 <= len(d):
        ln = struct.unpack("<I", d[pos + 4:pos + 8])[0]
        if d[pos:pos + 4] == name:
            return pos + 8
        pos += 8 + ln
    raise GameDataError(f"chunk {name.decode()} not found in the data file")


def _sond_entries(d: bytes):
    """Yield (name, flags, file, audio_id) for every SOND entry (bytecode 16 layout:
    name, flags, type, file, effects, volume, pitch, group, audioID)."""
    pos = _chunk_pos(d, b"SOND")
    (n,) = struct.unpack("<I", d[pos:pos + 4])
    offs = struct.unpack("<%dI" % n, d[pos + 4:pos + 4 + 4 * n])

    def cs(p):
        return d[p:d.index(b"\0", p)].decode("utf-8", "replace")

    for o in offs:
        (flags,) = struct.unpack("<I", d[o + 4:o + 8])
        (aid,) = struct.unpack("<i", d[o + 32:o + 36])
        yield (cs(struct.unpack("<I", d[o:o + 4])[0]), flags,
               cs(struct.unpack("<I", d[o + 12:o + 16])[0]), aid)


def _audo_blob(d: bytes, audio_id: int):
    pos = _chunk_pos(d, b"AUDO")
    (n,) = struct.unpack("<I", d[pos:pos + 4])
    if not 0 <= audio_id < n:
        return None
    (q,) = struct.unpack("<I", d[pos + 4 + 4 * audio_id:pos + 8 + 4 * audio_id])
    (ln,) = struct.unpack("<I", d[q:q + 4])
    return d[q + 4:q + 4 + ln]


def all_audo_blobs(d: bytes):
    """Yield every blob stored in AUDO (for pre-converting audio in parallel)."""
    pos = _chunk_pos(d, b"AUDO")
    (n,) = struct.unpack("<I", d[pos:pos + 4])
    for i in range(n):
        b = _audo_blob(d, i)
        if b:
            yield bytes(b)


def expected_external_audio(data_path: Path):
    """[(file name, audio_id)] for sounds the preprocessor will look up as external files
    (it only tests flag bit 0 = 'embedded')."""
    d = Path(data_path).read_bytes()
    return [(fn, aid) for _n, flags, fn, aid in _sond_entries(d) if not flags & 1]


def resolve_external_audio(info: "GameInfo"):
    """Map expected file names to bytes, matching case-insensitively (macOS ships e.g.
    mus_bgflamea.ogg where the data asks for mus_bgflameA.ogg).

    Some sounds (snd_fall2, snd_flameloop, snd_heavydamage, snd_buzzing; flags 0x66) are stored
    as Ogg inside AUDO but are not flagged 'embedded', so the stock preprocessor looks for files
    that do not exist and leaves them silent. For those, the AUDO blob is supplied under the
    expected name. Returns (dict, missing_list, from_audo_list)."""
    d = info.data_file.read_bytes()
    by_lower = {p.name.lower(): p for p in info.ogg_files}
    ext, missing, from_audo = {}, [], []
    for name, aid in expected_external_audio(info.data_file):
        p = by_lower.get(name.lower())
        if p is not None:
            ext[name] = p.read_bytes()
            continue
        blob = _audo_blob(d, aid)
        if blob and blob[:4] in (b"OggS", b"RIFF"):
            ext[name] = bytes(blob)
            from_audo.append(name)
        else:
            missing.append(name)
    return ext, missing, from_audo
