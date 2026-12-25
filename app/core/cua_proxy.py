"""MCP stdio server between Monday's screen agent and cua-driver: only the desktop tools Monday hands an AI, in Monday's words.

The agent's harness starts this through ACP `mcpServers` (workers.ScreenAgent). It runs `cua-driver mcp --direct`, offers TOOLS and Monday's own
do_steps and paste_text, and refuses calls to anything else. An allow-list, not a deny-list: tools a future driver adds (installs, recordings,
clipboard…) stay out until someone adds them here. A window is told shortly, an act ends with a look at what it did, and several acts go in one
call (docs/adr/0052).
Run directly for a self-check: python -m core.cua_proxy --check
"""
import asyncio
import base64
import hashlib
import io
import itertools
import json
import math
import os
import queue
import re
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request

ACTS = {"click", "double_click", "right_click", "scroll", "type_text", "press_key", "hotkey", "set_value", "invoke_menu", "bring_to_front",
        "paste_text", "drag", "do_steps"}
# Monday's own act (the driver never sees it): a text in one exact paste. type_text sends a key per character (WM_CHAR):
# slow for a prompt, and code, URLs and non-English text came out wrong (2026-11-01 audit). Monday's own hands paste long text through the
# clipboard (computer.insert); this gives an agent the same, behind the guard below, with the clipboard checked and the owner's put back.
PASTE = "paste_text"
PASTE_REPEAT_S = 60.0   # the same text into the same app again this soon is refused unless `again`: no blind repeats
PASTE_CLICK_WAIT_S = 10.0
PRESS, PRESS_SETTLE_S = "own_press", 0.4  # again()'s word for a hotkey Monday presses itself; the app's time to act on it
LAUNCH_WAIT_S = 6.0     # the browser's new window (new_window), at most
ACT_WAIT_S = 20.0       # an act Monday does again itself (again()): the driver's answer, at most
LANDED_CHARS = 60       # after a paste: the field that has the keyboard is read back for this much of the text's start
MINE = ("Monday's own window, notch and pet are the owner's: an agent may not act on them (only the owner answers Monday's approvals). "
        "Work on the other apps.")
MINE_TTL_S = 5.0  # Monday's own processes looked up again at most this often (its window restarts with a new pid)
_mine = (0.0, frozenset())
# Monday's cursor (the owner, 2026-10-24: "it should be using its cursor"): cua-driver acts in the background (UIA Invoke, posted keys) and
# draws nothing for it, so an agent's work was invisible. The driver can draw an agent cursor of its own over the screen (a session's
# overlay; the owner's real mouse never moves). One arrow (2026-12-22, the owner: "im getting this as two"): every act carries this session, as
# an act without one drew the driver's own second arrow beside it, and glided twice. The acts in GLIDES take the arrow there themselves and land
# with it; the others don't move it, so it is moved for them.
CURSOR = "monday"          # the driver session that owns the cursor
GLIDES = {"click", "double_click", "right_click", "type_text", "set_value", "paste_text", "drag"}  # (paste_text: by its own click)
NO_SESSION = {"bring_to_front", "paste_text"}  # acts whose driver call takes no session
CURSOR_IDLE_MS = 5000      # it leaves the screen: Core and each agent have a driver, so one that is done must not stay beside the next
CURSOR_WAIT_S = 5.0        # one cursor call's answer, at most
# DeepSeek's window pointer (docs/adr/0053), beside its harness: an arrow that glides to each spot and a border round the window worked in. Without that
# folder the driver's arrow does it, as before.
POINTER_EXE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "deepseek-harness", "pointer", "dsh-cua-animator.exe")
POINTER_MS = 1500          # one glide and press, at most: the program answers by then
PRESSES = {"click": 1, "right_click": 1, "double_click": 2, "paste_text": 1}  # acts it shows as presses; the others it only travels for
DRAG_MS = 500
FRAMES_MAX = 2000          # element centres kept from the latest snapshots
# Before it acts it asks Monday (Core's Monday.hand, docs/adr/0056): what a window says can hold orders, so what isn't in the owner's own words waits for
# their yes, as do Send, Pay and Delete. Core answers within its 50 s hold, and the agent's client gives a call about a minute.
HAND_WAIT_S = 55.0
SEEN_KEPT = 20             # windows read since the last act, told with the next one


def ask_monday(body, wait=HAND_WAIT_S):
    """Monday's answer to `body`: {"go": True}, {"go": False, "why"} or {"wait": True}. None outside a session of Monday's (a test, a bench). No answer: no act."""
    token = os.environ.get("MONDAY_MCP_TOKEN")
    if not token:
        return None
    try:
        req = urllib.request.Request(f"{os.environ['MONDAY_MCP_CORE']}/api/mcp/gateway/hand", json.dumps(body).encode(),
                                     {"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=wait) as r:
            return json.load(r)
    except Exception as e:
        print(f"ask_monday: {type(e).__name__}: {e}", file=sys.stderr)
        return {"go": False, "why": "Monday isn't answering, so nothing was done."}


def frames_of(result, frames):
    """A get_window_state result's elements: each one's centre on the screen by its token (the driver's frames are screen pixels)."""
    for e in ((result or {}).get("structuredContent") or {}).get("elements") or []:
        f = e.get("frame") if isinstance(e, dict) else None
        if f and e.get("element_token"):
            frames[e["element_token"]] = (f["x"] + f["w"] / 2, f["y"] + f["h"] / 2)
    while len(frames) > FRAMES_MAX:
        frames.pop(next(iter(frames)))


def again(name, args, said):
    """A refusal that says nothing was done, for a reason Monday can put right: the calls that do it now ([(tool, args), …]; the last one's answer
    is the agent's). None: the refusal stands. The agent did the same a turn later, and a turn is 15-100 s of a free AI: TASK-2026-0706 spent
    four turns on these, and its AI dropped before the last (2026-12-21). Text goes in by Monday's own paste, which reads the field back: the driver's
    foreground typing said "Typed 16 char(s)" while Chrome's address bar held something else."""
    pid, wid, _ = address(args)
    if name == "launch_app" and "temporarily unavailable" in said:  # (Windows' app list, slow for a moment: "retry"; the agent took Notepad's old .exe instead)
        return [(name, args)]
    if "window_minimized" in said and pid is not None and wid is not None:
        return [("bring_to_front", {"pid": pid, "window_id": wid}), (name, args)]
    if name == "hotkey" and "AcceleratorKey" in said:  # (a Store app, e.g. Notepad's Ctrl+N: the driver says so in the foreground too, 2026-12-22)
        return [(PRESS, args)]
    if args.get("delivery_mode") != "foreground" and "Background delivery is not available" in said:
        return [(PASTE if name == "type_text" and args.get("x") is None else name, {**args, "delivery_mode": "foreground"})]
    return None


def on_screen(point):
    """Is the point on a display? True where that can't be told (off Windows)."""
    if sys.platform != "win32":
        return True
    import ctypes
    from ctypes import wintypes
    hands()  # (core.computer makes this process count in real pixels, as the driver does)
    u = ctypes.windll.user32
    u.MonitorFromPoint.argtypes, u.MonitorFromPoint.restype = [wintypes.POINT, wintypes.DWORD], ctypes.c_void_p
    return bool(u.MonitorFromPoint(wintypes.POINT(round(point[0]), round(point[1])), 0))


def cursor_point(name, args, frames):
    """Where an acting call lands, when a snapshot placed its element (a token is "<snapshot_id>:<element_index>"), else None. None off every
    display too: a minimized window's controls are at -31606, and a cursor sent there froze the driver, that act and every later one with it
    (2026-12-22, live: no answer for 74 s)."""
    if name not in ACTS or not isinstance(args, dict):
        return None
    token = args.get("element_token") or (f"{args['snapshot_id']}:{args['element_index']}"
                                          if args.get("snapshot_id") and args.get("element_index") is not None else None)
    point = frames.get(token)
    return point if point and on_screen(point) else None


def glide_ms(was, point):
    """How long the cursor takes: OpenAI's Sky arrives in 135 ms at 120 px, 450 at 480, 570 at 1000 (its spring, read 2026-12-22); the driver's own
    pace was 500-2000. Never 0: that is the driver's word for its own pace."""
    return round(min(500, 90 + 0.4 * math.dist(was, point))) if was and point else 250


def cursor_calls(name, point, was, drawn=False):
    """The driver calls before an act (`name`; None: only show it) at `point`, the cursor last sent to `was`: its session (the driver ends an idle
    one, and an act in an ended one is refused; 2 ms, nothing when it is there), its pace, and the move where the act doesn't glide itself.
    `drawn`: DeepSeek's pointer is there already (Pointer.go), so the driver's stays off (and its clicks take 20 ms, not 420)."""
    calls = [("start_session", {"session": CURSOR}), ("set_agent_cursor_enabled", {"session": CURSOR, "enabled": not drawn})]
    if drawn:
        return calls
    calls = [*calls,
             ("set_agent_cursor_motion", {"session": CURSOR, "glide_duration_ms": glide_ms(was, point), "idle_hide_ms": CURSOR_IDLE_MS,
                                          "turn_radius": 1})]  # straight there: its own 80 px turned like a car, 1.8 times the way going back
    if point and name not in GLIDES:
        calls.append(("move_cursor", {"session": CURSOR, "x": round(point[0]), "y": round(point[1]), "scope": "window"}))
    return calls


def window_at(point):
    """The top-level window at a screen point, None where there is none (or off Windows)."""
    if sys.platform != "win32" or not point:
        return None
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32")
    u.WindowFromPoint.argtypes, u.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
    u.GetAncestor.argtypes, u.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
    return u.GetAncestor(u.WindowFromPoint(wintypes.POINT(round(point[0]), round(point[1]))), 2)


def corner(wid):
    """The window's top left on the screen, in real pixels, without its invisible frame: what DeepSeek's pointer counts from."""
    import ctypes
    from ctypes import wintypes
    hands()  # (this process counts in real pixels, as above)
    r = wintypes.RECT()
    if ctypes.WinDLL("dwmapi").DwmGetWindowAttribute(wintypes.HWND(wid), 9, ctypes.byref(r), 16):
        raise OSError("the window is gone")
    return r.left, r.top


class Pointer:
    """DeepSeek's pointer program (JSON lines, one answer each): go() before an act answers when the arrow has arrived and the input is due, done() after
    it. It draws in the window's own place in the pile, clicks fall through it, and it leaves with this process. Anything wrong with it: off for good, and
    the driver's arrow shows the way again; only too slow (a starved PC) gets a second chance. `rest_s` after the last act the arrow leaves the screen, and its program ends (Core's, which would keep it
    for ever) or waits for the next act (`keep`: an agent's, back in 0.1 s)."""

    START_S = 10  # its first start from a cold disk: 1.9 s

    def __init__(self, exe=POINTER_EXE, rest_s=CURSOR_IDLE_MS / 1000, keep=False):
        self.argv = [exe] if isinstance(exe, str) else exe
        self.off, self.rest_s = sys.platform != "win32" or not os.path.isfile(self.argv[-1]), rest_s
        self.keep, self.slow = keep, False
        self.proc, self.said, self.n, self.wid, self.timer, self.lock = None, None, 0, None, None, threading.RLock()

    def ask(self, method, **a):
        with self.lock:
            if self.off:
                return False
            try:
                first = self.proc is None
                if first:
                    self.proc = subprocess.Popen(self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    self.said = queue.Queue()
                    threading.Thread(target=self.read, args=(self.proc.stdout, self.said), daemon=True).start()
                self.n += 1
                self.proc.stdin.write((json.dumps({"id": self.n, "method": method, "owner": CURSOR, **a}) + "\n").encode())
                self.proc.stdin.flush()
                until = time.monotonic() + POINTER_MS / 1000 + (self.START_S if first else 2)
                while True:
                    r = json.loads(self.said.get(timeout=max(0.01, until - time.monotonic())))
                    if r.get("id") == self.n:
                        return "error" not in r
            except (OSError, ValueError, AttributeError, queue.Empty) as e:  # (gone, talking nonsense, or silent: that once may be a busy PC)
                self.off, self.slow = self.slow or not isinstance(e, queue.Empty), True
                self.close()
                return False

    @staticmethod
    def read(f, q):
        for line in f:
            q.put(line)
        q.put(b"null")  # (it ended: whoever waits is told now, not at the time limit)

    def go(self, name, args, point, wid=None):
        """The pointer to where the act `name` lands in window `wid` (else the one at `point`, a screen spot); a key or a menu only lights the border
        (done). True once its input is due; False: it isn't there, the driver's arrow does it."""
        args = args or {}
        with self.lock:
            if self.timer:
                self.timer.cancel()
                self.timer = None
            if self.off:
                return False
            try:
                wid = wid or window_at(point)
                left, top = corner(wid) if wid and point else (0, 0)
            except OSError:  # (gone, or hidden: nothing to point at)
                return True
            if self.wid not in (None, wid):
                self.ask("clear")  # one arrow: the last window's leaves as this one's comes
            self.wid = wid
            x, y = (point[0] - left, point[1] - top) if point else (args.get("x", args.get("from_x")), args.get("y", args.get("from_y")))
            if not wid or not all(isinstance(v, (int, float)) for v in (x, y)):
                return not self.off
            gesture = ({"kind": "drag", "toX": args["to_x"], "toY": args["to_y"], "durationMs": DRAG_MS} if name == "drag" and "to_x" in args and "to_y" in args
                       else {"kind": "click", "count": PRESSES[name], "holdMs": 0} if name in PRESSES else {"kind": "move"})
            return self.ask("point", window=str(wid), timeoutMs=POINTER_MS, pointer={"x": x, "y": y, "gesture": gesture})

    def done(self):
        """The act is over: the border lights, and the pointer rests where it is."""
        with self.lock:
            if self.wid and not self.off:
                self.ask("settle", window=str(self.wid))
            if self.proc is not None:
                self.timer = threading.Timer(self.rest_s, self.rest)
                self.timer.daemon = True
                self.timer.start()

    def rest(self):
        """No act for rest_s: the arrow leaves the screen."""
        with self.lock:
            if self.timer is None:  # (the next act began while this waited for the lock)
                return
            if self.keep:
                self.ask("clear")
                self.wid = None
            else:
                self.close()

    def close(self):
        with self.lock:
            if self.proc is not None:
                self.proc.kill()  # (it keeps nothing, and what it drew goes with it)
            self.proc = self.wid = None


def in_session(name, args):
    """An act's arguments in Monday's cursor session, whatever session the agent named: one arrow."""
    return {**(args or {}), "session": CURSOR} if name in ACTS and name not in NO_SESSION else args or {}


def mondays_pids():
    """The desktop app's processes (`-m core.desktop`: its window, notch, pet, marks), looked up at most every MINE_TTL_S."""
    global _mine
    if time.monotonic() - _mine[0] > MINE_TTL_S:
        import psutil
        pids = set()
        for p in psutil.process_iter(["pid", "cmdline"]):
            try:
                if "core.desktop" in " ".join(p.info["cmdline"] or ()):
                    pids.add(p.info["pid"])
            except (psutil.Error, TypeError):
                continue
        _mine = (time.monotonic(), frozenset(pids))
    return _mine[1]


def address(args):
    """Where an act lands as the agent said it: (pid, window_id, by an element), ids as ints (digit strings too) and cua-driver's own window
    `target` {kind: window, pid, window_id} unwrapped, so no guard reads a different place than the driver acts on (2026-11-30 review: a
    `target` or a string pid got past Monday's own-window guard). ValueError: a target Monday can't read."""
    a = args if isinstance(args, dict) else {}
    pid, wid, t = a.get("pid"), a.get("window_id"), a.get("target")
    if t is not None:
        if not isinstance(t, dict) or t.get("kind") not in ("window", "display", "desktop"):
            raise ValueError(f"unreadable target: {str(t)[:80]}")
        if t.get("kind") == "window":
            pid, wid = t.get("pid", pid), t.get("window_id", wid)

    def num(v):
        return int(v) if isinstance(v, str) and v.strip().isdigit() else v if isinstance(v, int) and not isinstance(v, bool) else None
    return num(pid), num(wid), bool(a.get("element_token") or a.get("snapshot_id"))


def target_pid(args):
    """The process an acting call reaches: its pid, else its window's (window_id), else the window under x, y, else the window with the
    keyboard (keys and typing go there). None when the OS doesn't say."""
    pid, wid, _ = address(args)
    if pid is not None:
        return pid
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    if wid is not None:
        hwnd = wid
    elif isinstance(args.get("x"), (int, float)) and isinstance(args.get("y"), (int, float)):
        hwnd = u.GetAncestor(u.WindowFromPoint(wintypes.POINT(int(args["x"]), int(args["y"]))), 2)  # GA_ROOT
    else:
        hwnd = u.GetForegroundWindow()
    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value or None


def mondays_chrome(pid):
    """Is `pid` Monday's own research Chrome (its profile in the command line, as chrome.Chrome.mine has it)? The owner never sees that window."""
    import psutil
    hands()
    from core.chrome import PROFILE
    line = " ".join(psutil.Process(pid).cmdline()).lower().replace("\\", "/")
    return any(str(p).lower().replace("\\", "/") in line for p in (PROFILE, PROFILE.with_name("edge-profile")))


def theirs(h, exe, mine):
    """The owner's windows of a program ("chrome.exe"), the one used last first: never Monday's own Chrome's."""
    return [w for w in h.windows() if w.process.lower() == exe.lower() and not mine(w.pid)]


def launched(exe, wins, before):
    """launch_app's answer in Monday's words: the first window's process and its windows, the new ones first."""
    wins = sorted(wins, key=lambda w: w.hwnd in before)
    wins = [w for w in wins if w.pid == wins[0].pid]
    rows = "\n".join(f'- "{w.title}" [window_id: {w.hwnd}]{"" if w.hwnd in before else " (new)"}' for w in wins)
    return {"content": [{"type": "text", "text": f"Launched {exe} (pid {wins[0].pid}), the owner's own.\n\nWindows:\n{rows}\n"
                                                 f"Call get_window_state(pid: {wins[0].pid}, window_id) to inspect."}],
            "structuredContent": {"pid": wins[0].pid, "windows": [{"window_id": w.hwnd, "title": w.title} for w in wins]}}


def covered(wid):
    """Is that window behind others (nothing of it at its middle and near its corners)? A browser stops drawing there, and what its controls say goes stale:
    live 2026-12-22 a message was sent and the field still held it."""
    try:
        import ctypes
        from ctypes import wintypes
        u, r = ctypes.WinDLL("user32"), wintypes.RECT()
        u.WindowFromPoint.argtypes, u.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
        u.GetAncestor.argtypes, u.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
        if not u.GetWindowRect(wintypes.HWND(wid), ctypes.byref(r)):
            return False
        at = [wintypes.POINT(int(r.left + (r.right - r.left) * x), int(r.top + (r.bottom - r.top) * y)) for x, y in ((.5, .5), (.15, .2), (.85, .2), (.15, .8), (.85, .8))]
        return all(u.GetAncestor(u.WindowFromPoint(p), 2) != wid for p in at)
    except Exception:  # (no Windows, a window gone: not known, so not said)
        return False


def front_window():
    """The window in front (its hwnd), None off Windows: a paste goes only into the very window it was told, not another of its app's."""
    if sys.platform != "win32":
        return None
    import ctypes
    return ctypes.windll.user32.GetForegroundWindow() or None


def own_press(args, h, front=front_window):
    """A key combination by Monday's own hands -> (ok, words): only with that very window in front, never into another."""
    pid, wid, _ = address(args)
    wid = wid or next((w.hwnd for w in h.windows() if w.pid == pid), None)
    keys = "+".join(args["keys"])
    if not wid or not h.activate(wid) or front() != wid:
        return False, f"Windows kept another window in front, so {keys} was not pressed."
    h.press(args["keys"])
    time.sleep(PRESS_SETTLE_S)
    return True, f"Pressed {keys} in that window. Read it to see what it did."


def last_profile(exe):
    """The profile folder ("Profile 1") a Chromium browser was last used in, by its own "Local State" file; None for a browser it isn't known of."""
    home = {"chrome.exe": "Google/Chrome", "msedge.exe": "Microsoft/Edge", "brave.exe": "BraveSoftware/Brave-Browser"}.get(exe.lower())
    try:
        with open(os.path.join(os.environ["LOCALAPPDATA"], home, "User Data", "Local State"), encoding="utf-8") as f:
            return json.load(f)["profile"]["last_used"] or None
    except (OSError, KeyError, TypeError, ValueError):
        return None


def web_address(u):
    """A web address for the browser's command line, never one of its switches or a file of the owner's. ValueError: it isn't one."""
    u = str(u).strip()
    u = u if "://" in u else ("http://" if re.match(r"(localhost|127\.|\[::1\])", u) else "https://") + u
    if not re.fullmatch(r"https?://[\w\[][\w.:\[\]-]*(?:[/?#][^\s\"'<>]*)?", u):
        raise ValueError(f"{u[:80]} isn't a web address")
    return u


def new_window(args, h, mine=mondays_chrome, profile=last_profile, run=subprocess.Popen):
    """launch_app of a browser the owner has open, Monday's own way: a new window in the profile they used last, asked of the browser itself (no
    keys and nothing brought to the front: Ctrl+N failed while the owner was typing elsewhere). The driver's launch took 20-27 s and brought up
    Chrome's "Who's using Chrome?" page, which has no address bar (2026-12-22, live: that page is on at every start here). None: not a browser
    by name, none of its windows open, or no new one came: the driver's launch, as before."""
    b = h.browser_named(str(args["name"])) if args.get("name") and set(args) <= {"name", "urls"} else None
    if not b:
        return None
    urls = [web_address(u) for u in args.get("urls") or []]
    exe = os.path.basename(b["exe"])
    before, last = {w.hwnd for w in theirs(h, exe, mine)}, profile(exe)
    if not before or not last:  # (not open: started here, it would be this short-lived process's child)
        return None
    run([b["exe"], f"--profile-directory={last}", "--new-window", *urls])
    return newcomer(exe, before, h, mine)


def newcomer(exe, before, h, mine=mondays_chrome):
    """launch_app's answer once a window of the owner's `exe` that isn't in `before` is there; None: none came in LAUNCH_WAIT_S."""
    end = time.monotonic() + LAUNCH_WAIT_S
    while time.monotonic() < end:
        time.sleep(0.1)
        now = theirs(h, exe, mine)
        if any(w.hwnd not in before for w in now):
            return launched(exe, now, before)
    return None


def owners_app(res, before, h, mine=mondays_chrome):
    """launch_app's answer when the driver named Monday's own Chrome for the owner's (2026-12-22, live: with both open, it gave the research
    one's pid, off the screen's edge): the owner's windows of that program instead. None: the answer is right as it is."""
    pid = (res.get("structuredContent") or {}).get("pid")
    if not pid or not mine(pid):
        return None
    import psutil
    exe = os.path.basename(psutil.Process(pid).exe())
    wins = theirs(h, exe, mine)
    return launched(exe, wins, before) if wins else {"isError": True, "content": [{"type": "text", "text": (
        "Only Monday's own research browser is open, which the owner can't see; their own didn't open. Nothing was done in it.")}]}


def pid_windows(pid):
    """The app windows of `pid` (core.computer.windows: visible, titled, top-level), top of the z-order first."""
    return [w for w in hands().windows() if w.pid == pid]


def which_window(pid, wins):
    """An act that names a pid with more than one window, and no window_id or element of one, would land in "the pid's first visible
    window" (the driver's default): the words that ask which one."""
    return (f"pid {pid} has {len(wins)} windows: " + "; ".join(f"window_id {w.hwnd}: {w.title[:60]}" for w in wins[:8]) + ". Two windows of "
            "one app share a pid (a browser's ChatGPT and Claude, Bench Chat and Bench Code): pass the window_id of the one you mean, or an "
            "element_token read from it. Nothing was done.")


# -- what an agent reads, and several acts in one call (docs/adr/0052, 2026-12-22) ------------------------------------------------------------
# After OpenAI's Sky and Claude's computer use, both read closely: a look is the window's picture and a short list of what can be acted on (the
# rest is asked for by name), acts that belong together go in one call and stop at the first that fails, and every act ends with a look. The
# driver's own answers were 42,000-52,000 characters a window and its tool texts 47,000 more: TASK-2026-0739 ran out of room in nine turns.
LOOK_CHARS, AFTER_CHARS = 12000, 7000   # a window as the agent asked to see it; the same after an act
FIELD_CHARS, NAME_CHARS = 1500, 160     # what a field holds (the work itself), any other control's words
DRAWN_MAX = 30                          # lines Windows' own OCR reads in the picture that no control says
LOOK_WAIT_S, LAUNCH_ANSWER_S = 30.0, 45.0   # the driver's answer, at most
LOAD_WAIT_S = 6.0                       # a window just opened: looked at until it stops changing, at most
SETTLE_S, MORE_S, STEP_GAP_S = 0.35, 0.8, 0.15  # an app's time to show what an act did; once more when nothing changed; between two steps
STEPS_MAX, STEPS_MAX_S, WAIT_MAX_S = 12, 40.0, 5.0  # (the agent's MCP client gives a call 60 s)
ROW = re.compile(r'^(\s*)- (?:\[(\d+)\] )?(\w+)(?: "(.*?)")?(?: \[((?:[a-z_]+=).*)\])?$', re.S)
VALUE = re.compile(r'(?:^| )value="(.*?)"(?= [a-z_]+=|$)', re.S)
SAYS = {"Hyperlink": "link", "TabItem": "tab", "ListItem": "item", "TreeItem": "item", "DataItem": "row", "Edit": "field", "ComboBox": "dropdown",
        "MenuItem": "menu", "Document": "page"}
FIELDS = {"Edit", "ComboBox", "Document", "Spinner"}
CLICKS = {"click", "double_click", "right_click"}
PICKED = FIELDS | {"ListItem", "TabItem", "TreeItem", "DataItem", "RadioButton"}  # a second click on one does no harm (a button may be a switch)
TYPED = {"type", "type_text", "paste", "paste_text", "key", "keys", "press", "press_key", "hotkey"}  # do_steps' acts that need the window in front
IDLE = {"Separator", "ScrollBar", "Thumb", "TitleBar", "Window"}
BOXES = {"Group", "Pane", "Image", "Custom", "List", "Tab", "ToolBar", "StatusBar", "Menu", "MenuBar", "Table", "DataGrid", "Tree", "Header"}


def _tool(words, need=(), **props):
    kinds = {"i": {"type": "integer"}, "n": {"type": "number"}, "s": {"type": "string"}, "b": {"type": "boolean"},
             "ss": {"type": "array", "items": {"type": "string"}}, "steps": {"type": "array", "items": {"type": "object"}},
             "todos": {"type": "array", "items": {"type": "object", "properties": {"content": {"type": "string"}, "status": {"enum": ["pending", "in_progress", "completed"]}}}}}
    made = {}
    for k, v in props.items():
        kind, _, says = v.partition(" ")
        made[k] = {**kinds[kind], **({"description": says} if says else {})}
    return {"description": words, "inputSchema": {"type": "object", "properties": made, **({"required": list(need)} if need else {})}}


# Five tools (docs/adr/0052). The driver's own texts and options took 47,000 characters of every turn, and with its single acts beside do_steps a free AI
# made one act a turn, 3-33 s each (live 2026-12-22): the acts go through do_steps alone, one or many.
TODOS = "todos your whole to-do as it stands now, for the owner's screen"  # (read by workers.Acp off the call itself; nothing here uses it)
_STEP = ("click, double_click, right_click, type (text; its element is clicked first), paste (what was just copied), key (keys: [\"ctrl\", \"l\"], [\"enter\"]), "
         "scroll (direction, amount), drag (x, y, to_x, to_y), set_value (value: it replaces everything the field holds), menu (path: [\"File\", \"Save as\"]) or wait (seconds)")
TOOLS = {
    "list_windows": _tool("The open windows: app, pid, title, window_id, and which one is in front."),
    "list_apps": _tool("The apps that are running or installed."),
    "launch_app": _tool("Open an app by its name, or web addresses (urls) in the browser you name, else in the owner's default one. A browser opens a new window of its "
                        "own. steps: the first acts in it, as in do_steps. Shows you the window.", name="s", urls="ss", path="s", steps="steps", todos=TODOS),
    "get_window_state": _tool("Look at a window: its picture (if you can see pictures), its controls with their numbers and what they hold, and words that are "
                              "only drawn in it with their x, y. A long window is shortened: query finds the rest.", ("pid", "window_id"),
                              pid="i", window_id="i", query="s only the controls whose words contain this"),
}
STEPS_TOOL = {"name": "do_steps", **_tool(
    "Act in a window: one act or, better, all the next ones you already know, in order, in one call. It stops at the first that fails or changes nothing and always ends by "
    "showing you the window. For example, to open a chat and write in it: [{\"do\": \"click\", \"element\": 31}, {\"do\": \"type\", \"text\": \"Asha Rao\"}, "
    "{\"do\": \"wait\", \"seconds\": 1}, {\"do\": \"click\", \"name\": \"Asha Rao\"}, {\"do\": \"click\", \"name\": \"Type a message\"}, {\"do\": \"type\", \"text\": "
    "\"hello\"}]. do: " + _STEP + ". Where: element (a number from your last look), name (a control's words, also one that only shows up during the steps; "
    "it has to fit just one control) or x and y in the picture.", ("pid", "window_id", "steps"),
    pid="i", window_id="i", steps="steps", todos=TODOS)}


def squash(text, most=NAME_CHARS):
    t = " ".join(str(text or "").split())
    return t if len(t) <= most else t[:most - 1] + "…"


def place(title):
    """What a window's title names, without what ticks by itself in it: unread counts, clocks, percentages, an unsaved mark."""
    return " ".join(re.sub(r"\(\d+\+?\)|\d+(?:[:.]\d+)+|\d+\s?%|^[*●•\s]+|[*●•]", " ", title or "").split()).casefold()


def rows_of(md, els=()):
    """The driver's tree as [(row, must stay)]: a control's number, kind, words and what it holds; its ids, action names, empty boxes and words its
    parent already said are left out."""
    by, lines = {e.get("element_index"): e for e in els or () if isinstance(e, dict)}, []
    for ln in (md or "").split("\n"):
        if ROW.match(ln) or re.match(r'\s*- (?:\[\d+\] )?[A-Z]\w+ "', ln):
            lines.append(ln)
        elif lines and ln.strip():
            lines[-1] += "\n" + ln  # (words of several lines)
    out, up = [], []  # (up: the kept rows this one is inside of, as (depth, words, kind))
    for ln in lines:
        m = ROW.match(ln)
        if not m:
            continue
        depth, i, kind, name, held = len(m[1]) // 2, m[2], m[3], squash(m[4]), VALUE.search(m[5] or "")
        long = kind in FIELDS and not (held and held[1].startswith(("http:", "https:")))
        value = str(held[1]).strip()[:FIELD_CHARS] if held and long else squash(held[1]) if held else ""
        while up and up[-1][0] >= depth:
            up.pop()
        if kind in IDLE or (name == "System" and kind in ("MenuItem", "MenuBar")) or (name == "Close" and up and up[-1][2] == "TabItem"):
            continue
        if i and name and out and out[-1][2] == name and not out[-1][3]:  # (the same words once more, now with a number to act on)
            out.pop()
            up = [u for u in up if u[1] != name]
        inside = [u for u in up if u[1]]
        if not name and not value and (i is None or kind in BOXES or (kind == "DataItem" and inside)):
            continue
        if kind == "Pane" and i is None or kind == "Image" and not re.search(r"\w{2}", name):
            continue
        if (i is None or kind in ("Text", "DataItem")) and not value and (any(name in u[1] for u in inside) or (out and name in out[-1][2])):
            continue  # (said by the row it is in, or by the one before it)
        e = by.get(int(i)) if i else None
        e = e or {}
        text = " " * min(len(up), 4) + (f"[{i}] " if i else "") + (f"{SAYS.get(kind, kind.lower())} " if i or kind != "Text" else "") + (f'"{name}"' if name else "")
        text = text.rstrip() + (f' holds "{value}"' if value and value != name else "") + (" (selected)" if e.get("selected") else "") \
            + (" (off)" if e.get("enabled") is False else "")
        out.append((text, kind in FIELDS or bool(e.get("selected")), name, i))
        up.append((depth, name, kind))
    return [(t, must) for t, must, *_ in out]


def fit(rows, cap):
    """The rows in `cap` characters: fields and what is selected always, then from the top and from the end (a chat's message box and its last
    words are there); what is left out is counted where it was."""
    left = cap - sum(len(t) + 1 for t, must in rows if must)
    keep = {n for n, (_, must) in enumerate(rows) if must}
    for order, share in ((range(len(rows)), 0.6), (range(len(rows) - 1, -1, -1), 1.0)):
        room = left * share
        for n in order:
            if n in keep:
                continue
            if len(rows[n][0]) + 1 > room:
                break
            keep.add(n)
            room, left = room - len(rows[n][0]) - 1, left - len(rows[n][0]) - 1
    out, gap = [], 0
    for n, (t, _) in enumerate([*rows, ("", False)]):
        if n in keep or n == len(rows):
            out += [f"… {gap} more here: get_window_state with query finds them"] if gap else []
            gap = 0
            out += [t] if n < len(rows) else []
        else:
            gap += 1
    return "\n".join(out)


def drawn(img, said, read):
    """What is only drawn in the window's picture (a canvas, a game, a PDF, an app that names no controls), by Windows' own OCR on this PC: its
    words with their middle in the picture's pixels, less what a control says already. `read(img)`: the OCR's lines."""
    big = img.resize((img.width * 2, img.height * 2))  # (at its own size small text is misread)
    have, out = set(re.findall(r"\w{3,}", said.casefold())), []
    for ln in read(big):
        words = re.findall(r"\w{3,}", ln["text"].casefold())
        if words and sum(w not in have for w in words) * 2 > len(words):
            out.append(f'"{squash(ln["text"], 100)}" at x {round((ln["x"] + ln["w"] / 2) / 2)}, y {round((ln["y"] + ln["h"] / 2) / 2)}')
    return out[:DRAWN_MAX]


def control_named(els, want):
    """The one control whose words are `want`, else the only one that contains them -> its element. ValueError, listing them, when none or several
    fit: a click by a name that also fits the browser's own profile button is how TASK-2026-0740 went round in circles."""
    key = lambda t: " ".join(str(t or "").split()).casefold()  # noqa: E731
    want, els = key(want), [e for e in els or () if isinstance(e, dict) and e.get("element_token")]
    for fits in (lambda e: key(e.get("label")) == want, lambda e: want in key(e.get("label"))):
        hit = {e.get("element_index"): e for e in els if want and fits(e)}
        up = {e.get("element_index"): e.get("parent_index") for e in els}

        def inside(i):
            i, n = up.get(i), 0
            while i is not None and n < 40:
                if i in hit:
                    return True
                i, n = up.get(i), n + 1
            return False
        top = [e for i, e in hit.items() if not inside(i)]  # (a list item and the link in it are one)
        if len(top) == 1:
            return top[0]
        if top:
            raise ValueError(f"{len(top)} controls are called that: " + "; ".join(
                f"[{e['element_index']}] {SAYS.get(e.get('role'), str(e.get('role')).lower())} \"{squash(e.get('label'), 60)}\"" for e in top[:8]) + ". Say which by element")
    raise ValueError("no control is called that")


def same_control(old, i, now):
    """The control numbered `i` in the agent's look, in the window as it is a few steps later -> its element now. ValueError: it isn't there as it was."""
    key = lambda e: (e.get("role"), squash(e.get("label")))  # noqa: E731
    old, now = ([e for e in els or () if isinstance(e, dict) and e.get("element_token")] for els in (old, now))
    was = next((e for e in old if str(e.get("element_index")) == str(i)), None)
    if was is None:
        raise ValueError(f"there was no [{i}] in your last look")
    then, now = ([e for e in els if key(e) == key(was)] for els in (old, now))
    if len(now) != 1 and len(now) != len(then):
        raise ValueError(f"[{i}] isn't there any more as you saw it")
    return now[0] if len(now) == 1 else now[then.index(was)]


def step_act(s, pid, wid, sid):
    """One step of do_steps as (tool, arguments, its words). ValueError: a step that says too little."""
    if not isinstance(s, dict):
        raise ValueError(f"a step is an object with \"do\", not {str(s)[:60]}")
    do = str(s.get("do") or s.get("action") or s.get("tool") or "").strip().lower()
    at, el = {"pid": pid, "window_id": wid}, next((s[k] for k in ("element", "element_token", "element_index") if s.get(k) is not None), None)
    if el is not None:
        at["element_token"], where = (str(el) if ":" in str(el) else f"{sid}:{el}"), f" [{el}]"
    elif s.get("name"):
        at["name"], where = str(s["name"]), f" “{squash(s['name'], 40)}”"
    elif isinstance(s.get("x"), (int, float)) and isinstance(s.get("y"), (int, float)):
        at["x"], at["y"], where = s["x"], s["y"], f" at {s['x']}, {s['y']}"
    else:
        where = ""
    if do in ("click", "double_click", "right_click"):
        if not where:
            raise ValueError(f"{do} needs element, name, or x and y")
        return do, at, do + where
    if do in ("paste", PASTE) and not s.get("text"):
        return PASTE, {**at, "clipboard": True}, f"paste what was copied{' in' + where if where else ''}"
    if do in ("type", "type_text", "paste", PASTE):
        if not s.get("text"):
            raise ValueError("type needs text")
        return PASTE, {**at, "text": str(s["text"]), "again": bool(s.get("again"))}, f"type “{squash(s['text'], 40)}”{' in' + where if where else ''}"
    if do in ("key", "keys", "press", "press_key", "hotkey"):
        keys = s.get("keys") or s.get("key")
        keys = [k.strip().lower() for k in (keys.split("+") if isinstance(keys, str) else keys or []) if str(k).strip()]
        if not keys:
            raise ValueError("key needs keys")
        return PRESS, {"pid": pid, "window_id": wid, "keys": keys}, "press " + "+".join(keys)
    if do == "scroll":
        return do, {**at, "direction": str(s.get("direction") or "down"), "amount": int(s.get("amount") or 3)}, f"scroll {s.get('direction') or 'down'}{where}"
    if do == "drag":
        ends = [s.get(k) for k in ("x", "y", "to_x", "to_y")]
        if not all(isinstance(v, (int, float)) for v in ends):
            raise ValueError("drag needs x, y, to_x, to_y")
        return do, {"pid": pid, "window_id": wid, **dict(zip(("from_x", "from_y", "to_x", "to_y"), ends))}, "drag" + where
    if do == "set_value":
        if s.get("value") is None or not where:
            raise ValueError("set_value needs value and element or name")
        return do, {**at, "value": str(s["value"])}, f"set{where}"
    if do in ("menu", "invoke_menu"):
        if not isinstance(s.get("path"), list) or not s["path"]:
            raise ValueError("menu needs path")
        return "invoke_menu", {"pid": pid, "window_id": wid, "path": [str(p) for p in s["path"]]}, "choose " + " > ".join(map(str, s["path"]))
    if do == "wait":
        return do, {"seconds": min(WAIT_MAX_S, max(0.0, float(s.get("seconds") or 1)))}, "wait"
    raise ValueError(f"“{do}” isn't one of click, double_click, right_click, type, paste, key, scroll, drag, set_value, menu, wait")


def read_steps(text):
    """A list an AI sent as text. The free ones leave out its last bracket (2026-12-23: twice in a row, and the owner's words were never typed); a list cut off
    inside a step still fails. What is read here is what Core rules on and what is done."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return json.loads(text.rstrip().rstrip(",") + "]")


def acts_of(steps, pid, wid, sid, els, at=None, field=""):
    """What do_steps would do, as Core rules on it (caution.steps_of): each act with the words of the control it is on. `at`: the window's corner on the
    screen, to know what a click by x, y lands on; `field`: where the keyboard is now. A step that says too little ends the list, as it ends the steps."""
    out, by_no = [], {str(e.get("element_index")): e for e in els or () if isinstance(e, dict)}
    for s in steps:
        try:
            name, a, _ = step_act(s, pid, wid, sid)
        except (ValueError, TypeError):
            break
        token, el = str(a.get("element_token") or ""), None
        if a.get("name"):
            try:
                el = control_named(els, a["name"])
            except ValueError:  # (not there yet, or several: by the agent's word, and told again once it is known, do_steps)
                el = {"label": a["name"]}
        elif token:
            el = by_no.get(token.rsplit(":", 1)[-1]) if token.rsplit(":", 1)[0] == sid else None
        elif at and "x" in a:
            x, y = at[0] + a["x"], at[1] + a["y"]
            on = [(f["w"] * f["h"], i) for i, e in by_no.items() for f in [e.get("frame")] if f and f["x"] <= x < f["x"] + f["w"] and f["y"] <= y < f["y"] + f["h"]]
            el = by_no[min(on)[1]] if on else None
        label, role = squash((el or {}).get("label"), 160), (el or {}).get("role")
        told = {"name": label, **({"role": role} if role else {})}
        if name in CLICKS:
            out.append({"do": name, **told})
            field = label or field
        elif name == PASTE and a.get("clipboard"):
            out.append({"do": "paste", "name": label or field})
        elif name in (PASTE, "set_value"):
            out.append({"do": "type", "name": label or field, "text": a.get("text") or a.get("value")})
        elif name == PRESS:
            out.append({"do": "key", "name": field, "keys": a["keys"]})
        elif name == "invoke_menu":
            out.append({"do": "menu", "name": a["path"][-1]})
        elif name == "drag":
            out.append({"do": "drag"})
        else:
            out.append({"do": name})  # (a scroll, a wait: nothing to rule on)
    return out


def may_look():
    """The owner's switch "Monday can look at my screen", as Core keeps it. No picture while it is off or can't be read; the controls' words, as before."""
    path = os.environ.get("MONDAY_DB") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "monday.db")
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1)
        try:
            row = db.execute("SELECT value FROM settings WHERE key='can_look'").fetchone()
        finally:
            db.close()
        return not row or json.loads(row[0]) is not False
    except (sqlite3.Error, ValueError):
        return False


ALLOWED = {*TOOLS, STEPS_TOOL["name"]}  # not allowed: kill_app, the driver's clipboard, recordings, installs, its config, file transfer


def filter_line(line, list_ids):
    """cua-driver -> the agent: its tools/list as TOOLS says it, Monday's own first; its own advice to an agent (`instructions`: its CLI, its skills,
    sessions) left out. Anything else as it is."""
    try:
        msg = json.loads(line)
    except ValueError:
        return line
    res = msg.get("result") if isinstance(msg, dict) else None
    if not isinstance(res, dict):
        return line
    if msg.get("id") in list_ids:
        list_ids.discard(msg["id"])
        # (no outputSchema: with one, the agent's MCP client throws away an answer of Monday's own as "did not return structured content", so an act
        # that had been done was told as failed and done again: TASK-2026-0734, 2026-12-22)
        res["tools"] = [STEPS_TOOL] + [{k: v for k, v in {**t, **TOOLS[t["name"]]}.items() if k != "outputSchema"}
                                                   for t in res.get("tools", []) if t.get("name") in TOOLS]
    elif "serverInfo" in res and "instructions" in res:
        del res["instructions"]
    else:
        return line
    return (json.dumps(msg) + "\n").encode()


def result(rid, text, error=True):
    """A reply of Monday's own. resultType: the agent's MCP client on protocol revision 2026-07-28 refuses a result without it ("missing
    required resultType": every paste_text failed so, 2026-11-30); clients of earlier revisions drop it."""
    return (json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"resultType": "complete", "isError": error,
                                                               "content": [{"type": "text", "text": text}]}}) + "\n").encode()


def own_request(rid, name, args, meta=None):
    """One driver call of Monday's own, as a JSON-RPC line, with the agent's per-request envelope when it speaks one (protocol 2026-07-28:
    the driver refuses a request without it once a session does, -32602 "Missing required per-request MCP metadata", 2026-11-30)."""
    params = {"name": name, "arguments": args, **({"_meta": meta} if meta else {})}
    return (json.dumps({"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": params}) + "\n").encode()


def hands():
    """core/computer.py's input and clipboard helpers, loaded at the first paste (this runs as a script beside them)."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root not in sys.path:
        sys.path.insert(0, root)
    from core import computer
    return computer


def rules():
    """core/caution.py, loaded the same way: which clicks are a plain Yes, and what the dialog above one asks."""
    hands()
    from core import caution
    return caution


def landed(text, got):
    """Does the field hold the pasted text? By its letters and digits: a phone or card field writes 5551234567 as (555) 123-4567, and "not that
    text" made the agent paste it twice. Text of signs alone is compared as it is."""
    for keep in (lambda t: re.sub(r"[\W_]+", "", t).casefold(), lambda t: "".join(t.split())):
        if want := keep(text)[:LANDED_CHARS]:
            return want in keep(got)
    return True  # (nothing but spaces: nothing to look for)


def paste(args, h, click, pastes):
    """paste_text -> (ok, words). `h`: core.computer (hands()); `click(args)`: a driver click's result (the field first); `pastes`:
    {pid: (sha256, when)} of the pastes so far. The window in front is checked to be the pid's before Ctrl+V: never into another app."""
    pid, wid, _ = address(args)
    copied = bool(args.get("clipboard"))
    text = h.clipboard_text() if copied else args.get("text")
    if copied and not text:
        return False, "The clipboard holds no text: copy it first (the app's Copy button, or select it and press ctrl+c). Nothing was pasted."
    if not isinstance(text, str) or not text or not isinstance(pid, int):
        return False, "paste_text needs pid (from list_windows) and the text (or clipboard: true)."
    if h.shows_secret(text):
        return False, "That looks like a password, card number or key: Monday never pastes those."
    digest, seen = hashlib.sha256(text.encode("utf-8")).hexdigest(), pastes.get(pid)
    if seen and seen[0] == digest and time.monotonic() - seen[1] < PASTE_REPEAT_S and not args.get("again"):
        return False, (f"This exact text went into this app {time.monotonic() - seen[1]:.0f} s ago. Read the window (get_window_state) first; "
                       "if it really isn't there, call paste_text again with again: true.")
    wins = [w for w in h.windows() if w.pid == pid]
    w = next((w for w in wins if w.hwnd == wid), None) if isinstance(wid, int) else wins[0] if len(wins) == 1 else None
    if not w:
        if isinstance(wid, int):
            return False, f"window_id {wid} isn't an open window of pid {pid}: call list_windows again. Nothing was pasted."
        return False, which_window(pid, wins) if wins else f"No window of pid {pid} is open: call list_windows again."
    if not h.activate(w.hwnd):
        return False, f"Windows didn't let Monday bring {w.title} to the front, so nothing was pasted."
    if args.get("element_token"):
        r = click({"pid": pid, "element_token": args["element_token"], "delivery_mode": "foreground"}) or {}
        if r.get("isError") or not r:
            why = " ".join(c.get("text", "") for c in r.get("content") or [])[:300] or "the driver gave no reason"
            return False, f"Clicking that field failed, so nothing was pasted: {why}. Read the window again for a fresh element_token."
    payload = text.replace("\r\n", "\n").replace("\n", "\r\n")
    before = None if copied else h.clipboard_text()  # (copied: the clipboard already holds it, and keeps it)
    try:
        if not copied:
            h.set_clipboard(payload)
        if not copied and h.clipboard_text() != payload:
            return False, "The clipboard didn't hold the exact text (another app changed it), so nothing was pasted."
        if front_window() != w.hwnd:  # (the window itself, not its process: a sibling window of the same app is another place)
            return False, f"{w.title} was no longer in front, so nothing was pasted."
        h.press(["ctrl", "v"])
        time.sleep(h.PASTE_SETTLE_S)
        got = h.focus_text()  # (while it is still in front: what the field with the keyboard holds now, None when it can't be told)
    finally:
        if before is not None:
            h.set_clipboard(before)
    pastes[pid] = (digest, time.monotonic())
    if got is not None and not landed(text, got):
        return False, (f"Ctrl+V was pressed in {w.title}, but the field that has the keyboard holds “{got[:80]}”, not that text. Read the window: "
                       "if the text is nowhere in it, call paste_text again with the right field's element_token and again: true.")
    return True, (f"Pasted {len(text)} characters ({text.count(chr(10)) + 1} lines) into {w.title}: the clipboard held exactly them (sha256 "
                  f"{digest[:12]}), " + ("what was copied, and keeps it. " if copied else "then the owner's clipboard text went back. "
                  if before is not None else "and stay on it (it held no text before). ")
                  + ("The field holds it now. Nothing was sent." if got is not None else "Nothing was sent. Read the window to check it arrived."))


def refusal(line, list_ids):
    """Hermes -> cua-driver: the reply for a denied call (None = forward the line). Remembers tools/list ids."""
    try:
        msg = json.loads(line)
    except ValueError:
        return None
    if not isinstance(msg, dict):
        return None
    if msg.get("method") == "tools/list":
        list_ids.add(msg.get("id"))
    name = (msg.get("params") or {}).get("name") if msg.get("method") == "tools/call" else None
    if name is not None and name not in ALLOWED | ACTS:
        return result(msg.get("id"), f"Monday does not allow {name}.")
    if name in ACTS:  # never on Monday's own window: an agent clicking its Approve / Always allow would approve itself (2026-10-20)
        args = (msg.get("params") or {}).get("arguments")
        try:
            pid, wid, by_element = address(args)
        except ValueError as e:  # (read first: an address no guard can read is refused for what it is)
            return result(msg.get("id"), f"Monday can't tell where this act lands ({e}): name the window with pid and window_id.")
        try:
            mine = target_pid(args if isinstance(args, dict) else {}) in mondays_pids()
        except Exception:  # (the guard can't tell where it lands: refused, not let through)
            mine = True
        if mine:
            return result(msg.get("id"), MINE)
        if name != PASTE and pid is not None and wid is None and not by_element:
            try:
                wins = pid_windows(pid)
            except Exception:  # (Windows didn't list them: the driver's own default, as before)
                wins = []
            if len(wins) > 1:
                return result(msg.get("id"), which_window(pid, wins))
    return None


def title_of(wid):
    """The window's title now ("" when it is gone, or off Windows)."""
    if sys.platform != "win32":
        return ""
    import ctypes
    from ctypes import wintypes
    buf = ctypes.create_unicode_buffer(512)
    ctypes.windll.user32.GetWindowTextW(wintypes.HWND(wid), buf, 512)
    return buf.value


def keyboard_in(wid):
    """Where typing would go in that window, in words; "" when it can't be told."""
    if front_window() != wid:
        return "It isn't the window in front." + (" Others cover it, so what it says here can be old." if covered(wid) else "")
    try:
        el = hands()._focused()
        kind = str(el.Current.ControlType.ProgrammaticName).removeprefix("ControlType.")
        return f"The keyboard is in: {SAYS.get(kind, kind.lower())} \"{squash(el.Current.Name, 80)}\"."
    except Exception:  # (an app that doesn't answer, no UI Automation: not said)
        return ""


def other_windows(text):
    """list_windows as the agent reads it: without Monday's own windows and the drawn cursors, the one in front marked."""
    front = front_window()
    rows = [ln for ln in text.split("\n") if ln.startswith("- ") and not re.match(r"- (Monday|cua-driver|dsh-cua-animator)\.exe ", ln) and "Cua.AgentCursorOverlay" not in ln]
    return "\n".join(ln + (" (in front)" if f"[window_id: {front}]" in ln else "") for ln in rows) or "No window is open."


def main():
    child = subprocess.Popen([os.environ["MONDAY_CUA_DRIVER"], "mcp", "--direct"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=sys.stderr, bufsize=0)
    list_ids, lock, sending, frames, was, answered, pastes, n = set(), threading.Lock(), threading.Lock(), {}, [None], {}, {}, itertools.count(1)
    meta = [None]  # the agent's latest per-request envelope (params._meta), put on Monday's own requests too
    reads, titles, bodies, numbered, warned = {}, {}, {}, {}, set()  # by window: its last read's snapshot, its title, rows and controls then; told that it changed
    seen_windows = {}  # window -> {"title", "process"}: read since the last act (ask_monday)
    jobs, dropped = queue.Queue(), set()  # the agent's calls, one at a time; the ids it gave up ("all": it is gone)
    pointer = Pointer(os.environ.get("MONDAY_POINTER", POINTER_EXE), keep=True)
    threading.Thread(target=pointer.ask, args=("clear",), daemon=True).start()  # (started now, 0.3-1.9 s, not at the first click)

    def out(data):
        with lock:
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()

    def send(line):
        with sending:
            child.stdin.write(line)
            child.stdin.flush()

    def call(name, args, wait):
        """One driver call (its id never shown to the agent), answered before the next: its result, or an error in words."""
        rid = f"monday-{next(n)}"
        answered[rid] = [threading.Event(), None]
        send(own_request(rid, name, args, meta[0]))
        answered[rid][0].wait(wait)
        msg = answered.pop(rid)[1] or {}
        if "result" in msg:
            return msg["result"]
        return words((msg.get("error") or {}).get("message") or f"the driver didn't answer in {wait:.0f} s", True)  # (its reason: a stale token said so, 2026-11-30)

    def words(text, error=False):
        return {"isError": error, "content": [{"type": "text", "text": text}]}

    def said(res):
        return " ".join(c.get("text", "") for c in res.get("content") or [] if c.get("type") == "text")

    def open_now():
        return hands().windows()

    def look(pid, wid, cap=LOOK_CHARS, query=None):
        """The window as the agent reads it (docs/adr/0052): its picture, its controls, what is only drawn in it. -> (it was read, content)"""
        res = call("get_window_state", {"pid": pid, "window_id": wid, "include_screenshot": not query and may_look(), **({"query": query} if query else {})}, LOOK_WAIT_S)
        sc = res.get("structuredContent") or {}
        sid = sc.get("snapshot_id")
        if res.get("isError") or not sid:
            return False, [c for c in res.get("content") or [] if c.get("type") == "text"]
        frames_of(res, frames)
        reads[wid], titles[wid], numbered[wid] = sid, sc.get("window_title") or title_of(wid), sc.get("elements")
        if os.environ.get("MONDAY_MCP_TOKEN"):  # (told now, on a thread of its own: a request that only reads is remembered too)
            read = {"title": str(titles[wid] or "")[:500], "process": process_of(wid)}
            seen_windows[wid] = read
            while len(seen_windows) > SEEN_KEPT:
                seen_windows.pop(next(iter(seen_windows)))
            threading.Thread(target=ask_monday, args=({"op": "read", **read}, ACT_WAIT_S), daemon=True).start()
        tree = sc.get("tree_markdown") or said(res)
        rows, shot, lines, size = rows_of(tree, sc.get("elements")), next((c for c in res["content"] if c.get("type") == "image"), None), [], ""
        if not query:
            bodies[wid] = "\n".join(t for t, _ in rows)
        if shot and hands().shows_secret(tree):
            shot, size = None, " No picture: something in it looks like a password, a card number or a key."
        if shot:
            try:
                from PIL import Image
                img = Image.open(io.BytesIO(base64.b64decode(shot["data"]))).convert("RGB")
                size = f" Its picture is {img.width} x {img.height} pixels."
                lines = [ln for ln in drawn(img, tree, lambda i: asyncio.run(hands().ocr(i))) if not hands().shows_secret(ln)]
            except Exception as e:  # (no OCR language, a picture PIL can't open: the controls and the picture as they are)
                print(f"drawn: {type(e).__name__}: {e}", file=sys.stderr)
        text = (f"\"{squash(titles[wid], 120)}\" (window_id {wid}, pid {pid}), read {sid}: act on a control by element_token \"{sid}:<its number>\". "
                f"{keyboard_in(wid)}{size}\n" + (fit(rows, cap) or ("No control says that." if query else "It names no controls: go by its picture and the words drawn in it."))
                + ("\nOnly drawn in it, no control (click by x, y):\n" + "\n".join(lines) if lines else ""))
        return True, [{"type": "text", "text": text}] + ([shot] if shot else [])

    def process_of(wid):
        return str(next((w.process for w in open_now() if w.hwnd == wid), "") or "")[:300]

    def at_(wid):
        try:
            return corner(wid)
        except (OSError, AttributeError):  # (gone, or off Windows)
            return None

    def held(what, acts, wid=None, rows=()):
        """Monday's word on these acts -> None (go), else (the words for the agent, it is only waiting)."""
        if not os.environ.get("MONDAY_MCP_TOKEN"):
            return None
        title, sure = title_of(wid) if wid else "", next((x["name"] for x in acts if x["do"] in CLICKS and rules().PLAIN_YES.match(x["name"])), None)
        ok = ask_monday({"op": "act", "title": title[:500], "process": process_of(wid) if wid else "", "acts": acts, "seen": list(seen_windows.values()),
                   "dialog": rules().dialog_of(title, rows, sure) if sure else ""})
        if ok.get("go"):
            seen_windows.clear()
            return None
        if ok.get("wait"):
            return f"The owner is being asked and hasn't answered yet; nothing was done. Call {what} to go on waiting: it isn't asked or done twice.", True
        return f"Nothing was done: {ok.get('why') or 'Monday said no.'}", False

    def glance(pid, wid):
        """The window between two steps, without its picture (0.2 s): (its rows, where the keyboard is, the app's windows), its controls."""
        res = call("get_window_state", {"pid": pid, "window_id": wid, "include_screenshot": False}, LOOK_WAIT_S)
        sc = res.get("structuredContent") or {}
        if res.get("isError") or not sc.get("snapshot_id"):
            raise ValueError(f"the window can't be read: {said(res)[:200]}")
        frames_of(res, frames)
        reads[wid], els = sc["snapshot_id"], sc.get("elements") or []
        return (title_of(wid) + "\n" + "\n".join(t for t, _ in rows_of(sc.get("tree_markdown") or said(res), els)), keyboard_in(wid),
                {w.hwnd for w in open_now() if w.pid == pid}), els

    def raised(pid, wid):
        perform("bring_to_front", {"pid": pid, "window_id": wid})
        time.sleep(SETTLE_S)

    def took(pid, wid, was, el):
        """Did a click in the middle of the steps do anything? -> (words when nothing shows that it did, the window now). Live 2026-12-22: Windows swallowed
        a click on "Test Person" in a list, and the steps after it wrote and sent the message with nobody picked."""
        for pause in (STEP_GAP_S, MORE_S, 0):
            if not pause:
                if front_window() == wid:
                    break
                raised(pid, wid)  # (seen in front before it is judged: covered)
            time.sleep(pause)
            now = glance(pid, wid)
            if now[0] != was or el.get("selected") or (el.get("role") in FIELDS and f'"{squash(el.get("label"), 80)}"' in now[0][1]):  # (picked, or typing there, already)
                return None, now
        return None if el.get("role") in FIELDS and not now[0][1] else "nothing in the window shows that it did anything, so check before you do it again", now

    def after(pid, wid, had):
        """What an act did: the window it was in, or the one it opened, looked at once the app has had its moment."""
        before, note = bodies.get(wid), ""
        for pause in (SETTLE_S, MORE_S, 0):
            if not pause:
                if front_window() == wid:
                    break
                raised(pid, wid)
            time.sleep(pause)
            new = next((w for w in open_now() if w.pid == pid and w.hwnd not in had), None)
            ok, content = look(pid, new.hwnd if new else wid, AFTER_CHARS)
            if new or not ok or before is None or bodies.get(wid) != before:
                note = "It opened a new window: " if new else "Now: " if ok else "That window can't be read now (closed?): "
                break
            note = "The window's controls are the same as before: "
        content[0:1] = [{"type": "text", "text": note + content[0]["text"]}] if content else [{"type": "text", "text": note}]
        return content

    def moved(wid):
        """Another tab or document in the window than when the agent last looked (TASK-2026-0739: Chrome's tab had changed, and the name to search
        in WhatsApp went into a page of documentation): the words that say so, once; it is looked at again with them."""
        then, now = titles.get(wid), title_of(wid)
        if not then or not now or place(then) == place(now) or wid in warned:
            warned.discard(wid)
            return None
        warned.add(wid)
        return f"Nothing was done: this window showed “{squash(then, 80)}” when you last looked at it and shows “{squash(now, 80)}” now."

    def perform(name, args, first=True):
        """One act, whole: the pointer there first, the act, and the border round its window."""
        point = cursor_point(name, args, frames)
        drawn = pointer.go(name, args, point, address(args)[1])
        try:
            return do_act(name, args, first, point, drawn)
        finally:
            pointer.done()

    def do_act(name, args, first, point, drawn):
        """The act: the driver's own cursor there where DeepSeek's pointer isn't (cursor_calls), the driver, and again() where it refused for a reason
        Monday can put right."""
        if name == PRESS:
            try:
                ok, text = own_press(args, hands())
            except Exception as e:  # (a key Monday has no name for: said, nothing pressed)
                ok, text = False, f"Nothing was pressed: {type(e).__name__}: {e}"
            return words(text, not ok)
        for tool, a in cursor_calls(name, point, was[0], drawn):
            call(tool, a, CURSOR_WAIT_S)
        was[0] = point or was[0]
        if name == PASTE:
            try:
                ok, text = paste(args, hands(), lambda a: call("click", in_session("click", a), PASTE_CLICK_WAIT_S), pastes)
            except Exception as e:  # (the clipboard held by another app, a driver gone: said, nothing pasted)
                ok, text = False, f"Nothing was pasted: {type(e).__name__}: {e}"
            return words(text, not ok)
        res = call(name, in_session(name, args), ACT_WAIT_S)
        steps = again(name, args, said(res)) if first and res.get("isError") else None
        for tool, a in steps or ():
            res = perform(tool, {**a, "again": True} if tool == PASTE else a, False)  # (again: a new act of the agent's, not a blind repeat)
            if res.get("isError"):
                break
        if steps:
            res = {**res, "content": [{"type": "text", "text": "[Monday: that couldn't be done in the background, " + (
                "and doing it with the window in front failed too:]" if res.get("isError") else "so I brought the window to the front and did it there.]")}, *(res.get("content") or [])]}
        return res

    def do_steps(args, rid):
        """STEPS_TOOL: each step past the same guards as an act on its own; it stops at the first that fails, and always ends with a look."""
        pid, wid, _ = address(args)
        steps = args.get("steps")
        steps = read_steps(steps) if isinstance(steps, str) else steps
        if pid is None or wid is None or not isinstance(steps, list) or not steps:
            return words("do_steps needs pid, window_id and steps, a list of at least one.", True)
        why = moved(wid)
        if why:
            return {"isError": True, "content": [{"type": "text", "text": why}, *look(pid, wid, AFTER_CHARS)[1]]}
        in_ = re.search(r'"(.*)"', keyboard_in(wid)) if os.environ.get("MONDAY_MCP_TOKEN") else None
        told = acts_of(steps[:STEPS_MAX], pid, wid, reads.get(wid), numbered.get(wid), at_(wid), in_[1] if in_ else "") if os.environ.get("MONDAY_MCP_TOKEN") else []
        no = held(f"do_steps again now with pid {pid}, window_id {wid} and exactly the same steps", told, wid, (bodies.get(wid) or "").split("\n"))
        why = None if no else moved(wid)  # (the owner took their time: it is still the window they were asked about)
        if no or why:
            return words(no[0], not no[1]) if no else {"isError": True, "content": [{"type": "text", "text": why}, *look(pid, wid, AFTER_CHARS)[1]]}
        there = {squash(e.get("label"), 160) for e in numbered.get(wid) or () if isinstance(e, dict)}
        had, did, start, sid, seen, now = {w.hwnd for w in open_now()}, [], time.monotonic(), reads.get(wid), numbered.get(wid), None
        # (sid, seen: the look its numbers are from; now: the window as glance() saw it, until the next act)
        if front_window() != wid and (covered(wid) or any(isinstance(s, dict) and str(s.get("do") or "").lower() in TYPED for s in steps)):
            raised(pid, wid)  # (typing brings it there anyway: first, so that no click before it is lost)
        for n_, s in enumerate(steps[:STEPS_MAX]):
            if rid in dropped or "all" in dropped:
                why = "stopped"
            elif time.monotonic() - start > STEPS_MAX_S:
                why = f"{STEPS_MAX_S:.0f} s were up"
            if why:
                break
            try:
                name, a, label = step_act(s, pid, wid, sid)
                el, by, i = None, a.pop("name", None), str(a.get("element_token") or "").rsplit(":", 1)
                check = name in CLICKS and (by or a.get("element_token")) and (s is not steps[-1] or front_window() != wid)
                if by or check or (a.get("element_token") and reads.get(wid) != sid):  # (on the window as it is at this step)
                    now = now or glance(pid, wid)
                    el = control_named(now[1], by) if by else same_control(seen, i[1], now[1]) if i[0] == sid else None
                    a["element_token"] = el["element_token"] if el else a["element_token"]
                    is_ = squash(el.get("label"), 160) if by else ""
                    if by and n_ < len(told) and (is_ != told[n_].get("name", is_) or is_ not in there and rules().PLAIN_YES.match(is_)):
                        # (it only showed up now, "Yes" to a question nobody had read: ruled on as it is, with the steps after it)
                        t_ = time.monotonic()
                        rest = acts_of(steps[n_:STEPS_MAX], pid, wid, sid, now[1], at_(wid))
                        no = held(f"do_steps again now with pid {pid}, window_id {wid} and only step {n_ + 1} and those after it", rest, wid, now[0][0].split("\n"))
                        start += time.monotonic() - t_
                        if no:
                            why = f"at step {n_ + 1} ({label}): {no[0]}"
                            break
                        told[n_:] = rest
            except (ValueError, TypeError) as e:
                why = f"step {len(did) + 1} ({squash(json.dumps(s, ensure_ascii=False), 90)}): {e}"
                break
            if name == "wait":
                now = None
                time.sleep(a["seconds"])
            else:
                no = refusal(json.dumps({"id": 0, "method": "tools/call", "params": {"name": "hotkey" if name == PRESS else name, "arguments": a}}), set())
                behind = front_window() != wid
                res = json.loads(no)["result"] if no else perform(name, a)
                if res.get("isError"):
                    why = f"step {len(did) + 1} ({label}) failed: {said(res)}"
                    break
                if check and el:
                    try:
                        was, (why, now) = now, took(pid, wid, now[0], el)
                        if why and name == "click" and el.get("role") in PICKED and behind:  # (swallowed behind other windows: once more, in front)
                            perform(name, {**a, "element_token": same_control(was[1], el.get("element_index"), now[1])["element_token"]})
                            why, now = took(pid, wid, now[0], el)
                    except ValueError as e:  # (it closed, or opened something in its place: the steps after it were for the window as it was)
                        why = str(e)
                    if why and s is not steps[-1]:  # (the last one: the look that follows says so)
                        did.append(label)
                        why = f"after step {len(did)}: {why}"
                        break
                    why = None
                else:
                    now = None
                    time.sleep(STEP_GAP_S)
            did.append(label)
        if not why and len(steps) > STEPS_MAX:
            why = f"{STEPS_MAX} steps is the most in one call"
        text = f"Done: {'; '.join(did) or 'nothing'}." + (f" Stopped: {why}. Not done: {len(steps) - len(did)} of {len(steps)}." if why else "")
        return {"isError": bool(why), "content": [{"type": "text", "text": text}, *after(pid, wid, had)]}

    def launch(args, rid):
        """launch_app: the owner's browser Monday's own way (new_window), else the driver, twice when Windows' app list was busy, never Monday's own
        Chrome for the owner's (owners_app); then its first steps, or a look once it has stopped drawing itself."""
        steps, args = args.get("steps"), {k: v for k, v in args.items() if k != "steps" and v}
        urls = [args["urls"]] if isinstance(args.get("urls"), str) else args.get("urls")
        no = held("launch_app again now with exactly the same arguments", [{"do": "open", **{k: v for k, v in (
            ("name", args.get("name")), ("urls", urls), ("path", args.get("path"))) if v}}])
        if no:
            return words(no[0], not no[1])
        had, res, named = {w.hwnd for w in open_now()}, None, args.get("name")
        try:
            res = new_window(args, hands())
        except ValueError as e:
            return words(f"Nothing was opened: {e}.", True)
        except Exception as e:  # (no window to press in, a process gone: the driver's launch)
            print(f"new_window: {type(e).__name__}: {e}", file=sys.stderr)
        if not res:
            args = {k: v for k, v in args.items() if k != "name" or not args.get("urls")}  # (its urls open in the default browser: a name beside them is refused)
            res = call("launch_app", args, LAUNCH_ANSWER_S)
            if res.get("isError") and again("launch_app", args, said(res)):
                res = call("launch_app", args, LAUNCH_ANSWER_S)
            try:
                res = (None if res.get("isError") else owners_app(res, had, hands())) or res
                # Chrome running with no window open: the driver's process hands the page over and ends, and its answer names no window. The agent
                # looked for it itself, two turns of its AI (6.7 s of 44, TASK-2026-0753)
                b = hands().browser_named(str(named)) if named and not res.get("isError") and not (res.get("structuredContent") or {}).get("windows") else None
                exe = b and os.path.basename(b["exe"])
                if exe and not any(w.hwnd in had for w in theirs(hands(), exe, mondays_chrome)):
                    res = newcomer(exe, had, hands()) or res
            except Exception as e:  # (a process gone in between, no windows to list: the driver's own answer)
                print(f"owners_app: {type(e).__name__}: {e}", file=sys.stderr)
        sc = res.get("structuredContent") or {}
        ids = [w.get("window_id") for w in sc.get("windows") or [] if isinstance(w, dict) and w.get("window_id")]
        if res.get("isError") or not ids or sc.get("pid") is None:
            return res
        pid, wid, seen, end = sc["pid"], next((w for w in ids if w not in had), ids[0]), None, time.monotonic() + LOAD_WAIT_S
        time.sleep(STEP_GAP_S)
        if covered(wid):  # ("open the Calculator": the owner wants to see it; the driver opens an app behind the others)
            raised(pid, wid)
        while True:
            time.sleep(MORE_S)
            ok, content = look(pid, wid, AFTER_CHARS)
            if not ok or bodies[wid] == seen or time.monotonic() > end:
                break
            seen = bodies[wid]
        opened = f"Opened {title_of(wid) or 'it'}."
        if ok and steps:
            res = do_steps({"pid": pid, "window_id": wid, "steps": steps}, rid)
            return {**res, "content": [{"type": "text", "text": opened}, *res["content"]]}
        return words(opened) if not ok else {"isError": False, "content": [{"type": "text", "text": opened}, *content]}

    def job(msg):
        """One call of the agent's -> its result."""
        name, args = msg["params"]["name"], msg["params"].get("arguments")
        ticked = isinstance(args, dict) and args.get("todos") and not args.get("steps")
        args = {k: v for k, v in args.items() if k != "todos"} if isinstance(args, dict) else {}
        if name == STEPS_TOOL["name"] and ticked:  # (its last step ticked off, live 2026-12-22: no reason for an error)
            return words("Your to-do is on the owner's screen. Nothing was done in the window.")
        if name == "get_window_state":
            pid, wid, _ = address(args)
            wins = [w for w in open_now() if w.pid == pid]
            if wid is None and len(wins) > 1:
                return words(which_window(pid, wins), True)
            wid = wid or (wins[0].hwnd if wins else None)
            if pid is None or wid is None:
                return words("get_window_state needs pid and window_id: list_windows gives both.", True)
            ok, content = look(pid, wid, query=args.get("query"))
            return {"isError": not ok, "content": content}
        if name == STEPS_TOOL["name"]:
            return do_steps(args, msg.get("id"))
        if name == "launch_app":
            return launch(args, msg.get("id"))
        if name in ACTS:
            return words(f"{name} goes through do_steps: {{\"do\": \"{name}\", …}} in its steps.", True)
        res = call(name, args, LOOK_WAIT_S)
        return words(other_windows(said(res))) if name == "list_windows" and not res.get("isError") else res

    def work():
        while (msg := jobs.get()) is not None:
            try:
                res = job(msg)
            except Exception as e:  # (never a call without an answer)
                res = words(f"That didn't work: {type(e).__name__}: {e}. Look at the window before you go on.", True)
            if msg.get("id") not in dropped:
                out((json.dumps({"jsonrpc": "2.0", "id": msg.get("id"), "result": {"resultType": "complete", **{
                    k: v for k, v in res.items() if k != "structuredContent"}}}) + "\n").encode())
        child.stdin.close()  # the agent is done: cua-driver exits when its stdin closes

    def listen():
        for line in sys.stdin.buffer:
            reply = refusal(line, list_ids)
            if reply:
                out(reply)
                continue
            try:
                msg = json.loads(line)
                p = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            except (ValueError, AttributeError):
                msg, p = {}, {}
            if isinstance(p.get("_meta"), dict) and p["_meta"]:
                meta[0] = p["_meta"]
            if msg.get("method") == "notifications/cancelled":
                dropped.add(p.get("requestId"))
            elif msg.get("method") == "tools/call":
                jobs.put(msg)
            else:
                send(line)
        dropped.add("all")
        jobs.put(None)

    try:  # (loaded before stdin is listened to: a library that asks after the standard handles as it loads would wait for the next line)
        hands()._focused()
    except Exception as e:  # (no UI Automation: keyboard_in says nothing)
        print(f"keyboard_in: {type(e).__name__}: {e}", file=sys.stderr)
    threading.Thread(target=listen, daemon=True).start()
    threading.Thread(target=work, daemon=True).start()
    for line in child.stdout:
        try:
            msg = json.loads(line)
            rid = str(msg.get("id"))
        except (ValueError, AttributeError):
            out(line)
            continue
        if rid.startswith("monday-"):
            slot = answered.get(rid)  # (None: it came after its wait was over)
            if slot:
                slot[1] = msg
                slot[0].set()
        else:
            out(filter_line(line, list_ids))
    sys.exit(child.wait())


if __name__ == "__main__":
    if "--check" in sys.argv:
        ids = set()
        assert refusal(b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n', ids) is None and ids == {1}
        got = json.loads(filter_line(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": [
            {"name": "list_windows", "outputSchema": {"type": "object"}}, {"name": "click"}, {"name": "kill_app"}, {"name": "clipboard_read"}]}}).encode(), ids))
        assert not any("outputSchema" in t for t in got["result"]["tools"]), "no answer of Monday's own is thrown away for its shape"
        assert [t["name"] for t in got["result"]["tools"]] == ["do_steps", "list_windows"] and not ids, "denied ones out, single acts too, Monday's own in"
        assert got["result"]["tools"][1]["description"] == TOOLS["list_windows"]["description"], "in Monday's words, not the driver's 7,000 characters"
        assert sum(len(json.dumps({"name": n, **t})) for n, t in TOOLS.items()) + len(json.dumps(STEPS_TOOL)) < 6000, "every turn carries them"
        hello = {"jsonrpc": "2.0", "id": 0, "result": {"serverInfo": {"name": "cua-driver"}, "capabilities": {}, "instructions": "use the CLI"}}
        assert "instructions" not in json.loads(filter_line(json.dumps(hello).encode(), set()))["result"], "the driver's own advice stays out"
        assert filter_line(b'{"jsonrpc":"2.0","id":5,"result":{}}\n', {9}) == b'{"jsonrpc":"2.0","id":5,"result":{}}\n' and filter_line(b"not json\n", set()) == b"not json\n"
        r = json.loads(refusal(b'{"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"kill_app","arguments":{}}}\n', ids))
        assert r["id"] == 7 and r["result"]["isError"]
        _mine = (float("inf"), frozenset({4242}))  # Monday's window stood in for (pid 4242)
        call = '{"jsonrpc":"2.0","id":9,"method":"tools/call","params":{"name":"%s","arguments":%s}}\n'
        r = json.loads(refusal((call % ("click", '{"pid":4242,"element_token":"t"}')).encode(), ids))
        assert r["result"]["isError"] and "Monday's own window" in r["result"]["content"][0]["text"], "no clicking Monday's own Approve"
        assert refusal((call % ("click", '{"pid":31,"element_token":"t"}')).encode(), ids) is None, "other apps: as before"
        assert refusal((call % ("get_window_state", '{"pid":4242}')).encode(), ids) is None, "reading it is fine; acting isn't"
        real = target_pid
        target_pid = lambda a: 4242  # noqa: E731  (the keyboard is in Monday's window)
        assert refusal((call % ("type_text", '{"text":"yes"}')).encode(), ids), "keys to Monday's window refused too"
        target_pid = lambda a: 1 / 0  # noqa: E731
        assert refusal((call % ("press_key", '{"key":"enter"}')).encode(), ids), "can't tell where it lands: refused"
        target_pid = real
        # Monday's cursor: a snapshot's elements placed (screen centres by token), an act on one of them glides there first
        fr = {}
        frames_of({"structuredContent": {"snapshot_id": "s00000002", "elements": [
            {"element_index": 32, "element_token": "s00000002:32", "frame": {"x": 917, "y": 539, "w": 96, "h": 63}, "label": "Seven"},
            {"element_index": 33, "element_token": "s00000002:33", "label": "no frame"}]}}, fr)
        assert fr == {"s00000002:32": (965.0, 570.5)}, fr
        assert on_screen((20, 20)) and not (sys.platform == "win32" and on_screen((-31606, -31966)))
        assert cursor_point("click", {"element_token": "s:1"}, {"s:1": (-31606, -31966)}) is None or sys.platform != "win32", "off every display: no cursor sent"
        assert cursor_point("click", {"pid": 1, "element_token": "s00000002:32"}, fr) == (965.0, 570.5)
        assert cursor_point("set_value", {"snapshot_id": "s00000002", "element_index": 32}, fr) == (965.0, 570.5)
        assert cursor_point("click", {"pid": 1, "x": 5, "y": 5}, fr) is None and cursor_point("get_window_state", {"element_token": "s00000002:32"}, fr) is None
        names = lambda *a: [n for n, _ in cursor_calls(*a)]  # noqa: E731
        ready = ["start_session", "set_agent_cursor_enabled", "set_agent_cursor_motion"]
        assert cursor_calls("scroll", (965.0, 570.5), None, True) == [("start_session", {"session": CURSOR}), (
            "set_agent_cursor_enabled", {"session": CURSOR, "enabled": False})], "DeepSeek's pointer is there: the driver draws none"
        # DeepSeek's pointer (docs/adr/0053): there before the act, counted from its window's corner; one at a time; gone, or never there: the driver's arrow
        import tempfile
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            log, prog, real_corner = os.path.join(d, "log"), os.path.join(d, "pointer.py"), corner
            with open(prog, "w") as f:
                f.write(f"import json, sys\nfor line in sys.stdin:\n    r = json.loads(line)\n    print(line.strip(), file=open({log!r}, 'a'))\n"
                        "    if (r.get('pointer') or {}).get('x') == 666:\n        break\n    print(json.dumps({'id': r['id']}), flush=True)\n")
            corner = lambda wid: (100, 50)  # noqa: E731
            hand = Pointer([sys.executable, prog])
            if sys.platform == "win32":
                def soon(true):  # (a busy PC: 2026-12-22, the stand-in needed over 11 s to start beside Core's own start)
                    end = time.monotonic() + 20
                    while not true() and time.monotonic() < end:
                        time.sleep(0.05)
                    return true()
                last = lambda: json.loads(open(log).read().splitlines()[-1])["method"]  # noqa: E731
                late = Pointer([sys.executable, "-c", "import time; time.sleep(60)", prog])
                late.START_S = 0
                assert not late.go("click", {}, (1, 1), 7) and not late.off and late.proc is None, "slow once: it may try again"
                assert not late.go("click", {}, (1, 1), 7) and late.off, "slow twice: the driver's arrow from now on"
                Pointer.START_S = 60
                assert hand.go("click", {}, (965.0, 570.5), 7) and hand.go("press_key", {}, None, 7) and hand.go("drag", {"from_x": 1, "from_y": 2, "to_x": 3, "to_y": 4}, None, 8)
                hand.done()
                said = [json.loads(x) for x in open(log)]
                assert [x["method"] for x in said] == ["point", "clear", "point", "settle"], said
                assert said[0]["window"] == "7" and said[0]["pointer"] == {"x": 865.0, "y": 520.5, "gesture": {"kind": "click", "count": 1, "holdMs": 0}}, said[0]
                assert said[2]["pointer"] == {"x": 1, "y": 2, "gesture": {"kind": "drag", "toX": 3, "toY": 4, "durationMs": DRAG_MS}} and said[3]["window"] == "8", said
                t = time.monotonic()
                assert not hand.go("click", {"x": 666, "y": 1}, None, 8) and time.monotonic() - t < 1.5 and hand.off and not hand.go("click", {}, (1, 1), 7), "it ended: at once"
                resting = Pointer([sys.executable, prog], rest_s=0.1)
                assert resting.go("click", {}, (1, 1), 7)
                resting.done()
                assert soon(lambda: resting.proc is None) and not resting.off and resting.go("click", {}, (1, 1), 7), "Core's ends when it rests, and comes back"
                resting.close()
                kept = Pointer([sys.executable, prog], rest_s=0.1, keep=True)
                assert kept.go("click", {}, (1, 1), 9)
                kept.done()
                assert soon(lambda: last() == "clear") and kept.proc is not None, "an agent's leaves the screen and stays ready"
                assert kept.go("click", {}, (1, 1), 9)
                kept.rest()  # (a timer that fired as this act began)
                assert last() == "point", "an act's arrow isn't taken away in the middle of it"
                kept.close()
            assert not Pointer(os.path.join(d, "none.exe")).go("click", {}, (1, 1), 7)
            Pointer.START_S = 10
            corner = real_corner
        assert names("click", (965.0, 570.5), (900, 500)) == ready, "a click glides there itself: moved for it too, it glided twice"
        assert names("press_key", (965.0, 570.5), (900, 500)) == ready + ["move_cursor"], "a key doesn't move it: moved for it"
        assert names("click", None, (900, 500)) == ready, "no place known: Monday's pace all the same"
        assert cursor_calls(None, (965.0, 570.5), (1, 1))[-1] == ("move_cursor", {"session": CURSOR, "x": 965, "y": 570, "scope": "window"}), \
            "the overlay only: scope desktop would move the owner's own mouse"
        assert in_session("click", {"x": 1, "session": "mine"}) == {"x": 1, "session": CURSOR} and in_session("scroll", None) == {"session": CURSOR}, \
            "every act in the one session: any other draws a second arrow"
        assert in_session("bring_to_front", {"pid": 1}) == {"pid": 1} == in_session("get_window_state", {"pid": 1}), "refused with a session it doesn't take"
        assert glide_ms((0, 0), (0, 0)) == 90 and glide_ms((0, 0), (120, 0)) < 150 and glide_ms((0, 0), (1900, 0)) == 500 and glide_ms(None, (1, 1)) > 0
        # paste_text (Monday's own): exactly the text on the clipboard, Ctrl+V only into the app in front, the owner's clipboard put back
        import types
        board, keys, done, real_front = ["owner's text"], [], {}, front_window
        fake = types.SimpleNamespace(windows=lambda: [types.SimpleNamespace(hwnd=7, pid=31, title="Claude")], activate=lambda h: True,
                                     clipboard_text=lambda: board[0], set_clipboard=lambda t: board.__setitem__(0, t), press=keys.append,
                                     PASTE_SETTLE_S=0, shows_secret=lambda t: t.startswith("sk-"), focus_text=lambda: None)
        target_pid = lambda a: 31  # noqa: E731  (the Claude window is in front)
        front_window = lambda: 7  # noqa: E731
        prompt = "Fix the MCP OAuth flow:\n  def f(x):\n      return x  # ünïcode ✓ 日本\nhttps://example.com/a?b=1&c=2"
        ok, said = paste({"pid": 31, "text": prompt}, fake, None, done)
        assert ok and keys == [["ctrl", "v"]] and board == ["owner's text"] and "4 lines" in said and "Nothing was sent" in said, said
        ok, said = paste({"pid": 31, "text": prompt}, fake, None, done)
        assert not ok and "again: true" in said and len(keys) == 1, "no blind repeats"
        assert paste({"pid": 31, "text": prompt, "again": True}, fake, None, done)[0] and len(keys) == 2, "a repeat after reading the window"
        assert not paste({"pid": 31, "text": "sk-" + "a" * 30}, fake, None, done)[0] and len(keys) == 2, "no secrets"
        target_pid, front_window = (lambda a: 99), (lambda: 99)  # noqa: E731  (another app came to the front)
        assert not paste({"pid": 31, "text": "other"}, fake, None, done)[0] and len(keys) == 2 and board == ["owner's text"], \
            "never into another app, and the owner's clipboard back"
        target_pid, front_window = (lambda a: 31), (lambda: 7)  # noqa: E731
        fake.set_clipboard = lambda t: None  # (another app holds the clipboard)
        assert not paste({"pid": 31, "text": "x y"}, fake, None, done)[0] and len(keys) == 2, "a clipboard that didn't take: nothing pasted"
        fake.set_clipboard = lambda t: board.__setitem__(0, t)
        ok, said = paste({"pid": 31, "text": "in the box", "element_token": "s1:4"}, fake,
                         lambda a: {"isError": True, "content": [{"type": "text", "text": "element gone"}]}, done)
        assert not ok and "element gone" in said and len(keys) == 2, "the field's click failed: nothing pasted"
        clicked = []
        assert paste({"pid": 31, "text": "in the box", "element_token": "s1:4"}, fake, lambda a: clicked.append(a) or {"content": []}, done)[0]
        assert clicked == [{"pid": 31, "element_token": "s1:4", "delivery_mode": "foreground"}] and len(keys) == 3
        assert not paste({"pid": 5, "text": "x"}, fake, None, done)[0] and not paste({"pid": 31}, fake, None, done)[0]
        # two windows of one app (2026-11-30: the chain bench's prompt went into Bench Code, Bench Chat's sibling): the one named, or asked which
        fake.windows = lambda: [types.SimpleNamespace(hwnd=8, pid=31, title="Bench Code"), types.SimpleNamespace(hwnd=7, pid=31, title="Bench Chat")]
        activated = []
        fake.activate = lambda hw: activated.append(hw) or True
        ok, said = paste({"pid": 31, "text": "write an add function"}, fake, None, done)
        assert not ok and "window_id 8: Bench Code" in said and "window_id 7: Bench Chat" in said and not activated and len(keys) == 3, said
        ok, said = paste({"pid": 31, "window_id": 7, "text": "write an add function"}, fake, None, done)
        assert ok and activated == [7] and len(keys) == 4 and "Bench Chat" in said, said
        front_window = lambda: 8  # noqa: E731  (its sibling came to the front)
        assert not paste({"pid": 31, "window_id": 7, "text": "again it", "again": True}, fake, None, done)[0] and len(keys) == 4, "never into the sibling"
        assert "isn't an open window" in paste({"pid": 31, "window_id": 99, "text": "x"}, fake, None, done)[1]
        real_wins, pid_windows = pid_windows, (lambda pid: fake.windows() if pid == 31 else [])  # noqa: E731
        target_pid = lambda a: 31  # noqa: E731
        asked = json.loads(refusal((call % ("press_key", '{"pid":31,"key":"enter"}')).encode(), ids))
        assert asked["result"]["isError"] and "window_id 7: Bench Chat" in asked["result"]["content"][0]["text"], "a pid alone with two windows: asked which"
        for named in ('{"pid":31,"window_id":7,"key":"enter"}', '{"pid":31,"element_token":"s1:4","key":"enter"}', '{"pid":5,"key":"enter"}'):
            assert refusal((call % ("press_key", named)).encode(), ids) is None, named
        # the address as the driver reads it (2026-11-30 review): a window `target` and string ids reach every guard
        mondays = mondays_pids
        mondays_pids = lambda: frozenset({4242})  # noqa: E731
        target_pid = real
        for sneaky in ('{"target":{"kind":"window","pid":4242,"window_id":5},"element_token":"t"}', '{"pid":"4242","element_token":"t"}'):
            r = json.loads(refusal((call % ("click", sneaky)).encode(), ids))
            assert "Monday's own window" in r["result"]["content"][0]["text"], ("Monday's own window, however addressed", sneaky)
        r = json.loads(refusal((call % ("click", '{"target":{"kind":"tab"},"x":1,"y":2}')).encode(), ids))
        assert "can't tell where" in r["result"]["content"][0]["text"], r
        assert address({"target": {"kind": "window", "pid": "31", "window_id": "7"}}) == (31, 7, False)
        target_pid = lambda a: 31  # noqa: E731
        asked = json.loads(refusal((call % ("press_key", '{"target":{"kind":"window","pid":31},"key":"enter"}')).encode(), ids))
        assert "window_id 7: Bench Chat" in asked["result"]["content"][0]["text"], "a target with a pid alone: asked which too"
        mondays_pids = mondays
        # paste what was copied: exactly the clipboard, kept there; nothing to paste when it holds no text; the driver's reason on a bad click
        front_window, board[0] = (lambda: 7), "def add(a, b):\n    return a + b  # copied"
        ok, said = paste({"pid": 31, "window_id": 7, "clipboard": True, "element_token": "s1:4"}, fake, lambda a: {"content": []}, done)
        assert ok and board == ["def add(a, b):\n    return a + b  # copied"] and "what was copied" in said and keys[-1] == ["ctrl", "v"], said
        board[0] = None
        assert "holds no text" in paste({"pid": 31, "window_id": 7, "clipboard": True}, fake, None, done)[1]
        ok, said = paste({"pid": 31, "window_id": 7, "text": "fresh", "element_token": "s9:4"}, fake,
                         lambda a: {"isError": True, "content": [{"type": "text", "text": "stale snapshot s9"}]}, done)
        assert not ok and "stale snapshot s9" in said and "fresh element_token" in said, said
        # the field read back after the paste (2026-12-22: "Typed 16 char(s)", and Chrome's address bar held another address)
        assert landed("5551234567", "+1 (555) 123-4567") and landed("4111111111111111", "4111 1111 1111 1111"), "a field that sets it out its own way"
        assert not landed("5551234567", "(555) 123-") and not landed("hello", "") and landed("->", "a -> b") and not landed("->", "a <- b")
        fake.focus_text = lambda: "https://dashboard.example.com/"
        ok, said = paste({"pid": 31, "window_id": 7, "text": "hello I'm monday"}, fake, None, {})
        assert not ok and "dashboard.example.com" in said and "again: true" in said, said
        fake.focus_text = lambda: "hello I'm monday"
        ok, said = paste({"pid": 31, "window_id": 7, "text": "hello  I'm monday\n"}, fake, None, {})
        assert ok and "holds it now" in said, said
        fake.focus_text = lambda: None
        pid_windows, front_window = real_wins, real_front
        target_pid = real
        r = json.loads(refusal((call % ("paste_text", '{"pid":4242,"text":"yes"}')).encode(), ids))
        assert r["result"]["isError"] and "Monday's own window" in r["result"]["content"][0]["text"], "no pasting into Monday's own window"
        # Monday's own replies carry resultType (the agent's client on protocol 2026-07-28 refused them without it); a read names its tokens
        assert json.loads(result(9, "x"))["result"]["resultType"] == "complete"
        assert json.loads(refusal((call % ("exec_shell", "{}")).encode(), ids))["result"]["resultType"] == "complete"
        # a window as the agent reads it (docs/adr/0052): what can be acted on, once each, with its number; the message box never cut off
        tree = """window_id=7 pid=31 elements=9

- Window "(3) Chat - Chrome"
  - TitleBar [value="(3) Chat - Chrome" actions=[set_value]]
    - [0] Button "Close" [id=9 actions=[invoke]]
  - TabItem "Chat"
    - [1] TabItem "Chat" [id=4 actions=[select]]
      - [2] Button "Close" [actions=[invoke]]
  - Group
    - [3] Edit "Search or start a new chat" [id=77 help="Search" actions=[set_value,text]]
    - DataItem "Asha Rao 12:19 See you
at five"
      - [4] DataItem "Asha Rao 12:19 See you
at five" [actions=[select]]
        - Text "Asha Rao"
        - [5] DataItem [actions=[select]]
    - Separator
    - Image "🚨"
  - [6] Edit "Type a message" [value="on my \\"way\\"" actions=[set_value]]
  - [7] Button "Send" [actions=[invoke]]"""
        els = [{"element_index": 1, "selected": True}, {"element_index": 7, "enabled": False}]
        rows = rows_of(tree, els)
        flat = [t.strip() for t, _ in rows]
        assert flat == ['[0] button "Close"', '[1] tab "Chat" (selected)', '[3] field "Search or start a new chat"', '[4] row "Asha Rao 12:19 See you at five"',
                        '[6] field "Type a message" holds "on my \\"way\\""', '[7] button "Send" (off)'], flat
        many = [(f'[{n}] link "Story {n}"', False) for n in range(400)] + [('[400] field "Type a message"', True), ('[401] button "Send"', False)]
        short = fit(many, 2000)
        assert len(short) < 2100 and short.startswith('[0] link') and short.endswith('[400] field "Type a message"\n[401] button "Send"') and "more here" in short, short
        assert fit(rows, 5000).count("\n") == 5 and fit([], 100) == ""
        # one control by its words: a list item and the link in it are one; two that fit are asked about, never guessed (TASK-2026-0740)
        els = [{"element_index": i, "element_token": f"s1:{i}", "role": r, "label": n, "parent_index": up} for i, r, n, up in (
            (1, "Button", "Bhavye (Bhavye 2020)", None), (2, "ListItem", "Bhavye", None), (3, "Hyperlink", "Bhavye", 2), (4, "Button", "Send", None), (5, "ListItem", "Asha Rao", None))]
        assert control_named(els, "bhavye")["element_index"] == 2 and control_named(els, "asha")["element_index"] == 5
        for want, why in (("Bhavye", "2 controls are called that: [1] button"), ("Nobody", "no control"), ("", "no control")):
            try:
                control_named(els[:1] + [{**els[1], "label": "Bhavye 2"}] if want == "Bhavye" else els, want)
                raise SystemExit(f"{want} must not be guessed")
            except ValueError as e:
                assert why in str(e), e
        # a window's place, without what ticks in its title
        assert place("(115) WhatsApp - Google Chrome") == place("WhatsApp - Google Chrome") and place("*notes - Notepad") == place("notes - Notepad")
        assert place("Inbox (12) - me - Gmail") == place("Inbox - me - Gmail") and place("12% done") == place("40% done") and place("Invoice 12") != place("Invoice 13")
        assert place("WhatsApp - Google Chrome") != place("Prompting Claude - Google Chrome")
        # the steps of one call
        assert step_act({"do": "click", "element": 31}, 3, 26, "s4") == ("click", {"pid": 3, "window_id": 26, "element_token": "s4:31"}, "click [31]")
        assert step_act({"do": "type", "text": "hi", "x": 1, "y": 2}, 3, 26, "s4")[0] == "paste_text"
        assert step_act({"do": "key", "keys": "Ctrl+L"}, 3, 26, "s4") == (PRESS, {"pid": 3, "window_id": 26, "keys": ["ctrl", "l"]}, "press ctrl+l")
        assert step_act({"do": "drag", "x": 1, "y": 2, "to_x": 3, "to_y": 4}, 3, 26, "s4")[1] == {"pid": 3, "window_id": 26, "from_x": 1, "from_y": 2, "to_x": 3, "to_y": 4}
        assert step_act({"do": "wait", "seconds": 90}, 3, 26, "s4")[1] == {"seconds": WAIT_MAX_S} and step_act({"do": "click", "name": "Send"}, 3, 26, "s4")[1]["name"] == "Send"
        assert step_act({"do": "paste", "element": 4}, 3, 26, "s4")[1] == {"pid": 3, "window_id": 26, "element_token": "s4:4", "clipboard": True}
        assert step_act({"do": "menu", "path": ["File", "Save as"]}, 3, 26, "s4")[0] == "invoke_menu"
        two = [{"element_index": i, "element_token": f"s1:{i}", "role": "Button", "label": t} for i, t in ((1, "Send"), (2, "More"), (3, "More"))]
        new = [{**e, "element_index": e["element_index"] + 4, "element_token": f"s2:{e['element_index'] + 4}"} for e in two]
        assert same_control(two, 1, new)["element_token"] == "s2:5" and same_control(two, "3", new)["element_token"] == "s2:7", "the same one, whatever its number is now"
        for i, els in ((3, new[:2] + new + new), (9, new), (1, new[1:])):
            try:
                raise SystemExit(f"[{i}] is not to be guessed: {same_control(two, i, els)}")
            except ValueError as e:
                assert f"[{i}]" in str(e), e
        for bad in ({"do": "click"}, {"do": "menu"}, {"do": "type"}, {"do": "key"}, {"do": "launch_app"}, {"do": "drag", "x": 1}, "click", {"do": "set_value", "value": 1}):
            try:
                step_act(bad, 3, 26, "s4")
                raise SystemExit(f"{bad} says too little")
            except ValueError:
                pass
        listed = "Found 3\n- Monday.exe (pid 1) \"Monday\" [window_id: 5]\n- chrome.exe (pid 2) \"New Tab\" [window_id: 6]\n- x.exe (pid 3) \"Cua.AgentCursorOverlay.default\" [window_id: 7]"
        front_window = lambda: 6  # noqa: E731
        assert other_windows(listed) == '- chrome.exe (pid 2) "New Tab" [window_id: 6] (in front)', other_windows(listed)
        front_window = real_front
        class Img:  # (words the controls say already, and words only drawn)
            width, height = 100, 50
            resize = lambda self, size: self  # noqa: E731
        ocr = [{"text": "Asha Rao", "x": 0, "y": 0, "w": 10, "h": 10}, {"text": "Level 3 cleared", "x": 100, "y": 40, "w": 40, "h": 20}, {"text": "| -", "x": 0, "y": 0, "w": 1, "h": 1}]
        assert drawn(Img(), tree, lambda i: ocr) == ['"Level 3 cleared" at x 60, y 25'], drawn(Img(), tree, lambda i: ocr)
        # Monday's own driver requests carry the agent's envelope when it speaks one (2026-11-30: -32602 without it)
        env = {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}
        assert json.loads(own_request("monday-1", "click", {"pid": 1}, env))["params"]["_meta"] == env
        assert "_meta" not in json.loads(own_request("monday-2", "click", {"pid": 1}))["params"]
        # a refusal that did nothing is done again by Monday (TASK-2026-0706)
        act = {"pid": 3, "window_id": 26, "element_token": "s1:5"}
        chrome = "Background delivery is not available for target window class 'Chrome_WidgetWin_1' on this event kind (text_input). Retry this action with delivery_mode:\"foreground\""
        front = {"delivery_mode": "foreground"}
        assert again("launch_app", {"name": "Notepad"}, 'App name lookup for "Notepad" is temporarily unavailable: … retry') == [("launch_app", {"name": "Notepad"})]
        assert again("type_text", {**act, "text": "hi"}, chrome) == [("paste_text", {**act, "text": "hi", **front})]
        assert again("type_text", {"pid": 3, "x": 1, "y": 2, "text": "hi"}, chrome)[0][0] == "type_text", "a field named by its place, not an element"
        assert again("click", act, chrome) == [("click", {**act, **front})] and again("click", {**act, **front}, chrome) is None, "once"
        combo = {"pid": 3, "window_id": 26, "keys": ["ctrl", "n"]}
        assert again("hotkey", combo, "could not find a UIA AcceleratorKey or …") == [(PRESS, combo)] and again("hotkey", combo, chrome)[0][1]["delivery_mode"] == "foreground"
        pressed = []
        fake = __import__("types").SimpleNamespace(activate=lambda w: True, press=pressed.append, windows=lambda: [])
        assert own_press(combo, fake, lambda: 26)[0] and pressed == [["ctrl", "n"]]
        assert not own_press(combo, fake, lambda: 27)[0] and len(pressed) == 1, "another window in front: no keys pressed"
        assert [t for t, _ in again("click", act, "refused (window_minimized): Element [135] …")] == ["bring_to_front", "click"]
        assert again("click", act, "stale snapshot s1") is None and again("click", {"pid": 3}, "refused (window_minimized)") is None
        # launch_app of the owner's browser: their own window, never Monday's Chrome (2026-12-22); this very process stands in for Monday's, 71 is theirs
        me, exe, W = os.getpid(), os.path.basename(sys.executable), __import__("collections").namedtuple("W", "hwnd pid title process")
        desk, ran, mine = [W(1, me, "Research", exe), W(4, 71, "Chrome", exe), W(2, 71, "Their page - Chrome", exe), W(5, 9, "Notepad", "Notepad.exe")], [], (lambda pid: pid == me)

        def run(cmd):
            ran.append(cmd)
            desk.append(W(3, 71, "New Tab - Chrome", exe))
        h = __import__("types").SimpleNamespace(windows=lambda: list(desk), browser_named=lambda n: {"exe": sys.executable} if n == "Chrome" else None)
        r = new_window({"name": "Chrome"}, h, mine, lambda e: "Profile 1", run)
        assert ran == [[sys.executable, "--profile-directory=Profile 1", "--new-window"]] and "(new)" in r["content"][0]["text"], (ran, r)
        assert [w["window_id"] for w in r["structuredContent"]["windows"]] == [3, 4, 2], r
        assert newcomer(exe, {4, 2}, h, mine)["structuredContent"]["windows"][0]["window_id"] == 3, "the window the driver's answer didn't name"
        assert new_window({"name": "Notepad"}, h, mine, lambda e: "x", run) is None and web_address("web.whatsapp.com") == "https://web.whatsapp.com" and new_window({"urls": ["https://x"]}, h, mine, lambda e: "x", run) is None
        assert new_window({"name": "Chrome"}, h, mine, lambda e: None, run) is None and len(ran) == 1, "no profile known: the driver's launch"
        assert web_address("127.0.0.1:8899/x") == "http://127.0.0.1:8899/x"
        for bad in ("--remote-debugging-port=9222", "file:///C:/x", "javascript:alert(1)", "https://a b"):
            try:
                new_window({"name": "Chrome", "urls": [bad]}, h, mine, lambda e: "Profile 1", run)
                raise SystemExit(f"{bad} is not for a browser's command line")
            except ValueError:
                assert len(ran) == 1, "nothing opened"
        wrong = {"structuredContent": {"pid": me, "windows": [{"window_id": 1}]}}
        assert owners_app({"structuredContent": {"pid": 71}}, set(), h, mine) is None and owners_app({}, set(), h, mine) is None, "a right answer stays"
        r = owners_app(wrong, {1, 2, 4, 5}, h, mine)["structuredContent"]
        assert (r["pid"], [w["window_id"] for w in r["windows"]]) == (71, [3, 4, 2]), r
        del desk[1:]
        assert owners_app(wrong, {1}, h, mine)["isError"] and new_window({"name": "Chrome"}, h, mine, lambda e: "x", run) is None and len(ran) == 1, \
            "never Monday's own instead"
        # the whole proxy over its pipes, a stand-in driver behind it: what is refused undone comes back to the agent done, once, under its own id
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            with open(os.path.join(d, "mcp"), "w", encoding="utf-8") as f:  # (run as `<python> mcp --direct`, in the driver's place)
                f.write("""import json, sys
up, reads, clicks = False, 0, 0
for line in sys.stdin:
    m = json.loads(line); n, a = m["params"]["name"], m["params"]["arguments"]
    r = {"content": [{"type": "text", "text": f"did {n} {json.dumps(a, sort_keys=True)}"}]}
    if n == "get_window_state":
        reads += 1
        r["structuredContent"] = {"snapshot_id": f"s{reads}", "window_id": 26, "window_title": "Chat", "tree_markdown":
            f'- Window "Chat"\\n  - [5] Button "Go" [actions=[invoke]]\\n  - [6] ListItem "Asha Rao" [actions=[select]]\\n  - [7] ListItem "Deaf" [actions=[select]]\\n  - Text "clicks {clicks}"',
            "elements": [{"element_index": i, "element_token": f"s{reads}:{i}", "role": k, "label": t} for i, k, t in ((5, "Button", "Go"), (6, "ListItem", "Asha Rao"), (7, "ListItem", "Deaf"))]}
    elif n == "bring_to_front":
        up = True
    elif n == "hotkey" and a.get("delivery_mode") != "foreground":
        r = {"isError": True, "content": [{"type": "text", "text": "could not find a UIA AcceleratorKey"}]}
    elif n == "click" and not a.get("snapshot_id") and not a.get("element_token"):
        r = {"isError": True, "content": [{"type": "text", "text": "bare element_index is not accepted"}]}
    elif n == "click" and not up:
        r = {"isError": True, "content": [{"type": "text", "text": "refused (window_minimized): Element [5]"}]}
    elif n == "click" and a["element_token"].split(":")[0] != f"s{reads}":
        r = {"isError": True, "content": [{"type": "text", "text": "stale token"}]}
    elif n == "click":
        clicks += not a["element_token"].endswith(":7")
    elif n == "scroll":
        r = {"isError": True, "content": [{"type": "text", "text": "stale snapshot"}]}
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
""")
            p = subprocess.Popen([sys.executable, os.path.abspath(__file__)], cwd=d, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                 encoding="utf-8", env={**os.environ, "MONDAY_CUA_DRIVER": sys.executable, "MONDAY_POINTER": ""})
            say = []
            for i, (tool, a) in enumerate([("get_window_state", {}), ("do_steps", {"steps": [{"do": "click", "element": 5}]}), ("do_steps", {"steps": [{"do": "key", "keys": ["ctrl", "n"]}]}),
                                           ("click", {"element_index": 5}),
                                           ("do_steps", {"steps": [{"do": "click", "name": "asha rao"}, {"do": "wait", "seconds": 0}, {"do": "scroll"}, {"do": "click", "element": 5}]}),
                                           ("do_steps", {"steps": [{"do": "click", "name": "Nobody"}]}),
                                           ("do_steps", {"steps": [], "todos": [{"content": "Look", "status": "completed"}]}),
                                           ("do_steps", {"steps": [{"do": "click", "name": "Asha Rao"}, {"do": "click", "element": 5}, {"do": "click", "element": 6}]}),
                                           ("do_steps", {"steps": [{"do": "click", "element": 7}, {"do": "click", "element": 5}]})]):
                p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                                          "params": {"name": tool, "arguments": {"pid": 999999, "window_id": 26, **a}}}) + "\n")
                p.stdin.flush()
                m = json.loads(p.stdout.readline())
                assert "structuredContent" not in m["result"] and m["result"]["resultType"] == "complete", m
                say.append((m["id"], bool(m["result"].get("isError")), " ".join(c["text"] for c in m["result"]["content"])))
            p.stdin.close()
            assert p.wait(20) == 0 and [x[0] for x in say] == list(range(9)) and not say[6][1] and "Nothing was done" in say[6][2], say
            assert 'read s1: act on a control by element_token "s1:<its number>"' in say[0][2] and '[5] button "Go"' in say[0][2] and "actions=" not in say[0][2], say[0]
            assert not say[1][1] and "Done: click [5]." in say[1][2], say[1]
            assert "Now: " in say[1][2] and '"clicks 1"' in say[1][2], ("an act ends with a look at what it did", say[1])
            assert say[2][1] and "ctrl+n was not pressed" in say[2][2], say[2]  # (Monday's own keys; there is no such window here)
            assert say[3][1] and "goes through do_steps" in say[3][2], say[3]
            assert say[4][1] and "Done: click “asha rao”; wait. Stopped: step 3 (scroll down) failed: stale snapshot" in say[4][2] and "Not done: 2 of 4" in say[4][2], say[4]
            assert not say[7][1] and "Done: click “Asha Rao”; click [5]; click [6]." in say[7][2], ("the numbers of the agent's look go on working", say[7])
            assert say[8][1] and "Done: click [7]. Stopped: after step 1: nothing in the window shows that it did anything" in say[8][2] and "Not done: 1 of 2" in say[8][2], \
                ("a click Windows swallowed: nothing is written or sent after it", say[8])
            assert say[5][1] and "Done: nothing. Stopped: step 1" in say[5][2] and "no control is called that" in say[5][2], say[5]
        # Monday asked before each act (docs/adr/0056), a stand-in for Core answering: go, no, still waiting, and nobody there
        import http.server
        els = [{"element_index": 5, "element_token": "s1:5", "role": "Button", "label": "Send", "frame": {"x": 110, "y": 220, "w": 40, "h": 20}},
               {"element_index": 6, "element_token": "s1:6", "role": "Edit", "label": "Password", "frame": {"x": 100, "y": 200, "w": 400, "h": 400}}]
        one = '[{"do": "type", "text": "a ] b"}'
        assert read_steps(one + ']') == read_steps(one) == read_steps(one + ', ') == [{"do": "type", "text": "a ] b"}], "the last bracket left out"
        for bad in ('[{"do": "type", "te', '{"do": "key"', 'click 5'):
            try:
                raise AssertionError((bad, read_steps(bad)))
            except json.JSONDecodeError:
                pass
        assert acts_of([{"do": "click", "element": 5}, {"do": "click", "x": 20, "y": 25}, {"do": "click", "name": "password"}, {"do": "type", "text": "hi"}, {"do": "key", "keys": ["enter"]},
                        {"do": "paste"}, {"do": "menu", "path": ["File", "Delete"]}, {"do": "wait"}, {"do": "click", "name": "Yes"}, {"do": "what"}, {"do": "click", "element": 5}],
                       1, 2, "s1", els, (100, 200)) == [
            {"do": "click", "name": "Send", "role": "Button"}, {"do": "click", "name": "Send", "role": "Button"}, {"do": "click", "name": "Password", "role": "Edit"},
            {"do": "type", "name": "Password", "text": "hi"}, {"do": "key", "name": "Password", "keys": ["enter"]}, {"do": "paste", "name": "Password"},
            {"do": "menu", "name": "Delete"}, {"do": "wait"}, {"do": "click", "name": "Yes"}], "each act by its control's words, also by its place; nothing after a step that fails"
        assert "MONDAY_MCP_TOKEN" in os.environ or ask_monday({"op": "read"}) is None, "outside a session of Monday's: as before"
        told, answer = [], [{"go": True}]

        class Stand(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert self.path == "/api/mcp/gateway/hand" and self.headers["Authorization"] == "Bearer t-1"
                told.append(b)
                data = json.dumps({"go": True} if b["op"] == "read" else answer[0]).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            with open(os.path.join(d, "mcp"), "w", encoding="utf-8") as f:
                f.write('''import json, sys
reads, clicks = 0, 0
for line in sys.stdin:
    m = json.loads(line); n, a = m["params"]["name"], m["params"]["arguments"]
    r = {"content": [{"type": "text", "text": f"did {n}"}]}
    if n == "get_window_state":
        reads += 1
        rows = [(5, "Button", "Go"), (6, "ListItem", "Asha Rao")] + ([(8, "Button", "Yes")] if clicks else [])
        tree = f'- Window "Files"\\n  - Text "clicks {clicks}"' + ('\\n  - Text "Are you sure you want to delete 3 files?"' if clicks else "")
        r["structuredContent"] = {"snapshot_id": f"s{reads}", "window_id": 26, "window_title": "Files", "tree_markdown":
            tree + "".join(f'\\n  - [{i}] {k} "{t}" [actions=[invoke]]' for i, k, t in rows),
            "elements": [{"element_index": i, "element_token": f"s{reads}:{i}", "role": k, "label": t} for i, k, t in rows]}
    elif n == "click":
        clicks += 1
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
''')
            srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stand)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            p = subprocess.Popen([sys.executable, os.path.abspath(__file__)], cwd=d, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8",
                                 env={**os.environ, "MONDAY_CUA_DRIVER": sys.executable, "MONDAY_POINTER": "", "MONDAY_MCP_TOKEN": "t-1",
                                      "MONDAY_MCP_CORE": f"http://127.0.0.1:{srv.server_port}"})

            def ask(tool, **a):
                p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": {"pid": 999999, "window_id": 26, **a}}}) + "\n")
                p.stdin.flush()
                r = json.loads(p.stdout.readline())["result"]
                return bool(r.get("isError")), " ".join(c["text"] for c in r["content"])
            ask("get_window_state")
            answer[0] = {"go": False, "why": "You denied: Click “Go”."}
            err, said = ask("do_steps", steps=[{"do": "click", "element": 5}])
            assert err and said == "Nothing was done: You denied: Click “Go”.", said
            last = [b for b in told if b["op"] == "act"][-1]
            assert last["acts"] == [{"do": "click", "name": "Go", "role": "Button"}] and [w["title"] for w in last["seen"]] == ["Files"], ("told what it read and what it would do", last)
            answer[0] = {"go": False, "wait": True, "why": "Still waiting"}
            err, said = ask("do_steps", steps=[{"do": "click", "element": 5}])
            assert not err and "nothing was done" in said and "Call do_steps again now with pid 999999, window_id 26 and exactly the same steps" in said, said
            err, said = ask("launch_app", name="Notepad")
            assert not err and "Call launch_app again" in said and told[-1]["acts"] == [{"do": "open", "name": "Notepad"}], said
            answer[0] = {"go": True}
            err, said = ask("do_steps", steps=[{"do": "click", "element": 5}, {"do": "click", "name": "Yes"}])
            asked = [b for b in told if b["op"] == "act"][-2:]
            assert not err and "Done: click [5]; click “Yes”." in said, said
            assert [len(b["acts"]) for b in asked] == [2, 1] and not asked[0]["dialog"].count("delete") and "delete 3 files?" in asked[1]["dialog"], ("a Yes that only came up now: asked again, with its question", asked)
            srv.shutdown()
            srv.server_close()
            err, said = ask("do_steps", steps=[{"do": "click", "element": 6}])
            assert err and "Monday isn't answering, so nothing was done." in said, said
            p.stdin.close()
            assert p.wait(20) == 0
        h = hands()
        assert h.shows_secret("sk-" + "a" * 30) and not h.shows_secret(prompt) and h.PASTE_SETTLE_S > 0, "the real helpers load beside it"
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:  # the owner's switch "Monday can look at my screen", as Core keeps it: off or unreadable, no picture
            kept, os.environ["MONDAY_DB"] = os.environ.get("MONDAY_DB"), os.path.join(d, "monday.db")
            assert may_look() is False, "no settings to read"
            db = sqlite3.connect(os.environ["MONDAY_DB"])
            db.execute("CREATE TABLE settings(key TEXT, value TEXT)")
            db.commit()
            assert may_look() is True, "never touched: on, as Core has it"
            db.execute("INSERT INTO settings VALUES('can_look', 'false')")
            db.commit()
            db.close()
            assert may_look() is False
            os.environ.pop("MONDAY_DB") if kept is None else os.environ.__setitem__("MONDAY_DB", kept)
        print("cua_proxy self-check: OK,", len(ALLOWED), "tools allowed, none of them on Monday's own window; its cursor shows where it acts;"
              " a window told in short with nothing to act on lost; several acts in a call, stopped at the first that fails; an act ends with a look;"
              " paste_text exact, checked, never into another app, never repeated blind, never sent")
    else:
        main()
