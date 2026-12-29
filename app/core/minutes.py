"""MOM, the minutes of a meeting (the owner, 2026-11-03, then their brief of 2026-11-07: "listens, transcribes and captures everything important in the
background, so I never have to memorize an entire meeting"; docs/adr/0030, 0032). Two halves in one file:

- the engine (the voice environment's Python, `python -m core.minutes`, started by Core as the ear is): each source it was asked for (the microphone, what the
  speakers play, or both: core/audio.py) on its own thread, Silero VAD on each, a turn closed by a pause or cut at the quietest moment of a long one, words shown
  as they come (partials, read quickly and never stored), each closed turn read once with care and said to Core as one JSON line. A turn's audio is on disk from its
  first chunk (data/meetings/<id>/spool) until Core has stored its words, then deleted: a crash loses only the last half second, and no audio outlives its reading.
    in:  {"op": "start", "meeting", "spool", "seq", "t_base", "sources", "devices", "language", "languages"} · {"op": "pause"} · {"op": "resume"} · {"op": "stop"} · {"op": "exit"}
    out: {"type": "ready"} · {"type": "model", "model", "load_s", "speakers", "languages"} · {"type": "source", "source", "state", "words"} · {"type": "partial", "source", "seq", "t0", "text"} ·
         {"type": "line", "seq", "source", "t0", "t1", "text", "lang", "lang_p", "confidence", "voice"} · {"type": "drop", "seq", "why"} ·
         {"type": "state", "seconds", "levels", "queue", "behind_s", "reading"} (every STATE_EVERY_S) · {"type": "error", "message"} · {"type": "log"} · {"type": "end", "seconds", "lines"}
  A recording the owner gave (docs/adr/0036; core/uploads.py drives it) is a third source, "file": the same VAD, turns, reader and voices, fed from the file itself (PyAV: whatever
  FFmpeg opens, video or sound), never whole in memory, the meeting's clock the file's own. Its turns are longer (FILE_MAX_S) and each is given out a sentence at a time with
  Whisper's own times, so a line can be found in the recording. Nothing of it is journaled: the file is the record, read again from `start_at` after a stop.
    in:  {"op": "start", …, "sources": ["file"], "wavs": {"file": path}, "start_at": seconds, "ranges": [[t0, t1], …]} · {"op": "frames", "path", "out", "every"} (its pictures)
    out: {"type": "media", "duration", "audio", "video", …} · {"type": "mark", "t"} (read and given out up to here: the checkpoint) · {"type": "unclear", "seq", "t0", "t1", "why"} ·
         {"type": "failed", "seq", "t0", "t1", "why"} (a stretch that couldn't be decoded or read: said, never skipped in silence) · {"type": "frame", "t0", "t1", "image"} ·
         {"type": "frames_end", "looks", "kept", "by"}
- the Core side (`Minutes`): one meeting at a time; every line stored in the database as it comes (core/meeting.py) and written to the meeting's note, the notes taken from
  them while the meeting runs, the document at the end, recovery after a crash, MINUTES events for the notch and the window, GET /api/minutes. The notes and the document are
  taken by `take_notes` and `compose`, which a recording's driver uses as they are: one way of understanding a meeting, however it was heard.

Privacy (the owner's words): recording is explicit and visible (only a press or their words start it, never by itself, also after a crash), the notch shows it, Pause closes
the devices, Windows' own microphone light follows. Nothing is spoken while it records. The transcript stays in Monday's database on this PC; what leaves it depends on `minutes_model`.

Who speaks: a speaker model on this PC (SPEAKER_MODEL, CAM++ ONNX) gives every turn of a second or more a voice; core/meeting.py keeps them apart as stable "Speaker N".
A name only ever comes from the owner. Two people at once come out as one line of whoever is louder: Whisper reads one voice; separating overlap needs a model that isn't here.

    python -m core.minutes                  the engine (Core starts it)
    python -m core.minutes --probe FILE     what a recording holds, as one JSON line (the voice environment's Python: PyAV)
    python -m core.minutes --check          self-check: the turns, the driver with a stand-in engine, crash recovery
"""
import asyncio
import contextlib
import glob
import hashlib
import json
import os
import re
import sys
import threading
import time
from collections import deque
from pathlib import Path

from . import meeting as M
from .audio import leave, step_back

RATE, CHUNK = 16000, 512            # the ear's: 32 ms chunks at 16 kHz (Silero VAD's window)
TURN_PAUSE_S = 0.8                  # a pause this long ends a turn (a speaker's thought; the next person usually waits that long)
TURN_MAX_S = 20.0                   # a turn read at most this long at once (Whisper reads 30 s at a time); a monologue comes in pieces
CUT_WINDOW_S = 3.0                  # ...each cut at the quietest moment of its last seconds, the rest carried into the next: no word split, none lost or read twice
TURN_MIN_S = 0.35                   # less actual speech than this in a turn is a cough or a click, not a line (and no reading is spent on it)
PREROLL_S = 0.3                     # audio kept from before a turn began: the first syllable's onset
VAD_LIFT_DB = 12.0                  # what the VAD hears is brought up this much (never past -1 dBFS), and a turn opens at MOM_ON, not the ear's .5: measured 2026-11-10, a
MOM_ON, MOM_OFF = 0.3, 0.2          # video's thin voice across the room was speech in 2% of its chunks to the ear's VAD and 47% this way; typing and the quiet room in 0% either way
PARTIAL_EVERY_S = 1.2               # the open turn's words are read this often while someone speaks, when the reader is free
PARTIAL_TAIL_S = 12.0               # ...its last seconds: a long turn's partial stays quick
STATE_EVERY_S = 1.0                 # the engine says where it is this often (the clock and the levels)
BEAM = 5                            # a closed turn is read carefully
UNSURE = M.UNSURE_LINE              # a line under this confidence is kept, and shown and stored as unclear (the owner: never turn uncertain audio into confident text)
STOP_DRAIN_S = 900.0                # after "stop": the turns still being read get this long; what is left stays in the spool for "Finish"
UNKNOWN = "Speaker ?"               # who spoke, when nothing can tell
ENGINE_LOAD_S = 60                  # the engine's start (Python, the audio stack): a few seconds; the model loads after capture has begun
RESPAWN_S = (2, 5, 10, 20)          # an engine that died while recording is started again this soon, then given up on: the meeting is kept, "interrupted"
SUMMARY_TIMEOUT_S = 120.0           # the document written by a model at the end (per model tried)
NOTES_TIMEOUT_S = 90.0              # one extraction (per model tried)
EXTRACT_EVERY_S = 30.0              # the notes are brought up to date this often while the meeting runs
SILENT_SAY_S, SILENT_STOP_S = 600.0, 1800.0  # nobody has spoken for this long, on the recording's own clock: said, then stopped (a MOM the owner forgot, 2026-12-23)
NOTES_FAILS = 3                     # a window no model could read is passed over after this many tries (its lines stay in the transcript; the final document retries)
CALL_WAIT_S = 100                   # a button's call waits this long: the engine's start
PROBE_S = 30                        # opening a file to see what it holds (a cold start of the voice environment's Python)
NOTES_MIN_FREE_GB = 4.0             # the notes wait for the end while less memory than this can be promised: a local model loading beside Whisper starved it (2026-11-10)
MODELS = tuple(m.strip() for m in os.environ.get("MONDAY_MINUTES_MODEL", "small,base.en").split(",") if m.strip())  # the first on this PC loads (hear.MODEL_DIR/whisper-<name>)
SOURCES = ("mic", "system")
SOURCE_WORDS = {"mic": "Microphone", "system": "System audio", "file": "The recording"}
FILE = M.FILE                       # a recording the owner gave (docs/adr/0036): read from the file itself, as fast as it can be read
FILE_PAUSE_S = 1.5                  # a recording's turns are longer than a live one's (nobody waits for the words): a pause this long ends one...
FILE_MAX_S = 28.0                   # ...or this much speech, one of Whisper's 30 s windows, cut at its quietest moment
FILE_MARK_S = 2.0                   # a recording's silence moves its checkpoint on this often
FILE_SEEK_BACK_S = 1.0              # reading from the middle starts this much earlier, for the decoder to settle; what comes before the place is dropped
FILE_GAP_S = 5.0                    # a hole in a recording's own clock longer than this ends the turn; a shorter one is silence
FILE_TRIES = 2                      # a turn that fails to read is read this many times before its stretch is said as failed
UNCLEAR_WHY = ("too unsure", "a looping reading")  # Whisper wrote words it wouldn't stand behind: that stretch is kept as "unclear", with its times
LOOK_EVERY_S = 2.0                  # a recording's picture is looked at this often...
KEYFRAMES_OK_S = 6.0                # ...by its keyframes alone when they come at least this often (nothing between them is decoded: fast)
LOOK_SIZE = (96, 54)                # the small grey copy two looks are compared by
LOOK_PIXEL = 24                     # a pixel of it has changed when it differs by this much of 255...
LOOK_CHANGED = 0.02                 # ...and the picture has when this share of them did (a new slide; a pointer moving isn't)
LOOKS_MAX = 900                     # pictures kept from one recording at most (a longer one is looked at less often)
LOOK_WIDTH = 1600                   # a kept picture's width at most
MEDIA_KINDS = ("mp4", "mov", "m4v", "mkv", "webm", "avi", "wmv", "mpg", "mpeg", "ts", "3gp", "flv", "mp3", "m4a", "wav", "flac", "ogg", "opus", "aac", "wma")  # offered by
#                                     the file dialog; what is taken is whatever FFmpeg opens (media_info), whatever its name says
SHOWN = 6                           # lines the notch's page lists
NOTES_SHOWN = 4                     # items of each kind in the status (the notch's compact view)
RECENT = 40                         # lines kept in memory for the echo check and the status; the database has them all
THREADS = 4                         # CTranslate2's CPU threads: measured here (10 cores), small reads a 2.5 s turn in 1.4 s with 4, no faster with 8, slower with 12: Whisper's encoder always
#                                     runs on 30 s, so every turn costs that much however short it is, and a language detection as much again (ADR-0032's table)
QUICK_MODEL = os.environ.get("MONDAY_MINUTES_QUICK", "base.en")  # the words still being said, read by this when the language is English: 0.6 s a read, not 1.4
LANG_RECHECK = 0.55                 # a turn read in the last language with less confidence than this may be another language: detected, and read again if it is
LANG_NAMES = {"en": "English", "hi": "Hindi", "gu": "Gujarati", "mr": "Marathi", "ta": "Tamil", "te": "Telugu", "kn": "Kannada", "ml": "Malayalam",
              "bn": "Bengali", "pa": "Punjabi", "ur": "Urdu", "ne": "Nepali", "sa": "Sanskrit", "es": "Spanish", "fr": "French", "de": "German",
              "it": "Italian", "pt": "Portuguese", "ru": "Russian", "ar": "Arabic", "zh": "Chinese", "ja": "Japanese", "ko": "Korean",
              "tr": "Turkish", "nl": "Dutch", "id": "Indonesian", "fa": "Persian", "sw": "Swahili", "pl": "Polish", "uk": "Ukrainian",
              "vi": "Vietnamese", "th": "Thai", "ms": "Malay", "tl": "Tagalog"}
LANG_DOUBT, LANG_TIE = 0.5, 0.7     # English the detector doubts (below LANG_DOUBT) loses to an expected language scoring LANG_TIE of it
LANG_SURE = 0.6                     # a language Whisper is this sure of is taken, expected here or not (every language, 2026-11-10); a short turn's doubt stays with the expected ones
#                                     (0.8 flipped the fixture's Gujarati to English in one run of three, 2026-11-05: 0.16 against 0.19 sits on the edge)
DEBUG = os.environ.get("MONDAY_MINUTES_DEBUG") == "1"   # a log line per turn with the detection's top languages
# Google's recognizer for MOM's words (2026-11-29, docs/adr/0044; the owner: "the voice fetching is unclear, unlike Wispr Flow", "language detection is poor"): the
# owner's reader "flow" or "google" sends each part of a turn there in its language, the Indian form of it; "pc" keeps every word on this PC (Whisper)
GOOGLE_CODES = {"en": "en-IN", "hi": "hi-IN", "gu": "gu-IN", "mr": "mr-IN", "ta": "ta-IN", "te": "te-IN", "kn": "kn-IN", "ml": "ml-IN", "bn": "bn-IN", "pa": "pa-Guru-IN",
                "ur": "ur-IN", "ne": "ne-NP"}
CLOUD_TIMEOUT_S = 12.0              # one part's reading (a part is at most TURN_MAX_S): measured from this PC 1.0-1.4 s for a sentence, one in 54 over 8 s
CLOUD_FAILS, CLOUD_REST_S = 3, 300  # that many unanswered in a row: this PC reads for this long, then Google is asked again
GOOGLE_SURE = 0.85                  # a reading Google gives no confidence for (its other alternatives): as sure as its own run 0.77-0.91 here
EN_SURE = 0.8                       # Whisper's "English" below this, while Google's Gujarati reading of the same part holds Gujarati or Hindi words: the words win
GUESS_SURE = 0.5                    # Google heard no words in Gujarati or Hindi: Whisper's reading stands from this sure. Bench 2026-11-29: 0.54-0.72 right or near
#                                     ("सोंबार को रेमो हो जाएगा कोई दिक्कत नहीं" 0.72), 0.26-0.46 invented ("पिनिए पिच तायाचे"); none at all lost 1-3 real lines a meeting
#                                     (the bench's bare room: Gujarati parts read as English, "han khana logon", "pahla logon")
NOTE_TAG = "minutes"


def lang_name(code):
    """Whisper's language code as a name ("hi" -> Hindi); an unknown code stands as it is."""
    return LANG_NAMES.get(str(code or "").lower(), str(code or "?"))


def pc_languages():
    """The languages this PC is set up for (Windows' user language list), as Whisper codes, Hindi added when one is India's (en-IN: the
    room speaks Hindi too); [] when they can't be read. Whisper small's detection ties on short Indic turns (the fixture's Gujarati: Sinhala
    0.19, Nepali 0.15, Gujarati 0.15, English 0.14): the choice is made among these."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\International\User Profile") as k:
            tags = winreg.QueryValueEx(k, "Languages")[0]
    except Exception:
        return []
    out = []
    for tag in tags or []:
        code = str(tag).split("-")[0].lower()
        if code in LANG_NAMES and code not in out:
            out.append(code)
        if str(tag).lower().endswith("-in") and "hi" not in out:
            out.append("hi")
    return out


def pick_language(probs, candidates):
    """The turn's language from Whisper's detection ([(code, probability), …]): any language it is LANG_SURE of (the owner, 2026-11-10: "I want for all languages"; spoken
    Hindi heard as Urdu stays Hindi when Hindi is expected), else the best of the ones expected, but English only when the detector is sure enough of it (measured
    2026-11-04: Whisper small scores a short Gujarati turn Sinhala 0.19, Gujarati 0.15, English 0.14, and a real English turn English 0.99). None when nothing fits."""
    if probs:
        top, q = max(probs, key=lambda x: x[1])
        if q >= LANG_SURE:
            return "hi" if top == "ur" and "hi" in candidates else top
    among = {c: q for c, q in (probs or []) if c in candidates}
    if not among:
        return None
    best = max(among, key=among.get)
    if best == "en" and among["en"] < LANG_DOUBT:
        others = {c: q for c, q in among.items() if c != "en"}
        if others:
            alt = max(others, key=others.get)
            if others[alt] >= LANG_TIE * among["en"]:
                return alt
    return best


def candidates_of(setting, pc):
    """The languages a turn is read as, from the setting `minutes_languages`: "auto" (or nothing) -> this PC's (`pc`), "any" -> [] (Whisper's
    own choice among its 99), else the codes listed ("en, hi, gu")."""
    v = str(setting or "").strip().lower()
    if v in ("", "auto"):
        return list(pc or [])
    if v in ("any", "all", "every"):
        return []
    return [c.strip() for c in v.replace(";", ",").split(",") if c.strip()]


READERS = ("flow", "google", "pc")  # who reads what MOM hears (setting minutes_reader): Wispr Flow's words over Google's, Google's alone, or this PC's Whisper alone


def cloud_words(reader):
    """Does MOM send its words to Google's recognizer for this reader? Every reader but "pc", which keeps them on this PC (docs/adr/0044)."""
    return (reader or "flow") != "pc"


def free_commit_gb():
    """Memory Windows can still promise (its commit), in GB: what runs out first on a PC with a full system drive (2026-11-10: 1.1 GB of 27 left, Whisper small couldn't
    load). None where it can't be read."""
    if sys.platform != "win32":
        return None
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(n, ctypes.c_ulonglong) for n in ("phys", "phys_free", "commit", "commit_free", "virt", "virt_free", "ext")]
    s = Status()
    s.size = ctypes.sizeof(Status)
    return s.commit_free / 2 ** 30 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)) else None


def sources_of(value):
    """What to record from the button's or the setting's words: "mic", "system", "both", or a list -> a clean list; both when nothing says otherwise (the other people in
    an online meeting are only in the system audio; a silent loopback costs nothing in a room)."""
    v = value if isinstance(value, (list, tuple)) else str(value or "both").replace("+", ",").split(",")
    got = [s.strip().lower() for s in v if str(s).strip()]
    if not got or got == ["both"]:
        return list(SOURCES)
    return [s for s in SOURCES if s in got] or list(SOURCES)


# -- pure parts (checked without a microphone) -------------------------------------------------------------------------------------------
def when_title(t=None):
    """The note's title: "MOM · Tue 3 Nov 2026, 23:10"."""
    return time.strftime("MOM · %a %d %b %Y, %H:%M", time.localtime(t)).replace(" 0", " ")


def clock(seconds):
    return M.clock(seconds)


def md_line(row, lang=None):
    """One turn as the note lists it: "- **00:12** Speaker 1: the words"; "Speaker 1 (Hindi):" on a line where the language changed."""
    tag = f" ({lang})" if lang else ""
    unsure = " (unclear)" if (row.get("confidence") if row.get("confidence") is not None else 1.0) < UNSURE else ""
    return f"- **{clock(row.get('t0') or 0)}** {row.get('speaker') or UNKNOWN}{tag}{unsure}: {str(row.get('text') or '').strip()}"


def note_hash(body):
    return hashlib.sha1(str(body or "").encode("utf-8")).hexdigest()


def head(title, every_language=True, expected=None):
    """The note's first lines while it records."""
    exp = f" (expected here: {', '.join(lang_name(c) for c in expected)})" if expected else ""
    ear = f"Each turn is read in the language it was spoken{exp}." if every_language else "English only: the multilingual model isn't on this PC."
    return f"# {title}\n\nThe MOM is written here when it stops. {ear}\n\n## Transcript\n"


class Turns:
    """Turns from the VAD's verdicts, for one source: feed(chunk, p, t=None) -> [(t0, t1, chunks, voiced)] when a turn closed (a pause of TURN_PAUSE_S, or TURN_MAX_S
    of speech, cut at the quietest moment of its last CUT_WINDOW_S and the rest carried on). Every chunk of speech is in exactly one turn. `t`: the meeting's clock when the chunk
    arrived; without it, chunks are counted. Pure: the self-check drives it with made-up speech."""

    def __init__(self, dt=CHUNK / RATE, on=0.5, off=0.35, start_s=0.16, pause=TURN_PAUSE_S, longest=TURN_MAX_S):
        self.dt, self.on, self.off, self.start_s, self.pause, self.longest = dt, on, off, start_s, pause, longest  # (a recording's turns: FILE_PAUSE_S, FILE_MAX_S)
        self.pre = deque(maxlen=round(PREROLL_S / dt))
        self.buf, self.ps, self.speaking, self.run, self.quiet, self.t, self.t0, self.voiced, self.since = [], [], False, 0, 0.0, 0.0, 0.0, 0.0, 0.0

    def feed(self, chunk, p, t=None):
        self.t = self.t + self.dt if t is None else t
        if not self.speaking:
            self.pre.append((chunk, p))
            self.run = self.run + 1 if p >= self.on else 0
            if self.run * self.dt >= self.start_s - 1e-9:
                self.speaking, self.quiet, self.since = True, 0.0, 0.0
                self.buf = [c for c, _ in self.pre]
                self.ps = [q for _, q in self.pre]
                self.t0 = self.t - len(self.buf) * self.dt
                self.voiced = sum(self.dt for q in self.ps if q >= self.on)
                self.pre.clear()
            return []
        self.buf.append(chunk)
        self.ps.append(p)
        self.since += self.dt
        self.voiced += self.dt if p >= self.on else 0.0
        self.quiet = self.quiet + self.dt if p < self.off else 0.0
        if self.quiet >= self.pause:
            return [self._close()]
        if len(self.buf) * self.dt >= self.longest:
            return [self._cut()]
        return []

    def partial_due(self):
        """The open turn's chunks when its words are due for another quick read, else None."""
        if self.speaking and self.since >= PARTIAL_EVERY_S:
            self.since = 0.0
            return list(self.buf[-round(PARTIAL_TAIL_S / self.dt):])
        return None

    def flush(self):
        """What is open when the recording stops or pauses: its last turn."""
        return [self._close()] if self.speaking else []

    def _close(self):
        out, self.buf, self.ps, self.speaking, self.run = self.buf, [], [], False, 0
        t1 = self.t0 + (len(out) * self.dt) - (self.quiet if self.quiet >= self.pause else 0.0)
        return (self.t0, t1, out, self.voiced)

    def _cut(self):
        """A monologue: the turn so far up to its quietest moment; the rest stays open, as the next turn."""
        n, win = len(self.buf), round(CUT_WINDOW_S / self.dt)
        lo = max(1, n - win)
        best, score = n, 2.0
        for i in range(lo, n):
            s = (self.ps[i - 1] + self.ps[i] + self.ps[min(i + 1, n - 1)]) / 3.0
            if s <= score:
                best, score = i, s
        head_, tail = self.buf[:best], self.buf[best:]
        tail_p = self.ps[best:]
        voiced = sum(self.dt for q in self.ps[:best] if q >= self.on)
        out = (self.t0, self.t0 + best * self.dt, head_, voiced)
        self.t0, self.buf, self.ps = self.t0 + best * self.dt, tail, tail_p
        self.voiced = sum(self.dt for q in tail_p if q >= self.on)
        self.since, self.quiet = 0.0, 0.0
        return out


def worth(turn):
    """A turn with enough actual speech to spend a reading on."""
    return turn[3] >= TURN_MIN_S


def spool_name(seq, source, t0):
    return f"{int(seq):07d}-{source}-{int(round(t0 * 1000))}.pcm"


def parse_spool(name):
    """-> (seq, source, t0) from a spool file's name, or None."""
    m = re.fullmatch(r"(\d+)-(mic|system)-(\d+)\.pcm", os.path.basename(name))
    return (int(m[1]), m[2], int(m[3]) / 1000.0) if m else None


# -- a recording (docs/adr/0036): what the file holds, its sound, its pictures. PyAV, so the voice environment's Python only --------------------------------
class MediaError(Exception):
    """A file Monday can't read as a recording, said in plain words."""


def _not_media(e):
    t = str(e).lower()
    if isinstance(e, PermissionError) or "permission denied" in t:
        return "Windows won't let Monday read that file (it may be open in another app)."
    if "moov atom" in t or "truncated" in t or "end of file" in t:
        return "That recording is cut off: its index is missing, as if it never finished saving or downloading."
    if "invalid data" in t or "could not find codec" in t or "not found" in t:
        return "That file isn't a recording Monday can read: FFmpeg finds no sound or picture in it."
    return f"That file didn't open as a recording: {str(e)[:160]}"


def _cover(stream):
    """Is this "video" only a cover picture (an MP3's album art)?"""
    try:
        from av.stream import Disposition
        return bool(stream.disposition & Disposition.attached_pic)
    except Exception:
        return False


def _made_at(meta):
    """When the file itself says it was made (a camera's, a meeting app's `creation_time`) -> a time, or None: no such tag, or one no clock set (1904, 1970)."""
    from datetime import datetime
    t = str((meta or {}).get("creation_time") or "").strip()
    try:
        d = datetime.fromisoformat(t.replace("Z", "+00:00")) if t else None
    except ValueError:
        return None
    return d.timestamp() if d is not None and d.year >= 2000 else None


def media_info(path):
    """What a recording holds -> {"name", "path", "size", "mtime", "container", "duration" (None when the file doesn't say), "audio": {"codec", "rate", "channels"} or None,
    "video": {"codec", "width", "height", "fps"} or None, "made_at"}. MediaError, in plain words, for a file that isn't one: what is taken is what FFmpeg opens and
    finds sound or a picture in, whatever its name says."""
    import av
    p = Path(path)
    try:
        if not p.is_file():
            raise MediaError("That is a folder, not a recording." if p.is_dir() else "That file isn't there.")
        st = p.stat()
    except OSError as e:
        raise MediaError(f"Windows won't let Monday read that file: {e.strerror or e}.") from None
    if not st.st_size:
        raise MediaError("That file is empty.")
    try:
        c = av.open(str(p))
    except Exception as e:
        with open(p, "rb") as f:
            start = f.read(12)
        if start[4:8] == b"ftyp" or start[:4] in (b"RIFF", b"\x1aE\xdf\xa3", b"OggS", b"fLaC"):  # it begins as a recording does, and FFmpeg still can't open it
            raise MediaError("That recording is cut off or damaged: it begins as a recording, but its index is missing, as if it never finished saving or downloading.") from None
        raise MediaError(_not_media(e)) from None
    try:
        a = next((s for s in c.streams if s.type == "audio"), None)
        v = next((s for s in c.streams if s.type == "video" and not _cover(s)), None)
        if a is None and v is None:
            raise MediaError("That file has no sound and no picture in it: it isn't a recording.")
        dur = float(c.duration / av.time_base) if c.duration else max((float(s.duration * s.time_base) for s in (a, v) if s is not None and s.duration), default=0.0)
        out = {"name": p.name, "path": str(p), "size": st.st_size, "mtime": st.st_mtime, "container": str(c.format.name or "").split(",")[0],
               "duration": round(dur, 2) if dur > 0 else None, "audio": None, "video": None, "made_at": _made_at(c.metadata)}
        if a is not None:
            cc = a.codec_context
            out["audio"] = {"codec": cc.name, "rate": getattr(cc, "sample_rate", None), "channels": getattr(cc, "channels", None)}
        if v is not None:
            cc = v.codec_context
            out["video"] = {"codec": cc.name, "width": cc.width, "height": cc.height, "fps": round(float(v.average_rate), 2) if v.average_rate else None}
        return out
    finally:
        c.close()


def turn_end(job):
    """Where a recording's turn ends for its checkpoint: the end of its sound, its closing pause included (Whisper may time a line in it), never before its speech end."""
    return max(float(job["t1"]), float(job["t0"]) + sum(len(c) for c in job.get("chunks") or ()) / RATE)


def stated_end(container, stream):
    """sound_end, only where the file keeps the length in its own index (MP4, MOV, M4A): an MP3 or a raw AAC states one estimated from its bitrate."""
    try:
        return sound_end(stream) if "mp4" in str(container.format.name or "") or "mov" in str(container.format.name or "") else None
    except Exception:
        return None


def sound_end(stream):
    """Where a recording's sound track ends by its own word (seconds), or None when the file doesn't state it (Matroska and WebM state only the whole file's length,
    which a picture may outlast the sound in: nothing is claimed from that)."""
    try:
        if stream.duration is None or stream.time_base is None:
            return None
        return float((stream.duration + (stream.start_time or 0)) * stream.time_base)
    except Exception:
        return None


def _keep_look(held, t0, t1, out, say):
    """The last look of a stretch where the picture stayed the same, kept as a JPEG named by when the stretch began."""
    t, frame = held
    img = frame.to_image()
    if img.width > LOOK_WIDTH:
        img = img.resize((LOOK_WIDTH, round(img.height * LOOK_WIDTH / img.width)))
    name = os.path.join(out, f"{int(round(t0 * 1000)):09d}.jpg")
    img.save(name, "JPEG", quality=85)
    say(type="frame", t0=round(t0, 2), t1=round(max(t1, t0), 2), at=round(t, 2), image=name, w=img.width, h=img.height)
    return 1


def look(path, out, every, alive, say, np):
    """One pass over a recording's picture: a look every `every` seconds (by its keyframes alone when they come often enough: nothing between them is decoded), and for
    each stretch where the picture stays the same, its LAST look kept as a JPEG in `out` (a slide as it stood when it was left: built up, not half-drawn).
    say(type="frame", t0, t1, at, image, w, h) per picture kept, say(type="state", stage="looking", at, seconds) as it goes; alive() False stops it.
    -> (looks, kept, "keyframes" or "frames"; None: no picture in it). Nothing here reads a picture: Core does, with this PC's OCR (core/uploads.py)."""
    import av
    os.makedirs(out, exist_ok=True)
    c = av.open(path)
    try:
        v = next((s for s in c.streams if s.type == "video" and not _cover(s)), None)
        if v is None:
            return 0, 0, None
        dur = float(c.duration / av.time_base) if c.duration else 0.0
        every = max(every, dur / LOOKS_MAX) if dur else every
        keys = []
        for p in c.demux(v):  # how often its keyframes come, from its first ones
            if p.pts is None:
                continue
            if p.is_keyframe:
                keys.append(float(p.pts * v.time_base))
            if len(keys) >= 40 or float(p.pts * v.time_base) > 300.0:
                break
        gaps_ = sorted(b - a for a, b in zip(keys, keys[1:]))
        by = "keyframes" if gaps_ and gaps_[len(gaps_) // 2] <= max(KEYFRAMES_OK_S, every) else "frames"
        c.seek(0)
        v.codec_context.skip_frame = "NONKEY" if by == "keyframes" else "DEFAULT"
        v.thread_type = "AUTO"
        ref, ref_t, held, looks, kept, next_at, told = None, 0.0, None, 0, 0, 0.0, time.monotonic()
        for packet in c.demux(v):
            if not alive():
                return looks, kept, by
            try:
                frames = packet.decode()
            except Exception:  # (a damaged stretch of the picture: its looks are missed, the ones after it aren't)
                continue
            for f in frames:
                if f.pts is None:
                    continue
                t = float(f.pts * v.time_base)
                if t < next_at:
                    continue
                next_at = t + every
                g = f.reformat(width=LOOK_SIZE[0], height=LOOK_SIZE[1], format="gray").to_ndarray().astype(np.int16)
                looks += 1
                if not dur and looks % LOOKS_MAX == 0:  # ponytail: no length stated, so no spacing up front: looks thin out as they pile up (each LOOKS_MAX doubles it)
                    every *= 2
                if ref is None:
                    ref, ref_t = g, t
                elif float((np.abs(g - ref) > LOOK_PIXEL).mean()) > LOOK_CHANGED:  # the picture changed: the stretch before it ends here
                    kept += _keep_look(held, ref_t, t, out, say)
                    ref, ref_t = g, t
                held = (t, f)
                if time.monotonic() - told >= STATE_EVERY_S:
                    told = time.monotonic()
                    say(type="state", stage="looking", at=round(t, 1), seconds=round(dur, 1))
        if held is not None:
            kept += _keep_look(held, ref_t, max(dur, held[0]), out, say)
        return looks, kept, by
    finally:
        c.close()


SENTENCE_GAP_S = 1.0                # a silence this long between two words ends the line: a pause, or the next person
SENTENCE_MAX_S = 18.0               # a sentence that never ends is cut after this long, at its next breath (SENTENCE_BREATH_S)
SENTENCE_BREATH_S = 0.25
SENTENCE_JOIN_S = 0.4               # "Okay. So let's start": a sentence of a word or two goes with the one right after it
_ENDS = (".", "?", "!", "।", "…", "。", "？", "！")
_NOT_AN_END = re.compile(r"(?:[A-Za-z]\.){1,4}|(?:mr|mrs|ms|dr|prof|sr|jr|st|vs|etc|no|inc|ltd|co)\.", re.I)  # "p.m.", "U.S.", "Dr."


def sentences(words):
    """Whisper's words ([(word, start, end, probability)], each word with its own leading space) -> [(text, confidence, None, start, end)], a sentence each: ended by its
    own full stop, by a silence of SENTENCE_GAP_S, or, when it never ends, at the next breath after SENTENCE_MAX_S. The confidence is the words' own, by their length."""
    out, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        gap = (nxt[1] - w[2]) if nxt else 0.0
        ended = w[0].rstrip().endswith(_ENDS) and not _NOT_AN_END.fullmatch(w[0].strip())
        if ended and len(cur) <= 2 and nxt is not None and gap < SENTENCE_JOIN_S:
            ended = False
        if nxt is None or ended or gap >= SENTENCE_GAP_S or (w[2] - cur[0][1] >= SENTENCE_MAX_S and gap >= SENTENCE_BREATH_S):
            n = sum(len(x[0]) for x in cur) or 1
            out.append(("".join(x[0] for x in cur).strip(), sum(len(x[0]) * x[3] for x in cur) / n, None, cur[0][1], cur[-1][2]))
            cur = []
    return out


def _sure(got):
    """How sure a timed reading is of the words it kept ([(words, confidence, …)]), by their length."""
    kept = [(len(g[0]), g[1]) for g in got if g[0]]
    n = sum(k for k, _ in kept)
    return sum(k * c for k, c in kept) / n if n else 0.0


# -- the engine (the voice environment's Python) ---------------------------------------------------------------------------------------------
OUT, LOCK = sys.stdout, threading.Lock()


def emit(**ev):
    with LOCK:
        try:
            OUT.write(json.dumps(ev) + "\n")
            OUT.flush()
        except (OSError, ValueError):  # Core closed its end: no one left to tell. The spool stays; recovery reads it
            leave()


class Source:
    """One thing being recorded: its capture, its VAD, its turns, and the journal that keeps the open turn on disk."""

    def __init__(self, eng, kind, device=None, wav=None):
        self.eng, self.kind, self.device, self.wav = eng, kind, device, wav
        self.vad = self.clean = None  # built once the engine's tools are (Engine._prepare): until then the audio waits in `held`, in order
        self.held = []
        self.timed = kind == FILE  # a recording: longer turns, given out a sentence at a time with their times; nothing journaled (the file is the record)
        self.turns = Turns(on=MOM_ON, off=MOM_OFF, start_s=eng.hear.START_S, **({"pause": FILE_PAUSE_S, "longest": FILE_MAX_S} if self.timed else {}))
        self.cap, self.level, self.state, self.words = None, -120.0, "off", None
        self.jf, self.jpath, self.jseq, self.wrote = None, None, None, 0
        self.last_text, self.last_lang, self.reading_file = "", None, False
        self.pos, self.marked, self.done = 0.0, 0.0, False  # a recording: how far it is decoded, where its silence last moved the checkpoint, its reader ended

    def start(self):
        if self.wav:
            if not self.reading_file:  # (a file waits through a pause by itself)
                self.reading_file = True
                threading.Thread(target=self._media if self.timed else self._file, name=f"minutes-{self.kind}", daemon=True).start()
            return
        self.cap = self.eng.audio.Capture(self.kind, self.chunk, self._said, device=self.device).start()

    def stop(self):
        if self.cap:
            self.cap.stop()
            self.cap = None

    def _said(self, state, words):
        self.state, self.words = state, words
        emit(type="source", source=self.kind, state=state, words=words)

    def _file(self):
        """A WAV (16 kHz mono 16-bit) in place of the device: the same turns and readings, as fast as they are read, or at the speed it plays with MONDAY_MINUTES_REALTIME=1."""
        import wave
        np = self.eng.np
        try:
            with wave.open(self.wav, "rb") as w:
                assert w.getframerate() == RATE and w.getnchannels() == 1 and w.getsampwidth() == 2, "16 kHz mono 16-bit"
                data = np.frombuffer(w.readframes(w.getnframes()), np.int16)
        except Exception as e:
            emit(type="error", message=f"The file didn't open: {e}")
            self.eng.source_done()
            return
        self._said("on", f"file {os.path.basename(self.wav)}")
        real = os.environ.get("MONDAY_MINUTES_REALTIME") == "1"
        start = time.monotonic()
        for k in range(0, len(data) - CHUNK + 1, CHUNK):
            if not self.eng.running:
                break
            while self.eng.paused and self.eng.running:
                time.sleep(0.02)
            if real:
                time.sleep(max(0.0, start + (k + CHUNK) / RATE - time.monotonic()))
            else:
                while len(self.eng.jobs) > 1:
                    time.sleep(0.005)
            self.chunk(data[k:k + CHUNK].astype(np.float32) / 32768.0, None, self.eng.t_base + k / RATE)
        self.close_turns()
        self.eng.source_done()

    def _media(self):
        """A recording in place of a device (docs/adr/0036): decoded as it is read, 16 kHz mono, never whole in memory; the meeting's clock is the file's own. Read from
        `start_at`, or only the stretches asked for (`ranges`: what failed, read again). A stretch FFmpeg can't decode is said with its times, and the reading goes on."""
        eng = self.eng
        try:
            info = media_info(self.wav)
        except MediaError as e:
            emit(type="error", message=str(e), fatal=True)
            self._end()
            return
        emit(type="media", **info)
        if not info["audio"]:
            self._said("none", "this recording has no sound in it")
            self._end()
            return
        eng.tools.wait(ENGINE_LOAD_S)  # (a file can wait for the VAD: held in memory instead, a long one would be there whole)
        self._said("on", f"file {info['name']}")
        try:
            for t0, t1 in (eng.ranges or [[eng.start_at, None]]):
                if not eng.running:
                    break
                self._span(float(t0 or 0.0), float(t1) if t1 is not None else None)
                self.close_turns()  # (a stretch's last turn ends with the stretch)
        except Exception as e:  # the file went away under the reading, or FFmpeg gave up on the rest of it: what is read is kept, the rest is said
            emit(type="failed", seq=eng.next_seq(), t0=round(self.pos, 2), t1=round(max(info.get("duration") or 0.0, self.pos), 2),
                 why=f"the recording couldn't be read past here: {str(e)[:140]}")
        self.close_turns()
        self._end()

    def _end(self):
        self.done = True
        self.eng.source_done()

    def _span(self, t0, t1):
        """One stretch of the recording, t0 to t1 (None: to its end), through the VAD and the turns a chunk at a time, each chunk at the file's own time."""
        import av
        eng, np = self.eng, self.eng.np
        self.pos = max(self.pos, t0)  # (a stretch that can't be read is said from here on, never from before the place this reading began)
        c = av.open(self.wav)
        try:
            a = next(s for s in c.streams if s.type == "audio")
            if t0 > 0.05:
                c.seek(int(max(0.0, t0 - FILE_SEEK_BACK_S) / a.time_base), stream=a, backward=True, any_frame=False)
            rs = av.AudioResampler(format="s16", layout="mono", rate=RATE)
            buf, pos, bad, last = np.zeros(0, np.float32), None, None, False  # pos: the file's time at buf[0]; bad: where FFmpeg stopped being able to decode

            def give(final=False):
                nonlocal buf, pos
                if final and len(buf) % CHUNK:
                    buf = np.concatenate([buf, np.zeros(CHUNK - len(buf) % CHUNK, np.float32)])  # (the last piece, filled with silence: none of it lost)
                while len(buf) >= CHUNK and eng.running:
                    while (eng.paused or len(eng.jobs) > 1) and eng.running:  # (never further ahead of the reader than a turn or two: memory stays flat however long the file)
                        time.sleep(0.01)
                    x, buf, pos = buf[:CHUNK], buf[CHUNK:], pos + CHUNK / RATE
                    self.pos = pos
                    self.chunk(x, None, pos)
                    if not self.turns.speaking and pos - self.marked >= FILE_MARK_S and not eng.jobs and not eng.reading:
                        self.marked = pos
                        eng.mark(pos - PREROLL_S - 0.2)  # silence, and nothing waiting to be read: everything before here is given out

            for packet in c.demux(a):
                if not eng.running or last:
                    break
                try:
                    frames = packet.decode()
                except Exception as e:  # FFmpeg can't decode this packet: the stretch is said once it is known how long it was
                    bad = bad or ((pos + len(buf) / RATE) if pos is not None else t0, str(e)[:120])
                    continue
                for f in frames:
                    at = float(f.pts * f.time_base) if f.pts is not None else None
                    if pos is None:
                        pos = at if at is not None else t0
                    elif at is not None and at - (pos + len(buf) / RATE) > 0.05:  # a hole in the recording's own clock
                        hole = at - (pos + len(buf) / RATE)
                        if hole > FILE_GAP_S:
                            give(final=True)
                            self.close_turns()
                            buf, pos = np.zeros(0, np.float32), at
                        else:
                            buf = np.concatenate([buf, np.zeros(int(hole * RATE), np.float32)])
                    if bad and at is not None:
                        emit(type="failed", seq=eng.next_seq(), t0=round(bad[0], 2), t1=round(at, 2), why=f"this part of the file is damaged: {bad[1]}")
                        bad = None
                    for out in rs.resample(f):
                        buf = np.concatenate([buf, out.to_ndarray().reshape(-1).astype(np.float32) / 32768.0])
                    if pos < t0:  # (before the place asked for: only there for the decoder to settle)
                        n = min(len(buf), int((t0 - pos) * RATE))
                        buf, pos = buf[n:], pos + n / RATE
                    if t1 is not None and pos + len(buf) / RATE >= t1:
                        buf, last = buf[:max(0, int((t1 - pos) * RATE))], True
                    give()
                    if last:
                        break
            if pos is not None and eng.running:
                if not last:
                    for out in rs.resample(None):
                        buf = np.concatenate([buf, out.to_ndarray().reshape(-1).astype(np.float32) / 32768.0])
                give(final=True)
            if bad:  # (it never decoded again: the failed stretch runs to the end asked for, or as far as the file says its sound goes)
                to = t1 if t1 is not None else (stated_end(c, a) or 0.0)
                emit(type="failed", seq=eng.next_seq(), t0=round(bad[0], 2), t1=round(max(self.pos, bad[0], to), 2), why=f"this part of the file is damaged: {bad[1]}")
            elif t1 is None and eng.running:
                stated = stated_end(c, a)
                if stated is not None and stated - self.pos > FILE_GAP_S:  # FFmpeg ended quietly, short of the sound track's own length: a file cut off after its index
                    emit(type="failed", seq=eng.next_seq(), t0=round(self.pos, 2), t1=round(stated, 2),
                         why="the file's sound stops here, before the end the file itself states: it is cut off or damaged")
        finally:
            c.close()

    def chunk(self, x, t=None, at=None):
        """On the capture's thread (or the file's)."""
        eng = self.eng
        if not eng.running or eng.paused:
            return
        peak = float(eng.np.abs(x).max())
        self.level = 20 * eng.np.log10(peak) if peak > 1e-6 else -120.0
        now = at if at is not None else eng.active(t)  # (its time is when it was heard, held or not)
        if self.vad is None:
            if not eng.tools.is_set():
                self.held.append((x, now))
                return
            self._ready()
        self._take(x, now)

    def _ready(self):
        """The tools are built: this source's own VAD and filter, then what was heard meanwhile, in order."""
        self.vad = self.eng.hear.Vad()
        self.clean = self.eng.audio.Cleaner(self.eng.np, suppress=False)  # the high-pass only: measured, a suppressor costs Whisper as many words as it saves (ADR-0032)
        held, self.held = self.held, []
        for x, now in held:
            self._take(x, now)

    def _take(self, x, now):
        eng = self.eng
        y = self.clean(x)
        peak = float(eng.np.abs(y).max())
        p = self.vad(y * min(10 ** (VAD_LIFT_DB / 20), max(1.0, 0.89 / peak)) if peak > 1e-6 else y)  # (only what the VAD hears is lifted: the turn keeps the audio as it came)
        was = self.turns.speaking
        closed = self.turns.feed(y, p, now)
        if self.turns.speaking and not closed and not self.timed:
            self._journal(y, was)
        for turn in closed:
            self._closed(turn, y)
        due = self.turns.partial_due()
        if due and not self.timed:  # (a recording has no words "still being said": nobody is waiting on them)
            eng.want_partial(self, due, self.turns.t0)

    def _journal(self, y, was):
        if not was or self.jf is None:
            self._open(self.turns.t0)
            for c in self.turns.buf:
                self._write(c)
            return
        self._write(y)

    def _open(self, t0):
        self.jseq = self.eng.next_seq()
        self.jpath = os.path.join(self.eng.spool, spool_name(self.jseq, self.kind, t0))
        self.jf, self.wrote = open(self.jpath, "wb"), 0

    def _write(self, c):
        self.jf.write((self.eng.np.clip(c, -1, 1) * 32767).astype(self.eng.np.int16).tobytes())
        self.wrote += 1
        if self.wrote % 16 == 0:  # every half second it is the operating system's: a crash of this process loses no more than that
            self.jf.flush()

    def _closed(self, turn, last=None):
        """A turn closed: its file finished (a monologue's carried part moves to the next file) and its reading queued, or both dropped when it held no speech."""
        t0, t1, chunks, voiced = turn
        if self.timed:  # a recording's turn: nothing on disk (the file is there to read again); its lines take their numbers as they are read
            if worth(turn):
                self.eng.queue({"seq": None, "path": None, "source": self, "t0": t0, "t1": t1, "chunks": chunks})
            return
        seq, path = self.jseq, self.jpath
        if self.jf is None:  # (closed on the chunk that opened it: nothing journaled yet)
            self._open(t0)
            seq, path = self.jseq, self.jpath
            for c in chunks:
                self._write(c)
        self.jf.flush()
        self.jf.truncate(len(chunks) * CHUNK * 2)
        self.jf.close()
        self.jf, self.jseq, self.jpath = None, None, None
        if self.turns.speaking:  # the carried rest of a monologue: a file of its own, this chunk included
            self._open(self.turns.t0)
            for c in self.turns.buf:
                self._write(c)
        if not worth(turn):
            self.eng.discard(seq, path, "too little speech")
            return
        self.eng.queue({"seq": seq, "path": path, "source": self, "t0": t0, "t1": t1, "chunks": chunks})

    def close_turns(self):
        if self.held and self.vad is None and self.eng.tools.wait(ENGINE_LOAD_S):  # (stopped before the tools were built: what was heard still counts)
            self._ready()
        for turn in self.turns.flush():
            self._closed(turn)


class Engine:
    def __init__(self):
        import numpy as np
        from . import audio, hear
        self.np, self.hear, self.audio = np, hear, audio
        self.jobs, self.partials, self.cv, self.reading = deque(), {}, threading.Condition(), False
        self.model, self.name, self.multilingual, self.voices, self.quick, self.loaded = None, None, True, None, None, threading.Event()
        self.running, self.paused, self.sources, self.spool, self.seq, self.t_base = False, False, {}, None, 0, 0.0
        self.t_start, self.paused_at, self.paused_total, self.lines = None, None, 0.0, 0
        self.language, self.candidates, self.done_sources, self.ending = None, [], 0, False
        self.cloud, self.cloud_rest, self.cloud_fails = False, 0.0, 0  # Google reads MOM's words (start's "cloud"); resting until; unanswered in a row
        self.lang_p = None  # Whisper's own probability of the language it last detected (_detect)
        from concurrent.futures import ThreadPoolExecutor
        self.pool = ThreadPoolExecutor(2, thread_name_prefix="minutes-cloud")  # (Google's reading beside Whisper's detection)
        self.ranges, self.start_at, self.mark_t, self.looking = None, 0.0, 0.0, False  # a recording: the stretches asked for, where its reading began, its checkpoint
        self.seq_lock = threading.Lock()
        # The devices open the moment "start" comes, before anything heavy: the VAD and the filter (onnxruntime, scipy: 120 MB, 1.2 s warm, far longer cold) are built
        # after, and the audio waits in memory meanwhile (Source.held). Built first on a cold PC they outlasted a 31 s MOM: Stop came before the microphone opened (2026-11-10).
        # Light like this (20 MB), Core keeps one engine waiting (Minutes.prewarm), so a click on Start records from the click.
        self.tools = threading.Event()
        import soxr  # noqa: F401  (the capture's resampler)
        threading.Thread(target=self._reader, name="minutes-reader", daemon=True).start()
        threading.Thread(target=self._ticker, name="minutes-state", daemon=True).start()

    def _prepare(self):
        """After the devices opened: the VAD and the filter (the held audio goes through them as soon as they are), then the model."""
        try:
            self.hear.Vad()
            self.audio.Cleaner(self.np, suppress=False)
        except Exception as e:
            emit(type="error", message=f"MOM's engine couldn't build its voice detector: {str(e)[:200]}", fatal=True)
        self.tools.set()
        self._load()

    def _load(self):
        """The model after capture has begun: a word said while it loads waits on disk, it isn't lost."""
        try:
            self.model, self.name, secs = self.hear.load_model(MODELS, threads=THREADS)
            self.multilingual = not self.name.endswith(".en")
            self.voices = self.audio.Voices(self.np)
            if not self.multilingual:
                self.language = "en"
            elif FILE not in self.sources and (self.hear.MODEL_DIR / f"whisper-{QUICK_MODEL}").exists():  # (a recording has no words "as they come": no quick model's memory)
                try:
                    self.quick = self.hear.load_model((QUICK_MODEL,), threads=THREADS)[0]
                except Exception as e:  # no memory for it: the words as they come are read by the careful model, when it is free
                    emit(type="log", text=f"minutes: no quick model: {str(e)[:120]}")
            emit(type="model", model=self.name, load_s=secs, speakers=self.voices.sess is not None, languages="every" if self.multilingual else "english")
        except Exception as e:
            emit(type="error", message=f"MOM's engine couldn't load its model: {str(e)[:200]}", fatal=True)
        self.loaded.set()

    # Core's commands
    def start(self, cmd):
        if self.running:
            return
        self.spool = cmd["spool"]
        os.makedirs(self.spool, exist_ok=True)
        self.lines, self.t_base = 0, float(cmd.get("t_base") or 0.0)
        self.language = str(cmd.get("language") or "").strip().lower() or None
        self.candidates = [str(c).lower() for c in (cmd.get("languages") or [])]
        self.cloud = bool(cmd.get("cloud"))
        self.seq = int(cmd.get("seq") or 0)
        self.t_start, self.paused, self.paused_at, self.paused_total, self.done_sources, self.ending = time.monotonic(), False, None, 0.0, 0, False
        self.ranges = [[float(a), float(b)] for a, b in (cmd.get("ranges") or [])] or None
        self.start_at = self.mark_t = float(cmd.get("start_at") or 0.0)
        self.running = True
        if FILE not in (cmd.get("sources") or []):  # (a recording journals nothing: it is read again from the file)
            self._leftovers()
        wavs, devices = cmd.get("wavs") or {}, cmd.get("devices") or {}
        self.sources = {k: Source(self, k, devices.get(k), wavs.get(k)) for k in cmd.get("sources") or []}
        for s in self.sources.values():
            s.start()
        threading.Thread(target=self._prepare, name="minutes-load", daemon=True).start()  # (after the devices: building competes for the disk and the CPU)
        if not self.sources:  # (only what was left in the spool: "Finish" after a crash)
            self.stop()

    def _leftovers(self):
        """Audio on disk from before a crash, its words never stored: read first."""
        got = sorted((p for p in (parse_spool(f) and f for f in glob.glob(os.path.join(self.spool, "*.pcm"))) if p), key=lambda f: parse_spool(f)[0])
        for f in got:
            seq, kind, t0 = parse_spool(f)
            self.seq = max(self.seq, seq)
            data = self.np.fromfile(f, self.np.int16)
            if len(data) < RATE // 4:
                self.discard(seq, f, "too short")
                continue
            x = data.astype(self.np.float32) / 32768.0
            src = type("Left", (), {"kind": kind, "last_text": "", "last_lang": None})()
            self.queue({"seq": seq, "path": f, "source": src, "t0": t0, "t1": t0 + len(x) / RATE, "chunks": [x]})
        if got:
            emit(type="log", text=f"minutes: {len(got)} turn(s) left in the spool are read first")

    def next_seq(self):
        with self.seq_lock:
            self.seq += 1
            return self.seq

    def active(self, t=None):
        """The meeting's clock: seconds recorded, paused time left out, carried over from an earlier part of this meeting."""
        now = time.monotonic() if t is None else t
        held = self.paused_total + ((now - self.paused_at) if self.paused_at else 0.0)
        return self.t_base + max(0.0, now - (self.t_start or now) - held)

    def pause(self):
        if not self.running or self.paused:
            return
        self.paused, self.paused_at = True, time.monotonic()
        for s in self.sources.values():
            if s.timed:  # (a recording's reader waits where it is: its own thread holds its turn)
                continue
            s.stop()  # (the devices close: nothing is heard while paused, and Windows' microphone light goes off)
            s.close_turns()
            emit(type="source", source=s.kind, state="paused", words=None)

    def resume(self):
        if not self.running or not self.paused:
            return
        self.paused_total += time.monotonic() - self.paused_at
        self.paused, self.paused_at = False, None
        for s in self.sources.values():
            s.start()

    def stop(self):
        self.looking = False
        if self.ending:
            return
        if self.running and any(s.timed and s.reading_file and not s.done for s in self.sources.values()):
            self.running = False  # a recording's reader ends at its next chunk, closes its own turn and comes back here (source_done): two threads never close one turn
            return
        self.ending, self.running = True, False  # the sources close; the reader ends when the turns before this are read
        for s in self.sources.values():
            if not s.timed:
                s.stop()
                s.close_turns()
        self.queue(None)

    def source_done(self):
        self.done_sources += 1
        if self.done_sources >= len(self.sources):
            self.stop()

    def discard(self, seq, path, why):
        try:
            if path:
                os.unlink(path)
        except OSError:
            pass
        emit(type="drop", seq=seq, why=why)

    def mark(self, t):
        """A recording is read and given out up to `t`: its checkpoint. Core keeps it, and a stop or a crash goes on from there (not said while only stretches are re-read)."""
        if self.ranges:
            return
        with self.seq_lock:
            if t <= self.mark_t:
                return
            self.mark_t = t
        emit(type="mark", t=round(t, 2))

    def file_pos(self):
        """How far a recording is decoded (its own clock), or None when this isn't one."""
        f = self.sources.get(FILE)
        return f.pos if f is not None else None

    def queue(self, job):
        with self.cv:
            self.jobs.append(job)
            self.cv.notify()

    def want_partial(self, source, chunks, t0):
        with self.cv:
            self.partials[source.kind] = (source, chunks, t0, source.jseq)
            self.cv.notify()

    # the reader (one thread: the turns in the order they closed; partials only when it is free)
    def _reader(self):
        while True:
            with self.cv:
                while not self.jobs and not self.partials:
                    self.cv.wait()
                partial = None if self.jobs else self.partials.pop(next(iter(self.partials)))
                job = self.jobs.popleft() if partial is None else None
                self.reading = partial is None and job is not None
            self.loaded.wait()  # (a model that couldn't load: nothing is read, and what is on disk stays there for a later "Finish")
            if partial is not None:
                try:
                    self._partial(*partial)
                except Exception as e:
                    emit(type="log", text=f"minutes: a partial wasn't read: {e!r}"[:200])
                continue
            if job is None:  # the end, after the turns before it are read
                self.reading = False
                self.partials.clear()
                at = self.file_pos()
                emit(type="end", seconds=round(at if at is not None else self.active(), 1) if self.t_start else 0, lines=self.lines)
                continue
            timed = getattr(job["source"], "timed", False)
            try:
                self._read(job)
            except Exception as e:
                if timed:  # a recording's turn: read once more, then its stretch is said as failed, with its times: nothing is skipped in silence
                    self._again(job, e)
                else:  # a live turn that fails to read stays on disk; the next one goes on
                    emit(type="log", text=f"minutes: a turn wasn't read: {e!r}"[:200])
            self.reading = False
            if timed:
                self.mark(turn_end(job))

    def _again(self, job, e):
        """A recording's turn that failed to read: once more (a moment without memory passes), then its stretch is said as failed, for the owner to have read again."""
        for _ in range(FILE_TRIES - 1):
            time.sleep(0.5)
            try:
                self._read(job)
                return
            except Exception as again:
                e = again
        emit(type="failed", seq=self.next_seq(), t0=round(job["t0"], 2), t1=round(job["t1"], 2), why=(str(e) or type(e).__name__)[:160])

    def _partial(self, source, chunks, t0, seq):
        if self.model is None:
            return
        audio = self.audio.loud(self.np.concatenate(chunks), self.np)
        lang = self.language or source.last_lang
        english = lang in (None, "en") and self.quick is not None
        if not english and self.jobs:  # (only the careful model reads this language: never ahead of a closed turn)
            return
        segs, _ = (self.quick if english else self.model).transcribe(audio, language="en" if english else lang, beam_size=1, vad_filter=False, condition_on_previous_text=False,
                                                                     without_timestamps=True, temperature=0.0)
        text, conf, _ = self.hear.trust(segs)
        if text and conf >= UNSURE and source.jseq == seq:  # (still the open turn: its final hasn't overtaken this)
            emit(type="partial", source=source.kind, seq=seq, t0=round(t0, 2), text=text[-300:])

    def _read(self, job):
        np = self.np
        source = job["source"]
        raw = np.concatenate(job["chunks"])
        if getattr(source, "timed", False):
            return self._read_timed(job, raw)
        if self.model is None:
            return
        parts = self._parts(raw)
        if len(parts) > 1 and not self._cloud_on():  # this PC alone: Whisper reads the whole turn once, with its word times, and each part takes its own words (a reading a
            return self._read_split(job, source, raw, parts)  # part cost 2-4 s each, and the bench read 33 s of a meeting in 119 s)
        for k, (a, b) in enumerate(parts):  # one line a voice (2026-11-29): people who answer each other without the pause that ends a turn were one line, one voice
            last = k == len(parts) - 1      # (the turn's own number goes to its last part: Core lets its spool file go once every part is stored)
            self._read_part(source, raw[int(a * RATE):int(b * RATE)], job["t0"] + a, job["t0"] + b, job["seq"] if last else self.next_seq(), job["path"] if last else None)

    def _cloud_on(self):
        return self.cloud and bool(self.hear.GOOGLE_KEY) and time.monotonic() >= self.cloud_rest

    def _read_split(self, job, source, raw, parts):
        """A turn of several voices read by Whisper alone: one careful reading with word times (its language checked as `_read_part` checks it), each word to the part
        its middle falls in, one line a part with that part's voice and confidence."""
        np = self.np
        audio = self.audio.loud(raw, np)
        known = self.language or source.last_lang
        lang = known or self._detect(audio, job["t0"])
        words, info = self._words(audio, lang, source)
        sure = lambda ws: sum(len(w[0]) * w[3] for w in ws) / max(1, sum(len(w[0]) for w in ws)) if ws else 0.0  # noqa: E731
        if known and not self.language and self.multilingual and sure(words) < LANG_RECHECK:
            other = self._detect(audio, job["t0"])
            if other and other != known:
                alt, alt_info = self._words(audio, other, source)
                if sure(alt) > sure(words):
                    words, info, lang = alt, alt_info, other
        lang = (getattr(info, "language", None) or lang or "en") if self.multilingual else "en"
        lang_p = float(getattr(info, "language_probability", 0) or 0)
        said = []
        for k, (a, b) in enumerate(parts):
            last = k == len(parts) - 1
            mine = [w for w in words if a <= (w[1] + w[2]) / 2 < b or (last and (w[1] + w[2]) / 2 >= b)]
            text, conf = "".join(w[0] for w in mine).strip(), sure(mine)
            seq, path = (job["seq"], job["path"]) if last else (self.next_seq(), None)
            if not text or conf < self.hear.DROP_CONFIDENCE:
                if path:
                    self.discard(seq, path, "too unsure" if text else "no words")
                continue
            said.append(text)
            self.lines += 1
            emit(type="line", seq=seq, source=source.kind, t0=round(job["t0"] + a, 2), t1=round(job["t0"] + b, 2), text=self.hear.tidy(text), lang=lang,
                 lang_p=round(lang_p, 2), confidence=round(conf, 3), voice=self.voices.of(raw[int(a * RATE):int(b * RATE)]) if self.voices else None)
        source.last_lang, source.last_text = lang, " ".join(said)[-200:] if said and sure(words) >= 0.6 else ""

    def _parts(self, raw):
        """Where the voice changes inside one turn -> [(start, end)] seconds into it, one a person (audio.changes over Voices.windows); the whole turn when it is one
        voice, too short to tell, or there is no speaker model. Measured 2026-11-29 (tests/bench): four people answering each other within 0.2-0.5 s came out as one
        speaker, 36 % of the speech right."""
        dur = len(raw) / RATE
        if self.voices is None or self.voices.sess is None or dur < 2 * self.audio.PART_MIN_S:
            return [(0.0, dur)]
        edges = [0.0]
        for c in self.audio.changes(self.voices.windows(raw), dur, self.np):
            c = self.audio.quietest(raw, c, self.np)  # (at a breath between the two, not through a word)
            if c - edges[-1] >= self.audio.PART_MIN_S / 2 and dur - c >= self.audio.PART_MIN_S / 2:
                edges.append(c)
        edges.append(dur)
        return list(zip(edges, edges[1:]))

    def _read_part(self, source, raw, t0, t1, seq, path):
        np, hear = self.np, self.hear
        audio = self.audio.loud(raw, np)
        heard = self._cloud(audio, t0, source)  # Google's recognizer first, when the owner's reader sends MOM's words off this PC (docs/adr/0044)
        least, said_in = 0.0, None
        if heard is not None and not heard[0]:  # Google heard no words in Gujarati or Hindi: Whisper reads it in the language found, and only a sure reading stands
            least, said_in, heard = GUESS_SURE, heard[1], None
        if heard is not None:
            text, lang, conf, lang_p = heard
            why = None
        else:
            known = self.language or said_in or source.last_lang  # a detection costs as much as a reading: the turn is read in the language this source was last speaking, and detected only when that doesn't fit
            lang = known or self._detect(audio, t0)
            text, conf, why, info = self._reading(audio, lang, source)
            if known and not self.language and not said_in and self.multilingual and conf < LANG_RECHECK:  # (said_in: just detected)
                other = self._detect(audio, t0)
                if other and other != known:
                    alt = self._reading(audio, other, source)
                    if alt[1] > conf:
                        text, conf, why, info, lang = *alt, other
            lang = (getattr(info, "language", None) or lang or "en") if self.multilingual else "en"
            lang_p = float(getattr(info, "language_probability", 0) or 0)
            if text and conf < least:
                text, why = "", "Google heard no words, and this PC's reading was too unsure"
        if not text:
            if path:
                self.discard(seq, path, why or "no words")
            return
        source.last_lang, source.last_text = lang, text if conf >= 0.6 else ""
        voice = self.voices.of(raw) if self.voices else None
        self.lines += 1
        emit(type="line", seq=seq, source=source.kind, t0=round(t0, 2), t1=round(t1, 2), text=hear.tidy(text), lang=lang,
             lang_p=round(lang_p, 2) if lang_p is not None else None, confidence=round(conf, 3), voice=voice, **({"by": "google"} if heard else {}))

    def _cloud(self, audio, t0, source):
        """One part read by Google's recognizer (the ear's own, hear.google_read) in the language it is in -> (words, language, confidence, how sure of the language),
        or None: the reader keeps MOM on this PC, no key, Google resting after failures, or no answer (Whisper reads it then). Measured 2026-11-29 on the bench's
        lang-words (tests/bench): Google's error per sentence 12 % for Gujarati, 14 % Hindi, 15 % English, Whisper small's 104 %, 46 %, 40 %. Which language: Whisper's
        detection is right for English and Hindi (100 %) but called 4 of 6 Gujarati sentences Hindi; Google's confidence can't tell them apart (it picked Gujarati for
        none); Google asked for Gujarati writes nothing for English and Hindi's own words for Hindi (meeting.gu_or_hi). So with both expected: Gujarati first."""
        if not self._cloud_on():
            return None
        both = self.language is None and {"gu", "hi"} <= set(self.candidates)
        indic = lambda lg: "gu" if both and lg in ("gu", "hi") else lg  # noqa: E731  (with both expected, Google's Gujarati reading tells the two apart)
        guess = indic(self.language or source.last_lang or ("gu" if both else (self.candidates[0] if self.candidates else "en")))
        ahead = self.pool.submit(self._ask_google, audio, guess)  # Google reads in the likely language while Whisper says which it is: one wait, not two
        self.lang_p = None
        lang = self.language or self._detect(audio, t0)  # (Whisper's detection: right for English and Hindi, 100 % on the bench; Gujarati it calls Hindi)
        if not lang and not self.candidates:  # no language expected ("any"): Whisper's own first choice, as its own reading would take
            lang, self.lang_p, _all = self.model.detect_language(audio)
        lang = lang or guess
        sure = self.lang_p
        asked = {guess: ahead.result()}
        want = indic(lang)
        gu = asked.get("gu")
        if want == "en" and both and gu and gu[0] and M.gu_or_hi(gu[0]) and (sure or 0.0) < EN_SURE:
            want = lang = "gu"  # (Whisper's doubtful "English" beside a Gujarati reading full of Gujarati or Hindi words: the words say which, below)
        if want not in asked:
            asked[want] = self._ask_google(audio, want)
        got = asked[want]
        if got is None:
            return None  # (Google didn't answer: Whisper on this PC reads it, and its own doubt rules say what stands)
        if not got[0]:  # Google answered and heard no words. English: Whisper reads it (it read the bench's English well, 13-31 % MER, where Google heard
            # nothing in half the parts of the bare room); Gujarati or Hindi: ("", the language) and Whisper's reading stands only from GUESS_SURE (_read_part)
            return None if lang == "en" else ("", lang, 0.0, sure)
        if want == "gu" and both:
            which = M.gu_or_hi(got[0]) or ("hi" if lang == "hi" else "gu")  # (no word that only one of them uses: Whisper's call between the two)
            if which == "hi":
                hi = self._ask_google(audio, "hi")
                return None if hi is None else (hi[0], "hi", hi[1], sure)
            return got[0], "gu", got[1], sure
        return got[0], lang, got[1], sure

    def _ask_google(self, audio, lang):
        """(words, confidence) from Google in `lang` ("" when it heard none), or None when it didn't answer: after CLOUD_FAILS in a row it rests CLOUD_REST_S."""
        text, conf, why = self.hear.google_read(audio, GOOGLE_CODES.get(lang, lang), sure=True, timeout=CLOUD_TIMEOUT_S)
        if text is None:
            self.cloud_fails += 1
            if self.cloud_fails >= CLOUD_FAILS:
                self.cloud_rest, self.cloud_fails = time.monotonic() + CLOUD_REST_S, 0
                emit(type="log", text=f"minutes: Google's recognizer didn't answer {CLOUD_FAILS} times ({why}): this PC reads for the next {CLOUD_REST_S // 60} minutes")
            return None
        self.cloud_fails = 0
        return text, float(conf) if isinstance(conf, (int, float)) else GOOGLE_SURE

    def _read_timed(self, job, raw):
        """A recording's turn (up to FILE_MAX_S): read once with Whisper's own times and given out a sentence at a time, each line with its place in the recording, its own
        voice and its own confidence. What Whisper wouldn't stand behind is said with its times ("unclear"), never written as words (the owner: "do not invent")."""
        np, source = self.np, job["source"]
        if self.model is None:
            raise RuntimeError("MOM's reader didn't load, so this part wasn't read")
        audio = self.audio.loud(raw, np)
        known = self.language or source.last_lang
        lang = known or self._detect(audio, job["t0"])
        got, info = self._timed(audio, lang, source)
        if known and not self.language and self.multilingual and _sure(got) < LANG_RECHECK:
            other = self._detect(audio, job["t0"])
            if other and other != known:
                alt, alt_info = self._timed(audio, other, source)
                if _sure(alt) > _sure(got):
                    got, info, lang = alt, alt_info, other
        lang = (getattr(info, "language", None) or lang or "en") if self.multilingual else "en"
        dur, said, told = len(raw) / RATE, [], 0
        for text, conf, why, start, end in got:
            a = job["t0"] + min(max(0.0, start), dur)
            b = job["t0"] + min(max(end, start + 0.2), dur)
            if not text:
                if why in UNCLEAR_WHY and b - a >= 0.4:
                    told += 1
                    emit(type="unclear", seq=self.next_seq(), t0=round(a, 2), t1=round(b, 2), why=why)
                continue
            piece = raw[int(max(0.0, start) * RATE):int(min(max(end, start + 0.2), dur) * RATE)]
            self.lines += 1
            said.append(text)
            emit(type="line", seq=self.next_seq(), source=source.kind, t0=round(a, 2), t1=round(max(b, a), 2), text=self.hear.tidy(text), lang=lang,
                 lang_p=round(float(getattr(info, "language_probability", 0) or 0), 2), confidence=round(conf, 3), voice=self.voices.of(piece) if self.voices else None)
        if not said and not told:
            emit(type="drop", seq=None, why="no words", t0=round(job["t0"], 2), t1=round(job["t1"], 2))
        source.last_lang, source.last_text = lang, " ".join(said)[-200:] if said and _sure(got) >= 0.6 else ""

    def _timed(self, audio, lang, source):
        """One careful reading with Whisper's own word times -> ([(words, confidence, why none, start, end)] in order, a sentence each, and Whisper's info). Each of
        Whisper's pieces is judged by itself first (hear.trust: a noise's "you" between two real sentences goes without taking them with it); the words of what is left
        are put back together as sentences (`sentences`), each with its own confidence. Measured 2026-11-15: word times cost a 26 s window 4.2 s, not 3.8."""
        words, info, gone = self._words(audio, lang, source, gone=True)
        said = [s if s[1] >= self.hear.DROP_CONFIDENCE else ("", 0.0, "too unsure", s[3], s[4]) for s in sentences(words)]
        return sorted(gone + said, key=lambda p: p[3]), info

    def _words(self, audio, lang, source, gone=False):
        """One careful reading with Whisper's own word times -> ([(word, start, end, probability)], Whisper's info[, the pieces it wouldn't stand behind as
        (words "", 0, why, start, end)]). Each of Whisper's pieces is judged by itself first (hear.trust)."""
        prompt = source.last_text[-200:] if source.last_text and lang and lang == source.last_lang else None
        segs, info = self.model.transcribe(audio, language=lang, beam_size=BEAM, vad_filter=False, condition_on_previous_text=False, without_timestamps=False,
                                           word_timestamps=True, initial_prompt=prompt)
        lost, words = [], []
        for g in segs:
            text, conf, why = self.hear.trust([g])
            if not text:
                lost.append(("", 0.0, why, float(g.start), float(g.end)))
                continue
            speech = 1.0 - float(g.no_speech_prob)
            ws = [(w.word, float(w.start), float(w.end), float(w.probability) * speech) for w in (g.words or []) if w.word.strip()]
            words += ws or [(" " + text, float(g.start), float(g.end), conf)]
        return (words, info, lost) if gone else (words, info)

    def _detect(self, audio, t0):
        """The turn's language, chosen among the ones expected here; None: Whisper's own choice."""
        if not self.multilingual:
            return "en"
        if not self.candidates:
            return None
        _best, _p, allp = self.model.detect_language(audio)
        lang = pick_language(allp, self.candidates)
        self.lang_p = dict(allp or []).get(lang) if lang else None  # (how sure Whisper itself is of it: what a line's lang_p says)
        if DEBUG:
            emit(type="log", text=f"minutes: {t0:.1f} s: languages {[(c, round(q, 2)) for c, q in sorted(allp or [], key=lambda x: -x[1])[:5]]} -> {lang}")
        return lang

    def _reading(self, audio, lang, source):
        """One careful reading -> (words, confidence, why none, Whisper's info). What this source just said carries names and sense over."""
        prompt = source.last_text[-200:] if source.last_text and lang and lang == source.last_lang else None
        segs, info = self.model.transcribe(audio, language=lang, beam_size=BEAM, vad_filter=False, condition_on_previous_text=False, without_timestamps=True, initial_prompt=prompt)
        text, conf, why = self.hear.trust(segs)
        return text, conf, why, info

    def frames(self, cmd):
        """A recording's pictures, looked through on a thread of their own (`look`); "frames_end" says what was kept, or why nothing could be."""
        self.looking = True

        def run():
            try:
                looks, kept, by = look(cmd["path"], cmd["out"], float(cmd.get("every") or LOOK_EVERY_S), lambda: self.looking, emit, self.np)
                emit(type="frames_end", looks=looks, kept=kept, by=by, stopped=not self.looking)
            except Exception as e:
                emit(type="frames_end", looks=0, kept=0, by=None, error=(str(e) or type(e).__name__)[:200])
            self.looking = False
        threading.Thread(target=run, name="minutes-frames", daemon=True).start()

    def _ticker(self):
        while True:
            time.sleep(STATE_EVERY_S)
            if self.running or self.jobs:
                behind = sum(j["t1"] - j["t0"] for j in list(self.jobs) if j)
                at = self.file_pos()
                emit(type="state", seconds=round(at if at is not None else self.active(), 1), levels={k: round(s.level, 1) for k, s in self.sources.items()}, queue=len(self.jobs),
                     behind_s=round(behind, 1), reading=self.reading, paused=self.paused, **({"read_to": round(self.mark_t, 1)} if at is not None else {}))


def serve():
    global OUT
    OUT, sys.stdout = sys.stdout, sys.stderr  # (stdout carries only the protocol: anything a library prints goes to stderr)
    try:
        eng = Engine()
    except Exception as e:
        emit(type="error", message=f"MOM's engine couldn't start: {str(e)[:200]}")
        return
    step_back()
    emit(type="ready")
    for line in sys.stdin:
        try:
            cmd = json.loads(line)
        except ValueError:
            continue
        op = cmd.get("op")
        if op == "start":
            eng.start(cmd)
            # the next command is read once the VAD and the filter are built: scipy's Fortran runtime, loaded by that thread, looks at the standard handles and
            # waits for good while a read on stdin is pending (Windows; it hung the engine for good, 2026-11-10). A stop meanwhile waits in the pipe.
            eng.tools.wait(ENGINE_LOAD_S)
        elif op == "pause":
            eng.pause()
        elif op == "resume":
            eng.resume()
        elif op == "stop":
            eng.stop()
        elif op == "frames":
            eng.frames(cmd)
        elif op == "exit":
            return
    leave()  # Core is gone: the spool stays for its recovery


# -- the Core side ----------------------------------------------------------------------------------------------------------------------
def _voice_python(python=None):
    """The voice environment's Python (the engine's: faster-whisper, PyAV) -> (its path, None), or (None, why it can't run)."""
    if python is None:
        from . import parts, stt
        from .desktop import named_python
        why = parts.missing("ear")  # (its model alone reads a meeting; the meetings' part adds every language and who spoke)
        if why:
            return None, why
        python = named_python(stt.VOICE_PYTHON)
    if not os.path.exists(python):
        return None, f"The ear's Python isn't installed ({python}): its environment holds faster-whisper."
    return python, None


def engine_env():
    """The engine's environment. Two of its settings keep Windows from promising the engine memory it never uses, which is what runs out first on this PC (measured
    2026-11-16 with Windows' own counters, docs/adr/0036): numpy's OpenBLAS holds about 30 MB a processor from its import (0.5 GB here) unless told one thread, and
    CTranslate2's Intel MKL packs every layer's weights into a 12 MB buffer it barely touches: Whisper small was promised 2.5 GB for the 0.65 GB it used, and a recording
    given with 2.9 GB free left this PC 0.5 GB. Without MKL (CTranslate2's own oneDNN path) it is 0.8 GB: the same recording, the same lines and speakers, read no slower.
    CT2_USE_MKL in the owner's own environment still decides."""
    return {**os.environ, "OPENBLAS_NUM_THREADS": "1", "CT2_USE_MKL": os.environ.get("CT2_USE_MKL", "0"), "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1",
            "HF_HUB_OFFLINE": "1"}


async def spawn_engine(python=None):
    """The engine started and ready for a command -> (its process, None), or (None, why not). One for a MOM being recorded, one for a recording being read."""
    python, why = _voice_python(python)
    if why:
        return None, why
    env = engine_env()
    root = str(Path(__file__).resolve().parent.parent)
    from .stt import START_FLAGS  # (on a full PC the start alone ran past ENGINE_LOAD_S below normal, 2026-12-26)
    proc = await asyncio.create_subprocess_exec(python, "-m", "core.minutes", cwd=root, env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                limit=2 ** 22, creationflags=START_FLAGS)
    try:
        line = await asyncio.wait_for(proc.stdout.readline(), ENGINE_LOAD_S)
        ev = json.loads(line) if line else {"message": f"it exited (code {await proc.wait()})"}
    except (asyncio.TimeoutError, ValueError) as e:
        ev = {"message": f"it didn't say it was ready within {ENGINE_LOAD_S} s" if isinstance(e, asyncio.TimeoutError) else "it said something unreadable"}
    except BaseException:  # (cancelled while it loaded: no engine is left running with nobody to stop it)
        if proc.returncode is None:
            proc.kill()
        raise
    if ev.get("type") != "ready":
        if proc.returncode is None:
            proc.kill()
        return None, ev.get("message") or "MOM's engine didn't start."
    return proc, None


async def probe_media(path, python=None, timeout=PROBE_S):
    """What a file holds, asked of the voice environment's Python (Core has no PyAV): `media_info`'s answer; MediaError, in plain words, when it isn't a recording."""
    python, why = _voice_python(python)
    if why:
        raise MediaError(why)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    proc = await asyncio.create_subprocess_exec(python, "-m", "core.minutes", "--probe", str(path), cwd=str(Path(__file__).resolve().parent.parent), env=env,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, creationflags=0x08000000 if sys.platform == "win32" else 0)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise MediaError("That file took too long to open.") from None
    try:
        info = json.loads(out.decode("utf-8", "replace").strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise MediaError("That file couldn't be looked at: the reader said nothing.") from None
    if info.get("error"):
        raise MediaError(info["error"])
    return info


FLOW_PASSED_S = 2.0      # Wispr Flow's words for a stretch go in once a microphone line begins this long after it (this PC's reading has passed it)
FLOW_LAST_WAIT_S = 10.0  # at the stop, the window's last collection of Flow's words is waited for this long (its box takes up to flow.WAIT_S)


async def reread_speakers(db, mid):
    """Who said what, read again over the whole meeting once it is in (meeting.who_is_who, docs/adr/0043), the grouping off Core's loop; then a line too short to
    carry a voice goes with its nearer neighbour (settle_speakers). The same for a recorded meeting and a recording. -> how many lines changed speaker."""
    rows, voices = M.voiced_lines(db, mid)
    moved = M.relabel(db, mid, rows, M.guard(rows, voices, await asyncio.to_thread(M.who_is_who, voices))) if len(rows) >= M.RECLUSTER_MIN else 0
    M.settle_speakers(db, mid)
    if moved:
        print(time.strftime("%H:%M:%S"), f"minutes: who said what read again over {len(rows)} lines of {mid}: {moved} changed speaker, "
                                         f"{len(M.speakers(db, mid))} speaker(s)", flush=True)
    return moved


async def take_notes(core, mid, stage="notes", timeout=NOTES_TIMEOUT_S):
    """One round of notes for a meeting, from what it hasn't read yet (its new lines, and what its pictures showed meanwhile): a model proposes, core/meeting.py keeps what
    stands up (`ground`). The same for a meeting being recorded and for a recording being read (docs/adr/0036: one way of understanding a meeting).
    -> (state, added, updated, the model's name, the window, the last row it covers); state: "none" (nothing new), "read", "no_model" (none answered), "unreadable" (an
    answer that wasn't the notes' JSON). After "no_model" or "unreadable" the caller tries again, or passes the window over (`pass_over`)."""
    db = core.db
    m = M.get(db, mid)
    prompt, window, upto = M.extract_prompt(db, mid, (m or {}).get("extracted_to") or 0)  # (upto: the last row read, by when it was stored)
    if not prompt:
        return "none", 0, 0, None, window, upto
    answer, by = await core.meeting_think(stage, M.EXTRACT_SYSTEM, prompt, timeout=timeout, check=lambda t: M.notes_usable(t, window))
    parsed = M.parse_json(answer) if answer else None
    if parsed is None:  # (what the plainest sentences say is kept even when no model reads them: M.propose, through the same `ground`)
        M.merge(db, mid, {"add": M.propose(window)}, window, by=2)
        return ("unreadable" if answer else "no_model"), 0, 0, None, window, upto
    added, updated = M.merge(db, mid, parsed, window)
    more, filled = M.merge(db, mid, {"add": M.propose(window)}, window, by=2)  # after the model's own: a repeat only fills what it left empty
    M.touch(db, mid, extracted_to=upto, notes_by=by)
    return "read", added + more, updated + filled, by, window, upto


def pass_over(db, mid, window, upto):
    """A window no model could read is passed over: its lines stay in the transcript, and the document's model reads them again."""
    M.touch(db, mid, extracted_to=upto)
    M.noted(db, window)


async def compose(core, mid, seconds=None, timeout=SUMMARY_TIMEOUT_S):
    """The document, from what is stored (core/meeting.py render): its lists are the notes as grounded; its head (objective, summary, agenda, discussion) is a model's, kept
    only where the record carries it (M.check_head: a sentence whose figures or names aren't in the transcript is left out), or absent when no model answered, and then
    the document says so. The same for a recorded meeting and a recording. -> (the document, its head or None, the model's name or None)."""
    db = core.db
    rows, shown = M.segments(db, mid), M.visuals(db, mid)
    head, by = None, None
    if rows or any(v.get("words") for v in shown):
        answer, by = await core.meeting_think("final", M.FINAL_SYSTEM, M.final_prompt(db, mid), timeout=timeout)
        head, _ = M.check_head(M.parse_json(answer) if answer else None, M.evidence(db, mid))
    m = M.get(db, mid)
    doc = M.render(m if seconds is None else {**m, "seconds": seconds}, M.speakers(db, mid), M.items(db, mid), rows, head, by if head else None, shown, M.gaps(db, mid))
    return doc, head, (by if head else None)


class Minutes:
    """MOM as Core drives it. `meeting` is the open one's id. status() is what every surface shows; nothing else is reported."""

    def __init__(self, core, python=None, warm=False):
        self.core, self.python, self.warm = core, python, warm  # warm: one engine kept waiting (20 MB), so Start records from the click (Monday's own)
        self.proc = self.reader = self.notes_task = self.finish_task = self.warming = None
        self.meeting, self.state, self.note = None, "idle", None
        self.rows, self.tick, self.partial, self.sources = [], {}, {}, {}
        self.started, self.error, self.last_done = None, None, None
        self.model, self.speaker_model = None, False
        self.every_language, self.langs, self.expected = True, {}, []
        self.ended_ev, self.last_voice, self.seconds, self.wavs = None, {}, 0.0, None
        self.respawns, self.notes_fails, self.notes_state, self.cancel_start = 0, 0, None, False
        self.silent_since, self.silent_said = 0.0, False  # the recording's second when something was last said; its silence told already (_silence)
        self.devices, self.mic_said = {}, False  # (mic_said: its microphone muted in Windows, told already)
        self.clock_at, self.flow_pending, self.flow_open, self.flow_closed = None, [], False, None  # Wispr Flow reading the microphone (docs/adr/0043)
        self.wanted, self.opened, self.drops = [], set(), 0  # this recording's sources, the ones that opened, the turns that weren't words: why a MOM came out empty

    @property
    def on(self):
        return self.state in ("starting", "recording", "paused")

    def _spool(self, mid):
        return Path(self.core.db.path).parent / "meetings" / mid / "spool"

    def status(self):
        db, mid = self.core.db, self.meeting or self.last_done
        m = M.get(db, mid) if mid else None
        lines = db.one("SELECT COUNT(*) AS n FROM meeting_segments WHERE meeting_id=? AND status='final'", mid)["n"] if mid else 0
        notes, who = {}, []
        if mid and self.state != "idle":
            for k in ("decision", "action", "point", "topic", "question", "risk"):
                rows = M.items(db, mid, k)
                notes[k] = {"count": len(rows), "shown": [{"id": r["id"], "text": r["text"], "owner": r.get("owner"), "due": r.get("due"), "done": bool(r.get("done_at"))} for r in rows[-NOTES_SHOWN:]]}
            who = [{"id": s["id"], "name": s.get("name") or s["label"], "source": s.get("source"), "turns": s.get("turns")} for s in M.speakers(db, mid)]
        shown = [{k: r.get(k) for k in ("t0", "text", "speaker", "source", "lang", "confidence")} for r in self.rows[-SHOWN:]] if self.state != "idle" or self.rows else []
        lv, srcs = self.tick.get("levels") or {}, dict(self.sources)
        if srcs.get("mic") and self.mic_off():
            srcs["mic"] = {**srcs["mic"], "state": "silent", "words": "muted in Windows, so it hears nothing"}
        return {"on": self.on, "state": self.state, "paused": self.state == "paused", "meeting": mid if m else None, "status": (m or {}).get("status"), "note": self.note["id"] if self.note else (m or {}).get("note_id"),
                "title": (m or {}).get("title") or (self.note or {}).get("title"), "seconds": self.seconds if self.on or self.state != "idle" else ((m or {}).get("seconds") or 0),
                "lines": lines, "shown": shown, "partial": dict(self.partial) if self.on else {}, "level_db": max(lv.values()) if lv else None, "levels": lv,
                "reading": bool(self.tick.get("reading")), "behind_s": self.tick.get("behind_s") or 0, "queue": self.tick.get("queue") or 0, "sources": srcs,
                "speakers": self.speaker_model, "who": who, "notes": notes, "notes_by": (m or {}).get("notes_by"), "notes_state": self.notes_state, "model": self.model, "error": self.error,
                "record_from": self.setting("minutes_sources") or "both", "reader": self.setting("minutes_reader") or "flow", "waiting": [{k: r[k] for k in ("id", "title", "status", "error")} for r in db.all(
                    "SELECT id, title, status, error FROM meetings WHERE status IN ('interrupted','incomplete') AND origin='live' ORDER BY started_at DESC LIMIT 3")],
                "every_language": self.every_language, "expected": self.expected, "languages": sorted(self.langs, key=self.langs.get, reverse=True),
                "language": lang_name(self.rows[-1]["lang"]) if self.rows and self.rows[-1].get("lang") else None}

    def _emit(self, **extra):
        """MINUTES: live while it records (the lines, the words still being said, the notes); the start and the end are kept in the event log, without a meeting's words."""
        keep = "done" in extra or "started" in extra
        st = self.status()
        if keep:
            st = {k: st.get(k) for k in ("on", "state", "paused", "meeting", "status", "note", "title", "seconds", "lines", "error", "reader",
                                         "record_from")}  # (reader and record_from: the
            # window starts Wispr Flow on the start event only when the owner chose it and the MOM records the microphone, flow.MomReader)
        self.core.emit("MINUTES", {"state": st, **extra}, persist=keep)

    # -- start ----------------------------------------------------------------------------------------------------------------------------
    def setting(self, key, env=None):
        try:
            v = self.core.db.setting(key, None)
        except Exception:
            v = None
        return v if v not in (None, "") else (os.environ.get(env) if env else None)

    def _language(self):
        """A language pinned for MOM (the setting `minutes_language`, else MONDAY_MINUTES_LANGUAGE), or None: each turn in its own."""
        v = str(self.setting("minutes_language", "MONDAY_MINUTES_LANGUAGE") or "").strip().lower()
        return None if v in ("", "auto", "any", "every") else v

    def _languages(self):
        return candidates_of(self.setting("minutes_languages", "MONDAY_MINUTES_LANGUAGES"), pc_languages())

    async def _spawn(self):
        """The engine running and ready -> None, or why not."""
        self.proc, why = await spawn_engine(self.python)
        return why

    def _alive(self):
        return self.proc is not None and self.proc.returncode is None

    async def _engine(self):
        """The engine to record with: the one kept waiting when it is up (a click on Start opens the devices at once: the owner, 2026-11-10, "if I'm speaking when
        I click on it … it isn't"), else one started now. -> None, or why not."""
        if self.warming is not None and not self.warming.done():
            await asyncio.wait({self.warming})
        return None if self._alive() else await self._spawn()

    async def prewarm(self):
        """An engine started ahead and kept waiting (no device open, no model loaded: 20 MB), when Monday asks for one (warm) and none is running."""
        if not self.warm or self._alive() or self.state != "idle" or (self.warming is not None and not self.warming.done()):
            return
        self.warming = asyncio.ensure_future(self._spawn())
        why = await self.warming
        if why:
            print(time.strftime("%H:%M:%S"), f"minutes: no engine kept waiting ({why}); Start starts one", flush=True)

    async def start(self, source="desktop", wav=None, sources=None, title=None, resume=None, devices=None):
        """-> {"ok", "meeting", "note", "title"} or {"ok": False, "why"}. Only ever from the owner's press or words (never by itself: `recover` doesn't call this).
        wav: a file in place of the microphone (a check), or {"mic": path, "system": path}. resume: the id of an interrupted or finished meeting to record more of."""
        from . import notes
        if self.on or self.state in ("stopping", "processing"):
            return {"ok": False, "why": "A MOM is being recorded already." if self.on else "The last MOM is still being written.", "note": self.note["id"] if self.note else None}
        if self.state == "idle":
            self.state = "starting"
        self.cancel_start = False
        self.error, self.notes_state, self.tick, self.partial, self.sources, self.rows, self.langs = None, None, {}, {}, {}, [], {}
        self.wanted, self.opened, self.drops = [], set(), 0
        self._emit()  # ("Starting": every surface says so until a device has opened, never "Recording" before it)
        self._room(True)
        why = await self._engine()
        if why or self.cancel_start:  # (failed, or the owner pressed Stop while it was starting: nothing is recorded)
            if self.proc and self.proc.returncode is None:
                self.proc.kill()
            self.state, self.error, self.proc = "idle", why, None
            self._emit()
            self._room(False)
            asyncio.ensure_future(self.prewarm())
            return {"ok": False, "why": why or "Stopped before it began: nothing was recorded."}
        db = self.core.db
        wanted = sources_of(sources if sources is not None else (self.setting("minutes_sources") or "both"))
        self.wavs = {"mic": str(wav)} if isinstance(wav, (str, Path)) else (wav or None)
        if self.wavs:
            wanted = list(self.wavs)
        self.devices = devices or self.setting("minutes_devices") or {}
        self.expected = self._languages() if not self._language() else []
        if resume:
            m = M.get(db, resume)
            if not m:
                self.state = "idle"
                return {"ok": False, "why": "That MOM isn't there any more."}
            wanted = sources_of(sources) if sources is not None else (m.get("sources") or wanted)
            mid, self.seconds = m["id"], float(m.get("seconds") or 0.0)
            self.note = notes.get(db, m["note_id"]) if m.get("note_id") else None
            self.note = self.note if self.note and not self.note.get("deleted_at") else None
            M.touch(db, mid, status="recording", error=None, sources=wanted, ended_at=None)
            self.rows = M.segments(db, mid)[-RECENT:]
        else:
            t = " ".join(str(title or "").split())[:M.TITLE_MAX] or when_title()
            self.note = notes.create(db, title=t, body=head(t, True, self.expected), tags=(NOTE_TAG,), source="monday")
            mid = M.create(db, t, wanted, note=self.note["id"], devices=self.devices)["id"]
            M.touch(db, mid, note_hash=note_hash(self.note["body"]))
            self.seconds = 0.0
        self.meeting, self.started, self.last_voice, self.respawns, self.notes_fails = mid, time.time(), {}, 0, 0
        self.clock_at, self.flow_pending, self.flow_open, self.flow_closed = None, [], False, asyncio.Event()
        self.wanted, self.mic_said = list(wanted), False
        self.silent_since, self.silent_said = self.seconds, False
        self._protect(mid)
        self._clear_stored(mid)
        self.ended_ev = asyncio.Event()
        await self._begin(mid, wanted)
        self.state = "recording"
        if self.note:
            self.core.emit("NOTE_CHANGED", {"id": self.note["id"], "op": "create", "updated_at": self.note["updated_at"], "by": "monday"})
        self.notes_task = asyncio.ensure_future(self._notes_loop(mid))
        self._emit(started=True)
        return {"ok": True, "meeting": mid, "note": self.note["id"] if self.note else None, "title": (M.get(db, mid) or {}).get("title"), "sources": wanted, "speakers": self.speaker_model}

    async def _begin(self, mid, wanted):
        """Tell the running engine to record this meeting from where it got to."""
        db = self.core.db  # (no list of names to expect: the ear's is apps and agents, and a meeting's "Good" came back "Claude" with it, 2026-11-07)
        self._send({"op": "start", "meeting": mid, "spool": str(self._spool(mid)), "seq": M.next_seq(db, mid), "t_base": self.seconds, "sources": wanted, "devices": self.devices,
                    "language": self._language(), "languages": self.expected, "wavs": self.wavs, "cloud": cloud_words(self.setting("minutes_reader"))})
        self.reader = asyncio.ensure_future(self._read(self.proc, mid, wanted))

    def _protect(self, mid):
        """The folder that briefly holds audio: this Windows user only (the rest of data/ is as Windows made it)."""
        folder = self._spool(mid)
        folder.mkdir(parents=True, exist_ok=True)
        if sys.platform != "win32":
            return
        import subprocess
        try:
            top = str(Path(self.core.db.path).parent / "meetings")
            user = os.environ.get("USERNAME") or ""
            if user and not os.path.exists(os.path.join(top, ".private")):
                subprocess.run(["icacls", top, "/inheritance:r", "/grant:r", f"{user}:(OI)(CI)F", "/grant:r", "SYSTEM:(OI)(CI)F"], capture_output=True, timeout=10,
                               creationflags=0x08000000)
                Path(top, ".private").write_text("only this Windows user\n", encoding="utf-8")
        except (OSError, subprocess.SubprocessError) as e:
            print(time.strftime("%H:%M:%S"), f"minutes: the spool folder keeps Windows' default permissions: {e!r}"[:200], flush=True)

    def _clear_stored(self, mid):
        """Spool files whose words reached the database before a crash let go of them."""
        folder = self._spool(mid)
        stored = {r["seq"] for r in self.core.db.all("SELECT seq FROM meeting_segments WHERE meeting_id=?", mid)}
        for f in glob.glob(str(folder / "*.pcm")):
            p = parse_spool(f)
            if p and p[0] in stored:
                self._unspool(f)

    @staticmethod
    def _unspool(path):
        try:
            os.unlink(path)
        except OSError:
            pass

    def _send(self, cmd):
        try:
            self.proc.stdin.write((json.dumps(cmd) + "\n").encode())
        except (AttributeError, OSError, RuntimeError):
            pass

    # -- the engine's words --------------------------------------------------------------------------------------------------------------------
    async def _read(self, proc, mid, wanted):
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            try:
                self._on(ev, mid)
            except Exception as e:  # one bad event never ends a meeting; the log says which kind
                print(time.strftime("%H:%M:%S"), f"minutes: an event wasn't handled ({ev.get('type')}): {e!r}"[:200], flush=True)
        code = await proc.wait()
        if self.meeting == mid and self.state in ("recording", "paused"):  # it died under a live meeting: started again, the same meeting, what it had on disk read first
            await self._revive(mid, wanted, code)
        elif self.ended_ev is not None:
            self.ended_ev.set()

    async def _revive(self, mid, wanted, code):
        """The engine died under a live meeting: started again, the same meeting, as it is NOW (a pause or a stop the owner pressed meanwhile counts)."""
        print(time.strftime("%H:%M:%S"), f"minutes: the engine exited (code {code}) during a recording", flush=True)
        live = lambda: self.meeting == mid and self.state in ("recording", "paused")  # noqa: E731
        while self.respawns < len(RESPAWN_S):
            wait = RESPAWN_S[self.respawns]
            self.respawns += 1
            self.error = "MOM's engine stopped; it is starting again. Nothing already written is lost."
            self._emit()
            await asyncio.sleep(wait)
            if not live():
                if self.ended_ev is not None:
                    self.ended_ev.set()  # (a stop came meanwhile: there is nothing left to read, the write-up goes on)
                return
            why = await self._spawn()
            if not why:
                if not live():  # (stopped while it started: it records nothing)
                    if self.proc and self.proc.returncode is None:
                        self.proc.kill()
                    if self.ended_ev is not None:
                        self.ended_ev.set()
                    return
                self.error = None
                await self._begin(mid, wanted)
                if self.state == "paused":
                    self._send({"op": "pause"})
                self._emit()
                return
        M.touch(self.core.db, mid, status="interrupted", seconds=self.seconds, error="MOM's engine kept stopping.")
        self.state, self.last_done, self.meeting, self.error = "idle", mid, None, "The recording ended: press Resume or Finish. MOM's engine kept stopping; everything written so far is kept."
        if self.notes_task:
            self.notes_task.cancel()
        self._emit(done=False, interrupted=True)

    def _on(self, ev, mid):
        t = ev.get("type")
        if t in ("line", "partial"):
            self.silent_since, self.silent_said = self.seconds, False
        if t == "line":
            self._line(ev, mid)
        elif t == "partial":
            self.partial[ev.get("source") or "mic"] = {"text": ev.get("text"), "t0": ev.get("t0"), "seq": ev.get("seq")}
            self._emit()
        elif t == "state":
            self.tick = ev
            self.seconds = float(ev.get("seconds") or self.seconds)
            self.clock_at = (time.time(), self.seconds)  # (the wall's time against the meeting's: Wispr Flow's stretches come in wall time)
            self._emit()
        elif t == "source":
            k = ev.get("source")
            self.sources[k] = {"state": ev.get("state"), "words": ev.get("words"), "label": SOURCE_WORDS.get(k, k)}
            if ev.get("state") == "on":
                self.opened.add(k)
            if ev.get("state") in ("lost", "silent"):
                print(time.strftime("%H:%M:%S"), f"minutes: {k}: {ev.get('words')}", flush=True)
            self._emit()
        elif t == "drop":
            self.drops += 1
            self._unspool_seq(mid, ev.get("seq"))
        elif t == "model":
            self.model, self.speaker_model, self.every_language = ev.get("model"), bool(ev.get("speakers")), ev.get("languages", "every") != "english"
            M.touch(self.core.db, mid, model=self.model)
            self._emit()
        elif t == "error":
            self.error = ev.get("message")
            print(time.strftime("%H:%M:%S"), f"minutes: {self.error}", flush=True)
            self._emit()
        elif t == "log":
            print(time.strftime("%H:%M:%S"), ev.get("text"), flush=True)
        elif t == "end":
            self.seconds = float(ev.get("seconds") or self.seconds)
            if self.ended_ev is not None:
                self.ended_ev.set()

    def _unspool_seq(self, mid, seq):
        for f in glob.glob(str(self._spool(mid) / f"{int(seq or 0):07d}-*.pcm")):
            self._unspool(f)

    def _line(self, ev, mid):
        """One finalized line: stored now, then its spool file goes. The speakers heard again by the microphone are dropped (the loopback has the clean copy)."""
        from . import notes
        db = self.core.db
        recent = [(r.get("source"), r.get("t0") or 0.0, r.get("text")) for r in self.rows[-12:]]
        text, source, t0, t1 = ev.get("text") or "", ev.get("source") or "mic", float(ev.get("t0") or 0), float(ev.get("t1") or 0)
        self.partial.pop(source, None)
        if M.is_echo(text, source, t0, recent):
            self._unspool_seq(mid, ev.get("seq"))
            return
        twin = M.echo_of(text, source, t0, recent)
        if source == "system" and twin is not None:  # the microphone's copy came first: this clean one replaces it
            old = self.rows[-12:][twin]
            if old.get("id"):
                db.update("meeting_segments", "id", old["id"], status="removed")
                self.rows = [r for r in self.rows if r.get("id") != old["id"]]
        if source == "mic" and self._control(text):  # "Monday, stop the MOM": an order, not the meeting's words
            self._unspool_seq(mid, ev.get("seq"))
            return
        if M.covered(db, mid, t0, t1, share=0.9, source=source):  # (a turn's parts read again after a crash, under new numbers: each part stored once)
            self._unspool_seq(mid, ev.get("seq"))
            return
        m = M.get(db, mid)
        modes = m.get("sources") or []
        voiceprint = db.setting("my_voiceprint", None)
        sp = M.assign_speaker(db, mid, source, ev.get("voice"), t0, t1, modes, voiceprint, self.last_voice)
        self.last_voice[source] = (sp["id"], t1)
        row = M.add_segment(db, mid, ev, speaker_id=sp["id"])
        self._unspool_seq(mid, ev.get("seq"))
        if row is None:
            return  # (it was stored before a crash)
        if source == "mic" and self.flow_pending:
            self._apply_flow(mid, upto=t0)
        name = sp.get("name") or sp["label"]
        full = {**row, "speaker": name}
        lang = row.get("lang")
        prev = self.rows[-1].get("lang") if self.rows else None
        self.rows.append(full)
        self.rows = self.rows[-RECENT:]
        if lang:
            self.langs[lang] = self.langs.get(lang, 0) + 1
        if self.note:
            try:
                mine = self._note_mine(mid)
                self.note = notes.append(db, self.note["id"], md_line(full, lang_name(lang) if lang and prev and prev != lang else None), source="monday")
                if mine:
                    M.touch(db, mid, note_hash=note_hash(self.note["body"]))
            except Exception as e:
                print(time.strftime("%H:%M:%S"), f"minutes: the note wasn't written: {e!r}"[:200], flush=True)
        self._emit(line={k: full.get(k) for k in ("id", "seq", "t0", "t1", "text", "speaker", "source", "lang", "confidence")})

    def _control(self, text):
        """The owner's words to MOM itself, heard by the microphone while it records (the ear stands down meanwhile): "Monday, stop the MOM", "Monday, pause the MOM"…"""
        from . import router
        try:
            rest = router.wake_rest(text, self.core.name)
        except Exception:
            return False
        two = router.two_parts(rest.strip()) if rest else None  # ("Monday, stop the MOM and mail it to Asha" did nothing and said nothing, 2026-12-28)
        cmd = router.minutes_cmd((two[0] if two else rest).strip().rstrip(".!?")) if rest else None
        if not cmd or cmd.get("op") not in ("stop", "pause", "resume"):
            return False
        asyncio.ensure_future(self.control(cmd["op"]))
        if two:  # (only the order to MOM itself is taken from a room that is being recorded)
            self.core.reply(f"I did the first part. For “{two[1]}”, say it to me once more.", meta={"quiet": True})
        return True

    # -- pause, resume, stop ---------------------------------------------------------------------------------------------------------------------
    async def control(self, op):
        return await {"pause": self.pause, "resume": self.resume_, "stop": self.stop}[op]()

    async def pause(self):
        if self.state != "recording":
            return {"ok": False, "why": "No MOM is recording right now."}
        self.state = "paused"
        self.partial = {}
        self._send({"op": "pause"})
        M.touch(self.core.db, self.meeting, status="paused", seconds=self.seconds)
        self._emit()
        return {"ok": True}

    async def resume_(self):
        if self.state != "paused":
            return {"ok": False, "why": "No MOM is paused right now."}
        self.state = "recording"
        self._send({"op": "resume"})
        M.touch(self.core.db, self.meeting, status="recording")
        self._emit()
        return {"ok": True}

    async def stop(self, source="desktop"):
        """Stop recording: the answer comes at once and the rest goes on behind it (the turns still being read, the notes caught up, the document written), each step said by a
        MINUTES event. -> {"ok", "meeting", "processing": True} or {"ok": False, "why"}."""
        if self.state == "starting":  # (Stop pressed while it comes up: it stops there, recording nothing)
            self.cancel_start = True
            return {"ok": True, "meeting": None, "processing": False, "title": None, "note": None, "lines": 0}
        if not self.on or not self.meeting:
            return {"ok": False, "why": "No MOM is being recorded right now.", "note": self.note["id"] if self.note else None}
        mid = self.meeting
        self.state = "stopping"
        self.partial = {}
        self._send({"op": "stop"})
        M.touch(self.core.db, mid, status="processing", seconds=self.seconds)
        self._emit()
        self.finish_task = asyncio.ensure_future(self._after_stop(mid))
        return {"ok": True, "meeting": mid, "processing": True, "title": (M.get(self.core.db, mid) or {}).get("title"), "note": self.note["id"] if self.note else None,
                "lines": self.core.db.one("SELECT COUNT(*) AS n FROM meeting_segments WHERE meeting_id=? AND status='final'", mid)["n"]}

    async def _after_stop(self, mid):
        try:
            await asyncio.wait_for(self.ended_ev.wait(), STOP_DRAIN_S)
        except asyncio.TimeoutError:
            print(time.strftime("%H:%M:%S"), "minutes: the engine didn't finish reading in time; what is left stays in the spool", flush=True)
        self._send({"op": "exit"})
        try:
            if self.proc and self.proc.stdin and not self.proc.stdin.is_closing():
                self.proc.stdin.close()
            await asyncio.wait_for(self.proc.wait(), 5)
        except (asyncio.TimeoutError, OSError, AttributeError):
            if self.proc and self.proc.returncode is None:
                self.proc.kill()
        self._room(False)  # (its memory is free now: Monday's ear and voice come back before the write-up, which can take minutes)
        if self.notes_task:
            self.notes_task.cancel()
        await self._write_up(mid)

    async def finish(self, mid):
        """An interrupted or incomplete MOM finished, on the owner's press: what the spool still holds is read, the notes caught up, the document written. Nothing is recorded."""
        db = self.core.db
        m = M.get(db, mid)
        if not m:
            return {"ok": False, "why": "That MOM isn't there any more."}
        if self.on or self.state in ("stopping", "processing"):
            return {"ok": False, "why": "Another MOM is being recorded or written right now."}
        self.meeting, self.state, self.note, self.seconds, self.rows = mid, "stopping", None, float(m.get("seconds") or 0), M.segments(db, mid)[-RECENT:]
        self.wanted, self.opened, self.drops = [], set(), 0  # (nothing is recorded here: only the spool is read)
        from . import notes
        self.note = notes.get(db, m["note_id"]) if m.get("note_id") else None
        M.touch(db, mid, status="processing", error=None)
        self._emit()
        self.ended_ev = asyncio.Event()
        self._clear_stored(mid)
        if glob.glob(str(self._spool(mid) / "*.pcm")):
            why = await self._engine()
            if why:
                self.state, self.meeting = "idle", None
                M.touch(db, mid, status="incomplete", error=why)
                self._emit()
                return {"ok": False, "why": why}
            self.wavs = None
            await self._begin(mid, [])
        else:
            self.ended_ev.set()
            self.proc = None
        self.finish_task = asyncio.ensure_future(self._after_stop(mid))
        return {"ok": True, "meeting": mid, "processing": True}

    async def _catch_up(self, mid, stage="notes", tries=40):
        for _ in range(tries):
            if not await self._extract(mid, stage):
                return

    async def _notes_loop(self, mid):
        """The notes, kept up while the meeting runs: only the new lines each time (the owner: "do not repeatedly summarize the entire meeting from scratch"), never two at once."""
        while self.meeting == mid and self.state in ("recording", "paused"):
            await asyncio.sleep(EXTRACT_EVERY_S)
            await self._silence()
            free = free_commit_gb()
            if free is not None and free < NOTES_MIN_FREE_GB:  # (the transcript first: the notes catch up when the recording ends, _write_up)
                self.notes_state = f"The notes wait for the end of the meeting: only {free:.1f} GB of memory is free."
                self._emit()
                continue
            try:
                await self._extract(mid)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print(time.strftime("%H:%M:%S"), f"minutes: the notes failed: {e!r}"[:200], flush=True)

    def mic_off(self):
        """Why this recording can't hear the room, or "": muted in Windows the microphone still gives one bit of noise, so its source says "on" (Core's own look: Monday._mic_look)."""
        muted = getattr(getattr(self.core, "ear", None), "muted", False)  # (the default microphone's: one chosen for the MOM isn't looked at)
        return ("Your microphone is muted in Windows, so I can't hear the room until you turn it on again (the keyboard's microphone key)."
                if muted and "mic" in (self.wanted or ()) and not (self.devices or {}).get("mic") else "")

    async def _silence(self):
        """A recording nobody speaks in (2026-12-23: one the owner forgot to stop heard the room for hours, and Monday stayed deaf to its name): said after
        SILENT_SAY_S, stopped and written up after SILENT_STOP_S. A paused one doesn't count on, and turns still being read are no silence."""
        off = self.mic_off() if self.state == "recording" else ""
        if off and not self.mic_said:  # (said once a recording: a microphone muted on purpose isn't nagged about)
            self.mic_said = True
            self.core.reply(f"The MOM is recording, but: {off}", meta={"followup": True})
        if self.tick.get("queue"):
            self.silent_since = self.seconds
        quiet = self.seconds - self.silent_since
        if quiet < SILENT_SAY_S or self.state != "recording" or (self.silent_said and quiet < SILENT_STOP_S):
            return
        stop, self.silent_said = quiet >= SILENT_STOP_S, True
        nobody = "the microphone is muted in Windows and I've heard nothing" if off else "nobody has spoken"
        self.core.reply(f"{nobody[0].upper()}{nobody[1:]} for {int(SILENT_STOP_S // 60)} minutes, so I stopped the MOM and I'm writing it up. Record more of it from its page if it wasn't over."
                        if stop else f"The MOM is still recording, and {nobody} for {int(SILENT_SAY_S // 60)} minutes. Stop it if the meeting is over; "
                                     f"after {int(SILENT_STOP_S // 60)} minutes of silence I stop it myself.", meta={"followup": True})
        if stop:
            await self.stop("silence")

    async def _extract(self, mid, stage="notes"):
        """One round of notes from the lines not yet read. -> True when it read some (there may be more). A model whose answer can't be grounded at all (a window with something in it, nothing
        kept: measured, llama3.2:1b wrote {"kind": "Speaker 1: Good morning…"}) doesn't count as having read it: the next model does."""
        state, added, updated, _by, window, upto = await take_notes(self.core, mid, stage)
        if state == "none":
            return False
        if state != "read":
            self.notes_fails += 1
            self.notes_state = "No model is answering yet; the notes will catch up." if state == "no_model" else "A model's notes couldn't be read; trying again."
            if self.notes_fails < NOTES_FAILS:
                self._emit()
                return False
            pass_over(self.core.db, mid, window, upto)  # (the transcript has every word and the final document reads it)
            self.notes_fails = 0
            self._emit()
            return True
        self.notes_fails, self.notes_state = 0, None
        self._emit(notes={"added": added, "updated": updated})
        return True

    async def _write_up(self, mid):
        """The document, from what is stored. "complete" only when a model really wrote its head (or nothing was said); else "incomplete", and Finish tries again. Its note holds the
        document over the whole transcript."""
        from . import notes
        db = self.core.db
        self.state = "processing"
        self._emit()
        try:
            await self._catch_up(mid, "final")
            if not (M.get(db, mid) or {}).get("notes_by") and M.next_seq(db, mid):  # no model read the live notes (none that could was up): once more, whoever writes the document
                M.touch(db, mid, extracted_to=0)
                await self._catch_up(mid, "final")
            if self.flow_open and self.flow_closed is not None:  # Wispr Flow was listening at the stop: the window collects its last words, waited for a moment
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self.flow_closed.wait(), FLOW_LAST_WAIT_S)
            self._apply_flow(mid, upto=None)
            await reread_speakers(db, mid)  # (every line is in: who said what, read again over all of them; the notes' owners follow)
            rows = M.segments(db, mid)
            left = glob.glob(str(self._spool(mid) / "*.pcm"))
            doc, head_, by = await compose(self.core, mid, self.seconds)
            done = (head_ is not None or not rows) and not left
            status = "complete" if done else "incomplete"
            why = None if done else (f"{len(left)} turn(s) couldn't be read yet." if left else "No model answered to write the summary; the notes and the transcript are complete.")
            if done and not rows:
                why = self._nothing_heard()
            m = M.get(db, mid)
            doc_cols = {} if m.get("mom_edited") else {"mom": doc, "mom_by": by, "mom_edited": 0}  # (minutes the owner corrected stay theirs: "Write it again" replaces them)
            M.touch(db, mid, status=status, head=head_, ended_at=time.time(), seconds=self.seconds, error=why, **doc_cols)
            self._write_note(mid, doc if doc_cols else m["mom"], rows)
            if done:
                self._drop_folder(mid)
            self.error = why
        except Exception as e:
            print(time.strftime("%H:%M:%S"), f"minutes: the document wasn't written: {e!r}"[:300], flush=True)
            M.touch(db, mid, status="incomplete", seconds=self.seconds, error=f"The document wasn't written: {str(e)[:200]}")
            self.error = "Press Finish to try again: the document wasn't written. The transcript is kept."
        self.last_done, self.meeting, self.state = mid, None, "idle"
        self._emit(done=True, summary=(M.get(db, mid) or {}).get("status") == "complete", meeting=mid)
        self.core.meeting_done(mid)
        asyncio.ensure_future(self.prewarm())  # (the next Start records from the click too)

    def flow_words(self, text=None, wall_from=None, wall_to=None, open_=False):
        """Wispr Flow's words for a stretch of the MOM being recorded (the window collects them, core/flow.py MomReader; POST /api/minutes/flow; docs/adr/0043):
        kept until this PC's reading of the microphone has passed that stretch, then put in place of it (meeting.put_flow_words). open_: Flow listens again after
        these (False: it stopped, and the write-up need wait for nothing more of it). -> {"ok", "from", "to"} (seconds of the meeting)."""
        self.flow_open = bool(open_)
        if not open_ and self.flow_closed is not None:
            self.flow_closed.set()
        elif open_ and self.flow_closed is not None:
            self.flow_closed.clear()
        if not self.meeting or not str(text or "").strip() or wall_from is None or wall_to is None:
            return {"ok": bool(self.meeting)}
        at, sec = self.clock_at or (time.time(), self.seconds)
        a, b = max(0.0, sec - (at - float(wall_from))), max(0.0, sec - (at - float(wall_to)))
        self.flow_pending.append((a, max(a, b), str(text)))
        return {"ok": True, "from": round(a, 1), "to": round(b, 1)}

    def _apply_flow(self, mid, upto=None):
        """Flow's stretches this PC's reading has passed (a microphone line begun FLOW_PASSED_S after one ends; None: all of them, at the write-up), each in
        place of the lines there. The live view shows the words as they are now."""
        due = [x for x in self.flow_pending if upto is None or x[1] + FLOW_PASSED_S <= upto]
        if not due:
            return 0
        self.flow_pending = [x for x in self.flow_pending if x not in due]
        n = sum(M.put_flow_words(self.core.db, mid, a, b, text, "mic") for a, b, text in due)
        if n:
            self.rows = M.segments(self.core.db, mid)[-RECENT:]
            self._emit()
        return n

    def _room(self, recording):
        """Monday's ear and voice leave memory while a MOM records, and come back after (Monday.meeting_room); a stand-in core without it: nothing."""
        hook = getattr(self.core, "meeting_room", None)
        if hook:
            asyncio.ensure_future(hook(recording))

    def _nothing_heard(self):
        """Why a MOM has no lines, said with it (its error, the chat's message, the tile), so an empty one never reads as finished."""
        never = [SOURCE_WORDS.get(k, k) for k in self.wanted if k not in self.opened]
        if never and len(never) == len(self.wanted):
            return f"{' and '.join(never)} never opened, so nothing was recorded."
        n = self.drops
        heard = ("No words were heard, and the microphone is muted in Windows." if self.mic_off() else "No words were heard.") if not n else f"No words were heard: {n} sound{'s weren’t' if n != 1 else ' wasn’t'} clear enough to write down."
        return f"{' and '.join(never)} never opened. {heard}" if never else heard

    def _note_mine(self, mid):
        """Is the meeting's note exactly as Monday last wrote it? note_hash says so, across a Resume or a crash too; else the owner's words are in it."""
        from . import notes
        m = M.get(self.core.db, mid)
        return m.get("note_hash") == note_hash(notes.get(self.core.db, m["note_id"])["body"])

    def _write_note(self, mid, doc, rows):
        """The meeting's note holds the document and the transcript; a note the owner changed since Monday last wrote it isn't overwritten."""
        from . import notes
        db = self.core.db
        if not self.note:
            return
        doc, said = doc.strip("\n"), "## Transcript\n\n" + M.transcript_md(rows)
        own = body = f"{doc}\n\n{said}\n"
        try:
            if not self._note_mine(mid):  # the owner wrote in it: all of it stays, and what it doesn't hold yet goes under it
                now = notes.get(db, self.note["id"])["body"]
                under = ([] if doc in now else [doc]) + ([] if all(str(r["text"] or "").strip() in now for r in rows) else [said])
                body = "\n\n".join([now.rstrip("\n"), *under]) + "\n"
            self.note = notes.update(db, self.note["id"], {"body": body})
            M.touch(db, mid, note_hash=note_hash(own))  # (Monday's own version: with the owner's words in it the note never matches, so nothing writes over them later)
            self.core.emit("NOTE_CHANGED", {"id": self.note["id"], "op": "update", "updated_at": self.note["updated_at"], "by": "monday"})
        except Exception as e:
            print(time.strftime("%H:%M:%S"), f"minutes: the note wasn't finished: {e!r}"[:200], flush=True)

    def refresh_document(self, mid):
        """The owner changed an item or a name: the document follows; their own edits to the note stand (it says so through note_hash)."""
        from . import notes
        db = self.core.db
        m = M.get(db, mid)
        if not m or not m.get("mom") or m.get("mom_edited"):  # (a document the owner rewrote is theirs: the record under it still follows, the page offers to write it again)
            return
        rows = M.segments(db, mid)
        head_ = m.get("head") if isinstance(m.get("head"), dict) else None
        if head_ is None and m.get("mom_by"):  # a MOM from before its head was kept (2026-11-15): read back out of its document
            was = re.search(r"## Meeting objective\n\n(.*?)\n\n## Executive summary\n\n(.*?)\n\n## Discussion points", m["mom"], re.S)
            nxt = re.search(r"## Next meeting requirements\n\n(.*?)(?:\n\n|\Z)", m["mom"], re.S)
            head_ = {"objective": was[1] if was and was[1] != M.NOT_IDENTIFIED else None, "summary": was[2] if was else None, "next_meeting": nxt[1] if nxt and nxt[1] != M.NOT_IDENTIFIED else None}
        doc = M.render(m, M.speakers(db, mid), M.items(db, mid), rows, head_, m.get("mom_by"), M.visuals(db, mid), M.gaps(db, mid))
        M.touch(db, mid, mom=doc)
        if callable(getattr(self.core, "saves", None)):  # a copy as a file in the owner's .monday folder (2026-11-30: what Monday makes, where they
            try:                                         # chose; the phone downloads it from there)
                name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(m.get("title") or mid)).strip()[:80] or str(mid)
                (self.core.saves("meetings") / f"{name} ({mid}).md").write_text(doc, encoding="utf-8")
            except OSError:
                pass  # (the MOM itself is kept either way)
        n = notes.get(db, m["note_id"]) if m.get("note_id") else None
        if n and not n.get("deleted_at") and self._note_mine(mid):
            body = doc.rstrip("\n") + "\n\n## Transcript\n\n" + M.transcript_md(rows) + "\n"
            n = notes.update(db, n["id"], {"body": body})
            M.touch(db, mid, note_hash=note_hash(body))
            self.core.emit("NOTE_CHANGED", {"id": n["id"], "op": "update", "updated_at": n["updated_at"], "by": "monday"})

    def _drop_folder(self, mid):
        import shutil
        folder = self._spool(mid).parent
        shutil.rmtree(folder, ignore_errors=True)

    def forget(self, mid):
        """A MOM deleted by the owner: its rows, its note (to the note's bin, as any note), its spool."""
        from . import notes
        db = self.core.db
        if self.meeting == mid:
            raise ValueError("Stop the MOM first.")
        m = M.get(db, mid)
        if not m:
            raise KeyError("No such MOM.")
        if m.get("note_id") and notes.get(db, m["note_id"]):
            notes.delete(db, m["note_id"])
        self._drop_folder(mid)
        M.delete(db, mid)
        if self.last_done == mid:
            self.last_done, self.note, self.rows = None, None, []

    def recover(self):
        """At Core's start: a meeting that was open when Monday closed is kept as it is, "interrupted", never called complete, never resumed by itself (a recording only ever starts on
        the owner's word). -> the ids."""
        db = self.core.db
        out = []
        for r in db.all("SELECT id, status FROM meetings WHERE status IN ('recording','paused','processing') AND origin='live'"):  # (a recording being read is core/uploads.py's)
            folder = self._spool(r["id"])
            left = len(glob.glob(str(folder / "*.pcm")))
            M.touch(db, r["id"], status="interrupted", error="Monday closed while this MOM " + ("was being written." if r["status"] == "processing" else "was recording.") +
                                                              (f" {left} turn(s) wait to be read." if left else ""))
            out.append(r["id"])
        if out:
            print(time.strftime("%H:%M:%S"), f"minutes: {len(out)} MOM(s) interrupted when Monday closed are kept: {', '.join(out)}", flush=True)
        return out


if __name__ == "__main__":
    if "--probe" in sys.argv:  # what a recording holds, for Core (which has no PyAV): one JSON line
        try:
            print(json.dumps(media_info(sys.argv[sys.argv.index("--probe") + 1])))
        except MediaError as e:
            print(json.dumps({"error": str(e)}))
        except Exception as e:
            print(json.dumps({"error": f"That file couldn't be looked at: {str(e)[:160]}"}))
        sys.exit(0)
    if "--check" not in sys.argv:
        serve()
        sys.exit(0)
    import shutil
    import tempfile
    import types

    e_env = engine_env()
    assert e_env["OPENBLAS_NUM_THREADS"] == "1" and e_env["CT2_USE_MKL"] == os.environ.get("CT2_USE_MKL", "0") and e_env["HF_HUB_OFFLINE"] == "1", \
        "the engine starts without the two memory promises it never uses, and never looks for a model on the internet"
    # the turns from made-up speech: 0.5 s on, a 1 s pause, 2 s on, then a long one cut at the quietest moment of its end
    tr = Turns(dt=0.032)
    got, fed = [], []
    plan = [0.9] * 16 + [0.1] * 32 + [0.9] * 63 + [0.1] * 26 + [0.9] * 600 + [0.05] * 3 + [0.9] * 97 + [0.1] * 26
    for i, p in enumerate(plan):
        fed.append(i)
        got += tr.feed(i, p)
    got += tr.flush()
    lens = [round(t[1] - t[0], 1) for t in got]
    assert len(got) >= 4 and lens[0] < 1.2 and 2.0 <= lens[1] <= 2.6, (len(got), lens)
    assert not worth((0, 0, [], 0.2)) and worth(got[1]) and worth(got[2]), "a click isn't a line; two seconds are"
    every = [c for t in got for c in t[2]]
    assert every == sorted(every) and len(every) == len(set(every)), "no chunk read twice, in the order said"
    spoken = {i for i, p in enumerate(plan) if p >= .5}
    assert spoken <= set(every), "no chunk of speech lost"
    long_turn = max(got, key=lambda t: t[1] - t[0])
    assert long_turn[1] - long_turn[0] <= TURN_MAX_S + 0.05, lens
    assert any(tr2 == 0 for tr2 in [0]) and any(abs((t[0] + len(t[2]) * 0.032) - 0) >= 0 for t in got)
    cutter = Turns(dt=0.032)
    cuts = []
    for i in range(700):
        p = 0.05 if 560 <= i < 563 else 0.9  # a breath at 17.9 s
        cuts += cutter.feed(i, p)
    assert cuts and 560 <= len(cuts[0][2]) + cuts[0][2][0] <= 564, ("the cut is at the breath, not mid-word", len(cuts[0][2]), cuts[0][2][0])
    pt = Turns(dt=0.032)
    for i in range(10):
        pt.feed(i, 0.9)
    assert pt.partial_due() is None
    for i in range(10, 60):
        pt.feed(i, 0.9)
    assert pt.partial_due() is not None and pt.partial_due() is None, "due, then not again at once"
    assert spool_name(7, "mic", 12.5) == "0000007-mic-12500.pcm" and parse_spool("x/0000007-mic-12500.pcm") == (7, "mic", 12.5) and parse_spool("nope.wav") is None
    assert clock(5) == "00:05" and clock(125) == "02:05" and clock(3725) == "1:02:05"
    assert md_line({"t0": 12.4, "text": " hello there ", "speaker": None}) == "- **00:12** Speaker ?: hello there"
    assert md_line({"t0": 12.4, "text": "नमस्ते", "speaker": "Speaker 1"}, "Hindi") == "- **00:12** Speaker 1 (Hindi): नमस्ते"
    assert md_line({"t0": 1, "text": "maybe", "speaker": "Me", "confidence": 0.2}) == "- **00:01** Me (unclear): maybe", "a doubted line says so"
    assert lang_name("gu") == "Gujarati" and lang_name("xx") == "xx" and lang_name(None) == "?"
    assert "English only" in head("t", every_language=False) and "expected here: English, Gujarati" in head("t", expected=["en", "gu"])
    assert CALL_WAIT_S >= ENGINE_LOAD_S
    import inspect
    _src = inspect.getsource(Engine.start)
    assert _src.index("s.start()") < _src.index("target=self._prepare"), "the devices open before anything heavy is built (a cold build outlasted a 31 s MOM, 2026-11-10)"
    _srv = inspect.getsource(serve)
    assert _srv.index("eng.start(cmd)") < _srv.index("eng.tools.wait(") < _srv.index('op == "pause"'), "no read on stdin while scipy loads (it hung the engine for good)"
    # what is heard before the VAD and the filter exist waits, in order, none lost; a stop before they exist still keeps it
    import numpy as _np
    for stop_first in (False, True):
        built, jobs, seqs = [], [], iter(range(1, 99))
        held_dir = tempfile.mkdtemp(prefix="monday-held-")
        stub = types.SimpleNamespace(running=True, paused=False, np=_np, tools=threading.Event(), spool=held_dir, next_seq=lambda: next(seqs),
                                     hear=types.SimpleNamespace(SPEECH_ON=0.5, SPEECH_OFF=0.35, START_S=0.16, Vad=lambda: built.append("vad") or (lambda y: 0.9)),
                                     audio=types.SimpleNamespace(Cleaner=lambda np, suppress=True: built.append("filter") or (lambda x: x)),
                                     active=lambda t=None: t, want_partial=lambda *a: None, queue=jobs.append, discard=lambda *a: None)
        src = Source(stub, "mic")
        for i in range(40):
            src.chunk(_np.full(CHUNK, i / 1000, _np.float32), at=i * CHUNK / RATE)
        assert len(src.held) == 40 and not built and not os.listdir(held_dir), "nothing read or written before the tools exist"
        if stop_first:
            threading.Timer(0.1, stub.tools.set).start()  # (built while the stop waits for them)
        else:
            stub.tools.set()
            src.chunk(_np.full(CHUNK, 40 / 1000, _np.float32), at=40 * CHUNK / RATE)
            assert built == ["vad", "filter"] and not src.held and src.turns.speaking, (built, len(src.held))
        src.close_turns()
        heard = [round(float(c[0]) * 1000) for j in jobs for c in j["chunks"]]
        assert heard == list(range(40 if stop_first else 41)), ("every chunk once, in order", stop_first, heard[:5], len(heard))
        shutil.rmtree(held_dir, ignore_errors=True)
    assert sources_of("mic") == ["mic"] and sources_of("system") == ["system"] and sources_of("both") == ["mic", "system"] and sources_of(None) == ["mic", "system"]
    assert sources_of(["system", "mic"]) == ["mic", "system"] and sources_of("mic+system") == ["mic", "system"] and sources_of("nonsense") == ["mic", "system"]
    assert candidates_of("auto", ["en", "gu"]) == ["en", "gu"] and candidates_of(None, ["en"]) == ["en"] and candidates_of("any", ["en"]) == []
    assert candidates_of("en, hi,gu", ["ta"]) == ["en", "hi", "gu"] and isinstance(pc_languages(), list)
    assert pick_language([("si", .19), ("gu", .15), ("en", .14)], ["en", "hi", "gu"]) == "gu", "a doubted English loses to the Gujarati it ties with"
    assert pick_language([("en", .194), ("gu", .155), ("sa", .15)], ["en", "hi", "gu"]) == "gu", "the measured Gujarati, with room either side of its rounding"
    assert pick_language([("en", .99), ("hi", .01)], ["en", "hi"]) == "en" and pick_language([("en", .4), ("hi", .2)], ["en", "hi"]) == "en"
    assert pick_language([("en", .3), ("hi", .25)], ["en", "hi"]) == "hi" and pick_language([("ta", .3)], ["en"]) is None
    assert pick_language([("ta", .9)], ["en"]) == "ta" and pick_language([("mr", .7), ("hi", .2)], ["en", "hi", "gu"]) == "mr", "every language Whisper is sure of"
    assert pick_language([("ur", .8), ("hi", .15)], ["en", "hi"]) == "hi" and pick_language([("ur", .8)], ["en"]) == "ur", "spoken Hindi heard as Urdu stays Hindi where Hindi is expected"
    assert pick_language([("hi", .6), ("en", .3)], ["en", "hi"]) == "hi" and pick_language([], ["en"]) is None
    assert when_title(0).startswith("MOM · ")
    # a recording (docs/adr/0036): sentences from Whisper's words, each with its own times and confidence
    W = [(" Okay.", 0.0, 0.3, .9), (" So", 0.4, 0.5, .9), (" we", 0.5, 0.6, .9), (" ship", 0.6, 0.9, .9), (" at", 0.9, 1.0, .9), (" 5", 1.0, 1.1, .9), (" p.m.", 1.1, 1.4, .9),
         (" on", 1.4, 1.5, .9), (" Friday.", 1.5, 2.0, .9), (" Who", 3.5, 3.7, .3), (" tests", 3.7, 4.0, .3), (" it", 4.0, 4.1, .3), (" Fine", 5.4, 5.8, .8)]
    got_s = sentences(W)
    assert [g[0] for g in got_s] == ["Okay. So we ship at 5 p.m. on Friday.", "Who tests it", "Fine"], ("a full stop ends a line, 'p.m.' and a lone 'Okay.' don't, a silence does", got_s)
    assert (got_s[0][3], got_s[0][4]) == (0.0, 2.0) and (got_s[1][3], got_s[1][4]) == (3.5, 4.1) and abs(got_s[1][1] - .3) < 1e-6, "each with its own times and its own confidence"
    cut_s = sentences([(f" w{i}", i * 0.5, i * 0.5 + 0.2, .9) for i in range(60)])
    assert len(cut_s) >= 2 and all(c[4] - c[3] <= SENTENCE_MAX_S + 0.6 for c in cut_s) and sum(len(c[0].split()) for c in cut_s) == 60, "a sentence that never ends is cut at a breath; no word lost"
    assert abs(_sure([("abcd", .5, None, 0, 1), ("", 0, "x", 1, 2), ("ab", .2, None, 2, 3)]) - (4 * .5 + 2 * .2) / 6) < 1e-9 and _sure([]) == 0.0
    said_plan = [0.9] * 63 + [0.1] * 31 + [0.9] * 63 + [0.1] * 60  # two seconds of speech, a second's pause, two more, then silence
    ft, lt, f_turns, l_turns = Turns(dt=0.032, pause=FILE_PAUSE_S, longest=FILE_MAX_S), Turns(dt=0.032), [], []
    for i, p in enumerate(said_plan):
        f_turns += ft.feed(i, p)
        l_turns += lt.feed(i, p)
    assert len(l_turns) == 2 and len(f_turns) == 1 and 4.5 <= f_turns[0][1] - f_turns[0][0] <= 5.5, "a live turn ends at a pause; a recording's outlasts it (one of Whisper's windows)"
    jobs_f = []
    stub_f = types.SimpleNamespace(running=True, paused=False, np=_np, tools=threading.Event(), spool=None, next_seq=lambda: 1, queue=jobs_f.append, discard=lambda *a: None,
                                   hear=types.SimpleNamespace(START_S=0.16, Vad=lambda: (lambda y: 0.9)), audio=types.SimpleNamespace(Cleaner=lambda np, suppress=True: (lambda x: x)),
                                   active=lambda t=None: t, want_partial=lambda *a: jobs_f.append("partial"))
    stub_f.tools.set()
    fs = Source(stub_f, FILE, None, "x.mp4")
    assert fs.timed and fs.turns.pause == FILE_PAUSE_S and fs.turns.longest == FILE_MAX_S
    for i in range(80):
        fs.chunk(_np.full(CHUNK, 0.1, _np.float32), at=(i + 1) * CHUNK / RATE)
    fs.close_turns()
    assert len(jobs_f) == 1 and jobs_f[0]["seq"] is None and jobs_f[0]["path"] is None and fs.jf is None, ("a recording's turn: queued once, nothing on disk, no words 'still being said'", jobs_f)
    _rd = inspect.getsource(Engine._reader)
    assert "self._again(job, e)" in _rd and _rd.index("self._read(job)") < _rd.index("self.mark(turn_end(job))"), "a recording's failed turn is tried again, then said; the checkpoint moves only after its lines"
    assert turn_end({"t0": 1.0, "t1": 2.0, "chunks": [_np.zeros(RATE * 3, _np.float32)]}) == 4.0 and turn_end({"t0": 1.0, "t1": 2.0, "chunks": []}) == 2.0,         "the checkpoint after a turn is the end of its sound, its closing pause too: a line timed in that pause isn't lost on resume"
    assert 'type="failed"' in inspect.getsource(Engine._again) and "raise RuntimeError" in inspect.getsource(Engine._read_timed), "never skipped in silence"
    assert FILE not in SOURCES and SOURCE_WORDS[FILE] and parse_spool("0000001-file-0.pcm") is None, "a recording is never a device, and never in the spool"

    # the driver on a temporary database with a stand-in engine (a process that speaks the protocol; no microphone, no Whisper)
    from .db import DB
    tmp = tempfile.mkdtemp(prefix="monday-minutes-")
    db = DB(Path(tmp) / "m.db")
    events, thinks = [], []

    async def think(stage, system, user, timeout=None, check=None):
        thinks.append(stage)
        if stage == "notes":
            return json.dumps({"add": [{"kind": "decision", "text": "Ship on Friday", "segments": [2]}, {"kind": "action", "text": "Rahul will do the frontend", "owner": "Rahul", "due": "Friday", "segments": [2]},
                                       {"kind": "decision", "text": "Hire a clown for morale", "segments": [2]}], "answered": []}), "test-model"
        return json.dumps({"objective": "Plan the launch.", "summary": "They planned it.", "discussion": [{"text": "The budget", "segments": [1]}], "next_meeting": None}), "test-model"
    done = []
    core = types.SimpleNamespace(db=db, emit=lambda t, d=None, task_id=None, persist=True: events.append((t, d)), name="Monday", ear_vocab=lambda: asyncio.sleep(0, "Okay Monday, Monday"),
                                 meeting_think=think, meeting_done=done.append)
    FAKE = r'''
import json, os, sys, time
def send(o): sys.stdout.write(json.dumps(o) + "\n"); sys.stdout.flush()
send({"type": "ready"})
for line in sys.stdin:
    cmd = json.loads(line)
    op = cmd.get("op")
    if op == "start":
        os.makedirs(cmd["spool"], exist_ok=True)
        send({"type": "model", "model": "small", "load_s": 0.1, "speakers": False, "languages": "every"})
        if os.environ.get("FAKE_MODE") in ("deaf", "quiet"):  # deaf: no device ever opens (a cold start, 2026-11-10); quiet: they open, and only a cough is heard
            if os.environ["FAKE_MODE"] == "quiet":
                for k in cmd["sources"]:
                    send({"type": "source", "source": k, "state": "on", "words": k + " device"})
                send({"type": "drop", "seq": cmd["seq"] + 1, "why": "no words"})
            continue
        for k in cmd["sources"]:
            send({"type": "source", "source": k, "state": "on", "words": k + " device"})
        send({"type": "state", "seconds": 1.0, "levels": {"mic": -30.0}, "queue": 0, "behind_s": 0, "reading": False})
        s = cmd["seq"]
        flag = os.path.join(cmd["spool"], "..", "died")
        if "die" in os.environ.get("FAKE_MODE", "") and not os.path.exists(flag):
            open(flag, "w").close()
            open(os.path.join(cmd["spool"], f"{s+1:07d}-mic-400.pcm"), "wb").write(b"\0" * 4000)
            send({"type": "partial", "source": "mic", "seq": s + 1, "t0": 0.4, "text": "Let's start"})
            sys.stdout.flush(); os._exit(9)
        open(os.path.join(cmd["spool"], f"{s+1:07d}-mic-400.pcm"), "wb").write(b"\0" * 4000)
        send({"type": "partial", "source": "mic", "seq": s + 1, "t0": 0.4, "text": "Let's start"})
        send({"type": "line", "seq": s + 1, "source": "mic", "t0": 0.4 + s * 10, "t1": 2.1 + s * 10, "text": "Let's start with the budget.", "lang": "hi", "lang_p": .9, "confidence": .9, "voice": None})
        send({"type": "line", "seq": s + 2, "source": "system", "t0": 3.0 + s * 10, "t1": 5.2 + s * 10, "text": "We agreed to ship on Friday and Rahul will do the frontend.", "lang": "en", "lang_p": .97, "confidence": .95, "voice": None})
        send({"type": "line", "seq": s + 3, "source": "mic", "t0": 3.4 + s * 10, "t1": 5.6 + s * 10, "text": "We agreed to ship on Friday and Rahul will do the frontend", "lang": "en", "lang_p": .9, "confidence": .5, "voice": None})
        send({"type": "line", "seq": s + 4, "source": "mic", "t0": 9 + s * 10, "t1": 10 + s * 10, "text": "Monday, pause the MOM.", "lang": "en", "lang_p": .9, "confidence": .9, "voice": None})
    elif op == "stop":
        send({"type": "end", "seconds": 6.0, "lines": 2})
    elif op == "exit":
        break
'''
    fake = os.path.join(tmp, "fake_minutes.py")
    with open(fake, "w", encoding="utf-8") as f:
        f.write(FAKE)

    spawned = []

    async def drive():
        real = asyncio.create_subprocess_exec

        async def spawn(python, *argv, **kw):
            spawned.append(python)
            assert kw["creationflags"] == START_FLAGS, "it starts at normal priority"
            return await real(python, fake, **kw)
        from .stt import START_FLAGS
        asyncio.create_subprocess_exec = spawn
        try:
            m = Minutes(core, python=sys.executable)
            r = await m.start(sources="both")
            assert r["ok"] and r["note"] and r["title"].startswith("MOM · ") and m.on and r["meeting"].startswith("MOM-"), r
            mid = r["meeting"]
            for _ in range(100):
                if m.state == "paused" and len(m.rows) >= 2:
                    break
                await asyncio.sleep(0.05)
            assert [x["text"] for x in m.rows] == ["Let's start with the budget.", "We agreed to ship on Friday and Rahul will do the frontend."], m.rows
            assert m.state == "paused", ("“Monday, pause the MOM” is an order: done, and not a line of the meeting", m.state, [x["text"] for x in m.rows])
            st = m.status()
            assert st["on"] and st["paused"] and st["lines"] == 2 and st["sources"]["mic"]["words"] == "mic device" and not st["speakers"], st
            assert st["shown"][-1]["source"] == "system" and st["languages"] == ["hi", "en"] and st["language"] == "English", st
            assert st["shown"][0]["speaker"] == "Me" and st["shown"][1]["speaker"] == "Participants", ("no speaker model, an online meeting: said by the source", st["shown"])
            assert not glob.glob(str(m._spool(mid) / "*.pcm")), "a line stored: its audio is gone"
            assert (await m.resume_())["ok"] and m.state == "recording" and not (await m.resume_())["ok"]
            assert (await m.pause())["ok"] and not (await m.pause())["ok"]
            assert (await m.resume_())["ok"]
            # forgotten (2026-12-23): silence is counted on the recording's own clock: said once, then stopped; a word, or turns still being read, start it over
            told, ends, keep = [], [], (m.stop, m.seconds, m.tick)
            core.reply = lambda text, **k: told.append(text)

            async def end(source="desktop"):
                ends.append(source)
            m.stop, m.silent_since, m.silent_said, m.tick = end, 100.0, False, {}
            for at in (100.0 + SILENT_SAY_S - 1, 100.0 + SILENT_SAY_S, 100.0 + SILENT_SAY_S + 30):
                m.seconds = at
                await m._silence()
            assert len(told) == 1 and "10 minutes" in told[0] and not ends, (told, ends)
            m._on({"type": "partial", "source": "mic", "seq": 99, "t0": 1.0, "text": "so"}, mid)
            assert m.silent_since == m.seconds and not m.silent_said, "someone speaks: it starts over"
            m.seconds, m.tick = m.seconds + SILENT_STOP_S, {"queue": 3}
            await m._silence()
            assert not ends, "what was said is still being read: that isn't silence"
            m.seconds, m.tick = m.seconds + SILENT_STOP_S, {}
            await m._silence()
            assert ends == ["silence"] and len(told) == 2 and "30 minutes" in told[1], (ends, told)
            # muted in Windows (2026-12-26): one bit of noise is no meeting: said once, shown as silent, and never "nobody has spoken"
            told.clear()
            ends.clear()
            core.ear, was_, m.sources = types.SimpleNamespace(muted=True), (m.wanted, m.devices, m.sources), {"mic": {"state": "on", "words": "mic device", "label": "Microphone"}}
            m.wanted, m.devices, m.mic_said, m.silent_since, m.silent_said = ["mic", "system"], {}, False, m.seconds, False
            await m._silence()
            await m._silence()
            assert len(told) == 1 and "muted in Windows" in told[0] and not ends, told
            assert m.status()["sources"]["mic"]["state"] == "silent" and "muted" in m.status()["sources"]["mic"]["words"] and m.sources["mic"]["state"] == "on", m.status()["sources"]
            m.seconds += SILENT_SAY_S
            await m._silence()
            m.seconds += SILENT_STOP_S
            await m._silence()
            assert ends == ["silence"] and len(told) == 3 and all("muted in Windows" in x and "obody has spoken" not in x for x in told), told
            m.opened, m.drops, was_said = {"mic", "system"}, 0, (m.opened, m.drops)
            assert "muted in Windows" in m._nothing_heard(), m._nothing_heard()
            core.ear.muted = False
            assert m._nothing_heard() == "No words were heard.", "turned on again since: the mute isn't blamed"
            core.ear.muted = True
            m.opened, m.drops = was_said
            m.wanted = ["system"]
            assert not m.mic_off(), "only the PC's sound is recorded: the microphone doesn't matter"
            m.wanted, m.devices = ["mic"], {"mic": "another one"}
            assert not m.mic_off(), "a microphone chosen for the MOM isn't the one Core looks at"
            m.wanted, m.devices, core.ear.muted = ["mic"], {}, False
            assert not m.mic_off() and m.status()["sources"]["mic"]["state"] == "on"
            m.wanted, m.devices, m.sources = was_
            m.partial, (m.stop, m.seconds, m.tick) = {}, keep
            assert await m._extract(mid), "the notes read the new lines"
            assert not await m._extract(mid), "only the new ones: nothing left, no model asked"
            its = M.items(db, mid)
            assert sorted(i["kind"] for i in its) == ["action", "decision"] and not any("clown" in i["text"] for i in its), its
            assert (M.get(db, mid))["extracted_to"] >= 2 and M.get(db, mid)["notes_by"] == "test-model"
            # Wispr Flow's words in place of this PC's reading of the microphone (2026-11-26, docs/adr/0043): placed by the meeting's clock, kept until this
            # PC's reading has passed the stretch, then put in; Flow stopped: the write-up waits for nothing more of it
            m.clock_at = (1000.0, 10.0)
            assert m.flow_words("Budget से शुरू करते हैं", 990.0, 992.5, open_=True) == {"ok": True, "from": 0.0, "to": 2.5} and m.flow_open
            assert m._apply_flow(mid, upto=3.0) == 0 and m.flow_pending, "this PC's reading hasn't passed the stretch yet: kept"
            assert m._apply_flow(mid, upto=5.0) == 1 and not m.flow_pending and m.rows[0]["text"] == "Budget से शुरू करते हैं" and m.rows[0]["why"] == M.FLOW_WHY, m.rows[0]
            assert m.flow_words(None, None, None, open_=False) == {"ok": True} and m.flow_closed.is_set() and not m.flow_open, "Flow stopped: nothing more to wait for"
            assert m.status()["reader"] == "flow", "Wispr Flow reads a MOM unless the owner chose this PC (the owner, 2026-11-26)"
            r2 = await m.stop()
            assert r2["ok"] and r2["processing"] and not m.on, r2
            await asyncio.wait_for(m.finish_task, 20)
            done_m = M.get(db, mid)
            assert done_m["status"] == "complete" and "Plan the launch." in done_m["mom"] and "| Rahul |" in done_m["mom"] and "| Friday |" in done_m["mom"], done_m
            assert done == [mid] and not m._spool(mid).parent.exists(), "complete: its folder is gone"
            # no model answers: never called complete; Finish, when one does, is
            core.meeting_think = lambda stage, system, user, timeout=None, check=None: asyncio.sleep(0, (None, None))
            r = await m.start(sources="mic")
            mid2 = r["meeting"]
            await asyncio.sleep(0.5)
            assert M.get(db, mid2)["sources"] == ["mic"]
            await m.resume_()
            await m.stop()
            await asyncio.wait_for(m.finish_task, 20)
            d2 = M.get(db, mid2)
            assert d2["status"] == "incomplete" and "No model answered" in d2["error"] and "Not written: no model answered" in d2["mom"], d2
            core.meeting_think = think
            r = await m.finish(mid2)
            assert r["ok"]
            await asyncio.wait_for(m.finish_task, 20)
            assert M.get(db, mid2)["status"] == "complete" and "Plan the launch." in M.get(db, mid2)["mom"]
            from . import notes
            words = lambda x: notes.get(db, M.get(db, x)["note_id"])["body"]  # noqa: E731
            assert words(mid2).count("## Executive summary") == 1 and "Not written" not in words(mid2) and "is written here when it stops" not in words(mid2), \
                ("a note nobody touched is Monday's to write again", words(mid2))
            # Monday closes during a meeting: kept, interrupted, nothing starts by itself; its spool is read when the owner says Finish
            os.environ["FAKE_MODE"] = ""
            r = await m.start(sources="mic")
            mid3 = r["meeting"]
            await asyncio.sleep(0.4)
            notes.update(db, r["note"], {"body": words(mid3) + "\nMine: ask about the rent\n"})  # the owner writes in the note while it records; more is said after (2026-12-23)
            m.proc.kill()
            m.state, m.meeting = "idle", None
            n = Minutes(core, python=sys.executable)
            assert mid3 in n.recover() and M.get(db, mid3)["status"] == "interrupted" and n.state == "idle" and not n.on, "after a crash: interrupted, and no recording starts by itself"
            assert M.segments(db, mid3), "what was stored is there"
            assert n.recover() == [], "said once"
            r = await n.start(resume=mid3)
            assert r["ok"] and r["meeting"] == mid3 and M.get(db, mid3)["status"] == "recording", r
            await asyncio.sleep(0.4)
            assert len({s["seq"] for s in M.segments(db, mid3)}) == len(M.segments(db, mid3))
            await n.resume_()
            await n.stop()
            await asyncio.wait_for(n.finish_task, 20)
            assert M.get(db, mid3)["status"] == "complete"
            assert "Mine: ask about the rent" in words(mid3) and "## Executive summary" in words(mid3), ("the owner's words in a live note stay, the document goes under them", words(mid3))
            n.refresh_document(mid3)
            assert "Mine: ask about the rent" in words(mid3), "a name changed later doesn't take them away either"
            for again in ("resume", "finish"):  # minutes the owner corrected stay theirs through Resume and Finish (2026-12-23), as a recording's do (uploads.py)
                M.touch(db, mid3, mom="My own minutes.", mom_edited=1)
                if again == "resume":
                    assert (await n.start(resume=mid3))["ok"]
                    await asyncio.sleep(0.4)
                    await n.resume_()
                    await n.stop()
                else:
                    assert (await n.finish(mid3))["ok"]
                await asyncio.wait_for(n.finish_task, 20)
                now3 = M.get(db, mid3)
                assert now3["status"] == "complete" and now3["mom"] == "My own minutes." and now3["mom_edited"], (again, now3["mom"][:200])
                assert "Mine: ask about the rent" in words(mid3) and words(mid3).count("My own minutes.") == 1, (again, words(mid3))
            # the engine dies under a live meeting: it comes back, the same meeting
            global RESPAWN_S
            RESPAWN_S = (0.1, 0.1)
            os.environ["FAKE_MODE"] = "die"
            z = Minutes(core, python=sys.executable)
            r = await z.start(sources="mic")
            mid4 = r["meeting"]
            for _ in range(600):  # (two engine starts: a busy PC took more than 5 s, 2026-12-23)
                await asyncio.sleep(0.05)
                if z.rows:
                    break
            assert z.meeting == mid4 and z.rows and z.on, ("started again, the same meeting", z.state, z.rows, z.error)
            await z.resume_()
            await z.stop()
            await asyncio.wait_for(z.finish_task, 20)
            # an empty MOM says why, and never reads as finished: no device opened (2026-11-10: a cold start), or only sounds that weren't words
            for mode, want in (("deaf", "Microphone and System audio never opened, so nothing was recorded."), ("quiet", "No words were heard: 1 sound wasn’t clear enough to write down.")):
                os.environ["FAKE_MODE"] = mode
                e = Minutes(core, python=sys.executable)
                events.clear()
                r = await e.start(sources="both")
                assert any(t == "MINUTES" and d["state"]["state"] == "starting" for t, d in events), "“Starting” is said before the engine is up"
                await asyncio.sleep(0.3)
                assert (e.status()["sources"] == {}) == (mode == "deaf") and e.status()["lines"] == 0, e.status()["sources"]
                await e.stop()
                await asyncio.wait_for(e.finish_task, 20)
                em = M.get(db, r["meeting"])
                assert em["status"] == "complete" and em["error"] == want and e.status()["error"] == want, (mode, em["status"], em["error"])
            os.environ["FAKE_MODE"] = ""
            # an engine kept waiting (Monday's own Minutes, warm): Start uses it, no start-up between the click and the devices; a fresh one waits after the MOM
            w = Minutes(core, python=sys.executable, warm=True)
            rooms = []
            core.meeting_room = lambda recording: rooms.append(recording) or asyncio.sleep(0)  # (Monday's ear and voice leave memory while it records)
            spawned.clear()
            await w.prewarm()
            assert w._alive() and len(spawned) == 1 and w.state == "idle" and not w.on
            r = await w.start(sources="mic")
            assert r["ok"] and len(spawned) == 1, ("Start used the engine that was waiting", spawned)
            await asyncio.sleep(0.3)
            await w.resume_()  # (the stand-in's "Monday, pause the MOM" paused it)
            await w.stop()
            await asyncio.wait_for(w.finish_task, 20)
            for _ in range(60):
                if w._alive():
                    break
                await asyncio.sleep(0.05)
            assert w._alive() and len(spawned) == 2, ("a fresh engine waits for the next Start", spawned)
            assert rooms == [True, False], ("the ear and the voice leave memory while it records, and come back after", rooms)
            del core.meeting_room
            w.proc.kill()
            await w.proc.wait()
            return mid
        finally:
            asyncio.create_subprocess_exec = real
    mid = asyncio.run(drive())
    from . import notes as _notes
    m = M.get(db, mid)
    note = _notes.get(db, m["note_id"])
    assert note["tags"] == ["minutes"] and "## Executive summary" in note["body"] and "## Transcript" in note["body"] and "Budget से शुरू करते हैं" in note["body"], \
        note["body"]  # (the first line as Wispr Flow read it: the Flow case above put its words in place of this PC's)
    db.c.close()
    shutil.rmtree(tmp, ignore_errors=True)
    # Google heard no words in Gujarati or Hindi: Whisper's reading stands only from GUESS_SURE (2026-11-29: dropping every one lost 1-3 real lines a meeting)
    import io as _io
    import types as _t
    _eng, _dropped, _detected, _keep_out = Engine.__new__(Engine), [], [], OUT
    _eng.np, _eng.voices, _eng.lines, _eng.language, _eng.multilingual = None, None, 0, None, True
    _eng.audio, _eng.hear = _t.SimpleNamespace(loud=lambda raw, np: raw), _t.SimpleNamespace(tidy=lambda s: s)
    _eng.discard = lambda seq, path, why: _dropped.append(why)
    _eng._detect = lambda *a: _detected.append(1) or "hi"
    for _google, _conf, _kept in ((("", "hi", 0.0, 0.9), 0.72, True), (("", "hi", 0.0, 0.9), 0.4, False), (None, 0.3, True), (("बजट वही", "hi", 0.9, 0.9), 0.1, True)):
        OUT, _dropped[:], _detected[:] = _io.StringIO(), [], []
        _eng._cloud = lambda audio, t0, source, g=_google: g
        _eng._reading = lambda audio, lang, source, c=_conf: ("सोमवार को डेमो", c, None, _t.SimpleNamespace(language=lang, language_probability=0.9))
        _eng._read_part(_t.SimpleNamespace(last_lang="hi", last_text="", kind="mic"), b"", 0.0, 1.0, 1, "p")
        _got = [json.loads(x) for x in OUT.getvalue().splitlines()]
        assert (len(_got) == 1 and _got[0]["lang"] == "hi") == _kept and (not _dropped) == _kept, (_google, _conf, _got, _dropped)
        assert bool(_detected) == (_google is None), ("the language Google's path just found isn't detected again", _google, _detected)
    OUT = _keep_out
    print("minutes self-check: OK (turns, nothing lost or doubled, the driver with a stand-in engine: live lines, an order heard, notes, document, no model, crash, an engine that dies;"
          " Google hearing nothing in Hindi or Gujarati: a sure reading of this PC's stands)")
