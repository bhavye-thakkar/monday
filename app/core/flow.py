"""Wispr Flow as the reader of what is said to Monday, through Flow's own front door (2026-11-21, docs/adr/0040).

The owner asked for "Wispr Flow in Monday" three times. Flow reads in its own cloud only, its API is closed to new partners and its
terms forbid taking it apart (docs/adr/0039), so Monday uses it the way its owner does: when it hears its name it presses Flow's
hands-free shortcut, Flow listens while the owner speaks, and when the sentence ends Monday presses the shortcut again and takes what
Flow writes into a box of Monday's own (core/qtwindow.py FlowBox). Nothing of Flow's is opened, read or called.
Measured 2026-11-21 on this PC: 0.30 s after another program presses Ctrl+Win+Space, Windows lists Flow's microphone session as
running; a second press within half a second cancels it (Flow's own help), and it was idle again.

What it can and can't do:
- It reads what is said AFTER the name is heard ("Monday" … "open WhatsApp"). A command said in one breath with the name is over
  before Monday knows it was named: Monday's own reader (core/hear.py) read it, Flow hears silence and writes nothing.
- Every use is a dictation in the owner's Flow plan (the free one: 2,000 words a week), a false wake included, and Flow plays its own
  sounds. What the room says after a false wake goes to Flow's cloud until the sentence ends or IDLE_S passes.
- When Flow writes nothing within WAIT_S (not running, signed out, out of allowance, no text field seen), Monday's own reading is
  used; after FAILS of those in a row Flow is left alone for REST_S.
- It is off unless the owner chooses "Wispr Flow" in Who reads your words (settings default_stt "flow").

The window gives `Reader` two things: `catch(wait_s)` (show and focus the box, press the shortcut, wait for Flow's words -> the words,
"" for none, None when the box couldn't take the keyboard: then nothing may be pressed, or Flow would write into the owner's own
window) and `on()` (the owner's choice). The ear's client (core/native.py Ear) calls begin / alive / finish.
Self-check: python -m core.flow
"""
import ctypes
import sys
import threading
import time

SHORTCUT = (0x11, 0x5B, 0x20)  # Ctrl + Win + Space: Flow's hands-free shortcut on Windows as it comes (Flow's help, "Use Flow hands-free")
ESC = (0x1B,)                  # Flow's cancel key while it listens
WAIT_S = 4.0                   # Flow's words are waited for this long after the second press (its cloud answers in about a second)
IDLE_S = 12.0                  # a dictation Monday started ends by itself this long after the last sound of speech (no sentence followed the name)
MAX_S = 45.0                   # ...and never runs longer than this
FAILS, REST_S = 3, 3600.0      # nothing from Flow this many times in a row: left alone this long (its allowance used up, signed out)
KEYUP = 0x0002


def running():
    """Is Wispr Flow running for this user? (Its process, by name: nothing of it is opened.)"""
    try:
        import psutil
        return any((p.info["name"] or "").lower().startswith("wispr flow") for p in psutil.process_iter(["name"]))
    except Exception:
        return False


def press(keys=SHORTCUT):
    """The keys pressed and let go, as the keyboard would (Windows' SendInput)."""
    if sys.platform != "win32":
        return 0
    from ctypes import wintypes

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                    ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]

    class INPUT(ctypes.Structure):
        class _U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]
    seq = [(k, 0) for k in keys] + [(k, KEYUP) for k in reversed(keys)]
    arr = (INPUT * len(seq))(*[INPUT(type=1, ki=KEYBDINPUT(k, 0, f, 0, None)) for k, f in seq])
    return ctypes.windll.user32.SendInput(len(seq), arr, ctypes.sizeof(INPUT))


def foreground():
    return ctypes.windll.user32.GetForegroundWindow() if sys.platform == "win32" else 0


def to_front(hwnd):
    """Make this window the one the keyboard goes to -> whether it is. Windows lets a program in the background do that only while it
    shares the foreground window's input, so this thread joins it for the moment (AttachThreadInput); call it on the window's own thread."""
    if sys.platform != "win32" or not hwnd:
        return False
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    fg = u.GetForegroundWindow()
    if fg == hwnd:
        return True
    me, other = k.GetCurrentThreadId(), u.GetWindowThreadProcessId(fg, None) if fg else 0
    joined = bool(other and other != me and u.AttachThreadInput(other, me, True))
    try:
        u.BringWindowToTop(hwnd)
        u.SetForegroundWindow(hwnd)
    finally:
        if joined:
            u.AttachThreadInput(other, me, False)
    if u.GetForegroundWindow() != hwnd:  # Windows still said no (its foreground lock): Alt pressed lifts it, as it does for a person (2026-11-26: 9 of
        _alt(True)                       # ~20 of the owner's Flow sentences that day were "Monday's box couldn't take the keyboard"). Alt goes down before
        try:                             # the switch and up after it, so its release lands in Monday's box, not on the owner's menu bar
            u.SetForegroundWindow(hwnd)
        finally:
            _alt(False)
    return u.GetForegroundWindow() == hwnd


def _alt(down):
    """The Alt key, down or up, as the keyboard would send it."""
    ctypes.windll.user32.keybd_event(0x12, 0, 0 if down else KEYUP, 0)


class Reader:
    """One dictation of Flow's at a time, started and ended by Monday. All of it is code over three calls it is given: press, running,
    catch; the self-check drives it with stand-ins and a clock of its own."""

    def __init__(self, catch, on, log=print, press=press, running=running, clock=time.monotonic, watch=True):
        self.catch, self.on, self.log, self.press, self.running, self.clock = catch, on, log, press, running, clock
        self.since = self.last = None  # when Monday started Flow listening (None: it isn't), and the last sound of speech since
        self.fails, self.rest_until, self.said_off = 0, 0.0, False
        self.lock, self.watch = threading.Lock(), watch

    def begin(self):
        """The ear heard Monday's name: Flow starts listening -> whether it was asked to."""
        with self.lock:
            if self.since is not None or not self.on() or self.clock() < self.rest_until:
                return False
            if not self.running():
                if not self.said_off:
                    self.said_off = True
                    self.log("flow: Wispr Flow isn't running, so Monday reads by itself")
                return False
            self.said_off = False
            self.press(SHORTCUT)
            self.since = self.last = self.clock()
        if self.watch:
            threading.Thread(target=self._watch, daemon=True).start()
        return True

    def alive(self):
        """The ear hears speech (a phrase begins, words come): the dictation isn't idle."""
        if self.since is not None:
            self.last = self.clock()

    def finish(self, text):
        """The sentence is over, with the ear's own words `text` -> the words to use: Flow's when it wrote any, else `text`."""
        with self.lock:
            if self.since is None:
                return text
            took, self.since = self.clock() - self.since, None
        words = self._end()
        if words is None:
            return text
        if words:
            self.fails = 0
            self.log(f"flow: Wispr Flow read the sentence ({len(words.split())} words, after {took:.1f} s of listening)")
            return words
        self.fails += 1
        if self.fails >= FAILS:
            self.fails, self.rest_until = 0, self.clock() + REST_S
            self.log(f"flow: Wispr Flow wrote nothing {FAILS} times in a row; Monday reads by itself for {REST_S / 60:.0f} min "
                     "(is Flow signed in, with dictation left this week?)")
        else:
            self.log(f"flow: Wispr Flow wrote nothing in {WAIT_S:g} s; Monday's own reading is used")
        return text

    def drop(self, why="no sentence followed"):
        """Flow's dictation is ended and what it wrote thrown away (nothing followed the name, or it ran too long)."""
        with self.lock:
            if self.since is None:
                return False
            self.since = None
        self._end()
        self.log(f"flow: Wispr Flow's dictation ended, its words not used ({why})")
        return True

    def _end(self):
        """Flow is asked for its words in Monday's box -> them ("" for none), or None: the box couldn't take the keyboard, so the
        dictation is cancelled with Flow's own cancel key instead (pressed blind, the shortcut would write into the owner's window)."""
        words = self.catch(WAIT_S)
        if words is None:
            self.press(ESC)
            self.log("flow: Monday's box couldn't take the keyboard, so Flow's dictation was cancelled; Monday's own reading is used")
            return None
        return " ".join(str(words).split())

    def tick(self):
        """Ends a dictation that went idle or too long (the watch thread's step; the self-check calls it with its own clock)."""
        if self.since is None:
            return False
        now = self.clock()
        if now - self.since > MAX_S:
            return self.drop(f"it ran {MAX_S:g} s")
        if now - (self.last or self.since) > IDLE_S:
            return self.drop("no sentence followed")
        return False

    def _watch(self):
        while self.since is not None:
            time.sleep(1.0)
            self.tick()


HARVEST_S = 30.0       # MOM: Flow's words are collected at the first pause this long after it began listening (each time: Monday's box in front 1-4 s)
HARVEST_MAX_S = 60.0   # ...and this long after at the latest, pause or not (a long silence: Flow never listens on and on)


class MomReader:
    """Wispr Flow reading a MOM's microphone (2026-11-26, docs/adr/0043; the owner: "for the mom and for all I wanna use the wisperflow only"). While a MOM
    records and Flow is the owner's choice for it (Core's minutes_reader, its status "reader"), Flow listens; at the first new line HARVEST_S after it began
    (a pause), or HARVEST_MAX_S after at the latest, its words are collected in Monday's box (`catch`, the window's FlowBox: the keyboard comes back after) and
    it listens again; the words go to Core with when they were said (`post`, POST /api/minutes/flow), and Core puts them in place of this PC's reading of the
    microphone there. Paused or stopped: collected once more, and Flow stops. The box couldn't take the keyboard: nothing was pressed, Flow listens on and
    is collected at the next pause (at a stop: cancelled with its own key, its words lost, this PC's reading stands). Flow not running: this PC reads, said once.
    `update` and `tick` come on the window's thread; a collection runs on its own, since `catch` waits for the window's thread."""

    def __init__(self, catch, post, chosen, log=print, press=press, running=running, clock=time.time, spawn=None):
        self.catch, self.post, self.chosen, self.log, self.press, self.running, self.clock = catch, post, chosen, log, press, running, clock
        self.spawn = spawn or (lambda f: threading.Thread(target=f, daemon=True).start())
        self.since, self.lines, self.busy, self.recording, self.said_off = None, 0, False, False, False

    def update(self, st):
        """A MINUTES state from Core: Flow starts with the recording, is collected at a pause, and once more when the MOM pauses or stops.
        Only a MOM that records the microphone: Flow hears nothing else, so a MOM of the computer's sound alone ("system") never starts it
        (2026-12-08: it did, its bar sat on the owner's screen for each MOM and every collection came back with 0 words)."""
        self.recording = st.get("state") == "recording" and self.chosen(st) and (st.get("record_from") or "both") != "system"
        lines = int(st.get("lines") or 0)
        new_line, self.lines = lines > self.lines, lines
        if self.busy:
            return
        if self.recording and self.since is None:
            self._begin()
        elif self.since is not None and (not self.recording or (new_line and self.clock() - self.since >= HARVEST_S)):
            self._collect()

    def tick(self):
        """The window's timer: a stretch HARVEST_MAX_S long is collected even without a pause."""
        if self.since is not None and not self.busy and self.clock() - self.since >= HARVEST_MAX_S:
            self._collect()

    def _begin(self):
        if not self.running():
            if not self.said_off:
                self.said_off = True
                self.log("flow: Wispr Flow isn't running, so this PC reads the MOM's words")
            return False
        self.said_off = False
        self.press(SHORTCUT)
        self.since = self.clock()
        self.post({"open": True})
        return True

    def _collect(self):
        self.busy = True
        self.spawn(self._harvest)

    def _harvest(self):
        try:
            frm, to = self.since, self.clock()
            words = self.catch(WAIT_S)
            if words is None:  # the box couldn't take the keyboard: nothing was pressed and Flow still listens
                if self.recording:
                    return self.log("flow: MOM: Monday's box couldn't take the keyboard; Flow listens on, collected at the next pause")
                self.press(ESC)
                self.since = None
                self.post({"open": False})
                return self.log("flow: MOM: Monday's box couldn't take the keyboard at the stop; Flow's last words were cancelled, this PC's reading stands")
            words = " ".join(str(words).split())
            self.since = None
            again = self.recording and self.running()
            if again:
                self.press(SHORTCUT)
                self.since = self.clock()
            self.post({"text": words, "wall_from": frm, "wall_to": to, "open": again})
            self.log(f"flow: MOM: Wispr Flow's words for {to - frm:.0f} s ({len(words.split())} words)" + ("" if again else "; Flow stopped"))
        finally:
            self.busy = False


if __name__ == "__main__":  # python -m core.flow: the rules, with stand-ins for Flow, the keyboard and the box (nothing is pressed)
    now, keys, said, box = [0.0], [], [], ["open WhatsApp"]
    r = Reader(catch=lambda wait_s: box[0], on=lambda: choice[0] == "flow", log=said.append, press=keys.append, running=lambda: up[0],
               clock=lambda: now[0], watch=False)
    choice, up = ["google"], [True]
    assert r.begin() is False and not keys and r.finish("open watch the phone") == "open watch the phone", "another reader chosen: Flow is never touched"
    choice[0], up[0] = "flow", False
    assert r.begin() is False and r.begin() is False and not keys and len(said) == 1 and "isn't running" in said[0], "Flow not running: said once, nothing pressed"
    up[0] = True
    assert r.begin() is True and keys == [SHORTCUT] and r.begin() is False and keys == [SHORTCUT], "the name: Flow starts, once (the next session carries on)"
    now[0] = 6.0
    assert r.finish("open watch the phone") == "open WhatsApp" and r.since is None and "read the sentence (2 words, after 6.0 s" in said[-1], said
    assert r.finish("again") == "again", "no dictation running: the ear's words as they are"
    # Flow wrote nothing: Monday's own reading, said; FAILS in a row and it is left alone for REST_S
    box[0] = "  "
    for i in range(FAILS):
        assert r.begin() is True and r.finish("open notepad") == "open notepad", i
    assert "times in a row" in said[-1] and r.begin() is False, ("left alone after FAILS", said[-1])
    now[0] += REST_S + 1
    box[0] = "what time is it"
    assert r.begin() is True and r.finish("x") == "what time is it" and r.fails == 0, "after the rest it is asked again"
    # the box can't take the keyboard: nothing is pressed into the owner's window; Flow's own cancel key, and Monday's reading
    box[0], n = None, len(keys)
    assert r.begin() is True and r.finish("open notepad") == "open notepad" and keys[n:] == [SHORTCUT, ESC] and "cancelled" in said[-1], keys[n:]
    # no sentence follows the name: ended after IDLE_S from the last sound, its words thrown away; speech keeps it going; never past MAX_S
    box[0] = "the room talking"
    assert r.begin() is True and r.tick() is False
    now[0] += IDLE_S - 1
    r.alive()
    now[0] += IDLE_S - 1
    assert r.tick() is False and r.since is not None, "speech a moment ago: not idle"
    now[0] += 2
    assert r.tick() is True and r.since is None and "not used (no sentence followed)" in said[-1], said[-1]
    assert r.begin() is True
    for _ in range(8):
        now[0] += IDLE_S - 2
        r.alive()
        if r.tick():
            break
    assert r.since is None and f"it ran {MAX_S:g} s" in said[-1], ("a dictation never runs past MAX_S", said[-1])
    assert press(()) == 0 and to_front(0) is False and isinstance(running(), bool), "the Windows calls take nothing to do without harm"
    # a MOM read by Flow (2026-11-26): it starts with the recording, is collected at a pause HARVEST_S on (and listens again), at HARVEST_MAX_S without one,
    # and once more at the stop; the box not taking the keyboard costs nothing mid-meeting; Flow not running or another reader chosen: never pressed
    t, mk, mposts, mlog, box2 = [100.0], [], [], [], ["Budget से शुरू करते हैं"]
    mr = MomReader(catch=lambda wait_s: box2[0], post=mposts.append, chosen=lambda st: st.get("reader", "flow") == "flow", log=mlog.append, press=mk.append,
                   running=lambda: up[0], clock=lambda: t[0], spawn=lambda f: f())
    up[0] = False
    mr.update({"state": "recording", "lines": 0})
    assert not mk and "isn't running" in mlog[-1], "Flow not running: this PC reads, nothing pressed"
    up[0] = True
    mr.update({"state": "recording", "lines": 0, "reader": "pc"})
    assert not mk, "this PC chosen: Flow never touched"
    mr.update({"state": "recording", "lines": 0, "record_from": "system"})
    assert not mk and mr.since is None, "a MOM of the computer's sound alone: Flow can't hear it, never pressed (no bar on the screen)"
    mr.update({"state": "recording", "lines": 0, "record_from": "mic"})
    assert mk == [SHORTCUT] and mposts == [{"open": True}] and mr.since == 100.0, (mk, mposts)
    t[0] = 110.0
    mr.update({"state": "recording", "lines": 1})
    assert len(mk) == 1, "a pause only HARVEST_S on: still listening"
    t[0] = 131.0
    mr.update({"state": "recording", "lines": 2})
    assert mk == [SHORTCUT, SHORTCUT] and mposts[-1] == {"text": "Budget से शुरू करते हैं", "wall_from": 100.0, "wall_to": 131.0, "open": True} and mr.since == 131.0, mposts[-1]
    box2[0], t[0] = None, 165.0
    mr.update({"state": "recording", "lines": 3})
    assert mr.since == 131.0 and len(mk) == 2 and "listens on" in mlog[-1], "the box couldn't take the keyboard mid-meeting: Flow listens on, nothing pressed"
    box2[0], t[0] = "and then the OTP fix", 192.0
    mr.tick()
    assert mposts[-1]["wall_from"] == 131.0 and mposts[-1]["text"] == "and then the OTP fix" and mr.since == 192.0, ("collected at HARVEST_MAX_S without a pause", mposts[-1])
    box2[0], t[0] = "thank you everyone", 200.0
    mr.update({"state": "processing", "lines": 3})
    assert mposts[-1] == {"text": "thank you everyone", "wall_from": 192.0, "wall_to": 200.0, "open": False} and mr.since is None and mk[-1] == SHORTCUT, mposts[-1]
    mr.update({"state": "idle", "lines": 3})
    assert mposts[-1]["open"] is False and len(mposts) == 4, "stopped: nothing more"
    mr.update({"state": "recording", "lines": 0})
    box2[0] = None
    mr.update({"state": "idle", "lines": 0})
    assert mk[-1] == ESC and mposts[-1] == {"open": False} and mr.since is None, "at a stop the box can't be used: Flow cancelled with its own key, never pasted elsewhere"
    print("flow self-check: OK (Flow asked only when chosen and running; its words used, else Monday's own; left alone after "
          f"{FAILS} empty answers; cancelled, not pasted elsewhere, when the box can't take the keyboard; ended when idle or after {MAX_S:g} s)")
