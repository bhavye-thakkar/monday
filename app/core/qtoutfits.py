"""Monday's own thirteen newer outfits and six newer faces for its drawn pets (the owner, 2026-12-23; docs/adr/0057), all drawn here: no picture, no
glyph, nothing of another app's. qtkit.PetArt calls wear() from its `_wear`, face() from `_face` and extras() from `_extras`; the outfits' names and
days are notch.py's (WEAR, wear_now). Everything is in the pet's 100 x 100 box; wear() and face() have its middle at (0, 0), a body about 33 each side.

Check: `python -m core.qtoutfits --check` (`--shot <png>`: a sheet of every outfit and face for a look).
"""
import math
import os
import sys

if __name__ == "__main__":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from . import qtkit as _K  # noqa: F401  (it finds PySide6: pylib beside the app)

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen, QPolygonF

NEW = ("earmuffs", "phones", "rainhat", "sunhat", "flowers", "leaf", "diya", "colours", "turban", "chef", "bowtie", "cape", "space")
MOODS = ("proud", "curious", "focused", "grooving", "annoyed", "yawn")
YAWN_S = 2.0
_LEAF = ((0, -17), (3, -10), (8, -13), (7.5, -6), (15, -6), (11, -1), (13, 4), (6, 3.5), (1.4, 6), (1.4, 12))   # its right half, from the tip down
_SPLASH = ((-27, -17, "#FF4F9A"), (-4, -25, "#FFC93C"), (24, -19, "#29C7AC"), (30, 1, "#5E7CE2"), (27, 18, "#FF4F9A"), (6, 24, "#29C7AC"), (-14, 22, "#5E7CE2"),
           (-29, 9, "#FFC93C"), (17, 9, "#FFC93C"))


def _dots(p, colour, *at):
    p.setBrush(QColor(colour))
    for x, y, w, h in at:
        p.drawEllipse(QPointF(x, y), w / 2, h / 2)


def _path(p, colour, *steps):
    """Filled: a point goes on in a line, two of them (control, end) in a curve, three in a cubic."""
    path = QPainterPath(QPointF(*steps[0]))
    for s in steps[1:]:
        pts = [QPointF(*x) for x in s] if isinstance(s[0], tuple) else [QPointF(*s)]
        (path.lineTo, path.quadTo, path.cubicTo)[len(pts) - 1](*pts)
    path.closeSubpath()
    p.setBrush(QColor(colour))
    p.drawPath(path)


def _band(p, colour, width, top, ey):
    """A headband from ear to ear, over the head."""
    c, path = (8 * (top - 6) - 2 * ey) / 6, QPainterPath(QPointF(-34, ey))
    path.cubicTo(QPointF(-34, c), QPointF(34, c), QPointF(34, ey))
    p.strokePath(path, QPen(QColor(colour), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))


def wear(p, key, top, ey, ex, now=1.0, at=(0.0, 0.0)):
    """One of NEW on the pet: `top` where its head ends, `ey` its eyes' height, `ex` half the distance between them; `at`: its face's middle, for one
    whose face isn't in its body's (the witch). False: not one of these."""
    if key not in NEW:
        return False
    p.setPen(Qt.PenStyle.NoPen)
    if key == "earmuffs":
        _band(p, "#C9D1DC", 4, top, ey)
        _dots(p, "#F48FB1", (-34, ey, 13, 18), (34, ey, 13, 18))
        _dots(p, "#FBC9DA", (-35, ey, 6, 10), (35, ey, 6, 10))
    elif key == "phones":
        _band(p, "#5F6A7A", 5.5, top, ey)
        for s in (-1, 1):
            p.setBrush(QColor("#3D4450"))
            p.drawRoundedRect(QRectF(s * 35 - 6, ey - 10, 12, 20), 5, 5)
            p.setBrush(QColor("#7BD88F"))
            p.drawRoundedRect(QRectF(s * 37 - 1.5, ey - 5, 3, 10), 1.5, 1.5)
    elif key == "rainhat":  # a sou'wester: its brim longer behind
        _path(p, "#D79A00", (-46, top + 13), ((-34, top + 1), (0, top + 2)), ((34, top + 2), (37, top + 9)), ((10, top + 12), (-46, top + 13)))
        _path(p, "#F2B705", (-26, top + 6), ((-26, top - 23), (26, top - 23), (27, top + 6)), ((0, top + 10), (-26, top + 6)))
        _path(p, "#FAD65C", (-17, top), ((-15, top - 11), (-4, top - 13)), ((-11, top - 8), (-11, top)))
    elif key == "sunhat":
        _dots(p, "#E8C98B", (0, top + 5, 86, 15))
        p.setBrush(QColor("#F1D9A6"))
        p.drawRoundedRect(QRectF(-20, top - 15, 40, 20), 9, 9)
        p.setBrush(QColor("#C65D3B"))
        p.drawRect(QRectF(-20, top - 2, 40, 6))
    elif key == "flowers":
        for i in range(7):
            x = -28 + i * 28 / 3
            y = top + 3 - 6 * (1 - (x / 28) ** 2)
            _dots(p, "#5DAA3C", (x + 4.7, y + 1, 7, 4))
            c = ("#FF8FB1", "#FFD166", "#B79CED", "#7BDFF2")[i % 4]
            _dots(p, c, *((x + 3.1 * math.cos(a * math.tau / 5 - 1.57), y + 3.1 * math.sin(a * math.tau / 5 - 1.57), 5, 5) for a in range(5)))
            _dots(p, "#FFFFFF" if c == "#FFD166" else "#FFE9A8", (x, y, 3.2, 3.2))
    elif key == "leaf":
        p.translate(2, top - 5)
        p.rotate(-12)
        p.scale(1.25, 1.25)
        p.setBrush(QColor("#D9722E"))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in _LEAF] + [QPointF(-x, y) for x, y in _LEAF[:0:-1]]))
        p.setPen(QPen(QColor("#A84F1C"), 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for x, y, x2, y2 in ((0, 9, 0, -11), (0, 1, 8, -3.5), (0, 1, -8, -3.5)):
            p.drawLine(QPointF(x, y), QPointF(x2, y2))
        p.setPen(Qt.PenStyle.NoPen)
    elif key == "diya":  # an oil lamp, lit
        p.save()
        p.translate(0, top - 5)
        p.scale(1, 1 + 0.08 * math.sin(now * 7))
        _path(p, "#FFB238", (0, -22), ((9, -10), (6, 0), (0, 0)), ((-6, 0), (-9, -10), (0, -22)))
        _path(p, "#FFF1B8", (0, -13), ((4.5, -6), (3, -1), (0, -1)), ((-3, -1), (-4.5, -6), (0, -13)))
        p.restore()
        _path(p, "#B5532A", (-18, top - 5), (19, top - 5), ((13, top + 9), (0, top + 9)), ((-13, top + 9), (-18, top - 5)))
        _dots(p, "#D98B4F", (0.5, top - 5, 37, 5))
        _dots(p, "#FFD54A", (-8, top + 2, 2.6, 2.6), (0, top + 3.5, 2.6, 2.6), (8, top + 2, 2.6, 2.6))
    elif key == "colours":  # Holi's powder on its edges and cheeks, never over its eyes
        for i, (x, y, c) in enumerate(_SPLASH):
            if abs(abs(x - at[0]) - ex) < 14 and abs(y - at[1] - ey) < 14:
                continue
            c = QColor(c)
            c.setAlpha(170)
            _dots(p, c, (x, y, 13, 10), (x + (4 if i % 2 else -4), y + 3, 9, 9), (x + 1, y - 4, 7, 7))
    elif key == "turban":
        _path(p, "#E4572E", (-32, top + 9), ((-34, top - 13), (-12, top - 20), (2, top - 18)), ((24, top - 17), (34, top - 8), (32, top + 9)), ((0, top - 1), (-32, top + 9)))
        for a, b in (((-31, top + 5), (18, top - 16)), ((-26, top - 8), (32, top + 3))):  # its folds, crossing
            path = QPainterPath(QPointF(*a))
            path.cubicTo(QPointF(a[0] * 0.4, a[1] - 5), QPointF(b[0] * 0.3, b[1] + 5), QPointF(*b))
            p.strokePath(path, QPen(QColor("#F7A35C"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        _path(p, "#FFF4D6", (0, top - 6), ((-7, top - 18), (3, top - 27)), ((7, top - 16), (0, top - 6)))
        _dots(p, "#FFD54A", (0, top - 4, 9, 9))
        _dots(p, "#3FA9F5", (0, top - 4, 4.4, 4.4))
    elif key == "chef":
        _dots(p, "#FFFFFF", (-14, top - 13, 24, 21), (14, top - 13, 24, 21), (0, top - 18, 26, 23))
        p.setBrush(QColor("#F4F4F6"))
        p.drawRoundedRect(QRectF(-22, top - 8, 44, 14), 3, 3)
        p.setPen(QPen(QColor("#C9CCD4"), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for x in (-8, 8):
            p.drawLine(QPointF(x, top - 17), QPointF(x * 0.9, top - 10))
        p.drawLine(QPointF(-21, top - 7), QPointF(21, top - 7))
        p.setPen(Qt.PenStyle.NoPen)
    elif key == "bowtie":
        for s in (-1, 1):
            _path(p, "#7A5CFF", (0, 27), (s * 17, 18), ((s * 20, 27), (s * 17, 36)))
            _dots(p, "#D9CFFF", (s * 10, 24.5, 3, 3), (s * 12, 30, 3, 3))
        p.setBrush(QColor("#5A3FD6"))
        p.drawRoundedRect(QRectF(-4, 22.5, 8, 9), 3, 3)
    elif key == "cape":  # at its sides: the body is drawn already
        for s in (-1, 1):
            _path(p, "#B3261E", (s * 26, 6), ((s * 40, 14), (s * 46, 39)), ((s * 34, 35), (s * 24, 40)), ((s * 34, 26), (s * 26, 6)))
            _path(p, "#7E1711", (s * 26, 6), ((s * 35, 22), (s * 30, 37)), (s * 24, 40), ((s * 33, 26), (s * 26, 6)))
        p.setPen(QPen(QColor("#B3261E"), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPolyline([QPointF(-30, 10), QPointF(-14, 22), QPointF(14, 22), QPointF(30, 10)])
        p.setPen(Qt.PenStyle.NoPen)
        _dots(p, "#FFC93C", (0, 23, 9, 9))
        _dots(p, "#FFE9A8", (-1, 22, 3, 3))
    else:  # the space helmet: a glass bowl round it all
        p.setBrush(QColor("#9AA4B2"))
        for s in (-1, 1):
            p.drawRoundedRect(QRectF(s * 41 - 4, -11, 8, 14), 3, 3)
        p.setPen(QPen(QColor("#DCE3EC"), 5))
        p.setBrush(QColor(255, 255, 255, 26))
        p.drawEllipse(QPointF(0, -4), 39, 39)
        p.setPen(QPen(QColor(255, 255, 255, 190), 3.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(-31, -35, 62, 62), 118 * 16, 38 * 16)
        p.setPen(Qt.PenStyle.NoPen)
    return True


def face(p, mood, ink, ey, ex, now, my=10.0):
    """The eyes and the mouth (at `my`) of one of MOODS, in `ink`; False for any other. A yawn's `now` is how long it has lasted."""
    if mood not in MOODS:
        return False
    pen = QPen(ink, 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)

    def arc(x, y, w, h, a, s):
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(x, y, w, h), round(-a * 16), round(-s * 16))  # (degrees clockwise from the right, as qtkit's)
        p.setPen(Qt.PenStyle.NoPen)

    def line(*pts):
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolyline([QPointF(*x) for x in pts])
        p.setPen(Qt.PenStyle.NoPen)
    if mood == "proud":  # chin up, a wide smile on one side
        for s in (-1, 1):
            arc(s * ex - 5.5, ey - 6, 11, 9, 180, 180)
        p.save()
        p.translate(0, my - 2)
        p.rotate(-7)
        arc(-9, -8, 18, 12, 15, 150)
        p.restore()
        _dots(p, QColor(255, 120, 150, 110), (-ex - 8, ey + 8, 9, 5.5), (ex + 8, ey + 8, 9, 5.5))
    elif mood == "curious":  # one eye wider and higher
        p.setBrush(ink)
        p.drawEllipse(QPointF(-ex + 1.5, ey + 0.5), 4.2, 4.2)
        p.drawEllipse(QPointF(ex + 1.5, ey - 2.5), 6, 6)
        line((ex - 3, ey - 12.5), (ex + 6, ey - 13.5))
        p.setBrush(ink)
        p.drawEllipse(QPointF(1.5, my + 2), 2.8, 3.2)
    elif mood == "focused":  # half closed, down on the work
        p.setBrush(ink)
        for s in (-1, 1):
            p.drawPie(QRectF(s * ex - 4.6, ey - 3.6, 9.2, 9.2), 0, -180 * 16)
            line((s * ex - 6, ey + 0.4), (s * ex + 6, ey + 0.4))
            p.setBrush(ink)
        line((-3.5, my + 2), (3.5, my + 2))
    elif mood == "grooving":  # to the beat
        dx = 3 * math.sin(now * math.tau / 1.6)
        for s in (-1, 1):
            arc(s * ex - 5 + dx, ey - 4 + s * dx * 0.4, 10, 8, 180, 180)
        arc(-6 + dx * 0.6, my - 5, 12, 9, 15, 150)
    elif mood == "annoyed":  # flat eyes under two slanted brows
        for s in (-1, 1):
            line((s * ex - 4.5, ey + 1), (s * ex + 4.5, ey + 1))
            line((s * ex + s * 5.5, ey - 8.5), (s * ex - s * 4, ey - 5))
        line((-7, my + 3), (-3.5, my + 1), (0, my + 3), (3.5, my + 1), (7, my + 3))
    else:  # the yawn
        for s in (-1, 1):
            arc(s * ex - 5, ey - 5, 10, 8, 0, 180)
        k = math.sin(math.pi * min(1.0, max(0.0, now / YAWN_S)))
        _dots(p, QColor(40, 20, 24), (0, my + 1 + 3 * k, 5 + 7 * k, 2.5 + 11 * k))
        _dots(p, "#E98A9B", (0, my + 1 + 6.5 * k, 6.5 * k, 4 * k))
    return True


def extras(p, mood, now):
    """What is round the pet for one of MOODS, in its box's own 0..100; False for any other. At a fixed `now` (motion off) each is there and still."""
    if mood not in MOODS:
        return False
    p.setPen(Qt.PenStyle.NoPen)
    if mood == "proud":  # a star, popping
        k = 0.8 + 0.2 * math.sin(now * 3)
        p.save()
        p.translate(12, 24)
        p.scale(k, k)
        p.setBrush(QColor("#FFC933"))
        p.drawPolygon(QPolygonF([QPointF(math.sin(i * math.pi / 5) * (8 if i % 2 == 0 else 3.4), -math.cos(i * math.pi / 5) * (8 if i % 2 == 0 else 3.4)) for i in range(10)]))
        p.restore()
    elif mood == "curious":  # a magnifying glass, going over something
        p.save()
        p.translate(84 + 2 * math.sin(now * 2.2), 26 + 2 * math.cos(now * 2.2))
        p.setPen(QPen(QColor("#C9A36A"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(5, 5), QPointF(10.5, 11))
        p.setPen(QPen(QColor("#DCE3EC"), 2.6))
        p.setBrush(QColor(150, 205, 255, 70))
        p.drawEllipse(QPointF(0, 0), 7, 7)
        p.restore()
    elif mood == "focused":  # a ring closing, as the session does
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(155, 125, 235, 70), 2.6))
        p.drawEllipse(QPointF(86, 20), 7, 7)
        p.setPen(QPen(QColor("#9B7DEB"), 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(QRectF(79, 13, 14, 14), 90 * 16, -round(16 * 360 * ((now * 0.12 + 0.6) % 1.0)))
    elif mood == "grooving":  # two notes going up
        for i, (x, c) in enumerate(((10, "#7BDFF2"), (84, "#FF8FB1"))):
            t = (now * 0.45 + i * 0.5) % 1.0
            c = QColor(c)
            c.setAlphaF(min(1.0, 2.2 * (1 - t), 0.35 + 4 * t))
            p.save()
            p.translate(x + 2 * math.sin(now * 2 + i), 40 - 24 * t)
            p.setPen(QPen(c, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPolyline([QPointF(2.6, 0), QPointF(2.6, -12), QPointF(7, -8.5)])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawEllipse(QPointF(0, 0.6), 3.4, 2.6)
            p.restore()
    elif mood == "annoyed":  # a puff of air
        d = 1.5 * math.sin(now * 5)
        _dots(p, QColor(200, 206, 214, 190), (84 + d, 27, 9, 9), (91 + d, 24, 7, 7), (90 + d, 31, 6, 6))
    else:  # the yawn's tear
        _path(p, "#7CC7FF", (79, 45), ((83, 51), (82, 55), (79, 55)), ((76, 55), (75, 51), (79, 45)))
    p.setPen(Qt.PenStyle.NoPen)
    return True


def _sheet(kinds=("blob", "witch", "gem", "webby")):
    """Every outfit of the wardrobe on each kind, as its tile shows it (34 px) and at 100 px, then the faces."""
    from . import qtkit as K
    from .notch import WEAR
    keys, faces = [k for k in WEAR if k != "auto"], ("idle", "happy", "working", "sleepy", "flat") + MOODS
    img = K.QImage(110 * 13 + 10, len(kinds) * (110 * 2 + 40) + 120, K.QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(QColor("#141518"))
    p = K.QPainter(img)
    y = 5
    for kind in kinds:
        for i, k in enumerate(keys):
            a = K.PetArt({"kind": kind, "wear": k, "idle": "still"})
            a.motion = False
            a.draw(p, QRectF(5 + (i % 13) * 110, y + (i // 13) * 110, 100, 100), 1.0, "idle")
            a.draw(p, QRectF(5 + i * 42, y + 222, 32, 32), 1.0, "idle", scale=0.86)
        y += 260
    for i, m in enumerate(faces):
        a = K.PetArt({"kind": "blob", "idle": "still"})
        a.motion = False
        a.draw(p, QRectF(5 + i * 110, y, 100, 100), 1.0, m)
    p.end()
    return img


def _check():
    from . import qtkit as K
    from .notch import HATS, WEAR
    app = K.QApplication.instance() or K.QApplication([])
    assert set(NEW) < set(WEAR), "every outfit here has its name in the wardrobe"

    def shot(px, draw):
        img = K.QImage(px, px, K.QImage.Format.Format_ARGB32)
        img.fill(0)
        p = K.QPainter(img)
        p.setRenderHint(K.QPainter.RenderHint.Antialiasing)
        draw(p)
        p.end()
        return img

    def pet(px=100, mood="idle", now=1.0, margin=0, **pick):
        a = K.PetArt({"kind": "blob", "idle": "still", **pick})
        a.motion = False
        a.blink_at = now + 9
        return shot(px, lambda p: a.draw(p, QRectF(margin, margin, px - 2 * margin, px - 2 * margin), now, mood))

    def differ(a, b, box=None):
        x0, y0, x1, y1 = box or (0, 0, a.width(), a.height())
        return sum(1 for y in range(y0, y1) for x in range(x0, x1) if any(abs(m - n) > 24 for m, n in zip(a.pixelColor(x, y).getRgb(), b.pixelColor(x, y).getRgb())))
    bare = pet()
    for k in NEW:
        on = pet(wear=k)
        assert differ(on, bare) >= 40, f"{k}: it is seen on the pet"
        alone = shot(200, lambda p, k=k: (p.translate(100, 106), wear(p, k, -28.0, -4.0, 13.0)))  # (the pet's box is the middle 100 of these 200)
        drawn = [(x - 50, y - 50) for y in range(200) for x in range(200) if alone.pixelColor(x, y).alpha() > 40]
        assert all(-4 <= x <= 104 and -4 <= y <= 104 for x, y in drawn), f"{k}: inside the pet's box: {min(drawn)} {max(drawn)} {min(y for _x, y in drawn)}"
        assert k not in HATS or k in ("earmuffs", "phones", "space") or max(y for _x, y in drawn) <= 56 - 4 + 12, f"{k}: a hat stays on the head"
    holi = pet(wear="colours")
    assert all(differ(holi, bare, (x - 5, 47, x + 5, 57)) == 0 for x in (50 - 13, 50 + 13)), "no colour over its eyes"
    witch, plain = pet(wear="colours", kind="witch"), pet(kind="witch")  # (its face is right of its body's middle: what goes round the body does not)
    assert all(differ(witch, plain, (x - 4, 62, x + 4, 72)) == 0 for x in (57, 77)), "nor over the witch's"
    tiles = {k: pet(34, wear=k) for k in WEAR if k != "auto"}
    alike = [(a, b, n) for i, a in enumerate(tiles) for b in list(tiles)[i + 1:] if (n := differ(tiles[a], tiles[b])) < 25]
    assert not alike, f"no two outfits look alike on their tiles: {alike}"
    faces = {m: pet(mood=m) for m in ("idle", "happy", "flat", "sleepy", "working", "surprised") + MOODS}
    alike = [(a, b, n) for i, a in enumerate(faces) for b in list(faces)[i + 1:] if (a in MOODS or b in MOODS) and (n := differ(faces[a], faces[b])) < 25]
    assert not alike, f"every newer face is one of its own: {alike}"
    for m in MOODS:
        around = shot(200, lambda p, m=m: (p.translate(50, 50), extras(p, m, 1.0)))
        drawn = [(x - 50, y - 50) for y in range(200) for x in range(200) if around.pixelColor(x, y).alpha() > 40]
        assert drawn and all(-4 <= x <= 104 and -4 <= y <= 104 for x, y in drawn), f"{m}: what is round it, still there with motion off, inside its box"
    nothing = shot(100, lambda p: None)
    assert shot(100, lambda p: (wear(p, "crown", -28, -4, 13), face(p, "idle", QColor("#000"), -4, 13, 1.0), extras(p, "idle", 1.0))) == nothing
    assert not wear(None, "crown", 0, 0, 0) and not face(None, "happy", None, 0, 0, 0) and not extras(None, "happy", 0), "an older one's: qtkit's own"
    app.processEvents()
    print(f"ok: {len(NEW)} outfits, {len(MOODS)} faces, no two alike at 34 px")


if __name__ == "__main__":
    if "--shot" in sys.argv:
        _app = _K.QApplication([])
        _sheet().save(sys.argv[sys.argv.index("--shot") + 1])
    else:
        _check()
