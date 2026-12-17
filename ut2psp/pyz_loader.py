"""Load the `butterscotch` conversion package out of the user's own
"Butterscotch Preprocessor.exe" (a PyInstaller bundle) at run time.

Nothing is extracted to disk and nothing from the exe is redistributed: the
bytecode is read from the user's copy, in memory, on the user's machine.
Requires the same CPython minor version the exe was built with (3.14).
"""
import importlib.abc
import importlib.util
import marshal
import struct
import sys
import types
import zlib
from pathlib import Path

_COOKIE_MAGIC = b"MEI\x0c\x0b\x0a\x0b\x0e"
EXPECTED_PYVER = 314


class ExeFormatError(RuntimeError):
    pass


def _read_carchive(data: bytes):
    pos = data.rfind(_COOKIE_MAGIC)
    if pos < 0:
        raise ExeFormatError("not a PyInstaller executable (cookie not found)")
    pkglen, tocpos, toclen, pyver = struct.unpack("!IIII", data[pos + 8:pos + 24])
    start = pos + 88 - pkglen
    toc = data[start + tocpos:start + tocpos + toclen]
    entries = {}
    i = 0
    while i < len(toc):
        (esz,) = struct.unpack("!I", toc[i:i + 4])
        off, clen, ulen, flag, typ = struct.unpack("!IIIBc", toc[i + 4:i + 18])
        name = toc[i + 18:i + esz].split(b"\0")[0].decode("utf-8", "replace")
        blob = data[start + off:start + off + clen]
        entries[name] = (typ.decode(), flag, blob)
        i += esz
    return pyver, entries


def _entry_bytes(entry):
    _typ, flag, blob = entry
    return zlib.decompress(blob) if flag else blob


class _PyzFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def __init__(self, toc, pyz, prefix):
        self.toc, self.pyz, self.prefix = toc, pyz, prefix

    def find_spec(self, fullname, path=None, target=None):
        if fullname != self.prefix and not fullname.startswith(self.prefix + "."):
            return None
        ent = self.toc.get(fullname)
        if ent is None:
            return None
        return importlib.util.spec_from_loader(fullname, self, is_package=ent[0] == 1)

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        typ, pos, ln = self.toc[module.__name__]
        code = marshal.loads(zlib.decompress(self.pyz[pos:pos + ln]))
        if typ == 1:
            module.__path__ = []
        exec(code, module.__dict__)


class PreprocessorExe:
    """Handle to the user's preprocessor exe: exposes `butterscotch` + GUI constants."""

    def __init__(self, exe_path):
        data = Path(exe_path).read_bytes()
        pyver, entries = _read_carchive(data)
        if pyver != EXPECTED_PYVER or sys.version_info[:2] != (3, 14):
            raise ExeFormatError(
                f"exe targets CPython {pyver / 100:.2f}; running {sys.version_info.major}."
                f"{sys.version_info.minor}. Use the bundled venv (Python 3.14).")
        pyz = _entry_bytes(entries["PYZ.pyz"])
        if pyz[:4] != b"PYZ\0":
            raise ExeFormatError("bad PYZ archive")
        (tocpos,) = struct.unpack("!I", pyz[8:12])
        self.toc = {n: v for n, v in marshal.loads(pyz[tocpos:])}
        if "butterscotch.pipeline" not in self.toc:
            raise ExeFormatError("exe does not contain the butterscotch package")
        self._gui_code = marshal.loads(_entry_bytes(entries["butterscotch_gui"]))
        finder = _PyzFinder(self.toc, pyz, "butterscotch")
        sys.meta_path.insert(0, finder)
        self._finder = finder
        import butterscotch  # noqa: F401
        self.pkg = sys.modules["butterscotch"]

    def gui_constants(self):
        """Run the GUI script's top level (tkinter stubbed) to harvest constants."""
        stub = types.ModuleType("tkinter")
        for n in ("ttk", "filedialog", "messagebox", "scrolledtext"):
            sys.modules.setdefault("tkinter." + n, types.ModuleType("tkinter." + n))
            setattr(stub, n, sys.modules["tkinter." + n])
        stub.Tk = stub.Frame = stub.StringVar = stub.BooleanVar = object
        saved = {k: sys.modules.get(k) for k in ("tkinter",)}
        sys.modules["tkinter"] = stub
        g = {"__name__": "butterscotch_gui_harvest", "__file__": "butterscotch_gui.py"}
        try:
            exec(self._gui_code, g)
        finally:
            if saved["tkinter"] is None:
                sys.modules.pop("tkinter", None)
            else:
                sys.modules["tkinter"] = saved["tkinter"]
        return g
