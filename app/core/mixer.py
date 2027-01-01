"""Windows' volume mixer as Monday uses it (2026-12-02): one walk over the programs that play sound, and three uses.

- Level: how loud it is now, for the closed notch's nine bars and Home's banner. Windows' own meter (one number): no microphone is opened, no
  sound is read, kept or sent. "mic" is the default microphone's meter while the ear has it open; "voice" is this process's own sound.
- app_volume: one program's own level, as the owner moves it in the player.
- Hush: other programs muted while the owner speaks to Monday (a setting that starts off). What was muted is on disk before the first mute, and
  only that is given back, looked for again until it is there, so neither a crash nor a program closed meanwhile is left silent for good.

core/audio.py's ctypes helpers are imported, never changed: the ear and MOM use them. Interface numbers checked against MinGW's audiopolicy.h,
audioclient.h and endpointvolume.h. Every call here belongs off the window's thread (COM, and a device can take its time). Not Windows: nothing.

    python -m core.mixer --check     self-check with stand-ins (touches no program's sound)
    python -m core.mixer --peek      read only: who plays, and 1.5 s of each meter
"""
import ctypes
import json
import math
import os
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from ctypes import byref, c_float, c_int32, c_uint32, c_void_p, c_wchar_p
from pathlib import Path

from .audio import AudioError, _check, _com, _enumerator, _guid, _release, available, devices

BARS, READ_S, REOPEN_S = 9, 0.066, 5.0  # readings kept; how often one is taken; the device is opened again this often (the default can change)
KEEP_S = 30 * 24 * 3600                 # a muted program that never came back is forgotten after this long
DUCK = 1 / 3                            # while the owner speaks, another program plays at this share of its own level (Blu's duck, 2026-12-12)
RETRY_S = 30.0                          # something is still muted (its program closed meanwhile, the device went): looked for again this often
NEVER = {"monday.exe", "narrator.exe", "nvda.exe", "jfw.exe"}  # never muted: Monday's own processes and the screen readers
HUSHED = Path(__file__).resolve().parent.parent / "data" / "hushed.json"
IID_MANAGER2, IID_CONTROL2 = _guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), _guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D")
IID_VOLUME, IID_METER = _guid("87CE5498-68D6-44E5-9215-6DA47EF883D8"), _guid("C02216F6-8C67-4B5B-9D00-D008E73E0064")
IID_ENDPOINT = _guid("5CDF2C82-841E-4546-9722-0CF74078229A")  # IAudioEndpointVolume (endpointvolume.h): the speakers' own volume and mute


# IPolicyConfig, what Windows' own sound page switches with; Microsoft doesn't document it. ponytail: a Windows without it gives an error that is told, never a wrong device.
CLSID_POLICY, IID_POLICY = _guid("870AF99C-171D-4F9E-AF0D-E63DF40C2BC9"), _guid("F8679F50-850A-41CF-9C72-430F290290C8")
# (by the name Windows shows: "Headphones (…)", "Speakers (…)"; a name of the owner's own is found by its own words)
OUTPUTS = {"headphones": r"head-?\s?(?:phone|set)|ear-?\s?(?:phone|bud)|\bbuds?\b|airpods?|hands-?\s?free", "speakers": r"speaker", "screen": r"hdmi|display|\btv\b|television|monitor"}


def outputs():
    """What Windows can play through now: [{"id", "name", "default"}]."""
    return devices()["system"]


def use_output(dev_id):
    """Every app's sound comes out of this one from now on, as chosen in Windows' sound page: only on the owner's own word (2027-01-01)."""
    ole, p = ctypes.windll.ole32, c_void_p()
    ole.CoInitializeEx(None, 0)  # (this thread's; already initialized is fine)
    _check(ole.CoCreateInstance(byref(CLSID_POLICY), None, 23, byref(IID_POLICY), byref(p)), "Windows' sound output can't be changed from here")
    try:
        for role in (0, 1, 2):  # SetDefaultEndpoint: for programs, for music, for calls
            _check(_com(p, 13, dev_id, role, types=(c_wchar_p, c_uint32)), "The sound output didn't change")
    finally:
        _release(p)


def _device(flow, role):
    enum, dev = _enumerator(), c_void_p()
    try:
        _check(_com(enum, 4, flow, role, byref(dev), types=(c_uint32, c_uint32, c_void_p)), "No default device")
        return dev
    finally:
        _release(enum)


def _activate(dev, iid):
    out = c_void_p()
    _check(_com(dev, 3, byref(iid), 23, None, byref(out), types=(c_void_p, c_uint32, c_void_p, c_void_p)), "The device didn't open")
    return out


def _master_read(flow=0):  # 0: the speakers, 1: the microphone
    dev = _device(flow, 0)
    try:
        ep = _activate(dev, IID_ENDPOINT)
        try:
            v, m = c_float(), c_int32()
            _check(_com(ep, 9, byref(v), types=(c_void_p,)), "The volume can't be read")  # GetMasterVolumeLevelScalar
            _check(_com(ep, 15, byref(m), types=(c_void_p,)), "Mute can't be read")      # GetMute
            return round(v.value * 100), bool(m.value)
        finally:
            _release(ep)
    finally:
        _release(dev)


def _master_write(level, mute, flow=0):
    dev = _device(flow, 0)
    try:
        ep = _activate(dev, IID_ENDPOINT)
        try:
            if level is not None:  # SetMasterVolumeLevelScalar
                _check(_com(ep, 7, c_float(level / 100), None, types=(c_float, c_void_p)), "The volume didn't change")
            if mute is not None:  # SetMute
                _check(_com(ep, 14, int(bool(mute)), None, types=(c_int32, c_void_p)), "Mute didn't change")
        finally:
            _release(ep)
    finally:
        _release(dev)


def master(level=None, mute=None, read=None, write=None):
    """The speakers' own volume, as Windows' sound flyout shows it (2026-12-12, Phase 5; Blu's hands.js): a level 0-100 set exactly
    and/or mute on or off, then read back -> (level, muted). AudioError when Windows has no speaker. read / write: stand-ins (the check)."""
    if read is None and not available():
        raise AudioError("Windows' sound isn't here")
    if level is not None or mute is not None:
        (write or _master_write)(None if level is None else max(0, min(100, round(level))), mute)
    return (read or _master_read)()


def mic_muted():
    """Is the default microphone muted in Windows (its key on the keyboard, another app)? It opens all the same and gives silence. Read only: the mute is
    the owner's. None: no microphone, or Windows doesn't say."""
    try:
        return _master_read(1)[1] if available() else None
    except (AudioError, OSError):
        return None


def mic_mute(on, read=None, write=None):
    """The default microphone muted, or on again, for every app: only on the owner's own word (2026-12-27: Monday told them it was muted, and couldn't turn it on when asked). -> is it muted now, read back."""
    (write or _master_write)(None, on, 1)
    return (read or _master_read)(1)[1]


def _peak(meter):
    v = c_float()
    _check(_com(meter, 3, byref(v), types=(c_void_p,)), "The meter can't be read")
    return v.value


class _Session:
    """One program's line in Windows' mixer, alive only inside _sessions()."""

    def __init__(self, ctl):
        self.ctl, pid = ctl, c_uint32()
        _com(ctl, 14, byref(pid), types=(c_void_p,))  # GetProcessId: its "several processes" answer is a success too
        self.pid, self.system = pid.value, _com(ctl, 15) == 0

    @property
    def exe(self):
        import psutil
        try:
            return psutil.Process(self.pid).name().lower() if self.pid else ""
        except psutil.Error:
            return ""

    @property
    def id(self):
        s = c_wchar_p()
        _check(_com(self.ctl, 12, byref(s), types=(c_void_p,)), "A program's sound has no name")
        out = s.value
        ctypes.windll.ole32.CoTaskMemFree(s)
        return out

    def _with(self, iid, use):
        p = c_void_p()
        _check(_com(self.ctl, 0, byref(iid), byref(p), types=(c_void_p, c_void_p)), "A program's sound can't be read")
        try:
            return use(p)
        finally:
            _release(p)

    @property
    def active(self):  # IAudioSessionControl::GetState: 0 inactive, 1 active, 2 expired
        v = c_int32()
        return not _com(self.ctl, 3, byref(v), types=(c_void_p,)) & 0x80000000 and v.value == 1

    def volume(self, level=None):
        def use(p):
            v = c_float()
            if level is not None:
                _check(_com(p, 3, level, None, types=(c_float, c_void_p)), "The volume didn't change")
            _check(_com(p, 4, byref(v), types=(c_void_p,)), "The volume can't be read")
            return v.value
        return self._with(IID_VOLUME, use)

    def muted(self, to=None):
        def use(p):
            v = c_int32()
            if to is not None:
                _check(_com(p, 5, int(to), None, types=(c_int32, c_void_p)), "The sound didn't change")
            _check(_com(p, 6, byref(v), types=(c_void_p,)), "The sound can't be read")
            return bool(v.value)
        return self._with(IID_VOLUME, use)

    def peak(self):
        return self._with(IID_METER, _peak)


def _sessions(flow=0, role=1):
    """Each program with sound on the default speakers; one is let go when the next is asked for.
    ponytail: the default output only, and by program: all tabs of one browser share one line, as in Windows' own mixer."""
    dev = man = lines = None
    try:
        dev = _device(flow, role)
        man, lines, n = _activate(dev, IID_MANAGER2), c_void_p(), c_int32()
        _check(_com(man, 5, byref(lines), types=(c_void_p,)), "The mixer can't be read")
        _check(_com(lines, 3, byref(n), types=(c_void_p,)), "The mixer can't be read")
        for i in range(n.value):
            one, two = c_void_p(), c_void_p()
            try:
                if _com(lines, 4, i, byref(one), types=(c_int32, c_void_p)) & 0x80000000 or \
                        _com(one, 0, byref(IID_CONTROL2), byref(two), types=(c_void_p, c_void_p)) & 0x80000000:
                    continue  # it went between the count and now
                yield _Session(two)
            finally:
                _release(two)
                _release(one)
    finally:
        for p in (lines, man, dev):
            _release(p)


def app_volume(exes, level=None, sessions=_sessions):
    """The own level (0..1) of the programs named in exes ("spotify.exe", lower case), set first when level is given; None when none has sound."""
    if not available() and sessions is _sessions:
        return None
    if level is not None:
        level = min(1.0, max(0.0, float(level)))
    got = [s.volume(level) for s in sessions() if s.exe and s.exe in exes]
    return max(got) if got else None


def programs(sessions=_sessions):
    """The programs Windows' mixer lists now ("spotify.exe", lower case)."""
    return {s.exe for s in sessions() if s.exe} if available() or sessions is not _sessions else set()


def recording(sessions=_sessions):
    """The programs that have the default microphone open now ("zoom.exe" -> its process id). Read only: no microphone is opened, nothing is heard."""
    return {s.exe or "Windows": s.pid for role in (0, 2) for s in sessions(1, role) if s.active}


def app_muted(exes, to, sessions=_sessions):
    """The programs named in exes muted or heard again, read back; None when none has sound."""
    got = [bool(s.muted(to)) for s in sessions() if s.exe and s.exe in exes] if available() or sessions is not _sessions else []
    return all(got) if got else None


def level_of(peak):
    """A meter's peak (0..1) as a bar's height (0..1): -50 dB and under is 0."""
    return min(1.0, max(0.0, (20 * math.log10(max(peak, 1e-5)) + 50) / 50))


def _reader(what):
    """-> a function giving the meter's peak now, and one that lets it go."""
    if what == "mic":
        dev = _device(1, 0)  # the same device and role the ear opens
        try:
            meter = _activate(dev, IID_METER)
        finally:
            _release(dev)
        return lambda: _peak(meter), lambda: _release(meter)
    return lambda: max((s.peak() for s in _sessions() if s.pid == os.getpid()), default=0.0), lambda: None


class Level:
    """The last BARS readings of "mic" or "voice" while one is wanted; its thread sleeps otherwise."""

    def __init__(self, reader=_reader, every=READ_S):
        self._reader, self._every, self._want, self._bars = reader, every, None, deque(maxlen=BARS)
        self._go, self._lock, self._thread = threading.Event(), threading.Lock(), None

    def want(self, what):
        """"mic", "voice" or None. Cheap to call on every refresh."""
        if what == self._want or not available() and self._reader is _reader:
            return
        with self._lock:
            self._want = what
            self._bars.clear()
        if what and not self._thread:
            self._thread = threading.Thread(target=self._run, name="level", daemon=True)
            self._thread.start()
        (self._go.set if what else self._go.clear)()

    def bars(self):
        """BARS heights, oldest first, or None when there is nothing real to show."""
        with self._lock:
            got = list(self._bars)
        return [0.0] * (BARS - len(got)) + got if got else None

    def last(self):
        b = self.bars()
        return b[-1] if b else 0.0

    def _run(self):
        while True:
            self._go.wait()
            what = self._want
            if not what:
                continue
            try:
                read, close = self._reader(what)
                try:
                    end = time.monotonic() + REOPEN_S
                    while self._want == what and time.monotonic() < end:
                        v = level_of(read())
                        with self._lock:
                            if self._want == what:
                                self._bars.append(v)
                        time.sleep(self._every)
                finally:
                    close()
            except (AudioError, OSError):  # no microphone, or it went: nothing is shown until it is wanted anew
                with self._lock:
                    self._bars.clear()
                while self._want == what:
                    time.sleep(self._every)


class Hush:
    """Other programs muted while the owner speaks. One worker thread keeps the order, and the window never waits."""

    def __init__(self, path=HUSHED, sessions=_sessions):
        self.path, self.sessions, self._one = Path(path), sessions, ThreadPoolExecutor(1, "hush")
        self._on, self._late, self._told = False, None, ""  # the owner speaks now; the next look (_later); the trouble said last

    def hush(self):
        return self._one.submit(self._safe, self._hush)

    def restore(self, wait=0):
        """Give back what Monday muted: at every start whatever the setting says, and at quit with a wait."""
        job = self._one.submit(self._safe, self._restore)
        if wait:
            try:
                job.result(wait)
            except TimeoutError:
                pass  # the list is on disk: the next start gives it back
        return job

    def _safe(self, do):
        if not available() and self.sessions is _sessions:
            return
        try:
            do()
        except (AudioError, OSError) as e:
            if repr(e) != self._told:  # (said once, not at every look again)
                print("mixer:", repr(e)[:160], flush=True)
            self._told = repr(e)
            self._later()
        else:
            self._told = ""

    def _later(self):
        """Looked for again in RETRY_S, until all of it is given back: Windows keeps a closed program's mute for the next time it opens."""
        def again():
            self._late = None
            if not self._on:  # (the end of the sentence being said gives it back too)
                self.restore()
        if self._late is None:
            self._late = threading.Timer(RETRY_S, again)
            self._late.daemon = True
            self._late.start()

    def _read(self):
        """{its id: [when, its own level]} (a list from before 12-12: {its id: when}, a mute)."""
        try:
            d = json.loads(self.path.read_text("utf-8"))
        except (FileNotFoundError, ValueError):  # (one that can't be read now is no empty one: _safe tries again)
            return {}
        ok = lambda t: isinstance(t, (int, float)) or (isinstance(t, list) and len(t) == 2 and all(isinstance(x, (int, float)) for x in t))  # noqa: E731
        return {k: t for k, t in d.items() if ok(t)} if isinstance(d, dict) else {}

    def _write(self, d):
        if not d:
            self.path.unlink(missing_ok=True)
            return
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d), "utf-8")
        os.replace(tmp, self.path)

    def _hush(self):
        self._on, kept, now = True, self._read(), time.time()
        for s in self.sessions():
            try:
                exe = s.exe
                if s.system or not exe or s.pid == os.getpid() or exe in NEVER or s.muted() or s.id in kept:  # (a nameless one could be a
                    #                                                                    screen reader; one in the list is lowered already)
                    continue
                level = s.volume()
                kept[s.id] = [now, level]
                self._write(kept)  # before it is lowered: a crash right after it is mended at the next start
                s.volume(level * DUCK)  # (lowered, not muted: Blu's duck, 2026-12-12)
            except AudioError:  # (it closes just now: the others are quiet all the same)
                continue

    def _restore(self):
        self._on = False
        kept, back = self._read(), set()
        if not kept:
            return
        for s in self.sessions():
            try:
                if (k := s.id) in kept:
                    t = kept[k]
                    s.volume(t[1]) if isinstance(t, list) else s.muted(False)  # (its own level back; an old list's mute undone)
                    back.add(k)
            except AudioError:  # (it closes just now: the others have theirs back all the same, and it is looked for again)
                continue
        left = {k: t for k, t in kept.items() if k not in back and time.time() - (t[0] if isinstance(t, list) else t) < KEEP_S}
        self._write(left)
        if left:
            self._later()


def _selfcheck():
    import tempfile
    real = _master_read
    if available():
        try:  # the microphone's own mute, never the speakers'; no microphone is no mute
            for gives, want in ((lambda flow=0: (80, flow == 1), True), (lambda flow=0: (80, flow == 0), False), (lambda flow=0: _check(-1, "No default device"), None)):
                globals()["_master_read"] = gives
                assert mic_muted() is want, (mic_muted(), want)
        finally:
            globals()["_master_read"] = real
        assert mic_muted() in (True, False, None), "this PC's own is read without an error"

    class Fake:
        def __init__(self, exe, pid=7, system=False, muted=False, vol=.5):
            self.exe, self.pid, self.system, self._m, self._v, self.id, self.log = exe, pid, system, muted, vol, f"id-{exe}-{pid}", []

        def muted(self, to=None):
            if to is not None:
                self._m = to
                self.log.append((to, path.exists() and self.id in json.loads(path.read_text("utf-8"))))
            return self._m

        def volume(self, level=None):
            if level is not None:
                self._v = level
            return self._v

    assert [round(level_of(x), 3) for x in (1, 0, .1, 5)] == [1.0, 0.0, 0.6, 1.0]
    a, b = Fake("spotify.exe", vol=.3), Fake("brave.exe", 8, vol=.9)
    assert programs(lambda: [a, b, Fake("")]) == {a.exe, b.exe} and app_muted({"no-such.exe"}, True, lambda: [a, b]) is None
    assert app_volume({"no-such.exe"}, sessions=lambda: [a, b]) is None and app_volume({""}, sessions=lambda: [Fake("")]) is None
    assert app_volume({"spotify.exe"}, sessions=lambda: [a, b]) == .3 and app_volume({"spotify.exe"}, 7, lambda: [a, b]) == 1.0 and b._v == .9

    # the level: real readings only, nine at most, gone when what is wanted changes, None when nothing can be read
    def until(ok, s=3.0):
        end = time.monotonic() + s
        while not ok() and time.monotonic() < end:
            time.sleep(.005)
        return ok()
    reads, closed = [], []

    def reader(what):
        if what == "voice":
            raise AudioError("none", 0x80070490)
        return lambda: reads.append(1) or 1.0, lambda: closed.append(what)
    lv = Level(reader, .002)
    assert lv.bars() is None and lv.last() == 0.0 and lv._thread is None, "no thread before it is wanted"
    lv.want("mic")
    assert until(lambda: lv.bars() == [1.0] * BARS) and until(lambda: len(reads) > 20) and len(lv.bars()) == BARS and lv.last() == 1.0
    lv.want("voice")
    assert until(lambda: closed == ["mic"]) and lv.bars() is None, "a reader that raises: nothing shown, the old one let go"
    lv.want("mic")
    assert until(lambda: lv.bars() is not None), "it reads again once wanted anew"
    lv.want(None)
    assert until(lambda: len(closed) == 2)
    n = len(reads)
    time.sleep(.05)
    assert lv.bars() is None and len(reads) == n, "not wanted: not read"

    with tempfile.TemporaryDirectory() as d:  # (2026-12-12, Phase 5) lowered to a third, not muted; given back to the level each had
        path = Path(d) / "hushed.json"
        kept = lambda: json.loads(path.read_text("utf-8")) if path.exists() else {}  # noqa: E731
        skip = [Fake("monday.exe", os.getpid()), Fake("monday.exe", 5), Fake("x.exe", 6, system=True), Fake("vlc.exe", 9, muted=True), Fake("nvda.exe", 10),
                Fake("", 11)]
        play, gone = Fake("spotify.exe", 12, vol=.6), Fake("brave.exe", 13, vol=.9)
        for f in (play, gone, *skip):  # (each change of level logged with whether its old level was on disk first)
            f.volume = lambda level=None, f=f: (f.log.append((round(level, 3), f.id in kept())) if level is not None else None,
                                                 setattr(f, "_v", level) if level is not None else None, f._v)[2]
        here = [*skip, play, gone]
        h = Hush(path, lambda: list(here))
        h.hush().result(5)
        assert abs(play._v - .2) < 1e-6 and abs(gone._v - .3) < 1e-6 and not play._m and not gone._m and not any(x.log for x in skip), \
            "only other programs that have sound, each lowered to a third of its own level, never muted"
        assert play.log == [(.2, True)] and kept()[play.id][1] == .6, "its level on disk before it is lowered"
        h.hush().result(5)
        assert len(play.log) == 1, "a second hush changes nothing that is lowered"
        here.remove(gone)
        h.restore(5)
        assert play._v == .6 and skip[3]._m and list(kept()) == [gone.id], "gives back only Monday's, at their own levels; a closed one is kept"
        here.append(gone)
        Hush(path, lambda: list(here)).restore(5)  # the next start
        assert gone._v == .9 and not path.exists()
        old = Fake("old.exe", 15, muted=True)  # (a list from before 12-12 held mutes: those are unmuted)
        here.append(old)
        path.write_text(json.dumps({old.id: time.time(), "gone": [time.time() - KEEP_S - 1, .5], "bad": "x"}), "utf-8")
        h.restore(5)
        assert not old._m and not path.exists(), "an old mute given back; a month-old one forgotten"
        here.remove(old)
        shut, real = Fake("shut.exe", 14, vol=.3), globals()["RETRY_S"]  # (its line fails as it is given back: it was closing)
        shut.volume = lambda level=None, one=shut: (_ for _ in ()).throw(AudioError("closed", 0x88890004)) if level == .3 else \
            (setattr(one, "_v", level) if level is not None else None, one._v)[1]
        here.insert(0, shut)
        h = Hush(path, lambda: list(here))
        h.hush().result(5)
        globals()["RETRY_S"] = .02
        h.restore(5)
        assert play._v == .6 and gone._v == .9 and abs(shut._v - .1) < 1e-6 and path.exists(), "one that fails keeps nobody else's back"
        shut.volume = lambda level=None, one=shut: (setattr(one, "_v", level) if level is not None else None, one._v)[1]
        assert until(lambda: shut._v == .3) and until(lambda: not path.exists()), "looked for again until it is given back, with no new sentence"
        here.remove(shut)
        globals()["RETRY_S"] = real
        path.write_text("{broken", "utf-8")
        h.hush().result(5)
        assert abs(play._v - .2) < 1e-6, "a broken list never stops it"
        h.restore(5)
        assert play._v == .6 and not path.exists()
    assert master(read=lambda: (40, False), write=lambda level, mute: None) == (40, False)
    seen = []
    assert master(70, read=lambda: (70, False), write=lambda level, mute: seen.append((level, mute))) == (70, False) and seen == [(70, None)]
    assert master(150, mute=False, read=lambda: (100, False), write=lambda level, mute: seen.append((level, mute))) and seen[-1] == (100, False), \
        "a level past 100 is 100"
    if available():  # the real walk, read only: no program is touched
        try:
            assert app_volume({"no-such.exe"}) is None
        except AudioError as e:
            print("mixer: no speakers to read here:", e)
    print("mixer self-check: OK")


if __name__ == "__main__":
    if "--check" in sys.argv:
        _selfcheck()
    elif "--peek" in sys.argv:
        for one in _sessions():
            print(f"{one.exe or one.pid or 'Windows'}  volume {one.volume():.2f}  {'muted' if one.muted() else ''}  peak {one.peak():.3f}")
        level = Level()
        for source in ("mic", "voice"):
            level.want(source)
            time.sleep(1.5)
            print(source, level.bars())
