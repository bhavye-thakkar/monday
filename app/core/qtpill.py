"""Captions under the notch (2026-12-03, General's "Captions under the notch", off until the owner turns it on; the idea and the measures are
Coucou 0.9.1's, MIT): what Monday heard the owner say to it, and what it answers out loud, in words, over the screen.

Only real words: the ear's after Monday's name (or with the talk key), and the voice's own while it speaks. Nothing is stored. It takes no click and
never the keyboard. Windows keeps it out of every picture, recording and shared screen; where Windows can't, it is not shown at all. Nor while the
notch is open (Chat has the words), a MOM records, Monday watches the shared screen, the PC is locked, or over a full-screen app.

And the bar at the bottom of the screen (General's "Bar at the bottom", off until the owner picks a side): small at rest, wide with the pointer near
it: Monday, Talk, MOM; the words being heard (drop, send), a MOM's clock and Stop, or the bars while Monday works. Every press is an action the notch
already has; it answers no approval, it opens the notch at it. Never over a full-screen app, gone while the PC is locked.

    python -m core.qtpill --check     self-check with stand-ins, off screen
"""
from __future__ import annotations

import os
import sys
import time

from . import qtkit as K  # (puts PySide6 on the path first)
from . import qtlooks as L
from .notch import HEARD_S
from .qtisland import fit_lines
from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

WIDE, PAD_X, PAD_Y, GAP, UNDER, RADIUS = 440, 14, 9, 3, 6, 16
HEARD, ANSWER = "#9A9EA8", "#F2F3F5"
HEARD_LINES, ANSWER_LINES = 2, 4
GONE_S, FADE_MS, LOOK_MS = 2.0, 200, 200  # gone this long after the last word or the end of the voice; its fades; how often it looks while it is up
WIN_W, WIN_H, FOOT, SIDE = 200, 60, 8, 24  # the bar's window; how far its foot is above the taskbar, and from the screen's side
REST, TALL, TOOLS, HEARS, BUSY, MOM, MOM_LONG = (44, 8), 34, 150, 158, 118, 136, 152  # the bar at rest; its height open; its widths: the buttons, hearing, at work, a MOM (from an hour)
NEAR, GRACE_S, GROW_MS, SLOW_MS, MOVE_MS = 14, 0.25, 360, 250, 33
GROWS = QEasingCurve(QEasingCurve.Type.BezierSpline)
GROWS.addCubicBezierSegment(QPointF(0.34, 1.36), QPointF(0.64, 1), QPointF(1, 1))


def unseen(w):
    """The window kept out of every picture, recording and shared screen (Windows 10 2004 on). False where it can't be: then it isn't shown."""
    if sys.platform != "win32":
        return False
    import ctypes
    f = ctypes.windll.user32.SetWindowDisplayAffinity
    f.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    return bool(f(int(w.winId()), 0x11))  # WDA_EXCLUDEFROMCAPTURE


def newest(text, f, width):
    """The last words said that fit HEARD_LINES lines: the START is what goes."""
    words = (text or "").split()
    keep = words[-90:]
    while True:
        out = fit_lines(("… " if len(keep) < len(words) else "") + " ".join(keep), f, width, 99)
        if out.count("\n") < HEARD_LINES or len(keep) < 2:
            return out
        keep = keep[1:]


class Caption(QWidget):
    def __init__(self, notch):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
                         | Qt.WindowType.NoDropShadowWindowHint | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, notch.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen))
        self.setAccessibleName("Captions")
        self.n, self.heard, self.said, self.at, self.lines, self.k, self.leaving, self.told = notch, "", "", 0.0, ("", ""), 1.0, False, False
        self._a = QVariantAnimation(self, duration=FADE_MS, easingCurve=QEasingCurve.Type.OutCubic)
        self._a.valueChanged.connect(self._step)
        self._a.finished.connect(lambda: self.leaving and self.drop())
        self._t = QTimer(self, interval=LOOK_MS)
        self._t.timeout.connect(self.look)
        notch.installEventFilter(self)  # it goes where the notch goes

    def kept_back(self):
        from . import computer
        n = self.n
        return not n.p["captions"] or n.opened or n.win.mom_on or n.watched_by() or n.full_screen() or computer.locked()

    def look(self, now=None):
        """What is heard and said now, from the notch's own state: at its every refresh, and by this window's clock while it is up."""
        n, st, ear, sp, now = self.n, self.n.state, self.n.win.ear, self.n.win.speaker, now or time.monotonic()
        # with the wake phrase off the ear sends the room's talk too: then only what is said with the talk key ("Yes?" is Monday's own word)
        mine = bool(ear and (ear.held or ear.ptt_sid)) or n.win.voice.get("wake", True)
        heard = st.heard if mine and st.heard != "Yes?" and now - st.heard_at < HEARD_S else ""
        said = (sp.text or "").strip() if st.speaking and sp is not None else ""
        if not (heard or said or self.isVisible()):
            return
        if self.kept_back():
            return self.drop()
        if heard and heard != self.heard:  # new words: the old answer goes
            self.heard, self.said = heard, ""
        self.said = said or self.said
        if heard or said:
            self.at = now
            self.appear()
        elif now - self.at >= GONE_S and not self.leaving:
            self.leaving = True
            self._run(0.0)

    def whole(self, text):
        """The sentence as the ear heard it in the end, in place of its live words, which can miss the last ones. Only while those are up."""
        if text and self.heard and not self.said and self.isVisible() and not self.kept_back():
            self.heard, self.at = text, time.monotonic()
            self.appear()

    def appear(self):
        f = K.font(12.5, 500)
        lines = (newest(self.heard, f, WIDE - 2 * PAD_X), fit_lines(self.said, f, WIDE - 2 * PAD_X, ANSWER_LINES))
        if lines != self.lines or not self.isVisible():
            self.lines, fm = lines, QFontMetricsF(f)
            rows = [ln for t in lines if t for ln in t.split("\n")]
            self.resize(min(WIDE, int(max(fm.horizontalAdvance(ln) for ln in rows)) + 1 + 2 * PAD_X),
                        int(len(rows) * fm.lineSpacing() + (GAP if all(lines) else 0) + 2 * PAD_Y + 0.5))
            self.place()
            self.update()
        if self.isVisible():
            if self.leaving:  # words again while it was going
                self.leaving = False
                self._run(1.0)
            return
        if not unseen(self):  # (asked before each show: Qt may have made the window anew)
            if not self.told:
                self.told = True
                self.n.win._mic_say("Captions stay off: Windows here cannot hide them from screen sharing.")
            return
        self.k, self.leaving = 0.0, False
        self._run(1.0)
        self.show()
        self._t.start()

    def drop(self):
        """Gone at once, its words with it."""
        self._a.stop()
        self._t.stop()
        self.hide()
        self.heard, self.said, self.lines, self.leaving = "", "", ("", ""), False

    def _run(self, to):
        self._a.stop()
        if K.reduced_motion():
            self._step(to)
            return self.drop() if self.leaving else None
        self._a.setStartValue(float(self.k))
        self._a.setEndValue(to)
        self._a.start()

    def _step(self, v):
        self.k = float(v)
        self.update()

    def place(self):
        """Centred under the notch, above it where there is no room below; with the notch hidden, at the top of the main screen."""
        g = self.n.frameGeometry() if self.n.isVisible() else None
        scr = (g and QGuiApplication.screenAt(g.center())) or QGuiApplication.primaryScreen()
        a = scr.availableGeometry()
        x, y = (g.center().x(), g.bottom() + 1 + UNDER) if g else (a.center().x(), a.top() + UNDER)
        if g and y + self.height() > a.bottom():
            y = g.top() - UNDER - self.height()
        self.move(max(a.left(), min(a.right() + 1 - self.width(), x - self.width() // 2)), y)

    def eventFilter(self, o, e):
        if e.type() in (QEvent.Type.Move, QEvent.Type.Resize) and self.isVisible():
            self.place()
        return False

    def event(self, e):
        if e.type() == QEvent.Type.WinIdChange and self.isVisible():
            self.hide()  # (a new window isn't hidden from capture yet: the next look asks again)
        return super().event(e)

    def paintEvent(self, _e):
        p, w, h = QPainter(self), self.width(), self.height()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(self.k)
        if not self.leaving and self.k < 1:
            p.translate(w / 2, h / 2)
            p.scale(0.8 + 0.2 * self.k, 0.8 + 0.2 * self.k)
            p.translate(-w / 2, -h / 2)
        p.setPen(QPen(K.alpha("#FFFFFF", 0.14), 1))
        p.setBrush(K.alpha("#000000", 0.94))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), RADIUS - 0.5, RADIUS - 0.5)
        f = K.font(12.5, 500)
        p.setFont(f)
        fm, y = QFontMetricsF(f), float(PAD_Y)
        for text, colour in zip(self.lines, (HEARD, ANSWER)):
            p.setPen(QColor(colour))
            for ln in text.split("\n") if text else ():
                p.drawText(QPointF(PAD_X, y + fm.ascent()), ln)
                y += fm.lineSpacing()
            y += GAP if text else 0


class Dictation(Caption):
    """The dictate key's own line, at the bottom of the screen while it listens (2026-12-20; Dotpals' dictate pill): the words as they are heard, then
    that they were typed, or why not. Only while the owner dictates: nothing of it is there otherwise."""

    def kept_back(self):
        from . import computer
        return computer.locked()

    def look(self, now=None):
        ear, now = self.n.win.ear, now or time.monotonic()
        if ear is not None and ear.dictating:
            if self.kept_back():
                return self.drop()
            self.heard, self.said, self.at = ear.words or "Dictating: speak, then pause.", "", now
            self.appear()
            self._t.start()
        elif self.isVisible() and now - self.at >= GONE_S and not self.leaving:
            self.leaving = True
            self._run(0.0)

    def told_(self, words):
        """The sentence is typed, or it couldn't be: said where the words were."""
        if not self.kept_back():
            self.heard, self.said, self.at = "", words, time.monotonic()
            self.appear()
            self._t.start()

    def place(self):
        a = QGuiApplication.primaryScreen().availableGeometry()
        up = WIN_H if self.n.p.get("bar") not in (None, "", "off") else 0  # (over the bar at the bottom, when the owner has it)
        self.move(a.center().x() - self.width() // 2, a.bottom() + 1 - FOOT - 16 - up - self.height())


class BarPill(QWidget):
    """The bar at the bottom. Its window keeps one size, see-through round the bar (a click there reaches the app under it)."""
    PRESS = 0.9

    def __init__(self, notch):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
                         | Qt.WindowType.NoDropShadowWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, notch.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen))
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips)
        self.setMouseTracking(True)
        self.setAccessibleName("Monday's bar")
        self.setFixedSize(WIN_W, WIN_H)
        self.n, self.face, self.near_at, self._hid_at, self._hid = notch, "rest", float("-inf"), float("-inf"), False
        self._ctl = self._ctl_over = None  # (the names qtlooks.paint_controls reads: the button held, the one under the pointer)
        self.size_, self._from, self._to = (float(REST[0]), float(REST[1])), REST, REST
        self._a = QVariantAnimation(self, duration=GROW_MS, easingCurve=GROWS, startValue=0.0, endValue=1.0)
        self._a.valueChanged.connect(self._step)
        self._t = QTimer(self, interval=SLOW_MS)
        self._t.timeout.connect(self.look)

    # -- what paint_controls asks of the notch
    def stop_armed(self):
        return self.n.stop_armed()

    @property
    def _minutes_busy(self):
        return self.n._minutes_busy

    def start(self):
        self._hid_at = float("-inf")
        self._t.start()
        self.look()

    def stop(self):
        self._t.stop()
        self.hide()

    def face_now(self, at, now):
        """What it shows: a MOM, the owner's words being heard, Monday at work or waiting for them, its buttons with the pointer near, else at rest."""
        st = self.n.shown[0]
        if st in ("meeting", "hearing"):
            return st
        if st in ("speaking", "working", "asked", "waiting"):
            return "busy"
        if self.pill().adjusted(-NEAR, -NEAR, NEAR, NEAR).contains(QPointF(at - self.pos())):
            self.near_at = now
        return "tools" if now - self.near_at < GRACE_S else "rest"

    def want(self):
        if self.face == "meeting":
            return MOM_LONG if ((self.n.state.meeting or {}).get("seconds") or 0) >= 3600 else MOM, TALL
        return {"hearing": (HEARS, TALL), "busy": (BUSY, TALL), "tools": (TOOLS, TALL)}.get(self.face, REST)

    def look(self, at=None, now=None):
        from . import computer
        at, now = QCursor.pos() if at is None else at, time.monotonic() if now is None else now
        if now - self._hid_at >= SLOW_MS / 1000:
            self._hid_at, self._hid = now, self.n.full_screen() or computer.locked()
        if self._hid:
            self._t.setInterval(SLOW_MS)
            return self.hide()
        was, self.face = self.face, self.face_now(at, now)
        if self.face != was or self.want() != self._to:
            self._from, self._to = self.size_, self.want()
            self._ctl = None
            self._a.stop()
            if K.reduced_motion():
                self._step(1.0)
            else:
                self._a.start()
        st, title, detail = self.n.shown
        words = f"{title}. {detail}".strip() if self.face != "tools" else "Open Monday, Talk, Start MOM"
        if self.accessibleDescription() != words:
            self.setAccessibleDescription(words)
        self._over(QPointF(at - self.pos()))
        bars = self.face in ("hearing", "busy") and st != "waiting"
        ms = MOVE_MS if bars or self._a.state() == QVariantAnimation.State.Running else SLOW_MS if self.face != "tools" else 60
        if self._t.interval() != ms:
            self._t.setInterval(ms)
        if not self.isVisible():
            self.place()
            self.show()
        elif self._area != QGuiApplication.primaryScreen().availableGeometry():
            self.place()
        self.update()

    def place(self):
        a = self._area = QGuiApplication.primaryScreen().availableGeometry()
        x = {"left": a.left() + SIDE, "right": a.right() + 1 - SIDE - WIN_W}.get(self.n.p["bar"], a.left() + (a.width() - WIN_W) // 2)
        self.move(x, a.bottom() + 1 - FOOT - WIN_H)
        self.update()

    def _step(self, v):
        self.size_ = tuple(a + (b - a) * v for a, b in zip(self._from, self._to))
        self.update()

    def pill(self):
        w, h = min(self.size_[0], WIN_W), min(self.size_[1], WIN_H)
        return QRectF({"left": 0.0, "right": WIN_W - w}.get(self.n.p["bar"], (WIN_W - w) / 2), WIN_H - h, w, h)

    def rects(self):
        """{what: where} a press works now, in the bar at its full size."""
        w, h = self.want()
        r = QRectF({"left": 0.0, "right": float(WIN_W - w)}.get(self.n.p["bar"], (WIN_W - w) / 2), WIN_H - h, w, h)
        mid = r.center().y()

        def spot(x, d):
            return QRectF(x, mid - d / 2, d, d)
        if self.face == "meeting":
            return {"stop": spot(r.right() - 6 - L.CTL, L.CTL)} if self.n.minutes.get("on") else {}
        if self.face == "hearing":  # (only a sentence Core has: nothing else could be sent or dropped)
            return {"cancel": spot(r.x() + 6, L.CTL), "send": spot(r.right() - 6 - L.CTL, L.CTL)} if self.n._ear_sid() else {}
        if self.face == "busy":
            return {"open": r}
        if self.face == "tools":
            got = {"monday": spot(r.x() + 8, 28), "mom": QRectF(r.right() - 8 - 52, mid - 14, 52, 28)}
            return {**got, "talk": spot(r.x() + 46, 28)} if self.n.win.ear is not None else got
        return {}

    def _over(self, pos):
        k = next((k for k, r in self.rects().items() if r.contains(pos)), None)
        if k != self._ctl_over:
            self._ctl_over = k
            self.setCursor(Qt.CursorShape.PointingHandCursor if k else Qt.CursorShape.ArrowCursor)
        on = self.n.win.ear is not None and self.n.win.ear.on
        tip = {"monday": "Open Monday", "talk": f"Talk: {'on' if on else 'off'}", "mom": "MOM" if self.n.minutes.get("on") else "Start MOM",
               "stop": "Press again to stop the MOM" if self.stop_armed() else "Stop the MOM", "send": "Send now", "cancel": "Drop these words",
               "open": "Open the notch"}.get(k, "")
        if self.toolTip() != tip:
            self.setToolTip(tip)

    def mousePressEvent(self, e):
        self._over(e.position())
        self._ctl = self._ctl_over if e.button() == Qt.MouseButton.LeftButton else None
        self.update()

    def mouseReleaseEvent(self, e):
        held, self._ctl = self._ctl, None
        self._over(e.position())
        if held and held == self._ctl_over and e.button() == Qt.MouseButton.LeftButton:
            self.press(held)
        self.update()

    def press(self, what):
        n = self.n
        if what in ("stop", "send", "cancel"):
            n._control(what)
        elif what == "monday":
            n.open_window("home")
        elif what == "talk":
            n.win.toggle_mic()
        elif what == "open":
            n.open("home")  # (an approval waiting is its first card)
        elif n.minutes.get("on"):  # (one records, another state covers its face: its page, where Stop is; never stopped from here)
            n.open("minutes")
        else:
            n._hotkey("mom")  # (as Ctrl+Alt+Z: its page opens, so the owner sees it record)

    def paintEvent(self, _e):
        n, r, p = self.n, self.pill(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = min(1.0, max(0.0, (r.height() - REST[1]) / (TALL - REST[1])))
        live = n.win.ear is not None and n.win.ear.on
        p.setPen(QPen(K.alpha(K.GREEN, 0.8) if live and t < 0.5 else K.alpha("#FFFFFF", 0.42 - 0.26 * t), 1.2 - 0.2 * t))
        p.setBrush(K.alpha("#000000", 0.28 + 0.66 * t))
        p.drawRoundedRect(r.adjusted(0.6, 0.6, -0.6, -0.6), r.height() / 2 - 0.6, r.height() / 2 - 0.6)
        ms = self._a.currentTime() if self._a.state() == QVariantAnimation.State.Running else GROW_MS
        k = min(1.0, max(0.0, (ms - 70) / 200))
        if self.face == "rest" or not k:
            return p.end()
        spots = self.rects()
        w, h = self.want()
        full = QRectF({"left": 0.0, "right": float(WIN_W - w)}.get(n.p["bar"], (WIN_W - w) / 2), WIN_H - h, w, h)
        c, at = full.center(), n.clock()
        p.setOpacity(k)
        p.translate(r.center())
        p.scale(0.5 + 0.5 * k, 0.5 + 0.5 * k)
        p.translate(-c)
        if self.face == "hearing":
            p.setPen(QPen(K.alpha(L.TINT["hearing"], 0.85), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(full.adjusted(0.75, 0.75, -0.75, -0.75), TALL / 2 - 0.75, TALL / 2 - 0.75)
        if self.face == "busy" and n.shown[0] == "waiting":  # (nothing moves: it waits for the owner, and says so)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(L.TINT["waiting"]))
            p.drawEllipse(QPointF(full.x() + 14, c.y()), 3.5, 3.5)
            p.setPen(QColor(K.TEXT))
            p.setFont(K.font(11.5, 600))
            words = QRectF(full.x() + 23, full.y(), full.width() - 33, TALL)
            p.drawText(words, Qt.AlignmentFlag.AlignVCenter, p.fontMetrics().elidedText(n.shown[1], Qt.TextElideMode.ElideRight, int(words.width())))
        elif self.face in ("hearing", "busy"):
            L.paint_bars(n, p, c.x() + L.BARS_W / 2, c.y())
        elif self.face == "meeting":
            m = n.state.meeting or {}
            L.paint_red(n, p, QPointF(full.x() + 18, c.y()))
            f = K.font(12, 600)
            f.setFeature(QFont.Tag("tnum"), 1)
            p.setFont(f)
            p.setPen(QColor("#E8E9EC"))
            words = "Stop?" if n.stop_armed() else "paused" if m.get("paused") else L.elapsed(n)
            p.drawText(QRectF(full.x() + 32, full.y(), full.width() - 66, TALL), Qt.AlignmentFlag.AlignVCenter, words)
        else:
            for key, s in spots.items():
                if self._ctl_over == key:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(K.alpha("#FFFFFF", 0.14))
                    p.drawRoundedRect(s, 14, 14)
            m = spots["monday"].center()
            n.art.draw(p, QRectF(m.x() - 11, m.y() - 11, 22, 22), at, n.mood)
            if "talk" in spots:
                m = spots["talk"].center()
                K.paint_icon(p, "mic", QRectF(m.x() - 8, m.y() - 8, 16, 16), K.GREEN if live else K.TEXT_2, 1.9)
            p.setFont(K.font(11.5, 600))
            p.setPen(QColor(L.TINT["meeting"] if n.minutes.get("on") else K.TEXT))
            p.drawText(spots["mom"], Qt.AlignmentFlag.AlignCenter, "MOM")
        L.paint_controls(self, p, {a: b for a, b in spots.items() if a in ("stop", "send", "cancel")})
        p.end()


def _check_dictation(check, n, locked):
    locked[0] = False
    keep, globals()["unseen"] = unseen, lambda w: True
    ear = n.win.ear
    was = getattr(ear, "dictating", False), getattr(ear, "words", "")
    d = Dictation(n)
    ear.dictating, ear.words = False, ""
    d.look()
    quiet = d.isVisible()
    ear.dictating = True
    d.look()
    first = d.heard
    ear.words = "send the plan to Asha"
    d.look()
    words, at, area = d.lines[0], d.geometry(), QGuiApplication.primaryScreen().availableGeometry()
    ear.dictating = False
    d.told_("Typed into Notepad")
    end, t = d.lines, d.at
    d.look(t + 0.5)
    still = d.isVisible() and not d.leaving
    d.look(t + GONE_S + 0.1)
    d.drop()
    ear.dictating, locked[0] = True, True
    d.look()
    check("dictation: its own line at the bottom while the key listens, the words as they come, then that they were typed; never on the lock screen",
          not quiet and first.startswith("Dictating") and words == "send the plan to Asha" and at.bottom() <= area.bottom() and at.top() > area.center().y()
          and end == ("", "Typed into Notepad") and still and not d.isVisible(), f"{quiet} {first} {words} {at} {end} {still}")
    d.deleteLater()
    locked[0], globals()["unseen"] = False, keep
    ear.dictating, ear.words = was


def _check_bar(check, n, K, locked, shut):
    from PySide6.QtTest import QTest
    did, area = [], QGuiApplication.primaryScreen().availableGeometry()
    K.reduced_motion = lambda: True
    n.shown, n.minutes, n._minutes_busy, n.mood, n.level, n._bars, n._bars_at, sid, armed = ("idle", "", ""), {}, False, "idle", None, [], 0.0, [None], [False]
    n.state.meeting, n.state.sharing, n.state.phones, n.win.ear.on = None, None, [], False
    n.art, n.clock = K.PetArt(), time.monotonic
    n._ear_sid, n.stop_armed = lambda: sid[0], lambda: armed[0]
    n._control, n.open, n.open_window, n._hotkey = (lambda k, w=w: did.append((w, k)) for w in ("control", "open", "window", "key"))
    n.win.toggle_mic = lambda: did.append(("talk", ""))
    n.p["bar"] = "middle"
    b, t = BarPill(n), [time.monotonic()]
    b.start()
    b._t.stop()
    far, near = QPoint(area.left() + 1, area.top() + 1), b.pos() + QPoint(WIN_W // 2, WIN_H - 8)

    def look(at=far, dt=1.0):
        t[0] += dt
        b.look(at, t[0])
        b.grab()
        return b.face, (round(b.pill().width()), round(b.pill().height())), sorted(b.rects()), b._t.interval()

    def click(what):
        """A press on it and let go there; one let go beside it does nothing."""
        did.clear()
        at = b.rects()[what].center().toPoint()
        QTest.mousePress(b, Qt.MouseButton.LeftButton, pos=at)
        QTest.mouseRelease(b, Qt.MouseButton.LeftButton, pos=QPoint(2, 2))
        beside = list(did)
        QTest.mouseClick(b, Qt.MouseButton.LeftButton, pos=at)
        return did[0] if len(did) == 1 and not beside else (what, list(did), beside)
    rest, tools = look(), look(near)
    does = [click(k) for k in ("monday", "talk", "mom")]
    n.minutes = {"on": True}
    does.append(click("mom"))
    n.minutes = {}
    edge = look(near - QPoint(0, 40), 0.1), look(far, 0.1), look(far, 0.3)
    check("the bar at the bottom: 44 x 8 at rest, its buttons with the pointer near, away 250 ms after it; each press is the notch's own action, once; MOM never stops one from here",
          rest == ("rest", (44, 8), [], SLOW_MS) and tools[:3] == ("tools", (150, 34), ["mom", "monday", "talk"]) and [e[0] for e in edge] == ["tools", "tools", "rest"]
          and does == [("window", "home"), ("talk", ""), ("key", "mom"), ("open", "minutes")], f"{rest} {tools} {edge} {does}")
    n.shown = ("hearing", "Hearing you", "hello")
    deaf = look()
    sid[0] = "s1"
    hears, talks = look(), [click("cancel"), click("send")]
    n.shown, n.state.meeting, n.minutes = ("meeting", "Recording MOM", "02:05"), {"seconds": 125}, {"on": True}
    mom, stop = look(), click("stop")
    n.state.meeting = {"seconds": 3700}
    hour = look()[1]
    n.shown = ("waiting", "Needs your OK", "Shut down")
    waits, opens = look(), click("open")
    check("the bar: no buttons while the sentence isn't Core's yet, then drop and send; a MOM's clock and the notch's own Stop of two presses, wider from an hour; at work or waiting, "
          "a press opens the notch, and it has no Allow of its own; only what moves is drawn fast",
          deaf[:3] == ("hearing", (158, 34), []) and hears[2] == ["cancel", "send"] and talks == [("control", "cancel"), ("control", "send")] and mom[:3] == ("meeting", (136, 34), ["stop"])
          and stop == ("control", "stop") and hour == (152, 34) and waits == ("busy", (118, 34), ["open"], SLOW_MS) and hears[3] == MOVE_MS and opens == ("open", "home"), f"{deaf} {hears} {talks} {mom} {stop} {hour} {waits} {opens}")
    n.shown, n.state.meeting, n.minutes, seen = ("idle", "", ""), None, {}, []
    for on, off in ((lambda: shut.update(full=True), lambda: shut.update(full=False)), (lambda: locked.__setitem__(0, True), lambda: locked.__setitem__(0, False))):
        on()
        look()
        seen.append(b.isVisible())
        off()
        look()
        seen.append(b.isVisible())
    places = []
    for side in ("left", "middle", "right"):
        n.p["bar"] = side
        b.place()
        r = b.pill().translated(QPointF(b.pos()))
        places.append((round(r.x() - area.x()), round(area.x() + area.width() - r.right()), round(area.y() + area.height() - r.bottom())))
    K.reduced_motion = lambda: False
    look(b.pos() + QPoint(WIN_W - 10, WIN_H - 5))
    grows = b._a.state() == QVariantAnimation.State.Running and b._t.interval() == MOVE_MS
    check("the bar: hidden over a full-screen app and while the PC is locked; 8 px above the taskbar, at its side or the middle; it grows there, at once with motion off",
          seen == [False, True, False, True] and places[0][0] == places[2][1] == SIDE and abs(places[1][0] - places[1][1]) <= 1 and {q[2] for q in places} == {FOOT} and grows,
          f"{seen} {places} {grows}")
    b.stop()


def _check():
    """Stand-ins for the notch, the ear, the voice and Windows' hiding; nothing on a screen."""
    from types import SimpleNamespace as NS

    from PySide6.QtWidgets import QApplication

    from . import computer
    app = QApplication.instance() or QApplication([])
    bad = []

    def check(name, ok, why=""):
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  ({why})"))
        bad.append(name) if not ok else None
    real = unseen, computer.locked, K.reduced_motion
    hidden, locked = [], [False]
    globals()["unseen"], computer.locked = lambda w: hidden.append(w.isVisible()) or True, lambda: locked[0]
    n = QWidget()
    n.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    n.setGeometry(200, 0, 300, 34)
    n.p, n.opened, shut = {"captions": True}, False, {"watched": False, "full": False}
    n.watched_by, n.full_screen = lambda: shut["watched"], lambda: shut["full"]
    n.state = NS(heard="", heard_at=float("-inf"), speaking=False)
    told = []
    n.win = NS(ear=NS(held=False, ptt_sid=None), speaker=NS(text=""), voice={"wake": True}, mom_on=False, _mic_say=told.append)
    n.show()
    long = " ".join(f"word{i}" for i in range(120))

    def rest():
        n.state.heard, n.state.heard_at, n.state.speaking, n.win.speaker.text = "", float("-inf"), False, ""
        c.drop()
    for still in (False, True):
        K.reduced_motion = lambda still=still: still
        c = Caption(n)
        t = 1000.0

        def say(words, at):
            n.state.heard, n.state.heard_at = words, at
            c.look(at)
        c.look(t)
        idle = c.isVisible()
        say(long, t)
        up, two, width = c.isVisible(), c.lines[0], c.width()
        check(f"what was heard: two lines at most, the START cut, never wider than {WIDE}{', reduced motion' * still}",
              not idle and up and two.count("\n") == 1 and two.startswith("…") and two.endswith("word119") and width <= WIDE and c.lines[1] == "" and hidden[0] is False,
              f"{idle} {up} {two!r} {width} {hidden[:2]}")
        n.state.heard, n.state.heard_at = "", float("-inf")
        n.state.speaking, n.win.speaker.text = True, long
        c.look(t + 1)
        four = c.lines[1]
        check(f"the answer: four lines at most, cut with …, under what was heard{', reduced motion' * still}",
              four.count("\n") == 3 and four.startswith("word0 ") and four.endswith("…") and c.lines[0] == two and c.width() <= WIDE, f"{four!r} {c.width()}")
        n.state.speaking = False
        c.look(t + 2.9)
        stays = c.isVisible() and not c.leaving
        c.look(t + 3.0)
        goes = c.leaving or not c.isVisible()
        c.drop()
        n.state.speaking = True
        c.look(t + 5)
        n.state.speaking = False
        answer = c.lines
        say("new words", t + 5.5)
        check(f"gone 2 s after the voice ends; an answer alone stands alone; new words clear the old answer{', reduced motion' * still}",
              stays and goes and answer[0] == "" and answer[1] == four and c.lines == ("new words", ""), f"{stays} {goes} {answer} {c.lines}")
        g, under = n.geometry(), c.geometry()
        n.move(260, 40)
        app.processEvents()
        moved = c.geometry()
        check(f"centred {UNDER} px under the notch, and it goes where the notch goes{', reduced motion' * still}",
              under.top() == g.bottom() + 1 + UNDER and abs(under.center().x() - g.center().x()) <= 1 and (moved.x() - under.x(), moved.y() - under.y()) == (60, 40),
              f"{g} {under} {moved}")
        n.move(200, 0)
        rest()
    seen = {}
    for name, on, off in (("opened", lambda: setattr(n, "opened", True), lambda: setattr(n, "opened", False)),
                          ("a MOM", lambda: setattr(n.win, "mom_on", True), lambda: setattr(n.win, "mom_on", False)),
                          ("watched", lambda: shut.update(watched=True), lambda: shut.update(watched=False)),
                          ("full screen", lambda: shut.update(full=True), lambda: shut.update(full=False)),
                          ("locked", lambda: locked.__setitem__(0, True), lambda: locked.__setitem__(0, False)),
                          ("turned off", lambda: n.p.update(captions=False), lambda: n.p.update(captions=True))):
        say("hello there", 2000.0)
        was = c.isVisible()
        on()
        c.look(2000.1)
        seen[name] = (was, c.isVisible(), c.lines)
        say("more words", 2000.2)
        seen[name] += (c.isVisible(),)
        off()
        rest()
    check("gone at once, its words with it, when the notch opens, a MOM records, the screen is shared, an app takes the full screen, the PC locks or it is turned off",
          all(v == (True, False, ("", ""), False) for v in seen.values()), str(seen))
    n.win.voice["wake"] = False
    say("the room talks", 3000.0)
    room = c.isVisible()
    n.win.ear.held = True
    say("said with the key", 3000.5)
    key, n.win.ear.held, n.win.voice["wake"] = c.lines[0], False, True
    rest()
    say("Yes?", 3001.0)
    check("with the wake phrase off, only what is said with the talk key; Monday's own “Yes?” is nobody's words", not room and key == "said with the key" and not c.isVisible(), f"{room} {key}")
    rest()
    globals()["unseen"] = lambda w: False
    say("private words", 4000.0)
    say("more private words", 4000.5)
    check("where Windows can't hide it from screen sharing it is never shown, and that is said once", not c.isVisible() and len(told) == 1 and "screen sharing" in told[0], str(told))
    check("it takes no click and never the keyboard; it has its name for a screen reader",
          bool(c.windowFlags() & Qt.WindowType.WindowTransparentForInput) and bool(c.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus) and c.accessibleName() == "Captions")
    globals()["unseen"] = real[0]
    c.drop()
    _check_dictation(check, n, locked)
    _check_bar(check, n, K, locked, shut)
    computer.locked, K.reduced_motion = real[1:]
    n.hide()
    print(f"qtpill: {len(bad)} failed" if bad else "qtpill: all ok")
    return not bad


if __name__ == "__main__":
    if "--check" in sys.argv:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        sys.exit(0 if _check() else 1)
    print(__doc__)
