"""Monday's one way to hear (docs/adr/0032): Windows' own audio API (WASAPI) for the microphone and for what the speakers play, shared by the
ear (core/hear.py) and MOM (core/minutes.py). Their privacy rules stay theirs; only the plumbing is one.

- Capture: one source ("mic" or "system") on its own thread, in Windows' mix format, turned into 16 kHz mono float chunks of CHUNK samples.
  "system" is WASAPI loopback: the sound on its way to the speakers, which is the only place the other people in an online meeting are.
- A device that goes (unplugged, the default changed, Windows' audio service restarted) is opened again by itself: the source says "lost",
  tries every RETRY_S, and says "on" again. Nothing here ends a meeting.
- Nothing is written anywhere here.

The Windows half is ctypes and the standard library, so Core's Python can list the devices; numpy and soxr are needed only to capture (the
voice environment, E:\\monday\\voice\\env). Not Windows: `available()` says so, and nothing opens.

    python -m core.audio --devices         the microphones and speakers Windows has, as JSON
    python -m core.audio --check           self-check (no device needed)
"""
import ctypes
import json
import os
import sys
import threading
import time
import uuid
from ctypes import POINTER, byref, c_int32, c_uint16, c_uint32, c_uint64, c_void_p

from . import PLACE

RATE, CHUNK = 16000, 512     # what everything downstream hears: 16 kHz mono, 32 ms chunks (Silero VAD's window)
BUFFER_S = 1.0               # asked of Windows: a busy Python thread loses nothing for this long
POLL_S = 0.008               # how often a source asks for more (a packet is 10 ms)
DEAD_S = 2.0                 # a microphone with no packets this long has failed (loopback is silent whenever nothing plays: never "dead")
ZERO_S = 4.0                 # only exact zeros this long from a microphone: muted, or a privacy switch blocks it
RETRY_S = 2.0                # a lost device is tried again this often
WATCH_S = 2.0                # how often the default device is compared with the one open
AUDCLNT_E_DEVICE_INVALIDATED, AUDCLNT_E_SERVICE_NOT_RUNNING = 0x88890004, 0x88890010
AUDCLNT_E_RESOURCES_INVALIDATED, E_ACCESSDENIED, E_NOTFOUND = 0x88890026, 0x80070005, 0x80070490
LOOPBACK, BUFFER_SILENT, DISCONTINUITY = 0x00020000, 0x2, 0x1
CATEGORIES = {"default": None, "speech": 9, "communications": 3}  # AUDIO_STREAM_CATEGORY: which of the driver's signal processing a stream asks for
RAW = 0x1                    # AUDCLNT_STREAMOPTIONS_RAW: none of it
_WORDS = {E_ACCESSDENIED: "Windows denies the microphone (Settings > Privacy & security > Microphone: let desktop apps use it)",
          E_NOTFOUND: "there is no such device", AUDCLNT_E_DEVICE_INVALIDATED: "the device went away",
          AUDCLNT_E_SERVICE_NOT_RUNNING: "Windows' audio service isn't running"}


def available():
    return sys.platform == "win32"


class AudioError(Exception):
    def __init__(self, what, hr=0):
        self.hr = hr & 0xFFFFFFFF
        super().__init__(f"{what}: {_WORDS.get(self.hr) or hex(self.hr)}")


class _GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]


def _guid(s):
    return _GUID.from_buffer_copy(uuid.UUID(s).bytes_le)


CLSID_ENUM, IID_ENUM = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E"), _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
IID_CLIENT, IID_CLIENT2 = _guid("1CB9AD4C-DBFA-4C32-B178-C2F568A703B2"), _guid("726778CD-F60A-4EDA-82DE-E47610CD78AA")
IID_CAPTURE = _guid("C8ADBD64-E71E-48A0-A4DE-185C395CD317")


class _PROPKEY(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", c_uint32)]


class _PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", c_uint16), ("r1", c_uint16), ("r2", c_uint16), ("r3", c_uint16), ("p", c_void_p), ("pad", c_uint64)]


class _WAVEFORMATEX(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("tag", c_uint16), ("channels", c_uint16), ("rate", c_uint32), ("bytes_s", c_uint32), ("align", c_uint16), ("bits", c_uint16), ("extra", c_uint16),
                ("valid_bits", c_uint16), ("mask", c_uint32), ("sub", ctypes.c_ubyte * 16)]


class _PROPS(ctypes.Structure):  # AudioClientProperties
    _fields_ = [("size", c_uint32), ("offload", c_int32), ("category", c_uint32), ("options", c_uint32)]


KEY_NAME = _PROPKEY(_guid("A45C254E-DF1C-4EFD-8020-67D146A850E0"), 14)  # PKEY_Device_FriendlyName
_FN = {}


def _com(ptr, index, *args, types=()):
    """Method `index` of a COM object's vtable; its HRESULT as a raw 32-bit number (0 is S_OK)."""
    fn = _FN.get((index, types))
    if fn is None:
        fn = _FN[(index, types)] = ctypes.WINFUNCTYPE(c_int32, c_void_p, *types)
    vtbl = ctypes.cast(ptr, POINTER(POINTER(c_void_p))).contents
    return fn(vtbl[index])(ptr, *args) & 0xFFFFFFFF


def _release(ptr):
    if ptr:
        _com(ptr, 2)


def _check(hr, what):
    if hr & 0x80000000:
        raise AudioError(what, hr)


def _enumerator():
    ole = ctypes.windll.ole32
    ole.CoInitializeEx(None, 0)  # (this thread's; already initialized is fine)
    e = c_void_p()
    hr = ole.CoCreateInstance(byref(CLSID_ENUM), None, 23, byref(IID_ENUM), byref(e))
    _check(hr, "Windows' audio devices can't be read")
    return e


def _dev_id(dev):
    s = ctypes.c_wchar_p()
    _check(_com(dev, 5, byref(s), types=(c_void_p,)), "A device has no id")
    out = s.value
    ctypes.windll.ole32.CoTaskMemFree(s)
    return out


def _dev_name(dev):
    store, v = c_void_p(), _PROPVARIANT()
    if _com(dev, 4, 0, byref(store), types=(c_uint32, c_void_p)) & 0x80000000:  # OpenPropertyStore(STGM_READ)
        return "?"
    try:
        if _com(store, 5, byref(KEY_NAME), byref(v), types=(c_void_p, c_void_p)) & 0x80000000 or v.vt != 31:  # GetValue, VT_LPWSTR
            return "?"
        out = ctypes.wstring_at(v.p)
        ctypes.windll.ole32.PropVariantClear(byref(v))
        return out
    finally:
        _release(store)


def told(what, off=False, seen=None, level=None, muted=False):
    """What the owner asked about their sound, in a sentence: `what` "mic" (which one, and whether it gives sound now: listened to for a second, in memory,
    never while Monday's microphone is switched off, `off`) or "system" (where the sound goes). muted: they asked whether it is muted, so yes and no change places."""
    seen = seen or devices()
    rows = seen.get(what) or []
    name = next((r["name"] for r in rows if r["default"]), rows[0]["name"] if rows else None)
    if not name:
        return f"Windows has no {'microphone' if what == 'mic' else 'speaker'} right now" + (f" ({seen['error']})." if seen.get("error") else ".")
    others = [r["name"] for r in rows if r["name"] != name]
    more = f" Also connected: {', '.join(others)}." if others else ""
    if what != "mic":
        return f"The sound goes to {name}.{more}"
    if off:
        return f"My microphone is switched off, so I'm not listening: Ctrl+M in my window turns it on. Windows uses {name}.{more}"
    if level is None:
        from .wake import mic_level as level
    got = level(1.0)
    if got.get("error"):
        return f"{'I can’t tell' if muted else 'No'}: {name} doesn't work now. {got['error']}{more}"
    if got["peak_dbfs"] <= -85:  # (muted in Windows it gives -90.3, one bit, not nothing: "Yes, it works" until 2026-12-26; hear.py's mark too)
        return f"{'It looks like it: ' if muted else ''}{name} opens, but no sound comes from it at all: it may be muted by a key, a switch or Windows.{more}"
    if muted:
        return f"No, {name} isn't muted: it gives sound now (at most {got['peak_dbfs']:.0f} dB in the last second).{more}"
    return f"Yes, {name} works: it gives sound now (at most {got['peak_dbfs']:.0f} dB in the last second).{more}"


def devices():
    """{"mic": [{"id", "name", "default"}], "system": […]}: what Windows has now (active ones), or {"error"}."""
    if not available():
        return {"mic": [], "system": [], "error": "not on this OS"}
    out = {}
    try:
        e = _enumerator()
    except AudioError as ex:
        return {"mic": [], "system": [], "error": str(ex)}
    try:
        for key, flow in (("mic", 1), ("system", 0)):
            rows, col, count = [], c_void_p(), c_uint32()
            default_id = None
            d = c_void_p()
            if not _com(e, 4, flow, 0, byref(d), types=(c_uint32, c_uint32, c_void_p)) & 0x80000000:
                default_id = _dev_id(d)
                _release(d)
            _check(_com(e, 3, flow, 1, byref(col), types=(c_uint32, c_uint32, c_void_p)), "Windows' audio devices can't be listed")  # EnumAudioEndpoints(ACTIVE)
            _com(col, 3, byref(count), types=(c_void_p,))
            for i in range(count.value):
                d = c_void_p()
                if _com(col, 4, i, byref(d), types=(c_uint32, c_void_p)) & 0x80000000:
                    continue
                did = _dev_id(d)
                rows.append({"id": did, "name": _dev_name(d), "default": did == default_id})
                _release(d)
            _release(col)
            out[key] = rows
    except AudioError as ex:
        return {**{"mic": [], "system": []}, **out, "error": str(ex)}
    finally:
        _release(e)
    return out


def to_mono(raw, channels, tag, bits, np):
    """One packet in Windows' mix format -> mono float32 in -1..1."""
    if tag == "float" and bits == 32:
        x = np.frombuffer(raw, np.float32)
    elif bits == 16:
        x = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
    elif bits == 32:
        x = (np.frombuffer(raw, np.int32) / 2147483648.0).astype(np.float32)
    elif bits == 24:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3)
        v = (b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16))
        x = (((v ^ 0x800000) - 0x800000) / 8388608.0).astype(np.float32)
    else:
        raise AudioError(f"A {bits}-bit {tag} mix format isn't read here")
    return x if channels == 1 else x.reshape(-1, channels).mean(axis=1, dtype=np.float32)


class Chunker:
    """Samples of any length in -> chunks of exactly `size`, none lost, none repeated."""

    def __init__(self, np, size=CHUNK):
        self.np, self.size, self.buf = np, size, np.zeros(0, np.float32)

    def feed(self, x):
        self.buf = self.np.concatenate([self.buf, x]) if len(self.buf) else x
        n = len(self.buf) // self.size
        out = [self.buf[i * self.size:(i + 1) * self.size].copy() for i in range(n)]
        self.buf = self.buf[n * self.size:]
        return out


class Capture:
    """One source on its own thread. feed(chunk, t): chunk is CHUNK float32 samples at 16 kHz mono, t the monotonic time it arrived; on this
    thread. say(state, words): "on" (with the device's name), "lost" (with why), "silent" (a microphone giving exact zeros), "off"."""

    def __init__(self, kind, feed, say=None, device=None, category=None, raw=False):
        assert kind in ("mic", "system"), kind
        self.kind, self.feed, self.say = kind, feed, say or (lambda st, words: None)
        self.device, self.category, self.raw = device, category, raw  # a device id from devices(), else Windows' default, followed when it changes
        self.stopping, self.thread, self.state, self.why, self.name = threading.Event(), None, "off", None, None
        self.first_error = threading.Event()   # the first open decided (self.why says how)

    def start(self):
        self.stopping.clear()
        self.thread = threading.Thread(target=self._run, name=f"audio-{self.kind}", daemon=True)
        self.thread.start()
        return self

    def stop(self, wait=2.0):
        self.stopping.set()
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(wait)

    def _tell(self, state, words=None):
        self.state, self.why = state, words
        self.say(state, words)

    def _run(self):
        import numpy as np
        import soxr
        ctypes.windll.ole32.CoInitializeEx(None, 0)
        said_lost = None
        while not self.stopping.is_set():
            try:
                self._session(np, soxr)
                said_lost = None
            except AudioError as e:
                why = str(e)
                if why != said_lost:  # said once per reason, tried again quietly
                    self._tell("lost", why)
                    said_lost = why
                self.first_error.set()
                self.stopping.wait(RETRY_S)
            except Exception as e:  # a source never takes the meeting down with it
                why = f"{type(e).__name__}: {e}"[:160]
                self._tell("lost", why)
                said_lost = why
                self.first_error.set()
                self.stopping.wait(RETRY_S)
        self._tell("off")

    def _open(self):
        """-> (client, capture service, format, the device's id)."""
        enum, dev, client, capture, fmt_p = _enumerator(), c_void_p(), c_void_p(), c_void_p(), c_void_p()
        flow = 1 if self.kind == "mic" else 0
        try:
            if self.device:
                _check(_com(enum, 5, ctypes.c_wchar_p(self.device), byref(dev), types=(ctypes.c_wchar_p, c_void_p)), "The chosen device isn't there")
            else:
                _check(_com(enum, 4, flow, 0, byref(dev), types=(c_uint32, c_uint32, c_void_p)), f"No default {'microphone' if self.kind == 'mic' else 'speakers'}")
            did, self.name = _dev_id(dev), _dev_name(dev)
            _check(_com(dev, 3, byref(IID_CLIENT), 23, None, byref(client), types=(c_void_p, c_uint32, c_void_p, c_void_p)), "The device didn't open")  # Activate
            if self.kind == "mic" and (self.category is not None or self.raw):
                c2 = c_void_p()
                if not _com(client, 0, byref(IID_CLIENT2), byref(c2), types=(c_void_p, c_void_p)) & 0x80000000:
                    p = _PROPS(ctypes.sizeof(_PROPS), 0, self.category or 0, RAW if self.raw else 0)
                    _com(c2, 16, byref(p), types=(c_void_p,))  # SetClientProperties: a driver without that processing ignores it
                    _release(c2)
            _check(_com(client, 8, byref(fmt_p), types=(c_void_p,)), "The device's format can't be read")  # GetMixFormat
            f = ctypes.cast(fmt_p, POINTER(_WAVEFORMATEX)).contents
            sub = bytes(f.sub)[:2] if f.tag == 0xFFFE else None
            fmt = {"rate": f.rate, "channels": f.channels, "bits": f.bits, "align": f.align,
                   "tag": "float" if f.tag == 3 or sub == b"\x03\x00" else "pcm"}
            flags = LOOPBACK if self.kind == "system" else 0
            _check(_com(client, 3, 0, flags, c_uint64(int(BUFFER_S * 1e7)), c_uint64(0), fmt_p, None,
                        types=(c_uint32, c_uint32, c_uint64, c_uint64, c_void_p, c_void_p)), "The device wouldn't start")  # Initialize(shared)
            _check(_com(client, 14, byref(IID_CAPTURE), byref(capture), types=(c_void_p, c_void_p)), "The device can't be read")  # GetService
            _check(_com(client, 10), "The device wouldn't start")  # Start
            return client, capture, fmt, did
        except AudioError:
            _release(capture)
            _release(client)
            raise
        finally:
            if fmt_p:
                ctypes.windll.ole32.CoTaskMemFree(fmt_p)
            _release(dev)
            _release(enum)

    def _default_id(self):
        enum, d = _enumerator(), c_void_p()
        try:
            _check(_com(enum, 4, 1 if self.kind == "mic" else 0, 0, byref(d), types=(c_uint32, c_uint32, c_void_p)), "No default device")
            return _dev_id(d)
        finally:
            _release(d)
            _release(enum)

    def _session(self, np, soxr):
        """The open device until it fails, the default changes, or the source stops."""
        client, capture, fmt, did = self._open()
        try:
            rs = None if fmt["rate"] == RATE else soxr.ResampleStream(fmt["rate"], RATE, 1, dtype="float32", quality="HQ")
            chunks = Chunker(np)
            self._tell("on", self.name)
            self.first_error.set()
            data, frames, flags, packet = c_void_p(), c_uint32(), c_uint32(), c_uint32()
            last = zero_since = watched = time.monotonic()
            silent = False
            while not self.stopping.is_set():
                _check(_com(capture, 5, byref(packet), types=(c_void_p,)), "The device stopped")  # GetNextPacketSize
                now = time.monotonic()
                if not packet.value:
                    if self.kind == "mic" and now - last > DEAD_S:
                        raise AudioError("The microphone stopped sending sound", AUDCLNT_E_DEVICE_INVALIDATED)
                    if not self.device and now - watched > WATCH_S:
                        watched = now
                        if self._default_id() != did:
                            return  # the default changed: the loop opens the new one
                    time.sleep(POLL_S)
                    continue
                _check(_com(capture, 3, byref(data), byref(frames), byref(flags), None, None,
                            types=(c_void_p, c_void_p, c_void_p, c_void_p, c_void_p)), "The device stopped")  # GetBuffer
                n = frames.value * fmt["align"]
                if flags.value & BUFFER_SILENT:
                    x = np.zeros(frames.value, np.float32)
                else:
                    x = to_mono(ctypes.string_at(data, n), fmt["channels"], fmt["tag"], fmt["bits"], np)
                _check(_com(capture, 4, frames, types=(c_uint32,)), "The device stopped")  # ReleaseBuffer
                last = now
                if self.kind == "mic":
                    if x.any():
                        zero_since = now
                        if silent:
                            silent = False
                            self._tell("on", self.name)
                    elif not silent and now - zero_since > ZERO_S:
                        silent = True
                        self._tell("silent", "The microphone gives only exact silence: it is muted, or a privacy switch blocks it.")
                if rs is not None:
                    x = rs.resample_chunk(x)
                for c in chunks.feed(x):
                    self.feed(c, now)
        finally:
            try:
                _com(client, 11)  # Stop
            except OSError:
                pass
            _release(capture)
            _release(client)


# -- cleaning: what the recognizers hear (measured on this laptop, docs/adr/0032) ------------------------------------------------------------
HP_HZ = 80.0                 # below this a voice has nothing: rumble, the desk, the mains (50 Hz and its first harmonic's skirt)
FRAME, HOP = 512, 256        # the noise suppressor's window at 16 kHz: 32 ms, half overlapped (16 ms of delay)
FLOOR_DB = -12.0             # the most any bin is turned down: deeper sounds "underwater" and costs Whisper words (see the ADR's table)
NS_SMOOTH, NS_DD = 0.85, 0.96   # how fast a bin's power estimate moves; decision-directed smoothing (higher: less musical noise, softer onsets)
MIN_WINDOW = 96              # frames (1.5 s) between the minimum tracker's resets: longer than a word, shorter than the room changing
SPEECH_RATIO = 4.0           # a bin this far over its tracked minimum is speech, and doesn't teach the noise estimate
TARGET_DB = -23.0            # the speech level a read turn is brought to (Whisper's features and Google's recognizer aren't level-invariant)
MAX_GAIN_DB = 40.0           # never more than this
PEAK_DB = -1.5               # ...and never past this
SPEAKER_MODEL = os.environ.get("MONDAY_SPEAKER_MODEL") or os.path.join(PLACE, "models", "speaker", "embedding.onnx")  # CAM++ (3D-Speaker), an ONNX speaker embedding
VOICE_MIN_S = 1.0            # a clip shorter than this carries too little voice to compare
WIN_S, HOP_S = 1.5, 0.5      # inside one turn, a voice read over this long every this often (3D-Speaker's own diarization reads 1.5 s windows)
CHANGE_SAME = 0.45           # two windows of one turn this alike or more are one person (measured 2026-11-29 on the bench meetings, tests/bench: windows inside one
#                              person's line 0.53-0.86, either side of a change of speaker -0.10-0.32; the owner's own MOM put people 0.40 alike)
PART_MIN_S = 1.0             # a part of a turn shorter than this isn't split off as another person's (a breath, a cough, a word in between)
CUT_SEEK_S = 0.5             # ...and a cut between two people moves to the quietest moment this close to where the windows put it (their step: HOP_S)


class Cleaner:
    """One source's clean-up, chunk by chunk, same length out as in: a high-pass (rumble, hum), then a gentle spectral noise suppressor
    (a minimum-tracked noise estimate per bin, Wiener gains with a floor of FLOOR_DB): fans, hiss and hum go down; a voice keeps its shape.
    Nothing here decides what is speech. ponytail: no echo canceller of our own: this laptop's driver cancels its speakers in its default
    and communications modes (measured, ADR-0032); one is the upgrade for a microphone whose driver doesn't."""

    def __init__(self, np, suppress=True):
        from scipy.signal import butter, sosfilt, sosfilt_zi
        self.np, self.suppress = np, suppress
        self.sos, self._sosfilt = butter(2, HP_HZ, "highpass", fs=RATE, output="sos"), sosfilt
        self.zi = sosfilt_zi(self.sos) * 0.0
        self.win = np.sqrt(np.hanning(FRAME + 1)[:-1]).astype(np.float32)
        bins = FRAME // 2 + 1
        self.past = np.zeros(FRAME - HOP, np.float32)     # the analysis window's history
        self.tail = np.zeros(FRAME - HOP, np.float32)     # the overlap-add's
        self.ready = np.zeros(0, np.float32)              # synthesized, not yet given out
        self.fresh = np.zeros(0, np.float32)              # high-passed, not yet framed
        self.power, self.low, self.low2 = np.zeros(bins), np.full(bins, np.inf), np.full(bins, np.inf)
        self.noise, self.prob, self.prev, self.post, self.frames = np.zeros(bins), np.zeros(bins), np.ones(bins), np.ones(bins), 0

    def __call__(self, x):
        np = self.np
        y, self.zi = self._sosfilt(self.sos, x, zi=self.zi)
        y = y.astype(np.float32)
        if not self.suppress:
            return y
        self.fresh = np.concatenate([self.fresh, y])
        out = []
        while len(self.fresh) >= HOP:
            hop, self.fresh = self.fresh[:HOP], self.fresh[HOP:]
            out.append(self._frame(hop))
        self.ready = np.concatenate([self.ready, *out]) if out else self.ready
        if len(self.ready) < len(x):  # (only the very first chunk: its 16 ms of delay is silence)
            self.ready = np.concatenate([np.zeros(len(x) - len(self.ready), np.float32), self.ready])
        got, self.ready = self.ready[:len(x)], self.ready[len(x):]
        return got

    def _frame(self, hop):
        np = self.np
        frame = np.concatenate([self.past, hop])
        self.past = frame[HOP:]
        spec = np.fft.rfft(frame * self.win)
        p = (spec.real ** 2 + spec.imag ** 2).astype(np.float64)
        self.frames += 1
        if self.frames == 1:
            self.power, self.noise = p.copy(), p.copy()
        self.power = NS_SMOOTH * self.power + (1 - NS_SMOOTH) * p
        self.low, self.low2 = np.minimum(self.low, self.power), np.minimum(self.low2, self.power)
        if self.frames % MIN_WINDOW == 0:
            self.low, self.low2 = self.low2, np.full_like(self.low2, np.inf)
        speech = self.power > SPEECH_RATIO * np.maximum(self.low, 1e-12)
        self.prob = 0.8 * self.prob + 0.2 * speech
        a = 0.85 + 0.15 * self.prob
        self.noise = a * self.noise + (1 - a) * p
        post = p / np.maximum(self.noise, 1e-12)
        prior = NS_DD * self.prev ** 2 * self.post + (1 - NS_DD) * np.maximum(post - 1.0, 0.0)
        gain = np.maximum(prior / (1.0 + prior), 10 ** (FLOOR_DB / 20))
        self.prev, self.post = gain, post
        t = np.fft.irfft(spec * gain, FRAME).astype(np.float32) * self.win
        t[:FRAME - HOP] += self.tail
        self.tail = t[HOP:].copy()
        return t[:HOP]

def leave(code=0):
    """End this process at once. os._exit still lets Windows call every library's closing routine, after it ended the process's other threads: onnxruntime then waited for one of them
    for good (2026-12-26: a restarted Monday's old ear stayed, one thread, no processor time, 284 MB)."""
    if sys.platform == "win32":
        ctypes.windll.kernel32.TerminateProcess(c_void_p(-1), code)  # (-1: this process)
    os._exit(code)


def step_back():
    """Below the owner's own apps from here on: an engine loads at normal priority (stt.START_FLAGS) and calls this before it says it is ready."""
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetPriorityClass(c_void_p(-1), 0x00004000)  # (-1: this process; BELOW_NORMAL_PRIORITY_CLASS)


def loud(audio, np):
    """A turn brought to the level the recognizers were made for: its speech (the loudest frames) at TARGET_DB, its peak under PEAK_DB, by one
    gain over the whole turn, so nothing pumps inside it. A turn with no sound stays as it is."""
    n = len(audio)
    if not n:
        return audio
    k = n // 512
    if k >= 4:
        fr = audio[:k * 512].reshape(k, 512)
        e = np.sqrt(np.mean(fr * fr, axis=1))
        rms = float(np.sqrt(np.mean(np.sort(e)[-max(k // 3, 2):] ** 2)))  # the top third of its frames: the voice, not the pauses
    else:
        rms = float(np.sqrt(np.mean(audio * audio)))
    peak = float(np.abs(audio).max())
    if rms < 1e-6 or peak < 1e-6:
        return audio
    g = min(10 ** (TARGET_DB / 20) / rms, 10 ** (MAX_GAIN_DB / 20), 10 ** (PEAK_DB / 20) / peak)
    return (audio * g).astype(np.float32)


def fbank(audio, np, norm=True):
    """Kaldi-style log mel energies (what the speaker model was trained on): 25 ms frames every 10 ms, Povey window, 80 bins, mean-normalized (`norm`: a window's own mean is
    taken out by its caller). numpy only, so the ear's memory isn't spent on torch."""
    fl, fs, nfft, nmel = 400, 160, 512, 80
    n = 1 + (len(audio) - fl) // fs
    if n < 1:
        return None
    idx = np.arange(fl)[None, :] + fs * np.arange(n)[:, None]
    fr = audio[idx].astype(np.float64)
    fr = fr - fr.mean(axis=1, keepdims=True)
    fr = np.concatenate([fr[:, :1] * (1 - 0.97), fr[:, 1:] - 0.97 * fr[:, :-1]], axis=1)
    win = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(fl) / (fl - 1))) ** 0.85
    p = np.abs(np.fft.rfft(fr * win, nfft)) ** 2
    mel = lambda f: 1127.0 * np.log(1.0 + f / 700.0)  # noqa: E731
    lo, hi = mel(20.0), mel(RATE / 2.0)
    pts = lo + (hi - lo) * np.arange(nmel + 2) / (nmel + 1)
    fm = mel(np.arange(nfft // 2) * RATE / nfft)
    bank = np.zeros((nmel, nfft // 2 + 1))
    for m in range(nmel):
        up = (fm - pts[m]) / (pts[m + 1] - pts[m])
        down = (pts[m + 2] - fm) / (pts[m + 2] - pts[m + 1])
        bank[m, :nfft // 2] = np.maximum(0.0, np.minimum(up, down))
    out = np.log(np.maximum(p @ bank.T, np.finfo(float).eps))
    return ((out - out.mean(axis=0, keepdims=True)) if norm else out).astype(np.float32)


class Voices:
    """A clip's voice as a unit vector, from the speaker model when it is on this PC (SPEAKER_MODEL); `of` gives None otherwise, and for a clip under VOICE_MIN_S. Runs on this PC;
    a vector is kept only where the owner's record says so (core/meeting.py)."""

    def __init__(self, np):
        self.np, self.sess = np, None
        if os.path.exists(SPEAKER_MODEL):
            import onnxruntime as ort
            o = ort.SessionOptions()
            o.intra_op_num_threads, o.inter_op_num_threads = 2, 1
            self.sess = ort.InferenceSession(SPEAKER_MODEL, sess_options=o, providers=["CPUExecutionProvider"])

    def of(self, audio):
        if self.sess is None or len(audio) < VOICE_MIN_S * RATE:
            return None
        f = fbank(audio, self.np)
        if f is None:
            return None
        v = self.sess.run(None, {"x": f[None, :, :]})[0].reshape(-1)
        n = float(self.np.linalg.norm(v)) or 1.0
        return [round(float(x) / n, 4) for x in v]

    def windows(self, audio, size=WIN_S, step=HOP_S):
        """The voice every `step` seconds, each over `size` seconds of the clip -> [(start s, end s, unit vector)], in one batch; [] without the model or under
        VOICE_MIN_S. What `changes` reads to find a second person inside one turn."""
        np = self.np
        if self.sess is None or len(audio) < VOICE_MIN_S * RATE:
            return []
        f = fbank(audio, np, norm=False)
        if f is None:
            return []
        w, h = min(int(size * 100), len(f)), int(step * 100)
        starts = list(range(0, len(f) - w + 1, h))
        if starts[-1] + w < len(f):
            starts.append(len(f) - w)  # (the last window ends with the clip: its end is read too)
        x = np.stack([f[s:s + w] - f[s:s + w].mean(axis=0, keepdims=True) for s in starts]).astype(np.float32)
        v = self.sess.run(None, {"x": x})[0].reshape(len(starts), -1)
        v = v / (np.linalg.norm(v, axis=1, keepdims=True) + 1e-9)
        return [(s / 100, (s + w) / 100, v[i]) for i, s in enumerate(starts)]


def quietest(audio, t, np, span=CUT_SEEK_S, frame=0.03):
    """The quietest moment within `span` seconds of `t` (seconds into `audio`), by 30 ms frames half overlapped: where a cut between two people takes no
    word with it (the voice windows only say where to within half a second; Google, given a part cut through a word, read "how many US" for "How many users?")."""
    n, h = int(frame * RATE), int(frame * RATE) // 2
    a, b = max(0, int((t - span) * RATE)), min(len(audio), int((t + span) * RATE))
    if b - a < 2 * n:
        return t
    x = audio[a:b].astype(np.float64)
    e = [float(np.mean(x[i:i + n] ** 2)) for i in range(0, len(x) - n + 1, h)]
    return round((a + int(np.argmin(e)) * h + n / 2) / RATE, 3)


def changes(wins, dur, np, same=CHANGE_SAME, least=PART_MIN_S):
    """Inside one turn (no pause between them), where another person's voice takes over -> [seconds into the turn], from its windows' voices ([(start, end, unit
    vector)]: Voices.windows). The windows are grouped while they stay alike to `same` (average linkage, cosine), each tenth of a second goes to the group most
    of the windows over it belong to, and a part shorter than `least` joins the part before it. [] when it is one voice."""
    if len(wins) < 3:
        return []
    from scipy.cluster.hierarchy import fcluster, linkage
    lab = fcluster(linkage(np.array([w[2] for w in wins]), "average", metric="cosine"), 1.0 - same, "distance")
    if len(set(lab.tolist())) < 2:
        return []
    n = max(1, int(round(dur * 10)))
    votes = np.zeros((n, int(lab.max()) + 1))
    for (a, b, _v), g in zip(wins, lab):
        votes[min(int(a * 10), n - 1):max(min(int(b * 10), n), min(int(a * 10), n - 1) + 1), g] += 1.0
    runs = []  # [start tenth, end tenth, group]
    for i, g in enumerate(votes.argmax(axis=1).tolist()):
        if runs and runs[-1][2] == g:
            runs[-1][1] = i + 1
        else:
            runs.append([i, i + 1, g])
    k = 0
    while k < len(runs):  # (a part too short to be a person's: the one before it takes it; the first goes to the one after)
        if runs[k][1] - runs[k][0] < least * 10 and len(runs) > 1:
            if k > 0:
                runs[k - 1][1] = runs[k][1]
            else:
                runs[1][0] = runs[0][0]
            runs.pop(k)
            k = max(0, k - 1)
            while k + 1 < len(runs) and runs[k][2] == runs[k + 1][2]:  # (two parts of one voice that the short one stood between: one again)
                runs[k][1] = runs[k + 1][1]
                runs.pop(k + 1)
            continue
        k += 1
    return [r[0] / 10 for r in runs[1:]]


def similar(a, b):
    """Cosine between two voices."""
    if not a or not b or len(a) != len(b):
        return -1.0
    n = sum(x * y for x, y in zip(a, b))
    d = (sum(x * x for x in a) * sum(y * y for y in b)) ** 0.5
    return n / d if d else -1.0


if __name__ == "__main__":
    if "--devices" in sys.argv:
        print(json.dumps(devices(), ensure_ascii=False, indent=1))
    elif "--check" in sys.argv:
        try:
            import numpy as np
            import scipy  # noqa: F401
        except ImportError:  # (an installed Monday's own Python: capture runs in the voice environment)
            print("audio self-check: OK (no numpy here: the device list only)", isinstance(devices().get("mic"), list))
            sys.exit(0)
        ck = Chunker(np, 4)
        got = ck.feed(np.arange(3, dtype=np.float32)) + ck.feed(np.arange(3, 10, dtype=np.float32))
        assert [len(c) for c in got] == [4, 4] and np.concatenate(got).tolist() == list(range(8)) and ck.buf.tolist() == [8, 9], "none lost, none repeated"
        st = to_mono(np.array([0.5, -0.5, 0.25, 0.75], np.float32).tobytes(), 2, "float", 32, np)
        assert st.tolist() == [0.0, 0.5], "stereo floats, averaged"
        assert to_mono(np.array([16384, -16384], np.int16).tobytes(), 1, "pcm", 16, np).tolist() == [0.5, -0.5]
        assert abs(to_mono(np.array([1 << 30], np.int32).tobytes(), 1, "pcm", 32, np)[0] - 0.5) < 1e-6
        assert to_mono(bytes([0, 0, 0x40, 0, 0, 0xC0]), 1, "pcm", 24, np).tolist() == [0.5, -0.5], "24-bit, its sign kept"
        assert ctypes.sizeof(_WAVEFORMATEX) == 40 and ctypes.sizeof(_PROPS) == 16, "as Windows lays them out"
        rng = np.random.default_rng(7)
        t = np.arange(RATE * 6) / RATE
        room = (0.002 * rng.standard_normal(len(t)) + 0.01 * np.sin(2 * np.pi * 50 * t)).astype(np.float32)
        tone = (0.1 * np.sin(2 * np.pi * 700 * t) * ((t > 3.0) & (t < 5.0))).astype(np.float32)
        cl = Cleaner(np)
        out = np.concatenate([cl((room + tone)[i:i + CHUNK]) for i in range(0, len(t) - CHUNK, CHUNK)])
        assert len(out) % CHUNK == 0, "as long as what went in"
        rms = lambda a: float(np.sqrt(np.mean(a * a)))  # noqa: E731
        hummy = rms(room[RATE * 2:RATE * 3]) / max(rms(out[RATE * 2:RATE * 3]), 1e-9)
        kept = rms(out[int(RATE * 3.5):int(RATE * 4.5)]) / rms(tone[int(RATE * 3.5):int(RATE * 4.5)])
        assert hummy > 4 and 0.6 < kept < 1.2, ("the hum and hiss go down, a voice's band stays", hummy, kept)
        assert np.isfinite(out).all()
        z = loud((0.003 * np.sin(2 * np.pi * 300 * t)).astype(np.float32), np)
        assert abs(20 * np.log10(rms(z)) - TARGET_DB) < 1.0, "a quiet turn comes up to the target"
        assert float(np.abs(loud((0.9 * np.sign(np.sin(2 * np.pi * 300 * t))).astype(np.float32), np)).max()) <= 10 ** (PEAK_DB / 20) + 1e-3, "never past the peak"
        assert loud(np.zeros(1024, np.float32), np).max() == 0, "silence stays silence"
        f = fbank((0.1 * np.sin(2 * np.pi * 440 * t[:RATE])).astype(np.float32), np)
        assert f.shape == (98, 80) and abs(float(f.mean())) < 1e-3 and np.isfinite(f).all(), f.shape
        assert fbank(np.zeros(100, np.float32), np) is None and similar([1.0, 0.0], [1.0, 0.0]) == 1.0 and similar([1.0, 0.0], [0.0, 1.0]) == 0.0 and similar([], [1.0]) == -1.0
        # a second person inside one turn (docs/adr/0044): made-up voices, each window as alike to its own person as two real windows of one person are (~0.65)
        unit = lambda x: x / np.linalg.norm(x)  # noqa: E731
        vA, vB, vC = (unit(rng.standard_normal(512)) for _ in range(3))

        def wins(segs, dur):
            starts = list(np.arange(0, dur - WIN_S + 1e-9, HOP_S))
            starts += [dur - WIN_S] if starts[-1] + WIN_S < dur else []
            return [(s, s + WIN_S, unit(unit(sum(max(0.0, min(s + WIN_S, e) - max(s, a)) * v for a, e, v in segs)) + 0.73 * rng.standard_normal(512) / np.sqrt(512)))
                    for s in starts]
        assert changes(wins([(0, 3, vA), (3, 6, vB)], 6), 6, np) == [3.0], "two people: one cut where the second begins"
        assert changes(wins([(0, 15, vA)], 15), 15, np) == [], "one person, fifteen seconds: no cut"
        assert changes(wins([(0, 2.5, vA), (2.5, 5, vB), (5, 8, vC)], 8), 8, np) == [2.5, 5.0], "three people"
        assert changes(wins([(0, 2.5, vA), (2.5, 5, vB), (5, 7.5, vA)], 7.5), 7.5, np) == [2.5, 5.0], "an answer and back"
        assert changes(wins([(0, 5, vA), (5, 5.6, vB)], 5.6), 5.6, np) == [], "a part under PART_MIN_S isn't a person"
        assert changes([], 4.0, np) == [] and changes(wins([(0, 2, vA)], 2), 2, np) == [], "too little to tell"
        talk = (0.1 * np.sin(2 * np.pi * 220 * t[:RATE * 4])).astype(np.float32)
        talk[int(2.00 * RATE):int(2.12 * RATE)] = 0.0  # a breath between two people
        assert 2.0 <= quietest(talk, 2.4, np) <= 2.12 and quietest(talk[:100], 0.003, np) == 0.003, "a cut moves to the breath near it, never through a word"
        if available():
            d = devices()
            assert isinstance(d.get("mic"), list) and isinstance(d.get("system"), list), d
        two_ = {"mic": [{"id": "1", "name": "Array", "default": True}, {"id": "2", "name": "Buds", "default": False}], "system": [{"id": "3", "name": "Speakers", "default": True}]}
        opened_ = []
        lev_ = lambda v: lambda s: opened_.append(s) or v  # noqa: E731
        assert told("mic", seen=two_, level=lev_({"peak_dbfs": -38.4}), muted=True).startswith("No, Array isn't muted") and told("mic", seen=two_, level=lev_({"peak_dbfs": -90.3}), muted=True).startswith("It looks like it: Array")
        assert told("mic", seen=two_, level=lev_({"peak_dbfs": -38.4})) == "Yes, Array works: it gives sound now (at most -38 dB in the last second). Also connected: Buds."
        assert "no sound comes from it" in told("mic", seen=two_, level=lev_({"peak_dbfs": -120.0})) and told("mic", seen=two_, level=lev_({"error": "In use."})).startswith("No: Array")
        assert "no sound comes from it" in told("mic", seen=two_, level=lev_({"peak_dbfs": -90.3})), "one bit is what a microphone muted in Windows gives: never a yes"
        assert told("mic", seen=two_, level=lev_({"error": "In use."}), muted=True).startswith("I can’t tell: Array"), "nothing was measured: no “not muted”"
        opened_.clear()
        assert "switched off" in told("mic", True, two_, lev_({"peak_dbfs": -10})) and not opened_, "off is off: never opened to answer"
        assert told("system", seen=two_) == "The sound goes to Speakers." and told("mic", seen={"mic": []}) == "Windows has no microphone right now."
        print("audio self-check: OK")
