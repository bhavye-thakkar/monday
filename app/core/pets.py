"""Monday's pixel pets (2026-11-02, the owner's "Mini & Pets" recording): the registry of pet files and what each one's frames and
states are. No Qt here: core/qtkit.py's PetArt draws them (crisp, whole pixels), core/qtwindow.py's Mini & Pets page lists them, and
core/notch.py takes them into PETS so one `pet.kind` in data/desktop.json chooses the notch's, the window's and the desktop's pet alike.

A pet is one JSON file (static/pets/<id>.json: Monday's own; data/pets/<id>.json: the owner's, added with Create pet and never in the
repository). Its artwork is text: a palette of single characters and frames as rows of them ("." is see-through); a frame is either
whole rows or a patch over another frame (rows placed at [x, y], a space keeping the pixel under it; "shift" moves the whole frame),
so a blink or a smile is a few rows, not a copy. A state (idle, working, waiting, happy, sad, sleepy, dizzy, hover, click, …) is a
list of [frame, milliseconds]; the states a pet lacks fall back along FALLBACK to one it has (every pet has idle). Every value is
checked (`read`); a bad file is refused with its reason and never breaks the window (`problems`).

    python -m core.pets --check          self-check: Monday's own pets, the format's rules, a refused file
    python -m core.pets --show <id>      a pet's base frame as text
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILT_IN = ROOT / "static" / "pets"      # Monday's own (the installer carries static/)
MINE = ROOT / "data" / "pets"            # the owner's own, kept with their data, never in the repository (AGENTS.md 11)
MANIFEST = "manifest.json"               # {"pets": [ids in the gallery's order]}: what the built-in folder lists first
SIZE_MAX = 64                            # a frame's widest / tallest, in pixels (a pet is a small thing)
FRAMES_MAX, STATE_MAX = 64, 32           # frames in a file, frames in a state
MS_MIN, MS_MAX = 40, 600000              # a frame's time on show
# the states a pet may draw; what it hasn't is drawn as the next one down (idle always exists)
FALLBACK = {"hover": "idle", "click": "happy", "working": "idle", "waiting": "idle", "happy": "idle", "sad": "flat", "flat": "idle",
            "sleepy": "idle", "dizzy": "click", "eating": "happy", "hearing": "waiting", "speaking": "happy", "listening": "idle",
            "offline": "sad", "notify": "waiting", "thinking": "working", "surprised": "waiting", "shy": "happy",
            "proud": "happy", "curious": "thinking", "focused": "working", "grooving": "happy", "annoyed": "flat", "yawn": "sleepy"}
STATES = ("idle",) + tuple(FALLBACK)
_ID = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
_HEX = re.compile(r"^#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?$")
_cache: dict | None = None
_problems: list[str] = []


class PetError(ValueError):
    """A pet file that can't be used, and why."""


class Pet:
    """One pet as its file says it: `frames` are resolved (every patch applied), `states` are tuples of (frame, ms)."""
    __slots__ = ("id", "name", "words", "body", "accent", "w", "h", "palette", "frames", "states", "path", "mine")

    def __init__(self, id, name, words, body, accent, w, h, palette, frames, states, path, mine):
        self.id, self.name, self.words, self.body, self.accent = id, name, words, body, accent
        self.w, self.h, self.palette, self.frames, self.states, self.path, self.mine = w, h, palette, frames, states, path, mine

    def state(self, mood):
        """The state this pet draws for a mood: the mood itself, else the first down FALLBACK it has."""
        s = mood
        for _ in range(len(FALLBACK) + 1):
            if s in self.states:
                return s
            s = FALLBACK.get(s, "idle")
        return "idle"

    def frame_at(self, state, now_s):
        """The frame on show `now_s` seconds in (any clock): the state's frames in turn, each for its time, round again. Every view
        asking with the same clock shows the same frame."""
        seq = self.states.get(self.state(state)) or self.states["idle"]
        total = sum(ms for _f, ms in seq)
        t = (now_s * 1000.0) % total
        for f, ms in seq:
            t -= ms
            if t < 0:
                return f
        return seq[-1][0]

    def cycle_ms(self, state):
        return sum(ms for _f, ms in (self.states.get(self.state(state)) or self.states["idle"]))

    def rgba(self, frame):
        """The frame's pixels: rows of (r, g, b, a) or None."""
        return [[self.palette.get(ch) for ch in row] for row in self.frames[frame]]


def _colour(v):
    if not isinstance(v, str) or not _HEX.match(v):
        raise PetError(f"a colour must be #RRGGBB or #RRGGBBAA, not {v!r}")
    h = v[1:]
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return r, g, b, int(h[6:8], 16) if len(h) == 8 else 255


def _rows(rows, w, h, what):
    if not isinstance(rows, list) or not rows or not all(isinstance(r, str) and r for r in rows):
        raise PetError(f"{what}: rows must be a list of strings")
    if len(rows) > SIZE_MAX or any(len(r) > SIZE_MAX for r in rows):
        raise PetError(f"{what}: at most {SIZE_MAX} x {SIZE_MAX} pixels")
    if w is not None and (len(rows) != h or any(len(r) != w for r in rows)):
        raise PetError(f"{what}: every frame is {w} x {h} like the first")
    if any(len(r) != len(rows[0]) for r in rows):
        raise PetError(f"{what}: every row the same width")
    return rows


def _resolve(name, raw, frames, palette, w, h, seen):
    """One frame's rows, its patches applied (a patch on a patch is fine; a loop isn't)."""
    if name in frames:
        return frames[name]
    if name in seen:
        raise PetError(f"frame {name!r} is made from itself")
    spec = raw.get(name)
    if spec is None:
        raise PetError(f"no frame named {name!r}")
    if isinstance(spec, list):
        rows = _rows(spec, w, h, f"frame {name!r}")
        for r in rows:
            for ch in r:
                if ch != "." and ch not in palette:
                    raise PetError(f"frame {name!r}: {ch!r} isn't in the palette")
    elif isinstance(spec, dict) and isinstance(spec.get("on"), str):
        base = _resolve(spec["on"], raw, frames, palette, w, h, seen | {name})
        grid = [list(r) for r in base]
        if "rows" in spec:
            at = spec.get("at")
            if not (isinstance(at, list) and len(at) == 2 and all(isinstance(v, int) and v >= 0 for v in at)):
                raise PetError(f"frame {name!r}: a patch needs \"at\": [x, y]")
            patch = _rows(spec["rows"], None, None, f"frame {name!r}")
            x0, y0 = at
            if y0 + len(patch) > h or x0 + len(patch[0]) > w:
                raise PetError(f"frame {name!r}: its patch reaches past the {w} x {h} frame")
            for dy, r in enumerate(patch):
                for dx, ch in enumerate(r):
                    if ch == " ":
                        continue
                    if ch != "." and ch not in palette:
                        raise PetError(f"frame {name!r}: {ch!r} isn't in the palette")
                    grid[y0 + dy][x0 + dx] = ch
        shift = spec.get("shift")
        if shift is not None:
            if not (isinstance(shift, list) and len(shift) == 2 and all(isinstance(v, int) for v in shift)):
                raise PetError(f"frame {name!r}: \"shift\" is [dx, dy]")
            sx, sy = shift
            moved = [["."] * w for _ in range(h)]
            for y in range(h):
                for x in range(w):
                    if 0 <= y - sy < h and 0 <= x - sx < w:
                        moved[y][x] = grid[y - sy][x - sx]
            grid = moved
        rows = ["".join(r) for r in grid]
    else:
        raise PetError(f"frame {name!r}: rows, or a patch {{\"on\": frame, \"at\": [x, y], \"rows\": [...]}}")
    frames[name] = tuple(rows)
    return frames[name]


def read(path, mine=False) -> Pet:
    """A pet file, every value checked. -> Pet; raises PetError with the reason."""
    path = Path(path)
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise PetError(f"{path.name}: not a JSON file ({e})") from None
    if not isinstance(d, dict):
        raise PetError(f"{path.name}: not an object")
    pid = d.get("id")
    if not isinstance(pid, str) or not _ID.match(pid):
        raise PetError(f"{path.name}: \"id\" is a short lowercase word (a-z, 0-9, _)")
    if pid != path.stem:
        raise PetError(f"{path.name}: its id {pid!r} isn't its file's name")
    name = re.sub(r"\s+", " ", str(d.get("name") or "")).strip()[:24]
    if not name:
        raise PetError(f"{pid}: a name")
    words = re.sub(r"\s+", " ", str(d.get("words") or "")).strip()[:120]
    body, accent = d.get("body"), d.get("accent")
    for k, v in (("body", body), ("accent", accent)):
        if not isinstance(v, str) or not _HEX.match(v) or len(v) != 7:
            raise PetError(f"{pid}: \"{k}\" is #RRGGBB (its colours in the notch and the rail)")
    pal_in = d.get("palette")
    if not isinstance(pal_in, dict) or not pal_in:
        raise PetError(f"{pid}: a palette of single characters to colours")
    palette = {}
    for ch, v in pal_in.items():
        if not isinstance(ch, str) or len(ch) != 1 or ch in ". ":
            raise PetError(f"{pid}: palette keys are one character, not \".\" or a space ({ch!r})")
        palette[ch] = _colour(v)
    raw = d.get("frames")
    if not isinstance(raw, dict) or not raw or len(raw) > FRAMES_MAX:
        raise PetError(f"{pid}: 1 to {FRAMES_MAX} frames")
    if not all(isinstance(k, str) and _ID.match(k) for k in raw):
        raise PetError(f"{pid}: frame names are short lowercase words")
    whole = [k for k, v in raw.items() if isinstance(v, list)]
    if not whole:
        raise PetError(f"{pid}: at least one frame drawn whole (rows), for the others to patch")
    first = _rows(raw[whole[0]], None, None, f"{pid}: frame {whole[0]!r}")
    w, h = len(first[0]), len(first)
    frames: dict[str, tuple] = {}
    for k in raw:
        _resolve(k, raw, frames, palette, w, h, set())
    st_in = d.get("states")
    if not isinstance(st_in, dict) or "idle" not in st_in:
        raise PetError(f"{pid}: states, with at least \"idle\"")
    states = {}
    for s, seq in st_in.items():
        if s not in STATES:
            raise PetError(f"{pid}: {s!r} isn't a state ({', '.join(STATES)})")
        if not isinstance(seq, list) or not seq or len(seq) > STATE_MAX:
            raise PetError(f"{pid}: state {s!r} is a list of [frame, ms]")
        out = []
        for item in seq:
            if not (isinstance(item, list) and len(item) == 2 and isinstance(item[0], str) and isinstance(item[1], int)
                    and not isinstance(item[1], bool)):
                raise PetError(f"{pid}: state {s!r}: each entry is [frame, ms]")
            if item[0] not in frames:
                raise PetError(f"{pid}: state {s!r} uses a frame there isn't: {item[0]!r}")
            if not MS_MIN <= item[1] <= MS_MAX:
                raise PetError(f"{pid}: state {s!r}: {MS_MIN} to {MS_MAX} ms a frame")
            out.append((item[0], item[1]))
        states[s] = tuple(out)
    return Pet(pid, name, words, body.upper(), accent.upper(), w, h, palette, frames, states, path, mine)


def load(force=False) -> dict[str, Pet]:
    """Every pet by id: Monday's own first (the manifest's order, then the rest by name), then the owner's (data/pets). A file that
    can't be read is left out, its reason in problems(). Read once; force reads again (Create pet, the page's refresh)."""
    global _cache, _problems
    if _cache is not None and not force:
        return _cache
    pets, problems = {}, []

    def take(folder, mine):
        if not folder.is_dir():
            return
        try:
            order = json.loads((folder / MANIFEST).read_text(encoding="utf-8")).get("pets") or []
        except (OSError, ValueError, AttributeError):
            order = []
        files = sorted(p for p in folder.glob("*.json") if p.name != MANIFEST)
        files.sort(key=lambda p: (order.index(p.stem) if p.stem in order else len(order), p.stem))
        for f in files:
            try:
                pet = read(f, mine)
            except PetError as e:
                problems.append(str(e))
                continue
            if pet.id in pets:
                problems.append(f"{f.name}: a pet named {pet.id!r} is there already (Monday's own)")
                continue
            pets[pet.id] = pet
    take(BUILT_IN, False)
    take(MINE, True)
    _cache, _problems = pets, problems
    return pets


def problems() -> list[str]:
    """Why a pet file was left out of load() (the Mini & Pets page says so)."""
    if _cache is None:
        load()
    return list(_problems)


def kinds() -> dict[str, tuple]:
    """The pixel pets as core/notch.py PETS entries: id -> (what the owner reads, its name, body, accent)."""
    return {p.id: (p.name, p.name, p.body, p.accent) for p in load().values()}


def install(path) -> Pet:
    """The owner's pet file into data/pets (Create pet): read and checked first, kept under its id's name. -> the Pet, in load() now."""
    pet = read(path, True)
    if pet.id in load() and not load()[pet.id].mine:
        raise PetError(f"{pet.id!r} is one of Monday's own pets: give yours another id")
    MINE.mkdir(parents=True, exist_ok=True)
    dest = MINE / f"{pet.id}.json"
    if Path(path).resolve() != dest.resolve():
        shutil.copyfile(path, dest)
    load(True)
    return load()[pet.id]


def remove(pet_id) -> bool:
    """One of the owner's own pets removed (its file deleted); Monday's own stay. -> whether one went."""
    pet = load().get(pet_id)
    if pet is None or not pet.mine:
        return False
    try:
        pet.path.unlink()
    except OSError:
        return False
    load(True)
    return True


def text(pet, frame="base") -> str:
    return "\n".join(pet.frames[frame if frame in pet.frames else next(iter(pet.frames))])


if __name__ == "__main__":
    if "--show" in sys.argv:
        pid = sys.argv[sys.argv.index("--show") + 1]
        pet = load().get(pid)
        print(text(pet) if pet else f"no pet {pid!r}: {', '.join(load())}")
        sys.exit(0 if pet else 1)
    if "--check" in sys.argv:
        import tempfile
        pets = load(True)
        assert pets, "Monday's own pets are in static/pets"
        assert not [p for p in problems() if not p.startswith("mine")], problems()
        for p in pets.values():
            assert p.w <= SIZE_MAX and p.h <= SIZE_MAX and "idle" in p.states and p.body.startswith("#"), p.id
            for s in STATES:
                st = p.state(s)
                assert st in p.states, (p.id, s, st)
                f = p.frame_at(s, 0.0)
                assert f in p.frames and len(p.frames[f]) == p.h and all(len(r) == p.w for r in p.frames[f]), (p.id, s)
                assert all(c is None or len(c) == 4 for row in p.rgba(f) for c in row)
            cyc = p.cycle_ms("idle") / 1000.0
            assert p.frame_at("idle", 0.0) == p.frame_at("idle", cyc) and p.frame_at("idle", 0.0) == p.frame_at("idle", 2 * cyc), \
                "a state's frames come round again after their total time, from any clock"
            seq = p.states["idle"]
            assert p.frame_at("idle", (seq[0][1] + 1) / 1000.0) == seq[1][0] if len(seq) > 1 else True, "the second frame after the first's ms"
        assert "beep" in pets and pets["beep"].frames["blink"] != pets["beep"].frames["base"], "a patch changes its frame"
        assert pets["beep"].state("notify") in pets["beep"].states and pets["beep"].state("nonsense") == "idle", "unknown moods rest"
        assert set(kinds()) == set(pets) and kinds()["beep"][2] == pets["beep"].body
        tmp = Path(tempfile.mkdtemp(prefix="monday-pets-"))
        good = json.loads((BUILT_IN / "beep.json").read_text(encoding="utf-8"))
        for change, why in ((lambda d: d.update(id="Beep!"), "id"), (lambda d: d["frames"].update(base=["kk", "k"]), "same width"),
                            (lambda d: d["states"].update(idle=[["nope", 100]]), "frame there isn't"),
                            (lambda d: d["states"].update(idle=[["base", 1]]), "ms a frame"),
                            (lambda d: d["frames"].update(blink={"on": "blink"}), "made from itself"),
                            (lambda d: d["frames"].update(blink={"on": "base", "at": [20, 30], "rows": ["kkkkkkkkkk"]}), "past the"),
                            (lambda d: d["palette"].update({"..": "#000000"}), "one character"),
                            (lambda d: d["states"].update(dance=[["base", 100]]), "isn't a state")):
            d = json.loads(json.dumps(good))
            change(d)
            f = tmp / "beep.json"
            f.write_text(json.dumps(d), encoding="utf-8")
            try:
                read(f)
                raise AssertionError(f"a bad file was taken: {why}")
            except PetError as e:
                assert why in str(e), (why, str(e))
        d = json.loads(json.dumps(good))
        d["id"] = "mine_test"
        (tmp / "mine_test.json").write_text(json.dumps(d), encoding="utf-8")
        p = read(tmp / "mine_test.json", True)
        assert p.mine and p.frames == pets["beep"].frames, "the owner's copy of a pet reads the same"
        assert remove("beep") is False, "Monday's own pets can't be removed"
        shutil.rmtree(tmp, ignore_errors=True)
        print(f"ok: {len(pets)} pets ({', '.join(pets)}); every state of each resolves; bad files refused with their reason")
