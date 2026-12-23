"""The setup's optional parts as rows (core/parts.py, docs/adr/0063): what each is for, its size, Get, how far it is, Stop. In the welcome only what isn't here yet; in
Settings, Voice all of them, with the browser and the screen agent under them. The fetch is Core's: a window closed or a page left changes nothing.

    python -m core.qtparts --check        its self-check, off screen
"""
import sys

from . import qtkit as K  # (puts PySide6 on the path first)
from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

DOTS = {"here": "ok", "getting": "wait", "checking": "wait", "failed": "bad"}  # any other state: off
BUSY = ("getting", "checking")


class PartsCard(QWidget):
    changed = Signal(bool)  # whether there is anything to show (the welcome's heading follows it)

    def __init__(self, win, only_absent=False):
        super().__init__()
        self.win, self.only_absent, self.rows, self.refused = win, only_absent, {}, {}
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(8)
        self.err = K.label("", 12.5, 400, K.TEXT_3, wrap=True)
        self.lay.addWidget(self.err)
        self.err.hide()
        self.timer = QTimer(self)  # (only while something is being fetched)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.look)
        self.setVisible(not only_absent)

    def look(self):
        self.win.bridge.get("/api/parts", self._got)

    def closed(self):
        self.timer.stop()

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def _row(self, key, button):
        line, dot, name, words = QWidget(), K.Dot("off", 8), K.label("", 12.5, 600), K.label("", 12.5, 400, K.TEXT_2, wrap=True)
        h = QHBoxLayout(line)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        h.addWidget(dot)
        h.addWidget(name)
        h.addWidget(words, 1)
        go = K.Button("Get", "secondary", height=28) if button else None
        if go:
            go.clicked.connect(lambda: self._press(key))
            h.addWidget(go)
        self.lay.addWidget(line)
        self.rows[key] = (line, dot, name, words, go)
        return self.rows[key]

    def _got(self, d, err):
        """The rows as Core has them now: their words change, the widgets stay, so the keyboard's focus does too."""
        self.err.setVisible(bool(err))
        if err:
            self.err.setText(f"The parts couldn't be read: {err}")
            return
        busy = False
        for r in d.get("parts") or []:
            line, dot, name, words, go = self.rows.get(r["key"]) or self._row(r["key"], True)
            state, on = r["state"], r["state"] in BUSY
            busy |= on
            if on:
                self.refused.pop(r["key"], None)
            said = self.refused.get(r["key"]) or r["detail"]
            dot.set(DOTS.get(state, "off"), said)
            name.setText(r["name"])
            words.setText(said if state == "here" or on else f"{r['what']} {said}")
            go.setText("Stop" if on else "Get")
            go.setAccessibleName(f"Stop fetching {r['name']}" if on else f"Get {r['name']}, {r['size'] / 1e6:.0f} MB")
            go.setVisible(state != "here")
            line.setVisible(not (self.only_absent and state == "here"))
        for r in [] if self.only_absent else d.get("also") or []:
            _line, dot, name, words, _go = self.rows.get(r["name"]) or self._row(r["name"], False)
            dot.set("ok" if r["ok"] else "off", r["detail"])
            name.setText(r["name"])
            words.setText(r["detail"])
        some = not self.only_absent or any(r["state"] != "here" for r in d.get("parts") or [])
        self.setVisible(some)
        self.changed.emit(some)
        self.timer.start() if busy else self.timer.stop()

    def _press(self, key):
        what = "stop" if self.rows[key][4].text() == "Stop" else "get"

        def done(_d, err):
            self.refused.pop(key, None)
            if err:
                self.refused[key] = str(err)
            self.look()
        self.win.bridge.post(f"/api/parts/{key}/{what}", None, done)


def _selfcheck():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = K.make_app(["monday"])
    calls, now = [], {"parts": [], "also": [{"name": "Browser", "ok": True, "detail": "Google Chrome"}]}
    refuse = [None]

    class Bridge:
        def get(self, path, done):
            calls.append(("GET", path))
            done(now, None)

        def post(self, path, body=None, done=None):
            calls.append(("POST", path))
            done({"ok": True}, None) if not refuse[0] else done(None, refuse[0])
    win = type("Win", (), {"bridge": Bridge()})()

    def part(state, detail, key="ear"):
        now["parts"] = [{"key": key, "name": "Monday's ear", "what": "Hears you.", "size": 268_100_000, "done": 0, "state": state, "detail": detail, "here": state == "here"}]
    host = QWidget()
    lay = QVBoxLayout(host)
    first, page, seen = PartsCard(win, only_absent=True), PartsCard(win), []
    first.changed.connect(seen.append)
    lay.addWidget(first)
    lay.addWidget(page)
    host.show()
    part("absent", "268 MB")
    for c in (first, page):
        c.look()
    app.processEvents()
    line, dot, name, words, go = first.rows["ear"]
    assert first.isVisible() and seen == [True] and go.text() == "Get" and go.accessibleName() == "Get Monday's ear, 268 MB" and words.text() == "Hears you. 268 MB" and dot.state == "off"
    assert "Browser" in page.rows and "Browser" not in first.rows and page.rows["Browser"][4] is None
    part("getting", "134 of 268 MB")
    go.click()
    assert ("POST", "/api/parts/ear/get") in calls and go.text() == "Stop" and words.text() == "134 of 268 MB" and first.timer.isActive() and go is first.rows["ear"][4]
    part("stopped", "Stopped at 134 of 268 MB. Get goes on from there.")
    go.click()
    assert ("POST", "/api/parts/ear/stop") in calls and go.text() == "Get" and not first.timer.isActive()
    refuse[0] = "It needs 1.4 GB free on C:, and 0.8 GB is."
    go.click()
    assert refuse[0] in words.text() and dot.toolTip() == refuse[0]
    refuse[0] = None
    part("getting", "1 of 268 MB")
    first.look()
    assert first.timer.isActive() and "free on C:" not in words.text()
    part("here", "Here")
    first.look()
    page.look()
    assert not first.isVisibleTo(host) and seen[-1] is False and not first.timer.isActive() and page.isVisibleTo(host) and not page.rows["ear"][4].isVisibleTo(host)
    first._got(None, "no answer")
    assert "no answer" in first.err.text()
    print("qtparts self-check ok")


if __name__ == "__main__":
    _selfcheck()
    sys.exit(0)
