"""Monday's ear (2026-10-15): the microphone, speech detection and the reading of words. Nothing heard is kept.

Why: Windows' online dictation (the old ear in core/stt.py) stopped returning words here. core.log, 2026-10-13 to 10-15: 138 sessions, 0
partial and 0 final words, while Windows captured the microphone and detected speech (one 202 s session: speech 104 times, words 0). This
engine has been Monday's ear since; it is its only one since 2026-11-20, when the Windows ear, silent again on 2026-11-03, was removed.

"okay Monday" first (2026-10-20, the owner: "when I say okay Monday, then and then only it will hear me, otherwise it won't hear me"):
with the start op's `wake` (Monday's name), a phrase is read on this PC only, and nothing of it is sent, shown or kept, until a reading
holds the wake phrase (`after_wake`). Then a `wake` event (the window's "Yes?" and blip), and the words after the phrase are the
sentence's. "okay Monday" said alone lets in the next sentence that begins within WAKE_S. Push-to-talk needs no phrase.

Who reads the words after the phrase (the start op's `reader`): "google" (the default; 2026-10-15, the owner: "use Google's free one"):
every phrase, at its pause, goes to Google's free recognizer in the owner's English (en-IN); a phrase it doesn't answer is read here
(said in the final's `note`). Since 2026-11-20 a phrase that opens with the name ("Monday, open WhatsApp", one breath) goes to it
too, for the words after it: until then they were always this PC's base.en ("Open watch the phone"). "whisper": on this PC only.
(Groq's Whisper large, 2026-11-20, and WhisperLiveKit, 2026-11-19, docs/adr/0037, went 2026-11-26 at the owner's word: Wispr Flow
reads what follows the name, core/flow.py.) The wake phrase is looked for in a quick reading
(beam 1, since 2026-10-27: most phrases are the room's) and, when it isn't there, in a second one, careful and told to expect it (a
reading once heard the owner's "okay Monday" as "Look came in day"; the bare name counts there too, `second_look`, since 2026-10-27:
a half-second "Monday" was never read as the name live). Whisper base.en reads the open phrase quickly for the words on screen.
Committed words are tidied (`tidy`). Between sentences the microphone stays open and what it hears waits for the next one (`Engine.gap`,
2026-10-27: it used to close while the last phrases were still being read, and the name said then was never heard).

It runs in the voice environment's Python (E:\\monday\\voice\\env: faster-whisper, CTranslate2 int8 on the CPU), started by Monday Core
(core/stt.py `Local`) and spoken to over its pipes, one JSON object per line:
    in:  {"op": "start", "sid", "patience", "vocab", "reader", "lang", "wake"} · {"op": "finish", "sid"} (end the sentence now) ·
         {"op": "cancel", "sid"} · {"op": "read", "rid", "data", "vocab", "reader", "lang"} (2026-12-23, docs/adr/0058: a finished recording,
         base64, read beside the microphone's sentences; answered by {"type": "read", "rid", "text", "reader", "note", "seconds"} or "error")
         (vocab: the names to expect, most important first, given to Whisper as hotwords: Monday's own, its agents', the owner's
         projects and apps; 2026-10-15, the owner's "open Notepad" was heard as "open note where")
    out: {"type": "ready", "model", "careful", "load_s"} · {"type": "start"|"speech"|"wake"|"partial"|"final"|"error"|"end", "sid", ...} ·
         {"type": "log"} · {"type": "microphone", "ok": true} (a lost microphone is back: the ear tried it again by itself, MIC_RETRY_S)
         (a partial's `committed`: every word in it was read carefully at a pause; else it ends in a quick guess, beam 1; a final's
         `reader` says who read it, `note` why this PC read a phrase Google was asked for, `woke` that it followed the wake phrase; a
         `speech` with `before_wake` is counted, never shown; a `wake` with `carried` came from "okay Monday" said alone just before)

A sentence (Endpointer, pure: the self-check drives it with made-up speech):
- the microphone (core/audio.py: Windows' WASAPI, high-passed) in 32 ms chunks; Silero VAD (faster-whisper's ONNX copy) says speech or not, with
  hysteresis (SPEECH_ON / SPEECH_OFF), and START_S of speech in a row begins a phrase (a click or a cough is shorter);
- a pause of PAUSE_S commits the phrase so far (transcribed once, carefully); while the owner speaks, the open phrase is transcribed
  every PARTIAL_EVERY_S for the words on screen;
- silence of END_S[patience] after speech ends the sentence: its final words, then the session ends (the window opens the next);
  a phrase with no pause for PHRASE_MAX_S is committed anyway, so a minute-long sentence is read in pieces, none lost;
- no audio for a moment is a failed microphone (said so, never taken for silence); exact zeros for seconds is a muted or blocked one (core/audio.py DEAD_S, ZERO_S).
- speech over Monday's own voice (`speaking`, from Core) is the owner interrupting: a `barge` event stops the voice at once, and that sentence is let in, marked (BARGE_S).
- a wake phrase in another voice than the owner's is the room's, once they have taught Monday their voice (`voiceprint`, same_voice).

    python -m core.hear --check                 the endpointing, offline (any Python)
    python -m core.hear --wav F [--patience P] [--vocab "Notepad, Kiro, …"] [--reader google|whisper] [--wake Monday] [--fast]
                                                a WAV through the whole ear (VAD, endpointing, readers) at real speed (the voice env)
    python -m core.hear --wake-check [folder]   missed and false wakes on clips made here (Windows' voices), offline (the voice env)
    python -m core.hear                         the engine on its pipes (Core starts it)
"""
import base64
import io
import itertools
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections import deque
from difflib import SequenceMatcher
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("CT2_USE_MKL", "0")  # before anything loads CTranslate2: oneDNN, not Intel MKL, as MOM's engine since 2026-11-16 (ADR-0036).
#                                            MKL commits packed copies of the layers it barely touches: the live ear held 1.48 GB, 0.29 GB without it
#                                            (2026-11-20, measured with the owner's go-ahead: the same words, MKL 6% slower; ADR-0037). CT2_USE_MKL=1 overrides.
from . import PLACE, hinglish, voice as voices
from .audio import Capture, Cleaner, Voices, leave, loud, similar, step_back

RATE = 16000
CHUNK = 512                         # 32 ms: Silero VAD's window at 16 kHz
SPEECH_ON, SPEECH_OFF = 0.5, 0.35   # VAD probability that is speech / under which a chunk is silence again (hysteresis)
START_S = 0.16                      # speech this long in a row begins a phrase
PREROLL_S = 0.4                     # audio kept from before a phrase began: the first syllable's onset
PAUSE_S = 0.45                      # a pause this long commits the phrase so far (a natural pause, not the end)
# Silence after speech that ends the sentence (core/voice.py PATIENCE), the old pages' patience: measured 2026-10-15, a dictation's
# pauses between sentences ran 1.6-1.9 s, and 1.4 s cut it after the first. A one-step exact command ends sooner: the window asks
# ("finish") once Core says the words so far are one (Monday.early `exact`) and they held still EXACT_END_MS (core/native.py).
END_S = {"quick": 1.4, "normal": 2.4, "relaxed": 3.6}
PARTIAL_EVERY_S = 0.6               # the open phrase is read this often while the owner speaks
PHRASE_MAX_S = 24.0                 # a phrase with no pause this long is committed anyway (Whisper reads 30 s at a time)
WAIT_S = 120.0                      # a session with no speech this long ends quietly (the window opens the next)
HOLD_END_S = 60.0                   # push-to-talk (patience "hold"): the release ends the sentence (finish); a minute of silence anyway
MIC_IDLE_S = 3.0                    # the microphone closes when no sentence has wanted it this long
MIC_OPEN_S = 3.0                    # how long Windows gets to open the microphone, and the one before it to close
MIC_RETRY_S = 15.0                  # after a lasting microphone failure (none, muted, blocked) the ear tries it again this often by itself
#                                     (2026-10-27; until then the window stood down and the owner had to press Ctrl+M)
GAP_MAX_S = 30.0                    # what is said between one sentence's end and the next one's start is kept this long (in memory, with
#                                     its VAD verdicts) for the next sentence. 2026-10-27, the deaf gap: the microphone closed when a
#                                     sentence was over while its phrases were still being read, 1-15 s after every room phrase, and
#                                     "Monday" said then was never heard
MODEL_DIR = Path(os.environ.get("MONDAY_EAR_DIR") or os.path.join(PLACE, "voice"))  # whisper-<name> folders (plain files, on E:)
# ponytail: base.en by default. small.en reads names and accents better, but needs ~1 GB more free memory than this PC has had
# (2026-10-15: commit 0.5-1.5 GB free, its load failed in MKL); "MONDAY_EAR_MODEL=small.en,base.en" tries it first, once its
# whisper-small.en folder is back on E: (unused, it went to the Recycle Bin on 2026-10-20: the owner, "remove which one is not in use").
MODELS = tuple(m.strip() for m in os.environ.get("MONDAY_EAR_MODEL", "base.en").split(",") if m.strip())
THREADS = 4                         # CTranslate2's CPU threads
# The owner's own words on the NVIDIA card (2026-12-22: "it should be like … instantaneously"). Measured here: Whisper small, beam 5, reads a phrase in
# 0.20-0.37 s there; base.en on the CPU takes 0.41-0.6 s and wrote their "write hello" as "Right hello". So a phrase said to Monday is read carefully every
# FAST_EVERY_S while it is still being said. The wake phrase stays base.en's on the CPU: the room's talk never wakes the card.
FAST_DIR = MODEL_DIR / "whisper-small"
CUDA_DIR = MODEL_DIR / "cuda"       # NVIDIA's cublas64_12 + cublasLt64_12 (hard links to Ollama's copy: no space, and they stay when Ollama changes)
FAST_EVERY_S = 0.3
CLIP_MAX_S = 75.0                   # a finished recording read whole (op "read": the phone's Talk, core/pocket.py) is at most this long
CLIP_PHRASE_S = 15.0                # ...its phrases joined up to this much before they are read: fewer calls, and the reader hears more around each word
# The card's reader reserves 1.4 GB, so it is a process of its own (Card): it starts when FAST_ROOM_MB is left to hand out and ends when less than
# FAST_KEEP_MB is, and all of it comes back (put away inside the ear, 0.3 GB did). 2026-12-23: with the owner's other apps 452 MB were left.
FAST_ROOM_MB, FAST_KEEP_MB = 3000, 800
BEAM_COMMIT, BEAM_PARTIAL = 5, 1
NO_SPEECH = 0.6                     # a segment Whisper itself doubts is speech, read with low confidence: noise, dropped
NAME_CLIP_S = 2.0                   # ...unless the clip is this short and the reading is the name: a half-second "Monday" (2026-10-27)
NAME_WORDS = 3                      # the second look's bare name counts when the quick look read at most this many words (a lone name,
#                                     misread: "I'm on day"; a room sentence read whole, with the name hallucinated over it: room)
GOOGLE_URL = "https://www.google.com/speech-api/v2/recognize"
def env_key(name):
    """A key from the real environment, else from the app's .env, where every key of Monday's lives (the owner, 2026-10-29: never in the
    code). ponytail: not jev.read_env_file: the ear runs in its own voice environment and imports nothing of Core's."""
    v = (os.environ.get(name) or "").strip()
    if v:
        return v
    try:
        for line in (Path(__file__).resolve().parent.parent / ".env").read_text(encoding="utf-8-sig").splitlines():
            k, sep, val = line.strip().partition("=")
            if sep and k.strip().removeprefix("export ").strip() == name:  # (jev.read_env_file reads the shell's form too)
                return val.strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


# Google's recognizer's key (MONDAY_GOOGLE_SPEECH_KEY in .env: the free key the SpeechRecognition library ships for recognize_google,
# for personal use; Google may limit or end it, then Whisper reads and the final's note says why). None in .env: Whisper reads.
GOOGLE_KEY = env_key("MONDAY_GOOGLE_SPEECH_KEY")
GOOGLE_TIMEOUT_S = 6.0              # measured 2026-10-15 from this PC: 0.8 s for a 1.5 s phrase, 1.6 s for 5 s
# (Parakeet, the 661 MB careful reader of 2026-10-20, went that night: the owner, "if we are using the Google recognizer, delete them";
#  its folder is in the Recycle Bin. Whisper stays: the live words while the owner speaks, the wake phrase on this PC, and the reading
#  when Google answers nothing.)
WAKE_S = 8.0                        # "okay Monday" said alone: the next sentence that begins this soon is let in (core/monday.py WAKE_S)
WAKE_MIN_SPEECH_S = 0.30            # a phrase's audio must hold at least this much speech (after PREROLL_S of silence before it) to be
#                                     a wake phrase: a cough or a click trips the VAD and can be read as the name by a primed Whisper, but
#                                     its speech content is 0.10-0.25 s; a real "Monday" takes at least 0.35 s (2026-11-24, the owner:
#                                     "when im having a cough the wisperflow starts"). A cough that is somehow longer than this is still
#                                     refused by the second look (NAME_WORDS) or the voice gate.
BARGE_S = 0.24                      # speech this long in a row over Monday's own voice is the owner interrupting: it stops, and what they say is for Monday (2026-11-07, ADR-0032).
#                                     Over the speakers it is safe to hear: this laptop's driver cancels them in the microphone's default mode (measured, the ADR)
VOICE_SAME = 0.25                   # a phrase with the wake phrase in it passes the voice gate at this similarity to the owner's voiceprint or over. Measured 2026-11-10 on
#                                     their reading (default mic mode, cut as the ear cuts a phrase): 1 s of their speech scored .26-.73, 1.5 s .47-.82; other voices
#                                     (3 synthetic, a Windows voice) never over .09. It was .15 from 2026-11-19 (a logged owner-like wake at .21 had been
#                                     rejected) to 2026-11-21: that day the room and a video passed it eight times at .18-.42 while the owner's own commands
#                                     scored .31-.50, and the owner said "yes do it" to .25 (four of the eight would have stopped here; the rest are Core's
#                                     "said to me?" to stop, Monday._gesture_doubt)
VOICE_NEAR = 0.18                   # from here up to VOICE_SAME the voice can't be told: what it says decides. The sentence goes on marked like the bare name's, so Core
#                                     lets it in only when Jev is sure it was said to Monday (Monday._gesture_doubt); it is read on this PC and starts nothing early.
#                                     2026-12-30, 13 days of the log: 19 of the 29 voices at .25-.30 were real requests, as many in a hundred as over .30, and most
#                                     scores of all lay at .20-.25, dropped without a word; .15-.20 is the valley between the owner and the room (.10-.15)
VOICE_GATE_MIN_S = 1.85             # a phrase shorter than this (under ~1 s of speech with the ear's 0.4 s before and 0.45 s after it) is too little voice to refuse on:
#                                     a bare half-second "Monday" of theirs scored anywhere from .05 to .65
VOICE_LOCKED = 0.45                 # the PC locked (docs/adr/0045): only the owner gets in, so the bar is the owner's own: 1.5 s of their speech .47-.82 (above), the
#                                     room and a video .18-.42 (above); 2026-11-29, the real ear on Windows' voices: Zira's own sentence .87, David's against hers .30
VOICE_LOCKED_MIN_S = 2.5            # ...over at least this much of the sentence (~1.6 s of speech), its phrases together: 1 s of the owner scored as low as .26
LEARN_S, LEARN_CUT_S = 15.0, 3.0    # "learn my voice": this much of the owner talking where they really sit, in pieces as long as the phrases they are compared with later
LEARN_SAME, LEARN_LEAST = 0.45, 4   # ...each piece this like the others together, and so many of them, or it isn't one voice. 2026-12-30: their voice came from one meeting's recording,
#                                     and in daily use none of 60 phrases reached VOICE_LOCKED: the bars stay, the sample was the wrong one
_WAKE_LEAD = r"(?:o\.?\s?k\.?|okay|okey|oh\s?kay|hey|hi|hello|yo)"
_ROOM_AFTER = r"(?:\W+(?:is|was|are|were|will|would|has|had|and|or|the|next|last|this|to|till|until|through|morning|night|afternoon|evening)\b|'s\b)"
FILLERS = re.compile(r"(?<![\w.])(?:u+m+|u+h+|e+r+m+|h+m+)\b[,.]?\s*", re.I)  # the sounds between words, not words ("mm" stays: 5 mm)
LOOP = re.compile(r"\b((\w+(?:[\s,']+\w+){0,2})[\s,.!?]*)(?:\2\b[\s,.!?]*){3,}", re.I)  # a phrase of 1-3 words 4+ times in a row: Whisper looping, not a person
DANGLING = re.compile(r"\b(?:and|then|or|but|to|so|with|the|a|an|of|for|by|in|on|from)\W*$", re.I)  # words that say more is coming
OPENS = r"\b(?:open|launch|start|go\s+to|navigate\s+to|visit|switch\s+to|focus|bring\s+up|pull\s+up)\b"  # words that open something: read carefully from
#                                     then on, which costs what a quick look does here (0.44 s and 0.42 s, 2026-12-22)
CLOSED = re.compile(OPENS + r"\s+\S.*?\b(?:and|then)\b", re.I)  # a part that opens something, whole
#                                     while the sentence goes on: the "and" after it says its name is over (Engine._ahead; the owner, 2026-12-22: "if i said open
#                                     it and still saying then it should … opened it without completing the sentence")
DANGLING_S = 5.0                    # a sentence that stops on one of them waits this long for the rest (2026-10-20: "open YouTube and")
# -- the wake-check (python -m core.hear --wake-check, 2026-10-27): missed and false wakes measured on clips made here, repeatably ----
WAKE_DIR = Path(__file__).resolve().parents[1] / "data" / "test" / "ear"  # the ear's fixtures; the clips are built once into wake/
WAKE_CLIPS = (  # name; what is said (parts, WAKE_GAP_S of silence between them); the words expected after the name (None: a negative,
    #           it must not wake); whether the wake must be `named` (True), must not be (False), or either (None: one breath or two)
    ("monday", ("Monday",), "", True), ("monday-dot", ("Monday.",), "", True),
    ("monday-comma-notepad", ("Monday, open Notepad",), "open notepad", None), ("monday-chrome", ("Monday open Chrome",), "open chrome", None),
    ("hey-monday-time", ("hey Monday what time is it",), "what time is it", False), ("okay-monday", ("okay Monday",), "", False),
    ("monday-pause-notepad", ("Monday", "open Notepad"), "open notepad", True),
    ("holiday", ("Monday is a holiday",), None, None), ("mondays", ("Mondays are busy",), None, None),
    ("morning", ("see you Monday morning",), None, None), ("money", ("money",), None, None),
    ("mandy", ("Mandy, open the door",), None, None), ("sunday", ("Sunday, open Notepad",), None, None))
WAKE_ROOM = ("short", "pauses", "long", "minute")  # the fixtures as they are: speech without the name, so negatives too
WAKE_VOICES = ("Zira", "David")     # Windows' own voices (System.Speech), by first name; the installed ones are used
WAKE_LEVELS_DB = (-20.0, -35.0)     # the voice's peak, dBFS: a normal recording, and the owner's quiet laptop microphone
WAKE_NOISE_DB = -25.0               # long.wav under every other clip, this far under the voice's peak: a room with a TV on
WAKE_GAP_S = 3.0                    # the silence between a clip's parts ("Monday", then "open Notepad")


# Hot-path caches — invalidated atomically when the owner changes their alias list (at most once per settings save).
# On every phrase the entire call chain costs exactly two attribute reads and two dict.get() calls: O(1) strict.
#
# _RX_CACHE   : aliases_tuple -> {"wake","led","again","once"} for each distinct `name` string (always one: "Monday")
# _NAMES_CACHE: aliases_tuple -> {"names": tuple, "own": tuple}
#
# The cache key is voices.WAKE_ALIASES itself — a plain tuple attribute read, no allocation, no iteration.
# A miss (aliases changed) calls the O(k) helpers once and stores the result; every subsequent call is O(1).
_RX_CACHE: dict = {}     # aliases_tuple -> {name_str -> {"wake","led","again","once"}}
_NAMES_CACHE: dict = {}  # aliases_tuple -> {name_str -> {"names": tuple, "own": tuple}}

# Constant regex compiled once at import time — the lead-word pattern at the start of heard_name.
# It never changes (no alias data in it), so there is nothing to cache: one compile, used forever.
_HEARD_NAME_RX = re.compile(rf"^(?:\W*{_WAKE_LEAD}\b)?\W*([^\W\d_]+)", re.I)

# Word counter for second_look: counts "word" tokens without building a list (re.subn returns (new_str, count)).
_WORD_RX = re.compile(r"[A-Za-z0-9']+")


def _names_for(name):
    """O(1): two attribute reads + one dict.get(). Returns wake_names tuple + pre-filtered own-names tuple."""
    aliases = voices.WAKE_ALIASES          # attribute read — no call, no allocation
    inner = _NAMES_CACHE.get(aliases)
    if inner is not None:
        cached = inner.get(name)
        if cached is not None:
            return cached
    else:
        _NAMES_CACHE.clear()               # aliases changed: drop stale entry
        inner = {}
        _NAMES_CACHE[aliases] = inner
    names = voices.wake_names(name)        # O(k) — only on a miss
    own   = tuple(n for n in names if n.lower() != "monday" and " " not in n and len(n) >= NAME_MIN)
    result = {"names": names, "own": own}
    inner[name] = result
    return result


def _rx_for(name):
    """O(1): two attribute reads + one dict.get(). Returns four compiled regex objects."""
    aliases = voices.WAKE_ALIASES          # attribute read — no call, no allocation
    inner = _RX_CACHE.get(aliases)
    if inner is not None:
        cached = inner.get(name)
        if cached is not None:
            return cached
    else:
        _RX_CACHE.clear()                  # aliases changed: drop stale entry
        inner = {}
        _RX_CACHE[aliases] = inner
    names = _names_for(name)["names"]      # O(1) — _NAMES_CACHE already populated above
    n    = _name_rx_str(names)
    bare = _name_rx_str(names, plural=False)
    result = {
        "wake":  re.compile(rf"(?:\b{_WAKE_LEAD}\W*{n}\b|^\W*{bare}\b(?!s)(?!{_ROOM_AFTER}))\W*", re.I),
        "led":   re.compile(rf"\b{_WAKE_LEAD}\W*{n}\b", re.I),
        "again": re.compile(rf"^\W*(?:{_WAKE_LEAD}\W*)?{n}\b\W*", re.I),
        "once":  re.compile(rf"\W*{bare}\W*", re.I),
    }
    inner[name] = result
    return result


def _name_rx_str(names_tuple, plural=True):
    """Pattern string for a pre-resolved names tuple — called only on a cache miss (settings change), never on the hot path."""
    parts = []
    for n in names_tuple:
        parts.append(r"m[ou]n[\s-]?d[aeiy]{1,2}" + ("s?" if plural else "") if n.lower() == "monday"
                     else re.escape(n).replace(r"\ ", r"[\s-]+"))
    return "(?:" + "|".join(parts) + ")"


def wake_rx(name):
    """The wake phrase in a reading: "okay" / "OK" / "hey" / "hi", then the name as the readers write it ("Okay, Monday." "OK Mon-day"),
    anywhere; or the name alone opening the phrase, said to Monday ("Monday, what time is it?", "Monday open Chrome": the owner,
    2026-10-20, "when I say Monday, it should sense"; the room talking about it, "Monday is a holiday", "Monday morning…", isn't).
    The compiled object is cached by aliases tuple so callers pay one attribute read + one dict lookup on every phrase — O(1) strict."""
    return _rx_for(name)["wake"]


def _name_rx(name, plural=True):
    """The name as the readers write it. Uses the names cache — O(1) on the hot path."""
    return _name_rx_str(_names_for(name)["names"], plural)


NAME_MIN = 4  # the owner's own name for Monday is heard near (heard_name) from this many letters; a shorter one ("Max") only exactly


def heard_name(text, name):
    """A reading with the owner's own name for Monday spelled as they meant it (2026-11-20, "I can call you anything … and then too you
    can understand me"): a reader writes a name it doesn't know as it sounds ("Jervis, open Notepad" for Jarvis). The phrase's first
    word, or the one after "okay" / "hey", becomes the one-word name it is NAME_NEAR alike (letters, the same first letter; two names
    as near: neither). Never Monday's own name: its spellings are _name_rx's, and its look-alikes ("Mandy", "money") stay out."""
    own = _names_for(name)["own"]          # O(1): pre-filtered tuple from the names cache
    m = _HEARD_NAME_RX.match(text or "") if own else None   # module-level compiled constant — no re.compile call
    if not m:
        return text
    word = m.group(1).lower()
    near = sorted((SequenceMatcher(None, word, n.lower()).ratio(), n) for n in own if n[0].lower() == word[0])
    if near and NAME_NEAR <= near[-1][0] < 1 and (len(near) == 1 or near[-1][0] > near[-2][0]):
        return text[:m.start(1)] + near[-1][1] + text[m.end(1):]
    return text


def after_wake(text, name):
    """The words after the wake phrase in one reading, "" for the phrase alone, None when it isn't there (whatever came before it is
    dropped: room talk, never Monday's). Said again ("Monday, Monday, hey Monday, play …", live 2026-10-20: the repeats kept the request
    from being read as a command), the name goes too."""
    text = heard_name(text, name)
    rx = _rx_for(name)
    m = rx["wake"].search(text or "")
    if not m:
        return None
    again = rx["again"]
    rest = text[m.end():].strip()
    while (m := again.match(rest)) and m.end():
        rest = rest[m.end():].strip()
    return rest


def opens_with_wake(text, name):
    """Does this reading begin with the wake phrase, nothing said before it? Only such a phrase goes to a reader off this PC whole
    (Engine._do): what the room said before the name, in the same breath, never leaves this PC."""
    text = heard_name(text, name) or ""
    m = wake_rx(name).search(text)
    return bool(m) and not has_words(text[:m.start()])


def led(text, name):
    """Is the wake phrase in this reading "okay" / "hey" / "hi" + the name, said to Monday on purpose, not the bare name? The bare name
    alone opens the ear too, but what it lets in is marked (`named`): Core asks Jev whether that is said to Monday (Monday._gesture_doubt;
    2026-10-21 it opened nothing, after the room's "Monday" let room talk in as tasks; 2026-10-22 the owner: "if im saying only monday
    hen too it cant")."""
    return bool(_rx_for(name)["led"].search(heard_name(text, name) or ""))


def second_look(first, second, name):
    """The wake phrase in a second reading (beam 5, told to expect the name) where the quick look (`first`) found none -> the words after
    it, or None. "okay / hey" + the name counts as it did (2026-10-21); the bare name too since 2026-10-27 (a half-second "Monday" was
    read as "Mandy", "money", or nothing: core.log 10-22 to 10-27, 3844 sessions, none ended on the name alone), but only alone, said
    once, and only when the quick look read at most NAME_WORDS words: a reader told to expect the name hears it in a name like it
    ("Mandy, open the door" came back "Monday, open the door"), over a room sentence read whole, and where it made it up it echoes
    its prompt ("money" came back "Monday, Monday, Monday"; the real name once: the wake-check, 2026-10-27). The name with a request
    in one breath is the quick look's to hear (it does, with the names to expect). What the bare name lets in this way is marked
    `named`: Core asks Jev whether what follows is said to Monday (core/voice.py wake_sure)."""
    second = heard_name(second, name)
    rest = after_wake(second, name)
    if rest is None or led(second, name):
        return rest
    once = _rx_for(name)["once"].fullmatch(second or "")   # fullmatch on the cached compiled object — no recompile
    if not once:
        return None
    _, word_count = _WORD_RX.subn("", first or "")         # subn returns (str, count) — no list allocation
    return "" if word_count <= NAME_WORDS else None


def tidy(text):
    """Wispr Flow's kind of clean-up, the safe part: "um", "uh", "erm", "hmm" out, spaces and a dangling comma fixed, and a stop that a
    pause put mid-sentence made a comma ("Hello World. then save it": Whisper starts a real sentence with a capital, 2026-11-20)."""
    t = FILLERS.sub("", text or "")
    t = LOOP.sub(r"\1", t)  # Whisper's loop: "Call it, call it, call it, call it, call it." (a MOM line, 2026-11-10) once
    t = re.sub(r"\s+([,.!?])", r"\1", re.sub(r"\s{2,}", " ", t)).strip(" ,")
    t = re.sub(r"(?<=[a-z0-9])\.\s+(?=[a-z])", ", ", t)
    return t[:1].upper() + t[1:] if t[:1].islower() and (text or "")[:1].isupper() else t


class Endpointer:
    """One sentence from the VAD's verdicts. feed(chunk, p) -> actions: ("speech",), ("partial", chunks), ("commit", chunks), ("end",).
    The chunks of every commit, in order, are all the audio from a phrase's pre-roll to its end: nothing is read twice or lost."""

    def __init__(self, end_s, dt=CHUNK / RATE):
        self.end_s, self.dt, self.every = end_s, dt, PARTIAL_EVERY_S
        self.pre = deque(maxlen=round(PREROLL_S / dt))
        self.phrase, self.run, self.quiet, self.since, self.waited = [], 0, 0.0, 0.0, 0.0
        self.speaking = self.heard = self.over = False

    def feed(self, chunk, p):
        if self.over:
            return []
        if not self.speaking:
            self.pre.append(chunk)
            self.run = self.run + 1 if p >= SPEECH_ON else 0
            if self.run * self.dt >= START_S - 1e-9:
                self.speaking = self.heard = True
                self.phrase, self.quiet, self.since = list(self.pre), 0.0, 0.0
                self.pre.clear()
                return [("speech",)]
            if self.heard:
                self.quiet += self.dt
                return self._end() if self.quiet >= self.end_s else []
            self.waited += self.dt
            return self._end() if self.waited >= WAIT_S else []
        self.phrase.append(chunk)
        self.quiet = self.quiet + self.dt if p < SPEECH_OFF else 0.0
        self.since += self.dt
        if self.quiet >= PAUSE_S or len(self.phrase) * self.dt >= PHRASE_MAX_S:
            return [("commit", self.take())]
        if self.since >= self.every:
            self.since = 0.0
            return [("partial", list(self.phrase))]
        return []

    def take(self):
        """The open phrase, committed (the sentence goes on: a pause, or a phrase PHRASE_MAX_S long)."""
        out, self.phrase, self.speaking, self.run = self.phrase, [], False, 0
        return out

    def _end(self):
        self.over = True
        return [("end",)]


# -- the engine (the voice environment's Python) ---------------------------------------------------------------------------------
OUT, LOCK = sys.stdout, threading.Lock()


def emit(**ev):
    with LOCK:
        try:
            OUT.write(json.dumps(ev) + "\n")
            OUT.flush()
        except (OSError, ValueError):  # Core closed its end (it stopped or restarted): no one left to tell, so the ear ends, quietly
            try:
                if Card.now:
                    Card.now.close()
            finally:
                leave()


def once(encode):
    """Whisper's encoder, its last answer kept: a phrase looked at twice is the same sound (2 to 2.8 of a reading's 2.3 to 4.4 CPU seconds, 2026-12-25)."""
    import numpy as np
    last = [None]

    def kept(sound):
        was = last[0]  # (in one piece: another thread may read a clip meanwhile)
        if was is None or not np.array_equal(was[0], sound):
            last[0] = was = (sound, encode(sound))
        return was[1]
    return kept


def load_model(names=None, threads=THREADS):
    """The first of `names` (MODELS: the ear's) that loads -> (model, name, seconds); raises with every reason when none does."""
    os.environ.setdefault("KMP_BLOCKTIME", "0")  # its threads (Intel's libiomp5md) rest when they have nothing to do: by default they spin on after each step. The same words
    #                                              in the same time for 15.7 CPU s instead of 28 to 31 (2026-12-25). Read when the library starts: before the import
    from faster_whisper import WhisperModel
    why = []
    for name in names or MODELS:
        t = time.monotonic()
        try:
            m = WhisperModel(str(MODEL_DIR / f"whisper-{name}"), device="cpu", compute_type="int8", cpu_threads=threads)
            m.encode = once(m.encode)
            return m, name, round(time.monotonic() - t, 2)
        except Exception as e:  # missing, or no memory for it (MKL's "failed to allocate"): the next one
            why.append(f"{name}: {str(e)[:160]}")
    raise RuntimeError("; ".join(why) or "no model named")


def room():
    """MB of memory Windows can still hand out before programs fail (its commit limit less what is taken), or None when it can't be told."""
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(x, ctypes.c_ulonglong) for x in ("ram", "ram_left", "limit", "left", "v", "v_left", "ext")]
    m = Status()
    m.size = ctypes.sizeof(m)
    try:
        return m.left >> 20 if ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(m)) else None
    except (AttributeError, OSError):
        return None


def serve_card():
    """`--card`: Whisper small on the NVIDIA card (FAST_DIR), its first slow reading done, on its pipes: a JSON line {how, n} and n bytes of sound -> a JSON line of
    segments. It ends when the ear closes its end, however the ear went."""
    commands, sys.stdout = sys.stdin.buffer, sys.stderr
    try:
        import ctypes
        import numpy as np
        from faster_whisper import WhisperModel
        for dll in ("cublasLt64_12.dll", "cublas64_12.dll"):
            ctypes.WinDLL(str(CUDA_DIR / dll))
        model = WhisperModel(str(FAST_DIR), device="cuda", compute_type="int8_float16")
        list(model.transcribe(np.zeros(RATE, np.float32), language="en", beam_size=BEAM_COMMIT, without_timestamps=True)[0])
    except Exception as e:  # no card, no library, no room on it
        emit(why=str(e)[:160])
        return 1
    give_back()
    emit(why=None)
    for line in commands:
        cmd = json.loads(line)
        try:
            segs = model.transcribe(np.frombuffer(commands.read(cmd["n"]), np.float32), **cmd["how"])[0]
            emit(segs=[{k: getattr(g, k) for k in ("text", "no_speech_prob", "avg_logprob", "compression_ratio")} for g in segs])
        except Exception as e:  # the card is full: said, before it ends (its stderr goes nowhere)
            emit(failed=str(e)[:160])
            leave(1)
    leave()  # (from in here, nothing given back first: with the memory full the freeing alone read hundreds of MB from the disk)


class Card:
    """The card's reader (serve_card), asked like a Whisper model."""
    now = None  # the one running or still loading: ended with the ear, whichever way the ear ends (2026-12-24: 1.3 GB stayed for 2 minutes)

    def __init__(self):
        self.lock = threading.Lock()
        self.p = subprocess.Popen([sys.executable, "-m", "core.hear", "--card"], cwd=str(Path(__file__).resolve().parents[1]), stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=0x08000000 | 0x00004000 if sys.platform == "win32" else 0,
                                  env={**os.environ, "OPENBLAS_NUM_THREADS": "1"})  # (no window, below normal, as the ear itself: stt.ENGINE_FLAGS; one thread's buffers)
        Card.now = self
        self.why = self._answer(120).get("why")

    def _answer(self, seconds):
        late, since = threading.Timer(seconds, self.p.kill), time.monotonic()  # a card that hangs must not take the ear with it
        late.start()
        try:
            line = self.p.stdout.readline()
        finally:
            late.cancel()
        if not line:
            took = time.monotonic() - since
            self.close()
            if took >= seconds:
                raise RuntimeError(f"no answer within {seconds} s: switched off")
            try:
                code = self.p.wait(1)
            except subprocess.TimeoutExpired:  # (its end takes seconds on a PC short of memory)
                code = "not known yet"
            raise RuntimeError(f"the card's reader ended by itself after {took:.1f} s, exit code {code}")
        got = json.loads(line)
        if got.get("failed"):
            raise RuntimeError(f"the card's reader: {got['failed']}")
        return got

    def transcribe(self, audio, **how):
        with self.lock:
            self.p.stdin.write(json.dumps({"n": audio.nbytes, "how": how}).encode() + b"\n" + audio.tobytes())
            self.p.stdin.flush()
            return [SimpleNamespace(**g) for g in self._answer(8)["segs"]], None

    def close(self):
        self.p.kill()  # (not waited for: on a PC short of memory it took over 5 s to go, and that wait's error ended mind_card for good, 2026-12-23)


def load_fast():
    """The card's reader, started when the PC has the memory for it -> (Card, None), or (None, why it isn't there): then the CPU's model reads all."""
    if os.environ.get("MONDAY_EAR_GPU") == "0":
        return None, "switched off (MONDAY_EAR_GPU=0)"
    left = room()
    if left is not None and left < FAST_ROOM_MB:
        return None, f"the PC is short of memory ({left} MB left to hand out, {FAST_ROOM_MB} needed)"
    try:
        card = Card()
        if card.why:
            card.close()
        return (None, card.why) if card.why else (card, None)
    except (OSError, ValueError, RuntimeError) as e:
        return None, str(e)[:160]


def mind_card(eng, say, wait=time.sleep):
    """The card's reader comes and goes with the PC's memory, for as long as the ear runs. `say` hears each change once."""
    told, nap, came = None, 60, 0.0
    while True:
        card, left, pause = eng.fast, room(), 30
        if card is None:
            t = time.monotonic()
            eng.fast, why = load_fast()
            came = time.monotonic()
            now = f"not the graphics card: {why}" if why else f"{FAST_DIR.name} on the graphics card reads what is said to Monday now ({time.monotonic() - t:.1f} s to load)"
            if now.split("(")[0] != told:
                told = now.split("(")[0]
                say(f"ear: {now}"[:200])
            told = told if eng.fast is None else None  # (a reading that failed takes the card away without a word here: its return is said again)
        elif left is not None and left < FAST_KEEP_MB:
            eng.fast = None
            with card.lock:  # (the reading under way ends first)
                card.close()
            # (the PC is full: not loaded again and again while it swings; twice in a minute, 2026-12-23. 2026-12-25: 12 of 17 lives were under ten minutes, 583 s of loading in a day: each short one doubles the pause)
            nap = min(nap * 2, 900) if time.monotonic() - came < 600 else 120
            told, pause = None, nap
            say(f"ear: {left} MB of memory left on the PC: the graphics card's reader is put away, the processor reads until there is room")
        if wait(5 if eng.fast else pause):
            return


class Vad:
    """Silero VAD (faster-whisper's ONNX copy), one chunk at a time, its state carried from chunk to chunk."""

    def __init__(self):
        import numpy as np
        from faster_whisper.vad import get_vad_model
        self.np, self.run = np, get_vad_model().session.run
        self.h, self.c, self.ctx = np.zeros((1, 1, 128), np.float32), np.zeros((1, 1, 128), np.float32), np.zeros(64, np.float32)

    def __call__(self, x):
        out, self.h, self.c = self.run(None, {"input": self.np.concatenate([self.ctx, x])[None, :], "h": self.h, "c": self.c})
        self.ctx = x[-64:]
        return float(self.np.asarray(out).reshape(-1)[0])


def sound_of(data):
    """A recording's bytes (a phone's AAC in MPEG-4; whatever FFmpeg opens) as the ear hears: 16 kHz, one channel, floats. Over CLIP_MAX_S it is refused while
    it is decoded, whatever its header claims. (PyAV came in with faster_whisper, before stdin was read: loaded beside a pending read it could hang for good.)"""
    import av
    import numpy as np
    parts, n = [], 0
    try:
        with av.open(io.BytesIO(data), metadata_errors="ignore") as c:
            to16k = av.AudioResampler(format="s16", layout="mono", rate=RATE)
            for frame in itertools.chain(c.decode(audio=0), [None]):  # (None: what the resampler still holds)
                for f in to16k.resample(frame):
                    parts.append(f.to_ndarray().reshape(-1))
                    n += len(parts[-1])
                if n > CLIP_MAX_S * RATE:
                    raise OverflowError
    except OverflowError:
        raise ValueError(f"That recording is over {CLIP_MAX_S:.0f} seconds: say it in parts.") from None
    except Exception as e:
        raise ValueError(f"That recording can't be read ({type(e).__name__}).") from None
    return np.concatenate(parts).astype(np.float32) / 32768 if parts else np.zeros(0, np.float32)


def clip_phrases(audio, vad):
    """A whole recording's speech, in pieces of up to CLIP_PHRASE_S: the ear's own Endpointer cuts it at the pauses (nothing read twice, nothing lost),
    neighbours are joined, the silence between them left out."""
    import numpy as np
    ep, out, held = Endpointer(1e9), [], []  # (no silence ends it: the recording's end does)
    ep.every, ep.waited = 1e9, -1e9          # (no quick guesses; and WAIT_S of silence at its start doesn't end it either)
    audio = np.concatenate([audio, np.zeros(-len(audio) % CHUNK, np.float32)])
    found = []
    for i in range(0, len(audio), CHUNK):
        x = audio[i:i + CHUNK]
        found += [a[1] for a in ep.feed(x, vad(x)) if a[0] == "commit"]
    if ep.speaking:
        found.append(ep.take())
    for chunks in found:
        if held and (len(held) + len(chunks)) * CHUNK > CLIP_PHRASE_S * RATE:
            out.append(np.concatenate(held))
            held = []
        held = held + chunks
    return out + ([np.concatenate(held)] if held else [])


def has_words(text):
    """Whisper writes "..." for a sound it can't read: that isn't words, and is never sent as a sentence (2026-10-15 it was)."""
    return bool(re.search(r"[^\W_]", text or ""))  # (a letter or a digit of any script: the minutes hear every language, 2026-11-04)


# What Whisper writes for a sound that isn't speech (measured 2026-11-07, docs/adr/0032: hiss, a fan, keys and silence all read "you" from Whisper small, no-speech 0.8,
# log-probability -0.7, which the old test (no-speech over 0.6 AND log-probability under -1.0) let through; real words read no-speech under 0.01, log-probability over -0.2).
NOISE_NO_SPEECH = 0.5        # at or over this, and less sure than SURE_LOGPROB, it is noise
SURE_LOGPROB = -0.35
LOOP_RATIO = 2.4             # compression ratio over this: the same phrase looping, Whisper's other way of making things up
ANY_LANG = "any-ANY"          # "You speak: any language": Whisper hears which one it was (_indic)
HINDI_DOUBT = 0.80            # an English reading under this may have been Hindi: read again in it (_indic). ponytail: not measured on the owner's voice yet; a few clips through --wav say
DROP_CONFIDENCE = 0.15       # under this a reading is dropped, not shown as unclear
STOCK = re.compile(r"^\W*(?:you|thank you|thanks|thanks for watching|thank you for watching|please subscribe|subscribe|bye|okay|ok|hmm|um|uh|ah|oh|"
                   r"thank you for your patience|thanks for your patience|"  # (2026-11-20, live: the end of a sentence the TV was in)
                   r"धन्यवाद|शुक्रिया|सब्सक्राइब|ધન્યવાદ)\W*$", re.I)  # the phrases it reaches for on noise: believed only when it is sure


def confidence_of(seg):
    """A segment's confidence, 0-1: how sure of its words, times how sure it is speech at all."""
    import math
    return math.exp(min(0.0, float(seg.avg_logprob))) * (1.0 - float(seg.no_speech_prob))


def trust(segs, vocab=None):
    """A reading's segments -> (the words Whisper can stand behind, their confidence, why not when there are none). Noise's "you", a looping phrase and a stock phrase it
    isn't sure of are dropped here: silence never becomes confident text. The confidence is by each segment's length."""
    kept, score, chars, why = [], 0.0, 0, None
    for g in segs:
        t = (g.text or "").strip()
        if not t:
            continue
        if g.no_speech_prob >= NOISE_NO_SPEECH and g.avg_logprob < SURE_LOGPROB:
            why = "no speech in it"
            continue
        if getattr(g, "compression_ratio", 0.0) > LOOP_RATIO:
            why = "a looping reading"
            continue
        conf = confidence_of(g)
        if conf < DROP_CONFIDENCE or (STOCK.match(t) and conf < 0.6):
            why = "too unsure"
            continue
        kept.append(t)
        score, chars = score + conf * len(t), chars + len(t)
    text = unglue(" ".join(kept).strip(), vocab)
    if not has_words(text):
        return "", 0.0, why or "no words"
    return text, (score / chars if chars else 0.0), None


def unglue(text, vocab):
    """Whisper, given names to expect, sometimes glues one to the word before it: "OpenKiro" (2026-10-15, with every way of handing
    it the names). A word that ends in a given name, at a lower-to-upper case boundary, is split there, unless the whole word is a
    name: "WhatsApp" and "PowerPoint" stay ("App" and "Point" aren't names)."""
    names = {n.strip().lower() for n in (vocab or "").split(",") if n.strip()}

    def split(m):
        w = m.group(0)
        if w.lower() not in names:
            for i in range(1, len(w)):
                if w[i].isupper() and w[i - 1].islower() and w[i:].lower() in names:
                    return w[:i] + " " + w[i:]
        return w
    return re.sub(r"[A-Za-z]+", split, text) if names else text


NAME_NEAR = 0.8  # a span heard and a name of as many words: this alike, letters only (difflib; Core's own near-match rule), first letters the same
NAME_AFTER = re.compile(r"\b(?:open|close|launch|start|quit|ask|tell|switch to)\s+$", re.I)  # what comes next is an app or an agent: its name's own case


def fix_names(text, vocab):
    """The names Monday expects, as they were meant, in words read without them (Google never had them; WhisperLiveKit's stream didn't
    either, ADR-0037, gone 2026-11-26). A span of words becomes a name when, letters only, it is that name split otherwise
    ("note pad", "whats app"), or when the name has two words or more and the span is as many words, each starting with the same letter,
    spelled within NAME_NEAR of it ("Monday Corps", "Keylo Code", "claude cold"; never "Monday morning" or "Monday more"). Words with a
    comma or a stop between them are never one name. One-word names are left as heard: Core matches the apps it opens itself, and a
    person's "Kira" must not become Kiro. A name already there is left as it is, but given its own case after "open", "ask"… (NAME_AFTER:
    "open notepad" is Notepad, while "write a word" is no Word) (2026-11-20)."""
    names = [n.strip() for n in (vocab or "").split(",") if n.strip()]
    if not names or not text:
        return text
    key = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())  # noqa: E731
    forms = [(n, key(n), n.split()) for n in names]
    known = {(k, len(w)) for _, k, w in forms}
    words = list(re.finditer(r"[A-Za-z0-9]+(?:['.+#-][A-Za-z0-9]+)*", text))
    out, pos, i = [], 0, 0
    while i < len(words):
        step, name = 1, None
        for k in (3, 2, 1):
            span = words[i:i + k]
            if len(span) < k or any(text[a.end():b.start()] != " " for a, b in zip(span, span[1:])):
                continue
            heard = key(text[span[0].start():span[-1].end()])
            if (heard, k) in known:  # a name already: its own case where an app or an agent is named
                step = k
                if NAME_AFTER.search(text[:span[0].start()]):
                    name = next(n for n, nk, nw in forms if nk == heard and len(nw) == k)
                break
            near = sorted((SequenceMatcher(None, heard, nk).ratio(), n) for n, nk, nw in forms
                          if (nk == heard and k > len(nw) and len(nk) >= 5)
                          or (len(nw) == k >= 2 and len(nk) >= 6 and all(a.group(0)[0].lower() == b[0].lower() for a, b in zip(span, nw))))
            near = [x for x in near if x[0] >= NAME_NEAR]
            if near and (len(near) == 1 or near[-1][0] > near[-2][0]):  # (two names as near: neither)
                step, name = k, near[-1][1]
                break
        if name:
            out.append(text[pos:words[i].start()] + name)
            pos = words[i + step - 1].end()
        i += step
    return "".join(out) + text[pos:]


def google_said(body):
    """Google's answer (one JSON object per line; the first is often {"result":[]}) -> (its best reading, its confidence or None); ("", None): no words heard."""
    for line in (body or "").splitlines():
        try:
            res = json.loads(line).get("result") or []
        except (ValueError, AttributeError):
            continue
        alts = (res[0].get("alternative") or []) if res else []
        if alts:
            return (alts[0].get("transcript") or "").strip(), alts[0].get("confidence")
    return "", None


def google_read(audio, lang="en-US", sure=False, timeout=GOOGLE_TIMEOUT_S):
    """One phrase (16 kHz float samples) through Google's free recognizer -> (its reading, None), "" when it heard no words, or
    (None, why) when it couldn't be asked or didn't answer. `sure`: (reading, Google's confidence or None, why) for a caller that weighs it (MOM)."""
    def out(text, conf, why):
        return (text, conf, why) if sure else (text, why)
    if not GOOGLE_KEY:
        return out(None, None, "no MONDAY_GOOGLE_SPEECH_KEY in .env")
    import io
    import requests
    import soundfile as sf
    buf = io.BytesIO()
    sf.write(buf, audio, RATE, format="FLAC", subtype="PCM_16")
    try:
        r = requests.post(GOOGLE_URL, params={"output": "json", "lang": lang or "en-US", "key": GOOGLE_KEY, "pFilter": "0"},
                          data=buf.getvalue(), headers={"Content-Type": f"audio/x-flac; rate={RATE}"}, timeout=timeout)
    except requests.RequestException as e:
        return out(None, None, f"Google's recognizer didn't answer ({type(e).__name__})")
    if r.status_code != 200:
        return out(None, None, f"Google's recognizer said HTTP {r.status_code}")
    return out(*google_said(r.text), None)


CLOUD = {"google": "Google's recognizer"}  # the reader off this PC: only ever given a phrase said to Monday (the one that opens with its name, in the
#                                         owner's voice once Monday knows it, and those after it). Groq's Whisper and WhisperLiveKit went 2026-11-26
#                                         (the owner: "remove the grok one" and WhisperLiveKit; Wispr Flow reads, core/flow.py)


class Sentence:
    def __init__(self, sid, end_s, vocab=None, reader="whisper", lang="en-US", wake=None):
        self.sid, self.ep, self.words, self.gone, self.t0 = sid, Endpointer(end_s), [], False, time.monotonic()
        self.voiceprint = None  # the owner's voice, when the ear is to wake only for it (Engine.same_voice)
        self.voice_due = None  # the name said alone, too short to tell whose voice: told with the phrase after it (2026-11-10: the owner pauses after "Monday")
        self.locked = self.mine = False  # the PC is locked: only the owner's voice gets in (docs/adr/0045); its voice was compared and is theirs
        self.near = False  # a voice between VOICE_NEAR and VOICE_SAME: what it says decides (Core, Jev)
        self.refused = None  # why the voice gate said no ("other", "unsure", "unknown": same_voice), for what the window says
        self.vocab = (vocab or "").strip() or None
        self.reader, self.lang, self.read_by, self.note = reader, lang, set(), None  # read_by: who read its phrases
        self.wake, self.awake = wake or None, not wake  # the name the wake phrase holds; heard yet (always, with no phrase asked)
        self.heard_phrase = False  # the wake phrase was heard in this sentence itself (not carried in by a clap or an earlier "okay Monday")
        self.closed, self.look, self.opens = 0, 0, False  # Engine._ahead: how many parts of the open phrase Core was told of; how many more looks before the
        #                                                    wake phrase it may have; its last reading opens something
        self.last = self.told = ""  # (the open phrase, _ahead) its last reading; what Core was told of it
        self.named = False  # opened by the bare name alone, not "okay Monday" (`led`): what it lets in is asked about (Core, Jev)
        self.left = float("inf")  # let in before a word of it: the chunks it still has to begin in (counted in sound: a full PC runs late)
        self.end_s, self.bare = end_s, False  # its own patience; waiting for the rest ("okay Monday" alone, or words that stop on "and")
        self.n = {"speech": 0, "partial": 0, "commit": 0, "room": 0}


class Engine:
    """Sentences over the microphone: the audio thread feeds the VAD and the Endpointer; one reader thread reads (the commits in
    order, and only the newest partial)."""

    def __init__(self, model, vad, mic_factory, fast=None):
        import numpy as np
        self.sure = 1.0  # how sure the last reading here was (read)
        self.np, self.model, self.vad, self.fast = np, model, vad, fast  # fast: Whisper on the graphics card, or None (load_fast)
        self.cur, self.jobs, self.partial, self.cv, self.reading = None, deque(), None, threading.Condition(), False
        self.finishing = None  # a sentence over at the microphone, waiting for its reader (its final): the microphone stays open meanwhile
        self.talking, self.barge_run, self.barged = False, 0, False  # Monday's own voice is playing; speech heard over it so far; said once per stretch
        self.voices = None  # the speaker model, loaded the first time the voice gate needs it
        self.gap = deque(maxlen=round(GAP_MAX_S * RATE / CHUNK))  # (chunk, VAD verdict) heard while no sentence is open: the next one's
        self.awake_until = 0.0  # "okay Monday" said alone: the next sentence that begins before this is let in
        self.awake_named = False  # ...and it was the bare name alone: that sentence is marked `named` as it is let in
        self.voice_due = None  # ...and its voice, still to be told with that sentence's first phrase (Sentence.voice_due)
        self.locked = False  # Core: the PC is locked (docs/adr/0045)
        self.learn = None  # "learn my voice": the pieces of it so far [(voice, seconds)], else None
        self.hushed = float("-inf")  # when Monday's own voice last stopped
        self.mic = mic_factory(self)
        threading.Thread(target=self._reader, name="ear-reader", daemon=True).start()

    # the owner's side (Core's commands)
    def start(self, sid, patience, vocab=None, reader="whisper", lang="en-US", wake=None, voiceprint=None, locked=False):
        self.cancel(None, "another session starts (one ear)")  # (the sentence capturing now; one waiting for its reader keeps its final)
        hold = patience == "hold"  # push-to-talk is said to Monday on purpose: no phrase
        if hold:
            self.gap.clear()  # ...and begins at the key, not with what the room said before it
        s = self.cur = Sentence(sid, HOLD_END_S if hold else END_S.get(patience, END_S["normal"]), vocab,
                                reader if reader == "google" else "whisper", lang or "en-US", None if hold else wake)
        s.voiceprint = voiceprint or None
        if self.fast:
            s.ep.every = FAST_EVERY_S
        s.locked = self.locked = bool(locked)
        err = self.mic.want()
        if err:
            self.cur = None
            emit(type="error", sid=sid, code=err[0], message=err[1])
            emit(type="end", sid=sid)
            return
        emit(type="start", sid=sid)
        if s.wake and time.monotonic() < self.awake_until:  # "okay Monday" alone, a moment ago: this sentence is let in
            s.left = float("inf") if s.ep.heard else len(self.gap) + round(WAKE_S * RATE / CHUNK)  # (from here on, not from what was heard while the name was read; the owner's own began 1.1 to 5.4 s after it)
            s.awake, s.named, self.awake_until, s.voice_due = True, self.awake_named, 0.0, self.voice_due
            emit(type="wake", sid=sid, carried=True, **({"named": True} if s.named else {}))
        if hold or s.wake and s.awake:  # (not every session of an ear without a wake phrase)
            self._warm()
        self.voice_due = None
        self._lock_gate(s)
        emit(type="log", text=f"ear: session open (patience {patience or 'normal'}, end after {s.ep.end_s} s of silence, "
                              f"{len(s.vocab.split(', ')) if s.vocab else 0} names expected, read by {s.reader}"
                              + (f", only after {voices.wake_phrases(s.wake)})" if s.wake and not s.awake else ")"))

    def awake(self, seconds):
        """Core heard the owner's name another way (two claps, a snap: Monday.gesture_awake, 2026-10-21): the sentence open now is let in,
        else the next one that begins within `seconds` (as after "okay Monday" said alone). Until this op the ear kept its own gate, and
        a clap opened Core's while the sentence never left this process: the owner, "the clapping doesn't work"."""
        with self.cv:
            s = self.cur
            if s is not None and s.wake and (not s.awake or s.left < float("inf")):  # (let in and nothing said yet: a second clap starts its time again)
                s.awake, self.awake_until = True, 0.0
                s.left = float("inf") if s.ep.speaking else round(float(seconds or WAKE_S) * RATE / CHUNK)
                self._lock_gate(s)
                emit(type="wake", sid=s.sid, carried=True)
                self._warm()
            else:
                self.awake_until, self.awake_named, self.voice_due = time.monotonic() + float(seconds or WAKE_S), False, None

    def _warm(self):
        """The owner is let in and about to speak: the card's reader gets its memory back now (it lies with Windows since the loading: give_back), not while their words
        wait for it: 0.3 to 1.4 s on a free PC, over 8 s on a full one (three times on 2026-12-25)."""
        card = self.fast

        def touch():
            try:
                if not card.lock.locked():
                    card.transcribe(self.np.zeros(RATE, self.np.float32), language="en", beam_size=BEAM_COMMIT, temperature=0.0, without_timestamps=True)
            except Exception as e:  # (too slow or gone: the processor reads, and mind_card starts another within seconds, not only after the next sentence met this one)
                if self.fast is card:
                    self.fast = None
                    emit(type="log", text=f"ear: the graphics card didn't wake up ({str(e)[:120]}); the processor reads until it is back")
        if card:
            threading.Thread(target=touch, name="ear-warm", daemon=True).start()

    def lock(self, on, voiceprint=None):
        """Core: the PC locked or unlocked (Monday._lock_watch). Locked, the open sentence lets in only the owner's voice too."""
        with self.cv:
            self.locked, s = bool(on), self.cur
            if s is not None:
                s.locked, s.voiceprint = self.locked, s.voiceprint or voiceprint or None
                if not on and s.voice_due is not None and not len(s.voice_due):  # (unlocked: what the lock alone asked of it is dropped)
                    s.voice_due = None
                self._lock_gate(s)

    def _lock_gate(self, s):
        """Locked (docs/adr/0045, the owner: "for me only"): a sentence let in without a wake phrase told to be the owner's (no phrase asked, a clap,
        speech over Monday's voice, push-to-talk, the phrase said alone before it) has its voice told with its first phrase, before it is read off this PC."""
        if s.locked and s.awake and s.voice_due is None and not s.mine:
            s.voice_due = self.np.zeros(0, self.np.float32)

    def finish(self, sid):
        """End the sentence now with the words heard so far (the open phrase committed first): the window's early end of a one-step
        exact command."""
        s = self.cur
        if not (s and s.sid == sid):
            return
        if not s.ep.heard:  # push-to-talk let go before any speech: nothing to send, the sentence just ends
            self.cancel(sid, "let go before any speech")
            return
        s.ep.over, self.cur, self.finishing = True, None, s
        with self.cv:
            if s.ep.speaking:
                self._queue_commit(s, s.ep.take())
            self._queue(("final", s))

    def cancel(self, sid, why=""):
        s = self.cur
        if s and (sid is None or s.sid == sid):
            s.gone, self.cur = True, None
            emit(type="end", sid=s.sid)
            self._summary(s, why or "cancelled")
        f = self.finishing
        if f and sid is not None and f.sid == sid:  # Core let go of a sentence waiting for its reader: its final goes nowhere
            f.gone, self.finishing = True, None
            emit(type="end", sid=f.sid)
            self._summary(f, why or "cancelled")

    # the audio thread
    def feed(self, x):
        """Every chunk the microphone gives, open sentence or not: it joins `gap`, and a sentence takes the gap in order (what was said
        while the last sentence was still being read is heard first by the next one; with no sentence open, it waits there)."""
        p = self.vad(x)
        self.gap.append((x, p))
        self._barge(p)
        while self.gap and self.cur is not None:
            self._feed(self.cur, *self.gap.popleft())

    def speaking(self, on):
        """Core: Monday's own voice started or stopped."""
        if self.talking and not on:
            self.hushed = time.monotonic()
        self.talking, self.barge_run, self.barged = bool(on), 0, False

    def _barge(self, p):
        """Speech over Monday's own voice is the owner interrupting: Core stops the voice at once, and the sentence they are saying is let in, marked (Jev is asked whether it is
        said to Monday, as after the bare name): it needs no name, because Monday was talking to them."""
        if not self.talking or self.barged:
            return
        self.barge_run = self.barge_run + 1 if p >= SPEECH_ON else 0
        if self.barge_run * CHUNK / RATE >= BARGE_S:
            self.barged = True
            s = self.cur
            emit(type="barge", sid=s.sid if s else None)
            if s is not None and s.wake and not s.awake:
                s.awake, s.named = True, True
                self._lock_gate(s)
                emit(type="wake", sid=s.sid, carried=True, named=True)
            elif s is None:
                self.awake_until, self.awake_named, self.voice_due = time.monotonic() + WAKE_S, True, None

    def _feed(self, s, x, p):
        s.left -= 1
        for act in s.ep.feed(x, p):
            k = act[0]
            if k == "speech":
                if s.left < 0:  # too late for the name said before it (2026-12-25: 15 s after a room's "Buddy", its talk was answered)
                    s.awake, s.named, s.voice_due = False, False, None
                    emit(type="log", text=f"ear: left alone: it began {WAKE_S - s.left * CHUNK / RATE:.0f} s after the ear opened for it ({WAKE_S:.0f} s at most after the name, a clap or an answer)")
                s.left = float("inf")
                s.n["speech"] += 1
                s.look = 2
                if s.bare:  # the owner goes on after "okay Monday": their usual patience again
                    s.bare, s.ep.end_s = False, s.end_s
                emit(type="speech", sid=s.sid, **({} if s.awake else {"before_wake": True}))  # (counted by Core, not shown before the phrase)
            elif k == "partial":
                if not s.awake and not (s.look and s.voiceprint and not s.locked and len(act[1]) * CHUNK >= VOICE_GATE_MIN_S * RATE):
                    continue  # no words on screen before the wake phrase, and none read, but for a look when the voice may be the owner's (_look)
                with self.cv:
                    self.partial = (s, act[1])
                    self.cv.notify()
            elif k == "commit":
                with self.cv:
                    self._queue_commit(s, act[1])
            elif k == "end":
                with self.cv:
                    if s.ep.heard:
                        self.finishing = s  # over at the microphone; its final comes when its phrases are read (the microphone stays open)
                        self._queue(("final", s))
                    else:
                        s.gone = True
                        emit(type="end", sid=s.sid)
                        self._summary(s, "no speech")
                if self.cur is s:
                    self.cur = None

    def mic_failed(self, code, message):
        s, self.cur = self.cur, None
        if s:
            s.gone = True
            emit(type="error", sid=s.sid, code=code, message=message)
            emit(type="end", sid=s.sid)
            self._summary(s, "the microphone failed")

    # the reader
    def _queue_commit(self, s, chunks):
        if self.partial and self.partial[0] is s:
            self.partial = None  # superseded by the commit
        s.n["commit"] += 1
        self._queue(("commit", s, chunks))

    def _queue(self, job):
        self.jobs.append(job)
        self.cv.notify()

    def _reader(self):
        while True:
            with self.cv:
                while not self.jobs and self.partial is None:
                    self.cv.wait()
                if self.jobs:
                    job = self.jobs.popleft()
                else:
                    job, self.partial = ("partial", *self.partial), None
                self.reading = True  # (a job under way: the microphone stays open for it, and WavMic's fast feed waits)
            try:
                self._do(job)
            except Exception as e:  # a reading that fails is said, the next sentence still heard
                s = job[1]
                if not s.gone:
                    s.gone = True
                    emit(type="error", sid=s.sid, code="network", message=f"The speech reader failed: {str(e)[:160]}")
                    emit(type="end", sid=s.sid)
            finally:
                self.reading = False

    def _do(self, job):
        k, s = job[0], job[1]
        if s.gone:
            return
        if k == "final":
            s.gone = True
            text = fix_names(tidy(" ".join(w for w in s.words if w).strip()), s.vocab)
            if s.wake and s.awake and after_wake(text, s.wake) == "":  # the name again and nothing else, in a sentence the name said alone
                text, s.heard_phrase = "", True  # had let in ("Monday" … "Monday"): the phrase, not a request. 2026-11-20 it went to Core as the
                #                                  sentence "Monday" and became a task for Hermes, which the owner had to stop
            if s.locked and s.voice_due is not None and has_words(text):  # locked, and never long enough to tell whose voice: not let in (docs/adr/0045)
                text, s.awake, s.refused = "", False, "unsure"
                s.n["other"] = s.n.get("other", 0) + 1
                self._locked_out(s)
            if has_words(text):
                emit(type="final", sid=s.sid, text=text, reader="+".join(sorted(s.read_by)) or s.reader, note=s.note,
                     **({"woke": True} if s.wake else {}))
            if s.wake and s.awake and s.heard_phrase and not has_words(text):  # "okay Monday" (or the name) alone: the next sentence is let in. Only
                # the phrase heard in it: a sentence a clap carried in that ended with no words opened the next, and the next (2026-11-17: four
                # wordless phrases, then the room's "I don't know what you're saying" answered out loud)
                self.awake_until, self.awake_named, self.voice_due = time.monotonic() + WAKE_S, s.named, s.voice_due
            self._summary(s, "ended" if has_words(text) else "not your voice" if s.n.get("other") and not s.awake else "only the name (Jev asked about what follows)" if s.named and s.awake else
                          "only the wake phrase" if s.wake and s.awake else "nothing for me (no wake phrase)" if s.n["room"] else "no words")
            if self.finishing is s:
                self.finishing = None
            emit(type="end", sid=s.sid)
            return
        if self.learn is not None:
            return self._learn(s, self.np.concatenate(job[2])) if k == "commit" else None
        audio = self.np.concatenate(job[2])  # (as heard, for Whisper: its level-sensitivity is what keeps a far-off talker out of the wake phrase. Brought up, the wake-check's TV
        #                                       at -25 dB was read as words: 26 of 28 wakes and a false one, 2026-11-07)
        text = None
        if k == "commit":
            heard = None
            if not s.awake:  # the wake phrase first: this phrase is read here, and kept, shown or sent nowhere unless it holds it
                like = None if s.locked else self._likeness(s, audio)
                if like is not None and like < VOICE_NEAR:  # another voice (a video's): same_voice would turn it away whatever it says, so it isn't read.
                    s.n["room"] += 1  # (2026-12-24: read twice first, a playing video held four cores. Locked, it is read: its name gets "unlock first".)
                    return
                heard = self.glance(audio, s.vocab, s.wake)  # a quick look (beam 1): most phrases are the room's (2026-10-27)
                rest, second = after_wake(heard, s.wake), False
                if rest is None:  # not read as the phrase: once more, carefully, told to expect it (a reading missed "okay Monday",
                    #               2026-10-20; the name alone, 2026-10-27: second_look says what counts)
                    first, second = heard, True
                    names = voices.wake_names(s.wake)
                    hotwords = ", ".join([*(f"Okay {n}" for n in names), *names])
                    heard = self.read(audio, BEAM_COMMIT, hotwords, s.wake)
                    rest = second_look(first, heard, s.wake)
                if rest is None:
                    s.n["room"] += 1
                    return
                # A phrase whose speech content (after the pre-roll silence) is too short to be a word is a cough, a click or
                # other noise — not a wake phrase (2026-11-24: coughs were starting Wispr Flow; a real "Monday" takes ≥ 0.35 s).
                if len(audio) / RATE - PREROLL_S < WAKE_MIN_SPEECH_S:
                    s.n["room"] += 1
                    emit(type="log", text=f"ear: phrase too short to be a wake ({len(audio) / RATE - PREROLL_S:.2f} s < {WAKE_MIN_SPEECH_S} s): cough or noise")
                    return
                if not self.same_voice(s, audio):  # the name, but not in the owner's voice: the room's, or a video's
                    s.n["room"] += 1
                    s.n["other"] = s.n.get("other", 0) + 1
                    self._locked_out(s)
                    return
                s.voice_due = audio if s.voiceprint and (len(audio) < self._least(s) or s.near and not rest) else None  # (a voice near the bar, too: told on more of it, with what follows)
                # the name and more in one breath: those words are the sentence's reader's too, now that the phrase is known to be for
                # Monday, in the owner's voice (2026-11-20: they were this PC's whoever read the rest, so "Monday, open WhatsApp" was
                # always base.en's "Open watch the phone"). Its reading counts when it holds the name too: that says where the words begin
                # (and only a phrase that opens with the name: words the room said before it in the same breath never leave this PC;
                # nor does a phrase too short to tell whose voice it is, `voice_due`: it stays this PC's, as before)
                big = self.cloud(s, audio) if rest and s.voice_due is None and opens_with_wake(heard, s.wake) else None
                again = after_wake(big, s.wake) if big else None
                if again:
                    rest = again
                else:
                    if big:
                        s.read_by.discard(s.reader)  # (its reading held no name: none of its words are in the sentence)
                    if rest and not second:  # at a glance: read carefully here for the words (and whether there are any: the room's
                        again = after_wake(self.careful(audio, s.vocab), s.wake)  # TV after "Monday" isn't)
                        if again is not None:
                            rest = again
                # "Monday." alone opens it as "okay Monday" does, marked (Jev is asked about what follows)
                s.awake, s.named, s.heard_phrase = True, s.near or not rest and not led(heard, s.wake), True
                # which words woke it, and how: the wake phrase itself only, never what else was said. 2026-11-21: eight wakes in a day
                # were the room's or a video's, and the log couldn't say which name, which look or how short a sound let them in
                woke = wake_rx(s.wake).search(heard_name(heard, s.wake) or "")
                own = bool(woke and re.search(_name_rx_str((s.wake,)), woke.group(0), re.I))  # Monday's own name, not one of the others
                emit(type="wake", sid=s.sid, **({"named": True} if s.named else {}), **({"second": True} if second or s.near else {}),
                     **({"own": True} if own else {}))  # (`second`: heard only on the second look; with `named`, the weakest wake there is.
                # `own`: the name itself woke it. Only such a wake starts Wispr Flow (core/native.py Ear): 2026-11-26, 41 of 44 wakes in the
                # log were "Buddy" / "Hey Buddy" heard in room talk on the second look, and the owner: "it starts the whisperflow everytime
                # without even saying the word monday")
                emit(type="log", text=f"ear: woken by “{(woke.group(0) if woke else '?').strip(' ,.!?')}” "
                                      f"({'on the second look' if second else 'at a glance'}, in a phrase of {len(audio) / RATE:.1f} s, "
                                      f"{'words after it' if rest else 'alone'})")
                if not rest:
                    self._warm()
                heard = rest[:1].upper() + rest[1:]
                if not heard and not s.ep.speaking:  # "okay Monday" alone: the same sentence waits for the rest (no gap between sessions)
                    s.bare, s.ep.end_s = True, max(s.ep.end_s, WAKE_S)
            elif s.voice_due is not None:  # the name came alone, too short to tell whose voice: told now, with this phrase, before it is read or sent anywhere
                both = self.np.concatenate([s.voice_due, audio])
                if s.locked and s.voiceprint and len(both) < self._least(s):  # locked, still too short to tell: with the next phrase, never let in
                    s.voice_due = both                                         # untold (the final)
                else:
                    s.voice_due = None
                    if not self.same_voice(s, both, final=True):
                        s.awake, s.named, s.words = False, False, []
                        s.n["room"] += 1
                        s.n["other"] = s.n.get("other", 0) + 1
                        self._locked_out(s)
                        return
            if heard is None:  # a phrase after the wake phrase: the sentence's reader off this PC, when it has one (only once its voice is told)
                text = self.cloud(s, audio) if s.voice_due is None else None
            if text is None:
                text = self._indic(s, audio, heard if heard is not None else self.careful(audio, s.vocab))
                s.read_by.add("whisper")
            s.words.append(tidy(text))
            self._ahead(s, audio, s.words[-1], s.words[:-1])
            s.closed, s.opens, s.last, s.told = 0, False, "", ""  # (the next phrase's own)
            if DANGLING.search(s.words[-1]) and not s.ep.speaking:  # "open YouTube and": more is coming, the sentence waits for it
                s.bare, s.ep.end_s = True, max(s.ep.end_s, DANGLING_S)
            text = ""
        elif not s.awake:
            return self._look(s, audio)
        else:
            sure = s.opens or bool(self.fast)
            text = self.careful(audio, s.vocab) if sure else self.read(audio, BEAM_PARTIAL, s.vocab)
            with self.cv:
                if any(j[1] is s and j[0] == "commit" for j in self.jobs):
                    return  # a commit for this sentence came in meanwhile: this partial is stale
            s.opens = bool(re.search(OPENS, text, re.I))
            self._ahead(s, audio, text, s.words if sure else None, self._steady(s, text))
        said = fix_names(" ".join(w for w in [*s.words, text] if w).strip(), s.vocab)
        if has_words(said) and not s.gone:
            s.n["partial"] += 1
            emit(type="partial", sid=s.sid, text=said, committed=k == "commit")  # every word read carefully (beam 5), or a quick guess

    def _look(self, s, audio):
        """A phrase still being said, with no wake phrase heard yet: "Monday, open Notepad and …" in one breath. Its voice first (0.03 s): only what is clearly
        the owner's is read, so the room costs nothing more; and unless it opens with Monday's name, it is left to its end, as before."""
        said = self.careful(audio, s.vocab) if self._theirs(s, audio) else None
        if not said or not opens_with_wake(said, s.wake):
            s.look -= 1
            return
        self._ahead(s, audio, said, s.words, self._steady(s, said))
        if s.told:  # (something of it runs now: its words show as they come, and Monday's answer waits for the end of them)
            emit(type="partial", sid=s.sid, text=fix_names(after_wake(said, s.wake) or "", s.vocab), committed=False)

    def _learn(self, s, audio):
        """A phrase while the owner lets Monday learn their voice: its voice is taken, its words are never read. Enough of them -> `voiceprint`: their middle, or None when it wasn't one voice."""
        got = self.learn
        if got is None or self.talking or time.monotonic() - len(audio) / RATE - 1.0 < self.hushed:  # (Monday's own voice, asking for it, is in this phrase)
            return
        if self.voices is None:
            self.voices = Voices(self.np)
        n = round(LEARN_CUT_S * RATE)
        for c in (audio[i:i + n] for i in range(0, len(audio), n)):
            if len(c) >= VOICE_GATE_MIN_S * RATE and (v := self.voices.of(c)):
                got.append((v, len(c) / RATE))
        secs = sum(t for _, t in got)
        emit(type="learning", seconds=round(secs, 1))
        if secs < LEARN_S:
            return
        self.learn, all_ = None, [v for v, _ in got]
        def middle(vs):  # noqa: E306
            m = self.np.mean(vs, axis=0)
            return [round(float(x), 4) for x in m / (float(self.np.linalg.norm(m)) or 1.0)]
        like = lambda v, vs: similar(v, middle([x for x in vs if x is not v]))  # noqa: E731  (against the others, never against itself)
        kept = [v for v in all_ if like(v, all_) >= LEARN_SAME] if len(all_) >= LEARN_LEAST else []
        ok = len(kept) >= max(LEARN_LEAST, 0.7 * len(all_))
        mid = lambda xs: round(sorted(xs)[len(xs) // 2], 2) if xs else None  # noqa: E731
        fits, was = mid([like(v, kept) for v in kept]) if ok else mid([like(v, all_) for v in all_] if len(all_) > 1 else []), mid([similar(v, s.voiceprint) for v in all_]) if s.voiceprint else None
        emit(type="log", text=f"ear: the owner's voice from {len(all_)} pieces, {len(kept)} alike: {fits} to each other, {was} to the voice known before")
        emit(type="voiceprint", vector=middle(kept) if ok else None, fits=fits, was=was)

    def _theirs(self, s, audio):
        """Is this sound clearly the owner's voice (VOICE_LOCKED: 1.5 s of theirs scored .47-.82, the room and videos .18-.42)?"""
        like = self._likeness(s, audio)
        return like is not None and like >= VOICE_LOCKED

    def _likeness(self, s, audio):
        """How like the owner's voice this sound is, or None when that can't be told (no voice known, no speaker model, under VOICE_GATE_MIN_S)."""
        if not s.voiceprint or len(audio) < VOICE_GATE_MIN_S * RATE:
            return None
        if self.voices is None:
            self.voices = Voices(self.np)
        v = self.voices.of(audio)
        return None if v is None else similar(v, s.voiceprint)

    def _steady(self, s, said):
        """Did two readings in a row, FAST_EVERY_S apart, come to the same words? Then the last of them is over (only the card reads often enough to ask)."""
        now, before = re.sub(r"\W+", " ", said).strip().lower(), s.last
        s.last = now
        return bool(self.fast) and bool(now) and now == before

    def _ahead(self, s, audio, said, before=None, steady=False):
        """The owner is still talking and a part of it is whole (CLOSED: "open Notepad and …"): Core is told now, and may start it (Monday.ahead). Only words
        read carefully: `said` is a quick guess, read again here, unless `before` (the sentence's words before it) says it is a careful one. With the owner's
        voice known, only in it. Never on a locked PC, nor with push-to-talk (it may be dictation). `steady`: these words were read twice running, so "open
        Notepad" is whole before any "and" (Core still waits when a longer name begins like it: Monday._early_now)."""
        parts = list(CLOSED.finditer(said))
        steady = steady and bool(re.search(OPENS + r"\s+\w", said[parts[-1].end() if parts else 0:], re.I))
        n = len(parts)
        if (n <= s.closed and not steady) or s.locked or s.end_s == HOLD_END_S:
            return
        if before is None:
            said, before = self.careful(audio, s.vocab), s.words
        parts = list(CLOSED.finditer(said))
        whole = said if steady else said[:parts[-1].end()] if parts else ""
        if not whole or whole == s.told or (not s.awake and not opens_with_wake(said, s.wake)):
            return
        if s.voiceprint and not (s.awake and s.mine):
            if not self._theirs(s, audio if s.voice_due is None else self.np.concatenate([s.voice_due, audio])):
                return
            s.mine = True
            emit(type="voice", sid=s.sid, mine=True)
        s.closed, s.told = n, whole
        emit(type="ahead", sid=s.sid, text=fix_names(" ".join(w for w in [*before, whole] if w), s.vocab))

    def read(self, audio, beam, vocab=None, name=None, fast=False):
        """One reading. `name`: a clip NAME_CLIP_S or shorter whose reading is the name is kept even when Whisper doubts it is speech
        (NO_SPEECH): a half-second "Monday" was dropped as noise (2026-10-27). `fast`: on the graphics card, when Whisper is there."""
        how = {"language": "en", "beam_size": beam, "vad_filter": False, "condition_on_previous_text": False, "without_timestamps": True, "hotwords": vocab,
               **({} if beam > 1 and not name else {"temperature": 0.0})}  # (looking for the name: once. On a video it began again up to six times, 2026-12-24)
        segs = None
        card = self.fast if fast else None  # (mind_card may take it away meanwhile)
        if card:
            try:
                segs = list(card.transcribe(audio, **how)[0])
            except Exception as e:  # the card is full or gone: the CPU reads until mind_card has it back
                self.fast = None
                emit(type="log", text=f"ear: the graphics card can't read ({str(e)[:120]}); the processor reads this")
        if segs is None:
            segs, _ = self.model.transcribe(audio, **how)
        short = bool(name) and len(audio) <= NAME_CLIP_S * RATE  # a half-second name is kept even when Whisper doubts it is speech (2026-10-27); anything else answers to `trust`
        got = [(g.text.strip(), 1.0) if short and after_wake(g.text, name) is not None else trust([g], vocab)[:2] for g in segs]
        self.sure = min((c for w, c in got if w), default=0.0)  # (how sure it is of the least sure part: _indic)
        return " ".join(w for w, _ in got if w).strip()

    def cloud(self, s, audio):
        """A phrase said to Monday, read by the sentence's reader off this PC (CLOUD: Google's recognizer) -> its
        words, or None: the reader is this PC's, or it couldn't be asked, didn't answer or heard no words in speech the VAD heard
        (2026-10-20: a whole sentence came back empty from Google). Then this PC reads the phrase, and the sentence's note says why."""
        if s.reader not in CLOUD or getattr(s, "near", False):  # (a clip to read is no sentence of the ear's)
            return None
        said = loud(audio, self.np)  # (one gain over the phrase: the built-in microphone's voice is at -48 dBFS)
        text, why = google_read(said, "en-IN" if s.lang == ANY_LANG else s.lang)  # (Google is told one language)
        if text == "":
            text, why = None, f"{CLOUD[s.reader]} heard no words"
        if text is None:
            s.note = f"{why}; read on this PC instead"
            emit(type="log", text=f"ear: {why}; the phrase is read on this PC")
            return None
        s.read_by.add(s.reader)
        return text

    def same_voice(self, s, audio, final=False):
        """The wake gate's other half, when the owner taught Monday their voice (setting my_voiceprint, Settings → Voice; a clip too short to compare passes): is this phrase theirs?
        Locked (docs/adr/0045): only a voice compared and found theirs. No voice known, no speaker model, or a sentence too short to tell (`final`: no
        phrase left to tell it with) is refused, and why is kept (s.refused) for what the window says."""
        if not s.voiceprint:
            s.refused = "unknown"
            return not s.locked
        if len(audio) < self._least(s):
            s.refused = "unsure"
            return not (s.locked and final)
        if self.voices is None:
            self.voices = Voices(self.np)
        v = self.voices.of(audio)
        if v is None:
            s.refused = "unsure"
            return not s.locked
        score, bar = similar(v, s.voiceprint), VOICE_LOCKED if s.locked else VOICE_SAME
        emit(type="log", text=f"ear: the {'sentence (the PC is locked)' if s.locked else 'wake phrase'}, voice {score:.2f} against the owner's ({bar} passes)")
        s.refused = None if score >= bar else "other"
        s.near = bool(s.refused) and not s.locked and score >= VOICE_NEAR
        if s.near:
            s.refused, s.named = None, True
            emit(type="voice", sid=s.sid, near=True)
        if score >= VOICE_LOCKED and not s.mine:  # (Core: while the PC is locked, only such a sentence gets in)
            s.mine = True
            emit(type="voice", sid=s.sid, mine=True)
        return s.refused is None

    @staticmethod
    def _least(s):
        """How much of a sentence its voice is told on, in samples: more on a locked PC (VOICE_LOCKED_MIN_S)."""
        return (VOICE_LOCKED_MIN_S if s.locked else VOICE_GATE_MIN_S) * RATE

    def _locked_out(self, s):
        """Locked, and the voice that said the name isn't told to be the owner's: the window says to unlock first (docs/adr/0045). `why`: another
        voice, "unsure" (too short to tell, or the speaker model couldn't), "unknown" (Monday doesn't know the owner's voice yet)."""
        if s.locked:
            emit(type="locked_out", sid=s.sid, why=s.refused or "other")

    def glance(self, audio, vocab=None, name=None):
        """A quick look at a phrase before the wake (beam 1, the names to expect): most phrases are the room's, and this costs about half
        a careful reading (2026-10-27: the ear idled at ~0.6 of a core, two beam-5 readings per room phrase)."""
        return self.read(audio, BEAM_PARTIAL, vocab, name)

    def careful(self, audio, vocab=None):
        """A phrase read carefully on this PC: Whisper with beam 5 and the names to expect (Parakeet, the careful reader until 2026-10-20
        night, went: Google reads the owner's sentences, and Whisper's live words and wake phrase are all this PC needs)."""
        return self.read(audio, BEAM_COMMIT, vocab, fast=True)

    def _indic(self, s, audio, text):
        """Said in Hindi or Gujarati, and read here as doubtful English: read once more in that language, and kept only when that makes a command
        (core/hinglish.py). An English sentence is never replaced, nor what Google read. Another language the owner chose (2026-12-30) is read in it, whatever it says;
        with ANY_LANG the one Whisper hears, when it is sure enough that it isn't English."""
        tongue = str(s.lang or "").split("-")[0]
        theirs = tongue not in ("", "en", "hi", "gu")
        if not self.fast or s.reader in s.read_by or not theirs and (not str(s.lang or "").endswith("-IN") or self.sure >= HINDI_DOUBT or hinglish.english(text)):
            return text
        try:
            segs, info = self.fast.transcribe(audio, language=None if s.lang == ANY_LANG else tongue if theirs or tongue == "gu" else "hi", beam_size=1, temperature=0.0,
                                              vad_filter=False, condition_on_previous_text=False, without_timestamps=True)
            said = " ".join(g.text.strip() for g in segs).strip()
            if theirs:
                return said if said and (s.lang != ANY_LANG or info.language != "en" and info.language_probability >= 0.7) else text
        except Exception as e:  # (the card is full or gone: the English reading stands)
            emit(type="log", text=f"ear: no second reading in Hindi: {str(e)[:120]}")
            return text
        return said if hinglish.english(said) else text

    def read_clip(self, cmd):
        """A finished recording (the phone's Talk, 2026-12-23) read as a sentence said to Monday is: its phrases by the owner's reader, what that one
        doesn't answer on this PC. Its own VAD and its own Sentence-like state: the microphone's sentence goes on untouched. Nothing is kept."""
        try:
            audio = sound_of(base64.b64decode(cmd["data"]))
            s = SimpleNamespace(reader=cmd.get("reader") if cmd.get("reader") in CLOUD else "whisper", lang=cmd.get("lang") or "en-US", read_by=set(), note=None)
            words = []
            for x in clip_phrases(audio, Vad()):
                text = self.cloud(s, x)
                if text is None:
                    text = self._indic(s, x, self.careful(x, cmd.get("vocab")))
                    s.read_by.add("whisper")
                words.append(tidy(text))
            text = fix_names(" ".join(w for w in words if w), cmd.get("vocab"))
            emit(type="read", rid=cmd.get("rid"), text=text if has_words(text) else "", reader="+".join(sorted(s.read_by)) or s.reader, note=s.note,
                 seconds=round(len(audio) / RATE, 1))
        except Exception as e:  # a file that isn't sound, a model with no memory left: said to who asked, and the ear goes on
            emit(type="read", rid=cmd.get("rid"), error=str(e)[:200] or type(e).__name__)

    def _summary(self, s, why):
        emit(type="log", text=f"ear: session over after {time.monotonic() - s.t0:.0f} s ({why}): speech {s.n['speech']}, "
                              f"phrases {s.n['commit']}" + (f" ({s.n['room']} without the wake phrase)" if s.n["room"] else "")
                              + f", partial words {s.n['partial']}")


def retry_in(lost_s):
    """How long until the next look at a lost microphone: after the PC wakes up it gives sound again within a minute (2026-12-25: 25-55 s)."""
    return min(3.0, MIC_RETRY_S) if lost_s < 60 else MIC_RETRY_S


def mic_back():
    """Does the default microphone open and give sound now (core/wake.py mic_level: a moment, in memory)? -> its peak in dBFS, or None."""
    from .wake import mic_level
    got = mic_level(0.5)
    return None if "error" in got or got["peak_dbfs"] <= -85 else got["peak_dbfs"]  # (-90.3 is one bit: a device not awake yet)


class Mic:
    """The default microphone through the shared capture (core/audio.py), open while a sentence wants it, or is over and still being read
    (2026-10-27: the next sentence's words are heard meanwhile, Engine.gap), closed MIC_IDLE_S after."""

    def __init__(self, engine):
        self.engine, self.thread, self.wanted, self.decided, self.error = engine, None, 0.0, threading.Event(), None
        self.retry = None  # the thread trying a lost microphone again (MIC_RETRY_S)
        self.lock, self.open = threading.Lock(), False  # open: it hears now and goes on hearing, so a sentence may count on it

    def _lost(self):
        """A lasting refusal (no microphone, muted, blocked): tried again every MIC_RETRY_S on a thread of its own, until it opens and gives
        sound; then a `microphone` event, and Core (core/stt.py Local) and the window listen again without the owner's Ctrl+M."""
        if not (self.retry and self.retry.is_alive()):
            self.retry = threading.Thread(target=self._retry, name="ear-mic-retry", daemon=True)
            self.retry.start()

    def _retry(self):
        since = time.monotonic()
        while True:
            time.sleep(retry_in(time.monotonic() - since))
            if self.thread and self.thread.is_alive():  # a sentence wanted it meanwhile, and it opened
                return
            peak = mic_back()
            if peak is not None:
                self.error = None
                emit(type="log", text=f"ear: the microphone is back (peak {peak} dBFS)")
                emit(type="microphone", ok=True, peak_dbfs=peak)
                return

    def want(self):
        """Open (or keep open) the microphone for a sentence -> None, or (code, words) when Windows refuses it."""
        with self.lock:
            self.wanted = time.monotonic()
            if self.open:
                return None
        if self.thread:  # still trying to open, or closing: it ends first. (Any living thread counted as an open microphone: on a PC short of
            self.thread.join(MIC_OPEN_S)  # memory the ear was deaf for 20 minutes, behind a sentence that said it was listening, 2026-12-25)
        if not (self.thread and self.thread.is_alive()):
            self.decided.clear()
            self.error = None
            self.thread = threading.Thread(target=self._run, name="ear-mic", daemon=True)
            self.thread.start()
            if self.decided.wait(MIC_OPEN_S):
                return self.error
        return "network", f"The microphone didn't answer Windows within {MIC_OPEN_S:g} s."

    def _run(self):
        """The shared capture (core/audio.py: WASAPI since 2026-11-07, winmm before), open while a sentence wants it."""
        clean = Cleaner(self.engine.np, suppress=False)  # the high-pass (ADR-0032: a spectral suppressor costs the readers as many words as it saves)
        cap = Capture("mic", lambda c, _t: self.engine.feed(clean(c))).start()
        cap.first_error.wait(MIC_OPEN_S)
        if cap.state != "on":
            self.error = ("audio-capture", f"The microphone didn't open: {cap.why or 'Windows gave no answer'}.")
            self.decided.set()
            cap.stop()
            self._lost()
            return
        self.open = True
        self.decided.set()
        emit(type="log", text=f"ear: microphone open ({cap.name})")
        try:
            while True:
                with self.lock:
                    if self.engine.cur is not None or self.engine.finishing is not None:
                        self.wanted = time.monotonic()  # a sentence is open, or over and being read: the next one is heard meanwhile (gap)
                    elif time.monotonic() - self.wanted >= MIC_IDLE_S:
                        self.open = False  # (before it closes, which takes up to 2 s; and below, before the sentence hears of it: the next one opens it anew)
                        break
                if cap.state == "lost":
                    self.open = False
                    self.engine.mic_failed("network", f"The microphone stopped ({cap.why}).")
                    return
                if cap.state == "silent" and self.engine.cur is not None:
                    self.open = False
                    self.engine.mic_failed("audio-capture", cap.why)
                    self._lost()
                    return
                time.sleep(0.05)
        finally:
            self.open = False
            cap.stop()
            self.engine.gap.clear()  # nothing heard is kept while no one listens
            emit(type="log", text="ear: microphone closed")


class WavMic:
    """A WAV file as the microphone, at real speed, then silence (python -m core.hear --wav): the whole ear, tested without a voice.
    `fast` (2026-10-27, the wake-check): no waiting for the clock, only for the reader (a chunk goes in once its queue is empty: the
    Endpointer counts chunks, not seconds, so a pause still ends a sentence, and a reading still finishes before the audio after it)."""

    def __init__(self, engine, path=None, tail_s=4.0, fast=False):
        self.engine, self.path, self.tail_s, self.fast, self.thread = engine, path, tail_s, fast, None

    def want(self):
        if not (self.thread and self.thread.is_alive()):
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()
        return None

    def _run(self):
        import wave
        np = self.engine.np
        try:
            with wave.open(str(self.path)) as w:
                if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (RATE, 1, 2):
                    raise ValueError("the WAV must be 16 kHz, mono, 16-bit")
                x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768.0
        except (OSError, ValueError, EOFError) as e:  # a source that fails ends the sentence with the reason, like a failed microphone
            self.engine.mic_failed("network", f"The audio file couldn't be read: {e}")
            return
        spoken = len(x) // CHUNK  # chunks of the file itself; the silence after it lasts until the sentence has ended, tail_s at most
        x = np.concatenate([x, np.zeros(int(self.tail_s * RATE), np.float32)])
        t0 = time.monotonic()
        for k in range(len(x) // CHUNK):
            if k >= spoken and self.engine.cur is None:
                return
            if self.fast and self.engine.cur is not None:
                while self.engine.jobs or self.engine.reading:
                    time.sleep(0.002)
            else:  # real speed (and, fast, the moments between sessions: what is said then arrives as live audio would)
                time.sleep(max(0.0, CHUNK / RATE if self.fast else t0 + (k + 1) * CHUNK / RATE - time.monotonic()))
            self.engine.feed(x[k * CHUNK:(k + 1) * CHUNK])


def give_back():
    """What only the loading needed goes back to Windows (the card's libraries: 770 MB held, 127 MB in use after a reading, 2026-12-23); what is used returns by itself."""
    import ctypes
    try:
        k = ctypes.WinDLL("kernel32")
        k.GetCurrentProcess.restype = ctypes.c_void_p
        return bool(k.K32EmptyWorkingSet(ctypes.c_void_p(k.GetCurrentProcess())))
    except (AttributeError, OSError):  # not Windows
        return False


def serve():
    """The engine on its pipes: stdout carries only the protocol (anything a library prints goes to stderr)."""
    sys.stdout = sys.stderr
    try:
        model, name, secs = load_model()
        vad = Vad()
    except Exception as e:
        emit(type="error", sid=None, code="unavailable", message=f"The ear couldn't load Whisper: {str(e)[:300]}")
        return 1
    t = time.monotonic()
    eng = Engine(model, vad, Mic)
    try:  # the microphone's filter loads scipy: here, before stdin is read. Loaded by the mic's thread while a read on stdin was pending, its Fortran
        # runtime waited for good (Windows; MOM's engine 2026-11-10): the ear's first session after every start heard nothing for hours (2026-11-16..18)
        Cleaner(eng.np, suppress=False)
    except Exception as e:
        emit(type="log", text=f"ear: the microphone's filter didn't load: {e!r}"[:200])
    try:  # the speaker model too: loaded by the first sentence that needed it, it held that sentence's words back 0.6 s (2026-12-22)
        eng.voices = Voices(eng.np)
    except Exception as e:  # (tried again when a sentence needs it, as ever)
        emit(type="log", text=f"ear: the speaker model didn't load: {e!r}"[:200])
    step_back()
    emit(type="ready", model=name, load_s=round(secs + time.monotonic() - t, 2), threads=THREADS)

    # after "ready": on a PC short of memory it takes a minute, and Monday heard nothing for it (75 s, 2026-12-23); the CPU reads until it is there
    threading.Thread(target=mind_card, args=(eng, lambda text: emit(type="log", text=text)), daemon=True).start()
    for line in sys.stdin:
        try:
            cmd = json.loads(line)
        except ValueError:
            continue
        op = cmd.get("op")
        if op == "start":
            voices.set_names(cmd.get("names"))  # the owner's other names for Monday, as Core holds them now (core/voice.py)
            eng.start(cmd.get("sid"), cmd.get("patience"), cmd.get("vocab"), cmd.get("reader"), cmd.get("lang"), cmd.get("wake"), cmd.get("voiceprint"),
                      cmd.get("locked"))
        elif op == "locked":  # the PC locked or unlocked (Core's _lock_watch): only the owner's voice while it is (docs/adr/0045)
            eng.lock(cmd.get("on"), cmd.get("voiceprint"))
        elif op == "speaking":  # Monday's own voice started or stopped (Core: POST /api/voice): speech over it is the owner interrupting
            eng.speaking(cmd.get("on"))
        elif op == "finish":
            eng.finish(cmd.get("sid"))
        elif op == "cancel":
            eng.cancel(cmd.get("sid"), cmd.get("why") or "")
        elif op == "read":  # a finished recording (a phone's), on a thread of its own: the microphone's sentences go on meanwhile
            threading.Thread(target=eng.read_clip, args=(cmd,), name="ear-clip", daemon=True).start()
        elif op == "learn":  # "learn my voice": the phrases from now on are only listened to for their voice (Engine._learn)
            eng.learn = [] if cmd.get("on") else None
        elif op == "awake":  # two claps or a snap heard by Core (2026-10-21): the ear's gate opens like after "okay Monday"
            eng.awake(cmd.get("seconds"))
        elif op == "quit":
            break
    if Card.now:  # the card's reader (1.3 GB) goes first: it waited for this process to end, up to 2 minutes after Core had gone (2026-12-24)
        Card.now.close()
    leave()


def run_wav(path, patience, vocab=None, reader="whisper", wake=None, fast=False, tail_s=4.0, quiet=False, loaded=None, voiceprint=None, locked=False, card=None):
    """--wav: a WAV through the real VAD, endpointing and reader, as the window drives the ear: a session per sentence, the next
    opened when one ends with audio still to come -> (the final words, every event with its time `_t`). Prints each event unless
    `quiet`; `loaded`: (model, name, seconds) from load_model(), shared by many runs. voiceprint, locked: the voice gate, and the PC locked (docs/adr/0045)."""
    global OUT
    t0 = time.monotonic()
    model, name, secs = loaded or load_model()
    if not quiet:
        print(f"model {name} loaded in {secs} s ({time.monotonic() - t0:.1f} s in all)")
    got = []

    class Tee:
        def write(self, s):
            for ln in s.splitlines():
                ev = json.loads(ln)
                ev["_t"] = time.monotonic()
                got.append(ev)
                if not quiet and (ev["type"] != "log" or "--verbose" in sys.argv):
                    tail = f" [{ev['reader']}]" if ev.get("reader") else ""
                    print(f"{ev['_t'] - t1:6.2f}s {ev['type']:8} {ev.get('text') or ev.get('message') or ''}{tail}")

        def flush(self):
            pass
    OUT = Tee()
    eng = Engine(model, Vad(), lambda e: WavMic(e, path, tail_s, fast), card)
    eng.voices = Voices(eng.np) if voiceprint else None  # (as serve has it)
    t1, n = time.monotonic(), 0
    while True:
        n += 1
        sid = f"wav{n}"
        eng.start(sid, patience, vocab, reader, wake=wake, voiceprint=voiceprint, locked=locked)
        while not any(e["type"] == "end" and e.get("sid") == sid for e in got):
            if not eng.mic.thread.is_alive():
                eng.finish(sid)  # the file and the silence after it are through and the sentence hasn't ended: nothing more is coming
            time.sleep(0.005)
        eng.mic.thread.join(0.1)  # (through the file, it ends at its next chunk)
        if not eng.mic.thread.is_alive():
            break
    eng.partial, eng.gap = None, deque()  # (its reader thread lives on, idle: nothing of the audio stays with it)
    if not quiet:
        print(f"done in {time.monotonic() - t0:.1f} s, {n} session{'s' if n > 1 else ''}")
    return " ".join(e["text"] for e in got if e["type"] == "final" and e.get("text")), got


def build_wake_clips(folder):
    """The wake-check's clips, made once with Windows' own voices (System.Speech through PowerShell: nothing installed, nothing
    downloaded): each phrase of WAKE_CLIPS by each voice of WAKE_VOICES installed, at each peak of WAKE_LEVELS_DB, with long.wav
    under every other one at WAKE_NOISE_DB, resampled to the ear's 16 kHz mono 16-bit -> the paths. Needs the voice environment."""
    import subprocess
    import numpy as np
    import soundfile as sf
    import soxr
    folder.mkdir(parents=True, exist_ok=True)

    def load(path):
        x, sr = sf.read(str(path), dtype="float32", always_2d=True)
        x = x.mean(axis=1)
        return soxr.resample(x, sr, RATE) if sr != RATE else x
    jobs = [(v, part, folder / f"raw-{v.lower()}-{i}-{j}.wav") for v in WAKE_VOICES for i, c in enumerate(WAKE_CLIPS) for j, part in enumerate(c[1])]
    ps = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
          "$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, "
          "[System.Speech.AudioFormat.AudioChannel]::Mono); "
          "$s.GetInstalledVoices() | % { Write-Output ('voice: ' + $_.VoiceInfo.Name) }; "
          "foreach ($j in @(" + ", ".join(f"@('{v}', '{t.replace(chr(39), chr(39) * 2)}', '{p}')" for v, t, p in jobs) + ")) { "
          "$v = $s.GetInstalledVoices() | ? { $_.VoiceInfo.Name -like ('*' + $j[0] + '*') } | select -first 1; if (-not $v) { continue }; "
          "$s.SelectVoice($v.VoiceInfo.Name); $s.SetOutputToWaveFile($j[2], $fmt); $s.Speak($j[1]); $s.SetOutputToNull() }")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True, timeout=600)
    print(r.stdout.strip() or r.stderr.strip()[:400])
    noise, paths = load(WAKE_DIR / "long.wav"), []
    gap, lead, tail = (np.zeros(int(s * RATE), np.float32) for s in (WAKE_GAP_S, 0.5, 0.3))
    for v in WAKE_VOICES:
        for i, (name, parts, _, _) in enumerate(WAKE_CLIPS):
            raws = [folder / f"raw-{v.lower()}-{i}-{j}.wav" for j in range(len(parts))]
            if not all(p.exists() for p in raws):
                continue  # this voice isn't installed
            voice = np.concatenate([lead] + [y for j, p in enumerate(raws) for y in ((gap,) if j else ()) + (load(p),)] + [tail])
            voice /= max(float(np.abs(voice).max()), 1e-6)
            for k, level in enumerate(WAKE_LEVELS_DB):
                noisy = (WAKE_VOICES.index(v) + k) % 2 == 1  # every other clip: both voices and both levels get a noisy one
                x = voice * 10 ** (level / 20)
                if noisy:
                    at = (i * 7919) % (len(noise) - len(x))  # a different stretch of the room for each phrase, the same every time
                    seg = noise[at:at + len(x)]
                    x = x + seg / max(float(np.abs(seg).max()), 1e-6) * 10 ** ((level + WAKE_NOISE_DB) / 20)
                path = folder / f"{name}-{v.lower()}{abs(level):.0f}{'n' if noisy else ''}.wav"
                sf.write(str(path), (np.clip(x, -1, 1) * 32767).astype(np.int16), RATE, subtype="PCM_16")
                paths.append(path)
            for p in raws:
                p.unlink()
    return sorted(paths)


def wake_check(folder=None, vocab=None, reader="whisper"):
    """--wake-check: every clip through run_wav (on this PC, nothing leaves it; patience quick; `fast`): a positive must give
    exactly one `wake` (carried ones aside), `named` as expected, and the words after the name in its final (in it, not alone: the room's
    TV in the pause after the name is read as more words, a known limit, and the line shows them); a negative none -> 0, or 1 when any
    positive missed or any negative woke. Prints each clip, then the 2x2 table and the gate's latency (speech to wake, the reader's
    time: the audio before the pause goes in at once)."""
    folder = Path(folder or WAKE_DIR / "wake")
    clips = sorted(folder.glob("*.wav")) if folder.is_dir() else []
    if not clips:
        clips = build_wake_clips(folder)
    specs = {c[0]: c for c in WAKE_CLIPS}
    runs = [(p, specs[p.stem.rsplit("-", 1)[0]]) for p in clips] + [(WAKE_DIR / f"{n}.wav", (n, (), None, None)) for n in WAKE_ROOM]
    vocab = vocab or (WAKE_DIR / "vocab.txt").read_text(encoding="utf-8").strip()
    loaded, t0, table = load_model(), time.monotonic(), {(True, True): 0, (True, False): 0, (False, True): 0, (False, False): 0}
    print(f"wake-check: {len(runs)} clips (model {loaded[1]}), reader {reader}, patience quick, fast")
    bad, errors = 0, 0
    for path, (name, _, expect, named) in runs:
        text, got = run_wav(path, "quick", vocab, reader, "Monday", fast=True, tail_s=WAKE_S + 2, quiet=True, loaded=loaded)
        wakes = [e for e in got if e["type"] == "wake" and not e.get("carried")]
        speech = next((e["_t"] for e in got if e["type"] == "speech"), None)
        lat = f"{wakes[0]['_t'] - speech:.2f} s" if wakes and speech else "-"
        ends = [m.group(1) for e in got if e["type"] == "log" for m in [re.search(r"session over after \d+ s \((.*)\): speech", e["text"])] if m]
        err = next((e["message"] for e in got if e["type"] == "error"), None)  # (the reader failed: no verdict on this clip)
        heard = re.sub(r"[^a-z]", "", text.lower())
        positive = expect is not None
        want = re.sub(r"[^a-z]", "", expect or "")
        ok = (len(wakes) == 1 and (want in heard if want else not heard) and (named is None or bool(wakes[0].get("named")) == named)) \
            if positive else not wakes
        table[(positive, bool(wakes))] += 1
        bad += not ok and not err
        errors += bool(err)
        print(f"  {'ERR ' if err else 'ok  ' if ok else 'BAD '}{path.stem:30} {'+' if positive else '-'} wake x{len(wakes)}"
              f"{' named' if wakes and wakes[0].get('named') else ''} final={text!r} ({err or '; '.join(ends) or 'no end'}) {lat}")
    print(f"\n{'':16}{'woke':>6}{'silent':>8}\n  positives     {table[(True, True)]:>6}{table[(True, False)]:>8}   <- missed wakes: "
          f"{table[(True, False)]}\n  negatives     {table[(False, True)]:>6}{table[(False, False)]:>8}   <- false wakes: {table[(False, True)]}"
          f"\n{len(runs)} clips in {time.monotonic() - t0:.0f} s: {'OK' if not bad and not errors else f'{bad} wrong'}"
          + (f", {errors} not read (the reader failed: no verdict)" if errors else ""))
    return 1 if bad or errors else 0


if __name__ == "__main__":
    if "--check" in sys.argv:
        _p = subprocess.run([sys.executable, "-c", "import atexit, sys; from core import audio; atexit.register(print, 'tidied'); print('said', flush=True); audio.leave(7)"], cwd=Path(__file__).resolve().parent.parent,
                            capture_output=True, text=True, timeout=60)
        assert (_p.returncode, _p.stdout.split()) == (7, ["said"]), ("gone at once, with its own code", _p)
        assert "os._" "exit(" not in Path(__file__).read_text(encoding="utf-8"), "every end of the ear goes through leave()"
        if sys.platform == "win32":  # the ear steps back behind the owner's apps, and it is really this process that does
            import ctypes
            _k, _me = ctypes.windll.kernel32, ctypes.c_void_p(-1)
            _was = _k.GetPriorityClass(_me)
            step_back()
            assert _k.GetPriorityClass(_me) == 0x4000, "below normal after step_back"
            _k.SetPriorityClass(_me, _was)
        dt = CHUNK / RATE

        def drive(ep, plan):
            """plan: [(seconds, p)] -> (actions, every chunk id fed, chunk ids in commits)"""
            acts, fed, n = [], [], 0
            for secs, p in plan:
                for _ in range(round(secs / dt)):
                    fed.append(n)
                    acts += [a if a[0] not in ("partial", "commit") else (a[0], list(a[1])) for a in ep.feed(n, p)]
                    n += 1
            return acts, fed

        kinds = lambda acts: [a[0] for a in acts if a[0] != "partial"]  # noqa: E731
        acts, fed = drive(Endpointer(END_S["normal"]), [(0.3, 0.0), (1.5, 0.9), (3.0, 0.0)])
        assert kinds(acts) == ["speech", "commit", "end"], kinds(acts)
        assert any(a[0] == "partial" for a in acts), "words appear while the owner speaks"
        commit = next(a[1] for a in acts if a[0] == "commit")
        onset = round(0.3 / dt)  # the first chunk of speech
        assert commit == sorted(commit) and commit[0] < onset <= commit[-1], "the pre-roll keeps the onset (and a little before it)"

        for gap in (0.8, 1.9):  # a breath, and the 1.6-1.9 s between dictated sentences measured 2026-10-15: both commit, neither ends
            acts, _ = drive(Endpointer(END_S["normal"]), [(0.5, 0.0), (2.0, 0.9), (gap, 0.1), (2.0, 0.9), (3.0, 0.0)])
            assert kinds(acts) == ["speech", "commit", "speech", "commit", "end"], ("a natural pause commits, never ends", gap, kinds(acts))

        acts, _ = drive(Endpointer(END_S["normal"]), [(0.5, 0.0), (2.0, 0.9), (3.0, 0.1), (2.0, 0.9), (3.0, 0.0)])
        assert kinds(acts)[:3] == ["speech", "commit", "end"], ("a pause longer than END_S ends the sentence", kinds(acts))

        acts, _ = drive(Endpointer(END_S["relaxed"]), [(0.5, 0.0), (2.0, 0.9), (3.0, 0.1), (2.0, 0.9), (4.0, 0.0)])
        assert kinds(acts) == ["speech", "commit", "speech", "commit", "end"], ("relaxed patience waits out a 3 s pause", kinds(acts))

        for minute in (30.0, 60.0):  # one long sentence with no pause at all: committed in pieces, every chunk exactly once
            acts, fed = drive(Endpointer(END_S["normal"]), [(0.2, 0.0), (minute, 0.95), (3.0, 0.0)])
            commits = [a[1] for a in acts if a[0] == "commit"]
            assert len(commits) == int(minute // PHRASE_MAX_S) + 1 and kinds(acts)[-1] == "end", (minute, kinds(acts))
            ids = [c for cs in commits for c in cs]
            assert len(ids) == len(set(ids)), "no chunk read twice"
            speech = [i for i in fed if round(0.2 / dt) <= i < round((0.2 + minute) / dt)]
            assert set(speech) <= set(ids), "no chunk of speech lost"

        acts, _ = drive(Endpointer(END_S["normal"]), [(0.5, 0.0), (0.064, 0.95), (2.0, 0.0)])
        assert acts == [], "a click doesn't begin a sentence"
        ep = Endpointer(END_S["normal"])
        acts, _ = drive(ep, [(WAIT_S + 1, 0.0)])
        assert kinds(acts) == ["end"] and not ep.heard, "a session that hears nothing ends quietly"
        acts, _ = drive(Endpointer(END_S["normal"]), [(0.5, 0.0), (1.0, 0.9), (1.0, 0.4)])
        assert kinds(acts) == ["speech"], "between SPEECH_OFF and SPEECH_ON the phrase goes on (hysteresis)"
        assert END_S["quick"] < END_S["normal"] < END_S["relaxed"] and set(END_S) == {"quick", "normal", "relaxed"}
        V = "Monday, Kiro, Hermes, Notepad, Monday Core, Whatsapp, Powerpoint, Code"
        assert unglue("OpenKiro and Ask Hermes to check Monday Core", V) == "Open Kiro and Ask Hermes to check Monday Core"
        assert unglue("OpenNotepad", V) == "Open Notepad" and unglue("open WhatsApp and PowerPoint, not DBeaver", V) == \
            "open WhatsApp and PowerPoint, not DBeaver", "a name that is one word stays one word"
        assert unglue("OpenKiro", "") == "OpenKiro" and unglue("Kiro", V) == "Kiro", "no names given: nothing changes"
        # 2026-11-20, names after a reading made without them (fix_names): what was heard live and on the test clips, and what must stay
        N = V + ", Kilo Code, Claude Code, Visual Studio Code, Node.js, Word, Paint, Explorer"
        for heard, meant in (("Open Kiro and ask Hermes to check Monday Corps.", "Open Kiro and ask Hermes to check Monday Core."),
                             ("Ask Keylo Code to fix the login bug", "Ask Kilo Code to fix the login bug"), ("open note pad", "open Notepad"),
                             ("ask claude cold to review it", "ask Claude Code to review it"), ("send it on whats app", "send it on Whatsapp"),
                             ("open visual studio cold", "open Visual Studio Code"), ("install Node JS", "install Node.js"),
                             ("Open notepad.", "Open Notepad."), ("Ask Kilo code to fix it", "Ask Kilo Code to fix it"),
                             ("open kilo code", "open Kilo Code"), ("ask hermes to check it", "ask Hermes to check it")):
            assert fix_names(heard, N) == meant, (heard, fix_names(heard, N))
        for same in ("remind me on Monday morning", "Monday more coffee", "tell Kira I'm late", "write a word", "explore the options",
                     "I have a pain", "see you Monday, Corps meeting", "copy the kilo code text", "open the word file", "Open Notepad.",
                     "मंडे कोर खोलो", ""):
            assert fix_names(same, N) == same, ("left as heard", same, fix_names(same, N))
        assert fix_names("check Monday Corps", None) == "check Monday Corps", "no names given: nothing changes"
        assert tidy("Open Notepad and write Hello World. then save it.") == "Open Notepad and write Hello World, then save it." and \
            tidy("It's 5 p.m. Then go") == "It's 5 p.m. Then go" and tidy("go to google.com and search") == "go to google.com and search", \
            "a pause's stop mid-sentence is a comma; a real sentence end, an abbreviation and an address stay"
        assert not has_words("... ... ... ...") and not has_words("") and has_words("Open Notepad.") and has_words("2"), \
            "Whisper's dots for an unreadable sound are never a sentence"

        got = []  # push-to-talk on the Engine itself (no model, no microphone): held, then let go before any speech

        class Got:
            def write(self, s):
                got.extend(json.loads(ln) for ln in s.splitlines() if ln.strip())

            def flush(self):
                pass
        OUT = Got()
        eng = Engine(None, lambda x: 0.0, lambda e: type("M", (), {"want": lambda self: None})())
        eng.start("p1", "hold")
        assert eng.cur.ep.end_s == HOLD_END_S, "a held sentence isn't ended by a pause, only by letting go"
        eng.finish("p1")
        assert [e["type"] for e in got if e.get("sid") == "p1"] == ["start", "end"] and eng.cur is None, \
            ("let go before any speech: the sentence ends, nothing is sent", got)

        body = ('{"result":[]}\n{"result":[{"alternative":[{"transcript":"open Notepad","confidence":0.88},{"transcript":"open note pad"}],'
                '"final":true}],"result_index":0}\n')  # Google's answer, as it came 2026-10-15
        assert google_said("not json") == ("", None), "an answer that isn't JSON: no words"
        assert google_said(body) == ("open Notepad", 0.88) and google_said('{"result":[]}\n') == ("", None), "MOM weighs Google's own confidence (docs/adr/0044)"
        import numpy as np  # the reader on the Engine (no model, no microphone, no network): Google's readings are the sentence
        answers = iter([("open Notepad", None), (None, "Google's recognizer said HTTP 429")])
        google_read = lambda audio, lang="en-US": next(answers)  # noqa: E731  (the module's own name: _do looks it up there)
        eng = Engine(None, lambda x: 0.0, lambda e: type("M", (), {"want": lambda self: None})())
        eng.read = lambda audio, beam, vocab=None, fast=False: "and write hello" if beam == BEAM_COMMIT else "quick guess"
        got.clear()
        eng.start("g1", "normal", None, "google")
        s, chunk = eng.cur, [np.zeros(int((PREROLL_S + 0.5) * RATE), np.float32)]  # a phrase long enough to be a word (WAKE_MIN_SPEECH_S, 2026-11-24)
        eng._do(("partial", s, chunk))
        eng._do(("commit", s, chunk))
        eng._do(("commit", s, chunk))
        eng._do(("final", s))
        evs = [e for e in got if e.get("sid") == "g1"]
        assert [(e["text"], e["committed"]) for e in evs if e["type"] == "partial"] == [
            ("quick guess", False), ("open Notepad", True), ("open Notepad and write hello", True)], evs
        fin = next(e for e in evs if e["type"] == "final")
        assert fin["text"] == "open Notepad and write hello" and fin["reader"] == "google+whisper" and "HTTP 429" in fin["note"], \
            ("Google reads each phrase; one it didn't answer is read by Whisper, and the sentence says so", fin)
        google_read = lambda audio, lang="en-US": ("", None)  # noqa: E731  (2026-10-20: Google heard no words in a whole sentence)
        got.clear()
        eng.start("g2", "normal", None, "google")
        s = eng.cur
        eng._do(("commit", s, chunk))
        eng._do(("final", s))
        fin = next((e for e in got if e.get("sid") == "g2" and e["type"] == "final"), {})
        assert fin.get("text") == "and write hello" and "heard no words" in (fin.get("note") or ""), ("read on this PC instead, said so", got)

        # 2026-12-23, a finished recording (the phone's Talk): cut at its pauses, read by the owner's reader, the microphone's sentence untouched
        def clip(*parts):  # (seconds, is it speech) -> the samples, each its own number, and a stand-in VAD that knows which are speech
            on = np.concatenate([np.full(round(s * RATE), v, np.float32) for s, v in parts])
            x = np.arange(1, len(on) + 1, dtype=np.float32)
            return x, lambda c: float(on[int(c[0]) - 1]) if c[0] else 0.0
        x, vad = clip((130, 0), (3, 1), (2, 0), (4, 1), (2, 0), (20, 1), (1, 0), (2, 1))
        got_ = clip_phrases(x, vad)
        whole = np.concatenate(got_)
        whole = whole[whole > 0]
        assert len(got_) == 3 and all(len(g) <= PHRASE_MAX_S * RATE for g in got_) and len(set(whole.tolist())) == len(whole), \
            ("short phrases together, a long one alone, nothing read twice", [round(len(g) / RATE, 1) for g in got_])
        assert set(x[[round(s * RATE) for s in (130.1, 132.9, 135.1, 138.9, 141.1, 160.9, 162.1, 163.9)]].tolist()) <= set(whole.tolist()), \
            "speech after 130 s of silence is still heard, and a phrase still open at the end is kept"
        assert clip_phrases(np.zeros(5 * RATE, np.float32), lambda c: 0.0) == [], "silence holds no phrase"
        real_, sound = (Vad, sound_of), clip((0.5, 0), (2, 1), (1, 0), (14, 1), (0.5, 0))
        heard_ = []
        try:
            globals().update(Vad=lambda: sound[1], sound_of=lambda data: sound[0] if data == b"m4a" else (_ for _ in ()).throw(ValueError("That recording can't be read.")))
            read_ = iter([("open Notepad", None), (None, "Google's recognizer said HTTP 429")])
            google_read = lambda audio, lang="en-US": next(read_)  # noqa: E731
            eng = Engine(None, lambda x: 0.0, lambda e: type("M", (), {"want": lambda self: None})())
            eng.read = lambda audio, beam, vocab=None, name=None, fast=False: heard_.append(vocab) or "and ask keylo code to write hello"
            eng.start("m1", "normal")
            open_ = eng.cur
            got.clear()
            cmd = {"op": "read", "rid": "c1", "data": base64.b64encode(b"m4a").decode(), "reader": "google", "lang": "en-IN", "vocab": "Kilo Code"}
            eng.read_clip(cmd)
            assert got[-1] == {"type": "read", "rid": "c1", "text": "open Notepad and ask Kilo Code to write hello", "reader": "google+whisper",
                               "note": "Google's recognizer said HTTP 429; read on this PC instead", "seconds": 18.0} and heard_ == ["Kilo Code"], got[-1]
            eng.read_clip({**cmd, "rid": "c2", "reader": "whisper"})
            assert got[-1]["reader"] == "whisper" and got[-1]["note"] is None and len(heard_) == 3, ("this PC alone: nothing leaves it", got[-1])
            eng.read_clip({**cmd, "rid": "c3", "data": base64.b64encode(b"no sound").decode()})
            assert got[-1] == {"type": "read", "rid": "c3", "error": "That recording can't be read."}, got[-1]
            assert eng.cur is open_ and not open_.words and not open_.ep.heard, "the microphone's own sentence is untouched"
            eng.cancel("m1")
        finally:
            globals().update(Vad=real_[0], sound_of=real_[1])

        # 2026-12-22, a part that is whole starts while the owner goes on ("open Notepad and …"): read carefully, in their voice, told once
        long, voice = [np.zeros(int(2.2 * RATE), np.float32)], [0.6]
        eng = Engine(None, lambda x: 0.0, lambda e: type("M", (), {"want": lambda self: None})())
        eng.voices = type("V", (), {"of": lambda self, a: [voice[0], (1 - voice[0] ** 2) ** 0.5]})()
        quick, careful = ["Open note pad and wri"], ["Open Notepad and right"]
        eng.read = lambda audio, beam, vocab=None, name=None, fast=False: (careful if beam == BEAM_COMMIT else quick)[0]
        ahead = lambda sid: [e["text"] for e in got if e.get("sid") == sid and e["type"] == "ahead"]  # noqa: E731
        eng.start("h1", "quick", voiceprint=[1.0, 0.0])
        s = eng.cur
        for _ in range(2):
            eng._do(("partial", s, long))
        assert ahead("h1") == ["Open Notepad and"] and any(e["type"] == "voice" and e["mine"] for e in got if e.get("sid") == "h1"), \
            ("the careful words up to the “and”, once, and nothing of the half word after it", got)
        quick[0] = careful[0] = "Open Notepad and open Word and"
        eng._do(("partial", s, long))
        eng._do(("commit", s, long))
        assert ahead("h1")[1:] == ["Open Notepad and open Word and"], ("the next part when it is whole; not told again at the pause", ahead("h1"))
        for sid, kw, score, words in (("h2", {}, 0.3, "Open Notepad and"), ("h3", {}, 0.6, "Open Notepad"), ("h4", {}, 0.6, "I told him and then"),
                                      ("h5", {"patience": "hold"}, 0.6, "Open Notepad and"), ("h6", {"locked": True}, 0.6, "Open Notepad and"),
                                      ("h7", {"wake": "Monday"}, 0.6, "Open Notepad and"), ("h8", {"wake": "Monday"}, 0.3, "Monday, open Notepad and")):
            voice[0], quick[0], careful[0] = score, words, words
            eng.start(sid, **{"patience": "quick", "voiceprint": [1.0, 0.0], **kw})
            eng._do(("partial", eng.cur, long))
            assert not ahead(sid), ("another voice, no “and” yet, nothing to open, push-to-talk, a locked PC, no name: nothing starts", sid, got[-3:])
        voice[0], quick[0], careful[0] = 0.6, "never read quickly", "Monday, open Notepad and right"
        eng.start("h9", "quick", voiceprint=[1.0, 0.0], wake="Monday")
        s, eng.vad = eng.cur, lambda x: 0.9
        for _ in range(round((START_S + VOICE_GATE_MIN_S + PARTIAL_EVERY_S) * RATE / CHUNK)):
            eng.feed(np.zeros(CHUNK, np.float32))
            if eng.partial:
                job, eng.partial = eng.partial, None
                assert len(job[1]) * CHUNK >= VOICE_GATE_MIN_S * RATE, "no look before there is enough to tell the voice on"
                eng._do(("partial", *job))
        time.sleep(0.05)  # (its reader thread may have taken one)
        assert ahead("h9") == ["Monday, open Notepad and"] and not s.awake and [e["text"] for e in got if e.get("sid") == "h9" and e["type"] == "partial"][:1] \
            == ["open Notepad and right"], ("in one breath with the name: told before the phrase is over; the wake itself is still heard at its end", got)
        eng.cancel("h9")
        # "learn my voice": the voice of what is said, never its words; Monday's own voice and too short a piece are left out; two people are no one's voice
        read0, eng.read = eng.read, lambda *a, **k: (_ for _ in ()).throw(AssertionError("its words were read"))
        for sid, scores, talk, want in (("l1", [0.6, 0.62, 0.58, 0.61, 0.6, 0.63, 0.6], False, True), ("l2", [0.9, -0.9, 0.9, -0.9, 0.9, -0.9, 0.9], False, False), ("l3", [0.6] * 7, True, None)):
            eng.start(sid, "quick", voiceprint=[1.0, 0.0], wake="Monday")
            eng.learn, eng.talking, n_ = [], talk, len(got)
            for x in scores:
                if eng.learn is not None:
                    voice[0] = x
                    eng._do(("partial", eng.cur, long))
                    eng._do(("commit", eng.cur, [np.zeros(int(0.5 * RATE), np.float32)]))
                    eng._do(("commit", eng.cur, long))
            ev_ = [e for e in got[n_:] if e["type"] in ("learning", "voiceprint", "partial", "wake")]
            assert (eng.learn is None and ev_[-1]["type"] == "voiceprint" and bool(ev_[-1]["vector"]) is want and {e["type"] for e in ev_} == {"learning", "voiceprint"}) if want is not None else not ev_, (sid, ev_)
            if want:
                assert abs(similar(ev_[-1]["vector"], [0.6, 0.8]) - 1) < 0.01 and ev_[-1]["fits"] > 0.99 and ev_[-1]["was"] == 0.6 and ev_[-2]["seconds"] >= LEARN_S, ev_[-1]
            eng.cancel(sid)
        eng.start("l4", "quick", wake="Monday")
        eng.learn, n_ = [], len(got)
        eng.speaking(True), eng.speaking(False), eng._do(("commit", eng.cur, long))
        assert not eng.learn and len(got) == n_, "a phrase that began while Monday was still asking has Monday's voice in it"
        eng.cancel("l4")
        eng.learn, eng.talking, eng.read, eng.hushed = None, False, read0, float("-inf")
        # with Whisper small on the graphics card: every reading is careful and they come quicker, so the same words twice running are whole without an "and"
        voice[0], reader = 0.6, eng.read
        eng.fast = object()
        eng.start("i1", "quick", voiceprint=[1.0, 0.0])
        s = eng.cur
        assert s.ep.every == FAST_EVERY_S
        for words, told in (("Open the notebook", 0), ("Open Notepad", 0), ("Open Notepad", 1), ("Open Notepad", 1), ("Open Notepad and write", 2), ("Open Notepad and write", 2)):
            quick[0], careful[0] = "never read quickly", words
            eng._do(("partial", s, long))
            assert len(ahead("i1")) == told, (words, ahead("i1"))
        assert ahead("i1") == ["Open Notepad", "Open Notepad and"], ("each once, and never the first reading's “notebook”", ahead("i1"))
        eng.cancel("i1")
        del eng.read  # (the real one) a card that fails in the middle of a sentence: the CPU reads it, and every one after it
        seg = type("S", (), {"text": " Open Notepad", "no_speech_prob": 0.0, "avg_logprob": -0.1, "compression_ratio": 1.0})()
        eng.fast = type("F", (), {"transcribe": lambda self, *a, **k: 1 / 0})()
        eng.model = type("C", (), {"transcribe": lambda self, *a, **k: ([seg], None)})()
        assert eng.careful(long).strip() == "Open Notepad" and eng.fast is None, "the card failed: the CPU's words, and the card is left alone"
        eng.read, eng.model = reader, None

        # 2026-10-20, "okay Monday" first: room talk is read on this PC and goes nowhere; the phrase wakes; what follows is the sentence
        for said, rest in (("Okay, Monday. What time is it?", "What time is it?"), ("OK Monday", ""), ("hey monday open chrome", "open chrome"),
                           ("so I told him okay Monday, open Notepad", "open Notepad"), ("Okay Mon-day play music", "play music"),
                           ("Monday is a holiday", None), ("okay Mandy", None), ("we said okay", None), ("Mondays are fun", None),
                           ("Monday, what time is it?", "what time is it?"), ("Monday.", ""), ("Monday open Chrome", "open Chrome"),
                           ("hi Monday what's the time", "what's the time"), ("Monday morning I have a call", None), ("Monday's late", None),
                           ("Monday, Monday, Monday hey Monday play Honey Singh song on YouTube", "play Honey Singh song on YouTube")):
            assert after_wake(said, "Monday") == rest, (said, after_wake(said, "Monday"))
        assert after_wake("Okay Jarvis, lights", "Jarvis") == "lights" and after_wake("okay Monday", "Jarvis") is None, "the owner's own name"
        assert tidy("um open uh Notepad") == "open Notepad" and tidy("Hmm, play the song.") == "Play the song." and tidy("5 mm") == "5 mm"
        assert tidy("Call it, call it, call it, call it, call it.") == "Call it" and tidy("Go ahead, go ahead.") == "Go ahead, go ahead." \
            and tidy("So thank you thank you thank you thank you for coming.") == "So thank you for coming." and tidy("I had had a long day") == \
            "I had had a long day" and tidy("one two three, one two three") == "one two three, one two three", "Whisper's loop once; a person's repeat kept"
        assert DANGLING.search("open YouTube and") and DANGLING.search("Play a song by") and not DANGLING.search("open YouTube") \
            and not DANGLING.search("play Honey Singh"), "a sentence that stops on “and” isn't over"
        # a doubtful English reading of Hindi or Gujarati is read again in it, and kept only when that makes a command (2026-12-23)
        eng, tongues, back = Engine(None, lambda x: 0.0, lambda e: type("M", (), {"want": lambda self: None})()), [], ["क्रोम खोलो"]
        card = SimpleNamespace(transcribe=lambda audio, **k: tongues.append(k["language"]) or ([SimpleNamespace(text=back[0])], None))
        said = lambda lang="en-IN", sure=0.4, fast=card, read_by=(), text="Crome colo", reader="google": (  # noqa: E731
            setattr(eng, "sure", sure), setattr(eng, "fast", fast), eng._indic(SimpleNamespace(lang=lang, reader=reader, read_by=set(read_by)), chunk, text))[2]
        assert said() == "क्रोम खोलो" and said("gu-IN") == "क्रोम खोलो" and tongues == ["hi", "gu"], tongues
        assert all(said(**k) == "Crome colo" for k in ({"lang": "en-US"}, {"sure": 0.95}, {"fast": None}, {"read_by": ["google"]})) and len(tongues) == 2, "nothing read again"
        # another language the owner chose is read in it, sure or not; "any": the one Whisper hears, never an English sentence
        back[0], heard = "abre el bloc de notas", SimpleNamespace(language="es", language_probability=0.9)
        spanish = SimpleNamespace(transcribe=lambda audio, **k: tongues.append(k["language"]) or ([SimpleNamespace(text=back[0])], heard))
        assert said("es-ES", 0.95, spanish) == back[0] and said(ANY_LANG, 0.95, spanish) == back[0] and tongues[2:] == ["es", None], tongues
        heard.language_probability = 0.5
        assert said(ANY_LANG, 0.4, spanish) == "Crome colo" and said("es-ES", 0.4, spanish, read_by=["google"]) == "Crome colo", "not sure which language, or Google read it: as it was"
        heard.language, heard.language_probability = "en", 0.99
        assert said(ANY_LANG, 0.4, spanish) == "Crome colo", "English stays the careful English reading"
        del tongues[2:]
        back[0] = "आज मौसम अच्छा है"
        assert said() == "Crome colo" and said(text="open Chrome") == "open Chrome", "Hindi that is no command: the English words stand"
        eng.model = SimpleNamespace(transcribe=lambda audio, **k: ([SimpleNamespace(text=" open Chrome", no_speech_prob=0.0, avg_logprob=-0.1, compression_ratio=1.0),
                                                                    SimpleNamespace(text=" now", no_speech_prob=0.1, avg_logprob=-0.9, compression_ratio=1.0)], None))
        eng.fast = None
        assert eng.read(chunk, 5) == "open Chrome now" and 0.3 < eng.sure < 0.5, ("as sure as its least sure part", eng.sure)
        hows, model = [], eng.model
        eng.model = SimpleNamespace(transcribe=lambda audio, **k: hows.append(k.get("temperature")) or ([], None))
        eng.read(chunk, 5, None, "Monday"), eng.read(chunk, 5)
        assert hows == [0.0, None], ("looking for the name reads once; the owner's words may be read again", hows)
        eng.model = model
        sent = []
        google_read = lambda audio, lang="en-US": sent.append(lang) or ("and send it", None)  # noqa: E731
        eng = Engine(None, lambda x: 0.9, lambda e: type("M", (), {"want": lambda self: None})())
        heard = iter(["we should go out tonight", "okay Monday open Notepad"])
        eng.glance = lambda audio, vocab=None, name=None: next(heard)  # the quick look before the wake (beam 1, 2026-10-27)
        eng.read = lambda audio, beam, vocab=None, name=None, fast=False: "quick guess"
        got.clear()
        eng.start("w1", "normal", None, "google", "en-IN", "Monday")
        assert any("only after “Monday, …” or “okay Monday”" in e.get("text", "") for e in got if e["type"] == "log"), \
            ("the session line says what opens the ear: the name alone too (2026-10-22), in words since 2026-10-27", got)
        s = eng.cur
        for _ in range(round((START_S + PARTIAL_EVERY_S) * RATE / CHUNK) + 2):  # speech long enough for a partial: none read before the phrase
            eng.feed(np.zeros(CHUNK, np.float32))
        assert eng.partial is None and all(e.get("before_wake") for e in got if e.get("sid") == "w1" and e["type"] == "speech"), got
        eng._do(("commit", s, chunk))  # room talk
        assert not [e for e in got if e.get("sid") == "w1" and e["type"] in ("partial", "wake", "final")] and not sent and s.n["room"] == 1
        eng._do(("commit", s, chunk))  # the phrase, and a command after it, in one breath: read here
        eng._do(("commit", s, chunk))  # the next phrase goes to the reader asked for (Google here)
        eng._do(("final", s))
        evs = [e for e in got if e.get("sid") == "w1"]
        assert [e["type"] for e in evs].count("wake") == 1 and sent == ["en-IN", "en-IN"], \
            ("woken once; the phrase that opened with the name and what followed went to Google (2026-11-20), the room's talk before never", evs, sent)
        fin = next(e for e in evs if e["type"] == "final")
        assert fin["text"] == "Open Notepad and send it" and fin["woke"] is True, fin
        heard = iter(["Okay Monday.", "OK Monday"])
        eng.start("w4", "normal", None, "google", "en-IN", "Monday")
        s = eng.cur
        eng._do(("commit", s, chunk))
        assert s.bare and s.ep.end_s == WAKE_S, "“okay Monday” alone: the same sentence waits for the rest"
        for _ in range(round(START_S * RATE / CHUNK) + 1):  # and the owner goes on: their own patience again
            eng.feed(np.zeros(CHUNK, np.float32))
        assert not s.bare and s.ep.end_s == END_S["normal"], (s.bare, s.ep.end_s)
        eng.cancel("w4")
        got.clear()
        eng.start("w2", "normal", None, "google", "en-IN", "Monday")
        s = eng.cur
        eng._do(("commit", s, chunk))
        eng._do(("final", s))
        assert [e["type"] for e in got if e.get("sid") == "w2"] == ["start", "wake", "end"] and eng.awake_until > time.monotonic(), \
            ("“okay Monday” alone: no sentence, and the next one is let in", got)
        eng.start("w3", "normal", None, "google", "en-IN", "Monday")
        assert eng.cur.awake and any(e.get("sid") == "w3" and e["type"] == "wake" and e.get("carried") for e in got) and not eng.awake_until
        eng.cancel("w3")
        # 2026-11-20: the name and the request in one breath are the sentence's reader's words too (base.en wrote the owner's "Monday,
        # open WhatsApp" as "Open watch the phone", whoever read the rest). Only a phrase that opens with the name is sent, and its
        # reading counts only when it holds the name too
        google_was, read_was = google_read, eng.read
        google_read = lambda audio, lang="en-US": sent.append(lang) or ("Monday open WhatsApp", None)  # noqa: E731
        for sid, glanced, final, asked in (("c1", "Monday, open watch the phone", "Open WhatsApp", 1),
                                           ("c2", "so I told him okay Monday open watch the phone", "Open watch the phone", 0)):
            heard = iter([glanced])
            sent.clear()
            got.clear()
            eng.start(sid, "normal", None, "google", "en-IN", "Monday")
            s = eng.cur
            eng._do(("commit", s, chunk))
            eng._do(("final", s))
            fin = next(e for e in got if e.get("sid") == sid and e["type"] == "final")
            assert fin["text"] == final and len(sent) == asked, (sid, "Google's words after the name; a phrase with talk before the name stays here", fin, sent)
        assert opens_with_wake("Okay, Monday. What time is it?", "Monday") and not opens_with_wake("we said okay Monday open it", "Monday") \
            and not opens_with_wake("open it", "Monday")
        google_read = google_was
        # "Monday" … "Monday" (2026-11-20): the name again, alone, in the sentence the name let in, is still only the phrase: no sentence
        # goes to Core (it became a task for Hermes), and the next one is let in
        got.clear()
        eng.awake_until = time.monotonic() + WAKE_S
        eng.start("n1", "normal", None, "whisper", "en-IN", "Monday")
        s, eng.read = eng.cur, lambda audio, beam, vocab=None, name=None, fast=False: "Monday."
        eng._do(("commit", s, chunk))
        eng._do(("final", s))
        assert s.awake and not [e for e in got if e.get("sid") == "n1" and e["type"] == "final"] and eng.awake_until > time.monotonic(), got
        eng.read, eng.awake_until = read_was, 0.0
        # the owner's own names (2026-11-20, "I can call you anything"): each wakes like Monday's; a near spelling is put right (a
        # reader writes a name it doesn't know as it sounds), a short one counts only exactly, the room talking about one stays room
        voices.set_names(["Buddy", "Jarvis", "Max", "Big Boss"])
        for said, rest in (("Jervis, open Notepad", "open Notepad"), ("okay Javis what time is it", "what time is it"), ("Buddy.", ""),
                           ("hey big boss, play music", "play music"), ("Big-Boss open Chrome", "open Chrome"), ("Max, stop", "stop"),
                           ("Mack, stop", None), ("Travis, open the door", None), ("Jarvis is a film character", None), ("body lotion", None),
                           ("Monday, open Notepad", "open Notepad"), ("Mandy, open the door", None)):
            assert after_wake(said, "Monday") == rest, (said, after_wake(said, "Monday"))
        assert heard_name("Jervis, open Notepad", "Monday") == "Jarvis, open Notepad" and heard_name("Mandy, open", "Monday") == "Mandy, open"
        assert led("okay Jervis", "Monday") and not led("Jervis", "Monday") and second_look("x", "Jervis.", "Monday") == ""
        voices.set_names(["Buddy"])
        # the voice gate when the name comes alone, too short to judge (2026-11-10: the owner pauses after "Monday"): told with the phrase after it, before
        # that phrase is read or sent anywhere; in this sentence, or the next one the bare name lets in. A stand-in voice: the owner's samples are positive.
        voices_was, eng.voices = eng.voices, type("V", (), {"of": lambda self, a: [float((a > 0).mean()), float((a < 0).mean())]})()
        for who, sign, carried in (("vo", 1.0, False), ("vx", -1.0, False), ("vc", -1.0, True), ("vd", 1.0, True)):
            name, then = np.full(int(1.1 * RATE), sign, np.float32), np.full(int(1.0 * RATE), sign, np.float32)
            heard, eng.awake_until = iter(["Monday."]), 0.0
            sent.clear()
            eng.start(who, "normal", None, "google", "en-IN", "Monday", voiceprint=[1.0, 0.0])
            s = eng.cur
            eng._do(("commit", s, [name]))
            assert s.awake and s.voice_due is not None and not sent, (who, "the name alone: let in, its voice told with what follows")
            if carried:  # the sentence ends on the name: the next one is let in, its first phrase told with the name
                eng._do(("final", s))
                eng.start(who + "2", "normal", None, "google", "en-IN", "Monday", voiceprint=[1.0, 0.0])
                s = eng.cur
                assert s.awake and s.voice_due is not None and eng.voice_due is None, (who, "carried, with its voice still to tell")
            eng._do(("commit", s, [then]))
            mine = sign > 0
            assert s.awake == mine and bool(sent) == mine and (s.n.get("other", 0) == 0) == mine and s.voice_due is None, (who, s.awake, sent, s.n)
            eng.cancel(None)
        heard, eng.awake_until = iter(["Monday, stop"]), 0.0  # 2026-11-20: the name and a word in one short breath, too short to tell whose
        sent.clear()                                          # voice it is: it stays this PC's (only the owner's voice leaves it)
        eng.start("vs", "normal", None, "google", "en-IN", "Monday", voiceprint=[1.0, 0.0])
        s = eng.cur
        eng._do(("commit", s, [np.full(int(1.1 * RATE), 1.0, np.float32)]))
        assert s.awake and s.voice_due is not None and not sent, ("a short phrase with the name: let in, read here, nothing sent", sent)
        eng.cancel(None)
        # the PC locked (docs/adr/0045, the owner: "for me only … for others it'll be like open first to use it"): only a voice told to be the
        # owner's gets in, whatever let the sentence in; anyone else is told to unlock first (`locked_out`, why), and nothing of theirs leaves this PC
        lk = lambda sid: [(e["type"], e.get("why")) for e in got if e.get("sid") == sid and e["type"] in ("locked_out", "final", "voice")]  # noqa: E731
        long_ = lambda sign: np.full(int(3.0 * RATE), sign, np.float32)  # noqa: E731  (long enough to tell whose voice, locked: VOICE_LOCKED_MIN_S)
        assert Engine._least(type("S", (), {"locked": True})) > Engine._least(type("S", (), {"locked": False})), "locked: more of it is heard first"
        for who, sign, print_ in (("lo", 1.0, [1.0, 0.0]), ("lx", -1.0, [1.0, 0.0]), ("ln", 1.0, None)):
            heard, eng.awake_until = iter(["Monday, what time is it?"]), 0.0
            got.clear()
            sent.clear()
            eng.start(who, "normal", None, "google", "en-IN", "Monday", voiceprint=print_, locked=True)
            s = eng.cur
            eng._do(("commit", s, [long_(sign)]))
            eng._do(("final", s))
            want = [("voice", None), ("final", None)] if who == "lo" else [("locked_out", "other" if print_ else "unknown")]
            assert lk(who) == want and bool(sent) == (who == "lo"), (who, lk(who), sent)
        for who, sign in (("lc", -1.0), ("ld", 1.0)):  # a clap lets it in: its first phrase tells whose voice, before it is read off this PC
            got.clear()
            sent.clear()
            eng.start(who, "normal", None, "google", "en-IN", "Monday", voiceprint=[1.0, 0.0], locked=True)
            s = eng.cur
            eng.awake(WAKE_S)
            assert s.awake and s.voice_due is not None, (who, "let in by the clap, its voice still to tell")
            eng._do(("commit", s, [long_(sign)]))
            assert lk(who) == ([("voice", None)] if sign > 0 else [("locked_out", "other")]) and s.awake == (sign > 0) and bool(sent) == (sign > 0), \
                (who, lk(who), sent)
            eng.cancel(None)
        between = np.concatenate([np.full(int(0.81 * RATE), 1.0, np.float32), np.full(int(2.19 * RATE), -1.0, np.float32)])  # (.35: over VOICE_SAME, under VOICE_LOCKED)
        for who, locked in (("lb", True), ("lb2", False)):
            heard, eng.awake_until = iter(["Monday, what time is it?"]), 0.0
            got.clear()
            eng.start(who, "normal", None, "google", "en-IN", "Monday", voiceprint=[1.0, 0.0], locked=locked)
            s = eng.cur
            eng._do(("commit", s, [between]))
            eng._do(("final", s))
            assert lk(who) == ([("locked_out", "other")] if locked else [("final", None)]), (who, "the locked bar is the owner's own: the room's .35 isn't", lk(who))
        was = eng.voices  # a voice that can't be told: let in as the bare name is, for Core to ask about, and read on this PC only (2026-12-30)
        eng.voices = type("V", (), {"of": lambda self, a: [0.2, 0.98 ** 0.5]})()
        for who, says, locked in (("ln", ["Monday, what time is it?"], False), ("ln2", ["Okay Monday.", "What time is it?"], False), ("ln3", ["Monday, what time is it?"], True)):
            heard, eng.awake_until = iter(says), 0.0
            got.clear()
            sent.clear()
            eng.start(who, "normal", None, "google", "en-IN", "Monday", voiceprint=[1.0, 0.0], locked=locked)
            s = eng.cur
            for part in says:
                eng._do(("commit", s, [np.full(int(1.1 * RATE), 1.0, np.float32) if part == "Okay Monday." else long_(1.0)]))
            assert (s.awake, s.named, s.near) == ((False, False, False) if locked else (True, True, True)) and not sent, (who, s.awake, s.named, s.near, sent, got)
            assert any(e["type"] == "voice" and e.get("near") and not e.get("mine") for e in got) != locked, (who, got)
            eng.cancel(None)
        for who, more, new in (("ln4", [1.0, 0.0], False), ("ln5", [-1.0, 0.0], False), ("ln6", [0.2, 0.98 ** 0.5], True)):  # the name alone in such a voice: told with what follows, in the next sentence too
            eng.voices = type("V", (), {"of": lambda self, a, more=more: [0.2, 0.98 ** 0.5] if len(a) < 3.5 * RATE else more})()
            heard, eng.awake_until = iter(["Okay Monday.", "What time is it?"]), 0.0
            sent.clear()
            eng.start(who, "normal", None, "google", "en-IN", "Monday", voiceprint=[1.0, 0.0])
            s = eng.cur
            eng._do(("commit", s, [long_(1.0)]))
            assert s.awake and s.near and s.voice_due is not None, (who, s.awake, s.near)
            if new:
                eng._do(("final", s))
                eng.start(who + "b", "normal", None, "google", "en-IN", "Monday", voiceprint=[1.0, 0.0])
                s = eng.cur
            eng._do(("commit", s, [long_(1.0)]))
            assert (s.awake, s.near, bool(sent)) == {"ln4": (True, False, True), "ln5": (False, False, False), "ln6": (True, True, False)}[who], (who, s.awake, s.near, sent)
            eng.cancel(None)
        eng.voices, eng.awake_until = was, 0.0
        heard, eng.awake_until = iter(["Monday, what time is it?"]), 0.0  # another voice, long enough to tell: not even read (2026-12-24)
        eng.start("lv", "normal", None, "google", "en-IN", "Monday", voiceprint=[1.0, 0.0])
        s = eng.cur
        eng._do(("commit", s, [long_(-1.0)]))
        assert next(heard, None) and not s.awake and s.n["room"] == 1, "a video's sentence is told by its voice, and nothing of it is read"
        eng.cancel(None)
        heard, eng.awake_until = iter(["Monday, stop"]), 0.0  # the owner's name and a word, too short to tell whose voice, and nothing after: not let in
        got.clear()
        sent.clear()
        eng.start("lu", "normal", None, "google", "en-IN", "Monday", voiceprint=[1.0, 0.0], locked=True)
        s = eng.cur
        eng._do(("commit", s, [np.full(int(1.1 * RATE), 1.0, np.float32)]))
        eng._do(("final", s))
        assert lk("lu") == [("locked_out", "unsure")] and not sent, (lk("lu"), sent)
        got.clear()  # the PC locks while a sentence a clap let in is open: that sentence too
        eng.start("lm", "normal", None, "google", "en-IN", "Monday", voiceprint=[1.0, 0.0])
        s = eng.cur
        eng.awake(WAKE_S)
        assert s.awake and s.voice_due is None and not s.locked, "unlocked: a clap lets it in, as ever"
        eng.lock(True)
        assert s.locked and eng.locked and s.voice_due is not None, "locked now: its voice is told first"
        eng._do(("commit", s, [long_(-1.0)]))
        assert lk("lm") == [("locked_out", "other")] and not s.awake, lk("lm")
        eng.lock(False)
        eng.cancel(None)
        assert not eng.locked, "unlocked again"
        eng.voices = voices_was
        eng.start("p2", "hold", None, "google", "en-IN", "Monday")
        assert eng.cur.awake and eng.cur.wake is None, "push-to-talk needs no phrase"
        eng.cancel("p2")
        eng.careful = lambda audio, vocab=None: "open YouTube and"
        eng.start("d1", "normal", None, "whisper", "en-IN")
        s = eng.cur
        eng._do(("commit", s, chunk))
        assert s.bare and s.ep.end_s == DANGLING_S, "“open YouTube and”, then a pause: the sentence waits for the rest"
        eng.cancel("d1")
        eng.glance = lambda audio, vocab=None, name=None: "Look came in day, what time it is?"  # the first reading misreads the phrase (live, 2026-10-20)
        eng.read = lambda audio, beam, vocab=None, name=None, fast=False: "Okay Monday, what time is it?" if beam == BEAM_COMMIT and "Okay Monday" in vocab else "x"
        got.clear()
        eng.start("w5", "normal", None, "google", "en-IN", "Monday")
        s = eng.cur
        eng._do(("commit", s, chunk))
        eng._do(("final", s))
        fin = next((e for e in got if e.get("sid") == "w5" and e["type"] == "final"), {})
        assert fin.get("text") == "What time is it?" and fin.get("woke"), ("the second look, told to expect the phrase, wakes it; the sentence's reader is "
                                                                         "asked for the words too (2026-11-20), and a reading of its without the name isn't used", got)
        # 2026-10-22, the owner: "if im saying only monday hen too it cant": the bare name alone opens the ear as "okay Monday" does, and
        # what it lets in is marked `named`: Core asks Jev whether that is said to Monday (2026-10-21 it had opened nothing at all)
        heard = iter(["Monday."])
        eng.glance = eng.careful = lambda audio, vocab=None, name=None: next(heard)  # (careful: the words after the wake, read here)
        eng.awake_until = 0.0
        got.clear()
        eng.start("n1", "normal", None, "whisper", "en-IN", "Monday")
        s = eng.cur
        eng._do(("commit", s, chunk))
        assert s.named and s.awake and s.bare and s.ep.end_s == WAKE_S, "the bare name alone: the same sentence waits for the rest"
        eng._do(("final", s))
        assert [(e["type"], e.get("named")) for e in got if e.get("sid") == "n1"] == [("start", None), ("wake", True), ("end", None)] \
            and eng.awake_until > time.monotonic() and eng.awake_named, ("no words, and the next sentence let in, marked", got)
        eng.start("n1b", "normal", None, "whisper", "en-IN", "Monday")
        assert eng.cur.awake and eng.cur.named and not eng.awake_until and any(
            e.get("sid") == "n1b" and e["type"] == "wake" and e.get("carried") and e.get("named") for e in got), ("the next one, marked", got)
        eng.cancel("n1b")
        x, much = np.zeros(CHUNK, np.float32), lambda secs, p: [p] * round(secs * RATE / CHUNK)
        for clap, before, quiet, again, begins in ((0, 0, 0.5, None, True), (0, 0, 6, None, True), (0, 0, WAKE_S + 1, None, False),  # the name alone lets in what begins
                                                   (1, 0, 6, None, True), (1, 0, WAKE_S + 1, None, False),  # within WAKE_S, a clap too, not what is said a minute later;
                                                   (0, 6, 5, None, True),  # what was heard while the name was read (a slow PC) is not taken off it;
                                                   (0, 0, WAKE_S + 1, 2, True), (1, 0, WAKE_S + 1, 2, True)):  # and a second clap starts it again
            eng.gap.extend((x, p) for p in much(before, 0.0))
            eng.awake_until, eng.awake_named = 0.0 if clap else time.monotonic() + WAKE_S, not clap
            eng.start("n1c", "normal", None, "whisper", "en-IN", "Monday")
            if clap:
                eng.awake(WAKE_S)
            s = eng.cur
            assert s.awake, "let in"
            while eng.gap:
                eng._feed(s, *eng.gap.popleft())
            for p in much(quiet, 0.0):
                eng._feed(s, x, p)
            if again:
                eng.awake(WAKE_S)
            for p in much(again or 0, 0.0) + much(1.5, 1.0):
                eng._feed(s, x, p)
            assert s.n["speech"] == 1 and s.awake is begins, (clap, before, quiet, again, s.awake, s.left, s.n)
            why = [e["text"] for e in got if "left alone" in e.get("text", "")]  # said in the log when it is, and only then: how late, never its words
            assert ([f"it began {quiet:.0f} s after" in w for w in why] == ([] if begins else [True])), (quiet, begins, why)
            got[:] = [e for e in got if "left alone" not in e.get("text", "")]
            eng.cancel("n1c")
        mic, eng.mic = eng.mic, SimpleNamespace(want=lambda: [eng._feed(eng.cur, x, p) for p in much(1, 1.0)] and None)  # it speaks before `start` is through:
        eng.awake_until, eng.awake_named = time.monotonic() + WAKE_S, True  # begun is begun, however long it goes on
        eng.start("n1c", "normal", None, "whisper", "en-IN", "Monday")
        s, eng.mic = eng.cur, mic
        for p in much(WAKE_S + 1, 1.0) + much(1, 0.0) + much(1.5, 1.0):
            eng._feed(s, x, p)
        assert s.n["speech"] == 2 and s.awake, (s.n, s.awake, s.left)
        eng.cancel("n1c")
        eng.jobs.clear()
        got[:] = [e for e in got if e.get("sid") != "n1c"]
        # let in and not speaking yet: the card is touched once, by the name alone, a clap, the key; not for the room, and a card that fails harms nothing (2026-12-25)
        was, touched = eng.fast, []
        eng.fast = SimpleNamespace(lock=threading.Lock(), transcribe=lambda x, **k: touched.append(len(x)) or ([], None))

        def warmed(n):
            until = time.monotonic() + 10
            while len(touched) < n and time.monotonic() < until:
                time.sleep(0.01)
            time.sleep(0.05)
            return len(touched) == n and not touched.clear()
        eng.start("n1w", "normal", None, "whisper", "en-IN", "Monday")
        assert warmed(0), "the room's session: the card is left alone"
        eng.awake(WAKE_S)
        assert warmed(1), "a clap"
        eng.cancel("n1w")
        eng.awake_until, eng.awake_named = time.monotonic() + WAKE_S, True
        eng.start("n1w", "normal", None, "whisper", "en-IN", "Monday")
        assert warmed(1), "the sentence after the name"
        eng.cancel("n1w")
        eng.start("n1w", "hold", None, "whisper", "en-IN", "Monday")
        assert warmed(1), "the key"
        eng.cancel("n1w")
        eng.start("n1w", "normal", None, "whisper", "en-IN", None)
        assert warmed(0), "an ear without a wake phrase opens all day"
        eng.cancel("n1w")
        heard = iter(["Monday."])
        eng.start("n1w", "normal", None, "whisper", "en-IN", "Monday")
        eng._do(("commit", eng.cur, chunk))
        assert eng.cur.awake and warmed(1), "the name alone"
        eng.cancel("n1w")
        eng.fast.transcribe = lambda x, **k: 1 / 0
        eng.start("n1w", "hold", None, "whisper", "en-IN", "Monday")
        until = time.monotonic() + 10
        while eng.fast and time.monotonic() < until:
            time.sleep(0.01)
        assert eng.cur.awake and eng.fast is None, "a card that fails is given up (mind_card starts another), and the sentence goes on"
        eng.cancel("n1w")
        new, gone = object(), threading.Event()
        eng.fast = SimpleNamespace(lock=threading.Lock(), transcribe=lambda x, **k: (setattr(eng, "fast", new), gone.set(), 1 / 0))
        eng.start("n1w", "hold", None, "whisper", "en-IN", "Monday")
        assert gone.wait(10) and not time.sleep(0.05) and eng.fast is new, "the old card fails after the new one is there: the new one stays"
        eng.cancel("n1w")
        eng.fast = was
        got[:] = [e for e in got if e.get("sid") != "n1w"]
        # 2026-11-26: a wake says whether Monday's own name woke it (`own`), and only that starts Wispr Flow (core/native.py Ear); a carried
        # wake (the next sentence, a clap) and another name ("Hey Buddy" in room talk) don't say it
        assert [e.get("own") for e in got if e["type"] == "wake"] == [True, None], ("“Monday.” is `own`; the carried one isn't", got)
        heard = iter(["Hey Buddy, open Notepad.", "Hey Buddy, open Notepad."])  # (the glance, then the careful reading)
        got.clear()
        eng.start("n1o", "normal", None, "whisper", "en-IN", "Monday")
        eng._do(("commit", eng.cur, chunk))
        assert eng.cur.awake and [e.get("own") for e in got if e["type"] == "wake"] == [None], ("another name: not `own`", got)
        eng.cancel("n1o")
        heard = iter(["Monday.", "open Notepad"])
        got.clear()
        eng.start("n2", "normal", None, "whisper", "en-IN", "Monday")
        s = eng.cur
        eng._do(("commit", s, chunk))
        eng._do(("commit", s, chunk))
        eng._do(("final", s))
        fin = next((e for e in got if e.get("sid") == "n2" and e["type"] == "final"), {})
        assert fin.get("text", "").lower() == "open notepad" and fin.get("woke") and any(
            e.get("sid") == "n2" and e["type"] == "wake" and e.get("named") for e in got), ("“Monday, … open Notepad”: let in, marked", got)
        heard = iter(["Okay Monday."])
        got.clear()
        eng.start("n4", "normal", None, "whisper", "en-IN", "Monday")
        eng._do(("commit", eng.cur, chunk))
        assert eng.cur.awake and not eng.cur.named and not any(e.get("named") for e in got), "“okay Monday”: said to Monday, no question"
        eng.cancel("n4")
        eng.glance = lambda audio, vocab=None, name=None: "so we go out tonight"
        eng.read = lambda audio, beam, vocab=None, name=None, fast=False: "Monday." if beam == BEAM_COMMIT and "Okay Monday" in (vocab or "") else "x"
        eng.start("n3", "normal", None, "whisper", "en-IN", "Monday")
        s = eng.cur
        eng._do(("commit", s, chunk))
        assert s.n["room"] == 1 and not s.named and not s.awake, "the second look, told to expect the name, heard it in room talk: room"
        eng.cancel("n3")
        # 2026-10-27: the second look counts the bare name too, where a reader told to expect it may really have heard it (second_look)
        assert second_look("Mandy.", "Monday.", "Monday") == "" and second_look("", "Monday", "Monday") == "" \
            and second_look("I'm on day", "Monday.", "Monday") == "", "a lone name, misread or missed by the quick look"
        assert second_look("so we go out tonight", "Monday.", "Monday") is None, "a room sentence read whole: the name over it is made up"
        assert second_look("Open my money.", "Monday, Monday, Monday", "Monday") is None and second_look("Money,", "Monday, Monday", "Monday") is None, \
            "a reader that made the name up echoes its prompt (the wake-check's “money” clips, 2026-10-27): the name once is the owner's"
        assert second_look("Mandy, open the door.", "Monday, open the door.", "Monday") is None \
            and second_look("", "Monday open Chrome", "Monday") is None, \
            "the name and more, from a reader told to expect it: room (“Mandy, open the door” came back as the name; the wake-check, 2026-10-27)"
        assert second_look("x", "Monday is a holiday", "Monday") is None and second_look("x", "Mondays are fun", "Monday") is None \
            and second_look("x", "see you Monday morning", "Monday") is None, "the room talking about Monday stays room (2026-10-21)"
        assert second_look("look came in day what time", "Okay Monday, what time is it?", "Monday") == "what time is it?", "led: as before"
        heard = iter(["Mandy."])
        eng.glance = lambda audio, vocab=None, name=None: next(heard)
        got.clear()
        eng.start("n5", "normal", None, "whisper", "en-IN", "Monday")
        s = eng.cur
        eng._do(("commit", s, chunk))
        assert s.awake and s.named and s.bare and any(e.get("sid") == "n5" and e["type"] == "wake" and e.get("named") for e in got), \
            ("“Mandy.” at a glance, “Monday.” on the second look: let in, marked", got)
        eng.cancel("n5")
        heard = iter(["Mandy, open the door."])
        eng.read = lambda audio, beam, vocab=None, name=None, fast=False: "Monday, open the door." if beam == BEAM_COMMIT and "Okay Monday" in (vocab or "") else "x"
        got.clear()
        sent.clear()
        eng.start("n6", "normal", None, "google", "en-IN", "Monday")
        s = eng.cur
        eng._do(("commit", s, chunk))
        assert s.n["room"] == 1 and not s.awake and not sent, ("a name like it, with a request: room, and nothing of it sent (the wake-check, 2026-10-27)", got, sent, s.n)
        eng.cancel("n6")
        del eng.careful  # (the real careful reading again: it goes through read, stubbed below)
        eng.glance = lambda audio, vocab=None, name=None: "Monday open note pad"
        eng.read = lambda audio, beam, vocab=None, name=None, fast=False: "Monday, open Notepad." if beam == BEAM_COMMIT else "x"
        got.clear()
        eng.start("n7", "normal", None, "whisper", "en-IN", "Monday")
        s = eng.cur
        eng._do(("commit", s, chunk))
        eng._do(("final", s))
        fin = next((e for e in got if e.get("sid") == "n7" and e["type"] == "final"), {})
        assert not s.named and fin.get("text") == "Open Notepad.", ("one breath: woken at a glance, the request's words read carefully", got)
        eng.glance = lambda audio, vocab=None, name=None: "Monday play the latest video"  # the room's TV right after the name, at a glance
        eng.read = lambda audio, beam, vocab=None, name=None, fast=False: "Monday." if beam == BEAM_COMMIT else "x"  # ...and not on the careful reading
        got.clear()
        eng.start("n8", "normal", None, "whisper", "en-IN", "Monday")
        s = eng.cur
        eng._do(("commit", s, chunk))
        assert s.named and s.bare and any(e.get("sid") == "n8" and e["type"] == "wake" and e.get("named") for e in got), \
            ("the careful reading decides the words: the name alone, marked, waiting for the rest", got)
        eng.cancel("n8")
        import types as _t  # read(): a half-second "Monday" Whisper doubts is speech is kept; longer, or other words, dropped as before
        seg = lambda text, doubt: _t.SimpleNamespace(text=text, no_speech_prob=0.9 if doubt else 0.0, avg_logprob=-1.6 if doubt else -0.3)  # noqa: E731
        eng.model = _t.SimpleNamespace(transcribe=lambda audio, **k: ([seg(" Monday.", True)], None))
        short, longer = np.zeros(int(NAME_CLIP_S * RATE), np.float32), np.zeros(int(NAME_CLIP_S * RATE) + CHUNK, np.float32)
        assert Engine.read(eng, short, BEAM_PARTIAL, None, "Monday") == "Monday." and Engine.read(eng, short, BEAM_PARTIAL) == "" \
            and Engine.read(eng, longer, BEAM_PARTIAL, None, "Monday") == "", "the exception: a short clip, the name, asked for"
        eng.model.transcribe = lambda audio, **k: ([seg(" Thank you.", True), seg(" Monday.", False)], None)
        assert Engine.read(eng, short, BEAM_PARTIAL, None, "Monday") == "Monday.", "other doubted words still go"
        eng.model = None
        # two claps or a snap heard by Core (the `awake` op, 2026-10-21): a gated sentence already open is let in now; else the next one
        eng.cancel("w5")
        got.clear()
        eng.start("c1", "normal", None, "google", "en-IN", "Monday")
        assert eng.cur is not None and not eng.cur.awake, "the gate first"
        eng.awake(8.0)
        assert eng.cur.awake and any(e.get("sid") == "c1" and e["type"] == "wake" and e.get("carried") for e in got), ("let in at once", got)
        eng.cancel("c1")
        eng.awake(8.0)
        assert eng.awake_until > time.monotonic(), "no sentence open: the next one, within the window"
        got.clear()
        eng.start("c2", "normal", None, "google", "en-IN", "Monday")
        assert eng.cur.awake and not eng.awake_until and any(e.get("sid") == "c2" and e["type"] == "wake" for e in got), ("the next sentence", got)
        eng.cancel("c2")
        # 2026-10-27, the deaf gap (GAP_MAX_S): the name said while the last sentence's phrases are still being read is heard, by the next
        # sentence: the sentence over at the microphone waits in `finishing` (the microphone stays open), what is said meanwhile in `gap`
        talking, reading = [False], threading.Event()
        eng = Engine(None, lambda x: 0.9 if talking[0] else 0.0, lambda e: type("M", (), {"want": lambda self: None})())
        heard = iter(["we should go out tonight", "Monday, open Notepad"])
        eng.glance = lambda audio, vocab=None, name=None: (reading.wait(5), next(heard))[1]  # the room phrase is read as long as the test says
        eng.read = lambda audio, beam, vocab=None, name=None, fast=False: "x"
        say = lambda secs: [eng.feed(np.zeros(CHUNK, np.float32)) for _ in range(round(secs * RATE / CHUNK))]  # noqa: E731
        got.clear()
        eng.start("g1", "quick", None, "whisper", "en-IN", "Monday")
        s1 = eng.cur
        talking[0] = True
        say(1.0)  # a room phrase...
        talking[0] = False
        say(END_S["quick"] + 0.1)  # ...and the silence that ends the sentence, while that phrase is still being read
        for _ in range(100):
            if eng.reading:
                break
            time.sleep(0.01)
        n0 = len(eng.gap)  # (the few chunks of silence after the end)
        assert eng.cur is None and eng.finishing is s1 and eng.reading and n0 <= 4, ("over at the microphone, waiting for its reader", n0)
        talking[0] = True
        say(1.0)  # "Monday, open Notepad", said meanwhile
        talking[0] = False
        say(END_S["quick"] + 0.1)
        assert len(eng.gap) == n0 + round(1.0 * RATE / CHUNK) + round((END_S["quick"] + 0.1) * RATE / CHUNK) and eng.finishing is s1, \
            ("kept for the next sentence", len(eng.gap))
        eng.start("g2", "quick", None, "whisper", "en-IN", "Monday")  # (Core opens it after g1's end; early here: a start never cancels
        s2 = eng.cur                                                 #  the sentence being read)
        assert eng.finishing is s1 and not s1.gone and eng.cur is s2, "a start cancels only a sentence still capturing: g1's final still comes"
        reading.set()
        say(0.1)  # the next chunks: the gap is heard first
        for _ in range(250):
            if any(e.get("sid") == "g2" and e["type"] == "end" for e in got):
                break
            time.sleep(0.02)
        evs = [(e.get("sid"), e["type"]) for e in got if e["type"] in ("wake", "final", "end")]
        assert evs == [("g1", "end"), ("g2", "wake"), ("g2", "final"), ("g2", "end")], ("g1 ends with no words; g2 heard the name", evs)
        assert next(e["text"] for e in got if e.get("sid") == "g2" and e["type"] == "final") == "Open Notepad" and s1.n["room"] == 1 \
            and len(eng.gap) <= n0 + round(0.1 * RATE / CHUNK) and eng.finishing is None and eng.cur is None, (got, len(eng.gap))
        got.clear()
        eng.start("g3", "quick", None, "whisper", "en-IN", "Monday")
        s3 = eng.cur
        talking[0] = True
        say(1.0)
        talking[0] = False
        say(END_S["quick"] + 0.1)
        assert eng.finishing is s3
        eng.cancel("g3", "the window closed")  # Core let go of it while its reader was busy: its end comes, its final never
        assert s3.gone and eng.finishing is None and any(e.get("sid") == "g3" and e["type"] == "end" for e in got)
        say(0.5)
        eng.start("p3", "hold")
        assert not eng.gap, "push-to-talk begins at the key, not with what the room said before it"
        eng.cancel("p3")
        # 2026-10-27, reconnection: a lasting refusal is tried again by the ear itself; when the microphone is back, Core hears of it
        from . import wake as wake_
        level_ = wake_.mic_level
        for told_, back_ in (({"peak_dbfs": -90.3}, None), ({"peak_dbfs": -60.5}, -60.5), ({"error": "none"}, None)):
            wake_.mic_level = lambda _s, told_=told_: told_
            assert mic_back() == back_, (told_, "one bit of a sample is no sound (2026-12-18: \"back\", and lost again 4 s later)")
        wake_.mic_level = level_
        assert [retry_in(s) for s in (0, 59, 61, 900)] == [3.0, 3.0, MIC_RETRY_S, MIC_RETRY_S], "often in the first minute: the PC woke up, and the owner speaks"
        MIC_RETRY_S, mic_back = 0.02, lambda: -31.5  # noqa: F811
        m = Mic(eng)
        got.clear()
        m.error = ("audio-capture", "no microphone")
        m._lost()
        m.retry.join(2)
        assert not m.retry.is_alive() and m.error is None and any(e["type"] == "microphone" and e.get("ok") for e in got), got
        mic_back = lambda: None  # noqa: E731, F811  (still nothing: it keeps trying, until a sentence wants it and it opens)
        m.error = ("audio-capture", "no microphone")
        m._lost()
        time.sleep(0.1)
        assert m.retry.is_alive() and m.error is not None and sum(e["type"] == "microphone" for e in got) == 1, got
        _open = threading.Event()  # (open until the retry has seen it: 0.2 s were over before it looked, on a full PC, 2026-12-25)
        m.thread = threading.Thread(target=_open.wait, args=(30,), daemon=True)
        m.thread.start()
        m.retry.join(10)
        _open.set()
        assert not m.retry.is_alive(), "a sentence opened the microphone meanwhile: the retry ends"
        # a microphone as slow as on a PC short of memory: a sentence that comes while it is still trying to open, or closing, gets one that hears, or is told
        class _Slow:
            made, closing = [], threading.Event()

            def __init__(self, _kind, _feed):
                self.state, self.why, self.name, self.first_error = "off", None, "a slow microphone", threading.Event()
                _Slow.made.append(self)

            def start(self):
                if self is not _Slow.made[0]:  # (Windows never answers the first try)
                    self.state = "on"
                    self.first_error.set()
                return self

            def stop(self):
                self.state = "off"
                _Slow.closing.set()
                time.sleep(0.3)

        def _ask():  # as the window does: told that it failed, it asks again -> does the microphone it was promised hear?
            for _ in range(60):
                if m.want() is None:
                    return m.open and _Slow.made[-1].state == "on"
        _was, _told = (Capture, MIC_OPEN_S, MIC_IDLE_S, MIC_RETRY_S), []
        Capture, MIC_OPEN_S, MIC_IDLE_S, MIC_RETRY_S = _Slow, 0.5, 0.05, 60  # noqa: F811
        _eng = SimpleNamespace(np=eng.np, cur="a sentence", finishing=None, gap=deque(), feed=lambda c: None)
        Cleaner(eng.np, suppress=False)  # (loaded before, as serve() does: the first time took over 30 s on a full PC)
        m = Mic(_eng)
        _eng.mic_failed = lambda code, _w: _told.append(m.open)
        assert m.want() is not None and not m.open, "Windows didn't open it in time: the sentence is told"
        assert _ask() and len(_Slow.made) == 2, ("the next one, while the first try still closes", m.open, len(_Slow.made))
        _Slow.closing.clear()
        _eng.cur = None  # (nobody wants it: it closes)
        assert _Slow.closing.wait(10)
        _eng.cur = "a sentence"
        assert _ask() and len(_Slow.made) == 3, "a sentence that comes while it closes"
        assert m.want() is None and len(_Slow.made) == 3, "open and hearing: the next sentence goes on with it"
        for _n, _st in enumerate(("lost", "silent"), 4):
            _Slow.made[-1].state = _st
            for _ in range(1000):
                if _told:
                    break
                time.sleep(0.01)
            assert _told == [False], f"{_st}: taken back before the sentence hears of it, so the next one opens it anew"
            _told.clear()
            assert _ask() and len(_Slow.made) == _n, (_st, len(_Slow.made))
        _eng.cur = None
        m.thread.join(10)
        Capture, MIC_OPEN_S, MIC_IDLE_S, MIC_RETRY_S = _was
        import subprocess  # Core gone (its end of the pipe closed): the ear ends at its next word, with no traceback (core.log 2026-10-17)
        r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import core.hear as h; h.OUT.close(); "
                            "h.Card.now = type('C', (), {'close': lambda s: print('card ended', file=sys.stderr, flush=True)})(); h.emit(type='ready'); print('still here')", str(Path(__file__).resolve().parents[1])],
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == 0 and "Traceback" not in r.stderr and "still here" not in r.stdout and "card ended" in r.stderr, (r.returncode, r.stderr[-300:])
        import inspect
        _srv = inspect.getsource(serve)
        assert _srv.index("Cleaner(eng.np") < _srv.index("for line in sys.stdin"), "the filter (scipy) loads before stdin is read: loaded meanwhile, it hung the ear for good"
        assert _srv.index("Card.now.close()") > _srv.index("for line in sys.stdin"), "Core gone: the card's reader (1.3 GB) ends first, not once the ear has"
        # the card's reader comes and goes with the PC's memory
        _g, _said, _closed, _left = dict(globals()), [], [], [2000, 5000, 5000, 700, 2100, 5000]
        _fake = lambda: (None, f"short ({room()} MB)") if room() < FAST_ROOM_MB else (SimpleNamespace(lock=threading.Lock(), close=lambda: _closed.append(1)), None)
        globals().update(room=lambda: _left[0], load_fast=_fake)
        _eng, _had = SimpleNamespace(fast=None), []

        _waits = []

        def _next(_s):
            _waits.append(_s)
            _had.append(bool(_eng.fast))
            _left.pop(0)
            return not _left
        mind_card(_eng, _said.append, _next)
        _left[:], _back, _e2 = [5000, 5000, 5000], [], SimpleNamespace(fast=None)
        mind_card(_e2, _back.append, lambda _s: (_left.pop(0), len(_left) == 1 and setattr(_e2, "fast", None)) and not _left)  # (a reading that failed took it away)
        assert len(_back) == 2 and "reads what is said" in _back[1], ("its return is told", _back)
        globals().update(room=_g["room"], load_fast=_g["load_fast"])
        assert _had == [False, True, True, False, False, True] and _closed == [1] and len(_said) == 5 and _waits == [30, 5, 5, 120, 30, 5], (_had, _closed, _said, _waits)
        # one that is put away soon after it came waits longer each time; one that lasted starts over
        _left[:], _waits[:], _clock, _real = [5000, 700] * 6 + [5000], [], [0.0], time.monotonic
        time.monotonic = lambda: _clock[0]
        try:
            globals().update(room=lambda: _left[0], load_fast=_fake)

            def _tick(_s):
                _waits.append(_s)
                _clock[0] += 700 if len(_waits) == 9 else _s
                _left.pop(0)
                return not _left
            mind_card(SimpleNamespace(fast=None), _said.append, _tick)
        finally:
            time.monotonic = _real
            globals().update(room=_g["room"], load_fast=_g["load_fast"])
        assert _waits[1::2] == [120, 240, 480, 900, 120, 240], _waits
        _closed[:] = [1]
        import numpy as _np  # the second look at a phrase starts from the first's encoder answer; another sound never does
        _made, _a, _b = [], _np.zeros((2, 3), _np.float32), _np.ones((2, 3), _np.float32)
        _enc = once(lambda x: _made.append(1) or len(_made))
        assert [_enc(_a), _enc(_a.copy()), _enc(_b), _enc(_a)] == [1, 1, 2, 3] and "once(m.encode)" in inspect.getsource(load_model), _made
        assert room() is None or room() > 0
        for _line, _late, _says in ((b"", False, r"ended by itself after \d+\.\d s, exit code 7"), (b"", True, "no answer within 0.2 s"),  # why it went, for the log (2026-12-25: "ended" said
                                    (b'{"failed": "out of memory"}', False, "the card's reader: out of memory")):  # neither whether our limit did it nor what was wrong)
            _gone = threading.Event()
            _p = SimpleNamespace(kill=_gone.set, wait=lambda t: 7, stdout=SimpleNamespace(readline=lambda: (_late and _gone.wait(10), _line)[1]))
            _c = SimpleNamespace(p=_p, close=_p.kill)
            try:
                Card._answer(_c, 0.2)
                raise AssertionError("a card without an answer passed for one with")
            except RuntimeError as _e:
                assert re.search(_says, str(_e)), (_says, str(_e))  # (who ended it and with what; on a full PC the 0.0 s were 0.2)
        _seen, _was, _kmp = [], sys.modules.get("faster_whisper"), os.environ.pop("KMP_BLOCKTIME", None)
        sys.modules["faster_whisper"] = SimpleNamespace(WhisperModel=lambda *a, **k: _seen.append(os.environ.get("KMP_BLOCKTIME")) or SimpleNamespace(encode=len))
        try:
            load_model(("x",))
            os.environ["KMP_BLOCKTIME"] = "7"
            load_model(("x",))
        finally:
            os.environ.pop("KMP_BLOCKTIME", None)
            os.environ.update({"KMP_BLOCKTIME": _kmp} if _kmp is not None else {})
            sys.modules.pop("faster_whisper")
            sys.modules.update({"faster_whisper": _was} if _was else {})
        assert _seen == ["0", "7"], ("the speech model's threads rest while they wait (twice the processor time otherwise); a value set outside stands", _seen)
        Card.close(SimpleNamespace(p=SimpleNamespace(kill=lambda: _closed.append(2))))  # (kills, and waits for nothing)
        assert _closed == [1, 2], _closed
        print("hear self-check: OK")
    elif "--wav" in sys.argv:
        f = sys.argv[sys.argv.index("--wav") + 1]
        pat = sys.argv[sys.argv.index("--patience") + 1] if "--patience" in sys.argv else "normal"
        print("final:", run_wav(f, pat, sys.argv[sys.argv.index("--vocab") + 1] if "--vocab" in sys.argv else None,
                                sys.argv[sys.argv.index("--reader") + 1] if "--reader" in sys.argv else "whisper",
                                sys.argv[sys.argv.index("--wake") + 1] if "--wake" in sys.argv else None, fast="--fast" in sys.argv)[0])
    elif "--wake-check" in sys.argv:
        sys.exit(wake_check(sys.argv[sys.argv.index("--wake-check") + 1] if len(sys.argv) > sys.argv.index("--wake-check") + 1
                            and not sys.argv[sys.argv.index("--wake-check") + 1].startswith("-") else None,
                            reader=sys.argv[sys.argv.index("--reader") + 1] if "--reader" in sys.argv else "whisper"))
    elif "--card" in sys.argv:
        leave(serve_card())
    else:
        leave(serve())  # (without Python's own tidying: with the PC's memory full it read 900 MB back from the disk first, 2 minutes, 2026-12-24)
