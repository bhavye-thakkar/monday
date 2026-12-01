"""MCP stdio proxy between Hermes and cua-driver: only the desktop tools Monday hands an AI.

Hermes starts this through ACP `mcpServers` (see workers.Hermes). It runs `cua-driver mcp --direct` and forwards
JSON-RPC lines both ways, keeping only ALLOWED tools in `tools/list` and refusing calls to anything else.
An allow-list, not a deny-list: tools a future driver adds (installs, recordings, clipboard…) stay out until
someone adds them here. It also keeps the tool surface small, which a text-only model needs: with all 57 tools
Hermes' model searched them, then fell back to its slow browser tool (measured 2026-09-24).
Run directly for a self-check: python -m core.cua_proxy --check
"""
import hashlib
import json
import os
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
MINE = ("Monday's own window, notch and pet are the owner's: an agent may not act on them (only the owner answers Monday's approvals). "
        "Work on the other apps.")
MINE_TTL_S = 5.0  # Monday's own processes looked up again at most this often (its window restarts with a new pid)
_mine = (0.0, frozenset())
# Monday's cursor (the owner, 2026-10-24: "it should be using its cursor"): cua-driver acts in the background (UIA Invoke, posted keys) and
# draws nothing for it, so an agent's work was invisible. The driver can draw an agent cursor of its own over the screen (a session's
# overlay, move_cursor; the owner's real mouse never moves): before each act on an element a snapshot placed, it glides there first.
CURSOR = "monday"          # the driver session that owns the cursor
CURSOR_GLIDE_S = 0.3       # it reaches the element before the act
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


def cursor_point(name, args, frames):
    """Where an acting call lands, when a snapshot placed its element (a token is "<snapshot_id>:<element_index>"), else None."""
    if name not in ACTS or not isinstance(args, dict):
        return None
    token = args.get("element_token") or (f"{args['snapshot_id']}:{args['element_index']}"
                                          if args.get("snapshot_id") and args.get("element_index") is not None else None)
    return frames.get(token)


def cursor_calls(point, started):
    """The driver calls that show Monday's cursor at `point`: its session and cursor once, then the move (the overlay only)."""
    first = [("start_session", {"session": CURSOR}), ("set_agent_cursor_enabled", {"session": CURSOR, "enabled": True})] if not started else []
    return first + [("move_cursor", {"session": CURSOR, "x": round(point[0]), "y": round(point[1]), "scope": "window"})]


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


def pid_windows(pid):
    """The app windows of `pid` (core.computer.windows: visible, titled, top-level), top of the z-order first."""
    return [w for w in hands().windows() if w.pid == pid]


def front_window():
    """The window in front (its hwnd), None off Windows: a paste goes only into the very window it was told, not another of its app's."""
    if sys.platform != "win32":
        return None
    import ctypes
    return ctypes.windll.user32.GetForegroundWindow() or None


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
        msg["result"]["tools"] = [t for t in msg["result"].get("tools", []) if t.get("name") in ALLOWED - {PASTE_TOOL["name"]}] + [PASTE_TOOL]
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
    finally:
        if before is not None:
            h.set_clipboard(before)
    pastes[pid] = (digest, time.monotonic())
    return True, (f"Pasted {len(text)} characters ({text.count(chr(10)) + 1} lines) into {w.title}: the clipboard held exactly them (sha256 "
                  f"{digest[:12]}), " + ("what was copied, and keeps it. " if copied else "then the owner's clipboard text went back. "
                  if before is not None else "and stay on it (it held no text before). ") + "Nothing was sent. Read the window to check it arrived.")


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
    list_ids, lock, frames, started, answered, pastes, n = set(), threading.Lock(), {}, [False], {}, {}, [0]
    meta = [None]  # the agent's latest per-request envelope (params._meta), put on Monday's own requests too

    def out(data):
        with lock:
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()

    def call(name, args, wait):
        """One driver call of Monday's own (its id never shown to Hermes), answered before the next: its result, or None."""
        n[0] += 1
        rid = f"monday-{n[0]}"
        answered[rid] = [threading.Event(), None]
        child.stdin.write(own_request(rid, name, args, meta[0]))
        child.stdin.flush()
        answered[rid][0].wait(wait)
        msg = answered.pop(rid)[1] or {}
        if "result" in msg:
            return msg["result"]
        return {"isError": True, "content": [{"type": "text", "text": (msg.get("error") or {}).get("message")  # (the driver's reason: a stale
                                              or f"the driver didn't answer in {wait:.0f} s"}]}               # token said so, 2026-11-30)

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
            point = cursor_point(p.get("name"), p.get("arguments"), frames)
            if point:  # Monday's cursor goes to the element first, each call answered before the next, as Monday's own hands do: sent at
                # once, the move came before the cursor was on, unseen
                for name, args in cursor_calls(point, started[0]):
                    call(name, args, CURSOR_WAIT_S)
                started[0] = True
                time.sleep(CURSOR_GLIDE_S)
            if p.get("name") == PASTE_TOOL["name"]:
                try:
                    ok, words = paste(p.get("arguments") or {}, hands(), lambda a: call("click", a, PASTE_CLICK_WAIT_S), pastes)
                except Exception as e:  # (the clipboard held by another app, a driver gone: said, nothing pasted)
                    ok, words = False, f"Nothing was pasted: {type(e).__name__}: {e}"
                out(result(msg.get("id"), words, error=not ok))
                continue
            child.stdin.write(line)
            child.stdin.flush()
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
        if b'"elements"' in line:
            try:
                frames_of(json.loads(line).get("result"), frames)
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
            {"name": "click"}, {"name": "kill_app"}, {"name": "clipboard_read"}]}}).encode(), ids))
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
        assert cursor_point("click", {"pid": 1, "element_token": "s00000002:32"}, fr) == (965.0, 570.5)
        assert cursor_point("set_value", {"snapshot_id": "s00000002", "element_index": 32}, fr) == (965.0, 570.5)
        assert cursor_point("click", {"pid": 1, "x": 5, "y": 5}, fr) is None and cursor_point("get_window_state", {"element_token": "s00000002:32"}, fr) is None
        assert [n for n, _ in cursor_calls((965.0, 570.5), False)] == ["start_session", "set_agent_cursor_enabled", "move_cursor"]
        assert cursor_calls((965.0, 570.5), True) == [("move_cursor", {"session": CURSOR, "x": 965, "y": 570, "scope": "window"})], \
            "the overlay only: scope desktop would move the owner's own mouse"
        # paste_text (Monday's own): exactly the text on the clipboard, Ctrl+V only into the app in front, the owner's clipboard put back
        import types
        board, keys, done, real_front = ["owner's text"], [], {}, front_window
        fake = types.SimpleNamespace(windows=lambda: [types.SimpleNamespace(hwnd=7, pid=31, title="Claude")], activate=lambda h: True,
                                     clipboard_text=lambda: board[0], set_clipboard=lambda t: board.__setitem__(0, t), press=keys.append,
                                     PASTE_SETTLE_S=0, shows_secret=lambda t: t.startswith("sk-"))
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
        h = hands()
        assert h.shows_secret("sk-" + "a" * 30) and not h.shows_secret(prompt) and h.PASTE_SETTLE_S > 0, "the real helpers load beside it"
        print("cua_proxy self-check: OK,", len(ALLOWED), "tools allowed, none of them on Monday's own window; its cursor shows where it acts;"
              " paste_text exact, checked, never into another app, never repeated blind, never sent")
    else:
        main()
