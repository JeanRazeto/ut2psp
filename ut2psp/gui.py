"""One-click front end: a tiny local web page (stdlib only, works on macOS / Windows / Linux).

    python -m ut2psp.gui        # or the packaged app: it opens your browser

It finds Undertale and the Game Jolt release, builds the tuned PSP folder, and can
install it to a connected PSP. The conversion engine is ut2psp.cli.
"""
import contextlib
import hashlib
import io
import json
import os
import secrets
import shutil
import sys
import tempfile
import threading
import time
import traceback
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from . import cli, elfpatch, gamedata, portfetch, xmb

MAX_UPLOAD = 200 * 1024 * 1024


app_data_dir = portfetch.app_data_dir


def known_folder(name: str) -> Path:
    """Desktop/Documents/Downloads; on Windows ask the shell (OneDrive may redirect them)."""
    if sys.platform.startswith("win"):
        try:
            import ctypes
            from ctypes import wintypes
            guid = {"Desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
                    "Documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
                    "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}"}[name]
            class GUID(ctypes.Structure):
                _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]
            g = GUID()
            ctypes.windll.ole32.CLSIDFromString(ctypes.c_wchar_p(guid), ctypes.byref(g))
            out = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) == 0:
                return Path(out.value)
        except Exception:
            pass
    return Path.home() / name


def default_out_dir() -> Path:
    desk = known_folder("Desktop")
    return (desk if desk.is_dir() else Path.home()) / "Undertale-PSP"


def memory_cards():
    """Mounted volumes that look like a PSP memory card (have a PSP folder)."""
    roots = []
    try:
        if sys.platform == "darwin":
            roots = list(Path("/Volumes").glob("*"))
        elif sys.platform.startswith("win"):
            import ctypes
            k = ctypes.windll.kernel32
            old = k.SetErrorMode(0x8001)            # no "insert disk" dialogs
            try:
                for c in "DEFGHIJKLMNOPQRSTUVWXYZ":
                    if k.GetDriveTypeW(f"{c}:\\") == 2:   # DRIVE_REMOVABLE only (skips network/optical)
                        roots.append(Path(f"{c}:/"))
            finally:
                k.SetErrorMode(old)
        else:
            user = os.environ.get("USER", "")
            for base in (Path("/media") / user, Path("/run/media") / user, Path("/mnt")):
                if base.is_dir():
                    roots += list(base.iterdir())
    except OSError:
        pass
    out = []
    for r in roots:
        try:
            if not r.is_symlink() and (r / "PSP").is_dir():
                out.append(str(r))
        except OSError:
            pass
    return sorted(out)


def open_in_file_manager(path: Path):
    try:
        if sys.platform == "darwin":
            import subprocess; subprocess.Popen(["open", str(path)])
        elif sys.platform.startswith("win"):
            os.startfile(str(path))                       # noqa: S606
        else:
            import subprocess; subprocess.Popen(["xdg-open", str(path)])
        return True
    except Exception:
        return False


class KeepAwake:
    """Stop the computer sleeping during the 10-20 minute job (best effort)."""
    def __enter__(self):
        self.proc = None
        try:
            if sys.platform == "darwin":
                import subprocess
                self.proc = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
            elif sys.platform.startswith("win"):
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)   # CONTINUOUS | SYSTEM_REQUIRED
        except Exception:
            pass
        return self

    def __exit__(self, *a):
        try:
            if self.proc:
                self.proc.terminate()
            elif sys.platform.startswith("win"):
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        except Exception:
            pass


def inspect_port(path: Path):
    """Describe a GameJolt release (folder or zip) or return None."""
    try:
        if path.is_dir() and (path / "EBOOT.PBP").is_file():
            pbp = (path / "EBOOT.PBP").read_bytes()
            exe = any((path / "PSPreprocessor").glob("*.exe")) if (path / "PSPreprocessor").is_dir() else False
        elif path.is_file() and zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
                pb = [n for n in names if n.endswith("EBOOT.PBP")]
                if not pb:
                    return None
                pbp = z.read(pb[0])
                exe = any(n.lower().endswith(".exe") and "PSPreprocessor" in n for n in names)
        else:
            return None
    except (OSError, zipfile.BadZipFile):
        return None
    verified = hashlib.sha256(pbp).hexdigest() == elfpatch.KNOWN_PBP_SHA256
    return {"path": str(path), "has_preprocessor": bool(exe), "tuning_supported": verified,
            "bundled": path == cli.bundled_port()}


def detect_port(candidates):
    first = None
    for path in candidates:
        port = inspect_port(path)
        if port is None:
            continue
        if port["has_preprocessor"] and port["tuning_supported"]:
            return port
        if first is None:
            first = port
    return first


STAGES = ["Reading game data", "Converting graphics", "Building palettes", "Converting audio",
          "Packing audio", "Preparing EBOOT", "Installing"]


class Job:
    def __init__(self):
        self.lock = threading.Lock()
        self.state = "idle"        # idle | running | done | error
        self.lines = []
        self.stage = ""
        self.step = 0
        self.result = None
        self.started = 0.0

    def try_start(self):
        with self.lock:
            if self.state == "running":
                return False
            self.state, self.lines, self.stage, self.step, self.result = "running", [], "Starting", 0, None
            self.started = time.time()
            return True

    def write(self, text):
        with self.lock:
            for ln in text.splitlines():
                if ln.strip():
                    self.lines.append(ln.rstrip())
                    self._stage(ln)

    def flush(self):
        pass

    def finish(self, state, stage, result=None):
        with self.lock:
            self.state, self.stage, self.result = state, stage, result

    def _stage(self, ln):
        for key, label in (("Parsing", "Reading game data"), ("Loading texture", "Converting graphics"),
                           ("Creating CLUTs", "Building palettes"), ("Decoding", "Converting audio"),
                           ("audio:", "Converting audio"), ("SOUNDS.BIN", "Packing audio"),
                           ("Preparing tuned EBOOT", "Preparing EBOOT"), ("Preparing XMB", "Preparing EBOOT"),
                           ("Installing to", "Installing"), ("copy ", "Installing")):
            if key in ln:
                self.stage = label
                self.step = max(self.step, STAGES.index(label) + 1)

    def snapshot(self, since):
        with self.lock:
            return {"state": self.state, "stage": self.stage, "step": self.step, "steps": len(STAGES),
                    "elapsed": int(time.time() - self.started) if self.started else 0,
                    "lines": self.lines[since:], "next": len(self.lines), "result": self.result}


JOB = Job()
TOKEN = secrets.token_urlsafe(24)
SERVER = {"srv": None}


def check_out_dir(raw):
    """Return (Path, None) or (None, message). Must be absolute and writable."""
    raw = (raw or "").strip().strip('"')
    if not raw:
        return None, "Choose where to save your PSP build."
    out = Path(raw).expanduser()
    if not out.is_absolute():
        return None, "Enter the full path to a folder, such as /Users/you/Desktop/Undertale-PSP."
    try:
        out.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=out):
            pass
    except OSError as e:
        return None, f"Cannot write to {out}: {e.strerror or e}"
    return out, None


def install_result(out, selected, result):
    result.pop("install_warning", None)
    result.pop("card", None)
    cards = memory_cards()
    target = selected or (cards[0] if len(cards) == 1 else None)
    if target not in cards:
        if not cards:
            result["install_warning"] = "Connect the PSP and select Settings → USB Connection, then install again."
        elif selected:
            result["install_warning"] = "That PSP drive is no longer available. Reconnect it or choose another drive."
        else:
            result["install_warning"] = "Choose which PSP drive to use."
        return
    print(f"Installing to {target}")
    try:
        cli.cmd_install(SimpleNamespace(out=str(out), target=target, name=cli.GAME_DIRNAME))
    except (cli.UserError, OSError) as exc:
        result["install_warning"] = str(exc)
        return
    result["card"] = target


def run_job(opts, out):
    try:
        with contextlib.redirect_stdout(JOB), contextlib.redirect_stderr(JOB), KeepAwake():
            folder = out / cli.GAME_DIRNAME
            if opts.get("reuse"):
                problems = cli.verify_output(folder)
                if problems:
                    cli.die("Some files are missing from this build. " + ", ".join(problems))
            else:
                cli.cmd_setup(SimpleNamespace(out=str(out), game=opts.get("game"), port=opts.get("port"),
                                              swap_ox=bool(opts.get("swap_ox"))))
            result = {"folder": str(folder), "out": str(out)}
            if opts.get("install"):
                install_result(out, opts.get("card"), result)
        JOB.finish("done", "Finished", result)
    except (cli.UserError, gamedata.GameDataError) as exc:
        JOB.write(f"ERROR: {exc}")
        JOB.finish("error", "Build stopped", {"error": str(exc)})
    except BaseException:  # also catches SystemExit from the third-party preprocessor
        JOB.write("UNEXPECTED ERROR:\n" + traceback.format_exc())
        JOB.finish("error", "Build stopped", {"error": "The build stopped unexpectedly. Open the build log for details."})


def run_install(opts, result):
    try:
        with contextlib.redirect_stdout(JOB), contextlib.redirect_stderr(JOB), KeepAwake():
            install_result(Path(result["out"]), opts.get("card"), result)
    except Exception:
        JOB.write(traceback.format_exc())
        result["install_warning"] = "The USB copy stopped. Check the build log and try again."
    JOB.finish("done", "Finished", result)


PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>UT2PSP</title>
<style>
:root{--bg:#fafaf7;--fg:#1c1b19;--mut:#6b6a66;--card:#fff;--bd:#e3e1da;--acc:#c7451e;--ok:#2d7a3e;--err:#b3261e}
@media (prefers-color-scheme:dark){:root{--bg:#161614;--fg:#eceae4;--mut:#9a988f;--card:#1f1f1c;--bd:#33322e;--acc:#ec7a52;--ok:#6cc27e;--err:#f2867d}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.5 system-ui,sans-serif}
main{max-width:680px;margin:0 auto;padding:32px 16px 64px}h1{font-size:26px;margin:0 0 4px}p.sub{color:var(--mut);margin:0 0 24px}
.card{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:16px;margin:12px 0}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.grow{flex:1;min-width:200px}
.tag{font-size:13px;font-weight:600}.ok{color:var(--ok)}.err{color:var(--err)}.mut{color:var(--mut)}
input[type=text],select{width:100%;padding:9px 10px;border:1px solid var(--bd);border-radius:8px;background:var(--bg);color:var(--fg);font:inherit}
button{font:inherit;padding:9px 16px;border-radius:10px;border:1px solid var(--bd);background:var(--card);color:var(--fg);cursor:pointer}
button.go{background:var(--acc);border-color:var(--acc);color:#fff;font-weight:600;font-size:17px;width:100%;padding:12px}button:disabled{opacity:.5;cursor:default}
pre{background:var(--bg);border:1px solid var(--bd);border-radius:8px;padding:10px;max-height:260px;overflow:auto;font-size:12.5px;white-space:pre-wrap;margin:10px 0 0}
.bar{height:6px;background:var(--bd);border-radius:3px;overflow:hidden;margin-top:12px}.bar i{display:block;height:100%;width:40%;background:var(--acc);animation:s 1.4s infinite ease-in-out}
@keyframes s{0%{margin-left:-40%}100%{margin-left:100%}}label.chk{display:flex;gap:8px;align-items:flex-start;margin:8px 0}
small{color:var(--mut)}ol{margin:6px 0 0 18px;padding:0}
</style></head><body><main>
<h1>Undertale for PSP</h1><p class="sub">Prepare your Steam copy of Undertale for PSP.</p>

<div class="card"><div class="row"><div class="grow"><b>Your Steam copy</b><div id="g1" class="mut">Checking for Undertale&hellip;</div></div><button id="recheck1">Find Undertale</button></div>
<div id="gchange" style="display:none;margin-top:10px"><input type="text" id="gpath" placeholder="Folder that contains data.win / game.ios, or UNDERTALE.app"><small>Paste the path to UNDERTALE.app or the folder with your game files, then press Return.</small></div></div>

<div class="card" id="preprocessor" hidden>
<b>PSP runtime</b>
<p id="ppdl">Not found on this computer. UT2PSP will download it from Game Jolt (about 32 MB) when you press <b>Build PSP folder</b>.</p>
<p id="ppbad">A PSP runtime was found, but it is not the supported v1.0.0 release. Remove it, or unzip UT2PSP in Downloads and open <b>Start.command</b> from inside it, then check again.</p>
</div>

<div class="card"><b>Build settings</b>
<div style="margin:10px 0 4px"><label for="out">Save the UNDERTALE folder in</label></div><input type="text" id="out">
<div id="media" class="mut" style="margin-top:10px" hidden></div>
<div style="margin-top:10px"><b>PSP controls</b><br><small>Move with the D-pad. In battles, you can also use the analog stick. Cross confirms, Circle cancels, and Triangle opens the menu.</small></div>
<label class="chk"><input type="checkbox" id="swap"><span>Use Circle to confirm and Cross to cancel</span></label>
<label class="chk"><input type="checkbox" id="install"><span>Copy to my PSP as soon as the build finishes</span></label>
<div id="cardrow"><div class="row"><select id="card" class="grow" aria-label="PSP drive"><option value="">Use the connected PSP drive</option></select></div>
<small id="cardstatus">On your PSP, open Settings &rarr; USB Connection.</small></div></div>

<button class="go" id="go" disabled>Build PSP folder</button>
<p><button id="reuse" disabled>Use an existing build</button></p>
<div class="card" id="prog" style="display:none"><div class="row"><b id="stage">Starting</b><span class="mut" id="elapsed"></span></div><div class="bar" id="bar"><i></i></div>
<small>Leave this tab and Terminal open while UT2PSP works.</small><details><summary>Build log</summary><pre id="log"></pre></details><div id="res"></div></div>
<p><button id="quit">Quit UT2PSP</button></p>
</main>
<script>
const H={'X-UT-Token':"__TOKEN__",'Content-Type':'application/json'};
const $=id=>document.getElementById(id);let st={game:null,port:null},polling=false;
const e=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
async function api(p,o){try{const r=await fetch(p,Object.assign({headers:H},o||{}));return await r.json()}catch(x){lost();throw x}}
function lost(){$('stage').textContent='Connection lost';$('bar').style.display='none';$('res').innerHTML='<p class="err">This tab lost its connection to UT2PSP. Open Start.command again.</p>';$('prog').style.display='block'}
function portOk(){return !st.port||(st.port.has_preprocessor&&st.port.tuning_supported)}
function ready(){$('go').disabled=!(st.game&&st.game.ok&&portOk())||polling;$('reuse').disabled=polling||!$('out').value.trim()}
function showGame(g){st.game=g;$('g1').innerHTML=g.ok?'<span class="tag ok">Found</span> <span class="mut">'+e(g.folder)+'</span>':'<span class="tag err">Not found</span> <span class="mut">'+e(g.error||'')+'</span>';$('gchange').style.display=g.ok?'none':'block';ready()}
function showPort(p){
 st.port=p;
 const available=Boolean(p?.has_preprocessor&&p.tuning_supported);
 $('preprocessor').hidden=available;$('ppdl').hidden=Boolean(p);$('ppbad').hidden=!p;
 ready();
}
function setCards(cards){
 const select=$('card'), previous=select.value;
 const listed=Array.from(select.options).slice(1).map(option=>option.value);
 if(listed.join('\n')!==cards.join('\n')){
  while(select.options.length>1)select.remove(1);
  cards.forEach(path=>select.add(new Option(path,path)));
  if(cards.includes(previous))select.value=previous;
 }
 $('cardstatus').textContent=cards.length?(cards.length===1?'PSP connected.':'More than one PSP drive is connected. Choose one to install.'):
  'Connect your PSP and select Settings → USB Connection.';
}
async function detect(game){
 const d=await api('/api/detect'+(game?'?game='+encodeURIComponent(game):''));
 showGame(d.game);showPort(d.port);if(!$('out').value)$('out').value=d.out;setCards(d.cards);ready();
 $('media').hidden=d.video&&d.audio;
 $('media').textContent=d.video?'The PSP menu preview needs atracdenc to play music.':'The PSP menu preview needs FFmpeg.';
}
async function init(){const s=await api('/api/status?since=0');if(s.state!=='idle'){$('prog').style.display='block';$('log').textContent='';render(s);if(s.state==='running'){polling=true;setTimeout(()=>poll(s.next),1500)}}await detect()}
$('recheck1').onclick=()=>detect($('gpath').value);
setInterval(async()=>{try{
 const response=await fetch('/api/cards',{headers:H});
 if(response.ok)setCards((await response.json()).cards);
}catch(_){}},2500);
$('gpath').addEventListener('keydown',ev=>{if(ev.key==='Enter')detect($('gpath').value)});
async function startJob(endpoint, body){
 polling=true;ready();$('prog').style.display='block';$('res').innerHTML='';$('log').textContent='';$('bar').style.display='block';
 const reply=await api(endpoint,{method:'POST',body:JSON.stringify(body)});
 if(reply.error){
  polling=false;$('bar').style.display='none';$('res').innerHTML='<span class="err">'+e(reply.error)+'</span>';ready();return;
 }
 poll(0);
}
$('go').onclick=()=>startJob('/api/start',{out:$('out').value,swap_ox:$('swap').checked,
 install:$('install').checked,card:$('card').value,game:st.game.folder,port:st.port?st.port.path:null});
$('out').oninput=ready;
$('reuse').onclick=()=>startJob('/api/start',{out:$('out').value,reuse:true});
function render(s){$('stage').textContent=s.stage;const m=Math.floor(s.elapsed/60);$('elapsed').textContent=s.elapsed?m+'m '+(s.elapsed%60)+'s':'';
 if(s.lines.length){const l=$('log');l.textContent+=s.lines.join('\n')+'\n';l.scrollTop=l.scrollHeight}
 if(s.state==='running'){$('bar').style.display='block'}else{$('bar').style.display='none'}
 if(s.state==='done'){
  const r=s.result;
  $('res').innerHTML='<p class="ok"><b>Your PSP build is ready.</b></p><p><code>'+e(r.folder)+'</code>'+
    (r.card?'<br>Installed on '+e(r.card)+'. Eject the drive before unplugging.':'<br>Copy the UNDERTALE folder into <code>PSP/GAME</code> or click Install to PSP.')+'</p>'+
    (r.install_warning?'<p class="err">'+e(r.install_warning)+'</p>':'')+
    '<p>On ARK, set <b>Use Extra Memory</b> to <b>Force MAX</b> (or <b>Forced</b>) before playing. A black screen for a few seconds at startup is normal.</p><div class="row"><button id="openf">Show in Finder</button><button id="installnow">Install to PSP</button></div>';
  $('openf').onclick=()=>api('/api/open',{method:'POST',body:'{}'});
  $('installnow').onclick=()=>startJob('/api/install',{card:$('card').value});
 }
 if(s.state==='error')$('res').innerHTML='<p class="err">'+e(s.result?.error||'The build stopped. Open the build log for details.')+'</p>';
}
async function poll(n){polling=true;ready();const s=await api('/api/status?since='+n);render(s);
 if(s.state==='running'){setTimeout(()=>poll(s.next),1500);return}polling=false;ready()}
$('quit').onclick=async()=>{try{await fetch('/api/quit',{method:'POST',headers:H,body:'{}'})}catch(x){}document.body.innerHTML='<main><h1>UT2PSP has closed.</h1><p>You can close this tab.</p></main>'};
init();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "ut2psp"

    def log_message(self, *a):
        pass

    def _host_ok(self):
        host = (self.headers.get("Host") or "")
        return host in (f"127.0.0.1:{self.server.server_address[1]}", f"localhost:{self.server.server_address[1]}")

    def _json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(b)

    def _authed(self):
        return self._host_ok() and secrets.compare_digest(self.headers.get("X-UT-Token", ""), TOKEN)

    def _length(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        return n if 0 <= n <= MAX_UPLOAD else None

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/" and self._host_ok():
            b = PAGE.replace("__TOKEN__", TOKEN).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                             "style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'; "
                             "frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(b)
            return
        if not self._authed():
            return self._json({"error": "forbidden"}, 403)
        q = parse_qs(u.query)
        if u.path == "/api/detect":
            manual = (q.get("game") or [None])[0]
            try:
                g = gamedata.locate_game(manual)
                game = {"ok": True, "folder": str(g.root), "source": g.source}
            except gamedata.GameDataError as e:
                game = {"ok": False, "error": str(e).splitlines()[0]}
            up = app_data_dir() / "port.zip"
            port = detect_port([*cli.default_port_candidates(), up])
            return self._json({"game": game, "port": port, "out": str(default_out_dir()), "cards": memory_cards(),
                               "video": bool(xmb.tool("ffmpeg")), "audio": bool(xmb.tool("atracdenc"))})
        if u.path == "/api/cards":
            return self._json({"cards": memory_cards()})
        if u.path == "/api/status":
            try:
                since = int((q.get("since") or ["0"])[0])
            except ValueError:
                since = 0
            return self._json(JOB.snapshot(max(0, since)))
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        if not self._authed():
            return self._json({"error": "forbidden"}, 403)
        n = self._length()
        if n is None:
            return self._json({"error": "bad request"}, 400)
        u = urlparse(self.path)
        if u.path == "/api/upload":
            if n <= 0:
                return self._json({"path": None})
            dst = app_data_dir() / "port.zip"
            tmp = dst.with_suffix(".part")
            try:
                with open(tmp, "wb") as f:
                    left = n
                    while left:
                        chunk = self.rfile.read(min(1 << 20, left))
                        if not chunk:
                            break
                        f.write(chunk)
                        left -= len(chunk)
                info = inspect_port(tmp)
                if not info:
                    tmp.unlink(missing_ok=True)
                    return self._json({"path": None})
                tmp.replace(dst)
            except OSError as e:
                return self._json({"error": f"Could not save the port ZIP: {e.strerror or e}"})
            info["path"] = str(dst)
            return self._json(info)
        raw = self.rfile.read(n) if n else b"{}"
        if u.path in ("/api/start", "/api/install"):
            try:
                opts = json.loads(raw or b"{}")
                assert isinstance(opts, dict)
            except (ValueError, AssertionError):
                return self._json({"error": "bad request"}, 400)
            if u.path == "/api/install":
                snapshot = JOB.snapshot(0)
                result = snapshot["result"]
                if snapshot["state"] != "done" or not result:
                    return self._json({"error": "Build the PSP folder first."})
                if not JOB.try_start():
                    return self._json({"error": "A job is already running."})
                threading.Thread(target=run_install, args=(opts, result.copy()), daemon=True).start()
                return self._json({"ok": True})
            out, err = check_out_dir(opts.get("out"))
            if err:
                return self._json({"error": err})
            if not JOB.try_start():
                return self._json({"error": "A conversion is already running."})
            threading.Thread(target=run_job, args=(opts, out), daemon=True).start()
            return self._json({"ok": True})
        if u.path == "/api/open":
            res = JOB.result or {}
            target = Path(res["out"]) if res.get("out") else None
            return self._json({"ok": bool(target and open_in_file_manager(target))})
        if u.path == "/api/quit":
            self._json({"ok": True})
            threading.Thread(target=SERVER["srv"].shutdown, daemon=True).start()
            return
        self._json({"error": "not found"}, 404)


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    SERVER["srv"] = srv
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    print(f"UT2PSP is running.\nIf your browser does not open, go to:  {url}\n"
          "Keep this window open while it works. Press Ctrl+C or use the Quit button to stop.", flush=True)
    if not webbrowser.open(url):
        print("(Could not open a browser automatically - copy the address above into one.)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
