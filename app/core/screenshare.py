"""The owner's screen, watched while they share it (2026-10-30, the owner's master loop brief: "When I say 'I'm sharing my screen. Look.'
Monday should continuously understand the screen during the active sharing session, including changes, scrolling, drawing and new
content"; before it a look was one screenshot: executor._explain_screen).

A session is the owner's: started by their words ("I'm sharing my screen", "watch my screen", "I'm sharing this window"), ended by
theirs ("stop sharing"), by the notch's Stop, or by itself after SHARE_MAX_S, after IDLE_S without a question, or when the screen can't
be captured CAPTURE_FAILS times running (a locked PC shows only the lock screen, which is never watched; a shared window closed). A
shared window minimized only pauses it: nothing is captured until it is back (live 2026-10-30: minimizing it ended the session). While it
is on:
- `Share._loop` captures the screen (all of it, one display, or one window) every EVERY_S, in memory only;
- each capture becomes a small grey grid (`cells`); while it moves (`changed` against the capture before) nothing is read; once it has
  stayed still SETTLE_S and differs from the last understood frame, that is a moment: Windows' own OCR reads it on this PC and `moment`
  keeps the lines that came and went (`text_changes`), the areas that changed (`boxes`), those with no words in them (a drawing, a picture,
  a chart: `unworded`) and a scroll (`scrolled`); at most LOG_MAX moments;
- nothing leaves the PC until the owner asks: then `look_now` captures once more, and the newest frame with what changed since the last
  answer goes to the model that can see (Monday.share_answer: a key or card number on the screen keeps the picture here, as for a look).
Nothing of the screen is written to disk or kept after the session. Event (live only): SCREEN_SHARE {on, target, since, moments, why}.
Self-check: python -m core.screenshare (made-up frames: a scroll, a drawing, new words, a cursor's blink, a resize, a lock, a window
minimized then closed, the stop)
"""
import asyncio
import base64
import io
import time

EVERY_S = 1.0          # between two captures
GRID = (64, 36)        # a capture as this many grey cells (30 x 30 px each on a 1920 x 1080 screen)
CELL_DIFF = 10         # grey levels (0-255) a cell must move to count as changed
CHANGED_MIN = 3        # cells: fewer is a cursor's blink, a clock's minute, a spinner (never a moment)
SETTLE_S = 1.2         # a change is read once the screen has stayed still this long (the owner stopped scrolling, typing or drawing)
SHARE_MAX_S = 2 * 3600  # the longest one session watches
IDLE_S = 30 * 60       # ...and without a question this long, it ends
CAPTURE_FAILS = 5      # captures failing in a row (the PC locked, a window gone): the session ends and says why
LOG_MAX = 40           # moments kept
SCROLL_ROWS = 12       # grid rows tried as a scroll's distance
SCROLL_FIT = 0.5       # a shift explains a change when it leaves at most this share of the difference
SAID_LINES = 10        # lines that came or went, said per moment
PICTURE_MAX = 1568     # px across: the picture a model is shown (Jev's and the vision models' limit)


class ShareError(Exception):
    pass


def cells(img, grid=GRID):
    """A frame as a small grey grid: rows of mean grey levels (0-255), one per cell."""
    from PIL import Image
    g = img.convert("L").resize(grid, Image.BOX)  # (BOX: each cell's mean)
    data, w = list(g.tobytes()), grid[0]  # ("L": one byte a cell)
    return [data[i:i + w] for i in range(0, len(data), w)]


def changed(a, b, diff=CELL_DIFF):
    """The cells (row, col) whose grey level moved more than `diff` between two grids of one size."""
    return [(r, c) for r, (ra, rb) in enumerate(zip(a, b)) for c, (x, y) in enumerate(zip(ra, rb)) if abs(x - y) > diff]


def scrolled(a, b, where=None, rows=SCROLL_ROWS):
    """Did what is in `where` (rows r0..r1, cols c0..c1 of the grids; all by default) move up or down between grid a and grid b, as a page
    does when it scrolls? -> grid rows moved: positive when the content went up (scrolled down), 0 when no shift explains the change."""
    r0, r1, c0, c1 = where or (0, len(a) - 1, 0, len(a[0]) - 1)
    rows = max(rows, (r1 - r0 + 1) * 2 // 3)  # (a big scroll moves most of what shows: live 2026-10-30, 29 rows of a 36-row window)

    def err(k):  # b against a shifted by k rows, over the rows both have inside `where`
        pairs = [(a[r + k][c0:c1 + 1], b[r][c0:c1 + 1]) for r in range(r0, r1 + 1) if r0 <= r + k <= r1]
        n = sum(len(x) for x, _ in pairs)
        return sum(abs(p - q) for x, y in pairs for p, q in zip(x, y)) / n if n >= 3 * (c1 - c0 + 1) else float("inf")
    base = err(0)
    if not base or base == float("inf"):
        return 0
    best = min((k for k in range(-rows, rows + 1) if k), key=err)
    return best if err(best) <= SCROLL_FIT * base else 0


def boxes(cells_, size, grid=GRID):
    """Changed cells joined into areas (cells that touch, eight ways round), in the frame's pixels: [(x, y, w, h, cells)], biggest first."""
    left, out = set(cells_), []
    cw, ch = size[0] / grid[0], size[1] / grid[1]
    while left:
        stack, comp = [left.pop()], []
        while stack:
            r, c = stack.pop()
            comp.append((r, c))
            for n in ((r + dr, c + dc) for dr in (-1, 0, 1) for dc in (-1, 0, 1)):
                if n in left:
                    left.remove(n)
                    stack.append(n)
        rs, cs = [r for r, _ in comp], [c for _, c in comp]
        out.append((round(min(cs) * cw), round(min(rs) * ch), round((max(cs) - min(cs) + 1) * cw), round((max(rs) - min(rs) + 1) * ch), len(comp)))
    return sorted(out, key=lambda b: -b[2] * b[3])


def _key(text):
    return " ".join(str(text or "").lower().split())


def text_changes(before, after):
    """The lines Windows read that came and went between two looks (case and spaces aside; a line shown twice counts twice), in the order
    they are on the screen. -> (came, went): lists of line dicts."""
    def minus(xs, ys):
        left = {}
        for y in ys:
            left[_key(y["text"])] = left.get(_key(y["text"]), 0) + 1
        out = []
        for x in xs:
            k = _key(x["text"])
            if left.get(k):
                left[k] -= 1
            else:
                out.append(x)
        return out
    return minus(after, before), minus(before, after)


WORDY = 0.3  # of a read line's box inside a changed area: the area is words (moved, new) and no drawing


def unworded(areas, lines):
    """The changed areas that hold no line of words: a drawing, a mark, a picture, a chart (what OCR can't read is still a change). An area
    is words when a WORDY share of a read line lies in it (live 2026-10-30: by the line's middle alone, text that moved read as drawings)."""
    def wordy(a, ln):
        w = min(a[0] + a[2], ln["x"] + ln["w"]) - max(a[0], ln["x"])
        h = min(a[1] + a[3], ln["y"] + ln["h"]) - max(a[1], ln["y"])
        return w > 0 and h > 0 and w * h >= WORDY * max(ln["w"] * ln["h"], 1)
    return [a for a in areas if not any(wordy(a, ln) for ln in lines)]


def moment(prev_grid, grid, prev_lines, lines, size, n, at=None, grid_size=GRID):
    """What changed between the last understood look and this one: {"n", "at", "scrolled", "areas", "unworded", "came", "went"}."""
    diff = changed(prev_grid, grid)
    areas = boxes(diff, size, grid_size)
    rows = [r for r, _ in diff]
    cols = [c for _, c in diff]
    shift = scrolled(prev_grid, grid, (min(rows), max(rows), min(cols), max(cols))) if diff else 0
    if shift:  # a scroll moves what was there: only what the shift doesn't explain can be a mark (what scrolled into view is the page's)
        rest = [(r, c) for r, c in diff if 0 <= r + shift < len(prev_grid) and abs(grid[r][c] - prev_grid[r + shift][c]) > CELL_DIFF]
        marks = unworded(boxes(rest, size, grid_size), lines)
    else:
        marks = unworded(areas, lines)
    came, went = text_changes(prev_lines, lines)
    return {"n": n, "at": at or time.time(), "scrolled": shift, "areas": [a[:4] for a in areas[:8]],
            "unworded": [a[:4] for a in marks[:6]], "came": [x["text"] for x in came], "went": [x["text"] for x in went]}


def where_words(box, size):
    """Where on the screen an area is, as a person says it: "top left", "the middle", "bottom right"."""
    x, y, w, h = box
    cx, cy = (x + w / 2) / max(size[0], 1), (y + h / 2) / max(size[1], 1)
    row = "top" if cy < 1 / 3 else "bottom" if cy > 2 / 3 else "middle"
    col = "left" if cx < 1 / 3 else "right" if cx > 2 / 3 else ""
    return "the middle" if row == "middle" and not col else f"{row} {col}".strip() if row != "middle" else f"middle {col}"


def moment_words(m, size):
    """One moment in a line: when, a scroll, words that came and went, marks with no words."""
    bits = []
    if m.get("resized"):
        bits.append(f"the screen's size changed to {m['resized'][0]} x {m['resized'][1]}")
    if m["scrolled"]:
        bits.append(f"scrolled {'down' if m['scrolled'] > 0 else 'up'}")
    if m["came"]:
        bits.append("new on screen: " + "; ".join(f"“{t[:80]}”" for t in m["came"][:SAID_LINES]) + (" …" if len(m["came"]) > SAID_LINES else ""))
    if m["went"] and not m["scrolled"]:
        bits.append("gone: " + "; ".join(f"“{t[:80]}”" for t in m["went"][:SAID_LINES]) + (" …" if len(m["went"]) > SAID_LINES else ""))
    if m["unworded"]:
        bits.append(f"{len(m['unworded'])} change{'s' * (len(m['unworded']) != 1)} with no words in {'it' if len(m['unworded']) == 1 else 'them'} "
                    f"(a drawing, a mark or a picture) at the " + ", ".join(where_words(b, size) for b in m["unworded"][:4]))
    return f"{time.strftime('%H:%M:%S', time.localtime(m['at']))}: " + ("; ".join(bits) or "something small changed")


def displays():
    """The PC's displays, left to right: [(x, y, w, h)]; [] when Windows can't say (another OS: the whole screen only)."""
    try:
        import win32api
        return sorted(((r[0], r[1], r[2] - r[0], r[3] - r[1]) for _h, _dc, r in win32api.EnumDisplayMonitors()), key=lambda d: (d[0], d[1]))
    except Exception:
        return []


def window_minimized(hwnd):
    """Whether a window is there but minimized: nothing of it on the screen until it is back."""
    try:
        import win32gui
        return bool(win32gui.IsWindow(hwnd) and win32gui.IsIconic(hwnd))
    except Exception:
        return False


def window_rect(hwnd):
    """A window's place on the screen (x, y, w, h), None when it is gone or minimized."""
    try:
        import win32gui
        if not win32gui.IsWindow(hwnd) or win32gui.IsIconic(hwnd):
            return None
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        return (left, top, right - left, bottom - top) if right > left and bottom > top else None
    except Exception:
        return None


def target_words(t):
    return {"window": f"the window “{(t or {}).get('title') or 'in front'}”", "display": f"display {(t or {}).get('n')}"}.get((t or {}).get("kind"), "your screen")


class Share:
    """One sharing session at a time. emit(kind, data, persist=False) publishes SCREEN_SHARE; grab(bbox) / ocr(img) / locked() are the
    PC's (core/computer.py), stand-ins in the self-check."""

    def __init__(self, emit=None, grab=None, ocr=None, locked=None, now=time.time, sleep=asyncio.sleep, every_s=EVERY_S):
        from . import computer
        self.emit = emit or (lambda *a, **k: None)
        self.grab, self.ocr, self.locked = grab or computer.grab, ocr or computer.ocr, locked or computer.locked
        self.now, self.sleep, self.every_s = now, sleep, every_s
        self.on, self.task, self.target, self.since, self.asked_at = False, None, None, None, None
        self._clear()

    def _clear(self):
        self.frame = self.grid = self.size = None
        self.lines, self.log, self.n, self.said = [], [], 0, 0
        self.frames = self.fails = 0
        self.origin = (0, 0)

    def state(self):
        """What the window and the notch show: on, what is shared, since when, how many captures and moments, the newest one's words."""
        return {"on": self.on, "target": self.target, "what": target_words(self.target) if self.on else None, "since": self.since,
                "frames": self.frames, "moments": self.n, "last": moment_words(self.log[-1], self.size) if self.log else None}

    def _publish(self, **extra):
        self.emit("SCREEN_SHARE", {**self.state(), **extra}, persist=False)

    async def start(self, target=None):
        """Starts watching (the owner asked): the same session when one is on. -> state()"""
        if self.on:
            return self.state()
        if self.locked():
            raise ShareError("Your PC is locked, so there's no screen to watch. Unlock it and say it again.")
        self._clear()
        self.on, self.target, self.since = True, target or {"kind": "screen"}, self.now()
        self.asked_at = self.since
        self.task = asyncio.get_running_loop().create_task(self._loop())
        self._publish()
        return self.state()

    def stop(self, why="you stopped it"):
        """Stops at once: no capture after this, and nothing of the screen kept. -> what the session saw, in numbers; None when none was on."""
        if not self.on:
            return None
        self.on = False
        if self.task and self.task is not asyncio.current_task():
            self.task.cancel()
        out = {"seconds": round(self.now() - self.since), "frames": self.frames, "moments": self.n, "why": why, "target": self.target}
        self._publish(why=why)
        self._clear()
        return out

    def _bbox(self):
        """The part of the screen to capture: None for all of it, a display's or a window's rectangle (x0, y0, x1, y1)."""
        t = self.target or {}
        r = None
        if t.get("kind") == "window":
            if window_minimized(t.get("hwnd")):
                raise ShareError("the window you shared is minimized, so nothing of it is on the screen")
            r = window_rect(t.get("hwnd"))
            if r is None:
                raise ShareError("the window you shared is closed")
        elif t.get("kind") == "display":
            ds = displays()
            if not 1 <= int(t.get("n") or 0) <= len(ds):
                raise ShareError(f"there is no display {t.get('n')} now")
            r = ds[int(t["n"]) - 1]
        return (r[0], r[1], r[0] + r[2], r[1] + r[3]) if r else None

    async def capture(self):
        """One capture of what is shared, in memory. Raises ShareError when it can't (locked, the window gone)."""
        if self.locked():
            raise ShareError("your PC is locked")
        bbox = self._bbox()
        img = await asyncio.to_thread(self.grab, bbox)
        if bbox:
            self.origin = bbox[:2]
        else:
            try:
                import ctypes
                u = ctypes.windll.user32
                self.origin = (u.GetSystemMetrics(76), u.GetSystemMetrics(77))  # where the picture of every screen starts
            except Exception:
                self.origin = (0, 0)
        return img

    async def _understand(self, img, grid):
        """A settled change: read by Windows' OCR here, kept as a moment."""
        try:
            lines = [ln for ln in await self.ocr(img) if len(str(ln.get("text") or "").strip()) > 1]
        except Exception:  # (no OCR language, a failed read): the change is still kept, without its words
            lines = []
        resized = self.size is not None and img.size != self.size
        if self.grid is not None and not resized:
            self.n += 1
            self.log = (self.log + [moment(self.grid, grid, self.lines, lines, img.size, self.n, self.now())])[-LOG_MAX:]
        elif resized:
            self.n += 1
            self.log = (self.log + [{"n": self.n, "at": self.now(), "scrolled": 0, "areas": [], "unworded": [], "came": [], "went": [],
                                     "resized": img.size}])[-LOG_MAX:]
        self.frame, self.grid, self.size, self.lines = img, grid, img.size, lines
        self._publish()

    async def _loop(self):
        last, still_from = None, None
        try:
            while self.on:
                t = self.now()
                if t - self.since > SHARE_MAX_S:
                    return self.stop(f"it had watched for {SHARE_MAX_S // 3600} hours, the longest I watch at once")
                if t - self.asked_at > IDLE_S:
                    return self.stop(f"nothing was asked about it for {IDLE_S // 60} minutes")
                if (self.target or {}).get("kind") == "window" and window_minimized(self.target.get("hwnd")):
                    await self.sleep(self.every_s)  # minimized: nothing to capture and no failure either (closing it ends the session)
                    continue
                try:
                    img = await self.capture()
                    self.fails = 0
                except Exception as e:
                    self.fails += 1
                    if self.fails >= CAPTURE_FAILS:
                        return self.stop(f"I couldn't see it: {e}")
                    await self.sleep(self.every_s)
                    continue
                self.frames += 1
                grid = cells(img)
                if self.grid is None or img.size != self.size:  # the first look, or the display changed: understood at once
                    await self._understand(img, grid)
                    last, still_from = grid, None
                else:
                    moving = last is not None and len(last) == len(grid) and len(changed(last, grid)) >= CHANGED_MIN
                    last = grid
                    if moving:
                        still_from = None
                    else:
                        still_from = still_from if still_from is not None else t
                        if t - still_from >= SETTLE_S and len(changed(self.grid, grid)) >= CHANGED_MIN:
                            await self._understand(img, grid)
                await self.sleep(self.every_s)
        except asyncio.CancelledError:
            pass

    async def look_now(self):
        """The screen as it is now, for the owner's question: a fresh capture (a moment kept when it changed), its picture for a model's
        eyes (PNG, base64, at most PICTURE_MAX across), the words read on it in the screen's pixels, and what changed since the last answer.
        -> {"picture", "lines", "changes", "size", "origin", "what"}"""
        if not self.on:
            raise ShareError("I'm not watching your screen")
        img = await self.capture()
        grid = cells(img)
        if self.grid is None or img.size != self.size or len(changed(self.grid, grid)) >= CHANGED_MIN:
            await self._understand(img, grid)
        news = [m for m in self.log if m["n"] > self.said]
        self.said, self.asked_at = self.n, self.now()
        small = img.convert("RGB")
        small.thumbnail((PICTURE_MAX, PICTURE_MAX))
        buf = io.BytesIO()
        small.save(buf, "PNG")
        ox, oy = self.origin
        lines = [{**ln, "x": ln["x"] + ox, "y": ln["y"] + oy} for ln in self.lines]
        return {"picture": base64.b64encode(buf.getvalue()).decode(), "lines": lines, "changes": [moment_words(m, img.size) for m in news],
                "size": img.size, "origin": self.origin, "what": target_words(self.target)}


def _check():
    from PIL import Image, ImageDraw
    W, H = 1280, 720

    def page(top=0, extra=(), ink=None, size=(W, H)):  # a made-up screen: a column of text lines, scrolled by `top` px
        im = Image.new("RGB", size, "white")
        d = ImageDraw.Draw(im)
        for i in range(60):
            y = 40 + i * 40 - top
            if -20 < y < size[1]:
                d.rectangle([60, y, 60 + 300 + (i * 37) % 500, y + 14], fill=(30, 30, 30))
        for x, y in extra:
            d.rectangle([x, y, x + 200, y + 18], fill=(200, 30, 30))
        if ink:
            d.line(ink, fill=(229, 72, 77), width=6)
        return im
    a, b = cells(page()), cells(page(top=120))
    assert scrolled(a, b) == 6, ("120 px down is 6 rows of 20 px", scrolled(a, b))
    assert scrolled(b, a) == -6 and scrolled(a, a) == 0
    assert scrolled(a, cells(page(top=480))) == 24, ("a big scroll (live 2026-10-30: 29 rows of 36) is still a scroll", scrolled(a, cells(page(top=480))))
    words = [{"text": f"line {i}", "x": 60, "y": 40 + i * 40 - 60, "w": 300 + (i * 37) % 500, "h": 14} for i in range(2, 19)]  # (where page(top=60)'s are)
    m = moment(cells(page()), cells(page(top=60, size=(W, H))), [], words, (W, H), 9)
    assert not m["unworded"], ("text that moved is words, not a drawing (live 2026-10-30)", m["unworded"])
    assert unworded([(0, 30, 200, 30)], [{"x": 100, "y": 35, "w": 300, "h": 14}]) == [], "a third of a line in it: words (its middle outside)"
    assert unworded([(0, 30, 200, 30)], [{"x": 180, "y": 35, "w": 300, "h": 14}]) == [(0, 30, 200, 30)], "a line's edge only: still a mark"
    one = page()
    blink = one.copy()
    ImageDraw.Draw(blink).rectangle([700, 300, 702, 318], fill="black")  # a text cursor's blink
    assert len(changed(cells(one), cells(blink))) < CHANGED_MIN, "a cursor's blink is no change"
    drawn = page(ink=[(900, 400), (1000, 450), (1100, 400), (1150, 500)])
    m = moment(cells(one), cells(drawn), [], [], (W, H), 1)
    assert m["areas"] and m["unworded"] and not m["scrolled"] and where_words(m["unworded"][0], (W, H)) == "middle right", m
    lines0 = [{"text": "Pricing", "x": 60, "y": 40, "w": 200, "h": 14}]
    lines1 = lines0 + [{"text": "Pro $20 / month", "x": 600, "y": 600, "w": 200, "h": 18}]
    m = moment(cells(one), cells(page(extra=[(600, 600)])), lines0, lines1, (W, H), 2)
    assert m["came"] == ["Pro $20 / month"] and m["went"] == [] and m["unworded"] == [], ("new words are words, not a drawing", m)
    assert text_changes([{"text": "a b"}, {"text": "A  B"}], [{"text": "a b"}]) == ([], [{"text": "A  B"}]), "a line shown twice counts twice"
    said = moment_words({**m, "at": 0}, (W, H))
    assert "new on screen: “Pro $20 / month”" in said, said

    async def session():  # a whole session on stand-in frames: settles before reading, a scroll, a drawing, a lock ends it, nothing after stop
        frames = [page()] * 3 + [page(top=40), page(top=80), page(top=120)] + [page(top=120)] * 3 + \
                 [page(top=120, ink=[(900, 400), (1100, 500)])] * 4 + [page(size=(1600, 900))] * 3
        grabbed, ocrd, events, clock = [], [], [], [0.0]

        def grab(bbox):
            grabbed.append(bbox)
            return frames[min(len(grabbed) - 1, len(frames) - 1)]

        async def ocr(img):
            ocrd.append(img.size)
            return [{"text": "Heading", "x": 60, "y": 40, "w": 200, "h": 14}]

        async def tick(s):
            clock[0] += 1.0
            await asyncio.sleep(0)
        locked = [False]
        sh = Share(emit=lambda k, d, persist=True: events.append((k, d)), grab=grab, ocr=ocr, locked=lambda: locked[0], now=lambda: clock[0], sleep=tick)
        st = await sh.start()
        assert st["on"] and events[-1][0] == "SCREEN_SHARE" and events[-1][1]["on"] and events[-1][1]["what"] == "your screen"
        for _ in range(500):  # (each capture goes through a thread: real time, not only turns of the loop)
            if len(grabbed) >= len(frames):
                break
            await asyncio.sleep(0.01)
        kinds = [("scroll" if x["scrolled"] else "") + ("ink" if x["unworded"] else "") + ("size" if x.get("resized") else "") for x in sh.log]
        assert kinds == ["scroll", "ink", "size"], ("a scroll (its moved lines are no drawing), a drawing, a resize: each once", kinds, sh.log)
        assert len(ocrd) <= 1 + len(sh.log), ("read only when it settled, never while moving", len(ocrd), len(sh.log))
        now = await sh.look_now()
        assert now["picture"] and now["changes"] and now["what"] == "your screen" and (await sh.look_now())["changes"] == [], \
            "what changed is said once: the next answer gets only what is new"
        locked[0] = True
        for _ in range(CAPTURE_FAILS * 20):
            await asyncio.sleep(0.01)
            if not sh.on:
                break
        assert not sh.on and "locked" in events[-1][1]["why"] and sh.frame is None and sh.log == [], ("a lock ends it, nothing kept", events[-1])
        n = len(grabbed)
        for _ in range(10):
            await asyncio.sleep(0.01)
        assert len(grabbed) == n, "no capture after the session ends"
        locked[0] = False
        await sh.start({"kind": "screen"})
        out = sh.stop()
        assert out["why"] == "you stopped it" and not sh.on and sh.stop() is None and events[-1][1]["on"] is False
        mini, shut, g = [True], [False], globals()  # a shared window (live 2026-10-30: the owner minimized it, the session ended)
        real = window_minimized, window_rect
        g["window_minimized"] = lambda hwnd: mini[0] and not shut[0]
        g["window_rect"] = lambda hwnd: None if mini[0] or shut[0] else (0, 0, W, H)
        try:
            sw = Share(emit=lambda k, d, persist=True: events.append((k, d)), grab=grab, ocr=ocr, locked=lambda: False, now=lambda: clock[0],
                       sleep=lambda s: asyncio.sleep(0.002))
            n = len(grabbed)
            await sw.start({"kind": "window", "hwnd": 7, "title": "Notes"})
            await asyncio.sleep(0.1)
            assert sw.on and sw.fails == 0 and len(grabbed) == n, "minimized: the session waits, nothing captured, no failure counted"
            try:
                await sw.look_now()
                raise AssertionError("a question while it is minimized is told so")
            except ShareError as e:
                assert "minimized" in str(e), e
            mini[0], shut[0] = False, True
            for _ in range(100):
                await asyncio.sleep(0.01)
                if not sw.on:
                    break
            assert not sw.on and events[-1][1]["why"].endswith("the window you shared is closed"), ("closed: it ends and says why", events[-1])
        finally:
            g["window_minimized"], g["window_rect"] = real
        try:
            locked[0] = True
            await sh.start()
            raise AssertionError("a locked PC is never watched")
        except ShareError as e:
            assert "locked" in str(e)
    asyncio.run(session())
    assert target_words({"kind": "window", "title": "Notes"}) == "the window “Notes”" and target_words(None) == "your screen"
    print("screenshare self-check: OK (a scroll, a drawing, new words, a cursor's blink, a resize, a lock, a window minimized then closed, the stop)")


if __name__ == "__main__":
    _check()
