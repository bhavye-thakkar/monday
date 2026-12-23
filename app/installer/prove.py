"""Does a built setup really work on a PC with nothing installed? Its files are taken out of the package (an administrative extract: nothing is installed or
registered) and run with a bare environment: only Windows on the PATH, an empty user folder. Every module and every DLL they load must come from the package or from
Windows. This PC can't be a clean one (Windows Home has no Sandbox), so what the processes loaded is the evidence.

    python installer/prove.py <Monday-….msi> [--parts ear]      --parts ear also downloads that part (268 MB: the owner's yes first) and reads a clip with it
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent)]
MUST_IMPORT = ["fastapi", "uvicorn", "pydantic", "httpx", "httpx2", "typesafe_sdk", "psutil", "requests", "yaml", "pypdf", "PIL.Image", "cryptography.fernet", "playwright.async_api",
               "greenlet", "mcp", "jsonschema", "anyio", "starlette", "win32api", "win32com.shell.shell", "win32cred", "win32gui", "pythoncom",
               "winrt.windows.media.control", "winrt.windows.media.ocr", "PySide6.QtWidgets", "clr", "ssl", "sqlite3", "ctypes", "asyncio"]
PORT, CORE_WAIT_S = 8797, 90
NO_WINDOW = 0x08000000
bad = []


def check(name, ok, got=""):
    print(("ok    " if ok else "FAIL  ") + name + (f": {got}" if got and not ok else ""), flush=True)
    bad.extend([] if ok else [name])


def loaded(pid):
    """Every program file a process has loaded, itself included."""
    import psutil
    try:
        return {Path(m.path) for m in psutil.Process(pid).memory_maps() if Path(m.path).suffix.lower() in (".dll", ".pyd", ".exe")}
    except psutil.Error:
        return set()


def scanners():
    """This PC's virus scanners: Windows loads their DLL into every program that runs scripts (AMSI), Monday or not."""
    import winreg as w
    out = set()
    try:
        with w.OpenKey(w.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\AMSI\Providers") as k:
            for i in range(w.QueryInfoKey(k)[0]):
                with w.OpenKey(w.HKEY_CLASSES_ROOT, rf"CLSID\{w.EnumKey(k, i)}\InprocServer32") as c:
                    out.add(os.path.expandvars(w.QueryValueEx(c, None)[0]).strip('"').lower())
    except OSError:
        pass
    return out


def main(msi):
    import psutil
    msi = Path(msi).resolve()
    with tempfile.TemporaryDirectory(prefix="prove-", dir=msi.parent, ignore_cleanup_errors=True) as d:
        at = Path(d)
        t = time.time()
        r = subprocess.run(["msiexec", "/a", str(msi), "/qn", f"TARGETDIR={at / 'x'}"])
        x = next((p.parents[2] for p in (at / "x").rglob("desktop.py") if p.parent.name == "core"), None)
        check(f"the package's files come out ({time.time() - t:.0f} s)", r.returncode == 0 and x is not None, r.returncode)
        if x is None:
            return
        win = os.environ["SystemRoot"]
        env = {k: os.environ[k] for k in ("SystemRoot", "SystemDrive", "ComSpec", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PATHEXT") if k in os.environ}
        env["PATH"] = f"{win}\\System32;{win}"
        for k in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
            env[k] = str(at / "home" / k)
            Path(env[k]).mkdir(parents=True)
        # MONDAY_DB: a Core under test has no say in what Windows starts (probes._startup_link_here); no microphone, camera or voice
        env |= {"MONDAY_PORT": str(PORT), "MONDAY_REMOTE_PORT": "8798", "MONDAY_DB": str(x / "app" / "data" / "prove.db"), "MONDAY_VAULT": str(at / "home" / "vault"),
                "MONDAY_MIC": "0", "MONDAY_CAMERA": "0", "MONDAY_SILENT": "1", "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8", "FREELLMAPI_DIR": str(at / "none")}
        ours = lambda p: Path(p).is_relative_to(x)  # noqa: E731
        scan = scanners()
        theirs = lambda p: str(p).lower().startswith(win.lower()) or str(p).lower() in scan  # noqa: E731
        run = lambda *a, exe=x / "python" / "python.exe", s=60: subprocess.run([str(exe), *a], cwd=x / "app", env=env, capture_output=True, text=True, encoding="utf-8",  # noqa: E731
                                                                               errors="replace", timeout=s, creationflags=NO_WINDOW)
        code = ("import json, sys, importlib, importlib.util\nimport core\nfrom core import qtkit\nout = {}\n"  # (qtkit: it puts pylib, where Qt is, on the path)
                f"for m in {MUST_IMPORT!r}:\n    try:\n        out[m] = importlib.util.find_spec(m).origin or '!'; importlib.import_module(m)\n"
                "    except Exception as e:\n        out[m] = f'! {type(e).__name__}: {e}'\n"
                "import psutil\nprint(json.dumps({'m': out, 'path': sys.path, 'bundled': core.BUNDLED, 'place': core.PLACE, 'dll': [m.path for m in psutil.Process().memory_maps()]}))")
        r = run("-s", "-c", code)
        try:
            got = json.loads(r.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            check("Monday's own Python starts", False, (r.stdout + r.stderr)[-600:])
            return
        wrong = {k: v for k, v in got["m"].items() if v not in ("built-in", "frozen") and (v.startswith("!") or not ours(v))}
        check(f"all {len(got['m'])} packages come from the setup", not wrong, wrong)
        check("it knows it runs on its own Python, in its own folder", got["bundled"] and Path(got["place"]) == x, (got["bundled"], got["place"]))
        out = [p for p in got["path"] if p and Path(p).is_absolute() and not ours(p) and not theirs(p)]  # (pythonnet adds Windows' own .NET folder)
        check("nothing outside is on its path", not out, out)
        dlls = {Path(p) for p in got["dll"] if p.lower().endswith((".dll", ".pyd", ".exe"))}
        out = [str(p) for p in dlls if not ours(p) and not theirs(p)]
        check(f"its {len(dlls)} program files are the setup's or Windows'", not out, out[:8])
        r = run("-s", "-c", "from core import desktop; print(desktop.monday_exe(gui=False)); print(desktop.monday_exe())")
        exe = [Path(p) for p in r.stdout.split("\n") if p.strip().lower().endswith("monday.exe")]
        check("it makes its own Monday.exe", len(exe) == 2 and all(p.is_file() and ours(p) for p in exe), (r.stdout + r.stderr)[-500:])
        if len(exe) != 2:
            return
        cfg = (exe[0].parent.parent / "pyvenv.cfg").read_text(encoding="utf-8")
        check("Monday.exe runs on that Python, the PC's own packages left out", str(x / "python").lower() in cfg.lower() and "packages = false" in cfg, cfg)
        r = run("-s", "-c", "import core\nfrom playwright.sync_api import sync_playwright\nwith sync_playwright() as p:\n    print(p.chromium.name)")
        check("the browser's driver starts and stops", r.stdout.strip() == "chromium", (r.stdout + r.stderr)[-500:])
        for m in ("core.parts", "core.update", "core.db", "core.qtparts"):  # (the last one draws a piece of the window with the setup's own Qt)
            r = run("-m", m, "--check", exe=exe[0])
            check(f"{m}'s own check passes in there", r.returncode == 0, (r.stdout + r.stderr)[-500:])
        log, t = open(at / "core.txt", "w", encoding="utf-8"), time.time()
        core = subprocess.Popen([str(exe[0]), "-m", "core"], cwd=x / "app", env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                creationflags=NO_WINDOW | 0x4000)
        base = f"http://127.0.0.1:{PORT}"

        def ask(path, body=None, **head):
            q = urllib.request.Request(base + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json", "Origin": base, **head})
            with urllib.request.urlopen(q, timeout=20) as a:
                return json.loads(a.read() or b"{}")
        try:
            hello = None
            while time.time() - t < CORE_WAIT_S and core.poll() is None and not hello:
                try:
                    hello = ask("/api/hello")
                except OSError:
                    time.sleep(.5)
            check(f"Monday answers, {time.time() - t:.0f} s after its first start", bool(hello), (at / "core.txt").read_text(encoding="utf-8", errors="replace")[-800:])
            if hello:
                rows = {p["key"]: p for p in ask("/api/parts")["parts"]}
                check("the optional parts are offered, none pretended", set(rows) == {"ear", "meetings", "natural", "camera"} and not any(p["here"] for p in rows.values()), rows)
                procs = [psutil.Process(core.pid), *psutil.Process(core.pid).children(recursive=True)]
                files = {f for p in procs for f in loaded(p.pid)}
                out = sorted(str(f) for f in files if not ours(f) and not theirs(f))
                check(f"its {len(files)} program files ({len(procs)} processes) are the setup's or Windows'", files and not out, out[:8])
                twice = [str(f) for f in files if theirs(f) and re.match(r"(msvcp140|vcruntime140|concrt140)", f.name.lower())]
                check("Microsoft's C++ runtime is the setup's own", not twice, twice)
                if "--parts" in sys.argv:
                    fetch(sys.argv[sys.argv.index("--parts") + 1], ask, x, exe[0], run)
                try:
                    ask("/api/shutdown", {"restart": False})
                except OSError:
                    pass
                try:
                    core.wait(20)
                except subprocess.TimeoutExpired:
                    pass
        finally:
            for p in ([psutil.Process(core.pid), *psutil.Process(core.pid).children(recursive=True)] if core.poll() is None else []):
                p.terminate()
            log.close()


def fetch(key, ask, x, exe, run):
    """The part fetched as the owner would, by a click; then the ear reads a clip that is on this PC."""
    token = (x / "app" / "data" / "window.token").read_text(encoding="utf-8").strip()
    ask(f"/api/parts/{key}/get", {}, **{"X-Monday-Window": token})
    t = time.time()
    while time.time() - t < 1800:
        row = next(p for p in ask("/api/parts")["parts"] if p["key"] == key)
        if row["state"] not in ("getting", "checking"):
            break
        time.sleep(2)
    check(f"{row['name']} is fetched ({time.time() - t:.0f} s)", row["here"], row)
    clip = next((HERE.parent / "data" / "test" / "ear").glob("*.wav"), None)
    if key == "ear" and row["here"] and clip:
        r = run("-m", "core.hear", "--wav", str(clip), "--reader", "whisper", exe=exe, s=180)
        check(f"it reads {clip.name}", r.returncode == 0 and bool(r.stdout.strip()), (r.stdout + r.stderr)[-500:])
        print(r.stdout[-400:])


if __name__ == "__main__":
    main(sys.argv[1])
    print("failed:", bad)
    sys.exit(bool(bad))
