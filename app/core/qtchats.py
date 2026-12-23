"""The AI chats page (docs/adr/0061): one search over everything discussed with the AIs (core/chats.py), as a list or as a galaxy, and one chat open
beside it. The window's page (core/qtwindow.py AiChatsScreen) holds it. Coucou's README gave the idea of a galaxy of sessions; nothing else is from there.

    python -m core.qtchats --check      self-check, off screen, on made-up chats
"""
import html
import json
import math
import re
import sys
import time

from . import qtkit as K  # (puts PySide6 on the path first)
from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QTimer, QUrl, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QGuiApplication, QImage, QPainter, QPen, QPixmap, QRadialGradient, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QBoxLayout, QDialog, QFileDialog, QFrame, QHBoxLayout, QStackedWidget, QTextBrowser, QTextEdit, QVBoxLayout, QWidget

TINTS = {"Monday": "#f5f5f4", "Claude Code": K.ORANGE, "Claude.ai": "#fca5a5", "ChatGPT": "#a3e635", "Codex": K.BLUE, "Gemini CLI": K.GREEN, "Kilo Code": "#a78bfa",
         "Kiro": "#22d3ee", "Copilot CLI": K.AMBER, "Antigravity": "#f472b6", "Cursor": "#94a3b8"}
SKY, SEARCH_MS, SETTLE_MS, HIT_PX, MARGIN = "#0b0c10", 300, 80, 10, .25
TIMES = [("0", "Any time"), ("7", "Last 7 days"), ("30", "Last 30 days"), ("365", "Last year")]


def day(t):
    return time.strftime("%d %b %Y", time.localtime(t)).lstrip("0") if t else "no date"


def about(c):
    """“Claude Code · monday · 12 Dec 2026 · 34 turns”."""
    return " · ".join(x for x in (c.get("source"), c.get("project"), day(c.get("ended")), f"{c['turns']} turn{'s' if c['turns'] != 1 else ''}" if c.get("turns") else None) if x)


class Galaxy(QWidget):
    """Every chat a star: one spiral a project, its oldest chat in the middle, its newest at the rim; the size is the talk's length, the colour the AI.
    Drag moves, the wheel zooms at the pointer, a click opens. Nothing moves by itself."""
    picked = Signal(int)

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(360)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Your AI chats as a galaxy")
        self.stars, self.clusters, self.links, self.sources, self.lit, self.over, self.chosen = [], [], {}, [], None, -1, -1
        self.view, self._drawn, self._pix, self._drag, self._sprites, self._glow = (1.0, 0.0, 0.0), None, None, None, {}, None
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(SETTLE_MS)
        self._settle.timeout.connect(self._redraw)
        self._fly = QVariantAnimation(self)
        self._fly.setDuration(350)
        self._fly.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._fly.valueChanged.connect(self._flown)

    def set(self, d):
        self.stars, self.clusters, self.sources = d.get("stars") or [], d.get("clusters") or [], d.get("sources") or []
        at = {s[0]: i for i, s in enumerate(self.stars)}
        self.links = {}
        for a, b, why in d.get("links") or []:
            if a in at and b in at:
                self.links.setdefault(at[a], []).append((at[b], why))
                self.links.setdefault(at[b], []).append((at[a], why))
        self.over = self.chosen = -1
        self.lit = None
        self._say()
        self.fit(jump=True)

    def _say(self):
        s = self.stars[self.chosen] if 0 <= self.chosen < len(self.stars) else None
        n = f"{len(self.stars)} chats in {len(self.clusters)} groups" + (f", {len(self.lit)} match" if self.lit is not None else "")
        self.setAccessibleDescription(f"{s[7]}, {self._source(s)}, {self.clusters[s[5]][0]}, {day(s[6])}" if s else n)

    def _source(self, s):
        return self.sources[s[4]] if s[4] < len(self.sources) else "AI"

    def light(self, ids):
        """The stars a search found; None: no search."""
        want = set(ids) if ids is not None else None
        self.lit = None if want is None else [i for i, s in enumerate(self.stars) if s[0] in want]
        self._say()
        self._redraw()
        self.fit(self.lit or None)

    # -- the camera: screen = world * s + (ox, oy)
    def _fitted(self, which=None):
        w, h = max(1, self.width()), max(1, self.height())
        if which:
            xs, ys = [self.stars[i][1] for i in which], [self.stars[i][2] for i in which]
            x0, x1, y0, y1 = min(xs) - 60, max(xs) + 60, min(ys) - 60, max(ys) + 60
        elif self.clusters:
            x0, x1 = min(c[1] - c[3] for c in self.clusters), max(c[1] + c[3] for c in self.clusters)
            y0, y1 = min(c[2] - c[3] for c in self.clusters), max(c[2] + c[3] for c in self.clusters)
        else:
            return 1.0, w / 2, h / 2
        s = min(w / (x1 - x0), (h - 30) / (y1 - y0), 3.0)
        return s, w / 2 - (x0 + x1) / 2 * s, h / 2 - (y0 + y1) / 2 * s

    def fit(self, which=None, jump=False):
        self._go(self._fitted(which), jump)

    def _go(self, view, jump=False):
        self._fly.stop()
        if jump or K.reduced_motion() or not self.isVisible():
            self.view = view
            return self._redraw()
        self._from, self._to = self.view, view
        self._fly.setStartValue(0.0)
        self._fly.setEndValue(1.0)
        self._fly.start()

    def _flown(self, t):
        self.view = tuple(a + (b - a) * t for a, b in zip(self._from, self._to))
        self._moved()

    def _moved(self):
        if not self._settle.isActive():  # (the sky is drawn anew at most every SETTLE_MS; between, the old picture is moved)
            self._settle.start()
        self.update()

    def zoom(self, f, x=None, y=None):
        s, ox, oy = self.view
        x, y, base = self.width() / 2 if x is None else x, self.height() / 2 if y is None else y, self._fitted()[0]
        f = min(max(s * f, base * .8), max(base * 12, 2.0)) / s
        self.view = (s * f, x - (x - ox) * f, y - (y - oy) * f)
        self._moved()

    # -- drawing
    def _sprite(self, color, px):
        k = (color, round(px * 2))
        if k not in self._sprites:
            r = self.devicePixelRatioF()
            n = math.ceil(px + 4)
            im = QImage(int(n * r), int(n * r), QImage.Format.Format_ARGB32_Premultiplied)
            im.setDevicePixelRatio(r)
            im.fill(0)
            p = QPainter(im)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            c = QColor(color)
            c.setAlphaF(.25)
            p.setBrush(c)
            p.drawEllipse(QPointF(n / 2, n / 2), px / 2 + 1.5, px / 2 + 1.5)
            p.setBrush(QColor(color))
            p.drawEllipse(QPointF(n / 2, n / 2), px / 2, px / 2)
            p.end()
            self._sprites[k] = (im, n / 2)
        return self._sprites[k]

    def _halo(self):
        if self._glow is None:
            self._glow = QImage(256, 256, QImage.Format.Format_ARGB32_Premultiplied)
            self._glow.fill(0)
            p, g = QPainter(self._glow), QRadialGradient(128, 128, 128)
            g.setColorAt(0, QColor(150, 170, 255, 38))
            g.setColorAt(1, QColor(150, 170, 255, 0))
            p.fillRect(self._glow.rect(), g)
            p.end()
        return self._glow

    def _tint(self, s):
        return TINTS.get(self._source(s), "#94a3b8")

    def _redraw(self):
        self._settle.stop()
        if not self.width() or not self.height():
            return
        r, (s, ox, oy) = self.devicePixelRatioF(), self.view
        w, h, mx, my = self.width() * (1 + 2 * MARGIN), self.height() * (1 + 2 * MARGIN), self.width() * MARGIN, self.height() * MARGIN
        self._pix = QPixmap(int(w * r), int(h * r))
        self._pix.setDevicePixelRatio(r)
        self._pix.fill(QColor(SKY))
        p = QPainter(self._pix)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        ox, oy, halo, names = ox + mx, oy + my, self._halo(), []
        for name, cx, cy, cr, n in self.clusters:
            x, y, q = cx * s + ox, cy * s + oy, cr * s * 1.25
            if x + q > 0 and x - q < w and y + q > 0 and y - q < h:
                p.drawImage(QRectF(x - q, y - q, 2 * q, 2 * q), halo)
                if cr * s > 34:
                    names.append((name, x, y - cr * s, n))
        size, lit = min(1.6, max(.55, s ** .5)), set(self.lit) if self.lit is not None else None
        for i, st in enumerate(self.stars):
            x, y = st[1] * s + ox, st[2] * s + oy
            if -12 < x < w + 12 and -12 < y < h + 12:
                im, half = self._sprite(self._tint(st), st[3] * size)
                p.setOpacity(1.0 if lit is None or i in lit else .28)
                p.drawImage(QPointF(x - half, y - half), im)
        p.setOpacity(1.0)
        f, taken = K.font(12, 600), []
        p.setFont(f)
        fm = QFontMetricsF(f)
        for name, x, y, n in names:  # (biggest first; one that would stand over another is left out)
            words = f"{fm.elidedText(name, Qt.TextElideMode.ElideRight, 180)}  {n}"
            box = QRectF(x - fm.horizontalAdvance(words) / 2 - 4, y - 16, fm.horizontalAdvance(words) + 8, 18)
            if not any(box.intersects(b) for b in taken):
                taken.append(box)
                p.setPen(QColor(K.TEXT_2))
                p.drawText(box, Qt.AlignmentFlag.AlignCenter, words)
        p.end()
        self._drawn = self.view
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor(SKY))
        s, ox, oy = self.view
        if self._pix is not None and self._drawn:
            s0, x0, y0 = self._drawn
            k, mx, my = s / s0, self.width() * MARGIN, self.height() * MARGIN
            size = self._pix.deviceIndependentSize()
            p.drawPixmap(QRectF((-mx - x0) * k + ox, (-my - y0) * k + oy, size.width() * k, size.height() * k), self._pix, QRectF(self._pix.rect()))
        at = lambda i: QPointF(self.stars[i][1] * s + ox, self.stars[i][2] * s + oy)  # noqa: E731
        for i in (self.lit or ())[:200]:
            c = QColor(self._tint(self.stars[i]))
            c.setAlphaF(.30)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawEllipse(at(i), 9, 9)
            c.setAlphaF(1)
            p.setBrush(c)
            p.drawEllipse(at(i), 4.5, 4.5)
        show = self.over if self.over >= 0 else self.chosen
        if 0 <= show < len(self.stars):
            p.setFont(K.font(10.5, 500))
            for j, why in self.links.get(show, ()):
                p.setPen(QPen(QColor(255, 255, 255, 90), 1))
                p.drawLine(at(show), at(j))
                p.setPen(QColor(K.TEXT_2))
                p.drawText((at(show) + at(j)) / 2 + QPointF(4, -3), why[:28])
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(K.TEXT), 1.5))
            p.drawEllipse(at(show), 8, 8)
            self._card(p, self.stars[show], at(show))
        self._legend(p)
        if self.hasFocus():
            p.setPen(QPen(QColor(K.ORANGE), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 10, 10)

    def _card(self, p, st, q):
        """What the star under the pointer is; the AI in words too, never by its colour alone."""
        f1, f2 = K.font(12.5, 600), K.font(11.5)
        m1, m2 = QFontMetricsF(f1), QFontMetricsF(f2)
        title, line = m1.elidedText(st[7], Qt.TextElideMode.ElideRight, 260), f"{self._source(st)} · {self.clusters[st[5]][0]} · {day(st[6])}"
        w, h = max(m1.horizontalAdvance(title), m2.horizontalAdvance(line)) + 24, 48
        x = min(max(6.0, q.x() + 14), self.width() - w - 6)
        y = q.y() + 14 if q.y() + 14 + h < self.height() else q.y() - 14 - h
        p.setPen(QPen(QColor(K.EDGE), 1))
        p.setBrush(QColor(K.CARD))
        p.drawRoundedRect(QRectF(x, y, w, h), 9, 9)
        p.setFont(f1)
        p.setPen(QColor(K.TEXT))
        p.drawText(QPointF(x + 12, y + 19), title)
        p.setFont(f2)
        p.setPen(QColor(K.TEXT_2))
        p.drawText(QPointF(x + 12, y + 37), line)

    def _legend(self, p):
        f = K.font(11.5, 500)
        fm, x, y, n = QFontMetricsF(f), 12.0, self.height() - 14.0, {}
        for st in self.stars:
            n[self._source(st)] = n.get(self._source(st), 0) + 1
        p.setFont(f)
        for name in sorted(n, key=lambda k: -n[k]):
            words = f"{name} {n[name]}"
            if x + fm.horizontalAdvance(words) + 24 > self.width():
                break
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(TINTS.get(name, "#94a3b8")))
            p.drawEllipse(QPointF(x + 4, y - 4), 4, 4)
            p.setPen(QColor(K.TEXT_2))
            p.drawText(QPointF(x + 13, y), words)
            x += fm.horizontalAdvance(words) + 30

    # -- the owner's hands
    def _hit(self, q):
        s, ox, oy = self.view
        x, y, best, d = (q.x() - ox) / s, (q.y() - oy) / s, -1, HIT_PX / s
        for i, st in enumerate(self.stars):  # ponytail: every star looked at (1.3 ms for 5,000); a grid if there are ever 20,000
            e = math.hypot(st[1] - x, st[2] - y)
            if e < d:
                best, d = i, e
        return best

    def pick(self, i):
        self.chosen = i
        self._say()
        self.update()
        if i >= 0:
            self.picked.emit(self.stars[i][0])

    def mousePressEvent(self, e):
        self._drag = (e.position(), self.view, False)

    def mouseMoveEvent(self, e):
        if self._drag and e.buttons():
            at, view, moved = self._drag
            d = e.position() - at
            if moved or abs(d.x()) + abs(d.y()) > 4:
                self._drag = (at, view, True)
                self.view = (view[0], view[1] + d.x(), view[2] + d.y())
                self._moved()
        else:
            i = self._hit(e.position())
            if i != self.over:
                self.over = i
                self.setCursor(Qt.CursorShape.PointingHandCursor if i >= 0 else Qt.CursorShape.ArrowCursor)
                self.update()

    def mouseReleaseEvent(self, e):
        d, self._drag = self._drag, None
        if d and not d[2]:
            self.pick(self._hit(e.position()))

    def mouseDoubleClickEvent(self, e):
        s, ox, oy = self.view
        x, y = (e.position().x() - ox) / s, (e.position().y() - oy) / s
        c = next((i for i, c in enumerate(self.clusters) if math.hypot(c[1] - x, c[2] - y) < c[3]), None)
        if c is not None:
            self.fit([i for i, st in enumerate(self.stars) if st[5] == c])

    def wheelEvent(self, e):
        self.zoom(1.15 ** (e.angleDelta().y() / 120), e.position().x(), e.position().y())
        e.accept()

    def leaveEvent(self, _e):
        self.over = -1
        self.update()

    def event(self, e):
        if e.type() == e.Type.ShortcutOverride and e.key() == Qt.Key.Key_Escape and self.chosen >= 0:  # (Esc is ours only while a star is chosen)
            e.accept()
        return super().event(e)

    def keyPressEvent(self, e):
        k, K_ = e.key(), Qt.Key
        way = {K_.Key_Left: (-1, 0), K_.Key_Right: (1, 0), K_.Key_Up: (0, -1), K_.Key_Down: (0, 1)}.get(k)
        if way and self.stars:
            self._step(*way)
        elif k in (K_.Key_Return, K_.Key_Enter) and self.chosen >= 0:
            self.pick(self.chosen)
        elif k == K_.Key_N and self.lit:
            at = self.lit.index(self.chosen) if self.chosen in self.lit else -1
            self._choose(self.lit[(at + (-1 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1)) % len(self.lit)])
        elif k in (K_.Key_Plus, K_.Key_Equal, K_.Key_Minus):
            self.zoom(1 / 1.25 if k == K_.Key_Minus else 1.25)
        elif k == K_.Key_0:
            self.fit()
        elif k == K_.Key_Escape and self.chosen >= 0:
            self.pick(-1)
        else:
            return super().keyPressEvent(e)

    def _choose(self, i):
        self.chosen = i
        s, (sc, ox, oy) = self.stars[i], self.view
        x, y = s[1] * sc + ox, s[2] * sc + oy
        if not (20 < x < self.width() - 20 and 20 < y < self.height() - 40):
            self._go((sc, self.width() / 2 - s[1] * sc, self.height() / 2 - s[2] * sc))
        self._say()
        self.update()

    def _step(self, dx, dy):
        """The nearest star that way; the first press: the one nearest the middle."""
        if self.chosen < 0:
            s, ox, oy = self.view
            x, y = (self.width() / 2 - ox) / s, (self.height() / 2 - oy) / s
            return self._choose(min(range(len(self.stars)), key=lambda i: math.hypot(self.stars[i][1] - x, self.stars[i][2] - y)))
        a, best, d = self.stars[self.chosen], -1, 1e18
        for i, b in enumerate(self.stars):
            along, off = (b[1] - a[1]) * dx + (b[2] - a[2]) * dy, abs((b[1] - a[1]) * dy) + abs((b[2] - a[2]) * dx)
            if along > .5 and along + 2 * off < d:
                best, d = i, along + 2 * off
        if best >= 0:
            self._choose(best)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit(self.lit or None, jump=True)


class ChatRow(QFrame):
    """A chat found: its title, whose it is and when, and the lines that hold the words."""
    opened = Signal(int, int)

    def __init__(self, c):
        super().__init__()
        self.id, self.part = c["id"], next((h["part"] for h in c.get("hits") or [] if h["who"] in ("you", "ai")), 0)
        self.setObjectName("chatrow")
        self.setStyleSheet(f"#chatrow {{ border-radius: 9px; }} #chatrow:hover {{ background: #0dffffff; }} #chatrow:focus {{ border: 1.5px solid {K.ORANGE}; }}")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"Open the chat: {c['title']}, {about(c)}")
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(2)
        v.addWidget(K.label(c["title"], 13.5, 600, wrap=True))
        row = QHBoxLayout()
        row.setSpacing(6)
        dot = K.label("●", 9, 700, TINTS.get(c["source"], K.TEXT_3))
        row.addWidget(dot)
        row.addWidget(K.label(about(c), 12, 400, K.TEXT_3), 1)
        v.addLayout(row)
        for h in c.get("hits") or []:
            if h["who"] in ("you", "ai"):
                lb = K.label("", 12.5, 400, K.TEXT_2, wrap=True)
                lb.setTextFormat(Qt.TextFormat.RichText)  # (escaped first: a chat's words are never markup)
                lb.setText(("You: " if h["who"] == "you" else "") + html.escape(h["snippet"]).replace("\x02", f"<b style='color:{K.TEXT}'>").replace("\x03", "</b>"))
                v.addWidget(lb)
        for w in self.findChildren(QWidget):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def mouseReleaseEvent(self, e):
        if self.rect().contains(e.position().toPoint()):
            self.opened.emit(self.id, self.part)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            return self.opened.emit(self.id, self.part)
        super().keyPressEvent(e)


class Reader(QFrame):
    """One chat, forty turns at a time, the words looked for lit."""

    def __init__(self, page):
        super().__init__()
        self.page, self.bridge, self.cid, self.parts, self.words = page, page.bridge, None, [], []
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        self.title, self.line = K.label("", 14, 700, wrap=True), K.label("", 12, 400, K.TEXT_3, wrap=True)
        v.addWidget(self.title)
        v.addWidget(self.line)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.b_up, self.b_down = K.Button("Earlier", "ghost", height=26), K.Button("Later", "ghost", height=26)
        self.b_copy, self.b_gone = K.Button("Copy", "ghost", height=26, name="Copy what is shown"), K.Button("Forget", "ghost", height=26, name="Take this chat out of Monday's copy")
        self.b_up.clicked.connect(lambda: self.read(f"before={self.parts[0]['id']}") if self.parts else None)
        self.b_down.clicked.connect(lambda: self.read(f"after={self.parts[-1]['id']}") if self.parts else None)
        self.b_copy.clicked.connect(lambda: QGuiApplication.clipboard().setText("\n\n".join(f"{'You' if p['who'] == 'you' else self.who}: {p['text']}" for p in self.parts)))
        self.b_gone.clicked.connect(self._forget)
        for b in (self.b_up, self.b_down, self.b_copy, self.b_gone):
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        self.text = QTextBrowser()
        self.text.setAccessibleName("The chat")
        self.text.setOpenLinks(False)
        self.text.setFrameShape(QFrame.Shape.NoFrame)
        self.text.setStyleSheet("background: transparent;")
        self.text.anchorClicked.connect(lambda u: self.open(int(u.path() or 0)))
        v.addWidget(self.text, 1)
        self.who = "AI"
        self.blank()

    def blank(self):
        self.cid, self.parts = None, []
        self.title.setText("Pick a chat to read it here")
        self.line.setText("")
        self.text.clear()
        for b in (self.b_up, self.b_down, self.b_copy, self.b_gone):
            b.hide()

    def open(self, cid, part=0, words=()):
        self.cid, self.words = cid, [w for w in words or self.words if len(w) > 1]
        self.read(f"around={part}" if part else "")

    def read(self, at=""):
        cid = self.cid
        self.bridge.get(f"/api/recall/chats/{cid}" + (f"?{at}" if at else ""), lambda d, err: self._show(d, at) if d and not err and cid == self.cid else
                        self.line.setText(f"Couldn't read it: {err}") if err else None)

    def _show(self, d, at):
        c, self.parts = d["chat"], d["parts"]
        self.who = c["source"]
        self.title.setText(c["title"])
        self.line.setText(about(c))
        esc = lambda t: html.escape(t).replace("\n", "<br>")  # noqa: E731
        out = [f"<a name='p{p['id']}'></a><p style='margin:0 0 12px 0'><span style='color:{K.TEXT if p['who'] == 'you' else TINTS.get(self.who, K.TEXT_2)}; font-weight:700'>"
               f"{'You' if p['who'] == 'you' else html.escape(self.who)}</span> <span style='color:{K.TEXT_3}'>{day(p['at'])}</span><br>{esc(p['text'])}</p>" for p in self.parts]
        if d.get("related") and d["last"]:
            out.append(f"<p style='color:{K.TEXT_3}'>Related chats</p>" + "".join(
                f"<p style='margin:0 0 4px 0'><a href='{int(r['id'])}' style='color:{K.BLUE}'>{html.escape(r['title'])}</a> <span style='color:{K.TEXT_3}'>{html.escape(r['source'])} · both: "
                f"{html.escape(r['why'])}</span></p>" for r in d["related"]))
        self.text.setHtml(f"<div style='font-size:13px; color:{K.TEXT_2}'>{''.join(out)}</div>")
        marks, fmt = [], QTextCharFormat()
        fmt.setBackground(QColor("#5a4210"))
        fmt.setForeground(QColor(K.TEXT))
        for w in self.words[:8]:
            cur = QTextCursor(self.text.document())
            while len(marks) < 300 and not (cur := self.text.document().find(w, cur)).isNull():
                m = QTextEdit.ExtraSelection()
                m.cursor, m.format = cur, fmt
                marks.append(m)
        self.text.setExtraSelections(marks)
        want = re.search(r"around=(\d+)", at)
        if want:
            self.text.scrollToAnchor(f"p{want[1]}")
        elif at.startswith("before"):
            self.text.verticalScrollBar().setValue(self.text.verticalScrollBar().maximum())
        for b, on in ((self.b_up, not d["first"]), (self.b_down, not d["last"]), (self.b_copy, True), (self.b_gone, True)):
            b.setVisible(on)

    def _forget(self):
        if K.confirm(self, "Forget this chat?", f"“{self.title.text()}” leaves Monday's copy and is never read in again. {self.who}'s own log stays where it is.", "Forget it", danger=True):
            cid = self.cid
            self.bridge.call("DELETE", f"/api/recall/chats/{cid}", None, lambda d, err: self.line.setText(str(err)) if err else (self.blank(), self.page.load()))


class Sources(QDialog):
    """Which AIs are read, whether the owner's agents may search, and the way out."""

    def __init__(self, page, st):
        super().__init__(page)
        self.setWindowTitle("What is searchable")
        self.setStyleSheet(f"QDialog {{ background: {K.CARD}; }}")
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(8)
        v.addWidget(K.label("Which AIs' chats Monday reads", 15, 700))
        self.ticks = {}
        for s in st.get("sources") or []:
            row = QHBoxLayout()
            row.setSpacing(10)
            t = self.ticks[s["name"]] = K.Tick(f"Read {s['name']}'s chats", s["on"])
            row.addWidget(t)
            row.addWidget(K.label(s["name"], 13, 600))
            row.addWidget(K.label(" · ".join(x for x in (f"{s['chats']:,} chats", f"last {day(s['last'])}" if s.get("last") else None, s.get("note")) if x) if s["chats"] else "none here",
                                  12, 400, K.TEXT_3, wrap=True), 1)
            v.addLayout(row)
        v.addWidget(K.label("Unticking one takes its chats out of the copy.", 12, 400, K.TEXT_3))
        row = QHBoxLayout()
        self.agents = K.Toggle("Let my coding agents search them", bool(st.get("agents")))
        words = QVBoxLayout()
        words.addWidget(K.label("Let my coding agents search them", 13, 600))
        words.addWidget(K.label("Claude Code, Codex and the others can then read any chat here, ChatGPT's too, and what they read goes to their AI's cloud.", 12, 400, K.TEXT_3, wrap=True))
        row.addLayout(words, 1)
        row.addWidget(self.agents)
        v.addLayout(row)
        end = QHBoxLayout()
        self.gone, no, go = K.Button("Delete the copy…", "danger"), K.Button("Cancel", "secondary"), K.Button("Save", "save")
        self.gone.clicked.connect(lambda: self.done(2))
        no.clicked.connect(self.reject)
        go.clicked.connect(self.accept)
        end.addWidget(self.gone)
        end.addStretch(1)
        end.addWidget(no)
        end.addWidget(go)
        v.addLayout(end)
        self.setMinimumWidth(560)


class ChatsPage(QWidget):
    def __init__(self, bridge):
        super().__init__()
        self.bridge, self.st, self.asked, self.got, self.galaxy_at, self.read_at = bridge, {}, 0, {}, None, 0.0
        self.setAcceptDrops(True)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)
        self.card = K.Card("Search everything you've discussed with your AIs")
        self.card.lay.addWidget(K.label("Monday reads the chats on this PC and keeps a searchable copy in its own data folder. Nothing is sent anywhere and no AI is asked. Keys and passwords "
                                        "it recognises are taken out first; it can't recognise every one. You can forget one chat, or delete the whole copy, at any time.", 13, 400, K.TEXT_2, wrap=True))
        row = QHBoxLayout()
        self.start = K.Button("Make my AI chats searchable", "primary", height=36)
        self.start.clicked.connect(lambda: self._set({"on": True}))
        row.addWidget(self.start)
        self.much = K.label("", 12.5, 400, K.TEXT_3)
        row.addWidget(self.much, 1)
        self.card.lay.addLayout(row)
        v.addWidget(self.card)
        self.note = K.Notice("", "red")
        v.addWidget(self.note)
        self.body = QWidget()
        b = QVBoxLayout(self.body)
        b.setContentsMargins(0, 0, 0, 0)
        b.setSpacing(10)
        line = QHBoxLayout()
        line.setSpacing(8)
        self.state = K.label("", 12.5, 400, K.TEXT_3)
        line.addWidget(self.state, 1)
        self.b_go, self.b_add, self.b_more = (K.Button(t, "ghost", height=28, name=n) for t, n in (
            ("Update now", "Read what is new now"), ("Add an export…", "Add a ChatGPT or Claude export"), ("What is searchable…", "Choose which AIs are read, or delete the copy")))
        self.b_go.clicked.connect(lambda: self._post("/api/recall/stop" if self.st.get("state") == "reading" else "/api/recall/update"))
        self.b_add.clicked.connect(self._export)
        self.b_more.clicked.connect(self._sources)
        for x in (self.b_go, self.b_add, self.b_more):
            line.addWidget(x)
        b.addLayout(line)
        find = QHBoxLayout()
        find.setSpacing(8)
        self.q = K.field("Search your AI chats", "Search your AI chats")
        self.ai = K.dropdown([("", "Every AI"), ("Claude", "Claude (all)")] + [(s, s) for s in TINTS], "", "Whose chats", 140)
        self.when = K.dropdown(TIMES, "0", "How far back", 130)
        self.how = K.Segmented([("list", "List"), ("galaxy", "Galaxy")], "list", "How the chats are shown")
        find.addWidget(self.q, 1)
        for x in (self.ai, self.when, self.how):
            find.addWidget(x)
        b.addLayout(find)
        self.cols = QHBoxLayout()
        self.cols.setSpacing(16)
        self.stack = QStackedWidget()
        self.rows = QWidget()
        self.list = QVBoxLayout(self.rows)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(2)
        self.galaxy = Galaxy()
        self.galaxy.picked.connect(lambda cid: self.reader.open(cid, self._part_of(cid), self._words()) if cid else None)
        self.stack.addWidget(self.rows)
        self.stack.addWidget(self.galaxy)
        self.reader = Reader(self)
        self.cols.addWidget(self.stack, 3)
        self.cols.addWidget(self.reader, 2)
        b.addLayout(self.cols, 1)
        v.addWidget(self.body, 1)
        v.addStretch(0)
        self.body.hide()
        self.card.hide()
        self.later = QTimer(self)
        self.later.setSingleShot(True)
        self.later.setInterval(SEARCH_MS)
        self.later.timeout.connect(self.search)
        self.q.textChanged.connect(lambda _t: self.later.start())
        self.q.returnPressed.connect(self.search)
        self.ai.currentIndexChanged.connect(lambda _i: self.search())
        self.when.currentIndexChanged.connect(lambda _i: self.search())
        self.how.changed.connect(self.view)

    # -- what Core says
    def load(self):
        self.bridge.get("/api/recall", lambda d, err: self.note.say(f"Couldn't read it: {err}") if err else self._status(d or {}, True))

    def on_event(self, ev):
        if ev.get("type") == "CHATS_INDEX":
            d = {**self.st, "done": None, **(ev.get("data") or {})}
            ended = self.st.get("state") == "reading" and d["state"] != "reading"
            self._status(d, False)
            if ended or (d["state"] == "reading" and time.monotonic() - self.read_at > 10):  # (what is read already can be searched)
                self.load()

    def _status(self, d, fresh):
        self.st, on, st = d, bool(d.get("on")), d.get("state")
        self.card.setVisible(not on)
        self.body.setVisible(on)
        if d.get("to_read"):
            self.much.setText(f"{d['to_read'] / 2 ** 30:.1f} GB of logs to read, a few minutes.")
        self.note.say(d.get("why") or "" if on else "")
        if not on:
            return
        if st == "reading":
            g = 2 ** 30
            self.state.setText(f"Reading {d['source']}: {d['done']:,} of {d['total']:,} logs ({d['bytes'] / g:.1f} of {d['bytes_total'] / g:.1f} GB)" if d.get("total") else "Reading…")
        else:
            self.state.setText(f"{d.get('chats') or 0:,} chats" + (f", up to {time.strftime('%H:%M', time.localtime(d['updated_at']))}" if d.get("updated_at") else "") +
                               (f" · {d['size'] / 2 ** 20:.0f} MB" if d.get("size") else "") + (". It stopped before the end: Update now goes on." if st == "stopped" else ""))
        self.b_go.setText("Stop" if st == "reading" else "Update now")
        if fresh:
            self.read_at = time.monotonic()
            self.search()
            if self.how.value == "galaxy":
                self._stars()
            else:
                self.galaxy_at = None

    def _set(self, body):
        self.bridge.post("/api/recall", body, lambda d, err: self.note.say(str(err)) if err else self._status(d or {}, True))

    def _post(self, path, body=None):
        self.bridge.post(path, body or {}, lambda d, err: self.note.say(str(err)) if err else self._status({**self.st, "done": None, **(d or {})}, False))

    def _export(self):
        path, _ = QFileDialog.getOpenFileName(self, "ChatGPT: Settings, Data controls, Export data. Claude: Settings, Privacy, Export data.", "", "Exports (*.zip *.json)")
        if path:
            self._post("/api/recall/update", {"path": path})

    def dragEnterEvent(self, e):
        if self.st.get("on") and [u for u in e.mimeData().urls() if u.toLocalFile().lower().endswith((".zip", ".json"))]:
            e.acceptProposedAction()

    def dropEvent(self, e):
        got = [u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile().lower().endswith((".zip", ".json"))]
        if got:
            e.acceptProposedAction()
            self._post("/api/recall/update", {"path": got[0]})

    def _sources(self):
        self.dialog = d = Sources(self, self.st)
        r = d.exec()
        if r == 2 and K.confirm(self, "Delete the whole copy?", "Every chat leaves Monday's copy, and it stops reading. The AIs' own logs stay where they are.", "Delete it", danger=True):
            self.bridge.call("DELETE", "/api/recall", None, lambda x, err: self.note.say(str(err)) if err else (self.reader.blank(), self._status(x or {}, True)))
        elif r == QDialog.DialogCode.Accepted:
            self._set({"off": [k for k, t in d.ticks.items() if not t.isChecked()], "agents": d.agents.isChecked()})

    # -- searching
    def ask(self, q=None, ai=None, view=None):
        """Gone to with a search in words (“search my chats for …”), or for the galaxy."""
        for w in (self.q, self.ai):
            w.blockSignals(True)
        self.q.setText(q or "")
        self.ai.setCurrentIndex(max(0, self.ai.findData(ai or "")))
        for w in (self.q, self.ai):
            w.blockSignals(False)
        if view:
            self.how.set_value(view)
            self.view(view)
        self.search()

    def _words(self):
        return re.findall(r'"([^"]+)"', self.q.text()) or self.q.text().split()

    def search(self):
        self.later.stop()
        if not self.st.get("on"):
            return
        self.asked += 1
        n, q = self.asked, QUrl.toPercentEncoding
        text = self.q.text().strip()
        path = f"/api/recall/search?q={bytes(q(text)).decode()}&source={bytes(q(self.ai.currentData() or '')).decode()}&days={self.when.currentData()}"
        self.bridge.get(path, lambda d, err: self._found(d or {}, text, err) if n == self.asked else None)

    def _found(self, d, text, err=None):
        if err:
            return self.note.say(f"The search didn't work: {err}")
        self.got = d
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()
        rows = d.get("chats") or []
        if text and not rows:
            self.list.addWidget(K.label(f"Nothing about “{text}” in {self.st.get('chats') or 0:,} chats.", 13, 400, K.TEXT_2, wrap=True))
        elif d.get("any"):
            self.list.addWidget(K.label("No chat has all these words. These have some of them.", 12.5, 400, K.TEXT_3, wrap=True))
        for c in rows:
            r = ChatRow(c)
            r.opened.connect(lambda cid, part: self.reader.open(cid, part, self._words()))
            self.list.addWidget(r)
        self.list.addStretch(1)
        if self.galaxy_at:
            self.galaxy.light(self._lit())

    def _lit(self):
        if self.q.text().strip():
            return self.got.get("lit") or []
        if self.ai.currentData() or self.when.currentData() != "0":
            names, since = {"Claude": ("Claude Code", "Claude.ai")}.get(self.ai.currentData(), (self.ai.currentData(),)), time.time() - int(self.when.currentData()) * 86400
            return [s[0] for s in self.galaxy.stars if (not self.ai.currentData() or self.galaxy._source(s) in names) and (self.when.currentData() == "0" or (s[6] or 0) >= since)]
        return None

    def _part_of(self, cid):
        return next((h["part"] for c in self.got.get("chats") or [] if c["id"] == cid for h in c["hits"] if h["who"] in ("you", "ai")), 0)

    # -- list or galaxy
    def view(self, how):
        self.stack.setCurrentWidget(self.galaxy if how == "galaxy" else self.rows)
        if how == "galaxy" and not self.galaxy_at:
            self._stars()

    def _stars(self):
        def got(d, err):
            if d and not err:
                self.galaxy_at = time.monotonic()
                self.galaxy.set(d)
                if self._lit() is not None:
                    self.galaxy.light(self._lit())
        self.bridge.get("/api/recall/galaxy", got)

    def reflow(self, narrow):
        self.cols.setDirection(QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight)
        self.reader.setMinimumHeight(360 if narrow else 0)

    def fit(self, height):
        """As tall as the page has room for."""
        self.galaxy.setMinimumHeight(max(360, height - 260))
        self.reader.setMaximumHeight(max(420, height - 220))

    def leave(self):
        self.galaxy._fly.stop()
        self.galaxy._settle.stop()
        self.later.stop()


def _sample(n=60):
    from .chats import SOURCES, place, star
    names = [("monday", n // 2), ("unispace", n // 3), ("Other chats", n - n // 2 - n // 3)]
    at, stars = place(names), []
    for c, (name, k) in enumerate(names):
        for j in range(k):
            x, y = star(j, f"{name}{j}")
            stars.append([len(stars) + 1, at[name][0] + x, at[name][1] + y, 2.5 + j % 6, (j * 7 + c) % len(SOURCES), c, 1.79e9 + j * 86400, f"{name} talk {j}"])
    return {"sources": list(SOURCES), "clusters": [[a, *at[a], k] for a, k in names], "stars": stars, "links": [[1, 2, "billing.ts"], [1, 9, "parking"]]}


def _selfcheck():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtTest import QTest
    app, bad = K.make_app(["monday"]), []

    def check(name, ok, got=""):
        print("ok  " if ok else "FAIL", name, "" if ok else got)
        bad.extend([] if ok else [name])
    calls, gal = [], _sample()
    chat = {"id": 1, "source": "Claude Code", "title": "Round the <b>bill</b>", "project": "shop", "started": 1.79e9, "ended": 1.79e9, "turns": 2, "n": 1,
            "hits": [{"part": 11, "who": "you", "at": 1.79e9, "snippet": "Round the \x02prices\x03 <img src=x>"}]}
    on = {"on": True, "state": "ready", "chats": 60, "size": 31 * 2 ** 20, "updated_at": 1.79e9, "agents": False, "sources": [{"name": "Codex", "on": True, "chats": 9, "last": 1.79e9, "note": None}]}
    answers = {"/api/recall/galaxy": gal, "/api/recall/chats/": {"chat": chat, "parts": [{"id": 11, "who": "you", "at": 1.79e9, "text": "Round the prices <img src=x>"},
                                                                                          {"id": 12, "who": "ai", "at": 1.79e9, "text": "Done, the prices are round."}], "first": True, "last": True,
                                                                "related": [{"id": 2, "title": "Bill two", "source": "Codex", "why": "billing.ts"}]},
               "/api/recall/search": {"chats": [chat], "lit": [1, 3], "any": False}, "/api/recall/update": {**on, "state": "reading"}, "/api/recall": {"on": False, "state": "off", "to_read": 5 * 2 ** 30}}

    class Bridge:
        def call(self, method, path, body=None, done=None, timeout=None):
            calls.append((method, path, body))
            done and done(next(v for k, v in answers.items() if path.startswith(k)), None)

        def get(self, path, done):
            self.call("GET", path, None, done)

        def post(self, path, body=None, done=None, timeout=None):
            self.call("POST", path, body, done)
    pg = ChatsPage(Bridge())
    pg.resize(1000, 700)
    pg.show()
    pg.load()
    check("off: one button, how much there is to read, nothing else", pg.card.isVisible() and not pg.body.isVisible() and pg.much.text().startswith("5.0 GB"), pg.much.text())
    answers["/api/recall"] = on
    pg.start.click()
    check("its click turns it on, and nothing before it did", ("POST", "/api/recall", {"on": True}) in calls and pg.body.isVisible() and not any(c[0] != "GET" for c in calls[:1]))
    check("ready: how many, up to when, how big", pg.state.text().startswith("60 chats, up to ") and pg.state.text().endswith("31 MB"), pg.state.text())
    pg.on_event({"type": "CHATS_INDEX", "data": {"on": True, "state": "reading", "source": "Kiro", "done": 120, "total": 1020, "bytes": 2 ** 30, "bytes_total": 5 * 2 ** 30}})
    check("reading: the real numbers, and Stop", pg.state.text() == "Reading Kiro: 120 of 1,020 logs (1.0 of 5.0 GB)" and pg.b_go.text() == "Stop", pg.state.text())
    pg.on_event({"type": "CHATS_INDEX", "data": {"on": True, "state": "ready"}})
    check("done reading: said, and searched anew", pg.b_go.text() == "Update now" and calls[-1][1].startswith("/api/recall/search"), calls[-1])
    pg.ask("prices", "Claude")
    row = pg.rows.findChildren(ChatRow)[-1]
    words = [x.text() for x in row.findChildren(K.QLabel)]
    check("a search in words: what is asked, and by whom", calls[-1][1] == "/api/recall/search?q=prices&source=Claude&days=0", calls[-1])
    check("a chat's own words are never markup; the word found is bold", "Round the <b>bill</b>" in words and any("&lt;img" in w and ">prices</b>" in w for w in words), words)
    QTest.keyClick(row, Qt.Key.Key_Return)
    text = pg.reader.text.toPlainText()
    check("Enter opens it at the line found", "/api/recall/chats/1?around=11" in calls[-1][1] and "<img src=x>" in text and "Bill two" in text and len(pg.reader.text.extraSelections()) == 2, (calls[-1], text))
    pg.how.changed.emit("galaxy")
    g = pg.galaxy
    app.processEvents()
    check("the galaxy: the same search lights the same chats", pg.stack.currentWidget() is g and [g.stars[i][0] for i in g.lit] == [1, 3], g.lit)
    g.setFocus()
    g.pick(-1)
    said = g.accessibleDescription()
    QTest.keyClick(g, Qt.Key.Key_N)
    check("N goes to the next one found, said to a screen reader", g.stars[g.chosen][0] == 1 and g.accessibleDescription() != said and "monday talk 0" in g.accessibleDescription(), g.accessibleDescription())
    was = g.chosen
    QTest.keyClick(g, Qt.Key.Key_Right)
    check("an arrow goes to a star that way", g.chosen != was and g.stars[g.chosen][1] > g.stars[was][1])
    QTest.keyClick(g, Qt.Key.Key_Escape)
    check("Esc lets go of it", g.chosen == -1)
    g.fit(jump=True)
    s, ox, oy = g.view
    at = QPointF(g.stars[20][1] * s + ox, g.stars[20][2] * s + oy)
    QTest.mouseClick(g, Qt.MouseButton.LeftButton, pos=at.toPoint())
    check("a click on a star opens its chat", calls[-1][1].startswith("/api/recall/chats/21"), (calls[-1], g.chosen))
    x, y = (300 - g.view[1]) / g.view[0], (200 - g.view[2]) / g.view[0]
    g.zoom(1.5, 300, 200)
    check("the wheel zooms at the pointer", abs(x * g.view[0] + g.view[1] - 300) < .01 and abs(y * g.view[0] + g.view[2] - 200) < .01 and g.view[0] > s)
    answers["/api/recall/search"] = {"chats": [], "lit": []}
    pg.how.set_value("list")
    pg.view("list")
    pg.ask("zebra")
    check("nothing found is said", any("Nothing about “zebra” in 60 chats" in x.text() for x in pg.rows.findChildren(K.QLabel)))
    pg.reflow(True)
    check("a small window: the chat under the list", pg.cols.direction() == QBoxLayout.Direction.TopToBottom)
    named = [w for w in pg.findChildren(QWidget) if isinstance(w, (K.QAbstractButton, K.QLineEdit, K.QComboBox, Galaxy, ChatRow)) and not w.accessibleName()]
    check("every control has a name", not named, named)
    d = Sources(pg, on)
    check("which AIs are read, and the agents' switch, off", d.ticks["Codex"].isChecked() and not d.agents.isChecked())
    g.resize(1000, 640)
    g.set(_sample(5000))
    t = time.perf_counter()
    g._redraw()
    sky = (time.perf_counter() - t) * 1000
    pix, t = QPixmap(1000, 640), time.perf_counter()
    for i in range(10):
        g.view = (g.view[0], g.view[1] + 3, g.view[2])
        g.render(pix)
    frame = (time.perf_counter() - t) * 100
    check(f"5,000 stars: the sky in {sky:.0f} ms, a moving frame in {frame:.1f} ms", sky < 240 and frame < 40, (sky, frame))
    pg.leave()
    app.processEvents()
    check("left: nothing runs", not any(x.isActive() for x in pg.findChildren(QTimer)) and g._fly.state() == QVariantAnimation.State.Stopped)
    if "--shot" in sys.argv:
        to = sys.argv[sys.argv.index("--shot") + 1]
        g.resize(1000, 640)
        g.set(_sample(700))
        g.light([1, 5, 9, 40])
        g.over = 4
        g.grab().save(to)
    print(json.dumps({"failed": bad}))
    sys.stdout.flush()
    os._exit(1 if bad else 0)


if __name__ == "__main__":
    _selfcheck()
