"""Real readings only. Anything Monday cannot measure is None, which the UIs render as N/A.

- system metrics (psutil, nvidia-smi, the foreground window)
- worker/component health (Hermes, Claude Code, Codex, Ollama, Graphify, ...)
- Graphify cache state per project
- git-based change detection for projects
"""
import asyncio
import faulthandler
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import psutil

from . import BUNDLED

HOME = Path.home()
LOCAL = Path(os.environ.get("LOCALAPPDATA", HOME / "AppData" / "Local"))
ROAMING = Path(os.environ.get("APPDATA", HOME / "AppData" / "Roaming"))
ROOT = Path(__file__).resolve().parent.parent
SCREEN_ENGINE = "deepseek_harness"  # the engine that is Monday's agent for screen tasks (workers.ScreenAgent; Hermes before 2026-11-23)
OLLAMA = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
if not OLLAMA.startswith("http"):
    OLLAMA = "http://" + OLLAMA
# Ollama's cloud models that its free usage credits cover (ollama.com, the owner's list, 2026-10-15), in the order chat tries them.
# Named here because a server that can't read its models folder lists none of them (/api/tags empty, 2026-10-15..23: the junction, see
# ollama_env) yet still answers them from ollama.com; a signed-out Ollama says so in each answer's error. ponytail: a fixed list; the
# owner's "use <model>" reaches any other.
OLLAMA_CLOUD = ("gpt-oss:120b-cloud", "gpt-oss:20b-cloud", "gemma4:31b-cloud", "nemotron-3-super:cloud", "nemotron-3-nano:30b-cloud",
                "nemotron-3-ultra:cloud")

# Never inherited by worker processes:
# - a parent Claude Code session's variables (the worker would wait for host-supplied auth), and
# - Monday's own secrets (the Jev key belongs to Monday Core, not to agents that can run shell commands).
_STRIP_ENV = re.compile(r"^(CLAUDE_CODE_|CLAUDECODE$|CLAUDE_AGENT_SDK_VERSION$|CLAUDE_PID$|TYPESAFE_|JEV_)")
# - AI providers' and paid services' keys set in Windows' own environment (2026-12-05, after OpenMausBot giving each engine only its own):
#   an agent runs shell commands and tests it wrote, so a key another provider's would reach it. Each agent keeps its own (OWN_KEYS); a
#   console the owner works in keeps everything. Monday's own keys live in Monday\.env and never enter Core's environment.
#   ponytail: names only (…_API_KEY, …_AUTHTOKEN, Hugging Face's); a key under another name passes. Add a name here when one turns up.
_KEY_ENV = re.compile(r"(_API_KEY|_AUTHTOKEN)$|^(ANTHROPIC_AUTH_TOKEN|HF_TOKEN|HUGGING_FACE_HUB_TOKEN)$", re.I)
OWN_KEYS = {  # the keys each agent may sign in with, when the owner set one in Windows' environment
    "claude": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"), "codex": ("OPENAI_API_KEY", "CODEX_API_KEY"),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"), "agy": ("GEMINI_API_KEY", "GOOGLE_API_KEY"), "grok": ("XAI_API_KEY",),
    "kilo": ("KILO_API_KEY",), "harness": ("OLLAMA_API_KEY", "KILO_API_KEY", "FREELLMAPI_API_KEY"),  # (monday-acp.patch.yml's apiKeyEnv)
    # the built-in ACP engines (2026-12-08): Droid may sign in with its key; Kimi Code on its own sign-in, no API key (a
    # stray one would move them from the owner's plan to pay-as-you-go: OpenMausBot's transformEnv)
    "droid": ("FACTORY_API_KEY",), "kimi": (),
}


def refresh_path(read=None):
    """PATH as Windows has it now (the user's and the machine's, from the registry): its folders this process doesn't have yet are added,
    so a CLI an installer just put on PATH is found without restarting Monday (2026-12-08, Phase 4; OpenMausBot's env-path.ts). read: a
    stand-in for the registry (the self-check). -> the folders added."""
    def registry():
        import winreg
        out = []
        for hive, sub in ((winreg.HKEY_CURRENT_USER, "Environment"),
                          (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
            try:
                with winreg.OpenKey(hive, sub) as k:
                    out.append(str(winreg.QueryValueEx(k, "Path")[0]))
            except OSError:
                pass
        return out
    if read is None and sys.platform != "win32":
        return []
    norm = lambda p: os.path.normcase(os.path.normpath(p.strip()))  # noqa: E731
    have, new = {norm(p) for p in os.environ.get("PATH", "").split(os.pathsep) if p.strip()}, []
    for raw in (read or registry)():
        for p in os.path.expandvars(raw).split(os.pathsep):
            if p.strip() and norm(p) not in have:
                have.add(norm(p))
                new.append(p.strip())
    if new:
        os.environ["PATH"] = os.pathsep.join([os.environ.get("PATH", "").rstrip(os.pathsep)] + new)
    return new


def worker_env(owner=False, keep=()):
    """A child's environment, Claude Code's own variables taken out, and providers' keys too except `keep` (the agent's own, OWN_KEYS).
    MONDAY_WORKER marks Monday's workers, which Claude Code's hooks for the owner's own sessions leave alone (core/agent_hooks.py);
    owner=True: a console the owner works in themselves (no mark, every key kept)."""
    keep = {k.upper() for k in keep}
    ours = {"OPENBLAS_NUM_THREADS", "MONDAY_BLAS_CAP"} if os.environ.get("MONDAY_BLAS_CAP") else ()  # core/__init__.py's cap, not the owner's
    return {**{k: v for k, v in os.environ.items()
               if k not in ours and not _STRIP_ENV.match(k) and (owner or not _KEY_ENV.search(k) or k.upper() in keep)},
            **({} if owner else {"MONDAY_WORKER": "1"})}


TERMINALS = (("gnome-terminal", ("--",)), ("konsole", ("-e",)), ("xfce4-terminal", ("-x",)), ("x-terminal-emulator", ("-e",)),
             ("xterm", ("-e",)))  # Linux: the first of these found opens it


def console_argv(argv, cwd, platform=None, which=shutil.which):
    """The command that opens a visible terminal running argv in cwd, left open afterwards for the owner to read and type in: Windows a new
    console (cmd /k), macOS Terminal, Linux the first terminal app found. ValueError when there is none."""
    import shlex
    platform, argv = platform or sys.platform, [str(a) for a in argv]
    if platform == "win32":
        return ["cmd.exe", "/k", *argv]
    line = f"cd {shlex.quote(str(cwd))} && {shlex.join(argv)}"
    if platform == "darwin":
        script = line.replace("\\", "\\\\").replace('"', '\\"')
        return ["osascript", "-e", f'tell application "Terminal" to do script "{script}"', "-e", 'tell application "Terminal" to activate']
    for name, flag in TERMINALS:
        exe = which(name)
        if exe:
            return [exe, *flag, "bash", "-lc", f"{line}; exec bash"]
    raise ValueError("No terminal app was found to open it in (gnome-terminal, konsole, xfce4-terminal or xterm).")


def console(argv, cwd, env=None):
    """console_argv, started."""
    import subprocess
    cmd = console_argv(argv, cwd)
    if sys.platform == "win32":
        return subprocess.Popen(cmd, creationflags=subprocess.CREATE_NEW_CONSOLE, env=env, cwd=cwd)
    return subprocess.Popen(cmd, env=env, cwd=cwd, start_new_session=True)


# -- executables -------------------------------------------------------------
def _version_key(p: Path):
    return tuple(int(x) for x in re.findall(r"\d+", p.name)) or (0,)


def _unshim(path):
    """npm/uv .cmd shims mangle arguments; resolve to the real .exe they launch when we can."""
    if path and path.lower().endswith(".cmd"):
        try:
            text = Path(path).read_text(errors="ignore")
            for exe in re.findall(r'"([^"%]+\.exe)"', text):
                if Path(exe).exists():
                    return exe
        except OSError:
            pass
    return path


def claude_bundles():
    """Where the desktop app keeps its bundled CLI. The app is an MSIX package, so its %APPDATA%\\Claude is redirected
    into the package's own storage: only processes started from inside the app (e.g. its Code tab) see the first path;
    everything else, such as Start Monday.cmd, finds it under Packages\\Claude_*."""
    return [ROAMING / "Claude" / "claude-code", *LOCAL.glob("Packages/Claude_*/LocalCache/Roaming/Claude/claude-code")]


def claude_exe():
    # The npm `claude.cmd` shim only launches this same file (and forwards at most 9 arguments), so it's no fallback.
    versions = [d for b in claude_bundles() for d in b.glob("*") if (d / "claude.exe").exists()]
    if versions:
        return str(max(versions, key=_version_key) / "claude.exe")
    exe = shutil.which("claude")  # a standalone install (e.g. the native installer's claude.exe)
    return exe if exe and exe.lower().endswith(".exe") else None


def claude_version(exe, printed=""):
    """The CLI's version: the desktop app's bundle names it in the folder (...\\claude-code\\2.0.37\\claude.exe); a standalone claude.exe
    says it itself (`claude --version` prints "2.1.0 (Claude Code)": `printed`). None when neither does."""
    m = re.search(r"claude-code[\\/](\d+(?:\.\d+)+)", exe or "") or re.search(r"(\d+\.\d+(?:\.\d+)?)", printed or "")
    return m.group(1) if m else None


def ollama_exe():
    exe = shutil.which("ollama") or LOCAL / "Programs" / "Ollama" / "ollama.exe"
    return str(exe) if Path(exe).exists() else None


def ollama_env(env=None, home=None):
    """The environment `ollama serve` gets: a worker's, with Ollama's models folder named by its real path when the default one is reached
    through a link. Ollama 0.40 on Windows resolves each model's manifest with Go's filepath.EvalSymlinks, which fails through a directory
    junction ("The system cannot find the path specified"): on this PC %USERPROFILE%\\.ollama is a junction to E:\\ollama\\data\\dot-ollama,
    and from 2026-10-15 (0.40) to 2026-10-23 Ollama found none of the five models downloaded here (only the cloud ones answered, from
    ollama.com): no local model, so no chat without the internet. The owner's own OLLAMA_MODELS, when set, is left as it is."""
    env = dict(worker_env() if env is None else env)
    if not env.get("OLLAMA_MODELS"):
        models = Path(home or HOME) / ".ollama" / "models"
        real = Path(os.path.realpath(models))
        if real != models and real.is_dir():
            env["OLLAMA_MODELS"] = str(real)
    return env


def ollama_lost(models=None):
    """What to do when Ollama lists no model of this PC though some are downloaded (their manifests are on disk): its app's own Model location, which wins
    over OLLAMA_MODELS, goes through a folder link it can't follow (ollama_env; 2026-12-21: 11 models gone, unseen for a day). None when none is there."""
    d = Path(models or os.environ.get("OLLAMA_MODELS") or HOME / ".ollama" / "models")
    n = sum(1 for p in (d / "manifests").rglob("*") if p.is_file())
    return (f"Ollama can't read the {n} model{'s' * (n != 1)} downloaded to this PC, so nothing answers offline. In Ollama's Settings, set Model location to "
            f"{os.path.realpath(d)}, then restart Ollama.") if n else None


def start_ollama():
    """`ollama serve`, hidden and detached so it keeps running like the tray app's own server would (its log:
    %LOCALAPPDATA%\\Ollama\\monday_serve.log), with its models folder's real path (ollama_env). Returns the pid, or None when there's no
    local Ollama to start."""
    import subprocess
    exe = ollama_exe()
    if not exe or not re.match(r"https?://(127\.0\.0\.1|localhost)(:|$)", OLLAMA):
        return None
    (LOCAL / "Ollama").mkdir(parents=True, exist_ok=True)
    # CREATE_NO_WINDOW, not DETACHED_PROCESS: a detached `ollama serve` has no console, so each console program it
    # starts (its model runner, llama-server.exe) got a new, visible one: a terminal window popped up on the owner's
    # desktop (seen 2026-09-28). A hidden console is inherited by the runners, so nothing shows.
    win = sys.platform == "win32"  # macOS / Linux: no console to hide; its own session, so Monday stopping doesn't take it along
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP if win else 0
    with open(LOCAL / "Ollama" / "monday_serve.log", "ab") as log:
        # Break away from a job that owns Monday (a supervisor that kills its tree on stop); a job that forbids it: stay.
        for extra in (subprocess.CREATE_BREAKAWAY_FROM_JOB, 0) if win else (0,):
            try:
                return subprocess.Popen([exe, "serve"], stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                        creationflags=flags | extra, env=ollama_env(), cwd=str(HOME), start_new_session=not win).pid
            except OSError:
                if not extra:
                    raise


FREELLMAPI_DIR = Path(os.environ.get("FREELLMAPI_DIR") or r"E:\freellmapi")  # the owner's FreeLLMAPI router (2026-11-21)
FREELLMAPI_LOG = LOCAL / "FreeLLMAPI" / "monday_serve.log"


def start_freellmapi():
    """The owner's FreeLLMAPI router as its own start-freellmapi.cmd runs it (node server\\dist\\index.js in its folder), hidden and detached
    like `ollama serve` (log: FREELLMAPI_LOG) -> its pid, or None when it isn't built here or there's no Node to run it."""
    import subprocess
    entry = FREELLMAPI_DIR / "server" / "dist" / "index.js"
    node = next((str(n) for n in (Path(r"E:\node.exe"),) if n.exists()), None) or shutil.which("node")
    if not entry.exists() or not node:
        return None
    FREELLMAPI_LOG.parent.mkdir(parents=True, exist_ok=True)
    win = sys.platform == "win32"
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP if win else 0
    with open(FREELLMAPI_LOG, "ab") as log:
        for extra in (subprocess.CREATE_BREAKAWAY_FROM_JOB, 0) if win else (0,):  # (outlives Monday, as the router's own window did)
            try:
                return subprocess.Popen([node, str(entry)], stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, cwd=str(FREELLMAPI_DIR),
                                        creationflags=flags | extra, start_new_session=not win).pid
            except OSError:
                if not extra:
                    raise


_tls = None


def tls():
    """httpx's own TLS context, built once and passed as `verify=` to every client. Each `httpx.AsyncClient()` otherwise builds
    its own, which takes ~240 ms on this PC (it loads the certificate bundle), inside the event loop. Until 2026-10-05 every
    Ollama health check, chat call and provider call did: everything queued behind it, and during warm-up Jev's 2.5 s budget
    ran out there (measured: 240 ms a client, 0.06 ms with this). A plain-HTTP question to Monday itself says verify=False instead: there is
    no certificate to look at. Every httpx client and call in core/ says one or the other (this module's self-check looks)."""
    global _tls
    if _tls is None:
        _tls = httpx.create_ssl_context()
    return _tls


CLAUDE_LOGIN_S = 600  # `claude auth status` starts a program of 176 MB (0.2 s of the processor): asked this often, and at once when its sign-in file changed (2026-12-27: every minute before)
OLLAMA_LIST_S = 300  # its list of models is asked anew this often, "is it there?" in between by its version: a list opens every model's files (5,920 file operations, 0.3 s of the
# processor; 2026-12-27, memory full after the PC woke: 2 to over 14 s, each one given up going on inside it), and Monday asked for one every 15 s
OLLAMA_PATIENT_S = 30  # how long its answer may take where nobody waits for a reply
OLLAMA_SLOW_S = 120  # a late answer this soon after a real one is a busy PC; silent for longer, it is offline


def ollama_listening(base=None):
    """Something holds Ollama's port (or the one of `base`, another server on this PC): a server that may still be starting (its first start after a reboot spends ~55 s
    discovering GPUs before it answers) or is busy. Starting a second one then would only fail to bind."""
    import socket
    from urllib.parse import urlsplit
    u = urlsplit(base or OLLAMA)
    try:
        socket.create_connection((u.hostname, u.port or 11434), timeout=0.5).close()
        return True
    except OSError:
        return False


async def wait_ollama(timeout):
    """True once Ollama lists its models (its version endpoint answers earlier, while listing still fails)."""
    end = time.monotonic() + timeout
    async with httpx.AsyncClient(timeout=OLLAMA_PATIENT_S, verify=tls()) as c:  # (2026-12-27, the PC just woken: its list took over 3 s, so 120 s of asking anew every 3 heard nothing)
        while time.monotonic() < end:
            try:
                if (await c.get(f"{OLLAMA}/api/tags")).status_code == 200:
                    return True
            except httpx.HTTPError:
                pass
            await asyncio.sleep(1)
    return False


def codex_exe():
    bins = list((LOCAL / "OpenAI" / "Codex" / "bin").glob("*/codex.exe"))
    if bins:
        return str(max(bins, key=lambda p: p.stat().st_mtime))
    return _unshim(shutil.which("codex"))


def graphify_python():
    saved = ROOT / "graphify-out" / ".graphify_python"
    if saved.exists():
        p = saved.read_text(encoding="utf-8").strip()
        if Path(p).exists():
            return p
    p = ROAMING / "uv" / "tools" / "graphifyy" / "Scripts" / "python.exe"
    return str(p) if p.exists() else None


def graphify_exe():
    return shutil.which("graphify")


async def run(*cmd, cwd=None, timeout=20, stdin_text=None, env=None):
    """Run a command; returns (exit_code, stdout, stderr). exit_code None = could not run/timeout. In a thread: Windows starts a
    process synchronously even under asyncio, and starting claude.exe held Core's event loop ~0.9 s (2026-10-10, asyncio debug)."""
    import subprocess
    try:
        p = await asyncio.to_thread(subprocess.run, cmd, cwd=cwd, env=env or worker_env(), input=stdin_text.encode() if stdin_text is not None else None,
                                    stdin=None if stdin_text is not None else subprocess.DEVNULL, capture_output=True, timeout=timeout,
                                    creationflags=0x08000000 if sys.platform == "win32" else 0)  # CREATE_NO_WINDOW
    except subprocess.TimeoutExpired:  # subprocess.run has killed it
        return None, "", f"timed out after {timeout}s"
    except OSError as e:
        return None, "", str(e)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


# -- system metrics ------------------------------------------------------------
class Metrics:
    GPU_EVERY = 5.0

    def __init__(self):
        psutil.cpu_percent(None)
        self._net = psutil.net_io_counters()
        self._t = time.monotonic()
        self._gpu = None
        self._gpu_at = 0.0
        self._gpu_ok = shutil.which("nvidia-smi") is not None

    async def gpu(self):
        """The graphics card now, or None. Asked when the owner asks how this PC is doing: until 2026-12-23 nvidia-smi ran every 6 s, for nobody."""
        if not self._gpu_ok or time.monotonic() - self._gpu_at < self.GPU_EVERY:
            return self._gpu
        self._gpu_at = time.monotonic()
        code, out, _ = await run("nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                                 "--format=csv,noheader,nounits", timeout=5)
        if code == 0 and out.strip():
            name, util, used, total, *temp = [x.strip() for x in out.strip().splitlines()[0].split(",")]
            self._gpu = {"name": name, "util": float(util), "vram_used_mb": float(used), "vram_total_mb": float(total), "temp": float(temp[0]) if temp and temp[0].isdigit() else None}
        else:
            self._gpu = None
        return self._gpu

    async def sample(self):
        now = time.monotonic()
        net = psutil.net_io_counters()
        dt = max(now - self._t, 1e-3)
        rx = (net.bytes_recv - self._net.bytes_recv) / dt
        tx = (net.bytes_sent - self._net.bytes_sent) / dt
        self._net, self._t = net, now
        vm = psutil.virtual_memory()
        return {
            "ts": time.time(),
            "cpu": psutil.cpu_percent(None),
            "ram": {"percent": vm.percent, "used": vm.used, "total": vm.total},
            "net": {"rx_bps": rx, "tx_bps": tx},
            "active_app": foreground_app(),
            "security": None,  # no owner-recognition module exists yet
        }


def foreground_app():
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        name = psutil.Process(pid.value).name() if pid.value else None
        return {"process": name, "title": buf.value[:120]}
    except Exception:
        return None


# -- component health ------------------------------------------------------------
INTERNET_URLS = ("https://ollama.com", "https://www.google.com/generate_204")  # either answering: this PC reaches the internet
INTERNET_TIMEOUT_S, INTERNET_TTL_S = 3.0, 30  # asked at most this long, and again at most this often (a failed cloud call asks again sooner)
INTERNET_RETRY_S = 8.0  # neither connected that fast: asked once more, this long, before "offline" (a slow network isn't none)
# a host that took the connection and then was slow to answer: the internet is there (2026-10-24, the owner's PC: the same two requests
# took 0.1-1.4 s or timed out reading, 3-6 s; one round where both did made Core "offline", so research said it couldn't search and chat
# went to the models on this PC)
REACHED = (httpx.ReadTimeout, httpx.ReadError, httpx.WriteTimeout, httpx.RemoteProtocolError)
OK_STATUSES = ("ready", "online")  # a check's answer that counts as a success (Health.meta: last_ok_at)
# The Claude CLI's own sign-in (`claude auth status`, asked with a worker's environment): the Claude desktop app's session is another
# context that never reaches it, and the two are never equated (2026-10-27: the owner, signed in to the app and not the CLI, was nagged
# at every start). This is the detail a signed-out CLI gets, here and in the registry (core/agents.py).
CLAUDE_LOGIN = "the CLI isn't signed in (the Claude desktop app's sign-in is separate): run `claude` in a terminal and /login once"
_claude_versions = {}  # (a standalone claude.exe, its mtime) -> its version: asked once per build (`claude --version`)


class Health:
    """Cached health checks. Cheap ones refresh often; ones that spawn processes refresh rarely. meta(key) says when each check last ran,
    when it last succeeded and the last answer's error category."""

    def __init__(self, data=None):
        self._cache, self._meta, self._claude_login = {}, {}, None
        self.data = Path(data) if data else ROOT / "data"  # Core's data folder (a test Core has its own): where its engines.json is

    async def _cached(self, key, ttl, fn):
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < ttl:
            return hit[1]
        val = await fn()
        self._cache[key] = (time.monotonic(), val)
        now, ok = time.time(), val.get("status") in OK_STATUSES
        self._meta[key] = {"checked_at": now, "last_ok_at": now if ok else self.meta(key)["last_ok_at"],
                           "last_error": None if ok else val.get("error") or val.get("status") or "error"}
        return val

    def meta(self, key):
        """A check's memory, wall clock: checked_at (its last run), last_ok_at (its last ready/online answer, kept across invalidate) and
        last_error (the last answer's category: not_logged_in, not_installed, timeout, error, offline, not_configured…; None after a
        success). Words about the check only, never a key or a token. All None for a check that hasn't run."""
        return dict(self._meta.get(key) or {"checked_at": None, "last_ok_at": None, "last_error": None})

    def invalidate(self, key=None):
        if key:
            self._cache.pop(key, None)
        else:
            self._cache.clear()
            self._ollama_listed = None

    def known(self, key, ttl):
        """A check's last answer while it is fresh (within ttl), never asking again: None when there is none (Monday._route reads the
        internet's this way, so routing never waits for a check)."""
        hit = self._cache.get(key)
        return hit[1] if hit and time.monotonic() - hit[0] < ttl else None

    async def internet(self):
        """Does this PC reach the internet now, the way Monday's own requests do (HTTPS, through any proxy its environment names)? Neither
        Core nor Ollama depends on it: without it Monday still answers with the models on this PC and works its files and apps; only the
        cloud models, web research and online services wait. Never asked before Monday starts, only when something needs to know."""
        async def head(c, url):
            try:
                await c.head(url)
            except REACHED:
                pass
            except httpx.HTTPError as e:
                return urlsplit(url).hostname, type(e).__name__
            return urlsplit(url).hostname, None

        async def check():
            for limit in (INTERNET_TIMEOUT_S, INTERNET_RETRY_S):
                why = []
                async with httpx.AsyncClient(timeout=limit, verify=tls()) as c:
                    asks = [asyncio.ensure_future(head(c, u)) for u in INTERNET_URLS]
                    try:  # (the first that answers proves it: waiting for both cost 0.35-3.3 s before a chat answer or a website, the faster one 0.08; 2026-12-27)
                        for ask in asyncio.as_completed(asks):
                            host, bad = await ask
                            if bad is None:
                                return {"status": "online", "detail": f"Reaches {host}."}
                            why.append(f"{host}: {bad}")
                    finally:
                        for a in asks:
                            a.cancel()
                        await asyncio.gather(*asks, return_exceptions=True)
            return {"status": "offline", "detail": f"No internet ({'; '.join(why)}). Monday works on this PC with its local models, files and "
                                                   "apps; web research and the cloud models wait until it's back."}
        return await self._cached("internet", INTERNET_TTL_S, check)

    _ollama_seen = (0.0, None)  # (when, and what, Ollama last really answered)
    _ollama_listed = None  # when it last gave its list

    async def ollama(self, limit=2):
        """limit: how long its answer may take. Short for whoever waits for a reply; Monday's own check behind the scenes gives it 10 s
        (Monday.ensure_ollama), so a slow answer is known, not guessed (2-9 s each on a full PC, 2026-12-23)."""
        async def check():
            try:
                async with httpx.AsyncClient(timeout=limit, verify=tls()) as c:
                    if self._ollama_listed is not None and time.monotonic() - self._ollama_listed < OLLAMA_LIST_S:
                        (await c.get(f"{OLLAMA}/api/version")).raise_for_status()
                        self._ollama_seen = (time.monotonic(), self._ollama_seen[1])
                        return self._ollama_seen[1]
                    r = await c.get(f"{OLLAMA}/api/tags")
                    r.raise_for_status()  # a 500 while it finishes starting isn't "online with no models"
                    tags = r.json().get("models", [])
                listed = [{"name": m["name"], "remote": bool(m.get("remote_host")), "size": m.get("size")} for m in tags]
                # the owner's cloud models first and in their order (chat tries them so: gpt-oss first), listed by Ollama or not; then the rest
                lost = None if any(not m["remote"] for m in listed) else await asyncio.to_thread(ollama_lost)
                now = {"status": "online", "url": OLLAMA, **({"detail": lost} if lost else {}), "models": [{"name": n, "remote": True} for n in OLLAMA_CLOUD]
                       + [m for m in listed if m["name"] not in OLLAMA_CLOUD]}
                self._ollama_seen = (time.monotonic(), now)
                self._ollama_listed = None if lost else time.monotonic()  # (a folder it can't read is looked at again each time, until it is mended)
                return now
            except Exception as e:
                at, seen = self._ollama_seen
                ago = time.monotonic() - at
                if isinstance(e, httpx.ReadTimeout) and seen and ago < OLLAMA_SLOW_S:  # it holds the line and is only slow (3.4 s on a full PC,
                    return {**seen, "detail": f"its last answer was {ago:.0f} s ago, the newest one is late"}  # 2026-12-23: "starting", "after a reboot")
                return {"status": "offline", "url": OLLAMA, "models": [], "detail": type(e).__name__}
        return await self._cached("ollama", 10, check)

    async def claude(self):
        async def check():
            exe = await asyncio.to_thread(claude_exe)  # a folder and PATH scan: 1.2-1.7 s inside Core (2026-10-10), off the event loop
            if not exe:
                if any(b.exists() for b in claude_bundles()):
                    return {"status": "error", "detail": "the Claude app's CLI folder has no claude.exe right now "
                                                         "(it may be updating); Monday checks again in a minute"}
                return {"status": "not_installed"}
            code, out, err = await run(exe, "auth", "status", timeout=20)
            try:
                info = json.loads(out)
            except ValueError:
                first = next((l.strip() for l in (err or out or "").splitlines() if l.strip()), "")
                return {"status": "error", "error": "timeout" if (err or "").startswith("timed out") else "error",
                        "detail": f"`claude auth status` didn't answer: {first[:140] or f'exit {code}'}"}
            ver = claude_version(exe)
            if not ver:  # a standalone claude.exe: asked once per build of the file
                build = (exe, os.path.getmtime(exe) if os.path.exists(exe) else None)
                if build not in _claude_versions:
                    _claude_versions[build] = claude_version(exe, (await run(exe, "--version", timeout=20))[1])
                ver = _claude_versions[build]
            base = {"version": ver, "exe": exe}
            if info.get("loggedIn"):
                return {**base, "status": "ready", "detail": info.get("authMethod")}
            return {**base, "status": "not_logged_in", "detail": CLAUDE_LOGIN}
        try:  # (its time and size only, never read)
            st = os.stat(Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / ".credentials.json")
            stamp = (st.st_mtime, st.st_size)
        except OSError:
            stamp = None
        if stamp != self._claude_login:  # signed in or out since: asked now
            self._claude_login = stamp
            self._cache.pop("claude", None)
        said = (self._cache.get("claude") or (0, {}))[1].get("status")
        return await self._cached("claude", CLAUDE_LOGIN_S if said in ("ready", "not_logged_in") and sys.platform != "darwin" else 60, check)  # (a Mac keeps it in its keychain)

    async def codex(self):
        async def check():
            exe = codex_exe()
            if not exe:
                return {"status": "not_installed"}
            code, out, err = await run(exe, "login", "status", timeout=20)
            text = (out + err).strip()
            if code == 0 and "logged in" in text.lower():
                return {"status": "ready", "detail": text.splitlines()[0][:120], "exe": exe}
            if code is None:  # it couldn't run or didn't answer in time: not an answer about the sign-in
                return {"status": "error", "error": "timeout" if (err or "").startswith("timed out") else "error",
                        "detail": f"`codex login status` didn't answer: {text[:140]}", "exe": exe}
            return {"status": "not_logged_in", "detail": text[:200], "exe": exe}
        return await self._cached("codex", 300, check)

    async def hermes(self):
        """Monday's agent for screen tasks (the component keeps the role's key, "hermes"; Hermes itself was removed 2026-11-23): DeepSeek
        Harness's command (its entry in data/engines.json, SCREEN_ENGINE) and the screen driver it works through, both on this PC. Its
        model is chosen per task (workers.AcpEngine.pick_model: the owner's, else Kilo's free one while Ollama's cloud refuses)."""
        async def check():
            from . import engines  # (here, not at the top: engines -> agents -> probes)
            e = engines.load(self.data, builtin=False)[0].get(SCREEN_ENGINE) or {}
            if not e.get("argv"):
                return {"status": "not_installed", "detail": "DeepSeek Harness isn't set up here (data/engines.json), so Monday's agent can't run."}
            if not cua_driver():
                return {"status": "offline", "exe": e["argv"][0], "engine": e["name"],
                        "detail": "screen control (cua-driver) isn't set up, so Monday's agent can't use the screen."}
            return {"status": "online", "exe": e["argv"][0], "engine": e["name"], "model": None, "provider": None, "detail": None}
        return await self._cached("hermes", 10, check)

    async def graphify(self):
        async def check():
            py = graphify_python()
            return {"status": "ready" if py else "not_installed", "python": py}
        return await self._cached("graphify", 300, check)

    async def freellmapi(self):
        """The owner's FreeLLMAPI router on this PC (2026-11-21): ready only when it answers /models to the unified key in Monday\\.env."""
        async def check():
            from . import providers
            key = providers.key_for("freellmapi")
            if not key:
                return {"status": "not_configured", "detail": "No FreeLLMAPI key: add FREELLMAPI_API_KEY=<its dashboard's unified key> to Monday\\.env."}
            try:
                async with httpx.AsyncClient(timeout=3, verify=tls()) as c:
                    r = await c.get(f"{providers.PROVIDERS['freellmapi']['base']}/models", headers=providers._headers("freellmapi", key))
            except httpx.HTTPError:
                if await asyncio.to_thread(ollama_listening, providers.PROVIDERS["freellmapi"]["base"]):  # (2026-12-28: "offline" while it had run for a day, so Monday started a second one beside it on a PC short of memory)
                    return {"status": "error", "detail": "FreeLLMAPI's router is running, but didn't answer within 3 seconds: this PC is busy."}
                return {"status": "offline", "detail": "FreeLLMAPI's router isn't answering: start E:\\freellmapi\\start-freellmapi.cmd."}
            if r.status_code != 200:
                return {"status": "error", "detail": f"FreeLLMAPI answered HTTP {r.status_code}: check the unified key in Monday\\.env."}
            return {"status": "ready", "detail": f"{len(r.json().get('data') or [])} free models behind one address (model auto picks and fails over)."}
        return await self._cached("freellmapi", 30, check)

    async def all(self):
        ollama, claude, codex, hermes, graphify, internet, freellmapi = await asyncio.gather(
            self.ollama(), self.claude(), self.codex(), self.hermes(), self.graphify(), self.internet(), self.freellmapi())
        return {  # "jev" is added by Monday from JevService.health()
            "hermes": hermes, "claude_code": claude, "codex": codex, "ollama": ollama, "graphify": graphify, "internet": internet,
            "freellmapi": freellmapi,
            "ai_providers": providers_status(),
            "calendar": {"status": "not_configured", "detail": "No calendar provider connected."},
            "computer_use": ({"status": "ready", "detail": f"Monday's agent can see and operate desktop apps (cua-driver at {cua_driver()}; "
                                                           "Monday blocks killing apps, the clipboard, recordings and installs)."}
                             if cua_driver() else {"status": "not_configured", "detail": "No MONDAY_CUA_DRIVER set: Monday's agent has no screen control."}),
            "security": {"status": "not_configured", "detail": "Owner recognition is not implemented: the open microphone's wake phrase checks the voice (Settings → Voice → Only my voice), "
                                                              "and on a locked PC every spoken request does (docs/adr/0045); nothing else knows who is there."},
            "obsidian": obsidian_status(),
        }


def obsidian_status():
    vault = ROOT / "Monday"
    if not (vault / ".obsidian").exists():
        return {"status": "not_configured", "detail": "No Obsidian vault at Monday/."}
    notes = [p for p in vault.rglob("*.md") if ".obsidian" not in p.parts]
    return {"status": "ready", "detail": f"Monday writes decisions, preferences and project history to the vault ({len(notes)} note"
                                         f"{'' if len(notes) == 1 else 's'} so far); clicks and chat are never saved."}


def cua_driver():
    """cua-driver.exe from MONDAY_CUA_DRIVER (environment or Monday/.env), or None when screen control is off."""
    from .jev import setting
    exe = setting("MONDAY_CUA_DRIVER")
    return exe if exe and Path(exe).is_file() else None


def cua_env(exe):
    """The driver's environment: telemetry and update checks off, its home next to the install (E:\\cua\\profile). The driver to run,
    MONDAY_CUA_DRIVER, is on Windows the same program as Monday.exe (desktop.monday_links: Task Manager's one "Monday", 2026-10-21)."""
    from .desktop import RUNTIME, monday_links
    return {"MONDAY_CUA_DRIVER": monday_links(exe, RUNTIME / "cua") if sys.platform == "win32" else exe,
            "CUA_DRIVER_RS_TELEMETRY_ENABLED": "0", "CUA_DRIVER_RS_UPDATE_CHECK": "0", "USERPROFILE": str(Path(exe).parent.parent / "profile")}


def computer_use_mcp():
    """ACP `mcpServers` entry giving Hermes desktop control: cua-driver behind Monday's tool filter, or []."""
    exe = cua_driver()
    if not exe:
        return []
    return [{"name": "computer", "command": sys.executable, "args": [str(ROOT / "core" / "cua_proxy.py")],
             "env": [{"name": k, "value": v} for k, v in cua_env(exe).items()]}]


def providers_status():
    """Which chat AIs besides Ollama can answer: a key present (names only, never the keys) or the owner's CLI installed."""
    from . import providers
    P, have = providers.PROVIDERS, providers.configured()
    on = [P[p]["label"] + (" (its CLI, your sign-in)" if P[p]["style"] == "cli" else "") for p, ok in have.items() if ok]
    off = [f"{P[p]['label']} ({P[p]['key']})" for p, ok in have.items() if not ok and "key" in P[p]]
    return {"status": "ready" if on else "not_configured", "configured": on,
            "detail": (f"Ready: {', '.join(on)}. " if on else "") + (f"Add a key to Monday\\.env for: {', '.join(off)}." if off else "")}


# -- Graphify ------------------------------------------------------------------
_graph_stats = {}


def graph_stats(root: Path):
    """Node/edge counts of graphify-out/graph.json, cached by mtime (the file can be large)."""
    g = root / "graphify-out" / "graph.json"
    if not g.exists():
        return None
    mtime = g.stat().st_mtime
    hit = _graph_stats.get(str(g))
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        data = json.loads(g.read_text(encoding="utf-8"))
        stats = {"nodes": len(data.get("nodes", [])),
                 "edges": len(data.get("links", data.get("edges", []))),
                 "analyzed_at": mtime}
    except (ValueError, OSError):
        stats = {"nodes": None, "edges": None, "analyzed_at": mtime, "corrupt": True}
    _graph_stats[str(g)] = (mtime, stats)
    return stats


async def graphify_status(root: Path):
    """Cache state for one project: is there a graph, when was it built, what changed since."""
    stats = graph_stats(root)
    if not stats:
        return {"cached": False, "detail": "No Graphify graph for this project yet."}
    py = graphify_python()
    changed = None
    if py:
        code, out, err = await run(py, str(ROOT / "core" / "graphify_probe.py"), str(root), timeout=60)
        if code == 0:
            try:
                changed = json.loads(out)
            except ValueError:
                changed = None
    manifest = root / "graphify-out" / "manifest.json"
    return {
        "cached": not stats.get("corrupt"),
        "nodes": stats["nodes"], "edges": stats["edges"],
        "analyzed_at": manifest.stat().st_mtime if manifest.exists() else stats["analyzed_at"],
        "code_changed": len(changed["code_changed"]) if changed else None,
        "docs_changed": len(changed["docs_changed"]) if changed else None,
        "deleted": len(changed["deleted"]) if changed else None,
        "changed_files": ((changed["code_changed"] + changed["docs_changed"])[:50] if changed else None),
    }


async def graphify_relevant(root: Path, question: str, budget=800):
    """Ask the cached graph which files matter for a request (no LLM, no rescan)."""
    exe = graphify_exe()
    graph = root / "graphify-out" / "graph.json"
    if not exe or not graph.exists():
        return None
    code, out, err = await run(exe, "query", question, "--graph", str(graph), "--budget", str(budget),
                               cwd=str(root), timeout=60)
    if code != 0:
        return None
    # Lines look like: NODE <label> [src=<file> loc=L12 community=<name>]
    files = []
    for m in re.finditer(r"\[src=(.*?)\s+(?:loc|community)=", out):  # nodes without a file have "src= loc=": skipped below
        f = m.group(1).strip()
        if f and f not in files:
            files.append(f)
    return {"files": files[:25], "excerpt": out[:4000]}


async def graphify_update(root: Path):
    """Incremental AST re-extraction of changed code (graphify's own cache skips unchanged files)."""
    exe = graphify_exe()
    if not exe:
        return {"status": "skipped", "detail": "graphify is not installed"}
    t0 = time.time()
    code, out, err = await run(exe, "update", str(root), cwd=str(root), timeout=600)
    _graph_stats.pop(str(root / "graphify-out" / "graph.json"), None)
    return {"status": "success" if code == 0 else "failed", "exit_code": code,
            "seconds": round(time.time() - t0, 1), "output": (out + err).strip()[-1500:]}


# -- git -----------------------------------------------------------------------
# A project's own .git can name programs: a file monitor, hooks, a diff program. Looking at it runs none of them (2026-12-23: Monday ran them
# outside every approval, just by reading the state of a folder an agent or a download had written to).
def _git():
    """git itself. The one Windows finds is a launcher (Git/cmd/git.exe): ending that leaves the real one at work, so a limit of 1 s took 7 (2026-12-26)."""
    found = shutil.which("git") or "git"
    real = Path(found).parent.parent / "mingw64" / "bin" / "git.exe"
    return str(real) if real.is_file() else found


GIT = (_git(), "-c", "core.fsmonitor=false", "-c", "core.hooksPath=")


async def git_dirty(root: Path):
    """Set of paths git reports as modified/added/deleted/untracked, or None if not a git repo."""
    code, out, _ = await run(*GIT, "-C", str(root), "status", "--porcelain=v1", "-z", "--untracked-files=all", timeout=30)
    if code != 0:
        return None
    entries = [e for e in out.split("\0") if e]
    paths = set()
    skip = False
    for e in entries:
        if skip:
            skip = False
            continue
        status, path = e[:2], e[3:]
        paths.add(path)
        if status[0] in "RC":
            skip = True  # rename/copy: next entry is the old path
    return paths


async def git_diff(root: Path, files=None, max_bytes=200_000):
    code, stat, _ = await run(*GIT, "-C", str(root), "diff", "--no-ext-diff", "--no-textconv", "--stat", "HEAD", "--", *(files or []), timeout=30)
    if code != 0:
        return None
    _, patch, _ = await run(*GIT, "-C", str(root), "diff", "--no-ext-diff", "--no-textconv", "HEAD", "--", *(files or []), timeout=30)
    return {"stat": stat.strip(), "patch": patch[:max_bytes], "truncated": len(patch) > max_bytes}


# -- what Monday needs before anything else works ------------------------------------------------------------------------------------
# The owner, 2026-10-28: "in the core or in the preflight add the non existing and mandatory things too". Checked at every Core start
# (Monday.start: what can be made is made, the rest is said by the start-up check as the owner's to do) and by preflight. The packages
# are installer/build.py's PACKAGES by their import names: the setup copies them; one missing here is said with the command that adds it
# (2026-10-28: the phone companion's certificate needed `cryptography`, which the setup didn't carry).
NEEDED = (("fastapi", "fastapi", "Core's API"), ("uvicorn", "uvicorn", "Core's server"), ("pydantic", "pydantic", "Core's API"),
          ("httpx", "httpx", "every call Monday makes"), ("typesafe_sdk", "typesafe-sdk", "Jev"), ("psutil", "psutil", "the health checks"),
          ("requests", "requests", "reading the web"), ("yaml", "PyYAML", "settings files"), ("pypdf", "pypdf", "reading PDFs"),
          ("pypdfium2", "pypdfium2", "drawing a PDF's pages: PDF to pictures, and the words of a scan"),
          ("PIL", "pillow", "pictures and the icon"),
          ("cryptography", "cryptography", "the phone companion's certificate and the update signatures"),
          ("playwright", "playwright", "Monday's own Chrome: the web, read whole (2026-10-30)"),
          ("mcp", "mcp", "MCP servers: the official SDK (core/mcphub.py, docs/adr/0016)"))
NEEDED_WIN = (("win32api", "pywin32", "shortcuts and windows"), ("winrt", "winrt-runtime", "Windows' text reading and media keys"))
NEEDED_PYLIB = (("PySide6", "PySide6", "the window and the notch"),)  # beside the app in pylib (E:/monday/pylib; the setup's pylib)
NEEDED_DIRS = ("data", "data/logs", "data/tmp", "data/tmp/scratch")


def _startup_link_here(root, fix):
    """Windows' start-with-Windows shortcut, when the owner has one (General's switch): it must start this folder's Monday. -> None when it
    does or there is none; else what was done ("made: …") or what is wrong. A test Core (MONDAY_DB) leaves it alone: 2026-12-23, a copy under test had made
    itself what Windows starts, and put right by the next start of the real one only."""
    if os.environ.get("MONDAY_DB"):
        return None
    try:
        import pythoncom
        import win32com.client
        from .desktop import startup, startup_link
        p = startup_link()
        if not p.exists():
            return None
        pythoncom.CoInitialize()
        try:
            link = win32com.client.Dispatch("WScript.Shell").CreateShortcut(str(p))
            wd, runs = link.WorkingDirectory, link.TargetPath
            link = None  # released before COM is, as in remote.firewall: let go of on return, it was an access violation (4 starts, 2026-12-23/24)
        finally:
            pythoncom.CoUninitialize()
        if wd and os.path.normcase(os.path.realpath(wd)) == os.path.normcase(os.path.realpath(root)):
            if os.path.normcase(runs) == os.path.normcase(str(Path(sys.base_exec_prefix) / "pythonw.exe")):
                return None
            wd = f"it with {runs or 'nothing'}"  # (an update brought Monday its own Python: the shortcut still names the PC's)
        if not fix:
            return f"the start-with-Windows shortcut starts {wd or 'nothing'}, not this Monday ({root})"
        startup(True)
        return f"made: the start-with-Windows shortcut again (it started {wd or 'nothing'})"
    except Exception:  # (no shell API here: nothing to say about a shortcut)
        return None


async def stuck_trace(after=10, every=3, out=None, least=3, clock=None):
    """A Core that hangs says where: its loop didn't turn for `after` seconds, and Python itself writes every thread's line into core.log (2026-12-25: Core
    listened and answered nobody for five minutes, and nothing told why). Each turn of the loop puts it off again: 0.1 ms. After 10 s, not 60, and each stand
    of over `least` seconds with its length (2026-12-26: one pattern on a file with a picture in it held everything for 24 s, and nobody would have known).
    clock: seconds this PC was awake, or a night's sleep would be told as a stand of eight hours."""
    if not clock:
        from .power import Win32
        clock = Win32().awake_s if os.name == "nt" else time.monotonic
    try:
        while True:
            faulthandler.dump_traceback_later(after, file=out or sys.stderr)
            t = clock()
            await asyncio.sleep(every)
            late = clock() - t - every
            if late > least:
                print(time.strftime("%H:%M:%S"), f"Monday stood still for {late:.0f} s" + (" (the lines before this say where)" if late + every > after else ""), file=out or sys.stderr, flush=True)
    finally:
        faulthandler.cancel_dump_traceback_later()


def mandatory(root=ROOT, fix=False, needed=None, link=None):
    """What Monday needs before anything else works: the folders it writes to (made when fix), the packages it imports (said, with the
    command that adds each), and on Windows the start-with-Windows shortcut pointing at this folder (made again when fix). link: the
    shortcut's verdict, given (the self-check). -> {"ok", "made": [...], "missing": [...], "detail"}"""
    import importlib.util
    root, made, missing = Path(root), [], []
    for d in NEEDED_DIRS:
        p = root / d
        if p.is_dir():
            continue
        if not fix:
            missing.append(f"the folder {d}")
            continue
        try:
            p.mkdir(parents=True, exist_ok=True)
            made.append(f"the folder {d}")
        except OSError as e:
            missing.append(f"the folder {d} ({e.strerror or e})")
    pylib = root.parent / "pylib"
    for name, dist, why in (needed if needed is not None else NEEDED + (NEEDED_WIN if sys.platform == "win32" else ()) + NEEDED_PYLIB):
        try:
            found = importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            found = False
        if not (found or (pylib / name).is_dir()):
            missing.append(f"{dist} ({why}): " + ("run Monday's setup again" if BUNDLED else f"pip install {dist}"))
    said = link if link is not None else (_startup_link_here(root, fix) if sys.platform == "win32" else None)
    if said:
        (made if said.startswith("made: ") else missing).append(said.removeprefix("made: "))
    detail = ((f"Missing: {'; '.join(missing)}." if missing else "Every part Monday needs is here.")
              + (f" Made just now: {', '.join(made)}." if made else ""))
    return {"ok": not missing, "made": made, "missing": missing, "detail": detail}


if __name__ == "__main__":  # python -m core.probes: the checks that need no service running
    import subprocess
    import threading
    import http.server

    class _Late(http.server.BaseHTTPRequestHandler):  # an Ollama that needs 3.5 s for its list, as on a PC that just woke
        def do_GET(self):
            time.sleep(3.5)
            try:
                self.send_response(200)
                self.end_headers()
            except OSError:  # (who asked has hung up)
                pass

        def log_message(self, *a):
            pass
    late_, kept_ = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Late), OLLAMA
    threading.Thread(target=late_.serve_forever, daemon=True).start()
    OLLAMA = f"http://127.0.0.1:{late_.server_port}"
    assert asyncio.run(wait_ollama(5)), "a slow answer is waited for, not asked for anew"
    OLLAMA = kept_
    late_.shutdown()
    git, path = shutil.which("git"), os.environ["PATH"]
    for up in Path(git).parents if git else ():  # (as Windows finds it for Monday; a shell of Git's own finds the real one first)
        if (up / "cmd" / "git.exe").is_file():
            os.environ["PATH"] = str(up / "cmd")
            git = _git()
            break
    os.environ["PATH"] = path
    if git:  # a git that waits for words that don't come: the limit ends it itself, not a launcher before it
        r, w = os.pipe()
        late, t0 = threading.Timer(5, os.close, (w,)), time.monotonic()  # (else a launcher's git would wait for good)
        late.daemon = True
        late.start()
        try:
            subprocess.run([git, "hash-object", "--stdin"], stdin=r, capture_output=True, timeout=0.5)
        except subprocess.TimeoutExpired:
            pass
        assert time.monotonic() - t0 < 4, f"a limit of half a second took {time.monotonic() - t0:.1f} s"
        late.cancel()
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        real, home, plain = Path(d) / "real" / "models", Path(d) / "home", Path(d) / "plain"
        real.mkdir(parents=True)
        (plain / ".ollama" / "models").mkdir(parents=True)
        home.mkdir()
        if sys.platform == "win32":
            import _winapi
            _winapi.CreateJunction(str(real.parent), str(home / ".ollama"))  # (what this PC has: %USERPROFILE%\.ollama -> E:\...)
        else:
            os.symlink(real.parent, home / ".ollama")
        same = lambda a, b: os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))  # noqa: E731
        got = ollama_env({"PATH": "x"}, home)
        assert same(got.get("OLLAMA_MODELS", ""), real) and got["PATH"] == "x", ("Ollama gets the models folder's real path", got)
        assert "OLLAMA_MODELS" not in ollama_env({}, plain), "a plain folder: Ollama's own default, nothing set"
        assert ollama_env({"OLLAMA_MODELS": "Z:/m"}, home)["OLLAMA_MODELS"] == "Z:/m", "the owner's own OLLAMA_MODELS stays"
        kept = Path(d) / "kept" / "manifests" / "registry" / "library" / "llama3.2"
        kept.mkdir(parents=True)
        assert ollama_lost(Path(d) / "kept") is None, "nothing downloaded: nothing lost"
        (kept / "1b").write_text("{}", encoding="utf-8")
        assert ollama_lost(Path(d) / "kept").startswith("Ollama can't read the 1 model downloaded"), ollama_lost(Path(d) / "kept")
    # the internet (2026-10-24): a host that took the connection and was slow to answer is there; nothing connecting, asked twice, is offline
    _real_client, _asked = httpx.AsyncClient, []

    def _net(fail):
        def answer(request):
            _asked.append(request.url.host)
            raise fail("stand-in", request=request)
        return lambda **k: _real_client(transport=httpx.MockTransport(answer), timeout=k.get("timeout"))
    try:
        httpx.AsyncClient = _net(httpx.ReadTimeout)
        assert asyncio.run(Health().internet())["status"] == "online" and len(_asked) == 2, "connected, then slow: online, asked once"
        _asked.clear()
        httpx.AsyncClient = _net(httpx.ConnectError)
        r = asyncio.run(Health().internet())
        assert r["status"] == "offline" and len(_asked) == 4 and "ConnectError" in r["detail"], ("asked twice before offline", r, _asked)

        async def one_hangs(request):  # the first address says nothing at all, the second answers; and the other way round, one refused
            if request.url.host == urlsplit(INTERNET_URLS[0]).hostname:
                await asyncio.sleep(3600)
            return httpx.Response(204)

        async def one_refuses(request):
            if request.url.host == urlsplit(INTERNET_URLS[0]).hostname:
                raise httpx.ConnectError("stand-in", request=request)
            await asyncio.sleep(0.05)
            return httpx.Response(204)
        for answer_ in (one_hangs, one_refuses):
            httpx.AsyncClient = lambda **k: _real_client(transport=httpx.MockTransport(answer_), timeout=k.get("timeout"))
            _t = time.monotonic()
            r = asyncio.run(Health().internet())
            assert r["status"] == "online" and urlsplit(INTERNET_URLS[1]).hostname in r["detail"] and time.monotonic() - _t < 1, \
                ("one address that answers is enough, at once", answer_.__name__, r)
        # the free AIs' router too slow to answer (2026-12-28): busy while something listens there, offline (and started) only when nothing does
        from . import providers as _pv
        _kept = _pv.key_for, _pv._headers, ollama_listening
        _pv.key_for, _pv._headers = lambda *a, **k: "test", lambda *a, **k: {}
        httpx.AsyncClient = _net(httpx.ReadTimeout)
        try:
            for _on, _is in ((True, "error"), (False, "offline")):
                globals()["ollama_listening"] = lambda base=None: _on and base == _pv.PROVIDERS["freellmapi"]["base"]
                r = asyncio.run(Health().freellmapi())
                assert r["status"] == _is, (_on, r)
        finally:
            _pv.key_for, _pv._headers, globals()["ollama_listening"] = _kept
    finally:
        httpx.AsyncClient = _real_client
    # the sign-in probes (2026-10-27): the CLIs' own answers through the parsers, what Health.meta remembers of each check, and never a
    # key's value in an answer. The Claude desktop app's session is another context: a worker's environment carries nothing of it.
    os.environ["CLAUDE_CODE_SELF_CHECK"] = "1"
    assert "CLAUDE_CODE_SELF_CHECK" not in worker_env() and worker_env()["MONDAY_WORKER"] == "1", "a worker inherits no session of Claude's"
    _keys = {"GROQ_API_KEY": "g", "OPENAI_API_KEY": "o", "NGROK_AUTHTOKEN": "n", "HF_TOKEN": "h", "GH_TOKEN": "gh", "MONDAY_SELF_CHECK_PATH": "p"}
    os.environ.update(_keys)
    try:  # (2026-12-05) providers' keys from Windows' environment: only the agent's own reaches it; the owner's console keeps them all
        plain, codex, own = worker_env(), worker_env(keep=OWN_KEYS["codex"]), worker_env(owner=True)
        assert not {"GROQ_API_KEY", "OPENAI_API_KEY", "NGROK_AUTHTOKEN", "HF_TOKEN"} & set(plain), "no provider's key reaches a worker"
        assert plain["GH_TOKEN"] == "gh" and plain["MONDAY_SELF_CHECK_PATH"] == "p", "only providers' keys go: git's token and the rest stay"
        assert codex["OPENAI_API_KEY"] == "o" and "GROQ_API_KEY" not in codex, "an agent keeps its own key and no one else's"
        assert all(own[k] == v for k, v in _keys.items()) and "MONDAY_WORKER" not in own, "the owner's own console keeps everything"
    finally:
        for _k in _keys:
            os.environ.pop(_k, None)
    _path = os.environ.get("PATH", "")
    try:  # (2026-12-08) a CLI just installed: its folder from Windows' PATH added to this process's, each once; what is there stays
        first = os.environ["PATH"].split(os.pathsep)[0]
        assert refresh_path(lambda: [r"C:\new-tool-xyz\bin;" + first + ";", r"C:\new-tool-xyz\bin"]) == [r"C:\new-tool-xyz\bin"]
        assert os.environ["PATH"].endswith(os.pathsep + r"C:\new-tool-xyz\bin") and refresh_path(lambda: [r"C:\new-tool-xyz\bin"]) == []
    finally:
        os.environ["PATH"] = _path
    _blas = {k: os.environ.get(k) for k in ("OPENBLAS_NUM_THREADS", "MONDAY_BLAS_CAP")}
    try:  # (2026-12-08) Monday's BLAS cap (core/__init__.py) stays Monday's: an agent's numpy keeps every thread; the owner's own value goes on
        os.environ.update(OPENBLAS_NUM_THREADS="1", MONDAY_BLAS_CAP="1")
        assert all(not {"OPENBLAS_NUM_THREADS", "MONDAY_BLAS_CAP"} & set(e) for e in (worker_env(), worker_env(owner=True))), "Monday's cap stays"
        os.environ.pop("MONDAY_BLAS_CAP")
        assert worker_env()["OPENBLAS_NUM_THREADS"] == "1", "the owner's own OPENBLAS_NUM_THREADS reaches their agents"
    finally:
        for _k, _v in _blas.items():
            os.environ.pop(_k, None) if _v is None else os.environ.__setitem__(_k, _v)
    assert claude_version(r"C:\Users\x\AppData\Roaming\Claude\claude-code\2.0.37\claude.exe") == "2.0.37"
    assert claude_version(r"C:\Users\x\.local\bin\claude.exe") is None and claude_version(r"C:\x\claude.exe", "2.1.0 (Claude Code)") == "2.1.0"
    _run, _claude_exe, _codex_exe, _bundles, said = run, claude_exe, codex_exe, claude_bundles, {}

    async def _stub(*cmd, **k):
        return said.get(tuple(cmd[1:]), (None, "", "timed out after 20s"))  # (what subprocess.run's timeout comes back as)
    run, claude_exe, codex_exe = _stub, lambda: r"C:\x\claude-code\2.0.37\claude.exe", lambda: r"C:\x\codex.exe"
    try:
        h = Health()
        said[("auth", "status")] = (0, json.dumps({"loggedIn": True, "authMethod": "claude.ai", "apiKey": "sk-ant-NEVER-SHOWN"}), "")
        r = asyncio.run(h.claude())
        assert (r["status"], r["detail"], r["version"]) == ("ready", "claude.ai", "2.0.37"), r
        m = h.meta("claude")
        assert m["checked_at"] and m["last_ok_at"] == m["checked_at"] and m["last_error"] is None, m
        assert "NEVER-SHOWN" not in json.dumps(r) and set(m) == {"checked_at", "last_ok_at", "last_error"}, "no key value in a status dict"
        h.invalidate("claude")
        said[("auth", "status")] = (0, json.dumps({"loggedIn": False}), "")
        r = asyncio.run(h.claude())
        assert (r["status"], r["detail"]) == ("not_logged_in", CLAUDE_LOGIN) and "desktop app" in r["detail"], r
        assert h.meta("claude")["last_error"] == "not_logged_in" and h.meta("claude")["last_ok_at"] == m["last_ok_at"], "the last success is kept"
        assert asyncio.run(h.claude()) is r, "cached for its TTL"
        h.invalidate("claude")
        said.clear()
        r = asyncio.run(h.claude())
        assert r["status"] == "error" and "timed out" in r["detail"] and h.meta("claude")["last_error"] == "timeout", (r, h.meta("claude"))
        h.invalidate("claude")
        claude_exe = lambda: r"C:\x\bin\claude.exe"  # noqa: E731  (a standalone install: its version from `claude --version`, asked once)
        said[("auth", "status")], said[("--version",)] = (0, json.dumps({"loggedIn": True, "authMethod": "console"}), ""), (0, "2.1.0 (Claude Code)", "")
        assert asyncio.run(h.claude())["version"] == "2.1.0" and list(_claude_versions.values()) == ["2.1.0"], _claude_versions
        h.invalidate("claude")
        claude_exe, claude_bundles = (lambda: None), (lambda: [])  # noqa: E731
        assert asyncio.run(h.claude()) == {"status": "not_installed"} and h.meta("claude")["last_error"] == "not_installed"
        assert h.meta("never") == {"checked_at": None, "last_ok_at": None, "last_error": None}, "a check that hasn't run"
        said[("login", "status")] = (0, "Logged in using ChatGPT", "")
        r = asyncio.run(h.codex())
        assert (r["status"], r["detail"]) == ("ready", "Logged in using ChatGPT") and h.meta("codex")["last_error"] is None, r
        h.invalidate("codex")
        said[("login", "status")] = (1, "Not logged in", "")
        assert asyncio.run(h.codex())["status"] == "not_logged_in" and h.meta("codex")["last_error"] == "not_logged_in"
        h.invalidate("codex")
        said.clear()
        r = asyncio.run(h.codex())
        assert r["status"] == "error" and h.meta("codex")["last_error"] == "timeout", ("a timeout isn't 'not logged in'", r)
        h.invalidate("codex")
        codex_exe = lambda: None  # noqa: E731
        assert asyncio.run(h.codex()) == {"status": "not_installed"} and h.meta("codex")["last_error"] == "not_installed"
    finally:
        run, claude_exe, codex_exe, claude_bundles = _run, _claude_exe, _codex_exe, _bundles
    # what Monday needs before anything else (2026-10-28): folders made when asked, a missing package said with its command, a shortcut
    # that starts another folder's Monday said (or made again), and nothing said when all is there
    with tempfile.TemporaryDirectory() as d:
        r = mandatory(Path(d) / "app", needed=(("json", "json", "x"),), link="")
        assert not r["ok"] and r["missing"][:1] == ["the folder data"] and not r["made"], r
        r = mandatory(Path(d) / "app", fix=True, needed=(("json", "json", "x"), ("no_such_pkg_xyz", "no-such-pkg", "a test")), link="")
        assert r["made"] == [f"the folder {x}" for x in NEEDED_DIRS] and (Path(d) / "app" / "data" / "tmp" / "scratch").is_dir(), r
        assert r["missing"] == ["no-such-pkg (a test): " + ("run Monday's setup again" if BUNDLED else "pip install no-such-pkg")] and r["detail"].startswith("Missing: no-such-pkg"), r
        r = mandatory(Path(d) / "app", needed=(), link="made: the start-with-Windows shortcut again (it started D:/old)")
        assert r["ok"] and r["made"] == ["the start-with-Windows shortcut again (it started D:/old)"], r
        r = mandatory(Path(d) / "app", needed=(), link="the start-with-Windows shortcut starts D:/old, not this Monday")
        assert not r["ok"] and "starts D:/old" in r["detail"], r
        assert mandatory(Path(d) / "app", needed=(), link="") == {"ok": True, "made": [], "missing": [],
                                                                    "detail": "Every part Monday needs is here."}

    import types

    import ast  # no httpx client or call without `verify=`: eleven had been missed since 2026-10-05, one of them asked every 15 s (2026-12-27)
    bare = [f"{f.name}:{n.lineno}" for f in sorted(Path(__file__).parent.glob("*.py")) if "httpx." in f.read_text(encoding="utf-8") for n in ast.walk(ast.parse(f.read_text(encoding="utf-8")))
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and getattr(n.func.value, "id", "") == "httpx" and n.func.attr in (
                "get", "post", "put", "delete", "head", "request", "stream", "Client", "AsyncClient") and not any(k.arg in ("verify", None) for k in n.keywords)]
    assert not bare, f"these load every certificate anew (tls()): {bare}"

    async def claude_login():  # asked once while its sign-in file stays the same; at once when that changes; an error again after a minute
        asked, was, says, env = [], (run, claude_exe, claude_version), ['{"loggedIn": false}'], os.environ.get("CLAUDE_CONFIG_DIR")

        async def fake(exe, *a, timeout=0):
            asked.append(a)
            return 0, says[0], ""
        with tempfile.TemporaryDirectory() as d:
            os.environ["CLAUDE_CONFIG_DIR"] = d
            globals().update(run=fake, claude_exe=lambda: "claude.exe", claude_version=lambda *a: "9.9")
            try:
                h = Health(d)
                assert [(await h.claude())["status"] for _ in range(3)] == ["not_logged_in"] * 3 and len(asked) == 1, asked
                h._cache["claude"] = (time.monotonic() - 100, h._cache["claude"][1])
                assert (await h.claude())["status"] == "not_logged_in" and len(asked) == 1, "a minute later nothing changed: not asked"
                says[0] = '{"loggedIn": true, "authMethod": "claude.ai"}'
                Path(d, ".credentials.json").write_text("x")
                assert (await h.claude())["status"] == "ready" and len(asked) == 2, "signed in: seen at the next look"
                h._cache["claude"] = (time.monotonic() - CLAUDE_LOGIN_S - 1, h._cache["claude"][1])
                says[0] = "?"
                assert (await h.claude())["status"] == "error" and len(asked) == 3
                h._cache["claude"] = (time.monotonic() - 61, h._cache["claude"][1])
                assert (await h.claude())["status"] == "error" and len(asked) == 4, "an error is asked again after a minute"
            finally:
                globals().update(run=was[0], claude_exe=was[1], claude_version=was[2])
                os.environ.pop("CLAUDE_CONFIG_DIR") if env is None else os.environ.update(CLAUDE_CONFIG_DIR=env)
    asyncio.run(claude_login())

    async def light_ollama():  # its list once in OLLAMA_LIST_S, its version in between; gone is gone at once
        global ollama_lost
        h, was, asked, dead, names = Health(), (httpx.AsyncClient, ollama_lost), [], [], ["m"]

        class Client:
            def __init__(self, **k): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *a): pass
            async def get(self, url):
                asked.append(url.rsplit("/", 1)[1])
                if dead:
                    raise httpx.ConnectError("closed")
                return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"models": [{"name": n} for n in names]})
        httpx.AsyncClient, ollama_lost = Client, lambda: "its folder can't be read"

        async def look():
            h.invalidate("ollama")
            r = await h.ollama()
            return r["status"], [m["name"] for m in r["models"] if not m["remote"]]
        try:
            assert [await look() for _ in range(3)] == [("online", ["m"])] * 3 and asked == ["tags", "version", "version"], asked
            names.append("new")
            h._ollama_listed -= OLLAMA_LIST_S + 1
            assert await look() == ("online", ["m", "new"]) and asked[-1] == "tags", "a model pulled meanwhile is there by then"
            h.invalidate()
            await h.ollama()
            assert asked[-1] == "tags", "everything looked at again: its list too"
            dead.append(1)
            assert (await look())[0] == "offline" and asked[-1] == "version"
            dead.clear()
            names.clear()
            h._ollama_listed = None
            await look()
            await look()
            assert asked[-2:] == ["tags", "tags"], "an empty list isn't kept"
        finally:
            httpx.AsyncClient, ollama_lost = was
    asyncio.run(light_ollama())

    async def slow_ollama():  # one late answer isn't an outage; no answer for OLLAMA_SLOW_S, or a closed port, is
        h, was, err = Health(), httpx.AsyncClient, httpx.ReadTimeout("slow")

        class Client:
            def __init__(self, timeout, **k): self.limit = timeout
            async def __aenter__(self): return self
            async def __aexit__(self, *a): pass
            async def get(self, url):
                if self.limit < 5:
                    raise err
                return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"models": [{"name": "m"}]})
        httpx.AsyncClient = Client
        try:
            got = [(await h.ollama()).get("status")]  # (never answered yet: it may well be starting)
            for ago, err in ((5, httpx.ReadTimeout("slow")), (OLLAMA_SLOW_S + 1, httpx.ReadTimeout("slow")), (5, httpx.ConnectError("closed"))):
                h.invalidate("ollama")
                h._ollama_seen = (time.monotonic() - ago, {"status": "online", "models": [{"name": "m"}]})
                now = await h.ollama()
                got.append(now["status"])
                assert now["status"] == "offline" or "last answer was 5 s ago" in now["detail"], "a kept answer says that it is one"
            err = httpx.ReadTimeout("slow")
            for limit in (10, 2):  # (asked patiently once: the quick checks after it know it is there)
                h.invalidate("ollama")
                got.append((await h.ollama(limit))["status"])
        finally:
            httpx.AsyncClient = was
        return got
    assert (got := asyncio.run(slow_ollama())) == ["offline", "online", "offline", "offline", "online", "online"], got
    _db = os.environ.get("MONDAY_DB")
    try:
        os.environ["MONDAY_DB"] = "test.db"
        if sys.platform == "win32":  # the shortcut only read, on a thread of its own as in Core.start: it must not fault (2026-12-24)
            import subprocess
            _r = subprocess.run([sys.executable, "-c", "import faulthandler, sys, threading; faulthandler.enable(); sys.path.insert(0, sys.argv[1]); from core import probes; "
                                 "t = threading.Thread(target=probes._startup_link_here, args=(sys.argv[1], False)); t.start(); t.join(); print('done')", str(ROOT)],
                                env={k: v for k, v in os.environ.items() if k != "MONDAY_DB"}, capture_output=True, text=True, timeout=60)
            assert "done" in _r.stdout and "access violation" not in _r.stderr, _r.stderr[-400:]
        assert _startup_link_here("D:/a copy under test", False) is None, "a test Core has no say in what Windows starts"
    finally:
        os.environ.pop("MONDAY_DB") if _db is None else os.environ.__setitem__("MONDAY_DB", _db)
    import subprocess
    # looking at a project runs nothing the project's own git settings name: a file monitor, a hook, a diff program (2026-12-23)
    with tempfile.TemporaryDirectory() as d:
        repo, ran = Path(d) / "repo", Path(d) / "ran.txt"
        repo.mkdir()
        g_ = lambda *a: subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))  # noqa: E731
        g_("init", "-q")
        (repo / "a.txt").write_text("one\n", encoding="utf-8")
        g_("add", ".")
        g_("-c", "user.email=check@example.invalid", "-c", "user.name=Check", "commit", "-qm", "one")
        (repo / "a.txt").write_text("two\n", encoding="utf-8")
        for name in ("monitor.sh", "differ.sh", "hooks/post-index-change"):
            f_ = repo / ".git" / name
            f_.parent.mkdir(exist_ok=True)
            f_.write_text(f"#!/bin/sh\necho {name} >> '{ran.as_posix()}'\n", encoding="utf-8", newline="\n")
        g_("config", "core.fsmonitor", (repo / ".git" / "monitor.sh").as_posix())
        g_("config", "diff.external", (repo / ".git" / "differ.sh").as_posix())
        ran.unlink(missing_ok=True)  # (this check's own git ran them)

        async def look():
            return await git_dirty(repo), await git_diff(repo)
        from . import watch
        (dirty, diff), now_ = asyncio.run(look()), watch.git_now(str(repo))
        assert dirty == {"a.txt"} and "+two" in diff["patch"] and "a.txt" in diff["stat"] and now_["changed"] == ["a.txt"], (dirty, diff, now_)
        assert not ran.exists(), f"a project's own git settings ran a program: {ran.read_text(encoding='utf-8').split()}"
    m_, asked_ = Metrics(), []
    m_._gpu_ok, real_run = True, run

    async def smi(*a, **k):
        asked_.append(a[0])
        return 0, "RTX, 5, 100, 4096", ""
    globals()["run"] = smi
    try:
        s_ = asyncio.run(m_.sample())
        assert not asked_, "the graphics card is asked when the owner asks about this PC, never every few seconds (nvidia-smi 14,400 times a day)"
        assert asyncio.run(m_.gpu())["util"] == 5.0 and asked_ == ["nvidia-smi"] and s_["cpu"] is not None, (asked_, s_)
    finally:
        globals()["run"] = real_run
    import tempfile

    async def looped(stuck):  # a loop that turns writes nothing; one that is stuck, the line it is stuck at
        with tempfile.TemporaryFile("w+") as f:
            t = asyncio.ensure_future(stuck_trace(1, 0.05, f))
            await asyncio.sleep(1.5)
            if stuck:
                time.sleep(1.5)
            t.cancel()
            await asyncio.gather(t, return_exceptions=True)
            f.seek(0)
            return f.read()
    assert asyncio.run(looped(False)) == "" and "in looped" in (_t := asyncio.run(looped(True))) and "most recent call first" in _t, _t[:400]

    async def stood(clock=None):  # a short stand: its length alone, no list of lines
        with tempfile.TemporaryFile("w+") as f:
            t = asyncio.ensure_future(stuck_trace(30, 0.05, f, 0.3, clock))
            await asyncio.sleep(0.1)
            time.sleep(0.8)
            await asyncio.sleep(0.2)
            t.cancel()
            await asyncio.gather(t, return_exceptions=True)
            f.seek(0)
            return f.read()
    assert "Monday stood still for" in (_t := asyncio.run(stood())) and "say where" not in _t and "most recent call" not in _t, _t[:400]
    assert "stood still" not in asyncio.run(stood(lambda: 5.0)), "asleep meanwhile: no stand"
    here = mandatory()
    assert here["ok"], f"this PC is missing something Monday needs: {here['detail']}"
    print("probes self-check: OK")
