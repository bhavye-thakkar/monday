"""Core's side of Monday's own ear (core/hear.py, the voice environment's Python): one session per sentence, its events streamed to the
window that asked (core/native.py Ear), who reads the words (`reader_for`), and what the ear has really got to, kept as evidence.

- Monday's window opens a session per sentence and sends the final words as the command; the ear's engine starts on the first one.
- One session at a time: a new start ends the one before (one ear, as Core's one-listener rule keeps across windows).
- What is heard goes only to the window's own event stream (an unguessable session id); nothing is logged or stored here.
- What the ear has got to is evidence, never assumed from an open session (2026-10-15: Core said "listening" while no spoken message
  had reached it for two days): per session, whether the microphone was seen capturing, and how many times speech was detected and
  partial and final words came back. Counts and times only, never a word. `stage` names the furthest step proven.
- Windows' own online dictation (WinRT, settings default_stt "windows") was the first ear here. It went two days hearing nothing in
  October and gave "final 0" sessions again on 2026-11-03; the owner moved off it both times, and it was removed 2026-11-20.
"""
import asyncio
import base64
import collections
import json
import os
import sys
import time

from . import BUNDLED, PLACE, parts, voice as voices

if sys.platform == "win32":
    import winreg
else:  # macOS / Linux (2026-10-19): no registry there; Core still imports this module, and microphone() says "unknown"
    winreg = None

QUEUE_MAX = 500
MIC_KEY = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"  # Value = Allow / Deny: HKLM the
#                              device-wide switch (needs an administrator), HKCU apps, HKCU\NonPackaged desktop apps (Monday is one)
HISTORY = 8                 # closed sessions' evidence kept (in memory) for "what has the ear heard lately"
STAGES = {  # stage -> what it proves, in the owner's words (the furthest one reached wins; see stage())
    "unavailable": "speech recognition isn't available to Monday",
    "blocked": "Windows is refusing the microphone",
    "closed": "not listening right now",
    "open": "a session is open, but the microphone hasn't been seen capturing yet",
    "capturing": "the microphone is capturing; no speech detected yet",
    "speech": "speech was detected, but no words came back yet",
    "partial": "words are coming through (partial transcription)",
    "final": "full sentences are coming through (final transcription)",
}
def microphone():
    """Windows' microphone privacy switches, read (never written): "allowed", or which one is off: "off for this device" (the device-wide
    switch, HKLM), "off for apps" (HKCU), "off for desktop apps" (HKCU\\NonPackaged); "unknown" when none can be read."""
    def value(root, sub=""):
        try:
            with winreg.OpenKey(root, MIC_KEY + sub) as k:
                return str(winreg.QueryValueEx(k, "Value")[0]).lower()
        except OSError:
            return None
    if winreg is None:
        return "unknown"
    device, apps, desktop = value(winreg.HKEY_LOCAL_MACHINE), value(winreg.HKEY_CURRENT_USER), value(winreg.HKEY_CURRENT_USER, r"\NonPackaged")
    if device == "deny":
        return "off for this device"
    if apps == "deny":
        return "off for apps"
    if desktop == "deny":
        return "off for desktop apps"
    return "allowed" if (apps or desktop or device) else "unknown"


def stage(st):
    """The furthest step the ear has proven, from GET /api/stt's evidence: the microphone's switches, then the open session's own counts."""
    if not st["available"]:
        return "unavailable"
    if str(st["microphone"]).startswith(("off", "muted")):
        return "blocked"
    s = st.get("session")
    if not s:
        return "closed"
    for k in ("final", "partial", "speech"):
        if s[k]:
            return k
    return "capturing" if s["captured"] or st.get("capturing") else "open"


def recent_words(recent):
    """Closed sessions' evidence in a sentence, the newest first: what an owner needs to tell "it hears nothing" from "it never ran"."""
    if not recent:
        return "No session has run since Monday Core started."
    n = len(recent)
    got = {k: sum(1 for r in recent if r[k]) for k in ("captured", "speech", "partial", "final")}
    last = recent[-1]
    ago = max(0, round(time.time() - last["closed_at"]))
    return (f"Last {n} session{'s' if n > 1 else ''}: the microphone seen capturing in {got['captured']}, speech detected in {got['speech']}, "
            f"partial words in {got['partial']}, final words in {got['final']}. The last closed {ago} s ago ({last['why'] or 'ended'}).")


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_ENV = os.path.join(PLACE, "voice", "env", "python.exe")  # = core/speech.py's: the voice environment
VOICE_PYTHON = os.environ.get("MONDAY_VOICE_PYTHON") or (sys.executable if BUNDLED and not os.path.exists(_ENV) else _ENV)  # an installed Monday's ear runs on Monday's own Python, with the packages of parts\ (docs/adr/0063)
ENGINE_LOAD_S = 60           # the engine's start (Python, CTranslate2, the model): 3-26 s once Windows has the files in memory; a load that hangs is a failure said so
ENGINE_COLD_S = 180          # ...the first start in a Core's life: 49 s measured from a cold disk, past 60 s beside the boot's other starts ("the engine didn't start: it
#                              didn't say it was ready within 60 s" at 3 of 13 starts, 11-10..11-29; the kill threw the load away and the retry 50-68 s later worked)
ENGINE_RETRY_S = 30          # after the engine failed to load (2026-10-15: no memory for the model), a start this soon gets that answer
VOCAB_WAIT_S = 0.3           # the names to expect are asked for each sentence; the app list can still be loading after a start: never a late ear
VOCAB_MAX = 800              # characters of names the ear is told to expect: Whisper keeps ~220 tokens of hints, from the front


def names(*groups, limit=VOCAB_MAX):
    """The ear's names to expect (Whisper's hotwords), the most important group first: each name once (case aside), until `limit`
    characters."""
    out, seen, n = [], set(), 0
    for w in (str(x).strip() for g in groups for x in g if x and str(x).strip()):
        if w.lower() in seen:
            continue
        if n + len(w) + 2 > limit:
            break
        seen.add(w.lower())
        out.append(w)
        n += len(w) + 2
    return ", ".join(out)


# Monday's engines (this ear, MOM's, its voice) start with no window and at below-normal priority (2026-12-17, the owner: "the videos
# and photos are taking too much time to load"): the ear runs Whisper on 4 cores for every phrase the room says, and the owner's own
# apps (a browser playing a video, Photos) now get the processor first. It only waits when the processor is busy.
ENGINE_FLAGS = 0x08000000 | 0x00004000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS
# The ear itself loads at normal priority and steps back when it is ready (hear.step_back): beside a phone build and the virus scanner it got 0.5 s of
# processor in 6 s while it loaded, and two starts of 180 s ran out; at normal it was ready within 6 s (2026-12-25)
START_FLAGS = 0x08000000 | 0x00000020 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW | NORMAL_PRIORITY_CLASS


class Local:
    """Monday's own ear (core/hear.py): the microphone and Silero VAD on this PC; the words read by Google's free recognizer (reader
    "google", the default since 2026-10-15) or by Whisper on this PC ("whisper": nothing leaves it); WhisperLiveKit and Groq's Whisper large went
    2026-11-26 (the owner's word; Wispr Flow reads, core/flow.py). The engine runs in the voice
    environment's Python, started here on the first session and spoken to over its pipes. Its face (start, stop, queue,
    drop, status, summary), so core/app.py and the window are unchanged; its status is evidence (the model that loaded, what each
    session proved), never "listening" alone."""
    id = "local"
    LABELS = {"google": "Google's free recognizer", "whisper": "Whisper on this PC"}
    CLOUD = {"google": "Google's recognizer"}  # the reader a phrase leaves this PC for (hear.CLOUD)

    def __init__(self, python=None, log=None, patience=lambda: "normal", argv=("-m", "core.hear"), vocab=None, reader=lambda: "whisper",
                 lang=lambda: "en-US", wake=lambda: None):
        from .desktop import named_python  # (Windows: the ear runs as Monday.exe beside the voice environment's python.exe, 2026-10-21)
        self.python, self.argv = python or named_python(VOICE_PYTHON), argv
        self.absent = lambda: None if python else parts.missing("ear")  # what the ear still needs on this PC, in words (nothing for a stand-in engine)
        self.log = log or (lambda text: None)
        self.opened, self.unmeant = "", 0  # the last "session open" line written; sessions since the last line with nothing in them for Monday
        self.word_reader, self.lang = reader, lang  # who reads each sentence's words (asked per sentence: a change needs no restart), and in what language
        self.wake = wake                  # the name of "okay Monday" when the open mic waits for it (voice setting `wake`), else None
        self.woke = collections.OrderedDict()  # sid -> True: the ear heard the wake phrase in that sentence (Monday.for_me trusts it)
        self.patience = patience          # the owner's listening patience (core/voice.py PATIENCE): how long a pause ends a sentence
        self.vocab, self.vocab_last = vocab, ""  # the names to expect (Monday.ear_vocab, a coroutine), and the last ones known
        self.clips, self.clip_n = {}, 0   # recordings being read (read_clip): id -> the future its words come to
        self.fix_text = None  # the owner's word list, applied to the words read (Monday sets it: voice.fix_words, 2026-12-12)
        self.committed = {}                      # sid -> what the ear read carefully of that sentence (careful()); never in status()
        self.proc = self.reader = self.starting = None
        self.model, self.failed = None, None   # the model that loaded; (monotonic time, words) of the last failed start
        self.ready_once = False           # an engine of this Core's was ready once: its files are in Windows' memory, a start is quick (ENGINE_COLD_S before)
        self.mic_lost = None              # (epoch time, words) of a lasting microphone refusal the ear is retrying by itself (2026-10-27)
        self.muted = False                # Core's: the microphone is muted in Windows (Monday._mic_look)
        self.on_microphone = lambda: None  # Core's hook (Monday): the ear got the microphone back, the window may listen again
        self.on_barge = lambda: None       # Core's hook (Monday): speech over Monday's own voice: it stops at once
        self.voiceprint = lambda: None     # Core's: the owner's voice when the ear is to wake only for it
        self.is_locked = lambda: False     # Core's: the PC is locked, and the ear lets in only the owner's voice (docs/adr/0045)
        self.on_ahead = lambda sid, text: None  # Core's hook (Monday.ahead): a part of a sentence still being said is whole ("open Notepad and")
        self.on_pause = lambda sid, text: None  # Core's hook: the owner paused, and the words so far are read for good
        self.on_learn = lambda t, ev: None  # Core's hook: how far "learn my voice" is, and the voice it came to (hear.Engine._learn)
        self.on_locked_out = lambda: None  # Core's hook: a voice that isn't the owner's asked while the PC is locked
        self.mine_sids = collections.OrderedDict()  # sid -> True: the ear compared this sentence's voice and it is the owner's
        self.sid, self.cur, self.queues, self.gone = None, None, {}, set()
        self.recent = collections.deque(maxlen=HISTORY)

    # the engine
    async def _engine(self):
        """The engine running with its model -> None, or why not, in words."""
        if self.proc and self.proc.returncode is None and self.model:
            return None
        if self.failed and time.monotonic() - self.failed[0] < ENGINE_RETRY_S:
            return self.failed[1]
        if self.starting is None or self.starting.done():
            self.starting = asyncio.ensure_future(self._spawn())
        return await asyncio.shield(self.starting)

    async def _spawn(self):
        why = self.absent() or (None if os.path.exists(self.python) else f"The ear's Python isn't installed ({self.python}): its environment holds faster-whisper.")
        if why:
            self.failed = (time.monotonic(), why)
            return why
        env = {**os.environ, "OPENBLAS_NUM_THREADS": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1", "HF_HUB_OFFLINE": "1"}
        t = time.monotonic()
        budget = ENGINE_LOAD_S if self.ready_once else ENGINE_COLD_S
        self.proc = await asyncio.create_subprocess_exec(self.python, *self.argv, cwd=ROOT, env=env, stdin=asyncio.subprocess.PIPE,
                                                         stdout=asyncio.subprocess.PIPE,
                                                         creationflags=START_FLAGS)
        try:
            line = await asyncio.wait_for(self.proc.stdout.readline(), budget)
            ev = json.loads(line) if line else {"message": f"it exited (code {await self.proc.wait()})"}
        except (asyncio.TimeoutError, ValueError) as e:
            ev = {"message": f"it didn't say it was ready within {budget} s" if isinstance(e, asyncio.TimeoutError) else "it said something unreadable"}
        if ev.get("type") != "ready":
            why = ev.get("message") or "The ear's engine didn't start."
            self.failed = (time.monotonic(), why)
            self.log(f"ear: the engine didn't start: {why}")
            if self.proc.returncode is None:
                self.proc.kill()
            return why
        self.model, self.failed, self.ready_once = ev.get("model"), None, True
        self.log(f"ear: the engine is ready: Whisper {self.model} on the CPU, loaded in {ev.get('load_s')} s ({time.monotonic() - t:.1f} s with Python)")
        self.reader = asyncio.ensure_future(self._read(self.proc))
        return None

    async def _read(self, proc):
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            self._on(ev)
        code = await proc.wait()
        self.model = None
        self.log(f"ear: the engine exited (code {code})")
        for fut in list(self.clips.values()):  # (whoever waits for a recording's words hears of it now, not at their time limit)
            if not fut.done():
                fut.set_result({"error": "The ear's engine stopped. Try again."})
        if self.sid:  # a session it was hearing: said, never left open
            sid = self.sid
            self._push(sid, {"type": "error", "code": "network", "message": "The ear's engine stopped; it starts again with the next sentence."})
            self._close("the engine stopped")
            self._push(sid, {"type": "end"})

    async def release(self):
        """The engine leaves memory while a MOM records (Monday.meeting_room); the next session starts it again."""
        if self.sid:
            await self.stop(self.sid, "a MOM records")
        proc = self.proc
        if proc is not None and proc.returncode is None:
            self._send({"op": "quit"})
            try:
                await asyncio.wait_for(proc.wait(), 5)
            except asyncio.TimeoutError:
                proc.kill()

    def _send(self, cmd):
        try:
            self.proc.stdin.write((json.dumps(cmd) + "\n").encode())
        except (AttributeError, OSError, RuntimeError):  # gone between the check and the write: its reader says so
            pass

    def speaking(self, on):
        """Monday's own voice started or stopped (the window, POST /api/voice): the ear hears speech over it as the owner interrupting (core/hear.py)."""
        if self.proc is not None and self.proc.returncode is None:
            self._send({"op": "speaking", "on": bool(on)})

    def learn(self, on):
        """"Learn my voice": from now on the ear listens to what is said only for its voice (hear.Engine._learn). -> False: no ear is running."""
        alive = self.proc is not None and self.proc.returncode is None
        if alive:
            self._send({"op": "learn", "on": bool(on)})
        return alive

    def awake(self, seconds):
        """Core heard the owner's name another way (two claps, a snap; Monday.gesture_awake, 2026-10-21): the ear lets the open sentence,
        or the next one within `seconds`, through its own wake gate (hear.Engine.awake). Nothing to tell when the engine isn't running."""
        if self.proc is not None and self.proc.returncode is None:
            self._send({"op": "awake", "seconds": float(seconds)})

    def _line(self, text):
        """The engine's line for core.log. The room talks all day, and each sentence of it opened and closed a session: two lines, 78% of the
        log, which rolled real errors out of it within days (2026-12-23). An opening is written when it differs from the last one written;
        the sessions with nothing for Monday are counted, and the count is said before the next line that matters."""
        if text.startswith("ear: session open"):
            if text == self.opened:
                return
            self.opened = text
        elif text.startswith("ear: session over") and any(f"({why}" in text for why in ("nothing for me", "no speech", "no words")):
            self.unmeant += 1
            return
        if self.unmeant:
            self.log(f"ear: {self.unmeant} session{'s' if self.unmeant > 1 else ''} with nothing for me")
            self.unmeant = 0
        self.log(text)

    def _on(self, ev):
        t, sid = ev.pop("type", None), ev.pop("sid", None)
        if t == "log":
            self._line(ev.get("text", ""))
            return
        if t == "barge":
            self.log("ear: speech over Monday's voice: it stops")  # (a line in core.log: how a barge-in is checked after the fact, 2026-11-10)
            self.on_barge()
            if sid is None:
                return
        if t == "read":  # a finished recording's words (read_clip)
            fut = self.clips.get(ev.get("rid"))
            if fut is not None and not fut.done():
                fut.set_result(ev)
            return
        if t == "microphone":  # the ear tried the microphone again by itself after a lasting refusal (hear.MIC_RETRY_S) and it is back
            self.mic_lost = None
            self.log("ear: the microphone is back")
            self.on_microphone()
            return
        if t in ("learning", "voiceprint"):
            self.on_learn(t, ev)
            return
        if sid is None:
            return
        if t == "error" and ev.get("code") == "audio-capture":  # no microphone, muted or blocked: the ear keeps trying (2026-10-27)
            self.mic_lost = (time.time(), ev.get("message"))
        if sid == self.sid and self.cur:
            if t == "start":
                self.cur["captured"] = True
            elif t in ("speech", "partial", "final"):
                self.cur[t] += 1
                self.cur["last_at"] = time.time()
            if t == "partial" and ev.get("committed"):
                self.committed[sid] = ev.get("text") or ""
        if t == "wake":  # the ear heard "okay Monday" in this sentence, on this PC ("name": the bare name alone let it in: Jev is asked)
            self.woke[sid] = "name" if ev.get("named") else True
            while len(self.woke) > QUEUE_MAX:
                self.woke.popitem(last=False)
        if t == "voice":  # the ear compared this sentence's voice with the owner's: theirs (Core lets in only that while the PC is locked)
            self.mine_sids[sid] = bool(ev.get("mine"))
            if ev.get("near"):  # ...or it can't be told: what it says decides, as after the bare name (hear.VOICE_NEAR)
                self.woke[sid] = "name"
            while len(self.mine_sids) > QUEUE_MAX:
                self.mine_sids.popitem(last=False)
            return
        if t == "ahead":  # read carefully, in the owner's voice (core/hear.py _ahead)
            if sid == self.sid and isinstance(ev.get("text"), str):
                self.committed[sid] = self.fix_text(ev["text"]) if self.fix_text else ev["text"]
                self.on_ahead(sid, self.committed[sid])
            return
        if t == "locked_out":  # the PC is locked and a voice that isn't the owner's said the name: the window says to unlock first
            self.log("ear: the PC is locked and the voice isn't yours: not let in")
            self.on_locked_out()
        if t == "speech" and ev.get("before_wake"):  # counted as evidence, never shown: before the phrase, nothing was heard for Monday
            return
        if t in ("partial", "final") and isinstance(ev.get("text"), str) and self.fix_text:  # the owner's word list (2026-12-12, voice.fix_words)
            ev["text"] = self.fix_text(ev["text"])
        self._push(sid, {"type": t, **ev})
        if t == "partial" and ev.get("committed") and sid == self.sid:
            self.on_pause(sid, ev.get("text") or "")
        if t == "end" and sid == self.sid:
            self._close(None)

    def careful(self, sid):
        """What the ear has read carefully of this sentence so far (its committed phrases, beam 5): early execution acts only on
        that (2026-10-15: an action started on a quick guess, "Open Node.js" for "open Notepad"). "" before the first pause."""
        return self.committed.get(sid, "")

    # the sessions (the window's sentences)
    def queue(self, sid):
        q = self.queues.get(sid)
        if q is None:
            q = self.queues[sid] = asyncio.Queue(QUEUE_MAX)
        return q

    def _push(self, sid, ev):
        q = self.queues.get(sid)
        if q is not None and not q.full():
            q.put_nowait(ev)

    def _close(self, why):
        self.committed.pop(self.sid, None)
        self.sid, c, self.cur = None, self.cur, None
        if c:
            c.update(closed_at=time.time(), why=why)
            self.recent.append(c)

    async def start(self, sid, hold=False):
        """hold: push-to-talk; the sentence lasts while the owner holds the key (patience "hold"), and finish() at its release ends it."""
        self.queue(sid)
        self.gone.discard(sid)
        if self.sid and self.sid != sid:
            await self.stop(self.sid, "another session starts (one ear)")
        why = await self._engine()
        if why:
            self._push(sid, {"type": "error", "code": "unavailable", "message": f"The ear can't start: {why}"})
            self._push(sid, {"type": "end"})
            return False
        vocab = await self._vocab_now()
        if sid in self.gone:  # the page left while the engine started
            return False
        self.sid = sid
        self.cur = {"opened_at": time.time(), "captured": False, "speech": 0, "partial": 0, "final": 0, "last_at": None, "empty": 0}
        self._send({"op": "start", "sid": sid, "patience": "hold" if hold else self.patience(), "vocab": vocab, "reader": self.word_reader(),
                    "lang": self.lang(), "wake": None if hold else self.wake(), "voiceprint": self.voiceprint() if not hold or self.is_locked() else None,
                    "locked": bool(self.is_locked()),  # (locked: whatever let a sentence in, its voice is told first, push-to-talk's too)
                    "names": list(voices.WAKE_ALIASES)})  # the owner's other names for Monday, as Core holds them now (core/voice.py set_names)
        return True

    def lock(self, on):
        """The PC locked or unlocked (Monday._lock_watch): the ear's open sentence and the next ones let in only the owner's voice while it is locked."""
        if self.proc is not None and self.proc.returncode is None:
            self._send({"op": "locked", "on": bool(on), "voiceprint": self.voiceprint() if on else None})

    def mine(self, sid):
        """Did the ear compare this sentence's voice with the owner's, and was it theirs?"""
        return bool(sid and self.mine_sids.get(sid))

    def heard_wake(self, sid):
        """Did the ear hear the wake phrase in this sentence (the open mic, on this PC)?"""
        return bool(sid and self.woke.get(sid))

    def named_wake(self, sid):
        """...and was it only Monday's bare name, not "okay Monday" (2026-10-22)? Core then asks Jev whether the sentence is said to it."""
        return bool(sid and self.woke.get(sid) == "name")

    @property
    def label(self):
        return self.LABELS.get(self.word_reader(), self.LABELS["whisper"])

    async def _vocab_now(self):
        """The names this sentence should expect (Whisper's hotwords), waited for at most VOCAB_WAIT_S; else the last ones known."""
        if self.vocab:
            try:
                self.vocab_last = await asyncio.wait_for(self.vocab(), VOCAB_WAIT_S) or self.vocab_last
            except asyncio.TimeoutError:  # still loading (the app list, 1-5 s after a start): never a late ear
                pass
            except Exception as e:  # said in core.log, once per kind (2026-10-15: a NameError here was silent, and no names reached the ear)
                why = f"{type(e).__name__}: {e}"
                if why != getattr(self, "vocab_error", None):
                    self.vocab_error = why
                    self.log(f"ear: the names to expect couldn't be made ({why[:200]}); the ear hears without them")
        return self.vocab_last

    async def finish(self, sid):
        """End the sentence now, with its words (the window: a one-step exact command that held still, core/native.py Ear._early)."""
        if sid and sid == self.sid:
            self._send({"op": "finish", "sid": sid})
            return True
        return False

    async def stop(self, sid=None, why=""):
        if sid and sid != self.sid:
            self.gone.add(sid)
            self._push(sid, {"type": "end"})
            return False
        was = self.sid
        if was:
            self._send({"op": "cancel", "sid": was, "why": why})
            if why:
                self.log(f"ear: the open session is closed: {why}")
            self._close(why or "stopped")
            self._push(was, {"type": "end"})
        return bool(was)

    def drop(self, sid):
        self.queues.pop(sid, None)
        self.gone.add(sid)
        while len(self.gone) > QUEUE_MAX:
            self.gone.pop()

    async def read_clip(self, data):
        """A finished recording's words (2026-12-23, the phone's Talk through core/pocket.py; docs/adr/0058), read beside the microphone's sentences by the same
        engine and the same reader -> {"text" ("" when no words were heard), "reader", "note", "seconds"}. RuntimeError with why when the ear can't
        start or can't read it. Nothing is stored or logged; the time limit is the caller's."""
        why = await self._engine()
        if why:
            raise RuntimeError(f"The ear can't start: {why}")
        self.clip_n += 1
        rid = f"c{self.clip_n}"
        fut = self.clips[rid] = asyncio.get_running_loop().create_future()
        try:
            self._send({"op": "read", "rid": rid, "data": base64.b64encode(data).decode(), "vocab": await self._vocab_now(),
                        "reader": self.word_reader(), "lang": self.lang()})
            r = await fut
        finally:
            self.clips.pop(rid, None)
        if r.get("error"):
            raise RuntimeError(r["error"])
        text = r.get("text") or ""
        return {"text": self.fix_text(text) if self.fix_text and text else text, "reader": r.get("reader"), "note": r.get("note"), "seconds": r.get("seconds")}

    async def warm(self):
        """The engine started now, not at the next session (after a MOM let go of its memory: Monday.meeting_room) -> None, or why not."""
        return await self._engine()

    def status(self):
        why = self.absent() or (None if os.path.exists(self.python) else f"The ear's Python isn't installed ({self.python}).")
        ok = why is None
        # a failed start counts only ENGINE_RETRY_S: after that it may be tried again, and saying "unavailable" for good kept the window from ever asking (2026-11-10:
        # the ear stayed down after one start found no memory, until Core restarted)
        failed = self.failed if self.failed and not self.model and time.monotonic() - self.failed[0] < ENGINE_RETRY_S else None
        if failed:
            why = failed[1]
        reads, name = self.word_reader(), self.wake()
        phrases = voices.wake_phrases(name) if name else None
        privacy = f"each phrase goes to {self.CLOUD[reads]}" if reads in self.CLOUD else "not needed (heard on this PC)"
        if name and reads in self.CLOUD:
            privacy = f"what starts with {phrases}, and each phrase after it, goes to {self.CLOUD[reads]} (before it, nothing leaves this PC)"
        mic = microphone()
        st = {"available": ok and not failed, "detail": why, "listening": self.sid is not None,
              "privacy": privacy, "reader": self.word_reader(), "reads": reads, "wake": phrases,
              "microphone": "muted in Windows" if self.muted and not mic.startswith("off") else mic, "microphone_lost": self.mic_lost[1] if self.mic_lost else None,
              "capturing": bool(self.cur and self.cur["captured"]),
              "session": dict(self.cur, open_s=round(time.time() - self.cur["opened_at"], 1)) if self.cur else None,
              "recent": list(self.recent), "engine": {"model": self.model,
                                                      "running": bool(self.proc and self.proc.returncode is None),
                                                      "names_expected": len(self.vocab_last.split(", ")) if self.vocab_last else 0}}
        st["stage"] = stage(st)
        return st

    def summary(self):
        st = self.status()
        k = st["stage"]
        words = STAGES[k] + "."
        if k in ("unavailable", "blocked"):
            refused = "" if st["microphone"].startswith("muted") else f"{STAGES[k]}: "
            return k, st["detail"] or f"{refused}the microphone is {st['microphone']}."  # (alone: behind who reads the words, the start-up notice cut it off)
        elif k != "final":
            words += " " + recent_words(st["recent"])
        live = f" (live words: Whisper {self.model}" + (f"; only after {voices.wake_phrases(self.wake())})" if self.wake() else ")")
        return k, f"{self.label}{live if self.model else ''}: {words}"


def reader_for(choice):
    """settings default_stt -> who reads the words after "okay Monday": Google's free recognizer (unset, "google", or the old "browser":
    Chrome's was Google's), in the owner's English; it read them better than Parakeet live (2026-10-20: Parakeet wrote "a rigid singer"
    for Arijit Singh), and this PC reads a phrase Google doesn't answer. "local" is this PC alone. (The old "auto" was Parakeet first,
    then Google: Google now, like any other value; so are "wlk" and "groq", WhisperLiveKit and Whisper large on Groq, gone 2026-11-26.)
    "flow" (2026-11-21): Wispr Flow reads what follows the name in the window (core/flow.py); the ear here reads beside it, by Google,
    for a command said in one breath with the name and for whatever Flow doesn't write."""
    return {"local": "whisper"}.get(choice, "google")


if __name__ == "__main__":  # python -m core.stt: the session bookkeeping, against a stand-in engine (no model, no microphone)
    async def check():
        base = {"available": True, "privacy": "not needed (heard on this PC)", "microphone": "allowed", "capturing": None}
        none = {"captured": False, "speech": 0, "partial": 0, "final": 0}
        assert stage({**base, "session": None}) == "closed"
        assert stage({**base, "session": none}) == "open", "an open session alone proves nothing"
        assert stage({**base, "capturing": True, "session": none}) == "capturing"
        assert stage({**base, "session": {**none, "captured": True, "speech": 2}}) == "speech"
        assert stage({**base, "microphone": "off for desktop apps", "session": None}) == "blocked"
        assert stage({**base, "microphone": "muted in Windows", "capturing": True, "session": {**none, "captured": True}}) == "blocked", "an open microphone that is muted hears nothing"
        assert stage({**base, "available": False, "session": None}) == "unavailable"
        assert microphone() in ("allowed", "unknown", "off for this device", "off for apps", "off for desktop apps")
        recent = [{**none, "captured": True, "speech": 1, "partial": 1, "final": 1, "closed_at": time.time() - 3, "why": "ended"}]
        assert "final words in 1" in recent_words(recent) and recent_words([]).startswith("No session"), recent_words(recent)

        # Local: Core's side of core/hear.py, against a stand-in engine that speaks the same pipe protocol (no model, no microphone)
        engine = ("import json, sys, time\n"
                  "say = lambda **e: print(json.dumps(e), flush=True)\n"
                  "say(type='ready', model='stand-in', load_s=0)\n"
                  "for line in sys.stdin:\n"
                  "    c = json.loads(line)\n"
                  "    if c['op'] == 'start' and c['sid'].startswith('hold'):\n"
                  "        say(type='start', sid=c['sid']); say(type='speech', sid=c['sid'])\n"
                  "    elif c['op'] == 'start' and c['sid'].startswith('wake'):\n"
                  "        say(type='log', text='ear: wake ' + str(c.get('wake')))\n"
                  "        for t, x in (('start', {}), ('speech', {'before_wake': True}), ('wake', {}), ('final', {'text': 'Open Notepad.', 'woke': True}), ('end', {})):\n"
                  "            say(type=t, sid=c['sid'], **x)\n"
                  "    elif c['op'] == 'start' and c['sid'].startswith('lost'):\n"
                  "        say(type='error', sid=c['sid'], code='audio-capture', message='no microphone'); say(type='end', sid=c['sid'])\n"
                  "        time.sleep(0.3); say(type='microphone', ok=True)\n"
                  "    elif c['op'] == 'start' and c['sid'].startswith('lock'):\n"
                  "        say(type='log', text='ear: locked ' + str(c.get('locked')) + ' voiceprint ' + str(c.get('voiceprint')))\n"
                  "        say(type='start', sid=c['sid']); say(type='voice', sid=c['sid'], mine=c['sid'] == 'lockmine')\n"
                  "        if c['sid'] != 'lockmine':\n"
                  "            say(type='locked_out', sid=c['sid'])\n"
                  "        say(type='end', sid=c['sid'])\n"
                  "    elif c['op'] == 'locked':\n"
                  "        say(type='log', text='ear: lock op ' + str(c['on']) + ' voiceprint ' + str(c.get('voiceprint')))\n"
                  "    elif c['op'] == 'start' and c['sid'].startswith('careful'):\n"
                  "        say(type='start', sid=c['sid']); say(type='partial', sid=c['sid'], text='Open Node.js', committed=False)\n"
                  "        say(type='partial', sid=c['sid'], text='Open Notepad', committed=True)\n"
                  "    elif c['op'] == 'start':\n"
                  "        say(type='log', text='ear: session open (patience ' + c['patience'] + ', vocab ' + str(c.get('vocab')) + ', read by '\n"
                  "            + str(c.get('reader')) + ' in ' + str(c.get('lang')) + ', wake ' + str(c.get('wake')) + ')')\n"
                  "        for t, x in (('start', {}), ('speech', {}), ('partial', {'text': 'open note'}), ('final', {'text': 'Open Notepad.'}), ('end', {})):\n"
                  "            say(type=t, sid=c['sid'], **x)\n"
                  "    elif c['op'] == 'read' and c['data'] == 'ZGll':\n"
                  "        sys.exit(4)\n"
                  "    elif c['op'] == 'read':\n"
                  "        time.sleep(0.05)\n"
                  "        say(type='read', rid=c['rid'], **({'error': 'no sound'} if c['data'] == 'YmFk' else {'text': 'open note pad ' + c['data'], 'reader': c['reader'],\n"
                  "            'note': c['lang'] + ' ' + str(c['vocab']), 'seconds': 1.5}))\n"
                  "    elif c['op'] == 'speaking':\n"
                  "        say(type='barge', sid=None)\n"
                  "    elif c['op'] == 'cancel':\n"
                  "        say(type='end', sid=c['sid'])\n"
                  "    elif c['op'] == 'finish':\n"
                  "        say(type='final', sid=c['sid'], text='Open Spotify.'); say(type='end', sid=c['sid'])\n"
                  "    elif c['op'] == 'quit':\n"
                  "        sys.exit(3)\n")
        said = []
        slow = []

        async def ear_vocab():  # Monday.ear_vocab's stand-in: the second sentence finds it slow (the app list still loading)
            if slow:
                await asyncio.sleep(5)
            return "Monday, Notepad, Kiro"
        reader, wake = ["google"], [None]
        loc = Local(python=sys.executable, log=said.append, patience=lambda: "relaxed", argv=("-c", engine), vocab=ear_vocab,
                    reader=lambda: reader[0], lang=lambda: "en-US", wake=lambda: wake[0])
        told, line = [], loc._line  # every line the engine sent, before core.log's thinning (Local._line): what each sentence was told
        loc._line = lambda text: (told.append(text), line(text))
        assert loc.status()["stage"] == "closed"
        real_mic, loc.muted = microphone, True
        try:  # Core's word of a mute reaches everyone who reads the state, and is told as what it is; a privacy switch that is off comes first
            globals()["microphone"] = lambda: "allowed"
            assert (loc.status()["microphone"], loc.status()["stage"]) == ("muted in Windows", "blocked"), loc.status()
            assert loc.summary()[1] == "the microphone is muted in Windows.", loc.summary()
            globals()["microphone"] = lambda: "off for apps"
            assert loc.status()["microphone"] == "off for apps" and "Windows is refusing the microphone: the microphone is off for apps." in loc.summary()[1], loc.summary()
        finally:
            globals()["microphone"], loc.muted = real_mic, False
        assert [reader_for(c) for c in (None, "browser", "google", "local", "auto", "wlk", "groq", "flow")] == \
            ["google", "google", "google", "whisper", "google", "google", "google", "google"], \
            "Google reads the words (after the phrase) unless the owner chose this PC alone; the old \"auto\", and \"wlk\" and \"groq\" (gone 2026-11-26), are Google"
        assert set(Local.CLOUD) == {"google"} and set(Local.LABELS) == {"google", "whisper"}, "Groq's Whisper and WhisperLiveKit gone (the owner, 2026-11-26)"
        assert loc.label == "Google's free recognizer" and "Google" in loc.status()["privacy"], "where the words go is said"
        loc.failed = (time.monotonic(), "no memory for the model")
        assert not loc.status()["available"], "a start that just failed: unavailable"
        loc.failed = (time.monotonic() - ENGINE_RETRY_S - 1, "no memory for the model")
        assert loc.status()["available"], "after ENGINE_RETRY_S it may be tried again: the window asks only once the ear is available (2026-11-10: down for good)"
        loc.failed = None
        assert await loc.start("s1")
        if sys.platform == "win32":
            import psutil
            assert psutil.Process(loc.proc.pid).nice() == psutil.NORMAL_PRIORITY_CLASS, "the ear loads at normal priority: it steps back itself, once ready"
        q, got = loc.queue("s1"), []
        while not got or got[-1]["type"] != "end":
            got.append(await asyncio.wait_for(q.get(), 10))
        assert [e["type"] for e in got] == ["start", "speech", "partial", "final", "end"], got
        assert got[3]["text"] == "Open Notepad." and "sid" not in got[3], "the words go to the page, the bookkeeping stays here"
        assert loc.sid is None and loc.recent[-1]["final"] == 1 and loc.recent[-1]["captured"], loc.recent
        assert any("patience relaxed" in s for s in said) and any("stand-in" in s for s in said), said
        assert any("read by google in en-US" in s for s in said), ("each sentence tells the ear who reads it", said)
        room, quiet = [], Local(log=lambda text: room.append(text))
        for text in ("ear: session open (quick)", "ear: session over after 3 s (nothing for me (no wake phrase)): speech 1", "ear: session open (quick)",
                     "ear: session over after 120 s (no speech): speech 0", "ear: session open (quick)", "ear: session over after 4 s (the end of the sentence): speech 1",
                     "ear: session open (relaxed)"):
            quiet._on({"type": "log", "text": text})
        assert room == ["ear: session open (quick)", "ear: 2 sessions with nothing for me", "ear: session over after 4 s (the end of the sentence): speech 1",
                        "ear: session open (relaxed)"], ("the room's talk is counted, what matters is written", room)
        barged = []
        loc.on_barge = lambda: barged.append(1)
        loc.speaking(True)
        for _ in range(100):
            if barged:
                break
            await asyncio.sleep(0.01)
        assert barged == [1], "speech over Monday's own voice reaches Core"
        reader[0] = "whisper"
        assert loc.label == "Whisper on this PC" and loc.status()["privacy"].startswith("not needed"), "a change needs no restart"
        reader[0] = "google"
        assert any("vocab Monday, Notepad, Kiro" in s for s in said) and loc.status()["engine"]["names_expected"] == 3, "the names reach the ear"
        assert names(["Monday", "Hermes"], ["monday", " Notepad ", None], ["Kiro"], limit=40) == "Monday, Hermes, Notepad, Kiro", \
            "each name once, case aside, the first group first"
        assert names(["a" * 30, "b" * 30], limit=40) == "a" * 30, "cut at the limit, from the end (Whisper keeps the front)"
        slow.append(1)
        t = time.monotonic()
        assert await loc.start("s1b") and time.monotonic() - t < 2, "a slow list never holds the ear (VOCAB_WAIT_S)"
        q, got = loc.queue("s1b"), []
        while not got or got[-1]["type"] != "end":
            got.append(await asyncio.wait_for(q.get(), 10))
        assert sum("vocab Monday, Notepad, Kiro" in s for s in told) == 2, "the last names known, when they are slow to come"
        slow.clear()

        assert await loc.start("s9", hold=True)
        q, got = loc.queue("s9"), []
        while not got or got[-1]["type"] != "end":
            got.append(await asyncio.wait_for(q.get(), 10))
        assert any("patience hold" in s for s in said), "push-to-talk: the ear is told the sentence lasts while the key is held"
        wake[0] = "Monday"  # 2026-10-20: the open mic waits for "okay Monday"; the ear hears it on this PC and says so
        assert await loc.start("wake1")
        q, got = loc.queue("wake1"), []
        while not got or got[-1]["type"] != "end":
            got.append(await asyncio.wait_for(q.get(), 10))
        assert [e["type"] for e in got] == ["start", "wake", "final", "end"] and loc.heard_wake("wake1") and not loc.heard_wake("s1"), \
            ("speech before the phrase is counted, never shown; the sentence that woke is known by its id", got)
        assert any("ear: wake Monday" in s for s in said) and "okay Monday" in loc.status()["privacy"] + str(loc.status()["wake"])
        assert "“Monday, …”" in loc.status()["wake"] and "“Monday, …”" in loc.status()["privacy"] and "“Monday, …”" in loc.summary()[1], \
            ("the name alone opens the ear too (2026-10-22), and the words say so (2026-10-27)", loc.status()["wake"], loc.summary()[1])
        loc._on({"type": "wake", "sid": "nm1", "named": True})  # 2026-10-22: let in by the bare name alone: Core asks Jev about it
        assert loc.heard_wake("nm1") and loc.named_wake("nm1") and not loc.named_wake("wake1") and not loc.named_wake(None)
        loc._on({"type": "wake", "sid": "nv1"})  # “okay Monday”, then a sentence in a voice that can't be told: asked about too (2026-12-30)
        assert not loc.named_wake("nv1")
        loc._on({"type": "voice", "sid": "nv1", "near": True})
        assert loc.heard_wake("nv1") and loc.named_wake("nv1") and not loc.mine("nv1")
        back = []  # 2026-10-27: a lasting microphone refusal is remembered; the ear tries again by itself and says when it is back
        loc.on_microphone = lambda: back.append(1)
        assert await loc.start("lost1")
        q, got = loc.queue("lost1"), []
        while not got or got[-1]["type"] != "end":
            got.append(await asyncio.wait_for(q.get(), 10))
        assert got[0]["code"] == "audio-capture" and loc.mic_lost and loc.status()["microphone_lost"] == "no microphone", got
        for _ in range(100):
            if back:
                break
            await asyncio.sleep(0.02)
        assert back == [1] and loc.mic_lost is None and loc.status()["microphone_lost"] is None and any("microphone is back" in s for s in said), \
            ("the engine's `microphone` event clears the refusal and tells Core", back, said[-3:])
        assert await loc.start("s9b", hold=True)
        q, got = loc.queue("s9b"), []
        while not got or got[-1]["type"] != "end":
            got.append(await asyncio.wait_for(q.get(), 10))
        assert any("patience hold" in s and "wake None)" in s for s in said), ("push-to-talk sends no phrase to wait for", said[-3:])
        wake[0] = None
        assert await loc.start("careful1")
        await asyncio.sleep(0.3)
        assert loc.careful("careful1") == "Open Notepad", "only the careful reading counts, never a quick guess"
        assert "Notepad" not in repr(loc.status()) and "Node" not in repr(loc.status()), "status counts, never a word"
        whole = []  # 2026-12-22: a part that is whole while the sentence goes on reaches Core, as careful words
        loc.on_ahead = lambda sid, text: whole.append((sid, text))
        for sid in ("careful1", "another"):
            loc._on({"type": "ahead", "sid": sid, "text": "Open Notepad and"})
        assert whole == [("careful1", "Open Notepad and")] and loc.careful("careful1") == "Open Notepad and", ("this sentence's only", whole)
        await loc.stop("careful1")
        assert loc.careful("careful1") == "", "a closed sentence keeps nothing"
        # the PC locked (docs/adr/0045, the owner: "for me only … for others it'll be like open first"): the ear is told, with the owner's voice even
        # for push-to-talk; which sentences were theirs is kept for Core, and another voice reaches Core's hook and the window
        locked_now, outs = [True], []
        loc.is_locked, loc.voiceprint, loc.on_locked_out = lambda: locked_now[0], lambda: [1.0, 0.0], lambda: outs.append(1)
        for sid in ("lockmine", "lockother"):
            assert await loc.start(sid, hold=sid == "lockmine")
            q, got = loc.queue(sid), []
            while not got or got[-1]["type"] != "end":
                got.append(await asyncio.wait_for(q.get(), 10))
        assert loc.mine("lockmine") and not loc.mine("lockother") and not loc.mine(None) and outs == [1], (loc.mine_sids, outs)
        assert sum("ear: locked True voiceprint [1.0, 0.0]" in s for s in said) == 2, ("locked: the ear is told, with the owner's voice", said[-4:])
        assert [e["type"] for e in got] == ["start", "locked_out", "end"], ("the window hears of it, to say so; the voice check stays here", got)
        loc.lock(True)
        for _ in range(100):
            if any("ear: lock op True voiceprint [1.0, 0.0]" in s for s in said):
                break
            await asyncio.sleep(0.01)
        assert any("ear: lock op True voiceprint [1.0, 0.0]" in s for s in said), ("a lock while a sentence is open reaches the ear", said[-3:])
        loc.is_locked, loc.voiceprint, loc.on_locked_out = lambda: False, lambda: None, lambda: None

        # a finished recording (2026-12-23, the phone's Talk): each gets its own words, through the owner's word list, by their reader
        loc.fix_text = lambda t: t.replace("note pad", "Notepad")
        one, two = await asyncio.gather(loc.read_clip(b"one"), loc.read_clip(b"two"))
        assert one == {"text": "open Notepad b25l", "reader": "google", "note": "en-US Monday, Notepad, Kiro", "seconds": 1.5} and two["text"].endswith("dHdv"), (one, two)
        for data, why_ in ((b"bad", "no sound"), (b"die", "engine stopped")):  # what can't be read is said; an engine that dies under it is said at once, not waited for
            try:
                await asyncio.wait_for(loc.read_clip(data), 10)
                raise AssertionError(data)
            except RuntimeError as e:
                assert why_ in str(e), e
        assert loc.clips == {} and not any("Notepad b25l" in s for s in said), "nothing of it is kept or logged"
        loc.fix_text = None
        assert await loc.warm() is None and loc.model == "stand-in", "the next one starts the engine again"

        async def broken():
            raise NameError("name 'stt' is not defined")
        bad = Local(python=sys.executable, log=said.append, argv=("-c", engine), vocab=broken)
        assert await bad._vocab_now() == "" and await bad._vocab_now() == ""
        assert sum("couldn't be made (NameError" in s for s in said) == 1, "a failure is said in the log, once, never silent"
        assert "Whisper stand-in" in loc.summary()[1] and "Open Notepad" not in repr(loc.status()), "counts only, never a word"
        assert await loc.start("hold") and loc.sid == "hold"
        await asyncio.sleep(0.2)
        assert loc.status()["stage"] == "speech", loc.status()
        assert await loc.stop("hold", "the page stopped it") and loc.sid is None, "a stop cancels in the engine and answers at once"
        assert await loc.start("hold2") and await loc.finish("hold2") and not await loc.finish("other"), "only the open sentence is finished"
        q, got = loc.queue("hold2"), []
        while not got or got[-1]["type"] != "end":
            got.append(await asyncio.wait_for(q.get(), 10))
        assert [e["type"] for e in got][-2:] == ["final", "end"] and loc.sid is None, got
        loc._send({"op": "quit"})  # the engine dies under an open session: the page hears it, and the next start brings it back
        assert await loc.start("s2")
        for _ in range(50):
            if loc.model is None:
                break
            await asyncio.sleep(0.05)
        assert loc.model is None and any("exited" in s for s in said), said
        assert await loc.start("s3") and loc.model == "stand-in", "the next sentence starts the engine again"
        await loc.stop("s3")
        loc._send({"op": "quit"})
        none = Local(python=r"C:\nowhere\python.exe")
        assert not await none.start("x") and none.queue("x").get_nowait()["code"] == "unavailable" and none.status()["stage"] == "unavailable"
        dead = Local(python=sys.executable, argv=("-c", "import sys; sys.exit(2)"))
        assert not await dead.start("y")
        ev = dead.queue("y").get_nowait()
        assert ev["code"] == "unavailable" and "exited" in ev["message"], ev
        assert not await dead.start("z") and dead.proc.returncode == 2, "a failed start is answered again at once (ENGINE_RETRY_S), not retried"

    asyncio.run(check())
    print("stt self-check: OK")
