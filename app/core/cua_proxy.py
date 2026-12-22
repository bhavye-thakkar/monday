"""MCP stdio proxy between Hermes and cua-driver: only the desktop tools Monday hands an AI.

Hermes starts this through ACP `mcpServers` (see workers.Hermes). It runs `cua-driver mcp --direct` and forwards
JSON-RPC lines both ways, keeping only ALLOWED tools in `tools/list` and refusing calls to anything else.
An allow-list, not a deny-list: tools a future driver adds (installs, recordings, clipboard…) stay out until
someone adds them here. It also keeps the tool surface small, which a text-only model needs: with all 57 tools
Hermes' model searched them, then fell back to its slow browser tool (measured 2026-09-24).
Run directly for a self-check: python -m core.cua_proxy --check
"""
import hashlib
import itertools
import json
import math
import os
import re
import subprocess
import sys
import threading
import time

# Read the screen as text (UI Automation) and act on apps. Not allowed: kill_app, the driver's clipboard, recordings, installs,
# driver config, file transfer in browsers, screenshots (the model can't see pixels) and session/debug plumbing.
ALLOWED = {
    "list_apps", "list_windows", "get_window_state", "get_accessibility_tree", "verify_state", "get_screen_size",
    "launch_app", "bring_to_front", "invoke_menu",
    "click", "double_click", "right_click", "scroll", "type_text", "press_key", "hotkey", "set_value", "paste_text",
}


ACTS = {"click", "double_click", "right_click", "scroll", "type_text", "press_key", "hotkey", "set_value", "invoke_menu", "bring_to_front",
        "paste_text"}
# Monday's own tool, answered here (the driver never sees it): a text in one exact paste. type_text sends a key per character (WM_CHAR):
# slow for a prompt, and code, URLs and non-English text came out wrong (2026-11-01 audit). Monday's own hands paste long text through the
# clipboard (computer.insert); this gives an agent the same, behind the guard below, with the clipboard checked and the owner's put back.
PASTE_TOOL = {"name": "paste_text", "description": (
    "Monday's own: put text into an app's field in one exact paste (clipboard + Ctrl+V). Use it instead of type_text for anything longer "
    "than a few words, several lines, code, a URL or non-English text. Pass pid and window_id (both from list_windows: two windows of "
    "one app share a pid, e.g. a browser's ChatGPT and Claude), the exact text, and the field's element_token to click it first. It never "
    "presses Enter and never sends: press_key {key: enter} does, only when the owner asked to send or submit. The owner's clipboard text "
    "is put back afterwards. Read the window again to check the text arrived. To put in what you just copied (an app's Copy button, "
    "ctrl+c), pass clipboard: true instead of text: exactly what the clipboard holds goes in, never retyped."),
    "inputSchema": {"type": "object", "required": ["pid"], "properties": {
        "pid": {"type": "integer"}, "window_id": {"type": "integer"}, "text": {"type": "string"}, "element_token": {"type": "string"},
        "clipboard": {"type": "boolean", "description": "true: paste exactly what the clipboard holds now (what you just copied), instead of text"},
        "again": {"type": "boolean", "description": "true only when reading the window showed an earlier paste of this text didn't arrive"}}}}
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
GLIDES = {"click", "double_click", "right_click", "type_text", "set_value", "paste_text"}  # (paste_text: by its own click)
NO_SESSION = {"bring_to_front", "paste_text"}  # acts whose driver call takes no session
CURSOR_IDLE_MS = 5000      # it leaves the screen: Core and each agent have a driver, so one that is done must not stay beside the next
CURSOR_WAIT_S = 5.0        # one cursor call's answer, at most
FRAMES_MAX = 2000          # element centres kept from the latest snapshots


def frames_of(result, frames):
    """A get_window_state result's elements: each one's centre on the screen by its token (the driver's frames are screen pixels)."""
    for e in ((result or {}).get("structuredContent") or {}).get("elements") or []:
        f = e.get("frame") if isinstance(e, dict) else None
        if f and e.get("element_token"):
            frames[e["element_token"]] = (f["x"] + f["w"] / 2, f["y"] + f["h"] / 2)
    while len(frames) > FRAMES_MAX:
        frames.pop(next(iter(frames)))


def with_snapshot(msg, reads):
    """An act named by a bare element_index: the index is one of the agent's own last read of that window (`reads`: {window_id: snapshot_id}, and
    the driver takes no older one), so Monday says which read it was, where the driver refused it and the agent spent a turn on saying so
    (2026-12-21). -> True when the call was completed."""
    p = msg.get("params") if isinstance(msg, dict) else None
    a = p.get("arguments") if isinstance(p, dict) else None
    if not isinstance(a, dict) or p.get("name") not in ACTS or a.get("element_index") is None or a.get("element_token") or a.get("snapshot_id"):
        return False
    sid = reads.get(address(a)[1])
    if sid:
        a["snapshot_id"] = sid
    return bool(sid)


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
        return [(PASTE_TOOL["name"] if name == "type_text" and args.get("x") is None else name, {**args, "delivery_mode": "foreground"})]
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


def cursor_calls(name, point, was):
    """The driver calls before an act (`name`; None: only show it) at `point`, the cursor last sent to `was`: its session (the driver ends an idle
    one, and an act in an ended one is refused; 2 ms, nothing when it is there), its pace, and the move where the act doesn't glide itself."""
    calls = [("start_session", {"session": CURSOR}),
             ("set_agent_cursor_motion", {"session": CURSOR, "glide_duration_ms": glide_ms(was, point), "idle_hide_ms": CURSOR_IDLE_MS,
                                          "turn_radius": 1})]  # straight there: its own 80 px turned like a car, 1.8 times the way going back
    if point and name not in GLIDES:
        calls.append(("move_cursor", {"session": CURSOR, "x": round(point[0]), "y": round(point[1]), "scope": "window"}))
    return calls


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
    return str(PROFILE).lower().replace("\\", "/") in " ".join(psutil.Process(pid).cmdline()).lower().replace("\\", "/")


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


def new_window(args, h, mine=mondays_chrome, profile=last_profile, run=subprocess.Popen):
    """launch_app of a browser the owner has open, Monday's own way: a new window in the profile they used last, asked of the browser itself (no
    keys and nothing brought to the front: Ctrl+N failed while the owner was typing elsewhere). The driver's launch took 20-27 s and brought up
    Chrome's "Who's using Chrome?" page, which has no address bar (2026-12-22, live: that page is on at every start here). None: not a browser
    by name, none of its windows open, or no new one came: the driver's launch, as before."""
    b = h.browser_named(str(args["name"])) if set(args) == {"name"} else None
    if not b:
        return None
    exe = os.path.basename(b["exe"])
    before, last = {w.hwnd for w in theirs(h, exe, mine)}, profile(exe)
    if not before or not last:  # (not open: started here, it would be this short-lived process's child)
        return None
    run([b["exe"], f"--profile-directory={last}", "--new-window"])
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


def filter_line(line, list_ids):
    """cua-driver -> Hermes: strip denied tools from a tools/list result, Monday's own added. Returns the (possibly rewritten) line."""
    try:
        msg = json.loads(line)
    except ValueError:
        return line
    if isinstance(msg, dict) and msg.get("id") in list_ids and isinstance(msg.get("result"), dict):
        list_ids.discard(msg["id"])
        # (no outputSchema: with one, the agent's MCP client throws away an answer of Monday's own as "did not return structured content", so an act
        # that had been done was told as failed and done again: TASK-2026-0734, 2026-12-22)
        msg["result"]["tools"] = [{k: v for k, v in t.items() if k != "outputSchema"} for t in msg["result"].get("tools", [])
                                  if t.get("name") in ALLOWED - {PASTE_TOOL["name"]}] + [PASTE_TOOL]
        return (json.dumps(msg) + "\n").encode()
    return line


def result(rid, text, error=True):
    """A reply of Monday's own. resultType: the agent's MCP client on protocol revision 2026-07-28 refuses a result without it ("missing
    required resultType": every paste_text failed so, 2026-11-30); clients of earlier revisions drop it."""
    return (json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"resultType": "complete", "isError": error,
                                                               "content": [{"type": "text", "text": text}]}}) + "\n").encode()


def with_tokens(line):
    """A get_window_state reply as the agent reads it: its text listed controls by [index] with neither the snapshot_id nor the tokens (they
    are only in structuredContent, which the agent doesn't see), so its element acts were all refused ("bare element_index is not accepted")
    and it fell back to guessing (2026-11-30). The text's first line now says them. Anything else, or a reply it can't read, as it was."""
    try:
        msg = json.loads(line)
        res = msg["result"]
        sc = res.get("structuredContent") or {}
        sid, els = sc.get("snapshot_id"), [e for e in sc.get("elements") or [] if isinstance(e, dict) and e.get("element_token")]
        texts = [c for c in res.get("content") or [] if isinstance(c, dict) and c.get("type") == "text"]
        if not sid or not els or not texts:
            return line
        if all(e["element_token"] == f"{sid}:{e.get('element_index')}" for e in els):
            ex = els[min(1, len(els) - 1)]["element_index"]
            head = (f"snapshot_id={sid}: act on a control by its element_token \"{sid}:<its [index]>\" (e.g. [{ex}] is \"{sid}:{ex}\"), "
                    "good until this window is read again")
        else:
            head = "element_tokens: " + ", ".join(f"[{e.get('element_index')}]={e['element_token']}" for e in els[:300])
        texts[0]["text"] = head + "\n" + texts[0]["text"]
        return (json.dumps(msg) + "\n").encode()
    except (ValueError, KeyError, TypeError, AttributeError):
        return line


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
    if name is not None and name not in ALLOWED:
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
        if name != PASTE_TOOL["name"] and pid is not None and wid is None and not by_element:
            try:
                wins = pid_windows(pid)
            except Exception:  # (Windows didn't list them: the driver's own default, as before)
                wins = []
            if len(wins) > 1:
                return result(msg.get("id"), which_window(pid, wins))
    return None


def main():
    child = subprocess.Popen([os.environ["MONDAY_CUA_DRIVER"], "mcp", "--direct"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=sys.stderr, bufsize=0)
    list_ids, lock, frames, was, answered, pastes, n = set(), threading.Lock(), {}, [None], {}, {}, itertools.count(1)  # (was: the cursor's last place)
    meta = [None]  # the agent's latest per-request envelope (params._meta), put on Monday's own requests too
    reads, asked, sending = {}, {}, threading.Lock()  # each window's last read; the agent's acts under way {id: (tool, args)}; one line at a time
    before = {}  # {id of a launch_app: the windows there were}

    def out(data):
        with lock:
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()

    def send(line):
        with sending:
            child.stdin.write(line)
            child.stdin.flush()

    def call(name, args, wait):
        """One driver call of Monday's own (its id never shown to Hermes), answered before the next: its result, or None."""
        rid = f"monday-{next(n)}"
        answered[rid] = [threading.Event(), None]
        send(own_request(rid, name, args, meta[0]))
        answered[rid][0].wait(wait)
        msg = answered.pop(rid)[1] or {}
        if "result" in msg:
            return msg["result"]
        return {"isError": True, "content": [{"type": "text", "text": (msg.get("error") or {}).get("message")  # (the driver's reason: a stale
                                              or f"the driver didn't answer in {wait:.0f} s"}]}               # token said so, 2026-11-30)

    def own_paste(args):
        try:
            return paste(args, hands(), lambda a: call("click", in_session("click", a), PASTE_CLICK_WAIT_S), pastes)
        except Exception as e:  # (the clipboard held by another app, a driver gone: said, nothing pasted)
            return False, f"Nothing was pasted: {type(e).__name__}: {e}"

    def redo(rid, steps):
        """again()'s calls, one after the other; the agent gets the last answer (or the first that fails), and is told whose doing it was."""
        res = {}
        for name, args in steps:
            if name == PASTE_TOOL["name"]:
                ok, words = own_paste({**args, "again": True})  # (a new act of the agent's, not a blind repeat: the driver did none of it)
                res = {"isError": not ok, "content": [{"type": "text", "text": words}]}
            elif name == PRESS:
                try:
                    ok, words = own_press(args, hands())
                except Exception as e:  # (a key Monday has no name for: said, nothing pressed)
                    ok, words = False, f"Nothing was pressed: {type(e).__name__}: {e}"
                res = {"isError": not ok, "content": [{"type": "text", "text": words}]}
            else:
                res = call(name, args, ACT_WAIT_S)
            if res.get("isError"):
                break
        first = [{"type": "text", "text": "[Monday: that couldn't be done in the background, " + (
            "and doing it with the window in front failed too:]" if res.get("isError") else "so I brought the window to the front and did it there.]")}]
        if steps[-1][0] == "launch_app":
            first = [{"type": "text", "text": "[Monday: Windows' app list was busy, so I tried twice.]"}]
        out((json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"resultType": "complete", **res, "content": first + (res.get("content") or [])}})
             + "\n").encode())

    def opened(msg, was):
        """launch_app's answer, with the owner's own browser in it, never Monday's (owners_app)."""
        try:
            right = owners_app(msg["result"], was, hands())
        except Exception as e:  # (a process gone in between, no windows to list: the driver's own answer, as before)
            print(f"owners_app: {type(e).__name__}: {e}", file=sys.stderr)
            right = None
        out((json.dumps({**msg, "result": {"resultType": "complete", **right}} if right else msg) + "\n").encode())

    def to_child():
        for line in sys.stdin.buffer:
            reply = refusal(line, list_ids)
            if reply:
                out(reply)
                continue
            try:
                msg = json.loads(line) if b'"tools/call"' in line or b'"_meta"' in line else {}
                p = msg.get("params") or {}
            except (ValueError, AttributeError):
                msg, p = {}, {}
            if isinstance(p, dict) and isinstance(p.get("_meta"), dict) and p["_meta"]:
                meta[0] = p["_meta"]
            if with_snapshot(msg, reads):
                line = (json.dumps(msg) + "\n").encode()
            if p.get("name") in ACTS and isinstance(p.get("arguments"), dict):  # Monday's cursor (cursor_calls), each call answered before the
                point = cursor_point(p["name"], p["arguments"], frames)          # next, as Monday's own hands do
                for name, args in cursor_calls(p["name"], point, was[0]):
                    call(name, args, CURSOR_WAIT_S)
                was[0] = point or was[0]
                p["arguments"] = in_session(p["name"], p["arguments"])
                line = (json.dumps(msg) + "\n").encode()
            if p.get("name") == PASTE_TOOL["name"]:
                ok, words = own_paste(p.get("arguments") or {})
                out(result(msg.get("id"), words, error=not ok))
                continue
            if p.get("name") == "launch_app":
                try:
                    own = new_window(p.get("arguments") or {}, hands())
                except Exception as e:  # (no window to press in, a process gone: the driver's launch)
                    print(f"new_window: {type(e).__name__}: {e}", file=sys.stderr)
                    own = None
                if own:
                    out((json.dumps({"jsonrpc": "2.0", "id": msg.get("id"), "result": {"resultType": "complete", **own}}) + "\n").encode())
                    continue
            if p.get("name") in (*ACTS, "launch_app") and isinstance(p.get("arguments"), dict):
                asked[msg.get("id")] = (p["name"], p["arguments"])
                if p["name"] == "launch_app":
                    before[msg.get("id")] = {w.hwnd for w in hands().windows()}
            send(line)
        child.stdin.close()  # Hermes is done: cua-driver exits when its stdin closes

    threading.Thread(target=to_child, daemon=True).start()
    for line in child.stdout:
        if b'"monday-' in line and len(line) < 1 << 20:
            try:
                msg = json.loads(line)
                if str(msg.get("id")).startswith("monday-"):
                    if msg["id"] in answered:
                        answered[msg["id"]][1] = msg
                        answered[msg["id"]][0].set()
                    continue
            except (ValueError, AttributeError):
                pass
        if asked and len(line) < 1 << 20:  # an act's answer: one the driver refused undone, Monday does again itself (again)
            try:
                msg = json.loads(line)
                act, res = asked.pop(msg.get("id"), None), msg.get("result") or {}
                steps = again(*act, " ".join(c.get("text", "") for c in res.get("content") or [])) if act and res.get("isError") else None
            except (ValueError, AttributeError, TypeError):
                act = steps = None
            if act and act[0] == "launch_app" and not res.get("isError"):
                threading.Thread(target=opened, args=(msg, before.pop(msg["id"], set())), daemon=True).start()
                continue
            if steps:
                threading.Thread(target=redo, args=(msg["id"], steps), daemon=True).start()  # (its answers come through this very loop)
                continue
        if b'"elements"' in line:
            try:
                res = json.loads(line).get("result")
                frames_of(res, frames)
                sc = res.get("structuredContent") or {}
                if sc.get("snapshot_id") and sc.get("window_id") is not None:
                    reads[sc["window_id"]] = sc["snapshot_id"]
            except (ValueError, AttributeError, KeyError, TypeError):
                pass
            line = with_tokens(line)
        out(filter_line(line, list_ids))
    sys.exit(child.wait())


if __name__ == "__main__":
    if "--check" in sys.argv:
        ids = set()
        assert refusal(b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n', ids) is None and ids == {1}
        got = json.loads(filter_line(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": [
            {"name": "click", "outputSchema": {"type": "object"}}, {"name": "kill_app"}, {"name": "clipboard_read"}]}}).encode(), ids))
        assert not any("outputSchema" in t for t in got["result"]["tools"]), "no answer of Monday's own is thrown away for its shape"
        assert [t["name"] for t in got["result"]["tools"]] == ["click", "paste_text"] and not ids, "denied ones out, Monday's own paste in"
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
        ready = ["start_session", "set_agent_cursor_motion"]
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
        got = json.loads(filter_line(json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"tools": [
            {"name": "click"}, {"name": "paste_text", "x": 1}]}}).encode(), {2}))
        assert got["result"]["tools"] == [{"name": "click"}, PASTE_TOOL], "Monday's own paste_text listed, never the driver's"
        # Monday's own replies carry resultType (the agent's client on protocol 2026-07-28 refused them without it); a read names its tokens
        assert json.loads(result(9, "x"))["result"]["resultType"] == "complete"
        assert json.loads(refusal((call % ("exec_shell", "{}")).encode(), ids))["result"]["resultType"] == "complete"
        read = {"jsonrpc": "2.0", "id": 5, "result": {"content": [{"type": "text", "text": "window_id=7 pid=31 elements=2\n- [0] Window"}],
                "structuredContent": {"snapshot_id": "s00000003", "elements": [{"element_index": 0, "element_token": "s00000003:0"},
                                                                               {"element_index": 8, "element_token": "s00000003:8"}]}}}
        first = json.loads(with_tokens((json.dumps(read) + "\n").encode()))["result"]["content"][0]["text"].split("\n")[0]
        assert "snapshot_id=s00000003" in first and '"s00000003:8"' in first, first
        odd = json.loads(json.dumps(read))
        odd["result"]["structuredContent"]["elements"][1]["element_token"] = "t-xyz"
        assert "[8]=t-xyz" in json.loads(with_tokens(json.dumps(odd).encode()))["result"]["content"][0]["text"], "tokens of another form: listed"
        assert with_tokens(b'{"jsonrpc":"2.0","id":6,"result":{"content":[]}}\n') == b'{"jsonrpc":"2.0","id":6,"result":{"content":[]}}\n'
        assert with_tokens(b"not json\n") == b"not json\n"
        # Monday's own driver requests carry the agent's envelope when it speaks one (2026-11-30: -32602 without it)
        env = {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}
        assert json.loads(own_request("monday-1", "click", {"pid": 1}, env))["params"]["_meta"] == env
        assert "_meta" not in json.loads(own_request("monday-2", "click", {"pid": 1}))["params"]
        # a bare element_index is the agent's own last read of that window; a refusal that did nothing is done again by Monday (TASK-2026-0706)
        bare = {"params": {"name": "click", "arguments": {"element_index": 135, "window_id": 26, "pid": 3}}}
        assert with_snapshot(bare, {26: "s00000002"}) and bare["params"]["arguments"]["snapshot_id"] == "s00000002"
        assert not with_snapshot(bare, {26: "s00000009"}), "one it names stays"
        assert not with_snapshot({"params": {"name": "click", "arguments": {"element_index": 1, "window_id": 27}}}, {26: "s1"}), "a window never read: refused as before"
        assert not with_snapshot({"method": "tools/list"}, {}) and not with_snapshot({}, {})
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
        assert new_window({"name": "Notepad"}, h, mine, lambda e: "x", run) is None and new_window({"urls": ["https://x"]}, h, mine, lambda e: "x", run) is None
        assert new_window({"name": "Chrome"}, h, mine, lambda e: None, run) is None and len(ran) == 1, "no profile known: the driver's launch"
        wrong = {"structuredContent": {"pid": me, "windows": [{"window_id": 1}]}}
        assert owners_app({"structuredContent": {"pid": 71}}, set(), h, mine) is None and owners_app({}, set(), h, mine) is None, "a right answer stays"
        r = owners_app(wrong, {1, 2, 4, 5}, h, mine)["structuredContent"]
        assert (r["pid"], [w["window_id"] for w in r["windows"]]) == (71, [3, 4, 2]), r
        del desk[1:]
        assert owners_app(wrong, {1}, h, mine)["isError"] and new_window({"name": "Chrome"}, h, mine, lambda e: "x", run) is None and len(ran) == 1, \
            "never Monday's own instead"
        # the whole proxy over its pipes, a stand-in driver behind it: what is refused undone comes back to the agent done, once, under its own id
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "mcp"), "w", encoding="utf-8") as f:  # (run as `<python> mcp --direct`, in the driver's place)
                f.write("""import json, sys
up = False
for line in sys.stdin:
    m = json.loads(line); n, a = m["params"]["name"], m["params"]["arguments"]
    r = {"content": [{"type": "text", "text": f"did {n} {json.dumps(a, sort_keys=True)}"}]}
    if n == "get_window_state":
        r["structuredContent"] = {"snapshot_id": "s1", "window_id": 26, "elements": [{"element_index": 5, "element_token": "s1:5"}]}
    elif n == "bring_to_front":
        up = True
    elif n == "hotkey" and a.get("delivery_mode") != "foreground":
        r = {"isError": True, "content": [{"type": "text", "text": "could not find a UIA AcceleratorKey"}]}
    elif n == "click" and not a.get("snapshot_id"):
        r = {"isError": True, "content": [{"type": "text", "text": "bare element_index is not accepted"}]}
    elif n == "click" and not up:
        r = {"isError": True, "content": [{"type": "text", "text": "refused (window_minimized): Element [5]"}]}
    elif n == "scroll":
        r = {"isError": True, "content": [{"type": "text", "text": "stale snapshot"}]}
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
""")
            p = subprocess.Popen([sys.executable, os.path.abspath(__file__)], cwd=d, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                 encoding="utf-8", env={**os.environ, "MONDAY_CUA_DRIVER": sys.executable})
            say = []
            for i, (tool, a) in enumerate([("get_window_state", {}), ("click", {"element_index": 5}), ("hotkey", {"keys": ["ctrl", "n"]}), ("scroll", {})]):
                p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                                          "params": {"name": tool, "arguments": {"pid": 999999, "window_id": 26, **a}}}) + "\n")
                p.stdin.flush()
                m = json.loads(p.stdout.readline())
                say.append((m["id"], bool(m["result"].get("isError")), " ".join(c["text"] for c in m["result"]["content"])))
            p.stdin.close()
            assert p.wait(20) == 0 and [s[0] for s in say] == [0, 1, 2, 3], say
            assert not say[1][1] and "brought the window to the front" in say[1][2] and '"snapshot_id": "s1"' in say[1][2], say[1]
            assert say[2][1] and "ctrl+n was not pressed" in say[2][2] and "failed too" in say[2][2] and "did it there" not in say[2][2], say[2]  # (Monday's own keys; there is no such window here)
            assert say[3][1] and say[3][2] == "stale snapshot", "a refusal Monday can't put right reaches the agent as it is"
        h = hands()
        assert h.shows_secret("sk-" + "a" * 30) and not h.shows_secret(prompt) and h.PASTE_SETTLE_S > 0, "the real helpers load beside it"
        print("cua_proxy self-check: OK,", len(ALLOWED), "tools allowed, none of them on Monday's own window; its cursor shows where it acts;"
              " paste_text exact, checked, never into another app, never repeated blind, never sent")
    else:
        main()
