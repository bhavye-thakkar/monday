"""The notch's two new looks in Qt (the owner's brief of 2026-10-29 and its four recordings; docs/adr/0011; core/island.py MODES): what
the floating island and the AI-limits notch draw that the classic notch doesn't. The notch (core/qtnotch.py) stays one window with one
state, one chat, one set of approvals: a look changes its outline, its closed face, its header and its Home, nothing else.

- the eyes: the floating island's face (the TwoCode recordings' "Robo"): the owner's pet's eyes alone, its blink, its moods, tinted by
  Monday's state (working orange, waiting amber, done green, failed red)
- the island's closed pill: the eyes; with something running, what it is and for how long; beside it a bubble for a running focus timer
  and one for music ("Three things at once")
- the island's one row over its views, Coucou 0.9.1's (MIT; the owner, 2026-12-02): its pages, the time, the plan, Settings, sound, fold, menu
- the limits notch: its closed bar (the busiest real limit's ring at the left, its % at the right; core/usage.py busiest) and Home's
  usage cards, one per AI, each from the source that AI supports (core/usage.py), never a number made up

Checked by `python -m core.qtnotch --check` (_check_looks).
"""
from __future__ import annotations

import math
import random
import time
from datetime import datetime

from . import island as I
from . import qtkit as K
from . import usage as U
from .notch import CARD_R, OPEN_W, PAD
from .qtkit import TEXT, TEXT_2, TEXT_3, IconButton, font, mix
from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QAbstractButton, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu, QScrollArea, QSizePolicy, QSlider, QVBoxLayout, QWidget

SHELL = "#000000"
EDGE = "#2A2B30"              # the island's edge when the owner dragged it off the top (hanging, it has none: the recording's)
EAR = 10                      # the recording's flared top corners where the island meets the screen's edge
TINT = {"working": "#F2A24C", "asked": "#F2A24C", "waiting": "#F2C94C", "alert": "#F2C94C", "done": "#5FD38D", "verified": "#5FD38D",
        "answer": "#5FD38D", "brief": "#5FD38D", "unverified": "#F2C94C", "failed": "#E5484D", "offline": "#7A7F87", "meeting": "#FF453A",
        "hearing": "#F97316", "speaking": "#F97316", "sharing": "#FF453A", "watched": "#FF453A"}  # the dots by state (the last four colours: Coucou 0.9.1's, MIT)
HEAT = {"ok": "#E6E8EA", "high": "#F2A24C", "full": "#E5484D"}   # a limit's bar and %: white, then the recording's orange, then red
TRACK = "#2A2D31"
CARD_BG, BADGE_BG = "#141518", "#2A2C30"  # (the notch's cards', qtnotch.CARD_BG)
FOCUS_GLOW, BREAK_GLOW = "#7C4DDB", "#2FA58C"   # the focus tile's purple (the recording's), a break's teal
LOGO_COLOURS = {"claude_code": "#D97757", "codex": "#E6E8EA", "openrouter": "#6E7CF0", "ollama": "#E6E8EA", "jev": "#9E83F2"}
BUBBLE_GAP = 6               # between the pill and each bubble beside it
CARD_W = (OPEN_W - 2 * PAD - 8) / 2
ROW_H, CARD_TOP, CARD_FOOT = 44, 38, 10   # a limit's row (its name and %, the bar, its reset), a card's head, its bottom margin
LIMITS_MAX_H = 300           # the cards' area at most this tall (more scroll)
LIMITS_HEAD_H = 26


def tint(n):
    st = n.shown[0] if getattr(n, "shown", None) else "idle"
    return QColor(TINT.get(st, n.p.get("body", "#F3F4F7") if hasattr(n, "p") else "#F3F4F7"))


def paint_eyes(p, cx, cy, h, colour, mood, now, look=(0.0, 0.0), blinking=False):
    """Two eyes centred on (cx, cy), each `h` tall: upright ovals with a soft glow (the recording's), on the pointer; ^ ^ happy, ‿ ‿
    asleep, x x offline, a line blinking or flat."""
    ew, gap = h * 0.44, h * 1.15
    pen = QPen(colour, max(1.4, h * 0.2), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.save()
    for s in (-1, 1):
        x = cx + s * gap / 2
        if mood in ("happy", "eating"):
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(QRectF(x - ew * 0.9, cy - h * 0.2, ew * 1.8, h * 0.8), 20 * 16, 140 * 16)
        elif mood == "sleepy":
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(QRectF(x - ew * 0.9, cy - h * 0.55, ew * 1.8, h * 0.8), 200 * 16, 140 * 16)
        elif mood == "offline":
            p.setPen(pen)
            d = h * 0.24
            p.drawLine(QPointF(x - d, cy - d), QPointF(x + d, cy + d))
            p.drawLine(QPointF(x - d, cy + d), QPointF(x + d, cy - d))
        elif blinking or mood in ("flat", "sad"):
            p.setPen(pen)
            p.drawLine(QPointF(x - ew * 0.55, cy), QPointF(x + ew * 0.55, cy))
        else:
            dx, dy = look[0] * h / 14, look[1] * h / 18
            glow = QRadialGradient(QPointF(x + dx, cy + dy), h * 0.9)
            glow.setColorAt(0, K.alpha(colour, 0.32))
            glow.setColorAt(1, K.alpha(colour, 0.0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(glow)
            p.drawEllipse(QPointF(x + dx, cy + dy), h * 0.9, h * 0.9)
            p.setBrush(colour)
            p.drawEllipse(QRectF(x + dx - ew / 2, cy + dy - h / 2, ew, h))
    p.restore()


def mood_of(n):
    """The eyes' mood: the pet's, by Monday's state (notch.STATES), sleepy while Core is still starting (the start: docs/adr/0011)."""
    if getattr(n, "booting", False):
        return "sleepy"
    return getattr(n, "mood", None) or "idle"  # (the notch's own: the state's, or the start's greeting)


# -- the floating island's closed pill and its bubbles ---------------------------------------------------------------------------------
def bubbles(n):
    """What gets a bubble beside the pill: a running focus timer (its ring), music playing (its cover). [(kind, value)]"""
    out = []
    f = I.focus_now(n.island.get("focus"))
    if f["phase"] == "running":
        total = I.KINDS.get(f["kind"], I.FOCUS_S)
        out.append(("focus", 1.0 - f["left"] / total if total else 0.0, f["kind"]))
    m = getattr(getattr(n, "media", None), "now", None)
    if m and m.get("status") == "playing":
        out.append(("music", getattr(n.media, "cover", None), m.get("title") or ""))
    return out


def bubbles_w(n, h):
    return sum(h + BUBBLE_GAP for _ in bubbles(n))


def elapsed(n, now=None):
    """How long Monday's newest running task has run ("0:42", "12:03", "1:02:09"), or "" when Core gave no start (never invented)."""
    if getattr(n, "shown", None) and n.shown[0] == "meeting":  # MOM recording: its own clock, as the engine last said it
        from .minutes import clock
        return clock((n.state.meeting or {}).get("seconds") or 0)
    tasks = [t for t in (getattr(n.state, "tasks", None) or {}).values() if isinstance(t, dict)]
    at = None
    for t in reversed(tasks):
        v = t.get("started_at") or t.get("created_at")
        try:
            at = float(v) if isinstance(v, (int, float)) else datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() if v else None
        except ValueError:
            at = None
        if at:
            break
    if not at:
        return ""
    s = max(0, int((time.time() if now is None else now) - at))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


# what the closed notch says, in every look (2026-12-02, Coucou 0.9.1's, MIT)
BARS, BAR_STEP, BAR_W = 9, 6.6, 3.4
BARS_W = (BARS - 1) * BAR_STEP + BAR_W


def paint_words(n, p, r, px=13):
    """Monday's state in its words; while it hears the owner, theirs as the ear sends them, the start cut off so the newest stay in sight
    ("Yes?", Monday's own answer to its name, in white like its state)."""
    st, title, detail = n.shown
    heard = detail if st == "hearing" and detail != "…" and not n.watched_by() else ""  # (private while the screen is shared or recorded)
    theirs = heard not in ("", "Yes?")
    p.setPen(K.alpha("#FFFFFF", 0.55) if theirs else QColor(TEXT))
    p.setFont(font(12) if theirs else font(px, 600))
    p.drawText(r, Qt.AlignmentFlag.AlignVCenter, p.fontMetrics().elidedText(
        heard or title, Qt.TextElideMode.ElideLeft if theirs else Qt.TextElideMode.ElideRight, int(r.width())))


def has_bars(n):
    return n.shown[0] in ("hearing", "speaking", "asked")


def bar_heights(n):
    """The nine bars' heights now: the last nine readings of Windows' own meter, the newest at the right (the owner's microphone while it hears them,
    Monday's own sound while it speaks: mixer.Level), each on its way to its reading; with none, the one fixed wave that only says that the state
    is on. Flat with motion off."""
    if not n.art.motion:
        return [BAR_W] * BARS
    got, now = n.level.bars() if n.level is not None and n.shown[0] != "asked" else None, time.monotonic()
    if got is None:
        n._bars = [4 + 4 * math.sin(n.clock() / 0.16 - i * 0.7) for i in range(BARS)]
    else:
        k = min(1.0, (now - n._bars_at) * 14) if n._bars_at else 1.0
        n._bars = [a + (16 * b - a) * k for a, b in zip(n._bars or [0.0] * BARS, got)]
    n._bars_at = now
    return [BAR_W + b for b in n._bars]


def paint_bars(n, p, x1, y):
    """Nine bars up to x1 while Monday hears, thinks or speaks (bar_heights)."""
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(K.alpha("#FFFFFF", 0.94))
    for i, s in enumerate(bar_heights(n)):
        p.drawRoundedRect(QRectF(x1 - BARS_W + i * BAR_STEP, y - s / 2, BAR_W, s), BAR_W / 2, BAR_W / 2)


def paint_red(n, p, at, r=4):
    """The red light while the screen is watched or a MOM records, with its glow; dim and without one while the MOM is paused."""
    on = bool(n.state.sharing or n.state.phones or not (n.state.meeting or {}).get("paused"))
    p.setPen(Qt.PenStyle.NoPen)
    if on and r > 3:
        g = QRadialGradient(at, 7)
        g.setColorAt(0, K.alpha(TINT["meeting"], 0.6))
        g.setColorAt(1, K.alpha(TINT["meeting"], 0.0))
        p.setBrush(g)
        p.drawEllipse(at, 7, 7)
    p.setBrush(K.alpha(TINT["meeting"], 1.0 if on else 0.45))
    p.drawEllipse(at, r, r)


def paint_ring(p, path, hang, k):
    """The orange edge inside the closed notch while it hears the owner (none along the screen's own edge); k: how far it is in."""
    p.save()
    if hang:
        p.setClipRect(path.boundingRect().adjusted(0, 2.5, 0, 0))
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)  # (only where the shell is: the line's inner half, smooth)
    p.strokePath(path, QPen(K.alpha(TINT["hearing"], 0.85 * k), 3.0))
    p.restore()


def pill_path(r):
    path = QPainterPath()
    path.addRoundedRect(r, r.height() / 2, r.height() / 2)
    return path


def ears_path(w, h, r, ear=EAR):
    """Hanging from the screen's top edge as the recording's island does: square along the edge, flared into it at both top corners
    (concave `ear`), round below (`r`)."""
    path = QPainterPath()
    r = max(0.0, min(r, (h - ear) / 2 if h > ear else 0.0, (w - 2 * ear) / 2))
    path.moveTo(0, 0)
    path.lineTo(w, 0)
    path.quadTo(w - ear, 0, w - ear, ear)
    path.lineTo(w - ear, h - r)
    path.arcTo(w - ear - 2 * r, h - 2 * r, 2 * r, 2 * r, 0, -90)  # (true arcs: a quadTo corner looks sharper than its number)
    path.arcTo(ear, h - 2 * r, 2 * r, 2 * r, 270, -90)
    path.lineTo(ear, ear)
    path.quadTo(ear, 0, 0, 0)
    path.closeSubpath()
    return path


def bubbles_at(n, w, h):
    """The bubbles drawn beside the closed island at w wide, and the pill's own width there. The pill has its width at rest (Notch.pill_rest)
    first; what the window is wider by is the bubbles' room, so one that comes grows out of the pill as the window widens and one that went
    closes into it (Coucou 0.9.1's, MIT), and the pill itself never jumps."""
    bs, step, rest, went = bubbles(n), h + BUBBLE_GAP, n.pill_rest(), n._bubbles_were
    if n._hov.value and len(went) == len(bs):  # (the pill alone grows under the pointer, and goes back: its bubbles stay beside it)
        return bs, w - len(bs) * step
    if len(went) > len(bs) and w <= rest + len(went) * step:
        bs = went
    elif abs(w - rest - len(bs) * step) < 1:
        n._bubbles_were = bs
    return bs, w - len(bs) * step if w >= rest + len(bs) * step else min(w, rest)


def paint_island(n, p, w, h):
    """The closed island's outline (the recording's): hanging from the top edge with its flared corners (a pill when the owner dragged it
    off the edge), and a bubble beside it for each of bubbles_at(). -> the pill's path; what it says is island_face's, its pet the notch's."""
    (bs, pw), step = bubbles_at(n, w, h), h + BUBBLE_GAP
    hang = n.hanging()
    path = ears_path(pw, h, h * 0.55) if hang else pill_path(QRectF(0.5, 0.5, pw - 1, h - 1))
    p.fillPath(path, QColor(SHELL))
    if not hang:
        p.setPen(QPen(QColor(EDGE), 1.0))
        p.drawPath(path)
    for i, (kind, val, extra) in enumerate(bs):
        k = min(1.0, (w - pw - i * step) / step)
        if k < 0.1:
            break
        p.save()
        p.translate(pw + i * step + k * (BUBBLE_GAP + h / 2), h / 2)
        p.scale(k, k)
        p.setOpacity(k)
        r = QRectF(0.5 - h / 2, 0.5 - h / 2, h - 1, h - 1)
        p.setPen(Qt.PenStyle.NoPen if hang else QPen(QColor(EDGE), 1.0))
        p.setBrush(QColor(SHELL))
        p.drawEllipse(r)
        if kind == "focus":  # the recording's purple ring, filling as the pomodoro goes (teal in a break)
            ring = r.adjusted(h * 0.22, h * 0.22, -h * 0.22, -h * 0.22)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(TRACK), 3))
            p.drawEllipse(ring)
            p.setPen(QPen(QColor(FOCUS_GLOW if extra == "focus" else BREAK_GLOW), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(ring, 90 * 16, -int(360 * 16 * max(0.02, min(1.0, val))))
        else:  # the music's cover in a circle, or its colour with a note when the player gives none
            inner = r.adjusted(4, 4, -4, -4)
            clip = QPainterPath()
            clip.addEllipse(inner)
            p.setClipPath(clip)
            if val is not None and not val.isNull():
                p.drawPixmap(inner, val, QRectF(val.rect()))
            else:
                p.fillRect(inner, QColor(I.WIDGETS["music"][1]))
                s = inner.height() * 0.62
                K.paint_icon(p, "music", QRectF(inner.center().x() - s / 2, inner.center().y() - s / 2, s, s), TEXT)
        p.restore()
    return path


# the owner's choice for the closed notch at rest, and the buttons on it (2026-12-03, Coucou 0.9.1's, MIT)
def rest_w(words):
    text, dot, note = words
    return QFontMetricsF(font(12, 600)).horizontalAdvance(text) + (12 if dot else 17 if note else 0)


def paint_rest(p, r, words):
    """What the owner chose for the closed notch at rest (Notch.rest_words), in the middle of r: a limit's dot or a note before it."""
    text, dot, note = words
    w, y = min(r.width(), rest_w(words)), r.center().y()
    x = r.center().x() - w / 2
    if dot:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(dot))
        p.drawEllipse(QPointF(x + 3, y), 3, 3)
    elif note:
        K.paint_icon(p, "music", QRectF(x, y - 6, 12, 12), TEXT)
    skip = 12 if dot else 17 if note else 0
    f = font(12, 600)
    f.setFeature(QFont.Tag("tnum"), 1)
    p.setFont(f)
    p.setPen(K.alpha(TEXT, 0.85))
    p.drawText(QRectF(x + skip, r.y(), w - skip + 2, r.height()), Qt.AlignmentFlag.AlignVCenter,
               p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, math.ceil(w - skip) + 1))


def island_rest(n, p, w, h):
    """The closed island with nothing going on, at w wide now: the owner's resting choice in its middle, or, as the pointer comes (Notch._hov), the
    pet at its left, the session and its folder (else Monday's own line), and the owner's app logos, as the classic bar has them."""
    face, k, o = n.closed_face(), n._hov.value, p.opacity()
    if face == "busy":
        return
    pw = bubbles_at(n, w, h)[1]
    x0, x1 = (EAR, pw - EAR) if n.hanging() else (0.0, pw)
    words = n.rest_words() if face != "pet" else None
    if words and k < 1:
        p.setOpacity(o * (1 - k))
        paint_rest(p, QRectF(x0 + 8, 0, x1 - x0 - 16, h), words)
    pet = n._closed_pet(w, h) if k else None
    if pet is not None:
        p.setOpacity(o * k)
        a, b = pet.right() + 8, n.paint_logos(p, x1 - (10 if n.watched_by() else 0), h) - 8
        if b - a > 24:
            p.setPen(QColor(TEXT_2))
            p.setFont(font(11.5, 500))
            p.drawText(QRectF(a, 0, b - a, h), Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(n.bar_words() or n.shown[2], Qt.TextElideMode.ElideMiddle, int(b - a)))
    p.setOpacity(o)


# the start's greeting, after Coucou 0.9.1's (MIT): streaks of light from the pet, a ring of dots, a halo from gold to blue; our own numbers inside its ranges
_RND = random.Random(7)
STREAKS = [(_RND.uniform(0, 0.35), _RND.uniform(0, math.tau), _RND.uniform(400, 700), _RND.uniform(6, 22), _RND.uniform(1, 1.5), _RND.uniform(0.25, 0.8))
           for _ in range(70)]
RING = [(_RND.uniform(-0.11, 0.11), _RND.uniform(0.7, 1.6), _RND.uniform(0.45, 1)) for _ in range(90)]
GOLD, GLOW_BLUE = QColor(232, 195, 154), QColor(59, 158, 255)


def seg(t, a, b):
    return min(1.0, max(0.0, (t - a) / (b - a)))


def paint_greeting(p, cx, cy, hw, t, k, streaks, dots, tint_at, end):
    """t seconds into it, round the pet's middle, hw half its width; every length times k. Over by `end`."""
    strength = (1 - (1 - seg(t, 0.3, 0.7)) ** 2) * (1 - seg(t, end - 0.3, end))
    colour = K.mix(GOLD, GLOW_BLUE, seg(t, tint_at, tint_at + 0.3))
    o = p.opacity()
    p.setPen(Qt.PenStyle.NoPen)
    for r, a in ((hw * 2.6, 0.18), (hw * 4.2, 0.07)):
        g = QRadialGradient(QPointF(cx, cy), r)
        g.setColorAt(0, K.alpha(colour, a * strength))
        g.setColorAt(1, K.alpha(colour, 0.0))
        p.setBrush(g)
        p.drawEllipse(QPointF(cx, cy), r, r)
    for t0, at, speed, length, width, a in STREAKS[:streaks] if t < 0.55 else ():
        if t > t0:
            d, c, s = hw + speed * k * (t - t0), math.cos(at), math.sin(at)
            p.setPen(QPen(K.alpha(GOLD, a * (1 - seg(t, 0.4, 0.55))), width))
            p.drawLine(QPointF(cx + c * d, cy + s * d), QPointF(cx + c * (d + length * k), cy + s * (d + length * k)))
    u = seg(t, 0.45, 1.8)
    if 0 < u < 1:
        rx = (14 + 366 * (1 - (1 - u) ** 3)) * k
        p.setPen(Qt.PenStyle.NoPen)
        for i, (off, size, a) in enumerate(RING[:dots]):
            at = math.tau * i / dots + off
            p.setBrush(K.alpha(GOLD, a * (1 - u)))
            p.drawEllipse(QPointF(cx + math.cos(at) * rx, cy + math.sin(at) * rx * 0.34), size, size)
    p.setOpacity(o)


CTL, CTL_IN, CTL_GAP = 22, 10, 6


def controls(n, x1, h):
    """The buttons at the closed notch's right end, inside x1: Drop these words and Send now while it hears the owner, Stop while a MOM records. Where
    the painter draws them and where the mouse finds them are these same places."""
    return {k: QRectF(x1 - CTL_IN - CTL - i * (CTL + CTL_GAP), (h - CTL) / 2, CTL, CTL) for i, k in enumerate(n.control_names())}


def closed_right(n, x1, h, end):
    """(the buttons, where what is left of them ends): `end` without any; clear of the red light when both are there (Notch.share_light_x)."""
    ctl = controls(n, x1, h)
    return ctl, min(r.x() for r in ctl.values()) - (20 if n.light_beside() else 8) if ctl else end


def paint_mini(n, p, w, h):
    """The small strip (Notch.mini; 2026-12-23): the red light, who watches or what is recorded, and a phone's Stop; or what rings. Its shell is the
    notch's own outline."""
    from .minutes import clock
    st, ctl, ear = n.state, n.controls(w, h), EAR if n.mode == "island" and n.hanging() else 0
    at = QPointF(ear + 14, h / 2)
    if n.watched_by():
        paint_red(n, p, at)
    else:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(TINT["alert"]))
        p.drawEllipse(at, 4, 4)
    p.setPen(QColor(TEXT))
    p.setFont(font(11.5, 600))
    fm, x = p.fontMetrics(), at.x() + 12
    room = (min(r.x() for r in ctl.values()) - 6 if ctl else w - ear - 12) - x
    if st.ringing():
        name, tail = f"{st.ring[0].capitalize()}: {st.ring[1]}", ""
    elif st.phones:  # (the name is what gives way, never what it does)
        name, tail = st.phones[0]["name"] if len(st.phones) == 1 else f"{len(st.phones)} phones", " watching"
    else:
        name, tail = "Screen shared" if st.sharing else f"MOM {clock((st.meeting or {}).get('seconds') or 0)}", ""
    p.drawText(QRectF(x, 0, room, h), Qt.AlignmentFlag.AlignVCenter, fm.elidedText(name, Qt.TextElideMode.ElideRight, int(room) - fm.horizontalAdvance(tail)) + tail)
    paint_controls(n, p, ctl)


def paint_controls(n, p, ctl):
    for k, r in ctl.items():
        over, armed = n._ctl_over == k, k == "stop" and n.stop_armed()
        p.save()
        if k == "stop" and n._minutes_busy and not n._stops_phone():
            p.setOpacity(p.opacity() * 0.4)
        if n._ctl == k and over and not K.reduced_motion():
            p.translate(r.center())
            p.scale(n.PRESS, n.PRESS)
            p.translate(-r.center())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#FFFFFF") if k == "send" else QColor(TINT["meeting"]) if armed else K.alpha("#FFFFFF", 0.24 if over else 0.16))
        p.drawEllipse(r)
        c = r.center()
        if k == "stop":
            p.setBrush(QColor("#FFFFFF"))
            p.drawRoundedRect(QRectF(c.x() - 4, c.y() - 4, 8, 8), 2, 2)
        else:
            p.setPen(QPen(QColor("#000000" if k == "send" else "#FFFFFF"), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.setBrush(Qt.BrushStyle.NoBrush)
            lines = ([(-4.2, 0.3), (-1.2, 3.2), (4.2, -3.0)],) if k == "send" else ([(-3.5, -3.5), (3.5, 3.5)], [(-3.5, 3.5), (3.5, -3.5)])
            for pts in lines:
                p.drawPolyline([QPointF(c.x() + x, c.y() + y) for x, y in pts])
        p.restore()


def island_face(n, p, w, h):
    """What the closed island's pill says, on its own width at rest: with something going on, its words at the left of Monday's own pet
    (Notch._paint_closed_pet) and its time, or the bars, at the right; each grows in its place as the resting pill opens (_face_pop)."""
    st = n.shown[0]
    busy = st not in ("idle", "listening", "asleep") and not getattr(n, "booting", False)
    x0, x1 = (EAR, w - EAR) if n.hanging() else (0.0, w)  # (the body between the flared corners)
    if busy:
        k, mid = h - 6, (x0 + x1) / 2  # (the pet's width, its middle)
        grow = 0.5 + 0.5 * n._face_k() if n._face_pop else 1.0

        def slot(a, b):
            p.save()
            p.translate((a + b) / 2, h / 2)
            p.scale(grow, grow)
            p.translate(-(a + b) / 2, -h / 2)
        slot(x0, mid - k / 2)
        if st in ("meeting", "watched"):
            paint_red(n, p, QPointF(x0 + 16, h / 2))
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(tint(n))
            p.drawEllipse(QPointF(x0 + 16, h / 2), 4, 4)
        paint_words(n, p, QRectF(x0 + 26, 0, mid - k / 2 - 8 - (x0 + 26), h))
        p.restore()
        slot(mid + k / 2, x1)
        ctl, end = closed_right(n, x1, h, x1 - (28 if n.light_beside() else 14))  # (left of the red light: share_light_x)
        right = "Stop?" if n.stop_armed() else "" if st == "watched" else elapsed(n)
        if right:
            f = font(12, 600) if st == "meeting" else font(13, 500)
            f.setFeature(QFont.Tag("tnum"), 1)  # (every digit as wide: the clock stands still)
            p.setPen(QColor("#E8E9EC" if st == "meeting" else TEXT_2))
            p.setFont(f)
            p.drawText(QRectF(mid + k / 2 + 8, 0, (end if ctl else x1 - 14) - (mid + k / 2 + 8), h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       right)
        elif has_bars(n):
            paint_bars(n, p, end, h / 2)
        paint_controls(n, p, ctl)
        p.restore()


# -- a cover's colour ----------------------------------------------------------------------------------------------------------------------
_COVER_TINT = {}


def cover_tint(pix):
    """A cover's own colour (its average, a little brighter), once per picture."""
    if pix is None or pix.isNull():
        return None
    k = pix.cacheKey()
    if k not in _COVER_TINT:
        c = pix.toImage().scaled(1, 1, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation).pixelColor(0, 0)
        _COVER_TINT[k] = mix(c, "#ffffff", 0.12)
    return _COVER_TINT[k]


# -- the limits notch: its closed bar --------------------------------------------------------------------------------------------------
def heat_colour(pct):
    return QColor(HEAT.get(U.heat(pct) or "ok"))


def paint_logo(n, p, r, key):
    """An AI's own mark (the owner's choice of 2026-10-26: "Keep app logos"): its program's icon when it is on this PC, Claude Code's own
    mascot, else its Lucide outline on its colour (K.app_mark: the one registry every look draws from, 2026-10-30; an initial on a colour
    until then)."""
    logo_of(n, key).draw(p, r, 1.0, "idle")


def logo_of(n, key):
    """The mark of a provider of limits (usage.NAMES' keys) in every look: K.app_mark, in its colour here."""
    return K.app_mark(key, color=LOGO_COLOURS.get(key, "#9AA0A6"))


def limits_right(n, w, b):
    """(where the limits notch's % begins at its right end, whether an old reading still has room to say so)."""
    pw = QFontMetricsF(font(13.5, 700)).horizontalAdvance(f"{b[2]}%")
    return w - 16 - pw - 8


def paint_limits(n, p, w, h):
    """The limits notch closed (the recording's "A nudge before you run out"): the busiest real limit's logo in its ring at the left, its
    % at the right, orange from usage.HIGH, red from usage.FULL. -> False when no card has a % (the classic face is drawn instead)."""
    b = U.busiest(getattr(n, "usage", None) or [])
    if not b:
        return False
    card, win, pct = b
    colour = heat_colour(pct)
    d = h - 8
    ring = QRectF(14, 4, d, d)
    p.setPen(QPen(QColor(TRACK), 2.4))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(ring)
    p.setPen(QPen(colour, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawArc(ring, 90 * 16, -int(360 * 16 * max(0.02, pct / 100)))
    paint_logo(n, p, ring.adjusted(d * 0.24, d * 0.24, -d * 0.24, -d * 0.24), card["key"])
    p.setPen(colour)
    f = font(13.5, 700)
    p.setFont(f)
    p.drawText(QRectF(0, 0, w - 16, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, f"{pct}%")
    right = limits_right(n, w, b)
    ctl, right = closed_right(n, right + CTL_IN, h, right)
    if ctl:
        paint_controls(n, p, ctl)
    elif card["status"] == "stale" and right > ring.right() + 70:  # an old reading says so even closed: a faint "last known" by the %
        p.setPen(QColor(TEXT_3))
        p.setFont(font(10.5, 500))
        lw = QFontMetricsF(p.font()).horizontalAdvance("last known")
        p.drawText(QRectF(right - lw, 0, lw + 2, h), Qt.AlignmentFlag.AlignVCenter, "last known")
        right -= lw + 8
    st = n.shown[0]
    if st not in ("idle", "listening", "asleep"):  # Monday's own state between the two ends: what it does stays in sight
        left = ring.right() + 12
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(K.Dot.COLORS.get({"waiting": "wait", "working": "wait", "asked": "wait", "failed": "bad", "offline": "off",
                                            "alert": "wait", "watched": "bad"}.get(st, "ok"), K.GREEN)))
        p.drawEllipse(QPointF(left + 4, h / 2), 4, 4)
        if n.stop_armed():
            p.setPen(QColor(TEXT))
            p.setFont(font(12, 600))
            p.drawText(QRectF(left, 0, right - left, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "Stop?")
            right -= 46
        paint_words(n, p, QRectF(left + 14, 0, max(0.0, right - left - 14), h), 12.5)
    return True


# -- the limits notch: Home's cards ----------------------------------------------------------------------------------------------------
def card_height(c, expanded=False):
    rows = len(c["windows"])
    body = rows * ROW_H if rows else 58  # (no number: its note, up to three lines)
    extra = (18 if c.get("note") and rows else 0) + (36 if expanded else 0)
    return int(CARD_TOP + body + extra + CARD_FOOT)


class UsageCard(QFrame):
    """One AI's limits (the recording's card): its logo, name, plan and how old the reading is; each window's name, %, bar and reset; or,
    with no number to give, what its source is and why there is none. A click opens its details (the source, when it was read), a right
    click moves or hides it (Mode 3's own layout)."""
    toggled = Signal(str)
    menu = Signal(str, object)

    def __init__(self, notch, c, expanded=False):
        super().__init__()
        self.n, self.c, self.expanded = notch, c, expanded
        self.setFixedHeight(card_height(c, expanded))
        self.setMinimumWidth(200)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAccessibleName(self.spoken())

    def spoken(self, now=None):
        c = self.c
        parts = [c["name"], c.get("plan") or "", U.STATUS[c["status"]][0]]
        for w in c["windows"]:
            parts.append(f"{w['name']}: {U.value_words(w)}, {U.reset_words(w.get('resets_at'), now)}")
        if c.get("note"):
            parts.append(c["note"])
        if c.get("at"):
            parts.append(f"read {U.age_words(c, now)}")
        return ". ".join(x for x in parts if x)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.toggled.emit(self.c["key"])
        elif e.button() == Qt.MouseButton.RightButton:
            self.menu.emit(self.c["key"], e.globalPosition().toPoint())

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            return self.toggled.emit(self.c["key"])
        super().keyPressEvent(e)

    def paintEvent(self, _e):
        from .qtisland import h24
        c, now = self.c, time.time()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(CARD_BG))
        p.drawRoundedRect(r, CARD_R, CARD_R)
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(K.FOCUS), 2))
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), CARD_R - 1, CARD_R - 1)
        w = self.width()
        paint_logo(self.n, p, QRectF(12, 11, 18, 18), c["key"])
        # the top right first: how old the reading is (anything but "up to date" in its own words and colour); the name and the plan take
        # the room left of it, cut with "…" when long (2026-10-30: long words ran under each other; the card's tip has them whole)
        dot = U.STATUS[c["status"]][1]
        right = U.age_words(c, now) if c["status"] in ("ok",) and c.get("at") else U.STATUS[c["status"]][0] + \
            (f" · {U.age_words(c, now)}" if c["status"] == "stale" and c.get("at") else "")
        fr = font(11, 500)
        room = w - 12 - QFontMetricsF(fr).horizontalAdvance(right) - 10  # (the right edge of what the left may use)
        f = font(13.5, 700)
        p.setFont(f)
        p.setPen(QColor(TEXT))
        name = QFontMetricsF(f).elidedText(c["name"], Qt.TextElideMode.ElideRight, max(30.0, room - 38))
        nw = QFontMetricsF(f).horizontalAdvance(name)
        p.drawText(QRectF(38, 8, nw + 2, 24), Qt.AlignmentFlag.AlignVCenter, name)
        x = 38 + nw + 8
        fb = font(10.5, 600)
        if c.get("plan") and room - x > 30:
            plan = QFontMetricsF(fb).elidedText(c["plan"], Qt.TextElideMode.ElideRight, room - x - 12)
            bw = QFontMetricsF(fb).horizontalAdvance(plan) + 12
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(BADGE_BG))
            p.drawRoundedRect(QRectF(x, 12, bw, 16), 8, 8)
            p.setPen(QColor(TEXT_2))
            p.setFont(fb)
            p.drawText(QRectF(x, 12, bw, 16), Qt.AlignmentFlag.AlignCenter, plan)
        p.setFont(fr)
        p.setPen(QColor({"ok": TEXT_3, "wait": K.AMBER, "bad": K.RED, "off": TEXT_3}[dot]))
        p.drawText(QRectF(0, 8, w - 12, 24), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, right)
        y = CARD_TOP
        for win in c["windows"]:
            pct = U.percent(win)
            value = f"{pct}%" if pct is not None and not win.get("count") else U.value_words(win)
            fv = font(12.5, 700)
            vw = QFontMetricsF(fv).horizontalAdvance(value)  # (the value first: the window's name takes the room left of it)
            p.setFont(font(12, 500))
            p.setPen(QColor(TEXT_2))
            p.drawText(QRectF(12, y, max(20.0, w - 24 - vw - 10), 16), Qt.AlignmentFlag.AlignVCenter,
                       QFontMetricsF(p.font()).elidedText(win["name"], Qt.TextElideMode.ElideRight, max(20.0, w - 24 - vw - 10)))
            p.setFont(fv)
            p.setPen(heat_colour(pct) if pct is not None else QColor(TEXT_2))
            p.drawText(QRectF(12, y, w - 24, 16), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, value)
            bar = QRectF(12, y + 19, w - 24, 4)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(TRACK))
            p.drawRoundedRect(bar, 2, 2)
            if pct is not None:
                p.setBrush(heat_colour(pct))
                p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(4.0, bar.width() * pct / 100), bar.height()), 2, 2)
            p.setFont(font(11, 400))
            p.setPen(QColor(TEXT_3))
            p.drawText(QRectF(12, y + 25, w - 24, 16), Qt.AlignmentFlag.AlignVCenter, U.reset_words(win.get("resets_at"), now, h24()))
            y += ROW_H
        note = c.get("note") or ""
        if not c["windows"]:  # no number to give: what the source is, and why
            p.setFont(font(11.5, 400))
            p.setPen(QColor(TEXT_2))
            p.drawText(QRectF(12, y - 2, w - 24, 56), Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, note or U.STATUS[c["status"]][0])
            y += 58
        elif note:
            p.setFont(font(11, 400))
            p.setPen(QColor(TEXT_3))
            p.drawText(QRectF(12, y - 2, w - 24, 16), Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(note, Qt.TextElideMode.ElideRight, int(w - 24)))
            y += 18
        if self.expanded:
            p.setFont(font(11, 400))
            p.setPen(QColor(TEXT_3))
            read = f"asked {U.clock(c['read_at'], h24())}" if c.get("read_at") else ""
            said = f" · it said so {U.age_words(c, now)}" if c.get("at") and c["status"] != "ok" else ""
            p.drawText(QRectF(12, y, w - 24, 16), Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(f"Source: {c.get('source') or 'none'}", Qt.TextElideMode.ElideRight, int(w - 24)))
            p.drawText(QRectF(12, y + 16, w - 24, 16), Qt.AlignmentFlag.AlignVCenter, f"{U.STATUS[c['status']][0]} · {read}{said}")
        p.end()


class LimitsView(QWidget):
    """Home of the limits notch: a head (when they were read, Refresh) and a card per AI, two to a row (more scroll); the same cards the
    notch reads for every look (Notch.usage). The owner's order and hidden cards are Mode 3's own layout (island.ui "limits")."""

    def __init__(self, notch):
        super().__init__()
        self.n, self.expanded, self._drawn = notch, set(), None
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        head = QHBoxLayout()
        head.setContentsMargins(4, 0, 0, 0)
        head.setSpacing(8)
        self.title = K.label("AI limits", 13, 700)
        head.addWidget(self.title)
        self.when = K.label("", 11.5, 400, TEXT_3)
        head.addWidget(self.when)
        head.addStretch(1)
        self.hidden_btn = K.label("", 11.5, 500, TEXT_2)
        self.hidden_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hidden_btn.mousePressEvent = lambda e: self._hidden_menu(e.globalPosition().toPoint())
        head.addWidget(self.hidden_btn)
        self.refresh_btn = IconButton("refresh", "Read every AI's limits again now", size=26)
        self.refresh_btn.clicked.connect(lambda: self.n.read_usage(force=True))
        head.addWidget(self.refresh_btn)
        v.addLayout(head)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setAccessibleName("Your AIs' limits")
        self.inner = QWidget()
        self.grid = QGridLayout(self.inner)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(8)
        self.scroll.setWidget(self.inner)
        v.addWidget(self.scroll, 1)
        self.empty = QLabel("")
        self.empty.setFont(font(12, 400))
        self.empty.setStyleSheet(f"color: {TEXT_2}; background: transparent;")
        self.empty.setWordWrap(True)
        v.addWidget(self.empty)

    def cards(self):
        return U.arrange(getattr(self.n, "usage", None) or [], self.n.ui["limits"])

    def rows_h(self):
        cs = self.cards()
        hs = [max(card_height(a, a["key"] in self.expanded), card_height(b, b["key"] in self.expanded) if b else 0)
              for a, b in ((cs[i], cs[i + 1] if i + 1 < len(cs) else None) for i in range(0, len(cs), 2))]
        return sum(hs) + 8 * max(0, len(hs) - 1)

    def height_for(self):
        return LIMITS_HEAD_H + 8 + (min(LIMITS_MAX_H, self.rows_h()) if self.cards() else 40)

    def fill(self):
        cs = self.cards()
        reading = getattr(self.n, "usage", None) is None
        hidden = [k for k in self.n.ui["limits"]["hidden"] if any(c["key"] == k for c in getattr(self.n, "usage", None) or [])]
        self.hidden_btn.setText(f"{len(hidden)} hidden ▾" if hidden else "")
        self.hidden_btn.setAccessibleName(f"{len(hidden)} hidden: click to show one" if hidden else "")
        read_at = max((c.get("read_at") or 0 for c in cs), default=0)
        from .qtisland import h24
        self.when.setText("Reading…" if reading else f"read {U.clock(read_at, h24())}" if read_at else "")
        key = (tuple((c["key"], c["status"], c.get("at"), c.get("read_at"), str(c["windows"]), c.get("note")) for c in cs),
               tuple(sorted(self.expanded)))
        self.empty.setVisible(not cs)
        self.empty.setText("Reading your AIs' limits…" if reading else "No AI of yours is set up for Monday to read: add a key in "
                           "Settings → Integrations, or sign in to Claude Code or Codex.")
        if key == self._drawn:
            for card in self.inner.findChildren(UsageCard):
                card.update()  # (the ages and resets move on)
            return
        self._drawn = key
        while self.grid.count():
            it = self.grid.takeAt(0)
            if it.widget():  # (hidden now: deleteLater frees it only after this turn of the event loop)
                it.widget().hide()
                it.widget().deleteLater()
        for i, c in enumerate(cs):
            card = UsageCard(self.n, c, c["key"] in self.expanded)
            card.toggled.connect(self._toggle)
            card.menu.connect(self._card_menu)
            self.grid.addWidget(card, i // 2, i % 2, Qt.AlignmentFlag.AlignTop)
            card.show()  # (a layout shows a new child only on the next turn of the event loop)
        self.grid.setRowStretch(max(1, (len(cs) + 1) // 2), 1)
        self.scroll.setFixedHeight(min(LIMITS_MAX_H, self.rows_h()) if cs else 0)

    def _toggle(self, key):
        self.expanded ^= {key}
        self._drawn = None
        self.fill()
        self.n.limits_resized()

    def _card_menu(self, key, at):
        """A card's right click: move it earlier or later, or hide it (Mode 3's own layout, kept in data/desktop.json)."""
        keys = [c["key"] for c in self.cards()]
        m = QMenu(self)
        i = keys.index(key) if key in keys else -1
        if i > 0:
            m.addAction("Move earlier", lambda: self.n.limits_layout(move=(key, -1)))
        if 0 <= i < len(keys) - 1:
            m.addAction("Move later", lambda: self.n.limits_layout(move=(key, 1)))
        m.addAction(f"Hide {U.NAMES.get(key, key)}", lambda: self.n.limits_layout(hide=key))
        self.n.menu_open = True
        m.exec(at)
        self.n.menu_open = False

    def _hidden_menu(self, at):
        m = QMenu(self)
        for k in self.n.ui["limits"]["hidden"]:
            m.addAction(f"Show {U.NAMES.get(k, k)}", lambda k_=k: self.n.limits_layout(show=k_))
        if not m.isEmpty():
            self.n.menu_open = True
            m.exec(at)
            self.n.menu_open = False


# -- the island's own tabs and pages (the fidelity pass, 2026-10-29: "the ui doesnt match ... make it exactly same"; one row on top,
#    Coucou's, since 2026-12-02) ------------------------------------------------------------------------------------------------------------
ISLAND_TABS = (("home", "home", "Home"), ("ai", "sparkles", "AI"), ("music", "music", "Music"), ("chat", "chat", "Chat"),
               ("focus", "timer", "Focus"), ("drop", "inbox", "Tray"), ("clip", "clipboard", "Clipboard"), ("note", "note", "Note"), ("minutes", "mic", "MOM"))
LIMITS_TABS = (("home", "stats", "AI limits"), ("music", "music", "Music"), ("chat", "chat", "Chat"), ("focus", "timer", "Focus"),
               ("drop", "inbox", "Tray"), ("clip", "clipboard", "Clipboard"), ("note", "note", "Note"), ("minutes", "mic", "MOM"))  # the limits look's top row
CHIPS = (("explain", "Explain", "Explain this, briefly:"), ("spell", "Check spelling", "Check the spelling and grammar of this and give it back "
         "corrected:"), ("translate", "Translate", "Translate this into English:"), ("summarize", "Summarize", "Summarize this:"))  # the island's Chat
TAB_OF_VIEW = {"home": "home", "agent": "ai", "music": "music", "chat": "chat", "focus": "focus", "drop": "drop", "clip": "clip",
               "note": "note", "minutes": "minutes"}
TABS_H = 30
TAB_W, TAB_GAP = 34, 4
PILL_TAB = (30, 5)          # the island's tabs: Coucou 0.9.1's 30 x 22 capsules, 5 apart
NARROW_TAB_W, NARROW_TAB_GAP = 16, 2
PAGE_H = 150      # the island's Music and Focus pages


def mmss(s):
    s = max(0, int(round(s)))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


class IslandTabs(QWidget):
    """The row of pages over a look's views: icons only (MOM's has its name at every width), Settings, the sound and the fold at the right.
    pill: the floating island's (Coucou 0.9.1's header, MIT, the owner's choice of 2026-12-02): the page showing in a neutral capsule, and at
    the right the state's dot and the clock where they fit, the plan pill, ⋯ (the notch's menu), and Done instead of those while the widgets
    are being arranged. Without: the limits look's, the one showing on a round light. AI is the session on the AI tile, else Monday's chat."""

    def __init__(self, notch, tabs, pill=False):
        super().__init__()
        from . import qtisland as Q
        self.n, self._hover, self.tabs, self.pill = notch, None, tabs, pill
        self._lit = {k: K.Hover(self, 150) for k, _i, _n in tabs}  # each tab's icon brightens over 150 ms under the mouse (2026-11-03)
        self._was, self._last, self._cur = {}, {}, None  # where each tab was drawn, and how lit, before the change of page; last; the page
        self._slide = QVariantAnimation(self)  # ...and the tabs glide from there to rects()
        self._slide.setDuration(300)
        self._slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.setStartValue(0.0)
        self._slide.setEndValue(1.0)
        self._slide.valueChanged.connect(lambda _v: self.update())
        self.buttons = {k: _TabTarget(self, k) for k, _i, _n in tabs}  # real focusable buttons over the painted tabs, for keyboard and UIA
        self.setFixedHeight(TABS_H)
        self.setMouseTracking(True)
        self.setAccessibleName("The notch's pages: " + ", ".join(name for _k, _i, name in tabs))
        self.plan = K.Chip("", "plan", dot=Q.PLAN_GREEN, parent=self)  # (the island's only: Notch._plan_pill fills it)
        self.plan.clicked = self.n.show_plan
        self.plan_on = False
        self.plan.hide()
        self.done = Q.Lime("Done", "Done arranging your widgets", height=24, width=62, parent=self)
        self.done.clicked.connect(lambda: self.n.grid.edit(False))
        self.done.hide()
        self.pin = IconButton("pin", "Let the notch close by itself", size=26, lit=True, parent=self, bare=pill)  # (only while it is kept open: Notch.pin)
        self.pin.clicked.connect(lambda: self.n.pin(False))
        self.pin.hide()
        self.gear = IconButton("gear", "The notch's settings", size=26, parent=self, bare=pill)
        self.gear.clicked.connect(lambda: self.n.show_view("settings"))
        self.sound = IconButton("volume", "Sounds: on or off", size=26, parent=self, bare=pill)
        self.sound.clicked.connect(lambda: self.n.set_pref("sounds", not self.n.p["sounds"]))
        # the classic look's ⌃ in these looks too (the owner, 2026-11-01: "the upward arrow should have in all the UIs in the notch"): it folds
        # the whole notch to its line, as there (Notch.collapse_all)
        self.fold = IconButton("collapse", "Fold the notch to its line", size=26, parent=self, bare=pill)
        self.fold.clicked.connect(self.n.collapse_all)
        self.more = None
        if pill:
            self.more = IconButton("more", "The notch's menu", size=26, parent=self, bare=True)
            self.more.clicked.connect(lambda: self.n._context(self.more.mapToGlobal(QPoint(self.more.width() // 2, self.more.height()))))

    def current(self):
        return TAB_OF_VIEW.get(self.n.view)

    def _words(self, key, name):
        if key == "chat":
            return "Hide Chat" if self.n.view == "chat" else "Show Chat"
        return "MOM: the minutes of a meeting" if key == "minutes" else name

    def sync_buttons(self):
        rects = self.rects()
        cur = self.current()
        for key, _icon, name in self.tabs:
            button = self.buttons[key]
            button.setGeometry(rects[key].toRect())
            words = self._words(key, name)
            button.setAccessibleName(words)
            button.setToolTip(words)
            button.setChecked(key == cur)

    def _left(self):
        """Where the controls at the right begin: the pin while there is one, else the gear."""
        return (self.gear if self.pin.isHidden() else self.pin).x()

    def _tab_metrics(self):
        """(a tab's width, the gap): the full row, MOM's name included, kept clear of the controls at the right on narrower displays too (the
        clock and the plan pill go first: clock_at, fit)."""
        tab_w, gap = PILL_TAB if self.pill else (TAB_W, TAB_GAP)
        named = QFontMetricsF(font(12.5, 650)).horizontalAdvance("MOM") + 10
        room = self._left() - 4 - 4  # (the row's 4 px left inset, and 4 before the controls)
        if len(self.tabs) * (tab_w + gap) - gap + named > room:
            gap = NARROW_TAB_GAP
            tab_w = max(NARROW_TAB_W, min(tab_w, (room - named - gap * (len(self.tabs) - 1)) / len(self.tabs)))
        return tab_w, gap

    def rects(self):
        """Each tab's place: an icon's width, and MOM's wide enough for its name too."""
        out, x = {}, 4.0
        f = font(12.5, 650)
        tab_w, gap = self._tab_metrics()
        for key, _icon, name in self.tabs:
            w = tab_w + (QFontMetricsF(f).horizontalAdvance(name) + 10 if key == "minutes" else 0)
            out[key] = QRectF(x, 2, w, self.height() - 4)
            x += w + gap
        return out

    def room(self):
        """(left, right) of what is free between the tabs and the gear, 8 px clear of both."""
        return max(r.right() for r in self.rects().values()) + 8, self._left() - 8

    def fit(self):
        """The plan pill where it fits, right before the gear (the clock gives way to it: clock_at); neither while Done stands there."""
        a, b = self.room()
        w = self.plan.sizeHint().width()
        self.plan.setGeometry(round(b - w), (self.height() - self.plan.height()) // 2, w, self.plan.height())
        self.plan.setVisible(self.pill and self.plan_on and self.done.isHidden() and b - w >= a)
        self.update()

    def clock_at(self, now=None):
        """(the clock's rect with its dot, its words), the longest that fits left of the plan pill; None where none does."""
        if not self.pill or not self.done.isHidden():
            return None
        from .qtisland import h24
        hm, ap, day, _part = I.clock_words(now or datetime.now(), h24())
        hm = f"{hm} {ap}".strip()
        a, b = self.room()
        if not self.plan.isHidden():
            b = self.plan.x() - 10
        for words in (f"{day} {hm}", hm):
            w = QFontMetricsF(font(12, 400)).horizontalAdvance(words) + 12
            if b - w >= a:
                return QRectF(b - w, 0, w, self.height()), words
        return None

    def drawn(self):
        """What is painted of each tab now: {key: (its rect, how much it is the page showing, 0..1)}, on its way to rects() after a change of
        page. The real buttons (_TabTarget) are at rects() at once: a click never waits for the glide."""
        cur = self.current()
        if cur != self._cur:
            if self._last and self.isVisible() and not K.reduced_motion():
                self._was = self._last
                self._slide.start()
            self._cur = cur
        t = float(self._slide.currentValue()) if self._slide.state() == QVariantAnimation.State.Running else 1.0
        self._last = {}
        for k, r in self.rects().items():
            on = 1.0 if k == cur else 0.0
            was, won = self._was.get(k, (r, on)) if t < 1.0 else (r, on)
            self._last[k] = (QRectF(was.x() + (r.x() - was.x()) * t, r.y(), was.width() + (r.width() - was.width()) * t, r.height()),
                             won + (on - won) * t)
        return self._last

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.place()

    def place(self):
        x = self.width() - 2
        for b in filter(None, (self.more, self.fold, self.sound, self.gear, None if self.pin.isHidden() else self.pin)):  # (from the right edge)
            x -= b.width()
            b.move(x, (self.height() - b.height()) // 2)
            x -= 4 if self.width() >= 360 else 0
        self.done.move(self._left() - self.done.width() - 8, (self.height() - self.done.height()) // 2)
        self.sync_buttons()
        self.fit()

    def paintEvent(self, _e):
        self.sound.icon_name = "volume" if self.n.p["sounds"] else "mute"
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cur = self.current()
        tab_w, _gap = self._tab_metrics()
        drawn = self.drawn()
        for key, icon_name, name in self.tabs:
            r, on = drawn[key]
            if key == "chat" and cur == "chat":
                icon_name = "eye_off"
            lit = self._lit[key].value
            p.setPen(Qt.PenStyle.NoPen)
            cap = r.adjusted(0, 2, 0, -2) if self.pill else r  # (Coucou's capsule, 22 tall in the tab's own height, which takes the click)
            if lit and key != cur:  # the pointer's: a faint capsule under the tab
                p.setBrush(K.alpha("#FFFFFF", 0.07 * lit))
                p.drawRoundedRect(cap, cap.height() / 2, cap.height() / 2)
            if on and not self.pill:  # the limits look's row: the page showing on a round light (the recording's)
                p.setBrush(K.alpha("#FFFFFF", 0.14 * on))
                radius = min(13, max(1, tab_w / 2 - 1))
                p.drawEllipse(QPointF(r.left() + tab_w / 2, r.center().y()), radius, radius)
            elif on:  # the page showing: a neutral capsule, as in Coucou
                p.setBrush(K.alpha("#1D1F23", on))
                p.drawRoundedRect(cap, cap.height() / 2, cap.height() / 2)
            colour = mix(mix(TEXT_2, TEXT, lit), TEXT, on)
            px = K.ICON_PX  # (drawn as a vector at the tab's own place, never a pixmap: crisp at every scale, one stroke with the rest)
            K.paint_icon(p, icon_name, QRectF(round(r.left() + (tab_w - px) / 2), round(r.center().y() - px / 2), px, px), colour)
            if key == "minutes" and (getattr(self.n, "minutes", None) or {}).get("on"):  # MOM recording: a red light on its tab
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(K.Dot.COLORS["bad"]))
                p.drawEllipse(QPointF(r.left() + tab_w / 2 + px / 2, r.center().y() - px / 2), 3, 3)
            if key == "minutes":  # (its name at every width)
                p.setPen(colour)
                p.setFont(font(12.5, 650))
                p.drawText(QRectF(r.left() + tab_w - 4, r.top(), 200, r.height()), Qt.AlignmentFlag.AlignVCenter, name)
        if c := self.clock_at():  # Monday's state, as a dot, and the time
            r, words = c
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(tint(self.n))
            p.drawEllipse(QPointF(r.left() + 3, r.center().y()), 3, 3)
            p.setPen(QColor(TEXT_2))
            p.setFont(font(12, 400))
            p.drawText(r.adjusted(12, 0, 2, 0), Qt.AlignmentFlag.AlignVCenter, words)
        p.end()

    def key_at(self, pos):
        return next((k for k, r in self.rects().items() if r.contains(pos)), None)

    def mouseMoveEvent(self, e):
        k = self.key_at(e.position())
        self._hover_to(k)
        c = self.clock_at()
        d = datetime.now()
        self.setToolTip(self._words(k, dict((a, c) for a, _b, c in self.tabs).get(k, "")) if k else
                        f"{I.WEEKDAYS[d.weekday()]} {d.day} {I.MONTHS[d.month - 1]} {d.year}" if c and c[0].contains(e.position()) else "")

    def _hover_to(self, key):
        if key == self._hover:
            return
        for old, on in ((self._hover, False), (key, True)):
            if old in self._lit:
                self._lit[old].go(on)
        self._hover = key
        self.update()

    def leaveEvent(self, e):
        self._hover_to(None)
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        k = self.key_at(e.position()) if e.button() == Qt.MouseButton.LeftButton else None
        if not k:
            return e.ignore()  # (anywhere else: the notch's own, a drag moves it)
        self.go(k)

    def go(self, key):
        if key == "ai":
            return self.n.ai_tap()
        if key == "chat":
            return self.n.toggle_chat()
        self.n.show_view(key)


class _TabTarget(QAbstractButton):
    """A screen-reader and keyboard target over IslandTabs' painted button."""

    def __init__(self, owner, key):
        super().__init__(owner)
        self.owner, self.key = owner, key
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.clicked.connect(lambda _=False: owner.go(key))

    def enterEvent(self, e):
        self.owner._hover_to(self.key)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.owner._hover_to(None)
        super().leaveEvent(e)

    def paintEvent(self, _e):
        if not self.hasFocus():
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#F2A24C"), 1.5))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5), 10, 10)
        p.end()


SEEK_S, WHEEL_SEEK_S = 10, 5  # the Music page's back / ahead buttons; one wheel notch over it (up: ahead, down: back)
SEEK_SEND_MS = 250            # a burst of notches or taps goes to the player as one move, this long after the last


class MusicView(QWidget):
    """The island's Music page (the recording's player): the cover, the track and its artist, its bars while it plays, where in the track
    it is (when the player says), back / play-pause / forward (Windows' own media session, each checked after: media.control), and the
    player it plays in; the card tinted by the cover. Nothing playing, or no way to read it here: said as such. Since 2026-11-03 the bar is
    the owner's: a click or a drag moves within the track, the wheel over the page scrubs, back / ahead SEEK_S s beside play (media.seek);
    each control is on only when the player tells Windows it allows it (`can`)."""
    H = PAGE_H

    def __init__(self, notch):
        super().__init__()
        from . import qtisland as Q
        self.n = notch
        self.setFixedHeight(self.H)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 12)
        v.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(14)
        self.cover = Q.Cover(64, 12)
        top.addWidget(self.cover, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.title = K.Elided("", 17, 700)
        self.artist = K.Elided("", 13, 400, TEXT_2)
        col.addWidget(self.title)
        col.addWidget(self.artist)
        col.addStretch(1)
        top.addLayout(col, 1)
        top.addSpacing(40)  # (its bars, painted)
        v.addLayout(top)
        v.addSpacing(18)  # (where in the track it is, painted)
        row = QHBoxLayout()
        row.setSpacing(14)
        row.addStretch(1)
        self.shuf = IconButton("shuffle", "Shuffle", size=26)  # (only with a player that lets Windows change it: most pages don't)
        self.shuf.clicked.connect(lambda: self.n.media_control("shuffle"))
        self.shuf.hide()
        self.back = IconButton("back", "Previous track", size=30)
        self.back.clicked.connect(lambda: self.n.media_control("previous"))
        self.rew = IconButton("rewind", f"Back {SEEK_S} seconds", size=26)
        self.rew.clicked.connect(lambda: self.seek_by(-SEEK_S))
        self.play = IconButton("play", "Play or pause", size=34)
        self.play.clicked.connect(lambda: self.n.media_control("toggle"))
        self.ff = IconButton("fast_forward", f"Ahead {SEEK_S} seconds", size=26)
        self.ff.clicked.connect(lambda: self.seek_by(SEEK_S))
        self.fwd = IconButton("forward", "Next track", size=30)
        self.fwd.clicked.connect(lambda: self.n.media_control("next"))
        for b in (self.shuf, self.back, self.rew, self.play, self.ff, self.fwd):
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        self.app = K.label("", 11.5, 600, TEXT_2)
        self.app.setParent(self)
        self.app.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.vol = K.slider(0, "The player's volume", 44)  # its own level in Windows' mixer, only while Windows gives one (core/mixer.py)
        self.vol.setParent(self)
        self.vol.wheelEvent = lambda e: (QSlider.wheelEvent(self.vol, e), e.accept())  # (never the track's)
        self.vol.valueChanged.connect(self._vol_moved)
        self.vol.hide()
        self._vol_t = QTimer(self)
        self._vol_t.setSingleShot(True)
        self._vol_t.setInterval(SEEK_SEND_MS)
        self._vol_t.timeout.connect(lambda: self.n.media.set_volume(self.vol.value() / 100))
        self.drag, self.hover, self._wheel = None, False, 0  # the part of the track dragged or scrolled to; the mouse on the bar; wheel left over
        self._hover = K.Hover(self, 120)
        self.setMouseTracking(True)
        self._send = QTimer(self)
        self._send.setSingleShot(True)
        self._send.setInterval(SEEK_SEND_MS)
        self._send.timeout.connect(self._send_drag)

    def fill(self):
        m = self.n.media
        title, line, playing = I.music_words(m.now, m.ok is not False)
        self.title.set(title)
        self.artist.set(line if m.ok is not None else "Reading what plays…")
        self.cover.set(m.cover if m.now else None)
        on = playing is not None and not m.busy
        can = (m.now or {}).get("can") or {}  # what the player allows (Windows' session says it; a reading without it: as before)
        self.play.setEnabled(on)
        self.shuf.setVisible(bool(can.get("shuffle")))
        self.shuf.setEnabled(on)
        self.shuf.set_lit(bool((m.now or {}).get("shuffle")))
        self.shuf.setAccessibleName(f"Shuffle: {'on' if self.shuf.lit else 'off'}")
        self.shuf.setToolTip(self.shuf.accessibleName())
        self.back.setEnabled(on and can.get("previous", True))
        self.fwd.setEnabled(on and can.get("next", True))
        for b in (self.rew, self.ff):
            b.setEnabled(on and m.pos is not None and can.get("seek", True))
        self.play.icon_name = "pause" if playing else "play"
        self.play.update()
        self.app.setText((m.now or {}).get("name") or (m.now or {}).get("app") or "")
        self.setAccessibleName(f"Music: {title}. {line}")
        self._show_vol()
        self.update()

    def _show_vol(self):
        v = self.n.media.vol if self.n.media.now else None
        self.vol.setVisible(v is not None)
        if v is None:
            return
        if not (self.vol.isSliderDown() or self._vol_t.isActive()):  # (the owner's own move is never taken back under their hand)
            self.vol.blockSignals(True)
            self.vol.setValue(round(v[0] * 100))
            self.vol.blockSignals(False)
        words = f"Volume of {self.n.media.now.get('name') or 'the player'}: {self.vol.value()}%" + (" (all its tabs)" if v[1] else "")
        self.vol.setToolTip(words)
        self.vol.setAccessibleName(words)

    def _vol_moved(self, _v):
        """A drag, the wheel or an arrow key: to the player at most every SEEK_SEND_MS; then what Windows says is shown."""
        if not self._vol_t.isActive():
            self._vol_t.start()
        self._show_vol()

    def tick(self):
        self.update()

    # where in the track: the bar is the owner's (a click or a drag on it, the wheel over the page, the ± SEEK_S buttons)
    BAR_Y = 92

    def bar_rect(self):
        return QRectF(60, self.BAR_Y - 1.5, self.width() - 129, 3)

    def seekable(self):
        m = self.n.media
        return bool(m.now and m.pos and (m.now.get("can") or {}).get("seek", True))

    def _part_at(self, pos, loose=False):
        """Where on the bar a point is, 0..1; None off it (a band 12 px above and below counts; loose: anywhere across, for a drag on)."""
        if not self.seekable():
            return None
        b = self.bar_rect()
        if not loose and not (b.top() - 12 <= pos.y() <= b.bottom() + 12 and b.left() - 8 <= pos.x() <= b.right() + 8):
            return None
        return max(0.0, min(1.0, (pos.x() - b.left()) / max(1.0, b.width())))

    def seek_by(self, seconds):
        """A button's or the wheel's step from where the bar shows; a burst of steps goes to the player as one move (_send)."""
        if not self.seekable():
            return
        length = self.n.media.pos[1]
        part = self.drag if self.drag is not None else self.n.media.part()
        if length <= 0 or part is None:
            return
        self.drag = max(0.0, min(1.0, (part * length + seconds) / length))
        self._send.start()
        self.update()

    def _send_drag(self):
        """The asked position to the player, once its last control has come back (else asked again shortly)."""
        if self.drag is None:
            return
        if not self.n.media.pos:
            self.drag = None
            return self.update()
        if self.n.media.busy:
            return self._send.start()
        want, self.drag = self.drag * self.n.media.pos[1], None
        self.n.media_control({"to": want})
        self.update()

    def mousePressEvent(self, e):
        part = self._part_at(e.position()) if e.button() == Qt.MouseButton.LeftButton else None
        if part is None:
            return super().mousePressEvent(e)
        self._send.stop()
        self.drag = part
        self.update()

    def mouseMoveEvent(self, e):
        if self.drag is not None and e.buttons() & Qt.MouseButton.LeftButton:
            self.drag = self._part_at(e.position(), loose=True)
            return self.update()
        over = self._part_at(e.position()) is not None
        if over != self.hover:
            self.hover = over
            self._hover.go(over)
            self.setCursor(Qt.CursorShape.PointingHandCursor if over else Qt.CursorShape.ArrowCursor)
            self.update()
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self.drag is not None and e.button() == Qt.MouseButton.LeftButton:
            self._send.stop()
            self._send_drag()
        super().mouseReleaseEvent(e)

    def leaveEvent(self, e):
        if self.hover:
            self.hover = False
            self._hover.go(False)
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        super().leaveEvent(e)

    def wheelEvent(self, e):
        """The wheel (or a touchpad) over the page scrubs: a notch is WHEEL_SEEK_S seconds, up ahead, down back (a touchpad's small
        steps add up to notches). With nothing to move within, the wheel is the notch's as before."""
        if not self.seekable():
            return e.ignore()
        self._wheel += e.angleDelta().y()
        notches = int(self._wheel / 120)
        if notches:
            self._wheel -= notches * 120
            self.seek_by(notches * WHEEL_SEEK_S)
        e.accept()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.app.setGeometry(self.width() - 136, self.height() - 40, 120, 26)
        self.vol.setGeometry(37, self.height() - 38, 44, 22)

    def paintEvent(self, _e):
        m = self.n.media
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        tint = cover_tint(m.cover) if m.now else None
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0.0, QColor("#0E0F11"))
        g.setColorAt(1.0, mix("#0E0F11", tint, 0.55) if tint else QColor("#141618"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.drawRoundedRect(r, CARD_R, CARD_R)
        playing = bool(m.now and m.now.get("status") == "playing")
        if playing:  # its bars, moving (the recording's), in its cover's colour
            col = tint or QColor(I.WIDGETS["music"][1])
            p.setBrush(col)
            t = self.n.clock()
            for i in range(5):
                bh = 6 + 12 * abs(math.sin(t * 2.7 + i * 1.1))
                p.drawRoundedRect(QRectF(r.right() - 56 + i * 7, 32 - bh / 2, 4, bh), 1.6, 1.6)
        if not self.vol.isHidden():
            K.paint_icon(p, "volume", QRectF(16, self.height() - 35, 16, 16), TEXT_2)
        part = m.part() if m.now else None
        y = self.BAR_Y
        if part is not None and m.pos:  # where in the track it is: the time gone, the bar, the time left (only when the player says)
            length = m.pos[1]
            if self.drag is not None:  # the owner moving it: the bar and the times follow the mouse or the wheel
                part = self.drag
            p.setFont(font(11, 500))
            p.setPen(QColor(TEXT_2))
            p.drawText(QRectF(16, y - 8, 40, 16), Qt.AlignmentFlag.AlignVCenter, mmss(part * length))
            p.drawText(QRectF(r.right() - 60, y - 8, 44, 16), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       "-" + mmss(length - part * length))
            on = 0.0 if not self.seekable() else 1.0 if self.drag is not None else self._hover.value
            bar = self.bar_rect().adjusted(0, -on / 2, 0, on / 2)  # (a px thicker and in the cover's colour under the mouse: Coucou 0.9.1's, MIT)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(K.alpha("#FFFFFF", 0.18))
            p.drawRoundedRect(bar, 2, 2)
            p.setBrush(mix(TEXT, mix(tint, "#FFFFFF", 0.45), on) if tint else QColor(TEXT))
            p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(3.0, bar.width() * part), bar.height()), 2, 2)
            if on:  # the knob while the mouse is on the bar or moving it
                p.setBrush(K.alpha("#F5F6F8", on))
                p.drawEllipse(QPointF(bar.left() + bar.width() * part, bar.center().y()), 5.0, 5.0)
        p.end()


class FocusView(QWidget):
    """The island's Focus page (the recording's timer), the same Pomodoro timer as the Focus widget (island.focus_*, kept in
    data/desktop.json, a break after each): ready, Reset, the minutes picked in their field (the step before and after it faint), Start, and
    5 / 15 / 25 / 50 min; running or paused, Stop, +5 min, Pause or Go on, the time left big and when it will be done. Under it focus mode's own
    switch (2026-11-18): the apps it blocks, Choose apps."""
    H = 168

    def __init__(self, notch):
        super().__init__()
        self.n = notch
        self.setFixedHeight(self.H)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 12)
        v.setSpacing(10)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.reset = K.Button("Reset", "glass", icon_name="undo", height=34, weight=500, name="Back to a pomodoro ready to start")
        self.reset.clicked.connect(self.n.focus_reset)
        self.stop = K.Button("Stop", "glass", height=34, weight=500, name="Stop this pomodoro")
        self.stop.clicked.connect(self.n.focus_reset)
        self.more = K.Button("+ 5 min", "glass", height=34, weight=500, name="Five more minutes")
        self.more.clicked.connect(self.n.focus_more)
        self.field = _Minutes(self)
        self.big = K.label("", 30, 750)
        self.big.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.go = K.Button("Start", "light", height=34, name="Start the pomodoro")
        self.go.clicked.connect(self.n.focus_tap)
        for w in (self.reset, self.stop, self.more):
            row.addWidget(w)
        row.addWidget(self.field, 1)
        row.addWidget(self.big, 1)
        row.addWidget(self.go)
        v.addLayout(row)
        low = QHBoxLayout()
        low.setSpacing(8)
        self.lengths = K.Segmented([(str(s), f"{s // 60} min") for s in I.LENGTHS], str(I.FOCUS_S), "A pomodoro's length")
        self.lengths.changed.connect(lambda val: self.n.focus_length(int(val)))
        low.addWidget(self.lengths)
        low.addStretch(1)
        self.when = K.label("", 12.5, 500, TEXT_2)
        low.addWidget(self.when)
        v.addLayout(low)
        mode = QHBoxLayout()  # focus mode (island.block_state): its switch, what it blocks, Choose apps
        mode.setSpacing(10)
        self.block = K.Toggle("Focus mode: block the apps chosen")
        self.block.toggled.connect(self.n.focus_block)
        mode.addWidget(self.block)
        mode.addWidget(K.label("Focus mode", 13, 650))
        self.block_line = K.label("", 12.5, 500, TEXT_2)
        mode.addWidget(self.block_line, 1)
        self.choose = K.Button("Choose apps", "glass", height=30, weight=500, name="Choose the apps focus mode blocks")
        self.choose.clicked.connect(lambda: self.n.focus_block_choose())
        mode.addWidget(self.choose)
        v.addLayout(mode)
        v.addStretch(1)

    def fill(self):
        f = self.n.island.get("focus")
        st = I.focus_now(f)
        ph, brk = st["phase"], st["kind"] != "focus"
        live = ph in ("running", "paused")
        self.reset.setVisible(not live)
        self.field.setVisible(not live)
        self.stop.setVisible(live)
        self.more.setVisible(live)
        self.big.setVisible(live)
        self.big.setText(mmss(st["left"]))
        self.go.setText({"running": "Pause", "paused": "Go on"}.get(ph, "Skip the break" if brk else "Start"))
        self.go.icon_name = {"running": "pause", "paused": "play"}.get(ph, "forward" if brk else "play")  # (Lucide's, not typed signs)
        self.go.setAccessibleName(self.go.text())
        self.go.updateGeometry()
        self.lengths.set_value(str(int((f or {}).get("length") or I.FOCUS_S)))
        self.field.minutes = int(st["total"] // 60) if not live else int(st["left"] // 60)
        self.field.update()
        end = time.time() + st["left"] if ph != "paused" else None
        from .qtisland import h24
        self.when.setText((("Break" if brk else "Done") + f" at {U.clock(end, h24())}") if end else "Paused")
        b = I.block_state(self.n.island.get("block"))
        self.block.set_quiet(b["on"])
        self.block_line.setText(I.block_words(b))
        self.setAccessibleName(f"Focus: {mmss(st['left'])} {('a break' if brk else 'a pomodoro')}, {ph}. {self.when.text()}")

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#0E0F11"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), CARD_R, CARD_R)
        p.end()


class FocusShield(QWidget):
    """Focus mode's gray over one window of a blocked app (island.blocking): put just over that window in Windows' own order of windows (under
    whatever is over it), so the app shows grayed and a click lands here, not in it. A click says focus mode is on and offers to stop it; Back
    to work minimizes the app. Nothing is closed or killed. ponytail: a gray, not a lock: keys still reach the app if it holds the keyboard."""

    def __init__(self, notch):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.n, self.target, self.app = notch, 0, ""
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAccessibleName("Focus mode is on")
        self._top = False
        out = QVBoxLayout(self)
        out.setSizeConstraint(QVBoxLayout.SizeConstraint.SetNoConstraint)  # (as small as the window it covers)
        out.addStretch(1)
        card = self.card = QFrame()
        card.setObjectName("focusCard")
        card.setStyleSheet(f"#focusCard {{ background: {K.CARD}; border: 1px solid {K.EDGE}; border-radius: 16px; }}")
        card.setFixedWidth(380)
        v = QVBoxLayout(card)
        v.setContentsMargins(22, 18, 22, 16)
        v.setSpacing(8)
        v.addWidget(K.label("Focus mode is on", 16, 700))
        self.say = K.label("", 13, 400, TEXT_2, wrap=True)
        v.addWidget(self.say)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        back = K.Button("Back to work", "secondary", height=32, name="Minimize this app and go back to work")
        back.clicked.connect(self.back_to_work)
        self.stop = K.Button("Stop focus mode", "light", height=32, name="Stop focus mode: every app can be used again")
        self.stop.clicked.connect(lambda: self.n.focus_block(False))
        row.addWidget(back)
        row.addWidget(self.stop)
        v.addLayout(row)
        mid = QHBoxLayout()
        mid.addStretch(1)
        mid.addWidget(card)
        mid.addStretch(1)
        out.addLayout(mid)
        out.addStretch(1)

    def cover(self, hwnd, name):
        """Over this window, just above it (whatever is over it stays over this too), its size as seen on screen (DWM's bounds, its shadow out)."""
        import ctypes
        from ctypes import wintypes
        u, d = _win32()
        if self.app != name or self.target != hwnd:
            self.say.setText(f"{name} is blocked while you focus.")
        self.target, self.app = hwnd, name
        r = wintypes.RECT()
        if d.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:  # DWMWA_EXTENDED_FRAME_BOUNDS
            u.GetWindowRect(hwnd, ctypes.byref(r))
        me = int(self.winId())  # (its window made, not shown yet)
        first = not self.isVisible()
        if first:
            self.setWindowOpacity(0.0)  # (placed before it is seen: never a flash where Qt would first put it)
            self.show()
        top = bool(u.GetWindowLongW(hwnd, -20) & 0x8)  # WS_EX_TOPMOST: a picture-in-picture, a player kept on top
        above = u.GetWindow(hwnd, 3) or 0  # GW_HWNDPREV: the window just over it
        flags = 0x0010 | 0x0040  # SWP_NOACTIVATE | SWP_SHOWWINDOW
        if self._top and not top:  # (it covered a window kept on top before: back among the others first)
            u.SetWindowPos(me, -2, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)  # HWND_NOTOPMOST, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
        if top:
            above = -1  # HWND_TOPMOST: over a window kept on top, on top too
        elif above == me:
            flags |= 0x0004  # SWP_NOZORDER: already just over it
        elif above and u.GetWindowLongW(above, -20) & 0x8:  # (a window kept on top is over it: under that one is the top of the rest)
            above = 0  # HWND_TOP
        self._top = top
        u.SetWindowPos(me, above, r.left, r.top, r.right - r.left, r.bottom - r.top, flags)
        dpr = self.devicePixelRatioF() or 1.0
        self.card.setVisible((r.right - r.left) / dpr >= 420 and (r.bottom - r.top) / dpr >= 170)  # (a small window: the gray alone)
        if first:
            self.setWindowOpacity(1.0)

    def back_to_work(self):
        u, _ = _win32()
        u.ShowWindowAsync(self.target, 6)  # SW_MINIMIZE (async: a hung app can't hang the notch)
        self.hide()

    def mousePressEvent(self, e):  # a click on the gray: what focus mode means, and how to stop it
        self.say.setText(f"You can't use {self.app} while focus mode is on. Stop focus mode to use it, or go back to work.")
        self.stop.setFocus()
        e.accept()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(24, 26, 29, 214))  # (grayed: the app is still there under it, dimmed)
        p.end()


_W32 = []


def _win32():
    """user32 and dwmapi with their handle arguments typed (a 64-bit window handle passed as a plain int overflows)."""
    if not _W32:
        import ctypes
        from ctypes import wintypes
        u, d = ctypes.WinDLL("user32"), ctypes.WinDLL("dwmapi")
        u.GetWindow.argtypes, u.GetWindow.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
        u.GetWindowLongW.argtypes, u.GetWindowLongW.restype = [wintypes.HWND, ctypes.c_int], ctypes.c_long
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.IsIconic.argtypes = [wintypes.HWND]
        u.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        d.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        _W32.extend((u, d))
    return _W32[0], _W32[1]


class AppPicker(QDialog):
    """Focus mode's apps: the ones open now and the ones chosen before, each with its switch, and Add a program… for one that isn't open."""

    def __init__(self, chosen, open_now):
        super().__init__(None, Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("Apps focus mode blocks")
        self.setAccessibleName("Apps focus mode blocks")
        self.setMinimumWidth(420)
        self.setStyleSheet(f"QDialog {{ background: {K.CARD}; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(10)
        lay.addWidget(K.label("Apps focus mode blocks", 15, 700))
        lay.addWidget(K.label("While focus mode is on, these are grayed over and can't be used until you stop it.", 13, 400, TEXT_2, wrap=True))
        holder = QWidget()
        self.rows = QVBoxLayout(holder)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(4)
        self.rows.addStretch(1)
        box = QScrollArea()
        box.setWidget(holder)
        box.setWidgetResizable(True)
        box.setFrameShape(QFrame.Shape.NoFrame)
        box.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        box.setMinimumHeight(220)
        box.setAccessibleName("The apps: switch on the ones to block")
        lay.addWidget(box, 1)
        self.switches = {}
        keys = {a["key"] for a in chosen}
        for a in sorted({**{x["key"]: x for x in open_now}, **{x["key"]: x for x in chosen}}.values(), key=lambda x: x["name"].lower()):
            self._row(a, a["key"] in keys)
        row = QHBoxLayout()
        add = K.Button("Add a program…", "secondary", height=32, name="Choose a program that isn't open")
        add.clicked.connect(self._add)
        row.addWidget(add)
        row.addStretch(1)
        no, yes = K.Button("Cancel", "secondary", height=32), K.Button("Done", "light", height=32)
        no.clicked.connect(self.reject)
        yes.clicked.connect(self.accept)
        row.addWidget(no)
        row.addWidget(yes)
        lay.addLayout(row)

    def _row(self, a, on):
        if a["key"] in self.switches:
            self.switches[a["key"]][1].setChecked(True)
            return
        r = QHBoxLayout()
        r.addWidget(K.label(a["name"], 13.5, 500), 1)
        t = K.Toggle(f"Block {a['name']}", on)
        r.addWidget(t)
        self.rows.insertLayout(self.rows.count() - 1, r)
        self.switches[a["key"]] = (a, t)

    def _add(self):
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, "A program focus mode blocks", "C:/Program Files", "Programs (*.exe)")
        a = I.app_of(path.replace("\\", "/").rsplit("/", 1)[-1]) if path else None
        if a:
            self._row(a, True)

    def apps(self):
        return [a for a, t in self.switches.values() if t.isChecked()]


class _Minutes(QWidget):
    """The Focus page's field: the length picked, "0 hr  25 min", the step before and after it faint above and below (the recording's
    wheel); the lengths under it pick it."""

    def __init__(self, parent):
        super().__init__(parent)
        self.minutes = 25
        self.setFixedHeight(56)
        self.setMinimumWidth(180)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        full = QRectF(self.rect())
        r = QRectF(0.5, full.height() / 2 - 20, full.width() - 1, 40)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#1B1D20"))
        p.drawRoundedRect(r, 10, 10)
        h, m = divmod(self.minutes, 60)
        p.setFont(font(12, 600))
        p.setPen(K.alpha(TEXT_2, 0.35))  # (the wheel's step before and after, faint above and below)
        for dy, val in ((-1, (m - 1) % 60), (1, (m + 1) % 60)):
            p.drawText(QRectF(r.width() * 0.78 - 40, r.center().y() + dy * 24 - 8, 38, 16), Qt.AlignmentFlag.AlignRight
                       | Qt.AlignmentFlag.AlignVCenter, str(val))
        for x, value, unit in ((r.width() * 0.32, h, "hr"), (r.width() * 0.78, m, "min")):
            p.setPen(QColor(TEXT))
            p.setFont(font(19, 700))
            vw = QFontMetricsF(p.font()).horizontalAdvance(str(value))
            p.drawText(QRectF(x - vw - 2, r.top(), vw + 2, r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, str(value))
            p.setPen(QColor(TEXT_2))
            p.setFont(font(13, 500))
            p.drawText(QRectF(x + 4, r.top(), 40, r.height()), Qt.AlignmentFlag.AlignVCenter, unit)
        p.end()
