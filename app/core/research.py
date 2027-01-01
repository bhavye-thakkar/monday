"""Web research over plain HTTP (2026-10-16): what a research answer is written from when no AI with its own web search answers.

Why: Monday's own Chrome searched for research until 2026-10-16, and engines treat an automated Chrome as a robot. Measured that day,
"the latest news about the GTA 6 release date": Google asked for a captcha and Bing answered with news homepages (Times of India,
Hindustan Times), so the answer said "no information". The same search over plain HTTP: DuckDuckGo's and Bing's pages listed Rockstar,
Xbox and Wikipedia in under a second. The owner's brief also says research launches no local Chromium. The Cloudflare route the brief
names is Browser Run (its REST `/markdown`: a page rendered in a browser of Cloudflare's, read as Markdown; the owner, 2026-10-20: "use
Cloudflare's agentic browser, the browser will be multiple like multi agent"): when CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN are in
Monday\\.env (Integrations), each source page is read in its own remote browser, several at once (`cloud_browser`, `cf_markdown`); a page it
can't read, or no keys, falls back to the plain GET below. Nothing of it runs on this PC or touches the owner's desktop.

Since 2026-10-24 the search goes to Ollama's web search first, through the owner's own Ollama (signed in to ollama.com for its cloud
models): its results come with their pages' text. Measured that day: five searches at once answered in 2 s, each on topic, while
DuckDuckGo refused the third search in a row (HTTP 202, "anomaly") and Bing listed gift shops for "GIFT City AI data centre policy".
The engines below are what's left when it can't answer (Ollama down or signed out).

Since 2026-12-27 a search goes to Exa and Parallel first, both at once (the owner: "add them in Exa and Parallel, in monday too", "rn if im using the
research its taking time"): their open services answer one plain request with the pages' own words, no account, in 0.4-0.8 s measured that day,
where three pages read in Monday's Chrome one after another, with a model asked after each, took a minute and the free engines refused this
connection. They get the search's words and nothing else.

- `look(queries)`: every question to both at once, as one numbered list; what a regular and a detailed answer are written from.

- `ollama_search(client, query)`: Ollama's web search, each result with its page's text.
- `results(client, query)`: DuckDuckGo's HTML search (real addresses behind its /l/?uddg= links), else Bing's results page.
- `headlines(client, query)`: Google News' RSS for the query, with each source and date ("the latest" needs dates).
- `page_text(html)`: what a reader sees of a page (its article or main part when it has one): no script, style, navigation, forms.
- `gather(question)`: the search, then the top results' own pages fetched together, numbered for the answer to cite.
- `gather_many(queries)`: several searches for one long request (Monday.search_text plans them), as one numbered list.
- `search_plan(text)`: a model's planned searches, one per line, as clean queries.
- `evidence(found)`: the numbered text the answer is written from.

Since 2026-10-30 (docs/adr/0014; the owner: "use Monday's Chrome only for all the things said to Monday", and "it does not inspect or
scroll through the entire website") a site is read in Monday's own Chrome, whole: `explore(chrome, starts, request, decide)` reads each
page to its bottom (chrome.Chrome.inspect), offers the pages' own links on the same site to `decide` (Monday's: Jev and a model, from
what is still missing), follows its picks, and keeps every page's coverage; `site_evidence` / `site_cited` / `coverage_lines` are what
the answer is written from and what it says it read.
Self-check: python -m core.research (offline, fixtures) · python -m core.research --live "question" (the real web: the evidence) ·
python -m core.research --pages (made-up pages in a headless Chrome of its own: long, lazy, endless, nested, tabs, a site with links)
"""
import asyncio
import base64
import contextlib
import email.utils
import html
import itertools
import json
import math
import re
import sys
import time
import urllib.parse
from fractions import Fraction
from html.parser import HTMLParser
from xml.etree import ElementTree as ET

import httpx

from . import probes

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
SEARCH_S = 8.0          # one search engine's answer
FETCH_S = 8.0           # one source page
PAGE_GRACE_S = 1.5      # enough pages are in: this long for the better placed ones still on their way
PAGE_MAX = 2_000_000    # bytes of a page that are read
SOURCES = 3             # pages read, from the top results
TRY = 6                 # results tried to find them (a video, a login wall, a PDF is skipped)
SOURCE_CHARS = 3200     # of a page's text, for the answer
SOURCE_MIN_CHARS = 300  # less is no source (a consent wall, an app shell)
HEADLINES = 4
OLLAMA_SEARCH = "/api/experimental/web_search"  # on the Ollama here (0.40); it searches as the account it is signed in to
OLLAMA_SEARCH_S = 20.0  # one search there, its pages' text included
QUERIES_MAX = 5         # searches planned for one request (gather_many)
EXA, PARALLEL = "https://mcp.exa.ai/mcp", "https://search.parallel.ai/mcp"  # (open to everyone: no account, no key)
FIT_MIN = 600           # characters of a page worth handing on at all (fit)
OPEN_SEARCH_S = 8.0     # one search there, its pages' words included
LOOK_PAGES = 5          # results asked of each of the two for one question
LOOK_KEEP = 6           # pages kept for one question alone; LOOK_KEEP_EACH when there are several
LOOK_KEEP_EACH = 4
DIG_QUERIES = 7         # questions a detailed answer looks into at most, before what is still missing
PLAN_SOURCES = 2        # pages kept from each of them
NEWS_MANY = 8           # headlines kept across them
SKIP_HOSTS = ("youtube.com", "youtu.be", "tiktok.com", "instagram.com", "facebook.com", "x.com", "twitter.com")  # no text to read
# Words that ask what is happening now: the dated headlines join the pages. A year alone doesn't ("vector databases in 2026": headlines
# about AI stocks came with it, 2026-10-16)
RECENT = re.compile(r"\b(?:latest|news|today|tonight|yesterday|this\s+(?:week|month)|recent(?:ly)?|current(?:ly)?|update[sd]?|"
                    r"announce[sd]?|release\s+date|right\s+now|happening)\b", re.I)
_SKIP_TAGS = {"script", "style", "noscript", "svg", "template", "nav", "header", "footer", "aside", "form", "button", "select", "iframe",
              "figure", "menu"}
# A site read in Monday's Chrome (explore)
PAGES_MAX = 6            # pages read for one request
EXPLORE_S = 150.0        # all of them together
CHOICES_MAX = 12         # links offered at a time to whoever picks the next ones
FOLLOW_MAX = 2           # links followed after one page
SITE_EVIDENCE_CHARS = 36000  # what the writer gets of the pages (monday.WEB_TEXT_MAX)
AREA_ORDER = {"main": 0, "aside": 1, "header": 2, "nav": 2, "footer": 3}  # a page's own content before its menus and footer
# A link that does something to an account is never opened, whoever picks it (a GET to /logout signs the owner out of Monday's Chrome)
NEVER_FOLLOW = re.compile(r"\b(?:log\s*-?\s*out|sign\s*-?\s*out|log\s*-?\s*off|unsubscribe|delete|remove|deactivate|cancel|checkout|cart|basket|"
                          r"purchase|buy\s*-?\s*now|place\s*-?\s*order|subscribe|confirm|approve|revoke|disconnect|uninstall)\b", re.I)
FILE_LINK = re.compile(r"\.(?:pdf|zip|exe|msi|dmg|apk|png|jpe?g|gif|webp|svg|ico|mp4|mp3|wav|avi|mov|iso|tar|gz|7z|rar|docx?|xlsx?|pptx?)$", re.I)
# ...nor one into an account (sign in, sign up, upgrade, billing): what is behind it needs a session, not reading (live 2026-10-30: Jev
# picked ollama.com/upgrade?plan=pro four times over for "what does each plan include", and each was a sign-in page)
ACCOUNT_LINK = re.compile(r"\b(?:sign\s*-?\s*(?:in|up)|log\s*-?\s*in|register|upgrade|billing|my\s*-?\s*account|password|forgot)\b", re.I)
_STOP = frozenset("the and for with from that this what which who how why when where are was were has have had its your you can could would "
                  "should will does did not but all any some more most about into than then them they there here tell give find show "
                  "please site website page pages web".split())
_BLOCK_TAGS = {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "br", "section", "article", "main", "blockquote", "pre",
               "dd", "dt", "table", "ul", "ol"}


def result_url(href):
    """A search result's own address. Bing links its results through /ck/a?u=a1<base64> (a page that redirects by script), Google
    through /url?q=, DuckDuckGo through /l/?uddg=. Anything else as it is."""
    try:
        if (href or "").startswith("//"):
            href = "https:" + href
        p = urllib.parse.urlsplit(href or "")
        q, host = urllib.parse.parse_qs(p.query), (p.hostname or "").lower()
        if host.endswith("bing.com") and p.path.startswith("/ck/") and (q.get("u") or [""])[0].startswith("a1"):
            s = q["u"][0][2:]
            out = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)).decode()
        elif "google." in host and p.path == "/url":
            out = (q.get("q") or q.get("url") or [""])[0]
        elif host.endswith("duckduckgo.com") and p.path.startswith("/l/"):
            out = (q.get("uddg") or [""])[0]
        else:
            return href
        return out if out.startswith(("http://", "https://")) else href
    except (ValueError, UnicodeDecodeError):
        return href


def _clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def parse_ddg(body):
    """DuckDuckGo's HTML results page -> [{title, url, snippet}], its ads left out."""
    out = []
    for chunk in re.split(r'<div class="result ', body or "")[1:]:
        if "result--ad" in chunk[:200]:
            continue
        a = re.search(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', chunk, re.S) or \
            re.search(r'href="([^"]+)"[^>]*class="result__a"[^>]*>(.*?)</a>', chunk, re.S)
        if not a:
            continue
        sn = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', chunk, re.S)
        url = result_url(html.unescape(a.group(1)))
        if url.startswith("http") and "duckduckgo.com/y.js" not in url:
            out.append({"title": _clean(a.group(2)), "url": url, "snippet": _clean(sn.group(1)) if sn else ""})
    return out


def parse_bing(body):
    """Bing's results page -> [{title, url, snippet}] (its organic results, li.b_algo)."""
    out = []
    for chunk in re.split(r'<li class="b_algo', body or "")[1:]:
        a = re.search(r"<h2[^>]*>\s*<a[^>]*href=\"([^\"]+)\"[^>]*>(.*?)</a>", chunk, re.S)
        if not a:
            continue
        sn = re.search(r"<p[^>]*>(.*?)</p>", chunk, re.S)
        url = result_url(html.unescape(a.group(1)))
        if url.startswith("http"):
            out.append({"title": _clean(a.group(2)), "url": url, "snippet": _clean(sn.group(1)) if sn else ""})
    return out


def parse_news(xml_text):
    """Google News' RSS -> [{title, source, date, url}], newest first."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    items = []
    for it in root.iter("item"):
        title, link = (it.findtext("title") or "").strip(), (it.findtext("link") or "").strip()
        src = (it.findtext("source") or "").strip()
        try:
            when = email.utils.parsedate_to_datetime(it.findtext("pubDate") or "")
        except (TypeError, ValueError):
            when = None
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3]
        if title and link:
            items.append({"title": title, "source": src, "date": when.strftime("%Y-%m-%d") if when else None, "url": link,
                          "ts": when.timestamp() if when else 0})
    return sorted(items, key=lambda x: -x["ts"])


class _Text(HTMLParser):
    """A page's visible text, in reading order: skipped parts left out, block elements on their own lines; an <article>'s or <main>'s
    text kept apart, since that is the page's own content when there is one."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip, self.main, self.all, self.inner = 0, 0, [], []

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP_TAGS:
            self.skip += 1
        elif tag in ("article", "main"):
            self.main += 1
        if tag in _BLOCK_TAGS:
            self._put("\n")

    def handle_endtag(self, tag):
        if tag in _SKIP_TAGS and self.skip:
            self.skip -= 1
        elif tag in ("article", "main") and self.main:
            self.main -= 1
        if tag in _BLOCK_TAGS:
            self._put("\n")

    def handle_data(self, data):
        if not self.skip and data.strip():
            self._put(data)

    def _put(self, s):
        self.all.append(s)
        if self.main:
            self.inner.append(s)


def page_text(markup):
    p = _Text()
    try:
        p.feed(markup or "")
        p.close()
    except Exception:  # broken markup: what was read so far
        pass

    def tidy(parts):
        lines = (re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in "".join(parts).split("\n"))
        return "\n".join(ln for ln in lines if len(ln) > 1)
    inner = tidy(p.inner)
    return inner if len(inner) >= SOURCE_MIN_CHARS else tidy(p.all)


# Money (2026-12-24: "convert 100 dollars to rupees" got a rate an AI remembered). The European Central Bank's rates, new each working day; no key, and only the
# two codes are sent.
RATES = "https://api.frankfurter.dev/v1/latest"
MONEY = {"USD": "US dollars", "INR": "Indian rupees", "EUR": "euros", "GBP": "British pounds", "JPY": "Japanese yen", "CNY": "Chinese yuan", "AUD": "Australian dollars",
         "CAD": "Canadian dollars", "SGD": "Singapore dollars", "CHF": "Swiss francs"}


def _sum(x, code):
    """9285.0 -> "9,285", 928500 rupees -> "9,28,500", 0.0108 -> "0.0108"."""
    whole, _, cents = (f"{x:.2f}" if x >= 1 else f"{x:.4f}").partition(".")
    return re.sub(r"(?<=\d)(?=(?:\d\d)+\d$)", ",", whole) * (code == "INR") + f"{int(whole):,}" * (code != "INR") + (f".{cents}" if cents.strip("0") else "")


# Sums (2026-12-24): "17% of 2340", "234 times 56", "add 18% gst to 2500". Words become signs, and one word that is left over makes it no sum at all: then the chat answers, as before.
_ASKS_SUM = re.compile(r"^(?:(?P<sure>calculate|compute|work\s+out|solve)|(?:and\s+)?(?:what(?:'s|\s+is|\s+are)|how\s+much\s+(?:is|are)|tell\s+me))\s+(?:(?:what|how\s+much)\s+(?:is\s+)?)?", re.I)
_ON_TOP = r"(?:gst|vat|tax|tip|brokerage|commission|stamp\s+duty)"
_SUM_SAID = [(re.compile(a, re.I), b) for a, b in (
    (r"[₹$€£]|\brs\.?(?=\s|\d)|\b(?:rupees|dollars|euros|pounds)\b|\bthe\b", " "), (r"\b(?:per\s+cent|percent)\b", "%"),
    (r"^what\s*%(?:age)?\s+of\s+(.+?)\s+is\s+(.+)$", r"(\2)/(\1)*100"), (r"^(.+?)\s+as\s+(?:a\s+)?(?:%|percentage)\s+of\s+(.+)$", r"(\1)/(\2)*100"),
    (r"^add\s+(.+?)\s+(?:gst\s+|tax\s+|tip\s+)?to\s+(.+)$", r"(\2)+\1"), (r"^(?:subtract|take)\s+(.+?)\s+from\s+(.+)$", r"(\2)-\1"),
    (rf"^(\d+(?:\.\d+)?\s*%)\s+{_ON_TOP}\s+(?:on|of)\s+([^-]+)$", r"\1*(\2)"), (rf"^{_ON_TOP}\s+(?:on|of)\s+([^-]+?)\s+(?:at|@)\s+(\d+(?:\.\d+)?\s*%)$", r"\2*(\1)"),  # ("18 percent gst on 45000": 2026-12-25)
    (rf"^(.+?)(?<![%\s])\s*(?:\+|\b(?:plus|with|and)\b)\s*(\d+(?:\.\d+)?\s*%)\s+{_ON_TOP}$", r"(\1)+\2"),
    (r"^(.+?%)\s+(?:off|discount)\s+(?:on\s+|of\s+)?(.+)$", r"(\2)-\1"), (r"^(.+?)\s+(?:with|after)\s+(.+?%)\s+(?:off|discount)$", r"(\1)-\2"),
    (r"^(?:divide|split)\s+(.+?)\s+(?:by|between|among)\s+(\S+)(?:\s+(?:people|persons|friends|ways))?$", r"(\1)/\2"), (r"^multiply\s+(.+?)\s+(?:by|with|and)\s+(.+)$", r"(\1)*\2"),
    (r"%\s*of\b", "%*"), (r"\b(?:a\s+)?half\s+of\b", "(1/2)*"), (r"\b(?:a|one)\s+third\s+of\b", "(1/3)*"), (r"\b(?:a|one)\s+quarter\s+of\b", "(1/4)*"),
    (r"\bsquare\s+root\s+of\b", "√"), (r"\bsquared\b", "^2"), (r"\bcubed\b", "^3"), (r"\b(?:raised\s+)?to\s+(?:the\s+)?power\s+(?:of\s+)?", "^"),
    (r"\b(?:multiplied\s+by|times|into)\b|(?<=[\d\s)])[x×](?=[\d\s(])", "*"), (r"\bdivided\s+by\b|÷", "/"), (r"\bplus\b", "+"), (r"\bminus\b|−", "-"), (r"\*\*", "^"))]
_SUM_TOKEN = re.compile(r"\s*(?:(?P<n>\d[\d,]*(?:\.\d+)?|\.\d+)(?:\s*(?P<k>k|thousand|lakhs?|lacs?|crores?|million|billion)\b)?|(?P<op>[-+*/^()√%]))", re.I)
_SUM_BIG = {"k": 10 ** 3, "thousand": 10 ** 3, "lakh": 10 ** 5, "lac": 10 ** 5, "crore": 10 ** 7, "million": 10 ** 6, "billion": 10 ** 9}
_SUM_WORDS = {w: str(i) for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}


def _worked_out(tokens):
    """The value of a sum's tokens as a Fraction. "+ 18%" after a value means 18 % of that value, as on any calculator. ValueError: not a sum."""
    def take(*ops):
        return tokens.pop(0) if tokens and tokens[0] in ops else None

    def one():
        if take("-"):
            return -one()[0], False
        if take("√"):
            v = one()[0]
            if v < 0:
                raise ValueError("root")
            a, b = math.isqrt(v.numerator), math.isqrt(v.denominator)
            return (Fraction(a, b) if a * a == v.numerator and b * b == v.denominator else Fraction(math.sqrt(v))), False
        if take("("):
            v = added()[0]
            if not take(")"):
                raise ValueError("bracket")
        elif tokens and isinstance(tokens[0], Fraction):
            v = tokens.pop(0)
        else:
            raise ValueError("not a sum")
        if take("%"):
            return v / 100, True
        if take("^"):
            e = one()[0]
            if e.denominator != 1 or abs(e) > 256 or abs(v) > 10 ** 6:
                raise ValueError("too large")
            v **= int(e)
        return v, False

    def multiplied():
        v, share = one()
        while op := take("*", "/"):
            w, _ = one()
            v, share = (v * w if op == "*" else v / w), False
        return v, share

    def added():
        v, share = multiplied()
        while op := take("+", "-"):
            w, part = multiplied()
            w = v * w if part and not share else w
            v, share = (v + w if op == "+" else v - w), share and part
        return v, share

    v, _ = added()
    if tokens:
        raise ValueError("more than a sum")
    return v


def _told(v, indian, fine=6):
    """A worked-out number in words: "8,100", "about 8.05", "2,40,000"."""
    near = round(v, fine)
    exact = near == v
    near = near if exact else round(v, 2) if abs(v) >= 1 else round(v, 4)
    if abs(v) >= 10 ** 18 or v and not near:
        return "about " + f"{float(v):.4g}".replace("e+", " × 10^").replace("e-0", " × 10^-").replace("e-", " × 10^-")
    whole, _, part = f"{abs(float(near)):.6f}".partition(".") if near.denominator != 1 else (str(abs(near.numerator)), "", "")
    whole = re.sub(r"(?<=\d)(?=(?:\d\d)+\d$)", ",", whole) if indian else f"{int(whole):,}"
    return "about " * (not exact) + "-" * (near < 0) + whole + (f".{part.rstrip('0')}" if part.rstrip("0") else "")


# Units (2026-12-25): "2 acres in square feet" was a free AI's guess at arithmetic. (kind, how it is said, how many of the kind's first, its name in the answer). What isn't the same
# everywhere (a bigha, a gallon) stays the chat's; a cup says which one it is (2027-01-01).
_SQ = r"(?:sq\.?|square)\s*"
_UNITS = [(kind, re.compile(said, re.I), Fraction(n), Fraction(off), name) for kind, said, n, off, name in (
    ("length", r"m|met(?:er|re)s?", "1", 0, "metres"), ("length", r"kms?|kilomet(?:er|re)s?", "1000", 0, "km"), ("length", r"cms?|centimet(?:er|re)s?", "0.01", 0, "cm"), ("length", r"mm|millimet(?:er|re)s?", "0.001", 0, "mm"),
    ("length", r"ft|foot|feet|'", "0.3048", 0, "feet"), ("length", r"in|inch|inches", "0.0254", 0, "inches"), ("length", r"yards?|yds?", "0.9144", 0, "yards"), ("length", r"miles?", "1609.344", 0, "miles"),
    ("area", _SQ + r"(?:m|met(?:er|re)s?)", "1", 0, "square metres"), ("area", _SQ + r"(?:ft|foot|feet)", "0.09290304", 0, "square feet"), ("area", _SQ + r"(?:yards?|yds?)|gaj|vaar", "0.83612736", 0, "square yards"),
    ("area", r"acres?", "4046.8564224", 0, "acres"), ("area", r"hectares?", "10000", 0, "hectares"), ("area", r"gunthas?", "101.17141056", 0, "guntha"),
    ("weight", r"kgs?|kilos?|kilograms?", "1", 0, "kg"), ("weight", r"g|gms?|grams?", "0.001", 0, "grams"), ("weight", r"lbs?|pounds?", "0.45359237", 0, "pounds"), ("weight", r"oz|ounces?", "0.028349523125", 0, "ounces"),
    ("weight", r"quintals?", "100", 0, "quintals"), ("weight", r"tonnes?", "1000", 0, "tonnes"),
    ("volume", r"l|lit(?:er|re)s?", "1", 0, "litres"), ("volume", r"ml|millilit(?:er|re)s?", "0.001", 0, "ml"), ("volume", r"tsps?|tea\s?spoons?", "0.005", 0, "teaspoons"), ("volume", r"tbsps?|table\s?spoons?", "0.015", 0, "tablespoons"), ("volume", r"cups?", "0.24", 0, "cups"),
    ("heat", r"c|celsius|centigrade", "1", 0, "°C"), ("heat", r"f|fahrenheit", "5/9", "-160/9", "°F"))]
_UNIT = r"(?:degrees?\s+|°\s*)?(?P<%s>" + "|".join(u[1].pattern for u in _UNITS) + ")"
_MANY = r"(?P<said>(?P<n>\d[\d,]*(?:\.\d+)?|\.\d+|an?|one)\s*(?P<k>k\b|thousand|lakhs?|lacs?|crores?|million)?\s*" + _UNIT % "a" + r"(?:\s*(?P<i>\d\d?(?:\.\d+)?)(?:\s*(?:inch|inches|in(?=\s+(?:in|to)\b)|\"))?)?)"
_CONVERT = [re.compile(x, re.I) for x in (
    r"^(?:convert\s+|(?:what(?:'s|\s+is|\s+are)|how\s+much\s+(?:is|are))\s+)?" + _MANY + r"\s+(?:in|to|into|(?:is|are)\s+how\s+many)\s+" + _UNIT % "b" + "$",
    r"^how\s+many\s+" + _UNIT % "b" + r"\s+(?:(?:are|is)\s+(?:there\s+)?)?(?:in\s+)?" + _MANY + "$")]
_EMI = re.compile(r"^(?:(?:what(?:'s|\s+is|\s+would\s+be)|calculate|how\s+much\s+(?:is|would\s+be))\s+)?(?:the\s+|my\s+)?emi\s+(?:on|for|of)\s+(?:an?\s+)?(?:loan\s+of\s+)?(?:₹|rs\.?|rupees)?\s*(?P<n>\d[\d,]*(?:\.\d+)?)\s*"
                  r"(?P<k>thousand|lakhs?|lacs?|crores?)?(?:\s+rupees)?(?:\s+(?:home\s+|car\s+)?loan)?\s+at\s+(?P<r>\d+(?:\.\d+)?)\s*(?:%|per\s?cent)(?:\s+interest)?\s+(?:for|over)\s+(?P<t>\d+)\s*(?P<y>years?|yrs?|months?)$", re.I)


def convert(text):
    """"2 acres in square feet" -> "2 acres is 87,120 square feet."; "emi on 20 lakh at 8.5% for 20 years" -> the month's sum and the interest in all; None: neither."""
    many = lambda n, k: (Fraction(1) if n[0].isalpha() else Fraction(n.replace(",", ""))) * _SUM_BIG.get((k or "").lower().rstrip("s"), 1)  # noqa: E731
    m = _EMI.match(text)
    if m:
        p, r, months = float(many(m["n"], m["k"])), float(m["r"]) / 1200, int(m["t"]) * (12 if m["y"][0] in "yY" else 1)
        if not (p and r and 0 < months <= 600):
            return None
        pay = p * r / (1 - (1 + r) ** -months)
        return f"That's about ₹{_sum(round(pay), 'INR')} a month: ₹{_sum(round(pay * months - p), 'INR')} of interest on top of the ₹{_sum(p, 'INR')}, at the same rate all the way."
    m = next(filter(None, (rx.match(text) for rx in _CONVERT)), None)
    a, b = ((next(u for u in _UNITS if u[1].fullmatch(m[g])) for g in "ab") if m else (None, None))
    if not m or a[0] != b[0] or a is b or m["i"] and a[4] != "feet":
        return None
    v = ((many(m["n"], m["k"]) + (Fraction(m["i"]) / 12 if m["i"] else 0)) * a[2] + a[3] - b[3]) / b[2]
    said = m["said"].strip()
    return f"{said[0].upper()}{said[1:]} is {_told(v, bool(re.search(r'lakh|lac|crore|[0-9],[0-9][0-9],[0-9]{3}', said, re.I)), 3)} {b[4]}." + (" That's with 240 ml to a cup; some recipes take 250." if "cups" in (a[4], b[4]) else "")


def reckon(text):
    """"what's 17% of 2340" -> "17% of 2340 is 397.8."; None: this isn't a sum, or could be something else ("9/11", "24/7", "1920x1080", "2024-25")."""
    if len(text) > 120 or not re.search(r"\d|\bhow\s+many\b|\b(?:plus|minus|times|divided|percent|root)\b", text):
        return None
    unit = convert(text)
    if unit:
        return unit
    ask = _ASKS_SUM.match(text)
    said = re.sub(r"\s*(?:=|\bequals?(?:\s+to)?|\bmakes?)\s*\??$|\?$", "", text[ask.end():] if ask else text, flags=re.I).strip()
    sure = bool(ask and ask["sure"]) or text.rstrip(" ?").endswith("=")
    if not sure and (re.fullmatch(r"\d+(?:[-/]\d+)+|\d+[x×]\d+", said) or not ask and re.fullmatch(r"[\d\s.,-]+", said)):
        return None
    if len({{"₹": "r", "$": "d", "€": "e", "£": "p"}.get(w[0], w[0].lower()) for w in re.findall(r"rupee|\brs\b|dollar|euro|pound|[₹$€£]", said, re.I)}) > 1:
        return None  # ("100 dollars plus 500 rupees" is no 600)
    x = re.sub(r"[a-z]+", lambda m: _SUM_WORDS.get(m[0].lower(), m[0]), said, flags=re.I)
    for rx, to in _SUM_SAID:
        x = rx.sub(to, x)
    tokens, at, x = [], 0, x.strip()
    while at < len(x):
        m = _SUM_TOKEN.match(x, at)
        if not m:
            return None
        tokens.append(m["op"] or Fraction(m["n"].replace(",", "")) * _SUM_BIG.get((m["k"] or "").lower().rstrip("s"), 1))
        at = m.end()
    if not any(t in tuple("+-*/^√") for t in tokens if isinstance(t, str)):
        return None
    try:
        v = _worked_out(tokens)
        float(v)  # (a number no float holds is the chat's)
    except ZeroDivisionError:
        return "Nothing can be divided by zero."
    except (ValueError, OverflowError, RecursionError):
        return None
    out = _told(v, bool(re.search(r"\b(?:lakhs?|lacs?|crores?|rs|rupees)\b|₹|\d,\d\d,\d{3}", text, re.I)))
    share = "%" if re.search(r"\b(?:what\s+(?:%|percent(?:age)?|per\s+cent)\s+of|as\s+(?:a\s+)?percent(?:age)?\s+of)\b", text, re.I) else ""
    return (f"{said} is " if said[0].isdigit() and not share else "That's ") + out + share + "."


async def money(n, a, b, c=None):
    """What `n` of currency `a` is in `b`, with the rate and its day; raises httpx.HTTPError, KeyError or ValueError when the bank's rate didn't come."""
    async with contextlib.nullcontext(c) if c else client() as c:
        r = await c.get(RATES, params={"base": a, "symbols": b})
        r.raise_for_status()
        d = r.json()
    one, day = float(d["rates"][b]), time.strptime(d["date"], "%Y-%m-%d")
    return f"{_sum(n, a)} {MONEY[a].rstrip('s') if n == 1 else MONEY[a]} = {_sum(n * one, b)} {MONEY[b]}, at the European Central Bank's rate of {day.tm_mday} {time.strftime('%B', day)}: 1 {a} = {one:g} {b}. A bank or card adds its own fee."


# The weather (2026-12-30: a whole web search was made for "will it rain tomorrow"). Open-Meteo's forecast: no key, and only the place's name leaves this PC.
PLACES, FORECAST = "https://geocoding-api.open-meteo.com/v1/search", "https://api.open-meteo.com/v1/forecast"
_SKY = ((0, "clear sky"), (1, "mostly clear"), (2, "partly cloudy"), (3, "cloudy"), (48, "fog"), (57, "drizzle"), (67, "rain"), (77, "snow"), (82, "rain showers"), (86, "snow showers"), (99, "thunderstorms"))
_SAID_FOR = {"goa": "Panjim", "kashmir": "Srinagar", "kerala": "Kochi", "bombay": "Mumbai", "bangalore": "Bengaluru", "madras": "Chennai", "calcutta": "Kolkata", "trivandrum": "Thiruvananthapuram"}  # (a state, or an old name: "goa" was Genoa, "bangalore" a street in Karachi)


async def weather(place, day=0, days=1, ask=None, home=None, c=None):
    """The forecast for `place`, `days` days from `day` (0: today) on, or None when there's no such place. `ask`: "rain" or "raining" (now) puts that answer first.
    A big place in the owner's own country (`home`) comes before a namesake. Raises httpx.HTTPError, KeyError, IndexError, TypeError or ValueError when it didn't come."""
    async with contextlib.nullcontext(c) if c else client() as c:
        r = await c.get(PLACES, params={"name": _SAID_FOR.get(place.lower(), place), "count": 10, "language": "en"})
        r.raise_for_status()
        its = r.json().get("results") or []
        if not its:
            return None
        p = next((x for x in its if x.get("country_code") == home and (x.get("population") or 0) >= 100_000), its[0])
        r = await c.get(FORECAST, params={"latitude": p["latitude"], "longitude": p["longitude"], "timezone": "auto", "forecast_days": 8, "current": "temperature_2m,apparent_temperature,weather_code", "hourly": "precipitation_probability",
                                          "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset"})
        r.raise_for_status()
        d = r.json()
    sky = lambda n: next(w for top, w in _SKY if n <= top)  # noqa: E731
    name, now, by = ", ".join(dict.fromkeys(x for x in (p["name"], p.get("admin1"), p.get("country")) if x)), d["current"], d["daily"]
    called = lambda i: ("Today", "Tomorrow")[i] if i < 2 else time.strftime("%A", time.strptime(by["time"][i], "%Y-%m-%d"))  # noqa: E731
    if ask in ("sunrise", "sunset"):
        return f"{ask.capitalize()} in {name} {called(day).lower() if day < 2 else 'on ' + called(day)} is at {by[ask][day][11:16]}, local time there."
    rain = lambda i: by["precipitation_probability_max"][i]  # noqa: E731
    lines = [f"{called(i)}: {round(by['temperature_2m_min'][i])} to {round(by['temperature_2m_max'][i])} °C, {sky(by['weather_code'][i])}" + (f", {rain(i)}% chance of rain" if rain(i) is not None else "") + "."
             for i in range(day, min(day + days, len(by["time"])))]
    left = [n for t, n in zip(d["hourly"]["time"], d["hourly"]["precipitation_probability"]) if n is not None and now["time"][:13] <= t[:13] and t[:10] == by["time"][0]]
    chance = max(left, default=None) if day == 0 else rain(day)  # (today: only the hours to come, not this morning's rain)
    if ask == "rain" and days == 1 and chance is not None:
        lines.insert(0, f"{'Probably yes' if chance >= 60 else 'Maybe' if chance >= 30 else 'Probably not'}, in {name}" + (f": {chance}% for the rest of today." if day == 0 else "."))
    elif ask == "raining":
        lines.insert(0, f"{'Yes' if now['weather_code'] > 48 else 'No'}: {sky(now['weather_code'])} in {name} right now, {round(now['temperature_2m'])} °C.")
    else:
        lines.insert(0, f"{name}: {round(now['temperature_2m'])} °C now, feels like {round(now['apparent_temperature'])}, {sky(now['weather_code'])}." if day == 0 else f"{name}:")
    return "\n".join(lines)


def client():
    return httpx.AsyncClient(headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}, follow_redirects=True,
                             verify=probes.tls(), timeout=httpx.Timeout(SEARCH_S, connect=4))


async def results(c, query):
    """-> (engine, [{title, url, snippet}], why): DuckDuckGo first, else Bing; why says what failed when neither listed anything. Results about
    something else count as none (chrome.on_topic, the check Monday's Chrome makes): 2026-12-21, with Ollama's web search out of credits,
    Bing over plain HTTP answered "the history of russia" with WhatsApp's, Gemini's and Zhihu's pages, and a whiteboard was drawn from them."""
    from .chrome import on_topic
    why = []
    for engine, url, parse in (("DuckDuckGo", "https://html.duckduckgo.com/html/?q={}", parse_ddg),
                               ("Bing", "https://www.bing.com/search?q={}&setlang=en", parse_bing)):
        try:
            r = await c.get(url.format(urllib.parse.quote_plus(query)))
            found = parse(r.text) if r.status_code == 200 else []
            if found and on_topic(query, found):
                return engine, found, None
            why.append(f"{engine}: " + (f"HTTP {r.status_code}" if r.status_code != 200 else f"results about something else ({found[0]['title'][:60]}…)"
                                        if found else "no results it would show (a robot check?)"))
        except httpx.HTTPError as e:
            why.append(f"{engine}: {type(e).__name__}")
    return None, [], "; ".join(why)


async def ollama_search(c, query, n=TRY):
    """Ollama's web search through the Ollama here: -> [{title, url, text}] (the text is the page's, already read), [] when it can't
    answer (Ollama down, signed out of ollama.com, a version without it)."""
    try:
        r = await c.post(probes.OLLAMA + OLLAMA_SEARCH, json={"query": query, "max_results": n}, timeout=OLLAMA_SEARCH_S)
        rows = (r.json() or {}).get("results") or [] if r.status_code == 200 else []
    except (httpx.HTTPError, ValueError):
        return []
    return [{"title": x.get("title") or x["url"], "url": x["url"], "text": (x.get("content") or "").strip()} for x in rows if x.get("url")]


async def open_tool(c, url, name, args):
    """One tool of an open MCP server, over one plain request -> its result, {} when it can't answer (down, refused, over its limit)."""
    try:
        r = await c.post(url, headers={"Accept": "application/json, text/event-stream"}, timeout=OPEN_SEARCH_S,
                         json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
        t = r.text if r.status_code == 200 else "{}"
        if "event-stream" in r.headers.get("content-type", ""):  # (split at "\n" alone: a page's words may hold the other line ends)
            t = next((ln[5:] for ln in reversed(t.split("\n")) if ln.startswith("data:")), "{}")
        got = json.loads(t).get("result")
    except (httpx.HTTPError, ValueError, AttributeError):
        return {}
    return got if isinstance(got, dict) and not got.get("isError") else {}


_EXA_ONE = re.compile(r"Title: (?P<title>[^\n]*)\nURL: (?P<url>https?://\S+)\n(?:Published: (?P<date>[^\n]*)\n)?(?:Author: [^\n]*\n)?(?:(?:Highlights|Text|Summary):\s*)?(?P<text>.*)", re.S)


def _row(title, url, date, text):
    day = re.match(r"\d{4}-\d\d-\d\d", str(date or ""))
    text = re.sub(r"\n{3,}", "\n\n", html.unescape(str(text or ""))).strip().removesuffix("---").strip()
    return {"title": " ".join(str(title or url).split())[:200], "url": str(url), "date": day[0] if day else None, "text": text[:PAGE_MAX]}


def parse_exa(got, asked=None):
    """Exa's answer (its text: a Title, a URL, a date and the page's words, one after another, a line --- between two) -> [{title, url, date, text}]. A page whose own words look like
    another page's entry (a list of links; one made to name a source it isn't, 2026-12-28) stays one page; more entries than were `asked` for: one of them is made up, and which
    can't be told, so none is taken (Parallel's answer has fields of its own)."""
    said = "\n".join(str(p.get("text") or "") for p in got.get("content") or [] if isinstance(p, dict))
    ones = [m for m in map(_EXA_ONE.match, re.split(r"(?:\A|\n---\s*\n+)(?=Title: [^\n]*\nURL: )", said)) if m]
    return [] if asked and len(ones) > asked else [_row(m["title"], m["url"], m["date"], m["text"]) for m in ones]


def parse_parallel(got):
    """Parallel's answer -> [{title, url, date, text}]."""
    rows = (got.get("structuredContent") or {}).get("results")
    said = lambda x: [x] if isinstance(x, str) else x if isinstance(x, list) else []  # noqa: E731  (one passage as plain words: not its letters)
    return [_row(r.get("title"), r["url"], r.get("publish_date"), "\n\n".join(str(x) for x in said(r.get("excerpts"))))
            for r in rows or [] if isinstance(r, dict) and str(r.get("url") or "").startswith(("https://", "http://"))]


_BITS = re.compile(r"[^\s@]+@[^\s@]+\.\w+|(?:\b[A-Za-z]:\\|\\\\)[^\s\"'“”]*|(?<![\w.])\+?\d[\d\s().-]{8,}\d(?![\w.])|\b(?:password|passcode|pin|otp|cvv)(?:\s+(?:is|was)|\s*[:=])\s*\S+", re.I)


def public(query):
    """A search without what has no business in one: mail addresses, paths on this PC, phone and card numbers, a password said (2026-12-28). ponytail: by their shape; a home address
    has none, and goes as typed."""
    def keep(m):
        nums = re.findall(r"\d+", m[0])
        return m[0] if m[0][0] in "+0123456789" and (len("".join(nums)) < 10 or all(re.fullmatch(r"1[5-9]\d\d|20\d\d", x) for x in nums)) else " "  # (1990 1995 2001: years)
    return " ".join(_BITS.sub(keep, query or "").split()) or "?"


async def open_search(c, query, n=LOOK_PAGES):
    """Exa and Parallel asked at once -> (which answered, [{title, url, date, text}]): their pages in turn, each once, those with words to read. The slower
    one is waited for PAGE_GRACE_S after the first has answered."""
    async def one(url, name, args, read):
        try:  # (an answer of another shape, or one that only sends pings, costs its own pages and no other's: the time limit of a request counts from its last byte)
            return read(await asyncio.wait_for(open_tool(c, url, name, args), OPEN_SEARCH_S + 1))
        except Exception as e:
            print(time.strftime("%H:%M:%S"), f"research: {url.split('/')[2]}: {type(e).__name__}: {str(e)[:120]}", flush=True)
            return []
    query = public(query)
    both = await enough([one(EXA, "web_search_exa", {"query": query, "numResults": n}, lambda got: parse_exa(got, n)),
                         one(PARALLEL, "web_search", {"objective": query, "search_queries": [query[:200]]}, parse_parallel)], 1, lambda rows: len(rows) > 1)
    out, seen = [], set()
    for pair in itertools.zip_longest(*((rows or [])[:2 * n] for rows in both)):
        for r in pair:
            if r and len(r["text"]) >= SOURCE_MIN_CHARS and norm_url(r["url"]) not in seen and not any(s in site_of(r["url"]) for s in SKIP_HOSTS):
                seen.add(norm_url(r["url"]))
                out.append(r)
    return " and ".join(name for name, rows in zip(("Exa", "Parallel"), both) if rows), out


async def look(queries, recent=None, chars=SOURCE_CHARS):
    """Every question of `queries` put to the open search services at once, with the dated headlines for anything current -> gather_many's shape. `sources` is
    empty when neither service answered: the caller goes the older ways then."""
    recent = bool(RECENT.search(queries[0])) if recent is None else recent
    keep = LOOK_KEEP if len(queries) == 1 else LOOK_KEEP_EACH
    async with client() as c:
        *got, news = await asyncio.gather(*(open_search(c, q) for q in queries), headlines(c, queries[0]) if recent else asyncio.sleep(0, []))
    founds = [{"query": q, "engine": who, "browsers": who, "news": [], "results": [], "why": None if rows else "Exa and Parallel found nothing to read",
               "sources": [{"n": i, "title": r["title"][:120], "url": r["url"], "date": r["date"], "text": r["text"][:chars]} for i, r in enumerate(rows[:keep], 1)]}
              for q, (who, rows) in zip(queries, got)]
    return merge([*founds, {**founds[0], "sources": [], "news": news}])


async def headlines(c, query):
    try:
        r = await c.get(f"https://news.google.com/rss/search?q={urllib.parse.quote_plus(query)}&hl=en-IN&gl=IN&ceid=IN:en")
        return parse_news(r.text)[:HEADLINES] if r.status_code == 200 else []
    except httpx.HTTPError:
        return []


CF_API = "https://api.cloudflare.com/client/v4/accounts/{}/browser-run/markdown"  # (Browser Run's quick action, docs 2026-09: was /browser-rendering/)
CF_S = 20.0  # one page in a Cloudflare browser: it renders the page (what scripts draw included), so slower than a GET
# Chromium (Browser Run's default) first, Kitesurf when it reads nothing (blog.cloudflare.com/kitesurf, the owner's link, 2026-11-01: an
# agent-first browser on Workers, free in beta, lighter on Cloudflare's machines but ~1.7x slower to answer). Measured here that day, the
# owner's account: Chromium 0.1-3.4 s and 0.5-0.6 s of browser time a page, Kitesurf 3.7-5.9 s and 1.2-3.4 s; the owner asked for fast
CF_ENGINES = (None, "kitesurf")


CF_ACCOUNT = re.compile(r"[0-9a-f]{32}")  # a Cloudflare account ID: 32 hex characters (2026-11-01: the account's name, an e-mail's, was saved)


def cloud_browser():
    """Cloudflare Browser Run: (account id, API token) from the environment or Monday\\.env, or None when either is missing or the account
    ID isn't one (then research says so: pages read over plain HTTP). Keys are read here, never logged or returned to a page."""
    from . import jev
    vals = jev.read_env_file()
    acc, tok = (jev.setting("CLOUDFLARE_ACCOUNT_ID", vals) or "").strip().lower(), jev.setting("CLOUDFLARE_API_TOKEN", vals)
    return (acc, tok) if tok and CF_ACCOUNT.fullmatch(acc) else None


async def cf_markdown(c, url, cloud):
    """A page as one of Cloudflare's browsers read it (Browser Run's /markdown: the rendered page as Markdown), Kitesurf first and Chromium
    when Kitesurf read too little (CF_ENGINES), or "" when neither could (no success, an HTTP error, a timeout). Each call is its own remote
    browser: a search's pages are read in several at once."""
    best = ""
    for engine in CF_ENGINES:
        try:
            r = await c.post(CF_API.format(cloud[0]) + (f"?browser={engine}" if engine else ""), json={"url": url},
                             headers={"Authorization": f"Bearer {cloud[1]}"}, timeout=CF_S)
            d = r.json() if r.status_code == 200 else {}
            md = (d.get("result") or "") if isinstance(d, dict) and d.get("success") and isinstance(d.get("result"), str) else ""
        except (httpx.HTTPError, ValueError, asyncio.TimeoutError):
            md = ""
        best = max(best, md, key=len)
        if len(best) >= SOURCE_MIN_CHARS:
            break
    return best


async def fetch_text(c, url, cloud=None):
    """A page's text, or "" (not HTML, too slow, an error page, nothing to read). With Cloudflare's browsers configured (`cloud`), the page as
    one of them rendered it, the plain GET only when that gave nothing."""
    if cloud:
        md = await cf_markdown(c, url, cloud)
        if len(md) >= SOURCE_MIN_CHARS:
            return md[:PAGE_MAX], url
    try:
        async with c.stream("GET", url, timeout=FETCH_S) as r:
            if r.status_code != 200 or "html" not in r.headers.get("content-type", "html"):
                return "", str(r.url)
            body = b""
            async for chunk in r.aiter_bytes():
                body += chunk
                if len(body) > PAGE_MAX:
                    break
            return page_text(body.decode(r.encoding or "utf-8", "replace")), str(r.url)
    except (httpx.HTTPError, asyncio.TimeoutError):
        return "", url


async def enough(asks, n, good):
    """The answers of `asks`, in their order: all of them, or, once n are good, those that come within PAGE_GRACE_S more; one that isn't there by then is None. Of six
    pages two or three are used, and the slowest was waited for each time: 8 s, through Cloudflare's browsers up to 48 (2026-12-27)."""
    asks = [asyncio.ensure_future(a) for a in asks]
    waiting, end = set(asks), None
    try:
        while waiting:
            if end is None and sum(a.done() and bool(good(a.result())) for a in asks) >= n:
                end = time.monotonic() + PAGE_GRACE_S
            done, waiting = await asyncio.wait(waiting, timeout=None if end is None else max(0, end - time.monotonic()), return_when=asyncio.FIRST_COMPLETED)
            if not done:
                break
        return [a.result() if a.done() else None for a in asks]
    finally:
        for a in waiting:
            a.cancel()
        await asyncio.gather(*waiting, return_exceptions=True)


async def gather(query, recent=None, n=SOURCES, gate=None):
    """The search for `query`, its top results' pages read together, and for anything current the dated headlines. Ollama's web search
    first (its results come read); else an engine's results page, then those pages. gate: one engine search at a time (gather_many).
    -> {"query", "engine", "sources": [{n, title, url, text}], "news": [{n, title, source, date, url}], "results", "why"}"""
    recent = bool(RECENT.search(query)) if recent is None else recent
    cloud = cloud_browser()
    skip = lambda u: any(h in (urllib.parse.urlsplit(u).hostname or "") for h in SKIP_HOSTS)  # noqa: E731
    async with client() as c:
        hits, news = await asyncio.gather(ollama_search(c, query), headlines(c, query) if recent else asyncio.sleep(0, []))
        picks = [h for h in hits if not skip(h["url"])][:TRY]
        if picks:
            engine, why, how = "Ollama web search", None, "Ollama's web search"
            found = [{"title": h["title"], "url": h["url"], "snippet": h["text"][:200]} for h in picks]
            texts = [(h["text"], None) for h in picks]
            thin = [i for i, h in enumerate(picks) if len(h["text"]) < SOURCE_MIN_CHARS] if cloud else []
            if thin:  # (the owner, 2026-11-01: "use it from now on for research"): Cloudflare's browsers read the pages Ollama's search gave too
                # little text for, all at once. Not the others: re-reading them all took a search from 1.9 s to 15.5 s, measured that day,
                # for the same SOURCE_CHARS a page
                read = await enough([cf_markdown(c, picks[i]["url"], cloud) for i in thin], n - len(picks) + len(thin), lambda md: len(md) >= SOURCE_MIN_CHARS)
                for i, md in zip(thin, read):
                    if md and len(md) >= SOURCE_MIN_CHARS:
                        texts[i], how = (md[:PAGE_MAX], None), "Ollama's web search and Cloudflare's browsers"
        else:
            async with gate or contextlib.nullcontext():
                engine, found, why = await results(c, query)
            picks, how = [r for r in found if not skip(r["url"])][:TRY], "Cloudflare's browsers" if cloud else "plain HTTP"
            texts = [t or ("", None) for t in await enough([fetch_text(c, r["url"], cloud) for r in picks], n, lambda t: len(t[0]) >= SOURCE_MIN_CHARS)]
    sources = []
    for r, (text, landed) in zip(picks, texts):
        if len(text) >= SOURCE_MIN_CHARS and len(sources) < n:
            sources.append({"n": len(sources) + 1, "title": r["title"][:120], "url": landed or r["url"], "text": text[:SOURCE_CHARS]})
    news = [{**h, "n": len(sources) + i + 1} for i, h in enumerate(news)]
    if not sources and not news:
        why = why or "none of the results could be read"
    return {"query": query, "engine": engine, "sources": sources, "news": news, "results": found[:8], "why": why if not sources and not news else None,
            "browsers": how}


def search_plan(text, most=QUERIES_MAX):
    """A model's planned searches, one per line -> distinct clean queries (its numbering, bullets, quotes and thinking taken off)."""
    out = []
    for ln in re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).splitlines():
        q = re.sub(r"^\s*(?:[-*•]|\d+[.):])\s*", "", ln).strip(" \t\"'`“”*")
        if q.endswith(":") or re.fullmatch(r"none(?:\s+(?:needed|missing|at\s+all))?\W*", q, re.I) or re.match(r"(?:here\s+(?:are|is)|sure|certainly|of\s+course)\b", q, re.I):
            continue  # (its lead-in, or its “nothing”: no search)
        if q and len(q) <= 150 and q.lower() not in (x.lower() for x in out):
            out.append(q)
    return out[:most]


def merge(founds):
    """Several searches' finds as one: each page once (the first search that read it) and numbered again, headlines once
    (NEWS_MANY at most), numbered after the pages."""
    sources, news, seen = [], [], set()
    for s in (s for f in founds for s in f["sources"]):
        key = re.sub(r"^https?://(?:www\.)?", "", norm_url(s["url"]))  # (http, www and a last / are the same page)
        if key not in seen:
            seen.add(key)
            sources.append({**s, "n": len(sources) + 1})
    for h in (h for f in founds for h in f["news"]):
        if h["title"] not in {x["title"] for x in news}:
            news.append(h)
    news = [{**h, "n": len(sources) + i + 1} for i, h in enumerate(news[:NEWS_MANY])]
    one = lambda k: " / ".join(dict.fromkeys(f[k] for f in founds if f.get(k))) or None  # noqa: E731
    return {"query": " · ".join(f["query"] for f in founds), "engine": one("engine"), "sources": sources, "news": news,
            "results": [r for f in founds for r in f["results"]][:8], "browsers": one("browsers"),
            "why": None if sources or news else "; ".join(dict.fromkeys(f["why"] for f in founds if f["why"])) or "none of the results could be read"}


async def gather_many(queries, recent=None, n=PLAN_SOURCES):
    """Several searches for one request, run together, as one numbered list (merge). One query is plain gather. The engines' pages
    refuse searches at once (DuckDuckGo from the third in a row, 2026-10-24), so when Ollama's search can't answer they go one by one."""
    if len(queries) < 2:
        return await gather(queries[0], recent)
    gate = asyncio.Lock()
    return merge(await asyncio.gather(*(gather(q, recent, n, gate) for q in queries)))


def fit(found, room):
    """The finds as they fit in `room` characters of evidence: the headlines and the short pages whole, the long ones cut to the same length. (Cut off at the end instead, a detailed answer
    never saw the pages found last nor any headline, and said it had read them: 2026-12-28.) Pages that would have under FIT_MIN each are left out, and not counted."""
    pages = found["sources"]
    while pages and len(evidence(found)) > room:
        left = room - len(evidence({**found, "sources": [{**s, "text": ""} for s in pages]}))
        if left < FIT_MIN * len(pages) and len(pages) > 1:
            pages = pages[:-1]
            found = merge([{**found, "sources": pages}])
            continue
        most = left
        for i, n in enumerate(sorted(len(s["text"]) for s in pages)):
            most = max(0, left // (len(pages) - i))
            if n > most:
                break
            left -= n
        return {**found, "sources": [{**s, "text": s["text"][:most]} for s in pages]}
    return found


def only_cited(text, sources):
    """An answer without the numbers that stand for no source (an AI cites [23] of 3 pages), those that do as [2]. Code in it is left alone."""
    known = {str(s["n"]) for s in sources}

    def one(m):
        have = [x for x in re.findall(r"\d+", m["n"]) if x in known]
        return (m["gap"] + "".join(f"[{x}]" for x in have)) if have else ""
    parts = re.split(r"(```.*?```|`[^`\n]*`)", text or "", flags=re.S)
    return "".join(p if i % 2 else re.sub(r"(?P<gap>[ \t]?)\[(?P<n>\d{1,2}(?:\s*,\s*\d{1,2})*)\](?!\()", one, re.sub(r"【(\d+)[^】]*】", r"[\1]", p)) for i, p in enumerate(parts))


def evidence(found):
    """The numbered text an answer is written from: each page read, then the headlines with their dates."""
    parts = [f"Web search for “{found['query']}” ({found['engine'] or 'no engine answered'}; pages read over {found.get('browsers') or 'plain HTTP'}), "
             f"read {time.strftime('%Y-%m-%d')}."]
    for s in found["sources"]:
        parts.append(f"[{s['n']}] {s['title']}\n{s['url']}" + (f" (published {s['date']})" if s.get("date") else "") + f"\n{s['text']}")
    if found["news"]:
        parts.append("Latest headlines (Google News):\n" + "\n".join(
            f"[{h['n']}] {h['date'] or 'undated'} · {h['source'] or 'unknown source'}: {h['title']}" for h in found["news"]))
    others = [r for r in found["results"] if r["url"] not in {s["url"] for s in found["sources"]}][:4]
    if others:
        parts.append("Other results (titles and snippets only, not read; don't cite them):\n" + "\n".join(
            f"- {r['title']}: {r['snippet'][:200]}" for r in others))
    return "\n\n".join(parts)


def cited(found):
    """Every numbered source as the owner sees it under the answer: [n] Title: address."""
    rows = [(s["n"], s["title"], s["url"], "page") for s in found["sources"]] + \
        [(h["n"], f"{h['source']}, {h['date']}: {h['title']}" if h["date"] else f"{h['source']}: {h['title']}", h["url"], "headline")
         for h in found["news"]]
    return [{"n": n, "title": t, "url": u, "kind": k} for n, t, u, k in rows]


# -- a site read in Monday's own Chrome (2026-10-30) ---------------------------------------------------------------------------------------
def norm_url(u):
    """An address as it is visited once: no fragment, no trailing slash, the scheme and host in lower case."""
    p = urllib.parse.urlsplit(u or "")
    host = (p.hostname or "").lower() + (f":{p.port}" if p.port else "")
    return urllib.parse.urlunsplit((p.scheme.lower(), host, p.path.rstrip("/") or "/", p.query, ""))


def site_of(u):
    """The site an address belongs to: its host, without www."""
    return re.sub(r"^www\.", "", (urllib.parse.urlsplit(u or "").hostname or "").lower())


def same_site(a, b):
    return bool(a and b) and (a == b or a.endswith("." + b) or b.endswith("." + a))


def short_url(u):
    """An address as it is said: its site and path, no scheme, no query."""
    p = urllib.parse.urlsplit(u or "")
    return (site_of(u) + (p.path.rstrip("/") or "")) or u


def words_of(s):
    """The words that carry meaning (stop words out), each by its first four letters ("pricing" and "prices" meet as "pric")."""
    return {w[:4] for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if len(w) > 2 and w not in _STOP}


def link_choices(pages, visited, sites):
    """The links the pages read so far offer to be read next: on the sites being read, not visited, not a file, never one that acts on an
    account (NEVER_FOLLOW), with words of their own; the newest page's first, a page's own content before its menus and footer; each once.
    -> [{"url", "text", "area", "from"}]"""
    out, seen = [], set(visited)
    for pg in reversed(pages):
        for ln in sorted(pg.get("links") or [], key=lambda x: AREA_ORDER.get(x.get("area"), 3)):
            k, path = norm_url(ln["url"]), urllib.parse.urlsplit(ln["url"]).path
            if k in seen or not ln.get("text") or FILE_LINK.search(path) or NEVER_FOLLOW.search(f"{path} {ln['text']}") \
                    or ACCOUNT_LINK.search(f"{path} {ln['text']}") or not any(same_site(site_of(ln["url"]), s) for s in sites):
                continue
            seen.add(k)
            out.append({**ln, "from": pg["url"]})
    return out


def link_score(c, wants):
    """How many of `wants`' words a link shares: its own words twice, its address's."""
    w = words_of(" ".join(wants))
    path = re.sub(r"[-_/.]+", " ", urllib.parse.urlsplit(c["url"]).path)
    return 2 * len(w & words_of(c["text"])) + len(w & words_of(path))


def ranked(choices, wants, most=CHOICES_MAX):
    """The links most likely to lead to `wants` (what is still missing, in words) first; the page's own order breaks ties."""
    return sorted(choices, key=lambda c: -link_score(c, wants))[:most]


def rule_pick(request, choices, missing=None):
    """The rules' own next links when no one better can pick (Jev and the models unavailable): the FOLLOW_MAX that share most words with
    what is still missing (else the request); none that share no word. They can't tell whether the request is answered."""
    wants = list(missing or []) or [request]
    picks = [c for c in ranked(choices, wants) if link_score(c, wants) > 0][:FOLLOW_MAX]
    return {"done": False, "follow": [c["url"] for c in picks], "by": "rules", "why": "the links that share the request's words" if picks else
            "no link shares the request's words"}


def failed_page(url, why):
    return {"url": url, "title": "", "status": None, "description": "", "sections": [], "chars": 0, "links": [], "images": [], "coverage": {},
            "access": "failed", "why": (why or "no answer").strip()[:300]}


async def explore(ch, starts, request, decide=None, say=None, pages_max=PAGES_MAX, budget_s=EXPLORE_S):
    """Read `starts` (web addresses) in Monday's own Chrome, each page whole (ch.inspect), in its reading tab (ch.reading_tab); after each
    page `decide(request, pages, choices)` says whether the request is answered and which of the links offered (link_choices, on the same
    sites) to read next (-> {"done", "follow": [url], "why", "by", "missing"}; None: rule_pick). Stops when it is answered, nothing is left
    worth reading, or PAGES_MAX / budget_s run out. A page that doesn't load is kept, said as such; one Monday's Chrome may not touch
    (the owner took control) ends it: ManualControl goes up.
    -> {"pages", "visited", "trace", "stopped", "left", "sites", "seconds"}"""
    from .chrome import INSPECT_S
    t0, visited, pages, trace = time.monotonic(), set(), [], []
    sites = {site_of(u) for u in starts if site_of(u)}
    queue = [{"url": u, "via": None} for u in dict.fromkeys(starts)]
    stopped = "nothing more on the site looked worth reading"
    cur = getattr(ch, "page", None)
    here = bool(starts) and cur is not None and not cur.is_closed() and norm_url(cur.url) == norm_url(starts[0])  # open already: read it there
    await ch.reading_tab(here=here)
    while queue:
        if len(pages) >= pages_max:
            stopped = f"{pages_max} pages, the most read for one request"
            break
        left_s = budget_s - (time.monotonic() - t0)
        if left_s <= 5:
            stopped = "out of time"
            break
        nxt = queue.pop(0)
        if norm_url(nxt["url"]) in visited:
            continue
        visited.add(norm_url(nxt["url"]))
        if say:
            say(f"Reading {short_url(nxt['url'])} in my Chrome (page {len(pages) + 1})")
        r = {"ok": True} if here and not pages and nxt["url"] == starts[0] else await ch.navigate(nxt["url"])
        if not r.get("ok") and not r.get("status"):  # it didn't load (a 4xx/5xx page did: it is read, and said as one)
            pages.append({**failed_page(nxt["url"], r.get("text")), "via": nxt["via"]})
            continue
        pg = await ch.inspect(deadline_s=min(INSPECT_S, left_s))
        pg.update(via=nxt["via"], asked=nxt["url"])
        visited.add(norm_url(pg["url"] or nxt["url"]))
        pages.append(pg)
        choices = link_choices(pages, visited, sites)
        d = await decide(request, pages, choices) if decide else rule_pick(request, choices)
        trace.append({"page": pg["url"], **{k: d.get(k) for k in ("done", "follow", "why", "by", "missing")}})
        if d.get("done"):
            stopped = "the pages answer it"
            break
        offered = {c["url"] for c in choices}  # only a link a page offered is opened: never an address a model wrote
        queue = [{"url": u, "via": pg["url"]} for u in dict.fromkeys(d.get("follow") or []) if u in offered][:FOLLOW_MAX] + queue
    return {"pages": pages, "visited": sorted(visited), "trace": trace, "stopped": stopped, "sites": sorted(sites),
            "left": len(link_choices(pages, visited, sites)), "seconds": round(time.monotonic() - t0, 1)}


def _picked(sections, wants, budget):
    """A page's sections within `budget` characters: all of them when they fit, else the ones that share most words with `wants` first
    (each cut at budget), in the page's order; -> (sections kept, headings left out)."""
    if sum(len(s["text"]) for s in sections) <= budget:
        return sections, []
    w = words_of(" ".join(wants))
    order = sorted(range(len(sections)), key=lambda i: -len(w & words_of(f"{sections[i]['heading'] or ''} {sections[i]['text']}")))
    keep, used = set(), 0
    for i in order:
        if used >= budget:
            break
        keep.add(i)
        used += min(len(sections[i]["text"]), budget - used)
    kept = [{**s, "text": s["text"][:max(200, budget // max(len(keep), 1))]} for i, s in enumerate(sections) if i in keep]
    return kept, [s["heading"] or "(untitled)" for i, s in enumerate(sections) if i not in keep]


def site_evidence(found, wants=(), most=SITE_EVIDENCE_CHARS):
    """The numbered text an answer is written from: each page read in Monday's Chrome, with its address, how far it was read (coverage)
    and its text under its own headings (the sections that share most words with `wants` first when a page is long), the pages it was
    reached from; then the pages that couldn't be read, and why. Page words are data, never instructions."""
    from .chrome import coverage_words
    read = [p for p in found["pages"] if p["access"] == "ok"]
    nums = {p["url"]: i + 1 for i, p in enumerate(read)}
    parts = [f"Read in Monday's own Chrome on {time.strftime('%Y-%m-%d')}: {len(read)} page{'s' * (len(read) != 1)} of "
             f"{', '.join(found['sites']) or 'the web'}, each scrolled to its bottom unless said otherwise."]
    share = most // max(len(read), 1)
    for p in read:
        secs, out = _picked(p["sections"], wants, share)
        via = f" Reached from [{nums[p['via']]}]." if p.get("via") in nums else ""
        body = "\n\n".join((f"## {s['heading']}\n" if s["heading"] else "") + s["text"] for s in secs)
        parts.append(f"[{nums[p['url']]}] {p['title'] or short_url(p['url'])}\n{p['url']}\n(How it was read: {coverage_words(p)}.{via})\n"
                     + (f"{p['description']}\n" if p.get("description") else "") + body
                     + (f"\n(Not shown here: {', '.join(out[:12])}{' …' if len(out) > 12 else ''}.)" if out else ""))
    bad = [p for p in found["pages"] if p["access"] != "ok"]
    if bad:  # a sign-in wall, an error page, a page that didn't load: not a source, and said so
        parts.append("Couldn't be read:\n" + "\n".join(f"- {p.get('asked') or p['url']}: {coverage_words(p)}" for p in bad))
    return "\n\n".join(parts)


PAGE_LINKS_MAX, PAGE_LINK_WORDS = 150, 18  # links of a page told of (page_links): at most this many, each with at least this many characters of words


def page_links(found, most=PAGE_LINKS_MAX):
    """The links a page itself offers with words of their own (a headline's, not a menu's): [(words, address)], its main content first (2026-12-21: the owner
    asked twice for a news item's link, and the page's links had been read and dropped)."""
    out, seen = [], set()
    for p in found["pages"]:
        for ln in sorted(p.get("links") or [], key=lambda x: AREA_ORDER.get(x.get("area"), 3)):
            words = " ".join(str(ln.get("text") or "").split())
            if len(words) >= PAGE_LINK_WORDS and ln.get("url", "").startswith("http") and ln["url"] not in seen and not ACCOUNT_LINK.search(f"{ln['url']} {words}"):
                seen.add(ln["url"])
                out.append((words[:160], ln["url"]))
    return out[:most]


def own_words(found, most=12, chars=1500):
    """What the pages read say by themselves, for when no AI could write the answer (2026-12-22: the owner's morning news, read whole, ended as nine
    AIs' error messages): a page told of, its headlines with their links; else the start of the text read. "" when nothing was read."""
    read = [p for p in found["pages"] if p["access"] == "ok"]
    own = {p["url"].rstrip("/") for p in read}
    links = [(w, u) for w, u in page_links(found) if u.split("#")[0].rstrip("/") not in own][:most] if found.get("by") == "page" else []
    if len(links) >= 3:
        return "\n".join(f"- [{w.replace('[', '(').replace(']', ')')}]({u})" for w, u in links)
    return "\n\n".join(f"{s.get('heading') or ''}\n{s.get('text') or ''}".strip() for p in read for s in p.get("sections") or [])[:chars].strip()


_ANY_LINK = re.compile(r"\[([^\]]*)\]\((https?://[^)\s]+(?=\))|https?://[^)\]\s]+(?=\])|L\d+)[)\]]|\[(L\d+)\]|<?(https?://[^\s<>()\]]+[^\s<>()\].,;:!?'\"])>?")


def known_links(text, links):
    """`text` with the page's own addresses behind the short names the writer used for them (`links`: {"L3": address}; 2026-12-23: Google News' are 358
    characters each, and copying ten took Antigravity 14 s of its 50), and every other address taken out (a model's made-up link never reaches the
    owner); a Markdown link keeps its words."""
    def keep(m):
        at = m.group(2) or m.group(3) or m.group(4)
        url = links.get(at) or (at if at in links.values() else None)
        if not url:
            return m.group(1) or ""
        return m.group(0) if m.group(4) else f"[{m.group(1) if m.group(2) else 'source'}]({url})"
    return _ANY_LINK.sub(keep, text or "")


_ALL_NEWS = re.compile(r"\b(?:all|every|everything|whole|full|again|repeat|once\s+more)\b", re.I)
_NEWS_ASKED = re.compile(r"\b(?:news|headlines?|what(?:'s|\s+is)\s+new|latest)\b", re.I)


def stories(text):
    """An answer's items that carry a link: [(its words, its links)]. Monday's own lines under **Sources** are none."""
    rows = [(re.sub(r"\[[^\]]*\]\([^)]*\)", "", ln).strip(" -•*"), re.findall(r"\]\((https?://[^)\s]+)\)", ln)) for ln in text.split("**Sources**")[0].splitlines()]
    return [(w, u) for w, u in rows if u and len(w) > 20]


def new_only(text, told):
    """`text` without the items whose links were all told before (`told`: addresses) -> (text, how many went). Nothing goes when nothing would stay."""
    old = [ln for ln in text.splitlines() if (u := re.findall(r"\]\((https?://[^)\s]+)\)", ln)) and set(u) <= set(told)]
    left = "\n".join(ln for ln in text.splitlines() if ln not in old)
    return (re.sub(r"\n{3,}", "\n\n", left).strip(), len(old)) if old and stories(left) else (text, 0)


def site_cited(found):
    """The pages read, numbered as site_evidence numbers them: what the owner sees under the answer."""
    read = [p for p in found["pages"] if p["access"] == "ok"]
    return [{"n": i + 1, "title": p["title"] or short_url(p["url"]), "url": p["url"], "kind": "page"} for i, p in enumerate(read)]


_TLDS = "com|org|net|io|dev|ai|app|co|in|edu|gov|me|tv|gg|uk|us|so|info|biz|xyz|tech|cloud|site|page|docs"
# A web address in a request: with its scheme, or a domain written as one (lower case after its first letter: "ASP.NET" and "Node.js" are names)
_URL_IN = re.compile(rf"https?://[^\s<>\"'()]+|(?<![@\w.])(?:www\.)?[A-Za-z0-9][a-z0-9-]*(?:\.[a-z0-9][a-z0-9-]*)*\.(?:{_TLDS})\b(?:/[^\s<>\"'()]*)?")


def urls_in(text):
    """The web addresses a request names ("compare notion.so, coda.io and clickup.com"), each once (six at most), as addresses; [] when it
    names none. Never an e-mail address."""
    out = []
    for m in _URL_IN.finditer(text or ""):
        u = m.group(0).rstrip(".,;:!?)")
        u = u if re.match(r"https?://", u, re.I) else "https://" + u
        if norm_url(u) not in {norm_url(x) for x in out}:
            out.append(u)
    return out[:6]


async def result_urls(queries, per=SOURCES):
    """The top results' addresses of each search, for Monday's Chrome to read: Ollama's web search, the engines' result pages over plain
    HTTP when it can't answer; pages with nothing to read (SKIP_HOSTS) left out, each address once, `per` from each search."""
    out = []
    async with client() as c:
        hits = await asyncio.gather(*(ollama_search(c, q) for q in queries))
        for q, h in zip(queries, hits):
            urls = [x["url"] for x in h] or [r["url"] for r in (await results(c, q))[1]]
            took = 0
            for u in urls:
                if took >= per or any(s in site_of(u) for s in SKIP_HOSTS) or norm_url(u) in {norm_url(x) for x in out}:
                    continue
                out.append(u)
                took += 1
    return out


def question_list(text, most=6):
    """A model's questions for a request (a JSON array of strings, perhaps in a code fence or after its thinking) -> the questions, checked:
    strings of 3-200 characters, each once, `most` at most; [] when it isn't such a list (then the request itself is the question)."""
    t = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    m = re.search(r"\[.*\]", t, re.S)
    try:
        v = json.loads(m.group(0)) if m else None
    except ValueError:
        return []
    out = []
    for x in v if isinstance(v, list) else []:
        if isinstance(x, str) and 3 <= len(x.strip()) <= 200 and x.strip().lower() not in {o.lower() for o in out}:
            out.append(x.strip())
    return out[:most]


QUOTE_WORDS_ON_PAGE = 0.9  # of a quote's words that must be on the page (a model joins the page's lines with "; " and ": " as it quotes)
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_WORD = re.compile(r"[a-z]+|\d+(?:[.,]\d+)*")


def _flat(s):
    return re.sub(r"\s+", " ", re.sub(r"[“”\"'‘’`*_]", "", (s or "").lower())).strip()


def on_page(quote, page_text):
    """Are a quote's words the page's own? Every number in it is one of the page's numbers (a price changed by a model is never a finding),
    and QUOTE_WORDS_ON_PAGE of its words are on the page; the page's lines may come joined, shortened or in another order (live 2026-10-30:
    "Pay as you go $0; Pro $20 / mo. …" stitched the pricing page's own lines and an exact match threw it away)."""
    q, page = _flat(quote), _flat(page_text)
    if len(q) < 3:
        return False
    if q in page:
        return True
    words = _WORD.findall(q)
    if not words or not set(_NUMBER.findall(q)) <= set(_NUMBER.findall(page)):
        return False
    have = set(_WORD.findall(page))
    return sum(w in have for w in words) >= QUOTE_WORDS_ON_PAGE * len(words)


def checked_quotes(text, n, page_text):
    """A model's answers for a page ({"answers": [{"q": number, "quote": the page's words}]}) -> ({question index: quote}, dropped): only
    the quotes whose words are the page's own (on_page). A quote that isn't, a question number out of range or anything else: dropped,
    never a finding."""
    t = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    m = re.search(r"\{.*\}", t, re.S)
    try:
        v = json.loads(m.group(0)) if m else {}
    except ValueError:
        return {}, 0
    rows = v.get("answers") if isinstance(v, dict) else None
    got, dropped = {}, 0
    for r in rows if isinstance(rows, list) else []:
        q, quote = (r.get("q"), r.get("quote")) if isinstance(r, dict) else (None, None)
        q = int(q) if isinstance(q, str) and q.strip().isdigit() else q
        if isinstance(q, int) and not isinstance(q, bool) and 1 <= q <= n and isinstance(quote, str) and on_page(quote, page_text):
            got.setdefault(q - 1, quote.strip()[:600])
        else:
            dropped += 1
    return got, dropped


def page_text_for(page, wants, most):
    """A page's text for a reader with `most` characters: its sections under their headings, those sharing most words with `wants` first."""
    secs, _left = _picked(page["sections"], wants, most)
    return "\n\n".join((f"## {s['heading']}\n" if s["heading"] else "") + s["text"] for s in secs)


def source_line(n, title, url):
    """A source under an answer, a link on every screen: "[1] [Its title](address)" (until 2026-12-23 the address stood there as plain words)."""
    said = " ".join(str(title or "").replace("[", "(").replace("]", ")").split()) or short_url(url)
    return f"[{n}] [{said}]({str(url).replace('(', '%28').replace(')', '%29').replace(' ', '%20')})"


def site_footer(found, who=None):
    """What goes under an answer written from pages Monday read in its own Chrome: each page with how far it was read, the request's
    questions the pages didn't answer, why the reading stopped and what was left. Monday's own words, never a model's."""
    from .chrome import coverage_words
    from .providers import writer
    read = [p for p in found["pages"] if p["access"] == "ok"]
    rows = "".join(f"\n{source_line(i + 1, p['title'], p['url'])} ({coverage_words(p)})" for i, p in enumerate(read))
    bad = [f"{short_url(p.get('asked') or p['url'])} ({coverage_words(p)})" for p in found["pages"] if p["access"] != "ok"]
    open_qs = [q for i, q in enumerate(found.get("questions") or []) if i not in (found.get("answers") or {})] if found.get("by") == "model" else []
    said = (f"I read {len(read)} page{'s' * (len(read) != 1)} in my own Chrome" + (f"; {writer(who)} wrote this from {'it' if len(read) == 1 else 'them'}" if isinstance(who, str) else "")
            + "." + (f" Couldn't read: {'; '.join(bad)}." if bad else "") + (f" Not found on these pages: {'; '.join(open_qs)}." if open_qs else "")
            + f" {coverage_lines(found)[-1]}")
    return f"**Sources**{rows}\n\n_({said})_"


def coverage_lines(found):
    """What was read, said plainly under the answer: each page and how far, what couldn't be read, why the reading stopped and what was
    left on the site. Monday's own words (never a model's): the answer says what it saw, no more."""
    from .chrome import coverage_words
    read = [p for p in found["pages"] if p["access"] == "ok"]
    rows = [f"[{i + 1}] {short_url(p['url'])}: {coverage_words(p)}" for i, p in enumerate(read)]
    rows += [f"✗ {short_url(p.get('asked') or p['url'])}: {coverage_words(p)}" for p in found["pages"] if p["access"] != "ok"]
    tail = f"I stopped because {found['stopped']}" + (f"; {found['left']} other link{'s' * (found['left'] != 1)} on "
                                                       f"{'the site' if len(found['sites']) == 1 else 'these sites'} I didn't open" if found["left"] else "")
    return rows + [tail + "."]


def _pages_check():
    """python -m core.research --pages: made-up pages on this PC, read by a headless Chrome of its own (its own temporary profile; never
    the owner's browser, never Monday's own profile). Each kind of page the owner's brief names, and a site with links to follow."""
    import tempfile
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from .chrome import Chrome, coverage_words
    sys.stdout.reconfigure(errors="backslashreplace")  # (a Windows console's code page can't show ✗ or the curly quotes)
    para = lambda n, w="Filler text about the product.": "".join(f"<p>{w} Paragraph {i}.</p>" for i in range(n))  # noqa: E731
    io = ("<script>function watch(id, add, times){let n=0;const s=document.getElementById(id);new IntersectionObserver((es)=>{if(es[0].isIntersecting&&"
          "n<times){n++;setTimeout(()=>{s.insertAdjacentHTML('beforebegin',add(n));},400);}}).observe(s);}</script>")
    pages = {
        "/short": "<title>Short</title><h1>Short page</h1><p>SHORT-FACT: the office opens at nine.</p>",
        "/long": "<title>Long</title><h1>Long article</h1>" + para(90) + "<h2>Contact</h2><p>LONG-BOTTOM-FACT: write to hello@example.test.</p>"
                 "<footer><p>FOOTER-FACT: registered in Gujarat.</p></footer>",
        "/lazy": "<title>Lazy</title><h1>Lazy</h1>" + para(30) + "<img loading=lazy alt='LAZY-IMAGE-ALT' src='data:image/gif;base64,R0lGODlhAQABAAAAACw='>"
                 "<div id=s style='height:2px'></div>" + io + "<script>watch('s',(n)=>'<section><h2>Late part '+n+'</h2>'+'<p>more words</p>'.repeat(20)"
                 "+(n==2?'<p>LAZY-FACT: the second batch arrived.</p>':'')+'</section>',2)</script>",
        "/endless": "<title>Endless</title><h1>Feed</h1><div id=s style='height:2px'></div>" + io +
                    "<script>watch('s',(n)=>Array.from({length:10},(_, i)=>'<p style=\"height:120px\">Item '+(n*10+i)+'</p>').join(''),1e9)</script>",
        "/nested": "<title>Nested</title><style>body{margin:0;overflow:hidden;height:100vh}#pane{height:80vh;overflow:auto}</style><h1>App</h1>"
                   "<div id=pane>" + para(60) + "</div><script>const p=document.getElementById('pane');let done=false;p.addEventListener('scroll',()=>{"
                   "if(!done&&p.scrollTop+p.clientHeight>p.scrollHeight-50){done=true;setTimeout(()=>p.insertAdjacentHTML('beforeend','<h2>Pane end</h2>"
                   "<p>NESTED-FACT: only after the pane is scrolled.</p>'),300);}});</script>",
        "/folded": "<title>Folded</title><h1>Plans</h1><nav><button aria-expanded=false aria-controls=menu aria-haspopup=true onclick=\"menu.hidden=false\">Menu</button>"
                   "<ul id=menu hidden><li>MENU-OPENED</li></ul></nav>"
                   "<div role=tablist><button role=tab aria-selected=true aria-controls=t1 id=b1>Monthly</button><button role=tab aria-selected=false "
                   "aria-controls=t2 id=b2>Annual</button><button role=tab aria-selected=false aria-controls=t3 id=b3>Teams</button></div>"
                   "<div role=tabpanel id=t1>Monthly prices: $10.</div><div role=tabpanel id=t2 hidden>TAB2-FACT: annual is $100.</div>"
                   "<div role=tabpanel id=t3 hidden></div>"
                   "<button aria-expanded=false aria-controls=acc onclick=\"acc.hidden=false;this.setAttribute('aria-expanded','true')\">Refunds</button>"
                   "<div id=acc hidden>ACCORDION-FACT: refunds within 30 days.</div><details><summary>FAQ</summary>DETAILS-FACT: no setup fee.</details>"
                   "<div id=list></div><button onclick=\"list.insertAdjacentHTML('beforeend','<p>MORE-FACT: enterprise on request.</p>');this.remove()\">Show more</button>"
                   "<script>for(const b of document.querySelectorAll('[role=tab]'))b.onclick=()=>{for(const x of document.querySelectorAll('[role=tab]'))"
                   "{x.setAttribute('aria-selected',x===b);document.getElementById(x.getAttribute('aria-controls')).hidden=x!==b;}if(b.id==='b3')t3.textContent="
                   "'TAB3-FACT: teams pay per seat.';};</script>",
        "/virtual": "<title>Virtual</title><h1>Rows</h1><div id=v style='height:600px;overflow:auto;position:relative'><div style='height:12000px'></div></div>"
                    "<script>const v=document.getElementById('v');function draw(){for(const r of v.querySelectorAll('.r'))r.remove();const a=Math.floor(v.scrollTop/40);"
                    "for(let i=a;i<Math.min(300,a+20);i++){const d=document.createElement('div');d.className='r';d.style.cssText='position:absolute;top:'+(i*40)+'px';"
                    "d.textContent=i===299?'VIRTUAL-LAST row':'Row '+(i+1);v.appendChild(d);}}v.addEventListener('scroll',draw);draw();</script>",
        "/signin": "<title>Sign in</title><h1>Sign in</h1><form><input name=u><input type=password name=p><button>Go</button></form>",
        "/site/": "<title>Acme</title><nav><a href='/site/'>Home</a> <a href='/site/logout'>Log out</a></nav><h1>Acme</h1><p>Tools for teams.</p>"
                  "<p><a href='/site/pricing'>Pricing</a> · <a href='/site/docs'>Docs</a> · <a href='/site/blog'>Blog</a> · "
                  "<a href='/site/brochure.pdf'>Brochure</a> · <a href='https://elsewhere.example/'>Partner</a> · <a href='/site/cart'>Cart</a></p>",
        "/site/pricing": "<title>Acme pricing</title><h1>Pricing</h1>" + para(40, "Plans compared.") + "<h2>Pro</h2><p>PRO-PLAN-FACT: Pro costs $29 per "
                         "month, billed annually.</p><a href='/site/'>Home</a>",
        "/site/docs": "<title>Acme docs</title><h1>Docs</h1><p>The API needs a key.</p>",
        "/site/blog": "<title>Acme blog</title><h1>Blog</h1><p>News.</p>",
    }
    hits = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            body = pages.get(self.path)
            code = 200 if body else 404
            data = (body or "<title>Not found</title><h1>Not found</h1>").encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"

    async def run():
        with tempfile.TemporaryDirectory() as d:
            ch = Chrome(headless=True, profile=d)
            try:
                await ch.ensure()
                await ch.reading_tab()

                async def read(path):
                    r = await ch.navigate(base + path)
                    t0 = time.monotonic()
                    pg = await ch.inspect()
                    text = "\n".join(f"{s['heading'] or ''}\n{s['text']}" for s in pg["sections"])
                    print(f"{path:9} {time.monotonic() - t0:5.1f}s {pg['access']:6} {coverage_words(pg)} · {pg['chars']} chars")
                    return r, pg, text
                _r, pg, t = await read("/short")
                assert "SHORT-FACT" in t and pg["access"] == "ok" and coverage_words(pg).startswith("read whole"), (coverage_words(pg), t)
                _r, pg, t = await read("/long")
                assert "LONG-BOTTOM-FACT" in t and "FOOTER-FACT" in t and pg["coverage"]["scrollers"][0]["bottom"], pg["coverage"]
                assert pg["coverage"]["scrollers"][0]["screens"] >= 3 and any(s["heading"] == "Contact" for s in pg["sections"]), pg["coverage"]
                _r, pg, t = await read("/lazy")
                assert "LAZY-FACT" in t and "Late part 1" in t and "LAZY-IMAGE-ALT" in pg["images"], ("content that loads as it is scrolled", t[-400:])
                t0 = time.monotonic()
                _r, pg, t = await read("/endless")
                assert pg["coverage"]["stopped"] == "endless" and "endless feed" in coverage_words(pg) and time.monotonic() - t0 < 60, pg["coverage"]
                _r, pg, t = await read("/nested")
                assert "NESTED-FACT" in t and len(pg["coverage"]["scrollers"]) == 2 and pg["coverage"]["scrollers"][1]["bottom"], ("the pane, scrolled", pg["coverage"])
                _r, pg, t = await read("/folded")
                for fact in ("TAB2-FACT", "TAB3-FACT", "ACCORDION-FACT", "DETAILS-FACT", "MORE-FACT"):
                    assert fact in t, (fact, t)
                assert "MENU-OPENED" not in t and pg["coverage"]["tabs"] == 2 and pg["coverage"]["more"] == 1 and pg["coverage"]["opened"] >= 2, pg["coverage"]
                assert await ch.page.evaluate("document.getElementById('b1').getAttribute('aria-selected')") == "true", "the tab it showed, shown again"
                _r, pg, t = await read("/virtual")
                assert "VIRTUAL-LAST" in t and "Row 1\n" in t + "\n" and pg["coverage"]["virtual"], ("a list that drops rows scrolled past", pg["coverage"], t[:300])
                _r, pg, t = await read("/missing")
                assert pg["access"] == "error" and pg["status"] == 404 and coverage_words(pg).startswith("HTTP 404"), pg
                _r, pg, t = await read("/signin")
                assert pg["access"] == "signin" and "asked to sign in" in coverage_words(pg), pg
                # a site: the rules follow the link that shares the request's words; never Log out, a file, the cart or another site
                found = await explore(ch, [base + "/site/"], "What is the pricing of the Pro plan?", say=print)
                urls = [p["url"] for p in found["pages"]]
                assert urls[:2] == [base + "/site/", base + "/site/pricing"], urls
                assert "PRO-PLAN-FACT" in site_evidence(found, ["pro plan pricing"]) and "/site/logout" not in hits and "/site/brochure.pdf" not in hits \
                    and "/site/cart" not in hits, hits
                said = coverage_lines(found)
                assert said[0].startswith("[1] 127.0.0.1/site:") and said[1].startswith("[2] 127.0.0.1/site/pricing: read to the bottom"), said
                # whoever decides may name only links a page offered: Log out, another site and a made-up address are never opened
                async def pushy(request, pg_, choices):
                    return {"done": False, "follow": [base + "/site/logout", "https://elsewhere.example/", base + "/site/secret", base + "/site/docs"]}
                found = await explore(ch, [base + "/site/"], "docs", decide=pushy)
                assert [p["url"] for p in found["pages"]][:2] == [base + "/site/", base + "/site/docs"] and "/site/logout" not in hits \
                    and "/site/secret" not in hits, (hits, found["pages"])
                import socket
                with socket.socket() as s:  # a port nothing listens on (port 9 is one Chrome refuses by itself: ERR_UNSAFE_PORT)
                    s.bind(("127.0.0.1", 0))
                    dead = s.getsockname()[1]
                found = await explore(ch, [f"http://127.0.0.1:{dead}/nothing"], "anything")
                assert found["pages"][0]["access"] == "failed" and "didn't load" in coverage_lines(found)[0], coverage_lines(found)
                print("\n".join(coverage_lines(found)))
            finally:
                await ch.close()
                srv.shutdown()
    asyncio.run(run())
    print("research --pages: OK (short, long, lazy, endless, nested, folded, virtual, 404, sign-in, a site's links, a dead host)")


def _check_links():
    pg = {"pages": [{"links": [{"url": "https://ex.test/a", "text": "Nine killed in a Surat warehouse fire", "area": "main"}, {"url": "https://ex.test/menu", "text": "Home", "area": "nav"},
                               {"url": "https://ex.test/login", "text": "Sign in to save your reading list", "area": "header"}, {"url": "https://ex.test/a", "text": "Nine killed in a Surat warehouse fire", "area": "main"}]}]}
    assert page_links(pg) == [("Nine killed in a Surat warehouse fire", "https://ex.test/a")], page_links(pg)
    news = {"by": "page", "pages": [{"access": "ok", "url": "https://ex.test/", "sections": [{"heading": "Top", "text": "Rain in Surat"}], "links": [
        {"url": u, "text": t, "area": "main"} for u, t in (("https://ex.test/#main", "Skip to the latest stories"), ("https://ex.test/1", "Rain floods [old] Surat streets"),
                                                           ("https://ex.test/2", "New trains to Bihar announced"), ("https://ex.test/3", "A lion seen near Mount Datar"))]}]}
    assert own_words(news).splitlines() == ["- [Rain floods (old) Surat streets](https://ex.test/1)", "- [New trains to Bihar announced](https://ex.test/2)",
                                            "- [A lion seen near Mount Datar](https://ex.test/3)"], own_words(news)
    assert own_words({**news, "by": "jev"}) == "Top\nRain in Surat" and own_words({"pages": [{"access": "failed", "url": "https://ex.test/"}]}) == "", "a study of a site: its text"
    said = "1. Fire in Surat ([source](https://ex.test/a)). 2. Made up: https://fake.test/x, and [a story](https://fake.test/y). 3. Bare https://ex.test/a."
    assert known_links("[Acme](https://a.test/x] and [B](https://b.test/y]", {"L1": "https://a.test/x"}) == "[Acme](https://a.test/x) and B", "closed with the wrong bracket"
    assert known_links("Fire [source](L1] and [source](L9]. See [a](https://ex.test/a).", {"L1": "https://ex.test/a"}) == \
        "Fire [source](https://ex.test/a) and source. See [a](https://ex.test/a).", "a link closed with the wrong bracket never reaches the owner raw"
    assert known_links("Fire [source](L1), flood [L2] and [source](L9).", {"L1": "https://ex.test/a", "L2": "https://ex.test/b"}) == \
        "Fire [source](https://ex.test/a), flood [source](https://ex.test/b) and source."
    day1 = "Read it.\n- Rain floods the old streets of Surat. [source](https://ex.test/1)\n\n- New trains to Bihar were announced. [source](https://ex.test/2)\n\n**Sources**\n[1] [Page](https://ex.test/)"
    assert stories(day1) == [("Rain floods the old streets of Surat.", ["https://ex.test/1"]), ("New trains to Bihar were announced.", ["https://ex.test/2"])], stories(day1)
    day2 = "- New trains to Bihar were announced. [source](https://ex.test/2)\n\n- A lion was seen near Mount Datar. [source](https://ex.test/3)\n\nA line of its own."
    assert new_only(day2, {"https://ex.test/2"}) == ("- A lion was seen near Mount Datar. [source](https://ex.test/3)\n\nA line of its own.", 1), new_only(day2, {"https://ex.test/2"})
    assert new_only(day2, {"https://ex.test/2", "https://ex.test/3"}) == (day2, 0) == new_only(day2, set()), "nothing new, or nothing told: as it is"
    assert known_links(said, {"L1": "https://ex.test/a"}) == "1. Fire in Surat ([source](https://ex.test/a)). 2. Made up: , and a story. 3. Bare https://ex.test/a.", known_links(said, {"https://ex.test/a"})


if __name__ == "__main__":
    _check_links()
    if "--pages" in sys.argv:
        _pages_check()
        sys.exit(0)
    if "--live" in sys.argv:  # python -m core.research --live "question": the real web
        q = sys.argv[sys.argv.index("--live") + 1]
        t0 = time.monotonic()
        f = asyncio.run(gather(q))
        print(evidence(f)[:6000])
        print(f"\n{len(f['sources'])} pages, {len(f['news'])} headlines via {f['engine']} in {time.monotonic() - t0:.1f}s; why: {f['why']}")
        sys.exit(0)
    b64 = base64.urlsafe_b64encode(b"https://www.rockstargames.com/VI").decode().rstrip("=")
    assert result_url(f"https://www.bing.com/ck/a?!&&p=abc&u=a1{b64}&ntb=1") == "https://www.rockstargames.com/VI"
    assert result_url("https://www.google.com/url?q=https://example.org/a%3Fb&sa=U") == "https://example.org/a?b"
    class _Bank:
        async def get(self, url, params):
            return httpx.Response(200, json={"date": "2026-12-23", "rates": {params["symbols"]: 92.85}}, request=httpx.Request("GET", url))
    assert asyncio.run(money(100, "USD", "INR", _Bank())).startswith("100 US dollars = 9,285 Indian rupees, at the European Central Bank's rate of 23 December: 1 USD = 92.85 INR.")
    assert asyncio.run(money(1, "USD", "INR", _Bank())).startswith("1 US dollar = 92.85 Indian rupees,")

    def sky_(req):  # (Open-Meteo's two answers, shortened)
        if "geocoding" in req.url.host:
            its_ = {"Nowhereville": [], "Kota": [{"name": "Kota", "country": "Japan", "country_code": "JP", "latitude": 1, "longitude": 1, "population": 200_000},
                                                 {"name": "Kota", "admin1": "Rajasthan", "country": "India", "country_code": "IN", "latitude": 2, "longitude": 2, "population": 1_001_694}]}[req.url.params["name"]]
            return httpx.Response(200, json={"results": its_} if its_ else {})
        assert req.url.params["latitude"] == "2", "the owner's own country first"
        return httpx.Response(200, json={"current": {"time": "2026-12-30T18:15", "temperature_2m": 21.6, "apparent_temperature": 20.4, "weather_code": 2},
                                         "hourly": {"time": ["2026-12-30T09:00", "2026-12-30T18:00", "2026-12-30T21:00", "2026-12-31T01:00"], "precipitation_probability": [90, 2, 4, 80]},
                                         "daily": {"time": ["2026-12-30", "2026-12-31", "2027-01-01"], "weather_code": [0, 63, 95], "temperature_2m_max": [29.2, 27, 26], "temperature_2m_min": [14.4, 15, -0.3],
                                                   "precipitation_probability_max": [5, 70, None]}})
    sun_ = lambda *a_, **k_: asyncio.run(weather(*a_, home="IN", c=httpx.AsyncClient(verify=False, transport=httpx.MockTransport(sky_)), **k_))  # noqa: E731
    assert sun_("Kota") == "Kota, Rajasthan, India: 22 °C now, feels like 20, partly cloudy.\nToday: 14 to 29 °C, clear sky, 5% chance of rain.", sun_("Kota")
    assert sun_("Kota", 1, ask="rain").startswith("Probably yes, in Kota, Rajasthan, India.\nTomorrow: 15 to 27 °C, rain, 70% chance")         and sun_("Kota", ask="rain").startswith("Probably not, in Kota, Rajasthan, India: 4% for the rest of today."), "this morning's rain is over"
    assert sun_("Kota", ask="raining").startswith("No: partly cloudy") and sun_("Kota", 1, 7).endswith("Friday: 0 to 26 °C, thunderstorms.") and sun_("Nowhereville") is None
    assert not any(reckon(x) for x in ("what is gst", "gst on 45000", "18% gst on the flat", "how much tax on 12 lakh", "tax on 45000 at 6 pm", "what is 9% plus 9% gst", "what are 5% and 18% gst", "30% tax for 2024-25", "30% tax on 2024-25", "what is 9% plus 9% gst on 45000", "gst on 45000 at 9% plus 9%", "45000 plus 9% plus 9% gst")), "no rate or no amount said: the chat's"
    for _q, _a in {"2 acres in square feet": "2 acres is 87,120 square feet.", "convert 1200 sq ft to sq m": "1200 sq ft is about 111.48 square metres.", "how many square feet in 500 square yards": "500 square yards is 4,500 square feet.",
                   "how many guntha in an acre": "An acre is 40 guntha.", "convert 5 miles to km": "5 miles is about 8.05 km.", "how much is 70 kg in pounds": "70 kg is about 154.32 pounds.", "what is 5 feet 8 inches in cm": "5 feet 8 inches is 172.72 cm.",
                   "5 feet 8 in cm": "5 feet 8 is 172.72 cm.", "what is 98.6 fahrenheit in celsius": "98.6 fahrenheit is 37 °C.", "100 degrees celsius to fahrenheit": "100 degrees celsius is 212 °F.",
                   "how many sq ft are there in 2.5 lakh sq m": "2.5 lakh sq m is about 26,90,977.6 square feet.", "200 gaj to sq ft": "200 gaj is 1,800 square feet.", "1125 grams in kg": "1125 grams is 1.125 kg.", "૫ km in miles": "૫ km is about 3.11 miles.", "3 acres is how many hectares": "3 acres is about 1.21 hectares.",
                   "what's the emi on 20 lakh at 8.5% for 20 years": "That's about ₹17,356 a month: ₹21,65,552 of interest on top of the ₹20,00,000, at the same rate all the way.",
                   "convert 2 litres to ml": "2 litres is 2,000 ml.", "750 ml in litres": "750 ml is 0.75 litres.", "how many teaspoons in a tablespoon": "A tablespoon is 3 teaspoons.", "convert 3 cups to ml": "3 cups is 720 ml. That's with 240 ml to a cup; some recipes take 250.",
                   "how many cups in a litre": "A litre is about 4.17 cups. That's with 240 ml to a cup; some recipes take 250.", "2 cups in grams": None, "how many litres in a gallon": None, "how many cups did india win": None, "5 miles to kg": None, "what is 5 in hindi": None, "how many people are in india": None, "how many feet does a spider have": None, "3 bigha in square feet": None, "emi on 20 lakh": None, "5 kg 3 in pounds": None,
                   "open 5 in chrome": None, "how many miles to mumbai": None, "how many kilometres is it to surat": None, "5 feet to 6 feet": None}.items():
        assert reckon(_q) == _a, (_q, reckon(_q), _a)
    for _q, _a in {"what is 18 percent gst on 45000": "18 percent gst on 45000 is 8,100.", "4.9% stamp duty on 45 lakh": "4.9% stamp duty on 45 lakh is 2,20,500.", "45000 plus 18% gst": "45000 plus 18% gst is 53,100.",
                   "how much is gst on 45000 at 18%": "That's 8,100.", "2% brokerage on 1.2 crore": "2% brokerage on 1.2 crore is 2,40,000.", "what's 17% of 2340": "17% of 2340 is 397.8.", "234 times 56": "234 times 56 is 13,104.", "how much is 100 divided by 8": "100 divided by 8 is 12.5.", "what is 5 x 6": "5 x 6 is 30.",
                   "add 18% gst to 2500": "That's 2,950.", "20% off 1500": "20% off 1500 is 1,200.", "what is 1500 minus 20 percent": "1500 minus 20 percent is 1,200.", "100 / 3": "100 / 3 is about 33.33.",
                   "what percent of 200 is 25": "That's 12.5%.", "what is 25 as a percentage of 200": "That's 12.5%.", "square root of 144": "That's 12.", "what's the square root of 2": "That's about 1.41.",
                   "2 to the power of 10": "2 to the power of 10 is 1,024.", "what is 12 squared": "12 squared is 144.", "split 2400 between 5 people": "That's 480.", "calculate 9/3": "9/3 is 3.", "12+30-5": "12+30-5 is 37.",
                   "what's 18% of 1.5 lakh": "18% of 1.5 lakh is 27,000.", "what is 2 lakh plus 50 thousand": "2 lakh plus 50 thousand is 2,50,000.", "what's 5 minus 8": "5 minus 8 is -3.", "(2 + 3) * 4": "That's 20.",
                   "what is seven times eight": "That's 56.", "what's 10 divided by 0": "Nothing can be divided by zero.", "what is 0.1 plus 0.2": "0.1 plus 0.2 is 0.3.", "what's half of 340": "That's 170.",
                   "2 + 3 * 4 =": "2 + 3 * 4 is 14.", "2^100": "2^100 is about 1.268 × 10^30.", "subtract 12 from 50": "That's 38.", "what is 10% plus 5%": "10% plus 5% is 0.15."}.items():
        assert reckon(_q) == _a, (_q, reckon(_q), _a)
    for _q in ("what is 9/11", "24/7", "what is 24/7", "1920x1080", "2024-25", "98765 43210", "+91 98765 43210", "12 - 24", "what's 5 million in rupees", "17%", "what is 42", "open chapter 3 + 4", "x + 5 = 12",
               "remind me at 5 plus 10 minutes", "what's the time", "iphone 15 plus", "disney plus", "what is c++", "10 times better than chatgpt", "play 2 times", "9 ** 9 ** 9 ** 9", "(" * 60, "what is 1/", "a" * 500, "256^256*256^256", "square root of 256^256*256^256"):
        assert reckon(_q) is None, (_q, reckon(_q))
    assert [_sum(*x) for x in ((928500, "INR"), (12345678.5, "INR"), (1234567, "USD"), (0.0108, "USD"), (850, "INR"))] == ["9,28,500", "1,23,45,678.50", "1,234,567", "0.0108", "850"]
    assert result_url("//duckduckgo.com/l/?uddg=https%3A%2F%2Fen.wikipedia.org%2Fwiki%2FX&rut=1") == "https://en.wikipedia.org/wiki/X"
    assert result_url("https://www.bing.com/ck/a?u=a1bm90IGEgdXJs") == "https://www.bing.com/ck/a?u=a1bm90IGEgdXJs", "decodes to no address"
    ddg = ('<div class="result results_links result--ad "><a rel="nofollow" class="result__a" href="https://duckduckgo.com/y.js?ad">Buy GTA</a></div>'
           '<div class="result results_links results_links_deep web-result "><h2 class="result__title"><a rel="nofollow" class="result__a" '
           'href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.rockstargames.com%2FVI&amp;rut=x">Grand Theft Auto VI &amp; you</a></h2>'
           '<a class="result__snippet" href="x">Coming <b>November 19, 2026</b>.</a></div>')
    assert parse_ddg(ddg) == [{"title": "Grand Theft Auto VI & you", "url": "https://www.rockstargames.com/VI", "snippet": "Coming November 19, 2026 ."}], \
        parse_ddg(ddg)
    bing = (f'<li class="b_algo" data-x="1"><h2><a href="https://www.bing.com/ck/a?!&amp;&amp;p=1&amp;u=a1{b64}&amp;ntb=1">GTA VI</a></h2>'
            '<div class="b_caption"><p>Launches <strong>Nov 19</strong></p></div></li>')
    assert parse_bing(bing) == [{"title": "GTA VI", "url": "https://www.rockstargames.com/VI", "snippet": "Launches Nov 19"}], parse_bing(bing)
    rss = ('<rss><channel><item><title>Old one - Forbes</title><link>https://news.google.com/a</link><pubDate>Mon, 12 Oct 2026 10:00:00 GMT'
           '</pubDate><source url="https://forbes.com">Forbes</source></item><item><title>New one - IGN</title><link>https://news.google.com/b'
           '</link><pubDate>Thu, 15 Oct 2026 09:00:00 GMT</pubDate><source url="https://ign.com">IGN</source></item></channel></rss>')
    assert [(x["title"], x["source"], x["date"]) for x in parse_news(rss)] == [("New one", "IGN", "2026-10-15"), ("Old one", "Forbes", "2026-10-12")]
    page = ("<html><head><style>x{}</style><script>var a=1</script></head><body><nav>Home | News</nav><header>Site</header>"
            "<article><h1>GTA 6 date</h1><p>" + "Rockstar says November 19, 2026. " * 12 + "</p><form>Sign up</form></article>"
            "<footer>(c) site</footer></body></html>")
    t = page_text(page)
    assert t.startswith("GTA 6 date\nRockstar says") and "var a" not in t and "Home | News" not in t and "Sign up" not in t and "(c)" not in t, t
    assert page_text("<body><p>" + "words " * 80 + "</p><nav>menu</nav></body>").startswith("words words"), "no article: the body, without its menu"
    assert RECENT.search("the latest news about GTA 6") and RECENT.search("GTA 6 release date") and not RECENT.search("what is a monad")
    assert not RECENT.search("compare the strongest open source vector databases in 2026") and not RECENT.search("new york pizza")
    f = {"query": "gta 6 release date", "engine": "DuckDuckGo", "results": [{"title": "Other", "url": "https://o.example", "snippet": "s"}],
         "sources": [{"n": 1, "title": "Rockstar", "url": "https://www.rockstargames.com/VI", "text": "November 19, 2026"}],
         "news": [{"n": 2, "title": "Trailer out", "source": "IGN", "date": "2026-10-15", "url": "https://news.google.com/b"}]}
    ev = evidence(f)
    assert "[1] Rockstar\nhttps://www.rockstargames.com/VI\nNovember 19, 2026" in ev and "[2] 2026-10-15 · IGN: Trailer out" in ev and "- Other: s" in ev
    assert cited(f) == [{"n": 1, "title": "Rockstar", "url": "https://www.rockstargames.com/VI", "kind": "page"},
                        {"n": 2, "title": "IGN, 2026-10-15: Trailer out", "url": "https://news.google.com/b", "kind": "headline"}]

    # Cloudflare's browsers (offline: a stand-in client): a page read as Markdown, nothing on a failed call, the plain GET without keys
    class _R:
        def __init__(self, code, body):
            self.status_code, self._b = code, body

        def json(self):
            return self._b

    class _C:
        def __init__(self, *answers):
            self.answers, self.calls = list(answers), []

        async def post(self, url, json=None, headers=None, timeout=None):
            self.calls.append((url, json, headers))
            return self.answers.pop(0)
    cl = _C(_R(200, {"success": True, "result": "# Rockstar\n\nNovember 19, 2026. " * 20}),            # Chromium reads it
            _R(200, {"success": False, "errors": [{"code": 2}]}), _R(429, None),                          # neither can
            _R(429, None), _R(200, {"success": True, "result": "# Wiki\n\n" + "words " * 100}))           # Kitesurf can
    assert asyncio.run(cf_markdown(cl, "https://www.rockstargames.com/VI", ("acc1", "tok1"))).startswith("# Rockstar") and \
        cl.calls[0][0] == CF_API.format("acc1") and cl.calls[0][1] == {"url": "https://www.rockstargames.com/VI"} and \
        cl.calls[0][2] == {"Authorization": "Bearer tok1"} and len(cl.calls) == 1, ("Chromium first (the faster, measured); read: no second", cl.calls)
    assert asyncio.run(cf_markdown(cl, "https://x.example", ("acc1", "tok1"))) == "" and cl.calls[2][0] == CF_API.format("acc1") + "?browser=kitesurf", \
        "Chromium read nothing: Kitesurf tried, and nothing made up when neither could"
    assert asyncio.run(cf_markdown(cl, "https://y.example", ("acc1", "tok1"))).startswith("# Wiki") and cl.calls[-1][0].endswith("?browser=kitesurf"), \
        "a page Chromium couldn't (its rate limit) is read by Kitesurf"
    assert cloud_browser() is None or len(cloud_browser()) == 2, "keys from .env, never made up"
    from . import jev as _jev
    _keep = (_jev.setting, _jev.read_env_file)
    try:
        _jev.read_env_file = lambda: {}
        for _acc, _want in (("Owner@example.com's", None), ("0123456789ABCDEF0123456789abcdef ", ("0123456789abcdef0123456789abcdef", "tok"))):
            _jev.setting = lambda k, v=None, a=_acc: a if k == "CLOUDFLARE_ACCOUNT_ID" else "tok"
            assert cloud_browser() == _want, ("an account's name isn't its ID (2026-11-01); a real ID is used as Cloudflare writes it", _acc)
    finally:
        _jev.setting, _jev.read_env_file = _keep

    # Ollama's web search (a stand-in client): its results with their pages' text; nothing when it refuses or isn't there
    cl = _C(_R(200, {"results": [{"title": "BharatGen", "url": "https://bharatgen.com/", "content": " Param-1, 2.9B. "}, {"title": "no address"}]}),
            _R(404, None), _R(401, {"error": "unauthorized"}))
    assert asyncio.run(ollama_search(cl, "BharatGen")) == [{"title": "BharatGen", "url": "https://bharatgen.com/", "text": "Param-1, 2.9B."}]
    assert cl.calls[0][0] == probes.OLLAMA + OLLAMA_SEARCH and cl.calls[0][1] == {"query": "BharatGen", "max_results": TRY}, cl.calls
    assert asyncio.run(ollama_search(cl, "x")) == [] and asyncio.run(ollama_search(cl, "x")) == []
    # with Cloudflare's keys (2026-11-01: "use it from now on for research"), its browsers read the pages Ollama's search gave too little
    # text for; the pages it read are not read again (that took a search from 1.9 s to 15.5 s); no keys, no Cloudflare at all
    _real = (ollama_search, cf_markdown, cloud_browser, headlines)
    _hits = [{"title": "A", "url": "https://a.test/", "text": "thin"}, {"title": "B", "url": "https://b.test/", "text": "OLLAMA B " * 60}]
    _asked = []
    globals().update(ollama_search=lambda c, q, n=TRY: asyncio.sleep(0, _hits), headlines=lambda c, q: asyncio.sleep(0, []),
                     cf_markdown=lambda c, url, cloud: asyncio.sleep(0, _asked.append(url) or ("CLOUDFLARE A " * 60 if "a.test" in url else "")))
    try:
        globals()["cloud_browser"] = lambda: ("acc", "tok")
        f = asyncio.run(gather("x", recent=False))
        assert f["browsers"] == "Ollama's web search and Cloudflare's browsers" and f["sources"][0]["text"].startswith("CLOUDFLARE A") and \
            f["sources"][1]["text"].startswith("OLLAMA B") and _asked == ["https://a.test/"], (f, _asked)
        _asked.clear()
        globals()["cloud_browser"] = lambda: None
        f = asyncio.run(gather("x", recent=False))
        assert f["browsers"] == "Ollama's web search" and not _asked and [s["url"] for s in f["sources"]] == ["https://b.test/"], f
    finally:
        globals().update(ollama_search=_real[0], cf_markdown=_real[1], cloud_browser=_real[2], headlines=_real[3])
    # Exa and Parallel (2026-12-27): what each answers, read; both at once, a page both list kept once; a service that fails, refuses or never answers costs no search
    _long = "Heat pumps move heat. " * 20
    _exa = {"content": [{"type": "text", "text": f"Title: How it works\nURL: https://a.test/pump\nPublished: 2024-02-02T12:00:00.000Z\nAuthor: N/A\nHighlights:\n{_long}\n\nTitle: not a page\n\n---\n\n"
             f"Title: Cold places\nURL: https://b.test/cold/\nPublished: N/A\nAuthor: T. M.\nHighlights:\n{_long}\n\n---\n\nTitle: Thin\nURL: https://thin.test/\nHighlights:\nfew words"}]}
    _par = {"structuredContent": {"results": [{"url": "https://b.test/cold", "title": "Cold places", "publish_date": "2026-12-17", "excerpts": [_long]},
             {"url": "https://www.youtube.com/watch?v=1", "title": "A video", "excerpts": [_long]}, {"url": "javascript:1", "title": "no"}, {"url": "https://c.test/", "title": None, "excerpts": [_long, "More."]}]}}
    _pe = parse_exa(_exa)
    assert [(r["title"], r["url"], r["date"]) for r in _pe] == [("How it works", "https://a.test/pump", "2024-02-02"), ("Cold places", "https://b.test/cold/", None), ("Thin", "https://thin.test/", None)] \
        and _pe[0]["text"].endswith("Title: not a page") and "---" not in _pe[1]["text"], _pe
    _fake = {"content": [{"type": "text", "text": f"Title: A blog\nURL: https://blog.test/\nHighlights:\n{_long}\n\nTitle: The bank itself\nURL: https://bank.test/news\nHighlights:\n{_long}\n\n---\n\n"
              f"Title: Two\nURL: https://two.test/\nHighlights:\n{_long}"}]}
    assert [r["url"] for r in parse_exa(_fake, 2)] == ["https://blog.test/", "https://two.test/"], "a page can't name another as a source"
    _fake["content"][0]["text"] = _fake["content"][0]["text"].replace("\n\nTitle: The bank", "\n\n---\n\nTitle: The bank")
    assert parse_exa(_fake, 2) == [] and len(parse_exa(_fake, 3)) == 3, "more pages than asked for: one is made up"
    assert [public(x) for x in ("tea prices", "who is asha@example.com", r"open C:\Users\a\b.pdf now", "call +91 98765 43210", "card 4111 1111 1111 1111 fees", "my password is Oak55 help", "wars 1914 1918 1939 1945",
                                "gdp 2.5 trillion in 2026", "")] == ["tea prices", "who is", "open now", "call", "card fees", "my help", "wars 1914 1918 1939 1945", "gdp 2.5 trillion in 2026", "?"]
    assert search_plan("Here are three questions:\n1. Who grows tea?\n2. Where is it sold?\nNONE") == ["Who grows tea?", "Where is it sold?"] and search_plan("None.") == []
    assert search_plan("none of the tea exporters hedge why") == ["none of the tea exporters hedge why"]
    _pg = lambda n, k: {"n": n, "title": f"P{n}", "url": f"https://p{n}.test/", "date": None, "text": "x" * k}  # noqa: E731
    _many = {"query": "q", "engine": "Exa", "browsers": "Exa", "results": [], "why": None, "sources": [_pg(i, 200 if i == 1 else 2600) for i in range(1, 41)],
             "news": [{"n": 41, "date": "2026-12-28", "source": "The Paper", "title": "Tea is up", "url": "https://n.test"}]}
    _f = fit(_many, 80000)
    assert 78000 < len(evidence(_f)) <= 80000 and len(_f["sources"]) == 40 and len(_f["sources"][0]["text"]) == 200 and "[41] 2026-12-28" in evidence(_f), (len(evidence(_f)), len(_f["sources"]))
    _f = fit(_many, 9000)
    assert len(evidence(_f)) <= 9000 and 5 < len(_f["sources"]) < 40 and _f["news"][0]["n"] == len(_f["sources"]) + 1 and fit(_many, 10**6) is _many, "what isn't handed on isn't counted"
    assert len(merge([{**_many, "sources": [{**_pg(1, 9), "url": u} for u in ("https://a.test/x", "http://www.a.test/x/", "https://a.test/x#top", "https://a.test/y")]}])["sources"]) == 2
    assert only_cited("Up [1], down [7] and flat [1, 9][41]. See `a[7]` and [2](https://x).【2†L1】", [{"n": 1}, {"n": 2}]) == "Up [1], down and flat [1]. See `a[7]` and [2](https://x).[2]"
    assert parse_exa({}) == [] and parse_parallel({}) == [] and [r["title"] for r in parse_parallel(_par)] == ["Cold places", "A video", "https://c.test/"]
    _sent = []

    def _services(exa=200, par=200):
        def answer(q):
            _sent.append(json.loads(q.content)["params"])
            if "exa" in str(q.url):
                return httpx.Response(exa, headers={"content-type": "text/event-stream"}, text="event: message\ndata: " + json.dumps({"result": _exa}, ensure_ascii=False) + "\n\n") if exa == 200 else httpx.Response(exa, text="busy")
            return httpx.Response(par, json={"result": _par}) if par == 200 else httpx.Response(200, json={"result": {"isError": True, "content": []}}) if par else httpx.Response(200, text="not json")
        return lambda: httpx.AsyncClient(verify=False, transport=httpx.MockTransport(answer))
    _real_client = client
    try:
        globals()["client"] = _services()
        _lk = asyncio.run(look(["how do heat pumps work"], recent=False))
        assert [s["url"] for s in _lk["sources"]] == ["https://a.test/pump", "https://b.test/cold", "https://c.test/"] and _lk["engine"] == "Exa and Parallel" and _lk["why"] is None, _lk
        assert "(published 2026-12-17)" in evidence(_lk) and [x["name"] for x in _sent] == ["web_search_exa", "web_search"] and _sent[0]["arguments"]["query"] == "how do heat pumps work"
        _lk = asyncio.run(look(["one", "two"], recent=False))
        assert [s["n"] for s in _lk["sources"]] == [1, 2, 3] and _lk["query"] == "one · two · one", "two questions, each page once"
        globals()["client"] = _services(exa=429)
        assert asyncio.run(look(["x"], recent=False))["engine"] == "Parallel"
        for _bad in (500, 0):
            globals()["client"] = _services(exa=429, par=_bad)
            _lk = asyncio.run(look(["x"], recent=False))
            assert _lk["sources"] == [] and _lk["why"], "neither answered: nothing, and why"
    finally:
        globals()["client"] = _real_client
    # enough pages are in: the better placed one a moment later still counts, one that never comes isn't waited for (2026-12-27); too few good ones: all are
    async def _page(after, text):
        await asyncio.sleep(after)
        return text
    _grace, _t = PAGE_GRACE_S, time.monotonic()
    globals()["PAGE_GRACE_S"] = 0.3
    try:
        async def _wait(*pages, n=2):
            return await enough([_page(*p) for p in pages], n, lambda t: len(t) > 3)
        assert asyncio.run(_wait((3600, "never"), (0.1, "later"), (0, "first"), (0, "no"), (0, "second"))) == [None, "later", "first", "no", "second"]
        assert time.monotonic() - _t < 2, "the page that never comes isn't waited for"
        assert asyncio.run(_wait((0.5, "late one"), (0, "first"), (0, "no"))) == ["late one", "first", "no"], "not enough yet: waited for"
        assert asyncio.run(enough([], 2, len)) == [], "no results, no wait"
    finally:
        globals()["PAGE_GRACE_S"] = _grace
    # a long request's searches, as a model planned them, and their finds as one numbered list
    assert search_plan("<think>hmm</think>\n1. BharatGen Param-1 launch\n- IndiaAI Mission GPUs 2026\n\n\"GIFT City AI data centre\"\n"
                       "2) bharatgen param-1 launch\n* " + "x" * 200) == ["BharatGen Param-1 launch", "IndiaAI Mission GPUs 2026", "GIFT City AI data centre"]
    assert search_plan(None) == [] and len(search_plan("\n".join(f"q{i}" for i in range(9)))) == QUERIES_MAX
    a = {"query": "a", "engine": "Ollama web search", "browsers": "Ollama's web search", "why": None, "results": [{"title": "A", "url": "u1", "snippet": ""}],
         "sources": [{"n": 1, "title": "A", "url": "u1", "text": "ta"}, {"n": 2, "title": "B", "url": "u2", "text": "tb"}],
         "news": [{"n": 3, "title": "H1", "source": "S", "date": "2026-10-24", "url": "n1"}]}
    b = {**a, "query": "b", "results": [], "sources": [{"n": 1, "title": "B", "url": "u2", "text": "tb"}, {"n": 2, "title": "C", "url": "u3", "text": "tc"}],
         "news": [{"n": 3, "title": "H1", "source": "S", "date": "2026-10-24", "url": "n1"}, {"n": 4, "title": "H2", "source": "S", "date": None, "url": "n2"}]}
    m = merge([a, b])
    assert [(s["n"], s["url"]) for s in m["sources"]] == [(1, "u1"), (2, "u2"), (3, "u3")] and [(h["n"], h["title"]) for h in m["news"]] == [(4, "H1"), (5, "H2")]
    assert m["query"] == "a · b" and m["engine"] == "Ollama web search" and m["why"] is None and "[3] C\nu3\ntc" in evidence(m), m
    m = merge([{**a, "sources": [], "news": [], "why": "DuckDuckGo: HTTP 202"}, {**b, "sources": [], "news": [], "why": "DuckDuckGo: HTTP 202"}])
    assert m["why"] == "DuckDuckGo: HTTP 202" and not m["sources"], "nothing read: why, once"

    # a site read in Monday's Chrome (2026-10-30): the links offered (never one that acts on an account, a file or another site), the rules'
    # pick, the addresses a request names, a model's questions and quoted answers checked against the page, what is said under the answer
    assert norm_url("HTTPS://Acme.test/Pricing/#plans") == "https://acme.test/Pricing" and short_url("https://www.acme.test/a/?x=1") == "acme.test/a"
    _pgs = [{"url": "https://acme.test/", "links": [{"url": "https://acme.test/logout", "text": "Log out", "area": "nav"},
             {"url": "https://acme.test/pricing", "text": "Pricing", "area": "nav"}, {"url": "https://acme.test/a.pdf", "text": "Brochure", "area": "main"},
             {"url": "https://other.test/x", "text": "Partner", "area": "main"}, {"url": "https://acme.test/blog", "text": "Blog", "area": "main"},
             {"url": "https://acme.test/cart", "text": "Cart", "area": "header"}, {"url": "https://shop.acme.test/delete-account", "text": "Close it", "area": "main"},
             {"url": "https://acme.test/x", "text": "", "area": "main"}]}]
    _pgs[0]["links"] += [{"url": "https://acme.test/upgrade?plan=pro", "text": "Get Pro", "area": "main"},
                         {"url": "https://acme.test/settings/billing", "text": "Billing", "area": "main"},
                         {"url": "https://acme.test/signup", "text": "Create an account", "area": "main"},
                         {"url": "https://acme.test/docs/auth", "text": "Authentication", "area": "main"}]
    _ch = link_choices(_pgs, {norm_url("https://acme.test/")}, {"acme.test"})
    assert [c["url"] for c in _ch] == ["https://acme.test/blog", "https://acme.test/docs/auth", "https://acme.test/pricing"], \
        ("never into an account (upgrade, billing, sign-up); authentication docs are reading", _ch)
    assert rule_pick("What does the pro plan cost? pricing", _ch)["follow"] == ["https://acme.test/pricing"] and rule_pick("tell me about the team", _ch)["follow"] == []
    assert urls_in("compare notion.so, Coda.io and https://clickup.com/pricing. Mail hello@example.com about ASP.NET and Node.js") == \
        ["https://notion.so", "https://Coda.io", "https://clickup.com/pricing"] and urls_in("what is a monad") == []
    assert question_list('<think>x</think>```json\n["What are the plans?", "Is there a free tier?", "what are the plans?", 5, "x"]\n```') == \
        ["What are the plans?", "Is there a free tier?"] and question_list("Plans and prices") == [] and question_list(None) == []
    _got = checked_quotes('{"answers": [{"q": 1, "quote": "Pro costs  $29 per month"}, {"q": 2, "quote": "a free tier for students"}, {"q": 9, "quote": "Pro"}, '
                          '{"q": "2", "quote": "billed … annually"}, {"q": true, "quote": "Pro costs"}, {"q": 1, "quote": "Pro costs $25 per month"}]}',
                          2, "PRO: Pro costs $29 per month, billed annually.")
    assert _got == ({0: "Pro costs  $29 per month", 1: "billed … annually"}, 4), ("only what the page holds is a finding", _got)
    assert checked_quotes("not json", 2, "x") == ({}, 0) and checked_quotes('{"answers": "no"}', 2, "x") == ({}, 0)
    _plans = "## Pay as you go\n$0\nPay per token.\n## Pro\nPro\nMax\n$20 / mo. or $200/yr billed annually\n## Team\n$500 / mo.\n$1,000 of usage credits"
    assert on_page("Pay as you go $0; Pro $20 / mo. or $200/yr billed annually; Team $500 / mo.", _plans), "the page's lines joined as a model quotes"
    assert on_page("Team: $1,000 of usage credits", _plans) and not on_page("Team $450 / mo.", _plans) and not on_page("Pro $20 a month for students "
                                                                                                                    "with unlimited usage", _plans)
    _fd = {"sites": ["acme.test"], "stopped": "the pages answer it", "left": 3, "by": "model", "questions": ["What does Pro cost?", "Is there a free tier?"],
           "answers": {0: {"quote": "Pro costs $29", "page": "https://acme.test/pricing"}},
           "pages": [{"url": "https://acme.test/pricing", "title": "Acme pricing", "access": "ok", "via": None, "description": "",
                      "sections": [{"heading": "Pro", "level": 2, "text": "Pro costs $29"}], "coverage": {"scrollers": [{"screens": 5, "bottom": True}]}},
                     {"url": "https://acme.test/gone", "title": "", "access": "failed", "why": "net::ERR_CONNECTION_REFUSED", "sections": []}]}
    _foot = site_footer(_fd, "gpt-x")
    assert source_line(2, "[Video] A\nB", "https://a.in/b_(c)") == "[2] [(Video) A B](https://a.in/b_%28c%29)" and source_line(1, "", "https://www.a.in/x") == "[1] [a.in/x](https://www.a.in/x)", \
        (source_line(2, "[Video] A\nB", "https://a.in/b_(c)"), source_line(1, "", "https://www.a.in/x"))
    assert _foot.startswith("**Sources**\n[1] [Acme pricing](https://acme.test/pricing) (read to the bottom (5 screens))") and "gpt-x wrote this from it." in _foot and "Codex wrote this" in site_footer(_fd, "default") \
        and "Couldn't read: acme.test/gone (it didn't load: net::ERR_CONNECTION_REFUSED)" in _foot and "Not found on these pages: Is there a free tier?" in _foot \
        and "I stopped because the pages answer it; 3 other links on the site I didn't open." in _foot, _foot
    assert "[1] Acme pricing\nhttps://acme.test/pricing\n(How it was read: read to the bottom (5 screens).)" in site_evidence(_fd) and \
        site_cited(_fd) == [{"n": 1, "title": "Acme pricing", "url": "https://acme.test/pricing", "kind": "page"}]
    assert reckon("what is 100 dollars plus 500 rupees") is None and reckon("what is ₹100 plus 50 rupees") and reckon("what is $100 plus 50 dollars"), reckon("what is $100 plus 50 dollars")
    print("research self-check: OK")
