"""The owner's mail, read in Monday (2026-12-27, the owner: "we can see the mail … if im seeing the mail then if ll clikc on it we can see the whole mail", "we can add
multiples", "it should work after i logged out of the claude too"): any number of accounts, each over IMAP with an app password the owner makes at their mail service and types
into Monday's own window. No AI, no other service and no Claude is in between.

- Read only, by the protocol itself: a folder is opened with EXAMINE and a mail fetched with BODY.PEEK, so nothing is marked read, moved, sent or deleted.
- The addresses and app passwords are encrypted with Windows' own data protection (this Windows user on this PC) in data/mail/accounts.bin; they reach no page, log, event or model.
- A mail is data. Its HTML is rebuilt from a list of harmless tags (`clean`): no script, form, frame or style sheet, no file or network address in a picture. Pictures from
  the web, which tell the sender that and when a mail was opened, are only counted until the owner asks to see them; then Core fetches them itself, from public addresses.
- An attachment is saved to Downloads when the owner says so, marked as from the internet, so Windows and Office are careful with it.
- Without any password (2026-12-28, the owner: "i also dont know the password so it'll just go to the screen and do the things"): `Web` opens their mail in their own browser,
  where they are signed in, and reads the page as a screen reader does. Its sign-in stays theirs: a sign-in page is told, never filled in.
"""
import asyncio
import base64
import contextlib
import contextvars
import email
import email.policy
import email.utils
import hashlib
import html
import imaplib
import ipaddress
import json
import re
import socket
import threading
import time
import urllib.parse
from collections import OrderedDict
from html.parser import HTMLParser
from pathlib import Path

from . import chats, computer, files, probes
from .google import _dpapi

GMAIL_HELP = "https://myaccount.google.com/apppasswords"
SERVERS = {  # a mail address's end -> (the service, its server, where its app password is made)
    **dict.fromkeys(("gmail.com", "googlemail.com"), ("Gmail", "imap.gmail.com", GMAIL_HELP)),
    **dict.fromkeys(("yahoo.com", "yahoo.co.in", "yahoo.in", "ymail.com", "rocketmail.com"), ("Yahoo", "imap.mail.yahoo.com", "https://login.yahoo.com/account/security")),
    **dict.fromkeys(("icloud.com", "me.com", "mac.com"), ("iCloud", "imap.mail.me.com", "https://account.apple.com/account/manage")),
    "aol.com": ("AOL", "imap.aol.com", "https://login.aol.com/account/security"), "fastmail.com": ("Fastmail", "imap.fastmail.com", "https://app.fastmail.com/settings/security"),
    "zoho.com": ("Zoho", "imap.zoho.com", "https://accounts.zoho.com/home#security/app_password"), "zoho.in": ("Zoho", "imap.zoho.in", "https://accounts.zoho.in/home#security/app_password"),
    **dict.fromkeys(("gmx.com", "gmx.net", "gmx.de"), ("GMX", "imap.gmx.com", "https://www.gmx.com/"))}
MICROSOFT = re.compile(r"@(?:outlook|hotmail|live|msn)\.", re.I)  # (no app password signs in there since September 2024)
VIEWS = ("inbox", "unread", "starred", "sent")
PAGE_ROWS = 30
ROW_BYTES = 16000        # of each mail for its line in the list: its heading and the start of its words
CALL_S = 20              # one answer of the mail server
KEEP_S = 240             # a connection used this lately is used again: the next click answers at once
KEPT_MAILS, KEPT_BYTES = 6, 8_000_000   # mails kept in memory for their attachments and pictures, and the biggest such
INLINE_MAX, PICTURES_MAX, PICTURE_BYTES = 12_000_000, 40, 4_000_000
WIDE = 660               # a picture or table wider than the page is made to fit it
INVISIBLE = re.compile(r"[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")


_browser = contextvars.ContextVar("mail_browser", default=False)


class MailError(Exception):
    """Something the owner can act on, in words (never a password, never a stack trace)."""


# -- a mail's words, made harmless ----------------------------------------------------------------------------------------------------------------
_KEEP = frozenset("a abbr address b big blockquote br center cite code dd del div dl dt em font h1 h2 h3 h4 h5 h6 hr i ins li ol p pre s small span strike strong sub sup table "
                  "tbody td tfoot th thead tr tt u ul".split())
_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_DROP = frozenset("script style title object embed iframe frame frameset applet svg math template noscript select textarea audio video canvas".split())  # (with what is in them)
_ATTRS = frozenset("align valign bgcolor color width height border cellpadding cellspacing colspan rowspan face size start type dir".split())
_CSS = re.compile(r"(?:^|;)\s*(color|background-color|font-weight|font-style|font-size|font-family|text-align|text-decoration|vertical-align|white-space|line-height|"
                  r"(?:margin|padding)(?:-(?:top|right|bottom|left))?|border(?:-(?:top|right|bottom|left))?(?:-(?:color|width|style))?)\s*:\s*([^;]+)", re.I)
_BACK = re.compile(r"(?:^|;)\s*background\s*:\s*(#[0-9a-f]{3,8}|rgb\([\d,\s]+\)|[a-z]+)\s*(?:;|$)", re.I)
_HIDDEN = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|(?:max-)?height\s*:\s*0(?:px)?\s*(?:;|$)|font-size\s*:\s*0(?:px)?\s*(?:;|$)|mso-hide\s*:\s*all", re.I)


class _Clean(HTMLParser):
    def __init__(self, inline, pictures):
        super().__init__(convert_charrefs=True)
        self.out, self.inline, self.pictures, self.waiting = [], inline, pictures, []
        self.skip, self.deep = None, 0  # the tag whose inside is left out, and how many of the same are open in it

    def _style(self, css):
        kept = [f"{k.lower()}: {v.strip()}" for k, v in _CSS.findall(css) if not re.search(r"[<>\\]|url\s*\(|expression|javascript", v, re.I)]
        back = _BACK.search(css)
        return "; ".join(kept + ([f"background-color: {back[1]}"] if back else []))

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if self.skip:
            self.deep += tag == self.skip
            return
        if tag not in _VOID and (tag in _DROP or _HIDDEN.search(a.get("style", ""))):
            self.skip, self.deep = tag, 1
            return
        if tag == "img":
            return self._picture(a)
        if tag not in _KEEP:
            return
        keep = {k: v[:80] for k, v in a.items() if k in _ATTRS}
        if (keep.get("width") or "").removesuffix("px").isdigit() and int(keep["width"].removesuffix("px")) > WIDE:
            keep["width"] = "100%"
        css = self._style(a.get("style", ""))
        if css:
            keep["style"] = css
        if tag == "a" and re.match(r"(?:https?://|mailto:)", a.get("href", "").strip(), re.I):
            keep["href"] = a["href"].strip()
        self.out.append(f"<{tag}" + "".join(f' {k}="{html.escape(v)}"' for k, v in keep.items()) + ">")

    def handle_startendtag(self, tag, attrs):
        if tag in _VOID or tag not in _DROP:
            self.handle_starttag(tag, attrs)
            if tag not in _VOID:
                self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.skip:
            self.deep -= tag == self.skip
            self.skip = None if self.deep <= 0 else self.skip
        elif tag in _KEEP and tag not in _VOID:
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(html.escape(data))

    def _picture(self, a):
        src = a.get("src", "").strip()
        size = [int(m[0]) if (m := re.match(r"\d+", a.get(k, ""))) else None for k in ("width", "height")]
        if any(x is not None and x <= 2 for x in size):  # (a picture nobody can see: it only counts who opened the mail)
            return
        data = self.inline.get(urllib.parse.unquote(src[4:])) if src.lower().startswith("cid:") else src if re.match(r"data:image/(?:png|jpe?g|gif|webp|bmp);base64,", src, re.I) else None
        if data is None and re.match(r"https?://", src, re.I):
            data = self.pictures.get(src)
            if data is None:
                self.waiting.append(src)
        if data:
            w, h = size
            fits = {"width": WIDE} if w and w > WIDE else {k: v for k, v in (("width", w), ("height", h)) if v}
            self.out.append(f'<img src="{html.escape(data)}"' + "".join(f' {k}="{v}"' for k, v in fits.items()) + ">")
        elif a.get("alt", "").strip():
            self.out.append(f"<i>[{html.escape(a['alt'].strip()[:120])}]</i>")


def clean(words, inline=None, pictures=None):
    """A mail's HTML from the tags above alone -> (the HTML, the web addresses of the pictures left out of it)."""
    c = _Clean(inline or {}, pictures or {})
    c.feed(words)
    c.close()
    return "".join(c.out), list(dict.fromkeys(c.waiting))


def plain(words):
    """The words of HTML, on one line."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", clean(words)[0])).split())


def linked(text):
    """Plain words as HTML: their lines kept, their web addresses to click."""
    out = re.sub(r"https?://[^\s<>\"]+[^\s<>\".,;:!?)\]}']", lambda m: f'<a href="{m[0]}">{m[0]}</a>', html.escape(text, quote=False))
    return out.replace("\r\n", "\n").replace("\n", "<br>")


# -- one mail as it came ------------------------------------------------------------------------------------------------------------------------
def _said(msg, name):
    try:
        return " ".join(str(msg.get(name) or "").split())
    except Exception:  # (a heading no mail program should have written)
        return ""


def _people(msg, name):
    return [{"name": n.strip(' "\''), "address": a} for n, a in email.utils.getaddresses([_said(msg, name)]) if a or n]


def _content(part):
    try:
        return str(part.get_content())
    except Exception:  # (a letter set Python doesn't know, or a mail cut off for the list)
        return (part.get_payload(decode=True) or b"").decode("utf-8", "replace")


def _body(msg, first):
    """(its words, are they HTML) of the first kind there is."""
    try:
        part = msg.get_body(first)
    except Exception:
        part = None
    if part is None:
        part = next((p for p in msg.walk() if p.get_content_type() in ("text/html", "text/plain") and not p.get_filename()), None)
    return ("", False) if part is None else (_content(part), part.get_content_type() == "text/html")


def _attached(msg):
    """[(name, part)]: its attachments, not the pictures its words show."""
    shown = _body(msg, ("html", "plain"))[0]
    out = []
    for p in msg.walk():
        name = p.get_filename() or ("a mail.eml" if p.get_content_type() == "message/rfc822" else None)
        cid = str(p.get("Content-ID") or "").strip("<> ")
        if p.is_multipart() and p.get_content_type() != "message/rfc822" or not (name or p.get_content_disposition() == "attachment") or cid and f"cid:{cid}" in shown:
            continue
        out.append((name or "attachment", p))
    return out


def _bytes(part):
    if part.get_content_type() == "message/rfc822":
        return bytes(part.get_payload(0))
    return part.get_payload(decode=True) or b""


def whole(raw, pictures=None):
    """A whole mail -> what the window shows of it."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    words, is_html = _body(msg, ("html", "plain"))
    inline, room = {}, INLINE_MAX
    for p in msg.walk() if is_html else ():
        cid = str(p.get("Content-ID") or "").strip("<> ")
        if cid and p.get_content_maintype() == "image" and p.get_content_subtype() != "svg+xml":
            b = _bytes(p)
            if len(b) <= room:
                room -= len(b)
                inline[cid] = f"data:{p.get_content_type()};base64,{base64.b64encode(b).decode()}"
    shown, waiting = clean(words, inline, pictures) if is_html else (linked(words), [])
    return {"subject": _said(msg, "Subject") or "(no subject)", "from": (_people(msg, "From") or [{"name": "", "address": ""}])[0], "to": _people(msg, "To"), "cc": _people(msg, "Cc"),
            "message_id": _said(msg, "Message-ID").strip("<> "), "html": shown, "text": " ".join(INVISIBLE.sub("", plain(words) if is_html else words).split()) if is_html else words,
            "pictures": len(waiting), "waiting": waiting, "attachments": [{"i": i, "name": n, "size": len(_bytes(p)), "type": p.get_content_type()} for i, (n, p) in enumerate(_attached(msg))]}


def _row(raw, said):
    """A mail's line in the list, from its first ROW_BYTES and what the server says of it."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    words, is_html = _body(msg, ("plain", "html"))
    words = " ".join(INVISIBLE.sub("", plain(words) if is_html else words).split())
    at = imaplib.Internaldate2tuple(said)
    who = (_people(msg, "From") or [{"name": "", "address": ""}])[0]
    return {"from": who["name"] or who["address"] or "(nobody)", "address": who["address"], "to": ", ".join(p["name"] or p["address"] for p in _people(msg, "To")[:3]),
            "subject": _said(msg, "Subject") or "(no subject)", "start": words[:200], "at": time.mktime(at) if at else 0, "unread": b"\\Seen" not in said, "starred": b"\\Flagged" in said,
            "attachments": bool(re.search(rb'"attachment"', said, re.I))}


# -- the mail the owner's own browser is signed in to: no password (docs/adr/0069) ------------------------------------------------------------------
GMAIL = "https://mail.google.com/mail/"
WEB = {"id": "web", "address": "Your browser", "service": "Gmail, read on the screen"}
WEB_S, STILL_S, WEB_KEPT_S = 30, 0.4, 900  # a page of mail to come (a slow PC) · twice the same this long apart: it is all there · the rows read last are shown again this long
_WEB_AT = (r"\d{1,2}[:.]\d{2}(?:\s?[AaPp]\.?[Mm]\.?)?|[A-Z][a-z]{2,8}\.? \d{1,2}(?:, \d{4})?|\d{1,2} [A-Z][a-z]{2,8}\.?(?: \d{4})?|\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}")
_NONE = re.compile(r"No messages matched|No conversations|no new mail|Your (?:\w+ )?(?:tab|inbox) is empty|No (?:starred|sent) messages|Nothing in", re.I)
_BUTTONS = re.compile(r"(?:to me|show details|hide details|reply(?: all)?|forward|more|print all|in new window|add reaction|(?:not )?starred|show trimmed content|unsubscribe|translate to \w+|summari[sz]e this email)$", re.I)


ADDRESS = r"[^\s@<>()\"',;:]+@[^\s@<>()\"',;:]+\.[A-Za-z]{2,}"


def web_who(title):
    """The mail address a Gmail window's title names ("Inbox (2) - asha@example.com - Gmail"), None: none yet."""
    m = re.findall(rf"\s-\s({ADDRESS})\s-\s", str(title or ""))
    return m[-1] if m else None


def web_url(view="inbox", q=None, whose="u/0/"):
    """The address of a view of the owner's Gmail, or of a search in it. whose: which of the accounts the browser is signed in to."""
    words = " ".join(x for x in ({"unread": "is:unread in:inbox", "starred": "is:starred", "sent": "in:sent"}.get(view), q) if x)
    return f"{GMAIL}{whose}#" + (view if view in ("inbox", "starred", "sent") and not q else "search/" + urllib.parse.quote_plus(words))


def web_when(said, now=None):
    """"10:24 AM", "Dec 27", "27 Dec 2025", "3/4/25" as the page says it -> a time, 0: not told apart."""
    said, now = " ".join(str(said or "").replace(".", ":" if re.match(r"\d{1,2}\.\d\d(?!\d|\.)", str(said or "").strip()) else "").split()), now or time.time()
    today = time.localtime(now)
    for how in ("%I:%M %p", "%I:%M%p", "%H:%M"):
        try:
            t = time.strptime(said.upper(), how)
            return time.mktime((*today[:3], t.tm_hour, t.tm_min, 0, 0, 0, -1))
        except ValueError:
            pass
    for how, year in (("%b %d", False), ("%d %b", False), ("%B %d", False), ("%d %B", False), ("%b %d, %Y", True), ("%d %b %Y", True), ("%m/%d/%y", True), ("%d/%m/%y", True), ("%d/%m/%Y", True)):
        try:
            t = time.strptime(said if year else f"{said} {today.tm_year}", how if year else f"{how} %Y")
            at = time.mktime((*t[:3], 12, 0, 0, 0, 0, -1))
            return at if year or at <= now + 86400 else time.mktime((t.tm_year - 1, *t[1:3], 12, 0, 0, 0, 0, -1))
        except (ValueError, OverflowError):
            pass
    return 0


def web_row(row):
    """A row of the page's list -> a line of the mail list, None: not a mail. By the row's own name ("unread, Asha , Dinner? , 10:24 AM , Shall we …"), else by its cells."""
    name, cells = " ".join(str(row["name"]).split()), [c for c in (" ".join(str(c).split()) for c in row["cells"]) if c]
    unread = bool(re.match(r"unread\b", name, re.I))
    m = re.match(rf"(?:unread\s*,\s*)?(?P<who>.+?)\s+,\s+(?P<subject>.*?)\s*,\s+(?P<at>{_WEB_AT})\s*(?:,\s*(?P<start>.*))?$", name)
    if m:
        who, subject, at, start = m["who"], m["subject"], m["at"], m["start"] or ""
    else:
        last = next((i for i in range(len(cells) - 1, 1, -1) if re.fullmatch(_WEB_AT, cells[i])), None)
        if last is None:
            return None
        who, at = cells[last - 2], cells[last]
        subject, _, start = cells[last - 1].partition(" - ")
    return {"from": re.sub(r"\s*\(\d+\)$|\s+\d+$", "", who).strip() or "(nobody)", "address": "", "to": who, "subject": subject.strip() or "(no subject)", "start": start.strip()[:200], "at": web_when(at), "said_at": at, "unread": unread,
            "starred": False, "attachments": False, "said": name}


def web_mail(items, text, subject):
    """An open mail's words, without the page's buttons -> (who, address, words)."""
    keep = [i for i in items if len(i.split()) > 3 and i.strip() in text]
    words = "\n\n".join(keep) if keep else text[text.find(subject) + len(subject):] if subject and subject in text else text
    who = re.search(r"^(?P<name>[^\n<]{1,80}?)\s*<(?P<at>[^<>\s@]+@[^<>\s]+)>", words, re.M)
    lines = [ln.strip() for ln in words.replace("\r", "\n").split("\n")]
    lines = [ln for ln in lines if not _BUTTONS.match(ln) and not re.fullmatch(rf"(?:\w{{3}}, )?(?:{_WEB_AT})(?:, (?:{_WEB_AT}))?\s*(?:\(.{{3,30}} ago\))?", ln)]
    lines = lines[1:] if who and lines and who["at"] in lines[0] else lines
    return (who["name"].strip() if who else ""), (who["at"] if who else ""), re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


class Web:
    """The owner's mail on their own screen: `computer` is Core's (computer.Computer). One thing at a time; the rows read last are kept in memory only."""
    def __init__(self, computer):
        self.c, self.rows, self.asked, self.read_at, self.lock = computer, [], None, 0.0, asyncio.Lock()
        self.who, self.places = lambda: None, {}  # the address the owner told Monday to use (set by Core) · address -> its number in this browser

    def kept(self, view, q):
        return self.rows if self.asked == (view, q or None, self.who()) and time.monotonic() - self.read_at < WEB_KEPT_S else None

    def _url(self, view, q):
        a = self.who()
        return web_url(view, q, f"u/{self.places[a]}/" if a in self.places else f"u/?authuser={urllib.parse.quote(a)}" if a else "u/0/")

    async def ids(self, most=5):
        """The mail addresses this browser is signed in to, in its own order: each account's page is opened once (a number that isn't there leads to the first one, or to a sign-in)."""
        if computer.locked():
            raise MailError("The PC is locked, so I can't use your browser.")
        out = []
        async with self.lock:
            for n in range(most):
                _w, was = await self._go(web_url(whose=f"u/{n}/"))
                try:
                    (at, _i, _t), w = await self._page(computer.page_words, lambda g: g[2] and web_who(getattr(next(iter(self.c.browser_windows()), None), "title", "")), was)
                except MailError:
                    if out:
                        break
                    raise
                a = web_who(w.title)
                if a in out:
                    break
                out.append(a)
                self.places[a] = n
        return out

    async def _go(self, url):
        """The page in the browser the owner uses: in the Gmail tab that is in front there, else in a new tab -> its window."""
        c = self.c
        w = next(iter(c.browser_windows()), None)
        at = await asyncio.to_thread(computer.page_address, w) if w else None
        if at and at.startswith(GMAIL) and computer.activate(w.hwnd):
            if at.rstrip("/") == url:
                return w, None
            computer.press(["ctrl", "l"])
            await asyncio.sleep(0.15)
            if (await asyncio.to_thread(computer.focus_text) or "").strip():  # (the address bar has the keyboard: it holds this page's address)
                await asyncio.to_thread(computer.type_unicode, url)
                computer.press(["delete"])  # (what the browser added of an address it knows)
                computer.press(["enter"])
                return w, at
        r = await c.open_url(url)
        w = next(iter(c.browser_windows()), None)
        if not r["ok"] or not w:
            raise MailError(r["text"] if not r["ok"] else "No browser window came.")
        return w, None

    async def _page(self, read, ready, was=None):
        """`read(window)` again and again until `ready(what it gave)` twice alike -> that. Says why when the page is a sign-in, or never comes."""
        end, before = time.monotonic() + WEB_S, None
        while time.monotonic() < end:
            w = next(iter(self.c.browser_windows()), None)
            got = await asyncio.to_thread(read, w) if w else None
            at = (got or ("",))[0] or ""
            host = urllib.parse.urlsplit(at).hostname or ""
            if host in ("accounts.google.com", "workspace.google.com") or host == "www.google.com" and "/gmail" in at:
                raise MailError("Your browser isn't signed in to Gmail. Sign in on the page I opened (that part is yours: I never type a password), then ask me again.")
            if at.startswith(GMAIL) and at != was and (seen := ready(got)):
                if seen == before:
                    return got, w
                before = seen
            await asyncio.sleep(STILL_S)
        raise MailError("Your mail is open in your browser, but I couldn't read it from the page. It may still be loading: ask me again in a moment.")

    async def list(self, view="inbox", q=None):
        """The mails of a view or a search, newest first as the page has them."""
        if computer.locked():
            raise MailError("The PC is locked, so I can't use your browser.")
        async with self.lock:
            def read(w):
                at, rows = computer.page_rows(w)
                rows = [r for r in map(web_row, rows) if r]
                return at, rows, "" if rows else computer.page_words(w, 20000)[2]
            for again in (True, False):
                _w, was = await self._go(self._url(view, q))
                (at, rows, _text), w = await self._page(read, lambda g: [r["said"] for r in g[1]] or bool(_NONE.search(g[2])), was)
                a, here = self.who(), web_who(w.title)
                if not (a and here) or a.lower() == here.lower():
                    break
                if not (again and self.places.pop(a, None) is not None):  # (the accounts there may have changed places: once more by its name)
                    raise MailError(f"Your browser is signed in to {here}, not to {a}. Sign in to {a} there, or say “use {here} for my mail”.")
            if here and (m := re.search(r"/mail/u/(\d+)/", at)):
                self.places[here] = int(m[1])
            self.rows, self.asked, self.read_at = [{"id": f"web:{i}", "account": here or WEB["address"], **r} for i, r in enumerate(rows)], (view, q or None, a), time.monotonic()
            return self.rows

    async def read(self, mid):
        """The mail of a row read before, opened in the browser as a click does -> what the window shows of a whole mail."""
        i = int(mid.partition(":")[2]) if re.fullmatch(r"web:\d+", mid) else -1
        if not 0 <= i < len(self.rows):
            raise MailError("That list is gone. Ask for your mail again.")
        r, (view, q, _who) = self.rows[i], self.asked
        if computer.locked():
            raise MailError("The PC is locked, so I can't use your browser.")
        async with self.lock:
            _w, was = await self._go(self._url(view, q))
            (at, there, _t), w = await self._page(lambda w: (*computer.page_rows(w), ""), lambda g: [x["name"] for x in g[1]], was)
            row = next((x for x in there if (web_row(x) or {}).get("said") == r["said"]), None) or next((x for x in there if (m := web_row(x)) and (m["from"], m["subject"], m["at"]) == (r["from"], r["subject"], r["at"])), None)
            if not row:
                raise MailError("I don't see that mail in the list any more. Ask for your mail again.")
            here = lambda now: now and now != at and now.startswith(GMAIL)  # noqa: E731  (an open mail has an address of its own)
            for way in ("background", "mouse"):  # (a click the window takes without the mouse; else the mouse itself)
                place = await asyncio.to_thread(computer.row_place, row)
                if not place:
                    break
                if way == "background":
                    e = next((e for e in await self.c.elements(w, query=r["subject"].split()[0]) if " ".join((e.get("name") or "").split()) == row["name"]), None)
                    if not e:
                        continue
                    try:
                        await self.c.act_on({"element": e}, w, "click")
                    except computer.ComputerError:
                        continue
                else:
                    await self.c.act_on({"point": place}, w, "click")
                for _ in range(8):
                    await asyncio.sleep(0.25)
                    if here(await asyncio.to_thread(computer.page_address, w)):
                        break
                else:
                    continue
                break
            (at, items, text), _w = await self._page(computer.page_words, lambda g: g[2] if r["subject"][:40] in g[2] else None, at)
        who, address, words = web_mail(items, text, r["subject"])
        r["unread"] = False
        return {"id": mid, "account": r["account"], "subject": r["subject"], "from": {"name": who or r["from"], "address": address}, "to": [], "cc": [], "message_id": "", "html": linked(words), "text": words,
                "pictures": 0, "attachments": [], "web": at}


# -- the accounts and their servers -------------------------------------------------------------------------------------------------------------
# ---- what is asked of it in words
_VIEW, _MAILS = r"(?:(?P<view>new|unread|starred|sent|recent|last|latest|newest)\s+)?", r"(?P<what>(?:e-?)?mails?(?:\s+inbox)?|inbox|mail\s*box|gmail)"
_ABOUT = r"(?:\s+(?:(?:sent\s+)?(?:from|by)\s+(?P<who>\S.*?)|(?:about|for|on|with|regarding)\s+(?P<q>\S.*?)))?$"
_ASKED = [re.compile(p, re.I) for p in (
    rf"^(?:(?:(?:do|did)\s+i\s+(?:have|get)|have\s+i\s+got|(?:is|are)\s+there)\s+(?:(?:any|an?|some)\s+)?|(?:got\s+)?any\s+){_VIEW}{_MAILS}{_ABOUT}",
    r"^(?P<verb>show|open|check|read(?:\s+out)?|see|list|get|summari[sz]e|bring\s+up|pull\s+up|look\s+(?:at|in|through)|search(?:\s+in|\s+through)?|find|what(?:'s|\s+is|s)(?:\s+new)?\s+in)\s+(?:me\s+)?(?:all\s+)?"
    rf"(?P<my>(?:my|the)\s+)?{_VIEW}{_MAILS}{_ABOUT}",
    r"^what\s+(?:does|did)\s+(?P<my>my|the)\s+(?P<view>last|latest|newest)\s+(?P<what>(?:e-?)?mail)(?:\s+from\s+(?P<who>\S.*?)|\s+about\s+(?P<q>\S.*?))?\s+say$",
    r"^(?:search|find|look)\s+(?:for\s+)?(?P<q>\S.*?)\s+in\s+(?P<my>my)\s+(?P<what>(?:e-?)?mails?|inbox|gmail)$",
    r"^how\s+many\s+(?P<view>new|unread)\s+(?P<what>(?:e-?)?mails?)(?:\s+(?:do\s+i\s+have|have\s+i\s+got|are\s+there|did\s+i\s+get))?$",
    rf"^(?=my\b|new\b|unread\b)(?P<my>my\s+)?{_VIEW}(?P<what>(?:e-?)?mails?|inbox)$",
    r"^who(?:\s+has|'s)?\s+(?:e-?)?mailed\s+me$",
    r"^(?:kya\s+)?(?P<my>(?:(?:mera|mere|meri|koi|kuch|saare)\s+)*)(?P<view>naya\s+|naye\s+|nayi\s+|new\s+|unread\s+)?(?P<what>(?:e-?)?mails?|inbox)\s+"
    r"(?P<hin>dikhao|dikha\s+do|check\s+kar(?:o|\s*do|na)?|kholo|khol\s+do|padho|padh\s+do|aay[aei]n?(?:\s+hain?)?)(?:\s+kya)?$")]
_ADD = re.compile(r"^(?:add|connect|set\s+up|link)\s+(?:(?:my|a|an|another|new|second|other)\s+)*(?:(?:e-?)?mail|gmail|yahoo|icloud|inbox)(?:\s+(?:account|address|id|inbox))?(?:\s+(?:to|in|with)\s+(?:you|monday))?$", re.I)
_MORE = re.compile(r"\b(?:and|then)\s+(?:then\s+)?(?:reply|answer|send|forward|delete|archive|open|save|download|write|tell|call|mark|summari[sz]e|translate|remind|play|close|copy|make|add|put)\b", re.I)
_DAY = re.compile(r"\s+(?:from\s+|of\s+)?(today|yesterday|this\s+week)$", re.I)


_NTH = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")
_ONE = re.compile(rf"^(?:open|read|show)(?:\s+(?:me|out))?\s+(?:the\s+|my\s+)?(?:(?P<nth>{'|'.join(_NTH)}|\d{{1,2}}(?:st|nd|rd|th))\s+(?:e-?)?mail|(?:e-?)?mail\s+(?:number\s+|no\.?\s*|#\s*)?(?P<k>\d{{1,2}}))$", re.I)
_LOGIN = re.compile(r"^(?:log|sign)\s*in\s*(?:to|on|with)?\s+(?:my\s+|the\s+)?(?:g\s*mail|(?:e-?)?mails?)(?:\s+account)?$", re.I)
_ON_SCREEN = re.compile(r"\s+(?:on\s+(?:the\s+|my\s+)?screen|(?:in|on)\s+(?:my\s+|the\s+)?(?:web\s+)?(?:browser|chrome|brave|edge|firefox))$", re.I)
_USE = [re.compile(p, re.I) for p in (  # which of several addresses is the owner's for this
    rf"^(?:please\s+)?(?:always\s+|only\s+)?(?:use|take|pick|choose|switch(?:\s+my\s+(?:e-?)?mails?)?\s+to)\s+(?P<a>{ADDRESS})(?:\s+(?:for|as|in|with)\s+(?:my\s+|the\s+)?(?:e-?)?mails?(?:\s+(?:id|address|account))?)?(?:\s+(?:only|always|from\s+now\s+on))?$",
    rf"^my\s+(?:main\s+)?(?:e-?mail|mail|gmail)(?:\s+(?:id|address|account))?\s+(?:is|=|:)\s*(?P<a>{ADDRESS})$",
    r"^(?:(?:please\s+)?(?:use|switch\s+to|change\s+to)\s+(?:my\s+)?(?:another|other|a\s+different|different)\s+(?:e-?)?(?:g?mail)(?:\s+(?:id|address|account))?|change\s+my\s+(?:e-?)?(?:g?mail)(?:\s+(?:id|address|account))?|which\s+(?:e-?)?mail\s+(?:id|address|account)\s+(?:do|are)\s+you\s+us(?:e|ing))$")]
_OF_ONE = re.compile(rf"\s+(?:of|for|on|in|at)\s+(?:my\s+)?(?P<a>{ADDRESS})$", re.I)
_GO_FIRST = re.compile(r"^(?:open|go\s+to|log\s*in\s*to|sign\s*in\s*to)\s+(?:my\s+|the\s+)?(?:g\s*mail|(?:e-?)?mails?|inbox)\s+and\s+(?:then\s+)?(?=(?:open|read|show|find|search|check|see)\b)", re.I)
_WHATS_NEW = re.compile(r"\s+and\s+(?:then\s+)?(?:tell|show|read)\s+(?:me\s+)?(?:what(?:'s|\s+is)?\s+(?:new|there|in\s+(?:it|there))|(?:the\s+)?(?:new|latest|last)\s+(?:ones?|mails?)|if\s+there(?:'s|\s+is)\s+anything(?:\s+new)?)$", re.I)


def parse(c):
    """{"op": "list" | "read" | "add", "view", "q", "when"} | None: "show my mail", "any unread mail?", "open the last mail from the bank", "open the second mail" (`n`), "log in to my gmail"
    (`web`: in the owner's browser, on the screen). None: anything else, "open mail" and "open my Gmail" too (the Windows app, the website), and a request that goes on to do something with it."""
    c = " ".join(str(c or "").replace("’", "'").split()).rstrip(" ?.!;")
    if m := next((m for rx in _USE if (m := rx.match(c))), None):
        return {"op": "from", "account": (m.groupdict().get("a") or "").lower() or None}
    if (m := _OF_ONE.search(c)) and (got := parse(c[:m.start()])) and got["op"] in ("list", "read"):  # ("show the mail of asha@example.com": this once)
        return {**got, "account": m["a"].lower()}
    if _LOGIN.match(c):
        return {"op": "list", "view": "inbox", "q": None, "when": None, "web": True}
    if m := _ONE.match(c):
        n = m["k"] or m["nth"].lower()
        return {"op": "read", "view": "inbox", "q": None, "when": None, "n": _NTH.index(n) + 1 if n in _NTH else int(re.match(r"\d+", n)[0])}
    if (there := _GO_FIRST.sub("", c)) != c or (there := _ON_SCREEN.sub("", c)) != c:  # ("go to gmail and open the mail from Asha", "show my mail on the screen")
        return {**got, "web": True} if (got := parse(there)) and got["op"] != "add" else None
    c = _WHATS_NEW.sub("", c)
    if _ADD.match(c) and re.search(r"\b(?:my|account|address|another|id)\b", c, re.I):
        return {"op": "add"}
    c = re.sub(r"\s+(?:out\s+loud|aloud|to\s+me)$", "", c, flags=re.I)
    day = _DAY.search(c)
    c = c[:day.start()] if day else c
    m = next((m for m in (rx.match(c) for rx in _ASKED) if m), None)
    if not m or _MORE.search(c):
        return None
    g = {k: " ".join(v.lower().split()) if k not in ("who", "q") else re.sub(r"^(?:the|my|an?)\s+(?=\S)", "", v.strip(" ,'\"“”"), flags=re.I) for k, v in m.groupdict().items() if v and v.strip()}
    view = {"naya": "new", "naye": "new", "nayi": "new"}.get(g.get("view"), g.get("view"))
    q, one, verb, what = f"from:{g['who']}" if g.get("who") else g.get("q"), view in ("last", "latest", "newest"), g.get("verb"), g.get("what", "mail")
    if g.get("hin", "").startswith("khol") and not (g.get("my") or view):
        return None
    if verb:
        if not (g.get("my") or view or q or day) and verb in ("open", "get", "see", "find") or what == "gmail" and (verb == "open" or not g.get("my") and not q):
            return None
        # one mail, not a list of them: "open the mail from Asha"
        one = one or bool(q) and verb.split()[0] in ("open", "read") and what in ("mail", "email", "e-mail") and g.get("my") == "the"
    return {"op": "read" if one and not re.search(r"mails|box", what) else "list", "view": "unread" if view == "new" else view if view in VIEWS else "inbox", "q": q, "when": " ".join(day[1].lower().split()) if day else None}


class Mail:
    def __init__(self, root, connect=None):
        self.file = Path(root) / "mail" / "accounts.bin"
        self._connect = connect or (lambda host: imaplib.IMAP4_SSL(host, ssl_context=probes.tls(), timeout=CALL_S))
        self.web, self.web_on = None, lambda: False  # the owner's browser (Web, given by Core), and whether they use it
        self.told = ("inbox", None)
        self._open, self._locks, self._kept = {}, {}, OrderedDict()  # account id -> (connection, when used) · its lock · (mail id) -> its bytes
        self._all = None

    # .. who ..
    def _accounts(self):
        if self._all is None:
            try:
                self._all = json.loads(_dpapi(self.file.read_bytes(), False))
            except FileNotFoundError:
                self._all = []
        return self._all

    def _save(self):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        part = self.file.with_suffix(".part")
        part.write_bytes(_dpapi(json.dumps(self._all).encode(), True))
        part.replace(self.file)

    def accounts(self):
        """The accounts, without their passwords."""
        return [{k: a[k] for k in ("id", "address", "service")} for a in self._accounts()] + ([WEB] if self.web and self.web_on() else [])

    @staticmethod
    def service(address):
        """What Monday knows of the address's mail service -> {service, server, help}; server None: the owner's own domain."""
        s = SERVERS.get(address.rpartition("@")[2].strip().lower())
        return {"service": s[0], "server": s[1], "help": s[2]} if s else {"service": address.rpartition("@")[2].strip().lower(), "server": None, "help": None}

    def add(self, address, password, server=None):
        """Signs in once to see that it works, then keeps it. The same address again: its new password. -> the account."""
        address, password = address.strip(), "".join(password.split()) if self.service(address)["service"] == "Gmail" else password.strip()  # (Google shows its app password in four groups)
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", address):
            raise MailError("That isn't a whole mail address.")
        if MICROSOFT.search(address):
            raise MailError("Microsoft lets no app read this mail with a password any more. Connect Outlook under Tools → Connectors → Apps instead.")
        if not password:
            raise MailError("The app password is missing.")
        known, domain = self.service(address), address.rpartition("@")[2].lower()
        server = re.sub(r"^\w+://", "", (server or "").strip()).strip("/ ")
        # (the password goes to the address's own service alone, or to the server the owner names)
        tries, last = [known["server"]] if known["server"] else [server] if server else [f"imap.{domain}", f"mail.{domain}"], None
        for host in tries:
            try:
                conn = self._connect(host)
            except (OSError, imaplib.IMAP4.error) as e:
                last = e
                continue
            try:
                self._login(conn, address, password, known)
            finally:
                self._bye(conn)
            acc = {"id": hashlib.sha1(address.lower().encode()).hexdigest()[:10], "address": address, "service": known["service"], "server": host, "password": password}
            self._drop(acc["id"])
            self._all = [a for a in self._accounts() if a["id"] != acc["id"]] + [acc]
            self._save()
            return {k: acc[k] for k in ("id", "address", "service")}
        raise MailError(f"I couldn't reach {' or '.join(tries)}." + (" Type your mail server's name too, for example mail.example.com." if not known["server"] and not server else
                                                                    f" ({type(last).__name__})"))

    @staticmethod
    def _login(conn, address, password, known):
        try:
            conn.login(address, password)
        except UnicodeEncodeError:
            raise MailError("An app password has only plain letters and digits.") from None
        except imaplib.IMAP4.abort:
            raise
        except imaplib.IMAP4.error as e:
            why = str(e).lower()
            if "application-specific" in why or "app password" in why or known["help"]:
                raise MailError(f"{known['service']} didn't take that. It needs an app password, not your normal one"
                                + (f": make one at {known['help']}" if known["help"] else "") + (", with 2-Step Verification on." if known["service"] == "Gmail" else ".")) from None
            raise MailError("The mail server didn't take that address and password.") from None

    def remove(self, aid):
        self._drop(aid)
        for k in [k for k in self._kept if k.startswith(aid + ":")]:
            del self._kept[k]
        left = [a for a in self._accounts() if a["id"] != aid]
        gone, self._all = len(left) != len(self._all), left
        self._save()
        return gone

    # .. the line to a server ..
    @staticmethod
    def _bye(conn):
        try:
            conn.logout()
        except (OSError, imaplib.IMAP4.error):
            pass

    def _drop(self, aid):
        conn = self._open.pop(aid, None)
        if conn:
            self._bye(conn[0])

    def _with(self, acc, fn):
        """fn(connection) for one account, one at a time, on the connection kept from before when it still answers."""
        aid = acc["id"]
        with self._locks.setdefault(aid, threading.Lock()):
            for again in (True, False):
                conn, used = self._open.get(aid) or (None, 0)
                if conn and time.time() - used > KEEP_S:
                    self._drop(aid)
                    conn = None
                try:
                    if conn is None:
                        conn, again = self._connect(acc["server"]), False
                        self._login(conn, acc["address"], acc["password"], self.service(acc["address"]))
                    got = fn(conn)
                    self._open[aid] = (conn, time.time())
                    return got
                except (OSError, imaplib.IMAP4.abort) as e:  # (the server closed a line left alone for a while: once more, on a new one)
                    self._open.pop(aid, None)
                    if not again:
                        raise MailError(f"{acc['service']} doesn't answer now ({type(e).__name__}).") from None
                except imaplib.IMAP4.error as e:
                    self._drop(aid)
                    raise MailError(f"{acc['service']} refused that: {' '.join(str(e).split())[:120]}") from None

    @staticmethod
    def _ok(got):
        if got[0] != "OK":
            raise imaplib.IMAP4.error((got[1] or [b""])[0])
        return got[1]

    def _folder(self, conn, view, query=None):
        """Opens (EXAMINE) the folder of a view: the inbox; what was sent, or everything for a search, by the folder's own mark, whatever its name."""
        mark, name = rb"\Sent" if view == "sent" else rb"\All" if query else None, "INBOX"
        for line in self._ok(conn.list()) if mark else ():
            m = re.match(rb'\((?P<marks>[^)]*)\) (?:"(?:[^"\\]|\\.)*"|NIL) (?P<name>.+)$', line if isinstance(line, bytes) else b"")
            if m and mark in m["marks"].split():
                name = m["name"].decode("ascii", "replace")
        if view == "sent" and name == "INBOX":
            name = "Sent"
        self._ok(conn.select(name if name.startswith('"') or name == "INBOX" else f'"{name}"', readonly=True))
        return name.strip('"')

    def _list(self, acc, view, query, page):
        def ask(conn):
            folder = self._folder(conn, view, query)
            want = {"unread": ["UNSEEN"], "starred": ["FLAGGED"]}.get(view, ["ALL"])
            if query:
                who = re.match(r"from:\s*(\S.*)", query)  # ("from:Asha Rao": written by them; else anywhere in the mail)
                gmail = acc["service"] == "Gmail"
                conn.literal = (f"from:({who[1]})" if who and gmail else who[1] if who else query).encode()
                found = conn.uid("SEARCH", "CHARSET", "UTF-8", *want, "X-GM-RAW" if gmail else "FROM" if who else "TEXT")
            else:
                found = conn.uid("SEARCH", *want)
            uids = (self._ok(found)[0] or b"").split()
            end = len(uids) - page * PAGE_ROWS
            some = uids[max(0, end - PAGE_ROWS):end] if end > 0 else []
            if not some:
                return [], False
            rows, now = [], None
            for item in self._ok(conn.uid("FETCH", b",".join(some).decode(), f"(UID FLAGS INTERNALDATE BODYSTRUCTURE BODY.PEEK[]<0.{ROW_BYTES}>)")):
                if isinstance(item, tuple) and b"BODY[" in item[0]:
                    now = [item[0], item[1]]
                    rows.append(now)
                elif now:  # (what the server says after the words belongs to them as well)
                    now[0] += b" " + (item[0] + b" " + item[1] if isinstance(item, tuple) else item)
            out = []
            for said, raw in rows:
                uid = re.search(rb"\bUID (\d+)", said)
                if uid:
                    out.append({"id": f"{acc['id']}:{base64.urlsafe_b64encode(folder.encode()).decode()}:{uid[1].decode()}", "account": acc["address"], **_row(raw, said)})
            return out, end > PAGE_ROWS
        return self._with(acc, ask)

    # .. what the window asks ..
    async def list(self, view="inbox", account=None, query=None, page=0, go=False):
        """The newest first, of every account at once -> {rows, more, problems: {address: why}}. The mail in the owner's browser comes on the screen, so only when it is asked for
        (`go`), and alone; until then `asleep`: what was read last, or nothing yet."""
        if self.web and (account == WEB["id"] or not account and (_browser.get() or not self._accounts())):
            view, query = view if view in VIEWS else "inbox", (query or "").strip()[:200] or None
            rows = await self.web.list(view, query) if go else self.web.kept(view, query)
            return {"rows": [] if page else rows or [], "more": False, "problems": {}, "asleep": rows is None}
        accs = [a for a in self._accounts() if account in (None, "", a["id"])]
        got = await asyncio.gather(*(asyncio.to_thread(self._list, a, view if view in VIEWS else "inbox", (query or "").strip()[:200] or None, max(0, page)) for a in accs), return_exceptions=True)
        for e in got:
            if isinstance(e, BaseException) and not isinstance(e, MailError):
                raise e
        rows = sorted((r for g in got if not isinstance(g, MailError) for r in g[0]), key=lambda r: -r["at"])
        return {"rows": rows, "more": any(g[1] for g in got if not isinstance(g, MailError)), "problems": {a["address"]: str(g) for a, g in zip(accs, got) if isinstance(g, MailError)}}

    def _raw(self, mid):
        if mid in self._kept:
            self._kept.move_to_end(mid)
            return self._kept[mid]
        aid, folder, uid = (mid.split(":") + ["", ""])[:3]
        acc = next((a for a in self._accounts() if a["id"] == aid), None)
        try:
            folder = base64.urlsafe_b64decode(folder).decode()
        except ValueError:
            folder = ""
        if acc is None or not uid.isdigit() or not folder or re.search(r'["\\\r\n]', folder):
            raise MailError("That mail's account isn't here any more.")

        def ask(conn):
            self._ok(conn.select(f'"{folder}"', readonly=True))
            return next((x[1] for x in self._ok(conn.uid("FETCH", uid, "(BODY.PEEK[])")) if isinstance(x, tuple)), None)
        raw = self._with(acc, ask)
        if raw is None:
            raise MailError("That mail isn't there any more.")
        if len(raw) <= KEPT_BYTES:
            self._kept[mid] = raw
            while len(self._kept) > KEPT_MAILS:
                self._kept.popitem(last=False)
        return raw

    async def read(self, mid, pictures=False):
        """A whole mail. pictures: with the ones it takes from the web too, fetched now."""
        if mid.startswith("web:") and self.web:
            return await self.web.read(mid)
        raw = await asyncio.to_thread(self._raw, mid)
        got = await asyncio.to_thread(whole, raw)
        if pictures and got["waiting"]:
            got = await asyncio.to_thread(whole, raw, await fetch_pictures(got["waiting"]))
        acc = next(a for a in self._accounts() if a["id"] == mid.split(":")[0])
        got.pop("waiting")
        if acc["service"] == "Gmail" and got["message_id"]:
            got["web"] = f"https://mail.google.com/mail/u/?authuser={urllib.parse.quote(acc['address'])}#search/rfc822msgid%3A{urllib.parse.quote(got['message_id'], safe='')}"
        return {"id": mid, "account": acc["address"], **got}

    async def save(self, mid, i):
        """One attachment into Downloads, marked as from the internet -> its path."""
        def put():
            every = _attached(email.message_from_bytes(self._raw(mid), policy=email.policy.default))
            if not 0 <= i < len(every):
                raise MailError("That mail has no such attachment.")
            name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", every[i][0]).strip(" .")[-150:] or "attachment"
            if re.fullmatch(r"(?i)(?:con|prn|aux|nul|com\d|lpt\d)(?:\..*)?", name):
                name = "_" + name
            folder, stem = Path(files.known_folder("downloads")), Path(name)
            for n in range(1, 1000):
                path = folder / (name if n == 1 else f"{stem.stem} ({n}){stem.suffix}")
                try:
                    with open(path, "xb") as f:
                        f.write(_bytes(every[i][1]))
                    break
                except FileExistsError:
                    continue
            try:
                Path(f"{path}:Zone.Identifier").write_text("[ZoneTransfer]\nZoneId=3\n", encoding="ascii")
            except OSError:  # (a disk that keeps no such marks)
                pass
            return path
        return await asyncio.to_thread(put)

    def aid(self, address):
        """The account of an address the owner named -> its id, None: every account ("*", none named, or one that isn't added)."""
        return next((a["id"] for a in self._accounts() if a["address"].lower() == str(address or "").lower()), None)

    async def say(self, query=None, view="inbox", since=None, most=6, account=None):
        """A few mails in words, for the chat and the voice -> (text, speak)."""
        self.told = (view, query)  # ("open the second mail" is of these)
        got = await self.list(view, account, query=query, go=True)
        first, last = chats.since(since)
        rows = [r for r in got["rows"] if r["at"] >= (first or 0) and r["at"] < (last or float("inf"))]
        web = bool(got["rows"]) and got["rows"][0]["id"].startswith("web:")
        what = (f" from {query[5:]}" if query.startswith("from:") else f" about “{query}”") if query else " you haven't read" if view == "unread" else ""
        what += f" {since}" if since else ""
        bad = "".join(f"\n\n{a}: {why}" for a, why in got["problems"].items())
        if not rows:
            return (f"There is no mail{what}." if not bad else "I couldn't read your mail.") + bad, None
        many = len({r["account"] for r in rows}) > 1
        n = f"{len(rows)}{'+' if got['more'] and rows[-1] is got['rows'][-1] else ''}"
        head = f"{n} mail{'' if n == '1' else 's'}{what}" if what else "Your newest mail"
        text = "\n".join(f"- **{r['from']}**: {r['subject']} ({shown(r)}{', ' + r['account'] if many else ''})" for r in rows[:most])
        said = "; ".join(f"{r['from']}: {r['subject']}"[:110] for r in rows[:3])
        return f"{head}:\n\n{text}" + (f"\n\n{len(rows) - most} more {'in your browser' if web else 'on the Mail page'}." if len(rows) > most else "") + bad, f"{head}. {said}."

    @contextlib.asynccontextmanager
    async def alone(self):
        """In here `say` and `tell` read the owner's browser, whatever accounts there are too."""
        tok = _browser.set(True)
        try:
            yield
        finally:
            _browser.reset(tok)

    async def tell(self, query=None, most=1500, n=None, account=None):
        """The newest mail (`query`'s) itself, or the n-th of the list told before -> (text, speak, its id)."""
        view, query = self.told if n else ("inbox", query)
        n = n or 1
        got = await self.list(view, account, query=query, go=True)
        if not got["rows"]:
            return (*await self.say(query, account=account), None)
        if n > len(got["rows"]):
            return f"There {'is' if len(got['rows']) == 1 else 'are'} only {len(got['rows'])}.", None, None
        r = got["rows"][n - 1]
        words = (await self.read(r["id"]))["text"].strip()
        head = f"**{r['from']}**: {r['subject']} ({shown(r)})"
        return f"{head}\n\n{words[:most].rstrip()}{f"… The whole mail is {'open in your browser' if r['id'].startswith('web:') else 'on the Mail page'}." if len(words) > most else ''}", f"{r['from']}: {r['subject']}. {words[:300]}", r["id"]


def shown(r):
    """When a mail of the list came, as the window and the voice say it: a page's own words ("Dec 27" has no time of day)."""
    return r.get("said_at") or when(r["at"])


def when(at, now=None):
    t, n = time.localtime(at), time.localtime(now)
    if t[:3] == n[:3]:
        return time.strftime("%H:%M", t)
    if t[:3] == time.localtime(time.mktime(n) - 86400)[:3]:
        return "yesterday " + time.strftime("%H:%M", t)
    return f"{t.tm_mday} {time.strftime('%b', t)}" + (f" {t.tm_year}" if t.tm_year != n.tm_year else "")


def public(url):
    """Is this a web address out on the internet? A mail's picture never makes Monday call something on the owner's own network."""
    try:
        p = urllib.parse.urlsplit(url)
        ips = {x[4][0].split("%")[0] for x in socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80), type=socket.SOCK_STREAM)}
    except (OSError, ValueError, UnicodeError):
        return False
    return p.scheme in ("http", "https") and bool(ips) and all(ipaddress.ip_address(i).is_global for i in ips)


async def fetch_pictures(urls, client=None, ok=public):
    """{address: the picture as data} for a mail the owner asked to see whole: from public addresses, at every hop, without a cookie or where from."""
    import httpx

    async def one(c, url):
        at = url
        for _hop in range(4):
            if not await asyncio.to_thread(ok, at):
                return None
            async with c.stream("GET", at) as r:
                if r.is_redirect:
                    at = urllib.parse.urljoin(at, r.headers.get("location", ""))
                    continue
                kind = r.headers.get("content-type", "").split(";")[0].strip().lower()
                if r.status_code != 200 or not re.fullmatch(r"image/(?:png|jpe?g|gif|webp|bmp)", kind):
                    return None
                got = b""
                async for piece in r.aiter_bytes():
                    got += piece
                    if len(got) > PICTURE_BYTES:
                        return None
                return f"data:{kind};base64,{base64.b64encode(got).decode()}"
        return None
    async with client or httpx.AsyncClient(verify=probes.tls(), timeout=10, follow_redirects=False, headers={"User-Agent": "Mozilla/5.0"}) as c:
        got = await asyncio.gather(*(one(c, u) for u in urls[:PICTURES_MAX]), return_exceptions=True)
    return {u: g if isinstance(g, str) else "" for u, g in zip(urls, got)}  # ("": tried, not there)


# -- self-check: a small mail server on this PC, invented mails ---------------------------------------------------------------------------------
def _server(boxes, seen):
    """An IMAP server with what Monday uses of it: enough to check the real client against real lines. boxes: {folder: (marks, {uid: (flags, date, raw)})}"""
    import socketserver

    class One(socketserver.StreamRequestHandler):
        def handle(self):
            put = lambda *x: [self.wfile.write(b) for b in x]  # noqa: E731
            put(b"* OK ready\r\n")
            now = {}
            while line := self.rfile.readline():
                if m := re.search(rb"\{(\d+)\}\r\n$", line):  # (words to search for come after it)
                    put(b"+ go\r\n")
                    line = line[:m.start()] + b"<" + self.rfile.read(int(m[1])) + b">" + self.rfile.readline()
                tag, _, rest = line.strip().partition(b" ")
                said = rest.decode()
                seen.append(re.sub(r"^LOGIN .*", "LOGIN", said))
                op = said.upper()
                if op.startswith("CAPABILITY"):
                    put(b"* CAPABILITY IMAP4rev1\r\n")
                elif op.startswith("LOGIN") and "abcdefgh" not in said:
                    put(tag, b" NO [ALERT] Application-specific password required\r\n")
                    continue
                elif op.startswith("LIST"):
                    put(*(b'* LIST (\\HasNoChildren%s) "/" "%s"\r\n' % (b" " + m if m else b"", n.encode()) for n, (m, _b) in boxes.items()))
                elif op.startswith("EXAMINE"):
                    now = boxes[said.split(" ", 1)[1].strip('"')][1]
                    put(b"* %d EXISTS\r\n" % len(now))
                elif op.startswith("SELECT"):
                    put(tag, b" NO never opened for writing\r\n")
                    continue
                elif op.startswith("UID SEARCH"):
                    word = re.search(r"<(.*)>", said)
                    hit = [u for u, (f, _d, raw) in now.items() if ("UNSEEN" not in op or b"\\Seen" not in f) and ("FLAGGED" not in op or b"\\Flagged" in f)
                           and (not word or word[1].encode().lower() in raw.lower())]
                    put(b"* SEARCH " + b" ".join(b"%d" % u for u in hit) + b"\r\n")
                elif op.startswith("UID FETCH"):
                    cut = int(m[1]) if (m := re.search(r"<0\.(\d+)>", said)) else 10 ** 9
                    for n, u in enumerate(map(int, said.split(" ")[2].split(",")), 1):
                        if u in now:
                            f, d, raw = now[u]
                            put(b'* %d FETCH (UID %d INTERNALDATE "%s" BODYSTRUCTURE (%s) BODY[]<0> {%d}\r\n' % (n, u, d, b'"attachment"' if b"attachment" in raw else b"", len(raw[:cut])), raw[:cut],
                                b" FLAGS (%s))\r\n" % f)
                elif op.startswith("LOGOUT"):
                    put(b"* BYE\r\n", tag, b" OK done\r\n")
                    return
                put(tag, b" OK done\r\n")
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), One)
    srv.daemon_threads = True
    srv.handle_error = lambda *_a: None  # (a client that hung up)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


if __name__ == "__main__":
    import os
    import tempfile
    import types as _types
    from email.message import EmailMessage

    import httpx
    PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
    # a mail's HTML: its words and look stay; nothing that runs, calls home or reads a file does
    bad = ('<html><head><title>T</title><style>p{color:red}</style></head><body onload="x()"><div style="display:none">preview <div>text</div></div><p style="color:#333;background:url(http://t.example/a.png)" '
           'onclick="x()">Hello &amp; <b>welcome</b></p><script>alert(1)</script><img src="http://t.example/open.gif" width="1" height="1"><img src="https://pics.example/hat.png" width="1200" alt="A hat">'
           '<img src="file://server/share/x.png"><img src="cid:logo@x" width="40"><a href="javascript:x()">no</a><a href="https://shop.example/?a=1&amp;b=2">shop</a>'
           '<table width="900" background="http://t.example/b.png"><tr><td bgcolor="#eee">cell</td></tr></table><iframe src="http://t.example"></iframe><form action="http://t.example"><input name="p">in a form</form></body></html>')
    good, left = clean(bad, {"logo@x": "data:image/png;base64,AAAA"})
    assert left == ["https://pics.example/hat.png"], left
    assert all(x not in good for x in ("script", "alert", "onclick", "onload", "t.example", "file:", "javascript", "preview", "text</div>", "<style", "iframe", "input", "form action")), good
    assert all(x in good for x in ('<p style="color: #333">Hello &amp; <b>welcome</b></p>', "<i>[A hat]</i>", '<img src="data:image/png;base64,AAAA" width="40">', '<a href="https://shop.example/?a=1&amp;b=2">shop</a>',
                                   '<table width="100%">', '<td bgcolor="#eee">cell</td>', "in a form")), good
    assert f'width="{WIDE}"' in clean(bad, {}, {"https://pics.example/hat.png": "data:image/png;base64,BBBB"})[0] and clean("<img src=http://127.0.0.1/x.png>")[0] == ""
    assert linked("see https://a.example/x?y=1&z=2.\nbye <b>") == 'see <a href="https://a.example/x?y=1&amp;z=2">https://a.example/x?y=1&amp;z=2</a>.<br>bye &lt;b&gt;', linked("see https://a.example/x?y=1&z=2.\nbye <b>")

    # what is asked in words
    for said, want in {"show my mail": ("list", "inbox", None, None), "Check my emails.": ("list", "inbox", None, None), "what's in my inbox?": ("list", "inbox", None, None), "open my inbox": ("list", "inbox", None, None),
                       "any new mail": ("list", "unread", None, None), "do I have any unread emails today?": ("list", "unread", None, "today"), "who mailed me today": ("list", "inbox", None, "today"),
                       "show my starred mails": ("list", "starred", None, None), "show my sent mail": ("list", "sent", None, None), "search my mail for the lease": ("list", "inbox", "lease", None),
                       "show me mails from Asha Rao": ("list", "inbox", "from:Asha Rao", None), "any mail from the bank today": ("list", "inbox", "from:bank", "today"), "find emails about tea": ("list", "inbox", "tea", None),
                       "read my last mail": ("read", "inbox", None, None), "open the latest email from Asha": ("read", "inbox", "from:Asha", None), "open the mail from Asha": ("read", "inbox", "from:Asha", None),
                       "what does the last mail from Asha say?": ("read", "inbox", "from:Asha", None), "check my gmail": ("list", "inbox", None, None), "summarize my unread mails": ("list", "unread", None, None),
                       "show my mails from yesterday": ("list", "inbox", None, "yesterday"), "any mail from Asha this week": ("list", "inbox", "from:Asha", "this week"), "do I have mail": ("list", "inbox", None, None),
                       "did I get a mail from Asha?": ("list", "inbox", "from:Asha", None), "how many unread mails do I have": ("list", "unread", None, None), "find the invoice in my mail": ("list", "inbox", "invoice", None),
                       "my mail": ("list", "inbox", None, None), "read the last mail out loud": ("read", "inbox", None, None), "read out my unread mails": ("list", "unread", None, None), "search my mails": ("list", "inbox", None, None),
                       "mera mail dikhao": ("list", "inbox", None, None), "mail check karo": ("list", "inbox", None, None), "koi naya mail aaya kya": ("list", "unread", None, None), "kya koi mail aaya hai": ("list", "inbox", None, None)}.items():
        assert tuple((parse(said) or {}).get(k) for k in ("op", "view", "q", "when")) == want, (said, parse(said))
    for said in ("add a mail account", "connect my gmail", "set up my email account", "add another gmail account"):
        assert parse(said) == {"op": "add"}, said
    for said in ("open mail", "open gmail", "open my gmail", "open the mail app", "mail", "send a mail to Asha", "find my mail address", "show me the mail address of Asha", "reply to my last mail", "delete my mails", "mail kholo",
                 "open the mail from Asha and reply to it", "add a mail", "write a mail about tea", "what is a mail server", "check the mailbox outside", "connect gmail to n8n", "find mail", "check my mail every morning at 9",
                 "what's my email", "find the invoice in my downloads", "email me the report", "new mail to Asha", "mark my mails as read", "how many mails can Gmail hold", "today", "did I get the job"):
        assert parse(said) is None, (said, parse(said))

    def made(who, subject, text, page=None, attach=None):
        m = EmailMessage()
        m["From"], m["To"], m["Subject"], m["Message-ID"] = who, "Asha Example <asha@home.example>", subject, f"<{abs(hash(subject))}@x.example>"
        m.set_content(text)
        if page:
            m.add_alternative(page, subtype="html")
            m.get_payload()[1].add_related(PNG, "image", "png", cid="<logo@x>")
        if attach:
            m.add_attachment(b"%PDF-1.4 invented", maintype="application", subtype="pdf", filename=attach)
        return m.as_bytes()
    inbox = {u: (b"\\Seen", b"%02d-Dec-2026 09:00:00 +0000" % (1 + u % 20), made(f"Shop {u} <s{u}@shop.example>", f"Offer {u}", "Buy tea.")) for u in range(1, 36)}
    inbox[40] = (b"", b"26-Dec-2026 09:00:00 +0000", made('"Ravi Beispiel" <ravi@x.example>', "Größe der Tür", "Hallo Asha,\nthe door is 2 m wide.\nhttps://x.example/door", bad, "door: plan/1.pdf"))
    inbox[41] = (b"\\Flagged", b"27-Dec-2026 09:00:00 +0000", b"From: =?utf-8?q?M=C3=BCller?= <m@x.example>\r\nSubject: broken\r\nContent-Type: text/plain; charset=no-such-set\r\n\r\nCaf\xc3\xa9 and more")
    seen, seen2 = [], []
    one = _server({"INBOX": (b"", inbox), "[Gmail]/Gesendet": (b"\\Sent", {7: (b"\\Seen", b"25-Dec-2026 09:00:00 +0000", made("Asha <asha@home.example>", "My answer", "Yes."))}),
                   "[Gmail]/Alle": (b"\\All", inbox)}, seen)
    two = _server({"INBOX": (b"", {3: (b"\\Seen", b"28-Dec-2026 09:00:00 +0000", made("Bank <b@bank.example>", "Statement", "Ready."))}), "Sent": (b"", {})}, seen2)
    ports = {"imap.gmail.com": one, "mail.office.example": two}

    def connect(host):
        if host not in ports:
            raise OSError("no such server")
        return imaplib.IMAP4("127.0.0.1", ports[host].server_address[1], timeout=5)

    async def go(tmp):
        m = Mail(tmp, connect)
        assert m.accounts() == [] and (await m.list())["rows"] == []
        for address, pw, says in (("asha@gmail.com", "mypassword", "app password"), ("asha@outlook.com", "x", "Microsoft"), ("asha", "x", "whole mail address"), ("a@nowhere.example", "abcdefgh", "server's name")):
            try:
                m.add(address, pw)
                raise SystemExit(f"{address} was let in")
            except MailError as e:
                assert says in str(e) and pw not in str(e).split(), e
        a = m.add("asha@gmail.com", "abcd efgh")
        b = m.add("asha@office.example", "abcdefgh")  # (its own domain's servers are tried: imap. isn't there, mail. is)
        assert [x["service"] for x in m.accounts()] == ["Gmail", "office.example"] and "password" not in m.accounts()[0] and b"abcdefgh" not in m.file.read_bytes() and b"asha" not in m.file.read_bytes()
        got = await m.list()
        rows = got["rows"]
        assert [r["subject"] for r in rows[:3]] == ["Statement", "broken", "Größe der Tür"] and len(rows) == 31 and got["more"] and not got["problems"], [r["subject"] for r in rows[:3]]
        assert rows[2] | {"id": 0} == {"id": 0, "account": "asha@gmail.com", "from": "Ravi Beispiel", "address": "ravi@x.example", "to": "Asha Example", "subject": "Größe der Tür",
                                       "start": "Hallo Asha, the door is 2 m wide. https://x.example/door", "at": rows[2]["at"], "unread": True, "starred": False, "attachments": True}, rows[2]
        assert rows[1]["from"] == "Müller" and rows[1]["start"] == "Café and more" and rows[1]["starred"], rows[1]
        assert len((await m.list(page=1, account=a["id"]))["rows"]) == 7 and [r["subject"] for r in (await m.list("sent"))["rows"]] == ["My answer"]
        assert [r["subject"] for r in (await m.list("unread"))["rows"]] == ["broken", "Größe der Tür"] and [r["subject"] for r in (await m.list(query="2 m wide"))["rows"]] == ["Größe der Tür"]
        assert "UID SEARCH CHARSET UTF-8 ALL X-GM-RAW<2 m wide>" in [x.replace(" <", "<") for x in seen] and "UID SEARCH CHARSET UTF-8 ALL TEXT<2 m wide>" in [x.replace(" <", "<") for x in seen2]
        w = await m.read(rows[2]["id"])
        assert w["subject"] == "Größe der Tür" and w["from"]["address"] == "ravi@x.example" and "welcome" in w["html"] and "data:image/png;base64,iVBOR" in w["html"] and w["pictures"] == 1 and "waiting" not in w
        assert [(x["name"], x["type"]) for x in w["attachments"]] == [("door: plan/1.pdf", "application/pdf")] and "authuser=asha%40gmail.com" in w["web"], w["attachments"]
        plain_ = await m.read(rows[0]["id"])
        assert plain_["html"].startswith("Ready.") and "web" not in plain_
        n = sum("BODY.PEEK[])" in x for x in seen)
        files.known_folder = lambda name: tmp
        for name in ("door_ plan_1.pdf", "door_ plan_1 (2).pdf"):
            p = await m.save(rows[2]["id"], 0)
            assert p.name == name and p.read_bytes() == b"%PDF-1.4 invented" and (os.name != "nt" or "ZoneId=3" in Path(f"{p}:Zone.Identifier").read_text()), p
        assert sum("BODY.PEEK[])" in x for x in seen) == n, "a mail that was just read isn't fetched again for its attachment"
        assert all("SELECT" not in x and "STORE" not in x and "BODY[" not in x for x in seen + seen2) and seen.count("LOGIN") == 3, seen  # (a refused one, the first, then one kept line)
        text, speak = await m.say()
        assert text.startswith("Your newest mail:\n\n- **Bank**: Statement (") and speak.startswith("Your newest mail. Bank: Statement"), text
        assert (await m.say("no such thing"))[0] == "There is no mail about “no such thing”." and (await m.say(view="unread"))[0].startswith("2 mails you haven't read:") and (await m.say(since="yesterday"))[0].endswith("yesterday.") | ("yesterday" in (await m.say(since="yesterday"))[0])
        assert (await m.tell("from:Bank"))[1:] == ("Bank: Statement. Ready.", rows[0]["id"]) and (await m.tell("from:Nobody"))[0] == "There is no mail from Nobody."
        assert any(x.startswith("UID SEARCH CHARSET UTF-8 ALL FROM") and x.endswith("<Bank>") for x in seen2) and any("X-GM-RAW" in x and x.endswith("<from:(Bank)>") for x in seen), seen2
        for c, _t in m._open.values():  # the server hung up in between: a new line, unseen by the owner
            c.sock.close()
        assert len((await m.list())["rows"]) == 31
        two.shutdown()
        two.server_close()
        m._drop(b["id"])
        del ports["mail.office.example"]
        got = await m.list()
        assert len(got["rows"]) == 30 and list(got["problems"]) == ["asha@office.example"], got["problems"]
        assert [x["address"] for x in Mail(tmp, connect).accounts()] == ["asha@gmail.com", "asha@office.example"], "kept over a restart"
        assert m.remove(b["id"]) and not m.remove(b["id"]) and len(m.accounts()) == 1 and len((await m.list())["rows"]) == 30
        for wrong in ("zz:SU5CT1g=:1", f"{a['id']}:SU5CT1gi:1", f"{a['id']}:SU5CT1g=:1)", f"{a['id']}:SU5CT1g=:999", ""):
            try:
                await m.read(wrong)
                raise SystemExit(f"{wrong!r} was read")
            except MailError:
                pass
        for c, _t in m._open.values():
            m._bye(c)

    async def pics():
        def answer(q):
            where = q.url.path
            return httpx.Response(302, headers={"location": "http://10.0.0.1/in"}) if where == "/away" else httpx.Response(200, headers={"content-type": "text/html" if where == "/page" else "image/png"},
                                                                                                                         content=b"x" * (PICTURE_BYTES + 1) if where == "/big" else PNG)
        got = await fetch_pictures([f"https://p.example{x}" for x in ("/ok", "/away", "/page", "/big")], httpx.AsyncClient(verify=False, transport=httpx.MockTransport(answer)), lambda u: "10.0.0.1" not in u)
        assert [bool(v) for v in got.values()] == [True, False, False, False], got
    async def screen(tmp):
        """The owner's browser, played: a list, a search, an open mail, a sign-in page. What Windows tells of a real page was tried on an invented one (docs/adr/0069)."""
        names = ["unread, Lamp Shop , Your lamp is on its way , 10:24 AM , It leaves Pune today.", "Ravi Mehta 3 , Dinner on Saturday? , Dec 27 , Shall we meet at eight?"]
        at, did, ids, real = [None], [], ["asha@example.com"], {k: getattr(computer, k) for k in ("page_address", "page_rows", "page_words", "row_place", "activate", "press", "type_unicode", "focus_text", "locked")}
        class Win:
            hwnd = pid = 1

            @property
            def title(self):  # (a number that isn't there: the first account)
                u, k = at[0] or "", re.search(r"/u/(\d+)/", at[0] or "")
                who = urllib.parse.unquote(u.split("authuser=")[1].split("#")[0]) if "authuser=" in u else ids[int(k[1]) if k and int(k[1]) < len(ids) else 0]
                return f"Inbox (2) - {who if who in ids else ids[0]} - Gmail - Google Chrome"
        win = Win()

        def rows(_w):
            some = [n for n in names if "search" not in (at[0] or "") or "lamp" in n.lower()] if "nothing" not in (at[0] or "") else []
            return at[0], [] if "FMfc" in (at[0] or "") else [{"name": n, "cells": [], "el": n} for n in some]

        def words(_w, most=0):
            if "FMfc" not in (at[0] or ""):
                return at[0], [], "No messages matched your search."
            item = "Lamp Shop <shop@lamps.example>\n10:24 AM (2 hours ago)\nto me\nShow details\nHello Asha,\nyour lamp left our shop. See https://lamps.example/1\nReply"
            return at[0], ["Inbox", item], "Compose\nYour lamp is on its way\n" + item

        class Hands:
            def browser_windows(self, name=None):
                return [win] if at[0] else []

            async def open_url(self, url):
                did.append("open")
                at[0] = url if not signed_out else "https://accounts.google.com/signin"
                return {"ok": True, "text": ""}

            async def elements(self, w, query=None):
                return []

            async def act_on(self, target, w, kind):
                did.append((kind, target["point"]))
                at[0] += "/FMfcgzQ"
        signed_out = False
        fake = {"page_address": lambda w: at[0], "page_rows": rows, "page_words": words, "row_place": lambda r: (names.index(r["el"]), 5), "activate": lambda h: True, "press": lambda k: did.append("+".join(k)),
                "type_unicode": lambda t: at.__setitem__(0, t), "focus_text": lambda: "mail.google.com", "locked": lambda: False}
        try:
            vars(computer).update(fake)
            m, on = Mail(tmp, connect), [False]
            m.web, m.web_on = Web(Hands()), lambda: on[0]
            assert m.accounts() == [] and (await m.list())["asleep"] and not did, "nothing comes on the screen until it is asked for"
            on[0] = True
            text, speak = await m.say()
            assert m.accounts() == [WEB] and text.startswith("Your newest mail:\n\n- **Lamp Shop**: Your lamp is on its way (") and "**Ravi Mehta**: Dinner" in text and did == ["open"], (text, did)
            assert len((await m.list())["rows"]) == 2 and did == ["open"], "the Mail page shows what was read last"
            text, speak, mid = await m.tell(n=1)
            assert "Hello Asha,\nyour lamp left our shop." in text and "Show details" not in text and "Reply" not in text and "10:24 AM (2" not in text and mid == "web:0", text
            assert did[-1] == ("click", (0, 5)), did
            w = await m.read("web:0")  # (from the open mail back to the list, and into it again)
            assert w["from"] == {"name": "Lamp Shop", "address": "shop@lamps.example"} and '<a href="https://lamps.example/1"' in w["html"] and w["web"].endswith("/FMfcgzQ") and "ctrl+l" in did, w
            # one address told: that one alone; two and none told: Core asks (cmd_mail)
            assert await m.web.ids() == ["asha@example.com"]
            ids.append("asha@work.example")
            assert await m.web.ids() == ids and m.web.places == {"asha@example.com": 0, "asha@work.example": 1}
            m.web.who = lambda: "asha@work.example"
            assert (await m.web.list())[0]["account"] == "asha@work.example" and at[0].endswith("/u/1/#inbox"), at
            m.web.places.clear()
            assert (await m.web.list())[0]["account"] == "asha@work.example" and "authuser=asha%40work.example#inbox" in at[0], at
            m.web.who = lambda: "nobody@x.example"
            try:
                await m.web.list()
                raise SystemExit("read another account's mail than the one asked for")
            except MailError as e:
                assert "signed in to asha@example.com, not to nobody@x.example" in str(e), e
            m.web.who = lambda: None
            assert (await m.say("lamp"))[0].startswith("1 mail about “lamp”:") and at[0].endswith("#search/lamp") and (await m.tell(n=2))[0] == "There is only 1."
            assert (await m.say("nothing"))[0] == "There is no mail about “nothing”."
            for how, says in ((lambda: vars(computer).update(locked=lambda: True), "locked"), (lambda: (vars(computer).update(locked=lambda: False), at.__setitem__(0, None)), "isn't signed in")):
                how()
                signed_out = True
                try:
                    await m.say()
                    raise SystemExit("told a list it can't have seen")
                except MailError as e:
                    assert says in str(e), e
        finally:
            vars(computer).update(real)
    noon = time.mktime((2026, 12, 28, 12, 40, 0, 0, 0, -1))
    assert [time.strftime("%y-%m-%d %H:%M", time.localtime(web_when(s, noon))) for s in ("10:24\u202fAM", "18:05", "9.05", "Dec 27", "3 Jan", "Dec 27, 2025", "3/14/25")] == \
        ["26-12-28 10:24", "26-12-28 18:05", "26-12-28 09:05", "26-12-27 12:00", "26-01-03 12:00", "25-12-27 12:00", "25-03-14 12:00"] and web_when("soon") == 0
    r = web_row({"name": "x", "cells": ["", "Not starred", "Ravi, me 3", "Dinner? - Shall we meet - at eight", "Dec 27"]})  # (a page that names its rows otherwise)
    assert (r["from"], r["subject"], r["start"]) == ("Ravi, me", "Dinner?", "Shall we meet - at eight") and web_row({"name": "Name", "cells": ["Size", "Date"]}) is None, r
    assert web_url("unread").endswith("#search/is%3Aunread+in%3Ainbox") and web_url().endswith("#inbox") and web_url("sent", "from:asha").endswith("#search/in%3Asent+from%3Aasha")
    for said, want in (("open the second mail", {"n": 2}), ("read mail number 3", {"n": 3}), ("open the 4th email", {"n": 4}), ("log in to my gmail", {"web": True, "op": "list"}), ("show my mail on the screen", {"web": True, "op": "list"}),
                       ("go to gmail and open the mail from Asha", {"web": True, "op": "read", "q": "from:Asha"}), ("check my gmail and tell me what's new", {"op": "list", "view": "inbox"}), ("check my mail and tell me what is new", {"op": "list"})):
        assert want.items() <= (parse(said) or {}).items(), (said, parse(said))
    for said, a in (("use asha@example.com for my mail", "asha@example.com"), ("my mail id is Asha@Example.com", "asha@example.com"), ("always use asha@work.example", "asha@work.example"), ("use my other gmail", None),
                    ("change my mail id", None), ("switch my mail to asha@work.example", "asha@work.example")):
        assert parse(said) == {"op": "from", "account": a}, (said, parse(said))
    assert parse("show the mail of asha@work.example")["account"] == "asha@work.example" and parse("show the mail from asha@work.example")["q"] == "from:asha@work.example"
    assert web_who("Dinner - and more - asha@example.com - Gmail - Brave") == "asha@example.com" and web_who("Gmail") is None and web_who("mail to x@y.example - Docs") is None
    assert not any(map(parse, ("use python for my mail script", "my mail is full", "my email is broken", "open the second tab", "log in to my bank", "open gmail and write to Asha", "go to gmail and delete the last mail", "open the first video", "show my photos on the screen", "open my gmail in chrome")))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        asyncio.run(go(Path(tmp)))
        asyncio.run(screen(Path(tmp) / "web"))
    asyncio.run(pics())
    assert not public("http://127.0.0.1/x") and not public("http://192.168.1.1/x") and not public("file:///c:/x") and not public("http://[::1]/x")
    now = time.mktime((2026, 12, 28, 10, 0, 0, 0, 0, -1))
    assert [when(now - x, now) for x in (3600, 86400, 5 * 86400)] == ["09:00", "yesterday 10:00", "23 Dec"] and when(now - 400 * 86400, now).endswith("2025")
    print("mail self-check: OK (a real mail client against a small server: accounts side by side, whole mails made harmless, nothing marked read, attachments saved)")
