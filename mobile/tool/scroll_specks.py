"""Grey/dead pixels on the phone while scrolling: record the screen over adb while it scrolls, then find the specks that do not
belong to the page. Successor of the 11-13 specks.py (that lime "dead pixel" was Android's focus frame): a speck that moves with the
page is the page's; one that appears for a frame, or stays put while the page moves, is a drawing fault.

  python tool/scroll_specks.py                 screenshots of the attached phone while the page in front is dragged, then check
  python tool/scroll_specks.py frames/*.png    check frames already taken (in time order)
  python tool/scroll_specks.py --self-test     the check on made-up frames: a fault found, a clean scroll clean

Exit 1 when specks are found. Needs numpy, scipy, Pillow; taking frames also adb (ADB=... to name it).
"""
import glob
import os
import subprocess
import sys
import tempfile

import numpy as np
from PIL import Image
from scipy import ndimage

ADB = os.environ.get("ADB", r"E:\platform-tools\adb.exe")
JUMP = 45  # a channel this far from what the page should show there is a fault, not text landing between pixels
DARK = 35  # ...and one side of the change is near-black: a grey speck on the dark page, or a dead one on a light card
FLAT = 20  # what's round a speck varies by at most this
LOST = 0.02  # more of the frame than this unexplained: the frames didn't line up, nothing to judge
SPECK = 150  # px: a speck is small; bigger changes are content (a card appearing, the stretch effect)


def shift_rows(a, dy):
    """a moved down by dy rows (up when negative); the rows that come in are copied from the edge."""
    if dy == 0:
        return a
    out = np.roll(a, dy, axis=0)
    if dy > 0:
        out[:dy] = a[:1]
    else:
        out[dy:] = a[-1:]
    return out


def best_shift(a, b, most=600):
    """How far the page moved between a and b (a vertical scroll only): coarse on a quarter-size picture, then to the pixel. Whole
    rows are compared, not their mean: a page of repeating lines (the 12-05 test chat) has the same mean every line height."""
    ga, gb = a.mean(-1)[:, ::4], b.mean(-1)[:, ::4]

    def err(pa, pb, dy):  # the rows both frames show, b's row y against a's row y - dy
        n = len(pa)
        if abs(dy) > n // 2:
            return np.inf  # (too little of the page in both to judge)
        return np.abs(pa[max(0, -dy):n - max(0, dy)] - pb[max(0, dy):n - max(0, -dy)]).mean()

    coarse = min(range(-most // 4, most // 4 + 1), key=lambda d: err(ga[::4], gb[::4], d))
    return min(range(coarse * 4 - 4, coarse * 4 + 5), key=lambda d: err(ga, gb, d))


def specks(prev, cur, nxt):
    """Small blobs in cur that neither neighbour explains, still or moved: [(x, y, px, colour, expected)]."""
    faults, seen = [], None
    lum = cur.mean(-1)
    shifts = [best_shift(o, cur) if o is not None else None for o in (prev, nxt)]
    if None not in shifts and shifts[0] * shifts[1] > 0:  # (going on, the two lie on opposite sides of cur)
        return None  # the scroll turned here: rows come into view at both edges, which no neighbour shows (the 12-05 fling run)
    for other, dy in zip((prev, nxt), shifts):
        if other is None:
            continue
        # still parts (bars, composer) match with no shift, the scrolled list with dy (give or take 2 rows: text lands between
        # pixels while it moves): per pixel the shift that explains it best
        moved = [shift_rows(other, s) for s in sorted({0, *range(dy - 2, dy + 3)})]
        diff = np.stack([np.abs(cur - m).max(-1) for m in moved])
        k = diff.argmin(0)[None]
        there = np.take_along_axis(np.stack([m.mean(-1) for m in moved]), k, 0)[0]
        off = np.take_along_axis(diff, k, 0)[0] > JUMP
        if off.mean() > LOST:
            return None  # the two don't line up (a fling moved it over half a screen between shots): no judgement, not a fault
        # a fault is a change to or from near-black: text dimming through the list's fade (245 -> 189) is the page's own
        faults.append(off & (np.minimum(lum, there) < DARK))
        seen = seen if seen is not None else shift_rows(other, dy)
    if not faults:
        return []
    odd = np.logical_and.reduce(faults)  # a fault in cur differs from BOTH neighbours
    lab, n = ndimage.label(odd)
    if n == 0:
        return []
    sizes = ndimage.sum(odd, lab, np.arange(1, n + 1))
    h, w = lum.shape
    found = []
    for i, box in enumerate(ndimage.find_objects(lab), 1):
        if sizes[i - 1] > SPECK:
            continue
        # it stands alone: the ring round it is flat (a glyph's piece has more of its letter beside it, as in the list's fade)
        y0, y1, x0, x1 = max(0, box[0].start - 6), min(h, box[0].stop + 6), max(0, box[1].start - 6), min(w, box[1].stop + 6)
        ring = lum[y0:y1, x0:x1][lab[y0:y1, x0:x1] != i]
        if np.abs(ring - np.median(ring)).max() > FLAT:
            continue
        ys, xs = np.nonzero(lab[box] == i)
        cy, cx = box[0].start + int(ys.mean()), box[1].start + int(xs.mean())
        found.append((cx, cy, int(sizes[i - 1]), tuple(int(v) for v in cur[cy, cx]), tuple(int(v) for v in seen[cy, cx])))
    return found


def check(paths):
    frames = [np.asarray(Image.open(p).convert("RGB")).astype(np.int16) for p in paths]
    bad = turns = 0
    for i, cur in enumerate(frames):
        got = specks(frames[i - 1] if i else None, cur, frames[i + 1] if i + 1 < len(frames) else None)
        turns += got is None
        if got:
            bad += 1
            print(os.path.basename(paths[i]), "specks:", len(got))
            for x, y, px, col, want in got[:20]:
                print(f"  at ({x}, {y}) {px} px, colour {col}, the page there {want}")
    print(f"{len(frames)} frames, {bad} with specks" + (f" ({turns} not judged: the scroll turned, or moved too far between shots)" if turns else ""))
    return bad


def record(drag_ms=6000):
    """Lossless screenshots of the page in front while it is dragged slowly down, then up (a screen recording's H.264 smears text
    in a fling into thousands of false specks: the 12-05 run)."""
    out = tempfile.mkdtemp(prefix="specks-")
    size = subprocess.run([ADB, "shell", "wm", "size"], capture_output=True, text=True).stdout.split()[-1]
    w, h = (int(v) for v in size.split("x"))
    k = 0
    for a, b in [(0.35, 0.75), (0.75, 0.35)]:
        drag = subprocess.Popen([ADB, "shell", "input", "swipe", str(w // 2), str(int(h * a)), str(w // 2), str(int(h * b)), str(drag_ms)])
        while drag.poll() is None:
            png = subprocess.run([ADB, "exec-out", "screencap", "-p"], capture_output=True).stdout
            with open(os.path.join(out, f"f_{k:03d}.png"), "wb") as f:
                f.write(png)
            k += 1
    print(k, "frames in", out)
    return sorted(glob.glob(os.path.join(out, "f_*.png")))


def self_test():
    rng = np.random.default_rng(1)
    page = np.zeros((900, 300, 3), np.int16) + 18
    for y in range(0, 900, 30):  # lines of "text"
        page[y:y + 8, 20:20 + int(rng.integers(80, 260))] = 220
    frames = [shift_rows(page, -k * 40)[:600] for k in range(5)]
    for f in frames:  # the list's fade above the composer, fixed on screen: text dims passing through it (the 12-05 false alarm)
        f[480:600] = f[480:600] * np.linspace(1, 0.6, 120)[:, None, None]
    tmp = tempfile.mkdtemp()
    clean = [os.path.join(tmp, f"c{k}.png") for k in range(5)]
    for p, f in zip(clean, frames):
        Image.fromarray(f.astype(np.uint8)).save(p)
    assert check(clean) == 0, "a clean scroll showed specks"
    frames[2][300:302, 150:152] = 120  # a grey 2x2 speck for one frame, on the dark page
    for p, f in zip(clean, frames):
        Image.fromarray(f.astype(np.uint8)).save(p)
    assert check(clean) == 1, "the grey speck was missed"
    print("self-test ok")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if sys.argv[1:] == ["--self-test"]:
        self_test()
    else:
        sys.exit(1 if check(sys.argv[1:] or record()) else 0)
