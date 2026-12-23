"""The face on a bot's arrow (docs/adr/0060): two upright eyes and a small mouth, one drawing per state, drawn by numbers here (qtkit.PetArt._face
for the "maus" kind). The names of the states and the idea are OpenMausBot's (MIT, THIRD_PARTY_NOTICES.md); the numbers are Monday's.

    python -m core.cursorface     self-check
"""
import math

if __name__ == "__main__":
    from . import qtkit as _K  # noqa: F401  (it finds PySide6: pylib beside the app)

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen

# state -> (eye width, height, tilt of the left and right eye, both moved by x and y, how far each lid is down (left, right), mouth: half width, curve
# (+ up at the ends), y). A round mouth has the half width None.
FACES = {"idle": (8, 14, 0, 0, 0, 0, 0, 0, 5, 2.5, 13), "working": (8, 13, 0, 0, 0, 0, .15, .15, 4, 0, 13), "searching": (8, 14, 0, 0, 0, -1, 0, 0, 3, 0, 13),
         "reviewing": (8, 13, -6, 6, 0, 1, .1, .55, 5, 0, 13), "thinking": (8, 13, 0, 0, 2.5, -3, .1, .1, 4, -1, 13), "listening": (9, 15, 0, 0, 0, 0, 0, 0, 4, 1.5, 13),
         "speaking": (8, 14, 0, 0, 0, 0, 0, 0, None, 0, 12), "waiting": (9, 15, 0, 0, 0, -1, 0, 0, None, 0, 13), "alert": (11, 17, 0, 0, 0, -2, 0, 0, None, 0, 14),
         "sad": (8, 11, 14, -14, 0, 1, .2, .2, 5, -3, 14), "flat": (9, 5, 0, 0, 0, 0, 0, 0, 5, 0, 12), "calm": (8, 12, 0, 0, 0, 1, .5, .5, 4, 1.5, 12)}
SWEEP = {"working": (2.4, 3.0), "searching": (1.6, 5.0)}  # looking along the work; looking all over
ELSEWHERE = {"searching": "curious", "reviewing": "focused", "alert": "waiting"}  # what the other pets show for a state only the arrow has
AT_WORK = ("working", "searching", "reviewing")
APART = 9.0


def draw(p, mood, ink, now, look=(0.0, 0.0), blink=False):
    """The eyes and the mouth for `mood`; False when the arrow has no drawing of its own for it (then nothing is drawn)."""
    if mood not in FACES:
        return False
    w, h, tl, tr, dx, dy, ll, lr, half, curve, my = FACES[mood]
    if mood in SWEEP:
        dx += math.sin(now * SWEEP[mood][0]) * SWEEP[mood][1]
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(ink))
    for s, tilt, lid in ((-1, tl, ll), (1, tr, lr)):
        p.save()
        p.translate(s * APART + dx + look[0], -3.0 + dy + look[1])
        p.rotate(tilt)
        tall = 2.6 if blink and mood in ("idle", "working", "searching", "speaking", "listening") else h * (1 - lid)
        p.drawRoundedRect(QRectF(-w / 2, h / 2 - tall if tall > 2.6 else -1.3, w, tall), min(w, tall) / 2, min(w, tall) / 2)
        p.restore()
    if half is None:
        tall = 3.0 + abs(math.sin(now * 11)) * 5.0 if mood == "speaking" else 6.0
        p.drawEllipse(QPointF(0.0, my), 3.4, tall / 2)
        return True
    p.setPen(QPen(QColor(ink), 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.setBrush(Qt.BrushStyle.NoBrush)
    path = QPainterPath(QPointF(-half, my - curve / 2))
    path.quadTo(QPointF(0.0, my + curve * 1.5), QPointF(half, my - curve / 2))
    p.drawPath(path)
    p.setPen(Qt.PenStyle.NoPen)
    return True


def _selfcheck():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    app = QGuiApplication.instance() or QGuiApplication([])  # noqa: F841 (Qt wants one)

    def shot(mood, px, now=0.4, **k):
        img = QImage(px, px, QImage.Format.Format_RGB32)
        img.fill(QColor("#377FE6"))
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(px / 100, px / 100)
        p.translate(44, 52)
        p.setClipRect(QRectF(-44, -52, 100, 100))
        ok = draw(p, mood, "#FFFFFF", now, **k)
        p.end()
        return ok, bytes(img.constBits())

    def apart(a, b):
        return sum(abs(x - y) > 24 for x, y in zip(a[1::4], b[1::4]))
    blank = shot("zzz", 112)
    assert blank[0] is False, "a state it has no drawing for is left to the caller"
    for mood in FACES:
        ok, big = shot(mood, 112)
        assert ok and apart(big, blank[1]) > 60, mood
        rows = [y for y in range(112) if big[y * 448:y * 448 + 448] != blank[1][y * 448:y * 448 + 448]]
        assert rows[0] > 30 and rows[-1] < 90, (mood, rows[0], rows[-1], "inside the arrow's wide part")
    small = {m: shot(m, 26)[1] for m in FACES if m not in ("listening", "calm", "speaking")}  # (the size in a chat: these must tell apart there)
    close = [(a, b, n) for a in small for b in small if a < b and (n := apart(small[a], small[b])) < 5]
    assert not close, close
    assert shot("idle", 112, blink=True)[1] != shot("idle", 112)[1] and shot("idle", 112, now=1.0)[1] == shot("idle", 112, now=9.0)[1], "it blinks; at rest it is still"
    assert shot("searching", 112, now=0.2)[1] != shot("searching", 112, now=1.0)[1]
    print(f"cursorface self-check: OK ({len(FACES)} faces, told apart at 26 px)")


if __name__ == "__main__":
    _selfcheck()
