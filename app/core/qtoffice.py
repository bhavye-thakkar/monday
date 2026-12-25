"""The agents' office (docs/adr/0062): everyone at work on this PC (core/crew.py) as one of Monday's pets at a desk in a small 3D room. The room is drawn by
hand with QPainter: no graphics card needed, nothing to install, and the check really draws it. In Monday's window: core/qtwindow.py AgentHistoryScreen.

    python -m core.qtoffice --check [--shot file.png]     self-check, off screen, on made-up people
"""
import math
import sys
import time

from . import qtkit as K  # (puts PySide6 on the path first)
from .notch import PILL_COLOURS
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QRadialGradient, QTransform
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

DESKS, CELL_X, CELL_Y, WALL = 12, 3.3, 5.0, 2.6  # room units are about metres: x to the right, y away from the viewer, z up (rows 5 apart: closer, a tag covers the next one's face)
POLL_MS, SOON_MS, FRAME_MS, SLOW_MS, HAPPY_S, CLICK_PX = 3000, 150, 42, 100, 120, 5
FLOOR, WOOD, METAL, LEAF = "#252932", "#8a6a4b", "#2b2f37", "#2f7d4f"
AMBER, TURN = K.AMBER, -8.0  # (a monitor's turn towards whoever looks, in degrees)
STATE = {"asks": "needs you", "working": "working", "failed": "failed", "done": "done", "quiet": "quiet"}


# ---- who sits where, and what is said of them

def seat(seats, keys):
    """Desks keep their owner: who is still here stays, who left frees the desk, a newcomer takes the first free one."""
    out = {k: i for k, i in seats.items() if k in keys}
    for k in keys:
        if k not in out and len(out) < DESKS:
            out[k] = next(i for i in range(DESKS) if i not in out.values())
    return out


def spot(i):
    """Desk number -> its column and row: three in a row, and a fourth column at the right for the last three."""
    return (i % 3, i // 3) if i < 9 else (3, i - 9)


def room(seats):
    """(columns, rows, width, depth) for the desks taken; never under one row of three."""
    top = max([-1, *seats.values()])
    cols, rows = 4 if top > 8 else 3, 3 if top > 5 else 2 if top > 2 else 1
    return cols, rows, cols * CELL_X + 1.0, rows * CELL_Y + 1.3


def cell(i):
    c, r = spot(i)
    return .5 + (c + .5) * CELL_X, 1.55 + r * CELL_Y


def dur(s):
    s = int(s or 0)
    return f"{s // 3600}h {s % 3600 // 60}m" if s >= 3600 else f"{s // 60}m {s % 60}s" if s >= 60 else f"{s}s"


def clock(t):
    return time.strftime("%H:%M", time.localtime(t)) if t else ""


def mood(p, now):
    return {"asks": "waiting", "working": "working", "failed": "sad", "quiet": "sleepy"}.get(p["state"]) or ("happy" if now - (p["done_at"] or 0) < HAPPY_S else "idle")


def step(p):
    """One line that is true now."""
    st = p["state"]
    return (p["step"] or "Working" if st in ("working", "asks") else f"Done in {dur(p['took'])}" if st == "done" and p["took"] else "Done" if st == "done" else
            p["why"] or "It stopped with an error" if st == "failed" else f"Quiet since {clock(p['since'])}" if p["since"] else "Nothing to do")


def who(p):
    return " · ".join(x for x in (p["name"], p["project"]) if x)


def tint(p):
    """The colour of whoever's agent it is, as its pill in the notch."""
    k = (p["agent"] or p["name"]).lower().replace(" ", "_")
    return PILL_COLOURS.get(k) or PILL_COLOURS.get(k.split("_")[0]) or "#94a3b8"


def summary(people):
    n = {s: sum(p["state"] == s for p in people) for s in STATE}
    return " · ".join(f"{n[s]} {'need' if s == 'asks' and n[s] != 1 else 'needs' if s == 'asks' else ''}{' you' if s == 'asks' else STATE[s]}" for s in STATE if n[s]) or "Nobody is at work"


def row_words(p):
    """A person in the list under the room: (what it is called, its small line)."""
    hs = "; ".join(f"helper {h['who']}: {h['what'] or h['step']}" for h in p["helpers"] if h["state"] == "working")
    return f"{who(p)}: {STATE[p['state']]}", ". ".join(x for x in (step(p), f"You asked: {p['asked']}" if p["asked"] else "", hs) if x)


# ---- the camera and its boxes

class Camera:
    """Turned about the room's middle and looking at it from D0 away; fit() makes the whole room fill the canvas at zoom 1, whatever the angle."""
    D0 = 34.0  # (outside the deepest room at the steepest turn: the check says so)

    def __init__(self):
        self.size = (1, 1, 10.0, 4.0)
        self.reset()

    def reset(self):
        self.yaw, self.pitch, self.zoom, self.pan = -20.0, 38.0, 1.0, (0.0, 0.0)
        self.fit(*self.size)

    def turn(self, dyaw, dpitch):
        self.yaw, self.pitch = min(60.0, max(-60.0, self.yaw + dyaw)), min(58.0, max(15.0, self.pitch + dpitch))
        self.fit(*self.size)

    def scale(self, k):
        self.zoom = min(3.0, max(.7, self.zoom * k))

    def move(self, dx, dy):
        w, h = self.size[:2]
        self.pan = (min(w * .6, max(-w * .6, self.pan[0] + dx)), min(h * .6, max(-h * .6, self.pan[1] + dy)))

    def _raw(self, x, y, z):
        dx, dy, dz = x - self.mid[0], y - self.mid[1], z - .9
        x1, y1 = dx * self.ca + dy * self.sa, -dx * self.sa + dy * self.ca
        depth = self.D0 + y1 * self.ce - dz * self.se
        return x1 / depth, (y1 * self.se + dz * self.ce) / depth, depth

    def fit(self, w, h, W, D):
        self.size, self.mid = (w, h, W, D), (W / 2, D / 2)
        a, e = math.radians(self.yaw), math.radians(self.pitch)
        self.ca, self.sa, self.ce, self.se = math.cos(a), math.sin(a), math.cos(e), math.sin(e)
        self.eye = (self.mid[0] + self.D0 * self.ce * self.sa, self.mid[1] - self.D0 * self.ce * self.ca, .9 + self.D0 * self.se)
        pts = [self._raw(x, y, z) for x in (0, W) for y in (-.6, D) for z in (0, WALL)]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        self.f = min(max(40, w - 32) / (max(xs) - min(xs)), max(40, h - 40) / (max(ys) - min(ys)))
        self.c = (w / 2 - self.f * (max(xs) + min(xs)) / 2, h / 2 + self.f * (max(ys) + min(ys)) / 2)

    def at(self, x, y, z):
        """A point of the room on the canvas."""
        u, v, _d = self._raw(x, y, z)
        k, (w, h) = self.f * self.zoom, self.size[:2]
        return QPointF((self.c[0] - w / 2) * self.zoom + w / 2 + self.pan[0] + k * u, (self.c[1] - h / 2) * self.zoom + h / 2 + self.pan[1] - k * v)

    def px(self, x, y, z):
        """How many pixels one unit is there."""
        return self.f * self.zoom / self._raw(x, y, z)[2]


LIGHT = tuple(v / math.sqrt(.4 ** 2 + .6 ** 2 + .8 ** 2) for v in (-.4, -.6, .8))


def lit(colour, n):
    k = .55 + .45 * max(0.0, sum(a * b for a, b in zip(n, LIGHT)))
    c = QColor(colour)
    return QColor.fromRgbF(c.redF() * k, c.greenF() * k, c.blueF() * k, c.alphaF())


def faces(cam, x0, x1, y0, y1, z0, z1, colour, turn=0.0):
    """The sides of a box that look at the eye, each lit by the way it faces: [(polygon, colour)]. turn: degrees about its own middle."""
    mx, my, t = (x0 + x1) / 2, (y0 + y1) / 2, math.radians(turn)
    co, si = math.cos(t), math.sin(t)

    def p(x, y, z):
        return mx + (x - mx) * co - (y - my) * si, my + (x - mx) * si + (y - my) * co, z
    out = []
    for n, pts in (((0, 0, 1), ((x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1))), ((0, -1, 0), ((x0, y0, z1), (x1, y0, z1), (x1, y0, z0), (x0, y0, z0))),
                   ((0, 1, 0), ((x0, y1, z1), (x1, y1, z1), (x1, y1, z0), (x0, y1, z0))), ((-1, 0, 0), ((x0, y0, z1), (x0, y1, z1), (x0, y1, z0), (x0, y0, z0))),
                   ((1, 0, 0), ((x1, y0, z1), (x1, y1, z1), (x1, y1, z0), (x1, y0, z0)))):
        n = (n[0] * co - n[1] * si, n[0] * si + n[1] * co, n[2])
        w = [p(*q) for q in pts]
        if sum((e - q) * m for e, q, m in zip(cam.eye, w[0], n)) > 0:
            out.append((QPolygonF([cam.at(*q) for q in w]), lit(colour, n)))
    return out


def order(cam, desks):
    """The desks as they are painted: the back row first, in a row the one farthest from the eye first."""
    return sorted(desks, key=lambda i: (-spot(i)[1], -abs(cell(i)[0] - cam.eye[0])))


# ---- the room

class Canvas(QWidget):
    """The room. Drag turns it, Shift or the right button moves it, Ctrl and the wheel zooms, a click or Enter opens whoever sits there."""
    opened = Signal(str)

    def __init__(self, face):
        super().__init__()
        self.face = face  # (person) -> its PetArt
        self.setMinimumHeight(300)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("The agents' office")
        self.cam, self.people, self.seats, self.arts, self.hits = Camera(), {}, {}, {}, []
        self.chosen, self.over, self._drag, self._back, self._screens, self._parts, self._up, self.cost, self.away = None, None, None, None, {}, {}, {}, 5.0, ""
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._beat)

    def show_people(self, people):
        now, was = time.monotonic(), self.people
        self.people = {p["key"]: p for p in people}
        size = room(self.seats)
        self.seats = seat(self.seats, [p["key"] for p in people])
        for p in people:
            if p["key"] not in self.arts:
                self.arts[p["key"]] = art = self.face(p)
                if was:
                    art.play("hello", now)
            elif p["state"] == "done" and was.get(p["key"], p)["state"] == "working":
                self.arts[p["key"]].play("wave", now)
        here = set(self.people) | {h["key"] for p in people for h in p["helpers"]}
        self.arts = {k: a for k, a in self.arts.items() if k in here}
        self._up = {k: t for k, t in self._up.items() if k in self.people}
        self.chosen = self.chosen if self.chosen in self.seats else None
        if room(self.seats) != size or self._back is None:
            self._fit()
        self.setAccessibleDescription(". ".join(row_words(p)[0] for p in people) or "Nobody is at work")
        self.pace()
        self.update()

    def _fit(self):
        self.cam.fit(self.width(), self.height(), *room(self.seats)[2:])
        self._back = None

    def moving(self):
        return self.isVisible() and not self.away and K.PAL_MOTION and not K.reduced_motion() and any(p["state"] in ("working", "asks") or
                                                                                                     (p["state"] == "done" and time.time() - (p["done_at"] or 0) < HAPPY_S) for p in self.people.values())

    def pace(self):
        """Frames only while somebody moves and the room shows; never more than about a third of the window's time."""
        if not self.moving():
            return self.timer.stop()
        ms = int(max(FRAME_MS if self.isActiveWindow() else SLOW_MS, 3 * self.cost))
        if not self.timer.isActive() or abs(self.timer.interval() - ms) > 8:
            self.timer.start(ms)

    def _beat(self):
        if K.behind(self):
            return self.timer.setInterval(K.BEHIND_MS)
        if self.timer.interval() == K.BEHIND_MS:  # (in sight again)
            self.pace()
        self.update()

    # -- painting
    def _boxes(self, p, *boxes):
        for b in boxes:
            for poly, c in faces(self.cam, *b):
                p.setPen(QPen(c.lighter(112), .7))
                p.setBrush(c)
                p.drawPolygon(poly)

    def _part(self, p, key, *boxes):
        """A desk's or a chair's boxes, kept as one small picture until the view changes (drawn anew each frame they took most of its time)."""
        if key not in self._parts:
            polys = [f for b in boxes for f in faces(self.cam, *b)]
            r, box = self.devicePixelRatioF(), QRectF()
            for poly, _c in polys:
                box = box.united(poly.boundingRect())
            box = box.adjusted(-2, -2, 2, 2)
            pix = QPixmap(max(1, math.ceil(box.width() * r)), max(1, math.ceil(box.height() * r)))
            pix.setDevicePixelRatio(r)
            pix.fill(Qt.GlobalColor.transparent)
            q = QPainter(pix)
            q.setRenderHint(QPainter.RenderHint.Antialiasing)
            q.translate(-box.topLeft())
            for poly, c in polys:
                q.setPen(QPen(c.lighter(112), .7))
                q.setBrush(c)
                q.drawPolygon(poly)
            q.end()
            self._parts[key] = (box.topLeft(), pix)
        p.drawPixmap(*self._parts[key])

    def _room(self):
        """The floor, the walls and what stands still, kept as one picture until the view changes."""
        r, cam = self.devicePixelRatioF(), self.cam
        pix = QPixmap(max(1, int(self.width() * r)), max(1, int(self.height() * r)))
        pix.setDevicePixelRatio(r)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cols, rows, W, D = room(self.seats)
        at = lambda *q: QPolygonF([cam.at(*x) for x in q])  # noqa: E731
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(FLOOR))
        p.drawPolygon(at((0, -.6, 0), (W, -.6, 0), (W, D, 0), (0, D, 0)))
        p.setPen(QPen(QColor(255, 255, 255, 9), 1))
        for i in range(1, int(W / .8) + 1):
            p.drawLine(cam.at(i * .8, -.6, 0), cam.at(i * .8, D, 0))
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(rows):  # a rug under each row
            y = cell(i * 3)[1]
            p.setBrush(QColor("#262a35" if i % 2 else "#2a2833"))
            p.drawPolygon(at((.5, y - .85, .005), (W - .5, y - .85, .005), (W - .5, y + 1.1, .005), (.5, y + 1.1, .005)))
        wall = K.mix(K.PANEL, K.TEXT, .20)
        for n, pts in (((0, -1, 0), ((0, D, 0), (W, D, 0), (W, D, WALL), (0, D, WALL))), ((1, 0, 0), ((0, -.6, 0), (0, D, 0), (0, D, WALL), (0, -.6, WALL))),
                       ((-1, 0, 0), ((W, -.6, 0), (W, D, 0), (W, D, WALL), (W, -.6, WALL)))):
            if sum((e - q) * m for e, q, m in zip(cam.eye, pts[0], n)) > 0:
                p.setBrush(lit(wall, n))
                p.drawPolygon(at(*pts))
        hour = time.localtime().tm_hour
        sky = "#7fb2e5" if 8 <= hour < 17 else "#d98f5f" if hour in (6, 7, 17, 18) else "#141c33"
        on_wall = lambda x0, x1, z0, z1, c: (p.setBrush(QColor(c)), p.drawPolygon(at((x0, D - .01, z0), (x1, D - .01, z0), (x1, D - .01, z1), (x0, D - .01, z1))))  # noqa: E731
        on_wall(W * .30 - 1.35, W * .30 + 1.35, 1.0, 2.25, "#3a3f49")
        for x in (W * .30 - 1.27, W * .30 + .04):
            on_wall(x, x + 1.23, 1.08, 2.17, sky)
        c, t = cam.at(W * .62, D - .01, 1.95), time.localtime()  # the clock says the real time
        big = cam.px(W * .62, D, 1.95) * .27
        p.setBrush(QColor("#d9dbe0"))
        p.drawEllipse(c, big, big)
        for turn, length, thick in ((t.tm_hour % 12 / 12 + t.tm_min / 720, .5, 2.2), (t.tm_min / 60, .78, 1.4)):
            p.setPen(QPen(QColor("#16181b"), max(1.0, thick * big / 14)))
            p.drawLine(c, c + QPointF(math.sin(turn * 2 * math.pi), -math.cos(turn * 2 * math.pi)) * big * length)
        x = W * .80  # the bookshelf
        self._boxes(p, (x - .7, x + .7, D - .38, D - .02, 0, 1.75, "#4b3b2c"))
        for k in range(3):
            for j, col in enumerate(("#5b7db1", "#b1685b", "#6d9a6a", "#b39a55", "#7d6bb0")):
                self._boxes(p, (x - .58 + j * .24, x - .40 + j * .24, D - .42, D - .38, .18 + k * .52, .56 + k * .52, col))
        for x in (.45, W - .45):  # a plant in each back corner
            self._shadow(p, x, D - .5, .42)
            self._boxes(p, (x - .16, x + .16, D - .66, D - .34, 0, .32, "#7a4f3a"))
            p.setPen(Qt.PenStyle.NoPen)
            for dx, dz, rad in ((0, .95, .30), (-.2, .68, .24), (.2, .7, .24), (0, .6, .26)):
                p.setBrush(QColor(LEAF).lighter(100 + int(dz * 25)))
                k = cam.px(x, D - .5, dz)
                p.drawEllipse(cam.at(x + dx, D - .5, dz), rad * k, rad * k * 1.1)
        for i in self._desks():
            x, y = cell(i)
            self._shadow(p, x, y - .02, 1.45)
        p.end()
        return pix

    def _shadow(self, p, x, y, r):
        c, k = self.cam.at(x, y, .01), self.cam.px(x, y, 0) * r
        p.save()
        p.translate(c)
        p.scale(1, max(.3, self.cam.se))
        g = QRadialGradient(0, 0, k)
        g.setColorAt(0, QColor(0, 0, 0, 105))
        g.setColorAt(1, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.drawEllipse(QPointF(0, 0), k, k)
        p.restore()

    def _desks(self):
        return order(self.cam, sorted({0, 1, 2, *self.seats.values()}))

    def _screen(self, q, now):
        """What a desk's monitor shows, flat: the step as it is, or dark. Drawn again only when its words change."""
        st = q["state"] if q else "off"
        words = "" if st in ("off", "quiet") else "Needs you" if st == "asks" else step(q)
        k = (st, words, (q or {}).get("plan") and tuple(q["plan"].values()))
        if k not in self._screens:
            if len(self._screens) > 60:
                self._screens.clear()
            pix = QPixmap(290, 168)
            tint = {"working": "#16324f", "asks": "#5a3c0b", "done": "#174a2c", "failed": "#54201f"}.get(st, "#14161a")
            pix.fill(QColor(tint))
            p = QPainter(pix)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            if words:
                p.setPen(QColor(255, 255, 255, 235))
                p.setFont(K.font(25, 600))
                p.drawText(QRectF(14, 10, 262, 132), (Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter).value | Qt.TextFlag.TextWrapAnywhere.value, words[:70])
            if q and q["plan"] and q["plan"]["total"]:
                p.fillRect(QRectF(14, 148, 262, 8), QColor(255, 255, 255, 40))
                p.fillRect(QRectF(14, 148, 262 * q["plan"]["done"] / q["plan"]["total"], 8), QColor("#67b7ff"))
            p.end()
            self._screens[k] = pix
        return self._screens[k]

    def _body(self, p, key, x, y, z, tall, mood_, now, look=None):
        """One of Monday's pets standing on (x, y, z), `tall` units high -> its square on the canvas."""
        foot, box = self.cam.at(x, y, z), tall * self.cam.px(x, y, z) / .8
        r = QRectF(foot.x() - box / 2, foot.y() - .84 * box, box, box)
        art = self.arts[key]
        if look is not None:
            art.look_at(look.x() - r.center().x(), look.y() - r.center().y())
        art.draw(p, r, now, mood_)
        return r

    def _desk(self, p, i, now, wall):
        """A desk with its chair, whoever sits there and their helpers, from the back to the front."""
        x, y = cell(i)
        q = next((self.people[k] for k, n in self.seats.items() if n == i), None)
        self._part(p, ("chair", i), (x - .89, x - .35, y + .82, y + .90, .45, 1.05, METAL), (x - .87, x - .37, y + .35, y + .85, .38, .46, "#343944"))
        spots, r, screen = [], None, self.cam.at(x + .58, y - .05, 1.3)
        if q:
            for h, (hx, hy) in zip(q["helpers"], ((1.25, .6), (1.62, .95), (-1.35, .7))):
                if h["key"] not in self.arts:
                    self.arts[h["key"]] = K.pal(tint(q))
                self._part(p, ("stool", i, hx), (x + hx - .15, x + hx + .15, y + hy - .12, y + hy + .18, 0, .3, "#343944"))
                spots.append(self._body(p, h["key"], x + hx, y + hy, .3, .95, {"working": "working", "failed": "sad"}.get(h["state"], "happy"), now))
            up = 0.0
            if q["state"] == "asks":  # it stands up to be seen
                t0 = self._up.setdefault(q["key"], now)
                up = .35 * (min(1.0, (now - t0) / .3) if self.moving() else 1.0)
            else:
                self._up.pop(q["key"], None)
            r = self._body(p, q["key"], x - .64, y + .5, .95 + up, 1.7, mood(q, wall), now, screen if q["state"] == "working" else None)
        edge = AMBER if q and q["state"] == "asks" else WOOD
        self._part(p, ("desk", i, edge), (x - 1.22, x - 1.16, y - .48, y + .38, 0, .72, METAL), (x + 1.16, x + 1.22, y - .48, y + .38, 0, .72, METAL), (x - 1.16, x + 1.16, y - .46, y - .42, .30, .72, METAL),
                   (x - 1.25, x + 1.25, y - .5, y + .4, .72, .78, edge), (x - .87, x - .37, y - .02, y + .16, .78, .80, "#3b404a"), (x - 1.1, x - 1.0, y - .25, y - .15, .78, .90, "#c9ccd2"),
                   (x + .50, x + .66, y - .02, y + .10, .78, .95, METAL), (x - .06, x + 1.22, y - .075, y - .025, .92, 1.68, "#0f1114", TURN))
        t, mx, my = math.radians(TURN), x + .58, y - .05
        put = lambda u, z: self.cam.at(mx + u * math.cos(t) + .026 * math.sin(t), my + u * math.sin(t) - .026 * math.cos(t), z)  # noqa: E731
        quad = QPolygonF([put(-.60, 1.64), put(.60, 1.64), put(.60, .96), put(-.60, .96)])
        tr = QTransform.quadToQuad(QPolygonF([QPointF(0, 0), QPointF(290, 0), QPointF(290, 168), QPointF(0, 168)]), quad)
        if tr is not None:
            p.save()
            p.setTransform(tr, True)
            p.drawPixmap(0, 0, self._screen(q, wall))
            p.restore()
        if q:
            area = QPainterPath()
            area.setFillRule(Qt.FillRule.WindingFill)
            area.addRect(r)
            for s in spots:
                area.addRect(s)
            area.addPolygon(QPolygonF([self.cam.at(x - 1.25, y - .5, 0), self.cam.at(x + 1.25, y - .5, 0), self.cam.at(x + 1.25, y + .4, 1.76), self.cam.at(x - 1.25, y + .4, 1.76)]))
            self.hits.append((q["key"], area, r))

    def paintEvent(self, _e):
        t0, now, wall = time.perf_counter(), time.monotonic(), time.time()
        if self._back is None or self._back.deviceIndependentSize().toSize() != self.size():
            self._parts = {}
            self._back = self._room()
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor(K.CARD))
        p.setOpacity(.45 if self.away else 1.0)
        p.drawPixmap(0, 0, self._back)
        self.hits = []
        for i in self._desks():
            self._desk(p, i, now, wall)
        for key, _area, _r in self.hits:
            self._tag(p, self.people[key])
        for _key, _area, r in (h for h in self.hits if self.people[h[0]]["state"] == "asks"):
            self._sign(p, r)
        p.setOpacity(1.0)
        if self.over and self.over in self.people:
            self._bubble(p, self.people[self.over])
        if self.away:
            self._line(p, self.away)
        elif not self.people:
            self._line(p, "No agent is working now. Start Claude Code, Codex, a bot or a task, and it takes a desk here.")
        if self.hasFocus():
            p.setPen(QPen(QColor(K.ORANGE), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 10, 10)
        p.end()
        self.cost += ((time.perf_counter() - t0) * 1000 - self.cost) * .2

    def _line(self, p, words):
        p.setPen(QColor(K.TEXT))
        p.setFont(K.font(13.5, 600))
        p.drawText(QRectF(20, 12, self.width() - 40, 44), (Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop).value | Qt.TextFlag.TextWordWrap.value, words)

    def _tag(self, p, q):
        """Its name and its step on the desk's front, never smaller than readable however far the desk stands."""
        x, y = cell(self.seats[q["key"]])
        at, w = self.cam.at(x, y - .5, .70), max(90.0, 2.9 * self.cam.px(x, y - .5, .7))
        f1, f2, cut = K.font(12, 600), K.font(11.5), Qt.TextElideMode.ElideRight
        a, b = QFontMetricsF(f1).elidedText(q.get("project") or who(q), cut, w - 26), QFontMetricsF(f2).elidedText(step(q), cut, w - 14)
        tight = w == 90  # (a desk narrower than its tag, in a small window: one line, what a worker does, or a quiet or finished one's name; the list has both)
        if tight:
            a, b = QFontMetricsF(f2).elidedText((q.get("project") or who(q)) if q["state"] in ("quiet", "done") else step(q), cut, w - 26), ""
            f1 = f2
        wide = max(QFontMetricsF(f1).horizontalAdvance(a) + 12, QFontMetricsF(f2).horizontalAdvance(b)) + 14
        box = QRectF(at.x() - wide / 2, at.y(), wide, 21 if tight else 35)
        chosen = q["key"] == self.chosen
        p.setPen(QPen(QColor(K.ORANGE), 1.6) if chosen else QPen(QColor(AMBER if q["state"] == "asks" else K.EDGE), 1))
        p.setBrush(K.alpha(K.PANEL, .88))
        p.drawRoundedRect(box, 8, 8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor({"asks": AMBER, "working": K.BLUE, "failed": K.RED, "done": K.GREEN}.get(q["state"], K.TEXT_3)))
        p.drawEllipse(QPointF(box.x() + 11, box.y() + 11), 3, 3)
        p.setPen(QColor(K.TEXT))
        p.setFont(f1)
        p.drawText(QPointF(box.x() + 19, box.y() + 15), a)
        p.setPen(QColor(K.TEXT_2))
        p.setFont(f2)
        p.drawText(QPointF(box.x() + 7, box.y() + 29), b)

    def _sign(self, p, r):
        f = K.font(11.5, 700)
        wide = QFontMetricsF(f).horizontalAdvance("Needs you") + 18
        sign = QRectF(r.center().x() - wide / 2, r.top() + r.height() * .06 - 12, wide, 20)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(AMBER))
        p.drawRoundedRect(sign, 10, 10)
        p.setPen(QColor("#1b1405"))
        p.setFont(f)
        p.drawText(sign, Qt.AlignmentFlag.AlignCenter, "Needs you")

    def _bubble(self, p, q):
        """Whoever the pointer or the keyboard is on, in full. Plain text: a log's own words are never markup."""
        hit = next((r for k, _a, r in self.hits if k == q["key"]), None)
        if hit is None:
            return
        lines = [who(q), step(q), *([f"You asked: {q['asked']}"] if q["asked"] else []), *(f"Helper {h['who']}: {h['what'] or h['step']}" for h in q["helpers"]),
                 *([f"and {q['more_helpers']} more helpers"] if q["more_helpers"] else [])]
        f, flags = K.font(12), (Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop).value | Qt.TextFlag.TextWrapAnywhere.value
        size = QFontMetricsF(f).boundingRect(QRectF(0, 0, 300, 400), flags, "\n".join(lines))
        w, h = size.width() + 22, size.height() + 18
        x = min(max(6.0, hit.right() + 6), self.width() - w - 6)
        y = min(max(6.0, hit.top() - 10), self.height() - h - 6)
        p.setPen(QPen(QColor(K.EDGE), 1))
        p.setBrush(QColor(K.PANEL))
        p.drawRoundedRect(QRectF(x, y, w, h), 9, 9)
        p.setPen(QColor(K.TEXT))
        p.setFont(f)
        p.drawText(QRectF(x + 11, y + 8, w - 20, h - 12), flags, "\n".join(lines))

    # -- the owner's hands
    def hit(self, pos):
        return next((k for k, area, _r in reversed(self.hits) if area.contains(QPointF(pos))), None)

    def changed(self):
        self._back = None
        self.update()

    def view(self, what):
        {"left": lambda: self.cam.turn(-12, 0), "right": lambda: self.cam.turn(12, 0), "in": lambda: self.cam.scale(1.2), "out": lambda: self.cam.scale(1 / 1.2), "reset": self.cam.reset}[what]()
        self.changed()

    def mousePressEvent(self, e):
        self._drag = (e.position(), e.position(), False)

    def mouseMoveEvent(self, e):
        if self._drag and e.buttons():
            start, last, far = self._drag
            d = e.position() - last
            far = far or (e.position() - start).manhattanLength() > CLICK_PX
            self._drag = (start, e.position(), far)
            if far:
                if e.buttons() & Qt.MouseButton.RightButton or e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                    self.cam.move(d.x(), d.y())
                else:
                    self.cam.turn(-d.x() * .3, d.y() * .2)
                self.changed()
            return
        self._point(self.hit(e.position()))

    def _point(self, key):
        if key != self.over:
            self.over = key
            self.setCursor(Qt.CursorShape.PointingHandCursor if key else Qt.CursorShape.ArrowCursor)
            self.update()

    def mouseReleaseEvent(self, e):
        d, self._drag = self._drag, None
        key = self.hit(e.position())
        if d and not d[2] and key and e.button() == Qt.MouseButton.LeftButton:
            self.chosen = key
            self.opened.emit(key)

    def mouseDoubleClickEvent(self, e):
        if not self.hit(e.position()):
            self.view("reset")

    def leaveEvent(self, _e):
        self._point(None)

    def wheelEvent(self, e):
        if not e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            return e.ignore()  # (a plain wheel scrolls the page)
        self.cam.scale(1.12 ** (e.angleDelta().y() / 120))
        self.changed()
        e.accept()

    def event(self, e):
        if e.type() == e.Type.ShortcutOverride and e.key() == Qt.Key.Key_Escape and self.chosen:
            e.accept()
        return super().event(e)

    def keyPressEvent(self, e):
        k, Q = e.key(), Qt.Key
        way = {Q.Key_Left: (-1, 0), Q.Key_Right: (1, 0), Q.Key_Up: (0, 1), Q.Key_Down: (0, -1)}.get(k)
        if way and e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.cam.turn(way[0] * 6, way[1] * 4)
            self.changed()
        elif way and self.seats:
            self.go(*way)
        elif k in (Q.Key_Return, Q.Key_Enter, Q.Key_Space) and self.chosen:
            self.opened.emit(self.chosen)
        elif k in (Q.Key_Plus, Q.Key_Equal, Q.Key_Minus):
            self.view("out" if k == Q.Key_Minus else "in")
        elif k == Q.Key_Home:
            self.view("reset")
        elif k == Q.Key_Escape and self.chosen:
            self.chosen = None
            self._point(None)
            self.update()
        else:
            super().keyPressEvent(e)

    def go(self, dx, dy):
        """The keyboard on to the nearest taken desk that way; the first press, on the first desk."""
        at = {k: spot(i) for k, i in self.seats.items()}
        if self.chosen not in at:
            key = min(at, key=lambda k: self.seats[k])
        else:
            a = at[self.chosen]
            far = {k: ((c - a[0]) * dx + (r - a[1]) * dy, abs((c - a[0]) * dy) + abs((r - a[1]) * dx)) for k, (c, r) in at.items()}
            key = min((k for k in far if far[k][0] > 0), key=lambda k: far[k][0] + 2 * far[k][1], default=self.chosen)
        self.chosen = key
        self._point(key)
        a, b = row_words(self.people[key])
        self.setAccessibleDescription(f"{a}. {b}")
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def showEvent(self, e):
        super().showEvent(e)
        self.pace()

    def hideEvent(self, e):
        super().hideEvent(e)
        self.timer.stop()


class Office(QWidget):
    """The office with its line of numbers, its view buttons and everyone in it as a list. open(person): a click on somebody."""

    def __init__(self, bridge, open_, face, more):
        super().__init__()
        self.bridge, self.open, self.on, self.asking, self.at, self.rows, self.keys = bridge, open_, False, False, 0.0, {}, None
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.line = K.label("", 13.5, 600)
        top.addWidget(self.line, 1)
        self.more = K.Button("", "ghost", height=26, name="The others at work, in the list of sessions")
        self.more.clicked.connect(more)
        self.more.hide()
        top.addWidget(self.more)
        self.canvas = Canvas(face)
        self.canvas.opened.connect(self._open)
        for what, icon, name in (("left", "left", "Turn the room to the left"), ("right", "right", "Turn the room to the right"), ("in", "plus", "Closer"), ("out", "minus", "Farther"),
                                 ("reset", "maximize", "The whole room again")):
            b = K.IconButton(icon, name, square=True)
            b.clicked.connect(lambda _c=False, w=what: self.canvas.view(w))
            top.addWidget(b)
        v.addLayout(top)
        v.addWidget(self.canvas, 1)
        self.head = K.label("Everyone in the office", 13, 600)
        v.addWidget(self.head)
        self.list = QVBoxLayout()
        self.list.setSpacing(6)
        v.addLayout(self.list)
        self.poll = QTimer(self)
        self.poll.setInterval(POLL_MS)
        self.poll.timeout.connect(self.refresh)
        self.soon = QTimer(self)
        self.soon.setSingleShot(True)
        self.soon.setInterval(SOON_MS)
        self.soon.timeout.connect(self.refresh)

    def start(self):
        self.on = True
        self.poll.start()
        self.refresh(first=True)

    def stop(self):
        self.on = False
        self.poll.stop()
        self.soon.stop()
        self.canvas.timer.stop()

    def on_event(self, ev):
        t = str(ev.get("type") or "")
        if self.on and (t.startswith(("AGENT_ASK", "AGENT_WATCH", "PERMISSION_", "TASK_", "BOT_")) or t == "BOTS_CHANGED") and not self.soon.isActive():
            self.soon.start()

    def refresh(self, first=False):
        if not self.on or self.asking or not (first or self.isVisible()):  # (the window in the tray: nobody looks, so nothing is asked)
            return
        self.asking = True
        self.bridge.get("/api/agents/office", self._got)

    def _got(self, d, err):
        self.asking = False
        if err or not isinstance(d, dict):
            self.canvas.away = "Monday's Core isn't answering." + (f" This is how the office was at {clock(self.at)}." if self.at else "")
            self.canvas.pace()
            return self.canvas.update()
        self.canvas.away = ""
        self.show_office(d)

    def show_office(self, d):
        people, self.at = d.get("people") or [], d.get("now") or time.time()
        self.line.setText(summary(people))
        self.more.setVisible(bool(d.get("more")))
        self.more.setText(f"{d.get('more')} more")
        self.asks = {a["id"]: a for a in d.get("asks") or []}
        self.canvas.show_people(people)
        self.head.setVisible(bool(people))
        keys = [p["key"] for p in people]
        for k in [k for k in self.rows if k not in keys]:
            w = self.rows.pop(k)
            w.hide()
            w.deleteLater()
        for i, p in enumerate(people):
            a, b = row_words(p)
            w = self.rows.get(p["key"])
            if w is None:
                w = self.rows[p["key"]] = K.OptionRow(a, b, name=f"{a}. {b}", size=12.5)
                w.clicked.connect(lambda _c=False, k=p["key"]: self._open(k))
            elif (w.text(), w.description) != (a, b):  # (in place: the keyboard's place isn't lost)
                w.setText(a)
                w.description = b
                w.setAccessibleName(f"{a}. {b}")
                w.updateGeometry()
                w.update()
            if self.list.indexOf(w) != i:
                self.list.insertWidget(i, w)

    def _open(self, key):
        p = self.canvas.people.get(key)
        if p:
            self.open(p, self.asks.get(p["asks"][0]) if p["asks"] else None)

    def fit(self, height):
        self.canvas.setFixedHeight(300 if self.width() < 620 else max(340, min(620, height - 250)))


def _sample(now, n=6):
    base = dict(kind="session", agent="Claude Code", project="monday", title=None, step="", asked=None, said=None, since=now - 90, done_at=None, took=None, why=None, plan=None, helpers=[],
                more_helpers=0, asks=[], perms=[], task=None, bot=None, look=None)
    some = [dict(key="a", name="Claude Code", state="working", step="Editing qtoffice.py", asked="Build the office", plan={"done": 3, "total": 8},
                 helpers=[{"key": "a1", "who": "Explore", "what": "find the pets", "step": "", "state": "working"}, {"key": "a2", "who": "Plan", "what": "seats", "step": "", "state": "working"}]),
            dict(key="b", name="Codex", agent="Codex", state="asks", step="Wants to run npm test", asks=["q1"], project="shop"), dict(key="c", name="Kilo Code", agent="Kilo Code", state="failed", why="3 tests failed"),
            dict(key="d", name="Gemini CLI", agent="Gemini CLI", state="done", done_at=now - 5, took=134), dict(key="e", kind="bot", name="Scout", agent=None, project=None, state="quiet", bot="Scout"),
            dict(key="f", kind="task", name="Monday", state="working", step="Reading <b>x</b>", project=None, task="T1")]
    return [{**base, **some[i % 6], "key": some[i % 6]["key"] + (str(i) if i > 5 else "")} for i in range(n)]


def _selfcheck():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtTest import QTest
    app, bad, now = K.make_app(["monday"]), [], time.time()

    def check(name, ok, got=""):
        print("ok  " if ok else "FAIL", name, "" if ok else got)
        bad.extend([] if ok else [name])
    s = seat(seat({}, ["A", "B", "C"]), ["A", "C"])
    check("desks keep their owner", s == {"A": 0, "C": 2} and seat(s, ["A", "C", "D"])["D"] == 1 and len(seat({}, [str(i) for i in range(14)])) == 12, s)
    cam, out, inside = Camera(), [], lambda q, w, h: -1 <= q.x() <= w + 1 and -1 <= q.y() <= h + 1
    for w, h in ((1060, 560), (760, 470), (420, 300)):
        for top in (0, 4, 8, 11):
            W, D = room({"k": top})[2:]
            for yaw in (-60, -20, 0, 60):
                for pitch in (15, 38, 58):
                    cam.yaw, cam.pitch, cam.zoom, cam.pan = yaw, pitch, 1, (0, 0)
                    cam.fit(w, h, W, D)
                    out += [(w, top, yaw, pitch) for x in (0, W) for y in (0, D) for z in (0, WALL) if not inside(cam.at(x, y, z), w, h)]
                    out += [("eye", yaw, pitch)] if cam.eye[1] >= 0 else []
    check("the whole room is on the canvas at every angle, seen from in front", not out, out[:3])
    good = all(o.index(a) < o.index(b) for yaw in (-60, 0, 60) for o in [(setattr(cam, "yaw", yaw), cam.fit(1060, 560, *room({"k": 8})[2:]), order(cam, range(9)))[2]] for a in (3, 4, 5) for b in (0, 1, 2))
    check("a nearer desk is painted after the one it can cover", good)
    six = _sample(now)
    check("each state has its face", [mood(p, now) for p in six] == ["working", "waiting", "sad", "happy", "sleepy", "working"] and mood(six[3], now + 200) == "idle")
    check("one true line each", [step(p) for p in six][:4] == ["Editing qtoffice.py", "Wants to run npm test", "3 tests failed", "Done in 2m 14s"] and step(six[4]).startswith("Quiet since"), [step(p) for p in six])
    check("the numbers", summary(six) == "1 needs you · 2 working · 1 failed · 1 done · 1 quiet" and summary([]) == "Nobody is at work", summary(six))
    calls, opened, feed = [], [], {"now": now, "people": six, "more": 2, "asks": [{"id": "q1"}], "perms": []}

    class Bridge:
        err = None

        def get(self, path, done):
            calls.append(path)
            done(None if self.err else feed, self.err)
    of = Office(Bridge(), lambda p, ask: opened.append((p["key"], ask)), lambda p: K.pal(tint(p)), lambda: opened.append("more"))
    of.resize(1060, 900)
    of.show()
    of.fit(810)
    app.processEvents()
    of.start()
    c = of.canvas
    c.grab()
    app.processEvents()  # (its rows laid out, as wide as the page)
    check("its people never hold it wider than a small window", of.minimumSizeHint().width() <= 594, of.minimumSizeHint().width())
    check("the room shows who is there, and that there are more", calls == ["/api/agents/office"] and len(c.hits) == 6 and of.more.text() == "2 more" and len(of.rows) == 6)
    for yaw in (-20, 40):
        c.cam.yaw = yaw
        c._fit()
        c.grab()
        got = [k for k, _a, r in c.hits if c.hit(QPointF(r.center().x(), r.top() + r.height() * .35)) != k]
        check(f"each is found where it is drawn, turned {yaw}", len(got) <= (0 if yaw == -20 else 1), got)
    c.view("reset")
    c.grab()
    r = next(r for k, _a, r in c.hits if k == "b")
    QTest.mouseClick(c, Qt.MouseButton.LeftButton, pos=QPointF(r.center().x(), r.top() + r.height() * .35).toPoint())
    check("a click on one that waits gives the page its request, answering nothing", opened == [("b", {"id": "q1"})] and len(calls) == 1, opened)
    was, at = c.cam.yaw, QPointF(500, 250).toPoint()
    QTest.mousePress(c, Qt.MouseButton.LeftButton, pos=at)
    from PySide6.QtGui import QMouseEvent
    c.mouseMoveEvent(QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(560, 250), QPointF(560, 250), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    QTest.mouseRelease(c, Qt.MouseButton.LeftButton, pos=QPointF(560, 250).toPoint())
    check("a drag turns the room and opens nobody", c.cam.yaw != was and len(opened) == 1)
    c.view("reset")
    c.chosen = None
    c.setFocus()
    for k in (Qt.Key.Key_Right, Qt.Key.Key_Right, Qt.Key.Key_Return):
        QTest.keyClick(c, k)
    check("the arrows and Enter open one too, said to a screen reader", opened[-1][0] == "b" and "Wants to run npm test" in c.accessibleDescription(), (opened, c.accessibleDescription()))
    list(of.rows.values())[0].click()
    check("the list does what a click does", opened[-1][0] == "a", opened)
    check("drawn while someone works, in at most a third of the time", c.timer.isActive() and c.timer.interval() >= FRAME_MS)
    from . import fullscreen
    real, drew, seen = getattr(fullscreen, "behind", None), [], []
    c.update = lambda: drew.append(1)
    for hid in (True, False):
        fullscreen.behind, c.window()._behind = (lambda _h, hid=hid: hid), None
        drew.clear()
        c.timer.timeout.emit()
        seen.append((len(drew), c.timer.isActive(), c.timer.interval() == 250))
    fullscreen.behind = real
    del c.update
    check("behind another app's window the office isn't drawn; in sight again it goes on", seen == [(0, True, True), (1, True, False)], seen)
    K.PAL_MOTION = False
    c.pace()
    still = not c.timer.isActive()
    K.PAL_MOTION = True
    c.show_people([p for p in six if p["state"] in ("quiet", "failed")])
    check("still when the owner's pet is, and when nobody moves", still and not c.timer.isActive())
    empty = c.grab().toImage()
    pics = []
    for st in ("working", "asks", "failed", "quiet"):
        c.show_people([{**six[0], "state": st, "helpers": []}])
        pics.append(c.grab().toImage())
    check("every state looks different", all(a != b for i, a in enumerate(pics) for b in pics[:i] + [empty]))
    c.show_people(six)
    c.grab()
    n = len(c._screens)
    c.show_people([{**six[0], "step": "Running the tests"}, *six[1:]])
    c.grab()
    check("a new step draws that one screen again", len(c._screens) == n + 1, (n, len(c._screens)))
    Bridge.err = "no"
    of.refresh()
    check("Core away: said, and how old this is", c.away.startswith("Monday's Core isn't answering. This is how the office was at ") and not c.timer.isActive())
    Bridge.err = None
    of.refresh()
    named = [w for w in of.findChildren(QWidget) if isinstance(w, (K.QAbstractButton, Canvas)) and not w.accessibleName()]
    check("every control has a name", not named, named)
    c.seats = {}
    c.show_people(_sample(now, 12))
    c.resize(1060, 560)
    c.grab()
    pix, t = QPixmap(1060, 560), time.perf_counter()
    for _ in range(40):
        c.render(pix)
    ms = (time.perf_counter() - t) * 25
    check(f"twelve at work: a frame in {ms:.1f} ms", ms < 40, ms)
    of.stop()
    check("left: nothing runs", not any(x.isActive() for x in of.findChildren(QTimer)))
    if "--shot" in sys.argv:
        to = sys.argv[sys.argv.index("--shot") + 1]
        for n, name in ((6, ""), (12, "-12"), (0, "-0")):
            c.seats, c.arts = {}, {}
            c.show_people(_sample(now, n))
            c.chosen, c.over = ("a", "a") if n == 6 else (None, None)
            c.view("reset")
            c.grab()
            c.grab().save(to.replace(".png", name + ".png"))
    print("failed:", bad)
    sys.stdout.flush()
    os._exit(1 if bad else 0)


if __name__ == "__main__":
    _selfcheck()
