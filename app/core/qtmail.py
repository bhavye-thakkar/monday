"""The Mail page (2026-12-27, the owner: "we can see the mail … if ll clikc on it we can see the whole mail … we can add multiples"): every account's mail in one list, and a
click opens the whole of one. Core reads it (core/mail.py); the window's page (core/qtwindow.py MailScreen) holds this.

A mail is drawn by Qt's own text view from HTML that Core has made harmless; this view fetches nothing by itself, from the disk or the web, and a link opens in the owner's
browser, its real address shown under the pointer first.

    python -m core.qtmail --check      self-check, off screen, on invented mails
"""
import base64
import re
import sys
import time
import urllib.parse

from . import qtkit as K  # (puts PySide6 on the path first)
from PySide6.QtCore import QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFontMetricsF, QImage, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QTextBrowser, QVBoxLayout, QWidget

from .mail import Mail, shown

VIEWS = [("inbox", "Inbox"), ("unread", "Unread"), ("starred", "Starred"), ("sent", "Sent")]
SEARCH_MS, FRESH_S, ASK_S = 600, 60, 60  # ms after the last letter; the list is read again when the page opens after this long; a mail server may take this long
OLD_LOOK = re.compile(r"<(?:table|img|font)\b|\bcolor|bgcolor", re.I)  # a mail with a look of its own is shown on white paper, as it was made for; plain words on the page's own ground


def _empty(box):
    while box.count():
        w = box.takeAt(0).widget()
        w.hide()
        w.deleteLater()


class MailRow(QFrame):
    """One mail in the list: who, when, what it is about and how it begins; a dot and bold when it is unread."""
    opened = Signal(str)

    def __init__(self, r, sent=False, whose=False):
        super().__init__()
        self.r, self.who = r, ("To: " + (r.get("to") or "(nobody)")) if sent else r["from"]
        self.at = shown(r) + (f"  ·  {r['account']}" if whose else "")
        self.setFixedHeight(56)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"{'Unread mail' if r['unread'] else 'Mail'} from {self.who}: {r['subject']}, {self.at}")

    def paintEvent(self, _e):
        p, r, w = QPainter(self), self.r, self.width()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.underMouse() or self.hasFocus():
            p.setPen(K.QPen(K.QColor(K.ORANGE), 1.5) if self.hasFocus() else Qt.PenStyle.NoPen)
            p.setBrush(K.alpha("#ffffff", 0.05))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 9, 9)
        if r["unread"]:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(K.QColor(K.BLUE))
            p.drawEllipse(QRectF(9, 16, 7, 7))
        x, right = 26, w - 12
        small, name, subject, words = K.font(12, 400), K.font(13.5, 700 if r["unread"] else 500), K.font(13, 600 if r["unread"] else 400), K.font(13, 400)

        def put(text, f, color, left, y, room):
            m = QFontMetricsF(f)
            text = m.elidedText(text, Qt.TextElideMode.ElideRight, room)
            p.setFont(f)
            p.setPen(K.QColor(color))
            p.drawText(QRectF(left, y, room, 20), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
            return m.horizontalAdvance(text)
        at_w = QFontMetricsF(small).horizontalAdvance(self.at) + 2
        put(self.at, small, K.TEXT_3, right - at_w, 9, at_w)
        right -= at_w + 6
        for has, icon, color in ((r["attachments"], "paperclip", K.TEXT_3), (r["starred"], "star", K.AMBER)):
            if has:
                right -= 16
                K.paint_icon(p, icon, QRectF(right, 12, 13, 13), color)
        put(self.who, name, K.TEXT, x, 9, max(20, right - x - 10))
        used = put(r["subject"], subject, K.TEXT if r["unread"] else K.TEXT_2, x, 29, w - 12 - x)
        if r["start"] and x + used + 60 < w - 12:
            put("  " + r["start"], words, K.TEXT_3, x + used, 29, w - 12 - x - used)
        p.end()

    def enterEvent(self, _e):
        self.update()

    def leaveEvent(self, _e):
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.opened.emit(self.r["id"])

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            return self.opened.emit(self.r["id"])
        if e.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            return self.focusNextPrevChild(e.key() == Qt.Key.Key_Down) and None
        super().keyPressEvent(e)


class Paper(QTextBrowser):
    """A mail's words as tall as they are (the page scrolls, not this), its pictures no wider than itself."""

    def __init__(self):
        super().__init__()
        self.setOpenLinks(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.document().setDocumentMargin(22)
        self.document().documentLayout().documentSizeChanged.connect(lambda _s: self._fit())
        self.setAccessibleName("The mail")

    def show_mail(self, words):
        white = bool(OLD_LOOK.search(words))
        ground, ink, link = ("#ffffff", "#202124", "#1a56c4") if white else ("#15171a", K.TEXT, K.BLUE)
        self.setStyleSheet(f"QTextBrowser {{ background: {ground}; color: {ink}; border: 0; border-radius: 12px; }}")
        self.document().setDefaultStyleSheet(f"body {{ color: {ink}; }} a {{ color: {link}; }}")
        self.document().setDefaultFont(K.font(14))
        self.setHtml(f"<body>{words}</body>")
        self._fit()

    def _fit(self):
        self.setFixedHeight(max(120, int(self.document().size().height()) + 1 + max(0, self.height() - self.viewport().height())))  # (its frame, and a wide mail's bar)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def wheelEvent(self, e):
        e.ignore()  # (the page's)

    def loadResource(self, _kind, url):
        """Only a picture that came inside the HTML; never a file of this PC, never the web."""
        m = re.match(r"data:image/[\w.+-]+;base64,(.+)", url.toString(), re.S)
        img = QImage.fromData(base64.b64decode(m[1])) if m else QImage()
        room = max(200, self.viewport().width() - 50)
        return img.scaledToWidth(room, Qt.TransformationMode.SmoothTransformation) if img.width() > room else img


class MailPage(QWidget):
    def __init__(self, bridge):
        super().__init__()
        self.bridge, self.accounts, self.rows_, self.page_no, self.asked, self.read_at, self.mail, self.whole_id = bridge, [], [], 0, 0, 0.0, None, None
        self.go_next = False  # the next list may bring the owner's browser on the screen
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)
        self.note = K.Notice("", "red")
        # an account
        self.add_card = K.Card("Add a mail account", "Your mail comes straight from your mail service to this PC: no AI and no other company is in between, and nothing is marked read, sent or deleted. "
                               "You can add as many accounts as you like.")
        line = QHBoxLayout()
        line.setSpacing(8)
        self.address = K.field("you@gmail.com", "Your mail address")
        self.password = K.field("Its app password", "The app password of this mail account", secret=True)
        self.server = K.field("Its mail server", "The mail server's name, like mail.example.com", width=190)
        self.server.hide()
        self.add_btn = K.Button("Add", "primary", name="Add this mail account")
        for w, grow in ((self.address, 1), (self.password, 1), (self.server, 0), (self.add_btn, 0)):
            line.addWidget(w, grow)
        self.add_card.lay.addLayout(line)
        low = QHBoxLayout()
        low.setSpacing(8)
        self.how = K.label("", 12.5, 400, K.TEXT_3, wrap=True)
        self.help = K.Button("Make an app password", "link", name="Open the page where your mail service makes app passwords")
        low.addWidget(self.how, 1)
        low.addWidget(self.help)
        self.add_card.lay.addLayout(low)
        self.by_web = K.Button("Use my browser instead: no password", "secondary", icon_name="globe", name="Read the mail I am signed in to in my own browser, on the screen")
        self.by_web.clicked.connect(self._by_web)
        self.by_web_say = K.label("You don't know the password, or don't want to type one? Monday opens Gmail in your own browser, where you are signed in, and reads it there, on the screen.",
                                  12.5, 400, K.TEXT_3, wrap=True)
        self.add_card.lay.addWidget(self.by_web_say)
        self.add_card.lay.addWidget(self.by_web, 0, Qt.AlignmentFlag.AlignLeft)
        self.have = QVBoxLayout()  # the accounts there are, each with its Remove
        self.have.setSpacing(6)
        self.add_card.lay.addLayout(self.have)
        self.address.textChanged.connect(lambda _t: self._service())
        self.address.returnPressed.connect(self.password.setFocus)
        self.password.returnPressed.connect(self._add)
        self.server.returnPressed.connect(self._add)
        self.add_btn.clicked.connect(self._add)
        self.help.clicked.connect(lambda: self._open(self.help_at))
        # the list
        self.list_ = QWidget()
        b = QVBoxLayout(self.list_)
        b.setContentsMargins(0, 0, 0, 0)
        b.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.views = K.Segmented(VIEWS, "inbox", "Which mail is shown")
        self.whose = K.dropdown([("", "Every account")], "", "Whose mail is shown", 180)
        self.again = K.IconButton("refresh", "Look for new mail", 32, square=True)
        self.set_btn = K.Button("Accounts", "secondary", icon_name="plus", name="Add or remove a mail account")
        self.set_btn.clicked.connect(lambda: (self.add_card.setVisible(self.add_card.isHidden()), self.address.setFocus() if self.add_card.isVisible() else None))
        top.addWidget(self.views)
        top.addStretch(1)
        top.addWidget(self.again)
        top.addWidget(self.set_btn)
        b.addLayout(top)
        self.q = K.field("Search all your mail", "Search all your mail")
        find = QHBoxLayout()
        find.setSpacing(8)
        find.addWidget(self.q, 1)
        find.addWidget(self.whose)
        b.addLayout(find)
        self.state = K.label("", 12.5, 400, K.TEXT_3, wrap=True)
        b.addWidget(self.state)
        self.go_btn = K.Button("Read my mail now", "primary", name="Open my mail in my browser and read it there")
        self.go_btn.clicked.connect(self._go)
        self.go_btn.hide()
        b.addWidget(self.go_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(2)
        b.addLayout(self.rows)
        self.more = K.Button("Older mail", "secondary", name="Show older mail")
        self.more.hide()
        b.addWidget(self.more, 0, Qt.AlignmentFlag.AlignHCenter)
        # the whole mail
        self.reader = QWidget()
        r = QVBoxLayout(self.reader)
        r.setContentsMargins(0, 0, 0, 0)
        r.setSpacing(10)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.back = K.Button("All mail", "secondary", icon_name="chevron_left", name="Back to the list (Esc)")
        self.reply_btn = K.Button("Reply", "secondary", name="Write an answer in your browser: you send it yourself")
        self.web = K.Button("Open in Gmail", "ghost", name="Open this mail in Gmail, in your browser")
        self.back.clicked.connect(self.close_mail)
        self.reply_btn.clicked.connect(self._reply)
        self.web.clicked.connect(lambda: self._open((self.mail or {}).get("web")))
        bar.addWidget(self.back)
        bar.addStretch(1)
        bar.addWidget(self.web)
        bar.addWidget(self.reply_btn)
        r.addLayout(bar)
        self.subject = K.label("", 19, 700, wrap=True, select=True)
        self.people = K.label("", 12.5, 400, K.TEXT_2, wrap=True, select=True)
        r.addWidget(self.subject)
        r.addWidget(self.people)
        self.files = QVBoxLayout()
        self.files.setSpacing(6)
        r.addLayout(self.files)
        pics = QHBoxLayout()
        self.pics_say = K.label("", 12.5, 400, K.TEXT_3, wrap=True)
        self.pics = K.Button("Show pictures", "secondary", height=28, name="Load this mail's pictures from the web")
        self.pics.clicked.connect(lambda: self.open_mail(self.whole_id, True))
        pics.addWidget(self.pics_say, 1)
        pics.addWidget(self.pics)
        r.addLayout(pics)
        self.paper = Paper()
        self.paper.anchorClicked.connect(lambda u: self._open(u.toString()))
        self.paper.highlighted.connect(lambda u: self.where.setText(u.toString()[:200] if isinstance(u, QUrl) else str(u)[:200]))
        r.addWidget(self.paper)
        self.where = K.label("", 12, 400, K.TEXT_3)
        r.addWidget(self.where)
        for w in (self.note, self.add_card, self.list_, self.reader):
            v.addWidget(w)
        v.addStretch(1)
        self.reader.hide()
        self.add_card.hide()
        self.later = QTimer(self)
        self.later.setSingleShot(True)
        self.later.setInterval(SEARCH_MS)
        self.later.timeout.connect(self.fill)
        self.q.textChanged.connect(lambda _t: self.later.start())
        self.q.returnPressed.connect(self._go)
        self.views.changed.connect(lambda _v: self._go())
        self.whose.currentIndexChanged.connect(lambda _i: self.fill())
        self.again.clicked.connect(self._go)
        self.more.clicked.connect(lambda: self.fill(self.page_no + 1))
        self._service()

    # -- the accounts
    def load(self):
        self.bridge.get("/api/mail/accounts", self._have)

    def _have(self, d, err):
        if err:
            return self.note.say(f"Couldn't read your mail accounts: {err}")
        new, self.accounts = d["accounts"], d["accounts"]
        _empty(self.have)
        for a in new:
            off = K.Button("Remove", "ghost", height=26, name=f"Take {a['address']} out of Monday")
            off.clicked.connect(lambda _=False, a=a: self.bridge.call("DELETE", f"/api/mail/accounts/{a['id']}", None, lambda _d, e: self.note.say(e) if e else self._changed()))
            line, h = QWidget(), QHBoxLayout()
            line.setLayout(h)
            h.setContentsMargins(0, 0, 0, 0)
            h.addWidget(K.label(a["address"], 13, 600))
            h.addWidget(K.label(a["service"], 12.5, 400, K.TEXT_3), 1)
            h.addWidget(off)
            self.have.addWidget(line)
        held = self.whose.currentData()
        self.whose.blockSignals(True)
        self.whose.clear()
        for i, t in [("", "Every account"), *((a["id"], a["address"]) for a in new)]:
            self.whose.addItem(t, i)
        self.whose.setCurrentIndex(max(0, self.whose.findData(held)))
        self.whose.blockSignals(False)
        self.whose.setVisible(len(new) > 1)
        for w in (self.by_web, self.by_web_say):
            w.setVisible(not any(a["id"] == "web" for a in new))
        self.list_.setVisible(bool(new) and self.reader.isHidden())
        if not new:
            self.reader.hide()
            self.add_card.show()
        elif time.monotonic() - self.read_at > FRESH_S and self.reader.isHidden():
            self.fill()

    def _changed(self):
        self.read_at = 0.0
        self.load()

    def _service(self):
        s = Mail.service(self.address.text() if "@" in self.address.text() else "@gmail.com")  # (nothing typed yet: most people's)
        self.help_at = s["help"]
        gmail = s["service"] == "Gmail"
        self.how.setText("Google gives an app password to accounts with 2-Step Verification: 16 letters, for this alone. Your normal password doesn't work here, and Monday never asks for it." if gmail else
                         f"{s['service']} makes an app password for you; your normal password usually doesn't work here." if s["help"] else
                         f"For {s['service']}, type the mail password. If Monday can't find the mail server by itself, it asks for its name.")
        self.help.setVisible(bool(s["help"]))

    def _add(self):
        address, pw = self.address.text().strip(), self.password.text()
        if not address or not pw.strip():
            return self.note.say("Type the mail address and its app password.")
        self.note.say("")
        self.add_btn.setEnabled(False)
        self.add_btn.setText("Signing in…")

        def done(_d, err):
            self.add_btn.setEnabled(True)
            self.add_btn.setText("Add")
            if err:
                self.server.setVisible(self.server.isVisible() or "server's name" in str(err))
                return self.note.say(str(err))
            for f in (self.address, self.password, self.server):
                f.clear()
            self.server.hide()
            self.add_card.hide()
            self._changed()
        self.bridge.call("PUT", "/api/mail/accounts", {"address": address, "password": pw, "server": self.server.text().strip() or None}, done, ASK_S)

    # -- the list
    def _by_web(self):
        def done(_d, err):
            if err:
                return self.note.say(str(err))
            self.add_card.hide()
            self.go_next = True
            self._changed()
        self.bridge.call("PUT", "/api/mail/web", None, done)

    def _go(self):
        """Asked for by a click or Enter: the mail in the owner's browser is read anew, on the screen."""
        self.go_next = True
        self.fill()

    def fill(self, page=0):
        page, go, self.go_next = page if isinstance(page, int) and not isinstance(page, bool) else 0, self.go_next, False
        self.later.stop()
        self.asked += 1
        mine, self.read_at = self.asked, time.monotonic()
        self.state.setText("Reading your mail…")
        self.bridge.post("/api/mail/list", {"view": self.views.value, "account": self.whose.currentData() or None, "q": self.q.text().strip() or None, "page": page, "go": go},
                         lambda d, e: self._filled(d, e, page) if mine == self.asked else None, ASK_S)

    def _filled(self, d, err, page):
        if err:
            self.read_at = 0.0
            return self.state.setText(f"Your mail couldn't be read: {err}")
        self.page_no = page
        if not page:
            self.rows_ = []
            _empty(self.rows)
        have = {r["id"] for r in self.rows_}
        for r in d["rows"]:
            if r["id"] not in have:  # (new mail moves the older ones on by one)
                self.rows_.append(r)
                row = MailRow(r, self.views.value == "sent", len(self.accounts) > 1 and not self.whose.currentData())
                row.opened.connect(self.open_mail)
                self.rows.addWidget(row)
        self.more.setVisible(d["more"])
        self.go_btn.setVisible(bool(d.get("asleep")))
        if d.get("asleep"):
            self.state.setText("Monday opens your mail in your own browser and reads it there: that happens on your screen, so only when you say so.")
            return self.state.show()
        what = {"unread": "No unread mail.", "starred": "No starred mail.", "sent": "Nothing sent from here."}.get(self.views.value, "No mail here.")
        self.state.setText("  ".join(f"{a}: {why}" for a, why in d["problems"].items()) or ("" if self.rows_ else f"No mail matches “{self.q.text().strip()}”." if self.q.text().strip() else what))
        self.state.setVisible(bool(self.state.text()))

    # -- a whole mail
    def open_mail(self, mid, pictures=False):
        if not mid:
            return
        self.whole_id, self.asked = mid, self.asked + 1
        mine, r = self.asked, next((x for x in self.rows_ if x["id"] == mid), None)
        if not pictures:
            self.mail = None
            self.subject.setText(r["subject"] if r else "Opening the mail…")
            self.people.setText(f"{r['from']}  ·  {shown(r)}" if r else "")
            self._clear_files()
            for w in (self.pics, self.pics_say, self.web, self.reply_btn, self.paper):
                w.hide()
            self.list_.hide()
            self.add_card.hide()
            self.reader.show()
            self.back.setFocus()
        else:
            self.pics.setEnabled(False)
            self.pics.setText("Loading…")
        self.bridge.post("/api/mail/read", {"id": mid, "pictures": pictures}, lambda d, e: self._read(d, e) if mine == self.asked else None, ASK_S)

    def _read(self, d, err):
        self.pics.setEnabled(True)
        self.pics.setText("Show pictures")
        if err:
            return self.people.setText(f"This mail couldn't be opened: {err}")
        self.mail = m = d["mail"]
        name = lambda p: f"{p['name']} <{p['address']}>" if p["name"] and p["address"] else p["name"] or p["address"]  # noqa: E731
        r = next((x for x in self.rows_ if x["id"] == m["id"]), None)
        self.subject.setText(m["subject"])
        self.people.setText("\n".join(x for x in (f"From {name(m['from'])}" + (f"  ·  {shown(r)}" if r else ""), "To " + ", ".join(map(name, m["to"][:12])) if m["to"] else "",
                                                 "Copy to " + ", ".join(map(name, m["cc"][:12])) if m["cc"] else "") if x))
        self._clear_files()
        for a in m["attachments"]:
            b = K.Button(f"{a['name']}  ·  {size(a['size'])}", "secondary", icon_name="paperclip", height=30, name=f"Save {a['name']} to Downloads")
            b.clicked.connect(lambda _=False, a=a, b=b: self._save(a, b))
            self.files.addWidget(b, 0, Qt.AlignmentFlag.AlignLeft)
        n = m["pictures"]
        self.pics_say.setText(f"{n} picture{'s' if n != 1 else ''} from the web {'are' if n != 1 else 'is'} not loaded: loading {'them' if n != 1 else 'it'} tells the sender that you opened this mail." if n else "")
        for w in (self.pics, self.pics_say):
            w.setVisible(bool(n))
        self.web.setVisible(bool(m.get("web")))
        self.reply_btn.show()
        self.paper.show()
        self.paper.show_mail(m["html"] or "<i>This mail has no words.</i>")

    def _clear_files(self):
        _empty(self.files)

    def _save(self, a, b):
        if b.property("path"):
            return K.reveal(b.property("path"))
        b.setEnabled(False)

        def done(d, err):
            b.setEnabled(True)
            if err:
                return self.note.say(f"{a['name']} couldn't be saved: {err}")
            b.setProperty("path", d["path"])
            b.setText(f"{a['name']}  ·  saved, show it in Downloads")
        self.bridge.post("/api/mail/save", {"id": self.whole_id, "i": a["i"]}, done, ASK_S)

    def _reply(self):
        """An answer begun in the owner's own mail: Monday sends nothing."""
        m = self.mail
        if not m:
            return
        subject = m["subject"] if re.match(r"re:", m["subject"], re.I) else f"Re: {m['subject']}"
        put = lambda **k: urllib.parse.urlencode(k, quote_via=urllib.parse.quote)  # noqa: E731
        who = (m.get("reply") or m["from"])["address"]
        gmail = next((a for a in self.accounts if a["address"] == m["account"] and a["service"] == "Gmail"), None)
        if m["id"].startswith("web:"):  # (their browser: the account that is signed in there)
            return self._open(f"https://mail.google.com/mail/?{put(**({'authuser': m['account']} if '@' in m['account'] else {}), view='cm', fs='1', to=who, su=subject)}")
        self._open(f"https://mail.google.com/mail/?{put(authuser=m['account'], view='cm', fs='1', to=who, su=subject)}" if gmail else
                   f"mailto:{urllib.parse.quote(who, safe='@')}?{put(subject=subject)}")

    @staticmethod
    def _open(url):
        if url and re.match(r"(?:https?://|mailto:)", url, re.I):
            QDesktopServices.openUrl(QUrl(url))

    def close_mail(self):
        self.asked += 1
        self.mail, was = None, self.whole_id
        self.reader.hide()
        self.paper.clear()
        self.list_.setVisible(bool(self.accounts))
        if not self.rows_:
            return self.fill()
        for i in range(self.rows.count()):
            w = self.rows.itemAt(i).widget()
            if w.r["id"] == was:
                w.setFocus()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Escape, Qt.Key.Key_Back) and self.reader.isVisible():
            return self.close_mail()
        super().keyPressEvent(e)

    def ask(self, d):
        """What was asked of Monday ("show my mail", "open the mail from …"): one mail, or a list."""
        if d.get("add"):
            self.add_card.show()
        if d.get("id"):
            return self.open_mail(d["id"])
        if self.reader.isVisible():
            self.close_mail()
        self.views.set_value(d.get("view") or "inbox")
        self.q.blockSignals(True)
        self.q.setText(d.get("q") or "")
        self.q.blockSignals(False)
        if self.accounts:
            self.fill()
        else:
            self.read_at = 0.0  # (its accounts are still being asked: `_have` fills it)


def size(n):
    return f"{n / 2 ** 20:.1f} MB" if n >= 2 ** 20 else f"{max(1, round(n / 1024))} KB"


def _selfcheck():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtTest import QTest
    app, bad = K.make_app(["monday"]), []

    def check(name, ok, got=""):
        print("ok  " if ok else "FAIL", name, "" if ok else got)
        bad.extend([] if ok else [name])
    row = lambda i, **k: {"id": f"a1:SU5CT1g=:{i}", "account": "asha@gmail.com", "from": f"Sender {i}", "address": f"s{i}@x.example", "to": "Asha", "subject": f"Subject {i}", "start": "It begins here " * 9,  # noqa: E731
                          "at": time.time() - 3600 * i, "unread": i == 1, "starred": i == 2, "attachments": i == 1, **k}
    whole = {"id": row(1)["id"], "account": "asha@gmail.com", "subject": "Subject <b>1</b>", "from": {"name": "Sender 1", "address": "s1@x.example"}, "to": [{"name": "", "address": "asha@gmail.com"}], "cc": [],
             "html": '<p style="color: #333">Hello</p><img src="file:///c:/windows/win.ini"><a href="https://shop.example/">shop</a>' + "<p>line</p>" * 60, "text": "Hello", "pictures": 2,
             "attachments": [{"i": 0, "name": "plan.pdf", "size": 2048, "type": "application/pdf"}], "web": "https://mail.google.com/x"}
    accs, calls, opened = [], [], []
    says = {"add": "Gmail didn't take that. It needs an app password", "more": True, "rows": [row(1), row(2), row(3)]}

    class Bridge:
        def call(self, method, path, body=None, done=None, timeout=None):
            calls.append((method, path, body))
            if (method, path) == ("PUT", "/api/mail/web"):
                accs.append({"id": "web", "address": "Your browser", "service": "Gmail, read on the screen"})
            elif method == "PUT":
                if says["add"]:
                    return done(None, says["add"])
                accs.append({"id": f"a{len(accs) + 1}", "address": body["address"], "service": "Gmail"})
            if method == "DELETE":
                accs.pop()
            got = {"/api/mail/accounts": {"accounts": list(accs)}, "/api/mail/list": {"rows": says["rows"], "more": says["more"], "problems": {}, "asleep": says.get("asleep", False)}, "/api/mail/read": {"mail": {**whole, "pictures": 0 if (body or {}).get("pictures") else 2}},
                   "/api/mail/save": {"path": r"C:\x\plan.pdf"}}.get(path, {})
            done and done(got, None)

        def get(self, path, done):
            self.call("GET", path, None, done)

        def post(self, path, body=None, done=None, timeout=None):
            self.call("POST", path, body, done, timeout)
    MailPage._open = staticmethod(lambda u: opened.append(u))
    pg = MailPage(Bridge())
    pg.resize(900, 700)
    pg.show()
    pg.load()
    check("no account yet: only how to add one", pg.add_card.isVisible() and pg.help.isVisible() and not pg.list_.isVisible() and not any(c[1].endswith("list") for c in calls))
    pg.address.setText("asha@gmail.com")
    pg.help.click()
    # no password: their own browser, where they are signed in (docs/adr/0069)
    usual, says["add"] = says, ""
    says = {"add": "", "more": False, "rows": [], "asleep": True}
    pg.by_web.click()
    check("“use my browser”: asked for, and its mail read at once", ("PUT", "/api/mail/web", None) in calls and calls[-1][1].endswith("list") and calls[-1][2]["go"] and not pg.add_card.isVisible(), calls[-3:])
    pg.fill()
    check("the Mail page alone never brings the browser on the screen: it says so and waits for a click", not calls[-1][2]["go"] and pg.go_btn.isVisible() and "when you say so" in pg.state.text(), pg.state.text())
    says["rows"], says["asleep"] = [{**usual["rows"][0], "id": "web:0", "said_at": "Dec 27"}], False
    pg.go_btn.click()
    check("… and on that click it is read", calls[-1][2]["go"] and not pg.go_btn.isVisible() and pg.rows.count() == 1 and pg.rows.itemAt(0).widget().at == "Dec 27", calls[-1])
    accs.clear()
    says = usual
    says["add"] = "Gmail didn't take that. It needs an app password"
    pg.load()
    check("a Gmail address: where its app password is made, in the owner's browser", opened == ["https://myaccount.google.com/apppasswords"] and "2-Step" in pg.how.text() and pg.password.echoMode() == pg.password.EchoMode.Password, opened)
    pg.password.setText("abcd efgh")
    pg.add_btn.click()
    check("a wrong password is said, and what was typed stays", "app password" in pg.note.text_label.text() and pg.password.text() == "abcd efgh" and pg.add_btn.isEnabled(), pg.note.text_label.text())
    says["add"] = "I couldn't reach imap.x.example. Type your mail server's name too, for example mail.example.com."
    pg.add_btn.click()
    check("a server Monday can't find: asked for", pg.server.isVisible())
    says["add"] = None
    pg.add_btn.click()
    check("added: its password gone from the field, its mail shown", pg.password.text() == "" and not pg.add_card.isVisible() and pg.list_.isVisible() and pg.rows.count() == 3 and pg.more.isVisible(), pg.rows.count())
    check("one account: no choice of whose mail", not pg.whose.isVisible())
    says["rows"] = [row(3), row(4)]
    pg.more.click()
    check("older mail goes under it, none twice", [r["subject"] for r in pg.rows_] == ["Subject 1", "Subject 2", "Subject 3", "Subject 4"] and calls[-1][2]["page"] == 1, calls[-1])
    first = pg.rows.itemAt(0).widget()
    app.processEvents()
    QTest.mouseClick(first, Qt.MouseButton.LeftButton)
    app.processEvents()
    check("a click opens the whole mail in place of the list", pg.reader.isVisible() and not pg.list_.isVisible() and pg.paper.toPlainText().count("line") == 60 and pg.subject.text() == "Subject <b>1</b>", pg.subject.text())
    check("all of it, the page scrolls", pg.paper.height() > 1000 and not pg.paper.verticalScrollBar().maximum(), (pg.paper.height(), pg.paper.verticalScrollBar().maximum()))
    check("nothing is read from this PC's disk or the web for it", pg.paper.loadResource(2, QUrl("file:///c:/windows/win.ini")).isNull() and pg.paper.loadResource(2, QUrl("https://x.example/a.png")).isNull())
    check("its pictures wait for the owner, who is told why", pg.pics.isVisible() and "tells the sender" in pg.pics_say.text())
    pg.pics.click()
    check("… and come on a click", calls[-1][2] == {"id": whole["id"], "pictures": True} and not pg.pics.isVisible(), calls[-1])
    b = pg.files.itemAt(0).widget()
    b.click()
    check("an attachment is saved on a click", calls[-1][1] == "/api/mail/save" and "saved" in b.text(), b.text())
    pg.reply_btn.click()
    pg.paper.anchorClicked.emit(QUrl("https://shop.example/"))
    check("an answer is begun in the owner's Gmail; a link opens in their browser", "view=cm" in opened[-2] and "to=s1%40x.example" in opened[-2] and "su=Re%3A%20Subject" in opened[-2] and opened[-1] == "https://shop.example/", opened[-2:])
    pg.mail = {"id": "web:1:0", "subject": "Keys", "from": {"name": "", "address": "a@x.example"}, "reply": {"name": "", "address": "help@x.example"}, "account": "asha@work.example"}
    pg._reply()
    check("… from the address the mail came to, and to the one it asks for", "authuser=asha%40work.example" in opened[-1] and "to=help%40x.example" in opened[-1], opened[-1])
    pg.back.setFocus()
    QTest.keyClick(pg, Qt.Key.Key_Escape)
    check("Esc: back to the list, at that mail", pg.list_.isVisible() and not pg.reader.isVisible() and pg.paper.toPlainText() == "")
    pg.set_btn.click()
    pg.address.setText("ravi@gmail.com")
    pg.password.setText("x")
    pg.add_btn.click()
    check("a second account beside it: whose mail can be chosen, each row says it", pg.whose.isVisible() and pg.whose.count() == 3 and "asha@gmail.com" in pg.rows.itemAt(0).widget().at, pg.whose.count())
    says["rows"] = []
    pg.ask({"q": "tea", "view": "unread"})
    check("asked of Monday in words: that search, of every account", calls[-1][2] == {"view": "unread", "account": None, "q": "tea", "page": 0, "go": False} and "tea" in pg.state.text(), (calls[-1], pg.state.text()))
    pg.ask({"id": whole["id"]})
    check("… or that very mail", pg.reader.isVisible() and pg.paper.toPlainText().startswith("Hello"))
    pg.grab()
    print("qtmail self-check:", "OK" if not bad else f"{len(bad)} FAILED: {bad}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    _selfcheck()
