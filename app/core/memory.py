"""Memory: what Monday keeps for the long term in the Obsidian vault (Monday/), and the brain graph built from it.

Only meaningful things are written, as plain markdown with [[wikilinks]] (so Obsidian's own graph shows the same
connections as brain.html):
- decisions ("Use FastAPI for the Monday backend", "we decided …")  -> Decisions.md
- preferences (a chosen voice, default coding agent, browser, model) -> Preferences.md
- project history (a coding agent finished and changed files)       -> Projects/<project>.md
- what Jev rated worth keeping from a finished exchange (jev.MEMORY_CLASSES): a report or researched answer -> Research/<title> (date).md
  plus a pointer line in Memories.md; a long-term fact or a project finding -> Memories.md; "session" stays in the database for a few hours
Computer actions ("opened Chrome"), chat and status questions are never written.

The brain graph is built from real sources only: the vault's notes and links, Monday's projects and the agents that
worked on them (tasks table), recent tasks as temporary activity nodes, and, for a focus, the Graphify code graph.
Self-check: python -m core.memory
"""
import json
import hashlib
import os
import re
import time
from pathlib import Path

from .files import write_whole

ROOT = Path(__file__).resolve().parent.parent
VAULT = Path(os.environ["MONDAY_VAULT"]).resolve() if os.environ.get("MONDAY_VAULT") else ROOT / "Monday"  # a test Core must not write into the owner's vault
NOTES = {"decision": "Decisions.md", "preference": "Preferences.md", "long_term": "Memories.md", "project": "Memories.md", "research": "Memories.md"}
SESSION_TTL_S = 6 * 3600  # a "session" memory is shown to the chat models this long and then forgotten; it never reaches the vault
CONTEXT_CHARS = 1400      # the most memory put in front of a model
AGENT_CHARS = 1800        # ...of an agent (Monday.memory_block, docs/adr/0029): the vault's lines, the project's history, its last tasks
PROJECT_LINES = 5         # how many of a project's history lines, and of Monday's last tasks in it, an agent is shown
TEMP_TASKS = 30          # recent tasks shown as temporary activity nodes
TEMP_WINDOW_S = 24 * 3600
FOCUS_HOPS = 2
FORGOTTEN = "Forgotten.md"  # what the owner told Monday to forget: kept out of every search and prompt, never deleted
STALE_DAYS = 90             # a remembered line older than this is shown as possibly out of date
_ITEM = re.compile(r"^- (?P<at>\d{4}-\d{2}-\d{2} \d{2}:\d{2}) · (?P<text>.+?)(?:\s+#(?P<kind>[\w-]+))?$")
MAX_CODE_NODES = 60
_SCOPE = (r"backend|frontend|front\s*end|back\s*end|api|database|db|auth(?:entication)?|login|ui|styling|css|tests?|testing|"
          r"deployment|deploys?|hosting|server|storage|state|routing|framework|stack|mobile\s+app|web\s*app|cache|queue|logging|payments?")
_NOT_A_NAME = (r"(?!(?:back|later|again|now|soon|today|tomorrow|tonight|when(?:ever)?|if|once|twice|after|before|at|on|in|an?|the|my|your|his|her|by|from|for|up|out|over|off|any\w*|every\w*|some\w*|maybe|crazy|mad|stupid|old|lazy|lucky|whatever|asap|as|"
               r"and|or|to|via|with|first|instead|it|that|this|what|how|names?|please|right|immediately|urgently|(?:mon|tues|wednes|thurs|fri|satur|sun)day|taxi|cab|uber|through|using|because|but|not|only|just|quickly|directly|daily|one|then|while|during|around|about|ok(?:ay)?)\b)")
_RULES = [
    ("preference", re.compile(rf"^(?:(?:please|just|you\s+(?:can|may))\s+)*(?P<text>call\s+me\s+{_NOT_A_NAME}[^\W\d_][\w'’-]*(?:\s+{_NOT_A_NAME}[^\W\d_][\w'’-]*)?)(?:\s+(?:from\s+now\s+on|please))*$", re.I)),  # (2027-01-01: a chat AI said "sure, Asha", and nothing was kept)
    ("decision", re.compile(r"^(?:let'?s\s+|we'?ll\s+|we\s+will\s+|i'?ll\s+|going\s+to\s+)?(?:use|go\s+with|stick\s+with|switch\s+to|standardi[sz]e\s+on)\s+"
                            r"(?P<what>[\w.+#/-]+(?:\s+[\w.+#/-]+){0,2})\s+(?:for|as|in)\s+(?:the\s+|our\s+|my\s+)?(?P<scope>(?:[\w-]+\s+){0,3}(?:"
                            + _SCOPE + r"))$", re.I)),
    ("decision", re.compile(r"^(?:we\s+(?:have\s+)?decided|i(?:'ve|\s+have)?\s+decided|decision:)\s+(?:to\s+|that\s+|on\s+)?(?P<text>(?!(?:it|that|this|so|not\s+to|yet)\b).{4,300})$", re.I)),
    ("preference", re.compile(r"^(?:i\s+(?:prefer|like|want)\s+(?P<text>.{3,200}?)\s+(?:from\s+now\s+on|always|by\s+default)|"
                              r"(?:from\s+now\s+on|always),?\s+(?P<text2>.{3,200})|i\s+prefer\s+(?P<text3>.{3,200}))$", re.I)),
    ("fact", re.compile(r"^(?:remember|note|keep\s+in\s+mind|don'?t\s+forget)\s+(?:that\s+)?(?P<text>.{3,300})$", re.I)),
    # a plain lasting fact about them (2026-12-31: "I have noted that" from a chat AI, and nothing was kept; a birthday became a failed calendar entry). No numbers of cards, no passwords, no day that moves
    ("fact", re.compile(r"^(?!.*\b(?:pass\s?(?:word|code)|pin|otp|cvv|card|bank|account|but|because|today|tomorrow|yesterday|next|this)\b)(?:(?!.*\band\b)(?:my|our)\s+(?:(?:[\w'’]+\s+){1,3}(?:is|are)\s+(?:called|named)\s+(?!(?:off|back|by|out|away|in|for|upon|to|after)\b)|"
                        r"(?:(?:[\w'’]+\s+){0,3}name|(?:\w+['’]s\s+){0,2}(?:birthday|anniversary)|favou?rite\s+(?:\w+\s+){0,2}\w+|(?:shoe|shirt|trouser|ring|dress)\s+size)\s+is\s+(?!(?:not|wrong|too|so|missing|gone|very|already|over|coming|near)\b))|i(?:'m|\s+am)\s+allergic\s+to\s+)[^\s,;:?\n][^,;:?\n]{0,60}$", re.I)),
]


def about(text):
    """(what, whose) of a line or a question about them: ("name", "brother"), ("birthday", ""), ("favourite colour", ""), ("allergic", ""); None: nothing of that kind."""
    t = re.sub(r"['’]s\b", "", text.lower()).replace("favorite", "favourite")
    if m := re.search(r"\b(?:am\s+i|i(?:['’]?m|\s+am)?|my\s+(?P<who>\w+(?:\s+\w+)?)(?:\s+is)?)\s+allergic\b", t):
        return "allergic", m["who"] or ""
    m = re.search(r"\b(?:my|our)\s+(?P<who>(?:[\w-]+\s+){0,3}?)(?P<k>name|birthday|anniversary|(?:home\s+|office\s+)?address|e-?mail(?:\s+(?:id|address))?|blood\s+group|diet|job|favourite(?:\s+\w+){1,3}?(?=\s+(?:is|are)\b|\W*$)|(?:shoe|shirt|trouser|ring|dress)\s+size|(?:(?:is|are)\s+)?(?:called|named))\b", t)
    return m and ("name" if m["k"].split()[-1] in ("called", "named") else " ".join(m["k"].split()), " ".join(m["who"].split()))


_DATE = re.compile(r"(?:(?:on|in)\s+)?(?:the\s+)?(?:(?:\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?)?(?:jan|feb|mar|apr|may|june?|july?|aug|sep|oct|nov|dec)(?:[a-z]*)\b|\d{1,2}\s*[/.-]\s*\d{1,2}\b)", re.I)
_NO_FACT = set("a an not no nothing none on in at up off out down back by away for upon to after of from with under every some it that this you him her them what how why where wrong right too so very all also still just now then here there missing gone "
               "already over coming near close closed open broken stuck empty full playing crashing changing running loading lagging freezing streaming downloading updating starting stopping working dying fading ending showing buffering skipping ringing crash hang slow".split())


def _lasts(t):
    """Does a plain sentence tell something for good? (2026-12-31, a review: "my favourite song is playing", "my name is on the list" and "my birthday is in two weeks" were kept as facts, and the last one answered "what's my favourite song")"""
    of, v = about(t), re.split(r"\b(?:is|are)\s+(?:called|named)\s+|\ballergic\s+to\s+|\b(?:is|are)\s+", t, maxsplit=1, flags=re.I)[-1].lower()
    if not of or of[0] in ("birthday", "anniversary"):
        return bool(of and _DATE.match(v))
    return v.split()[0] not in _NO_FACT and not (of[0] == "allergic" and re.search(r"\b(?:so|please|without|order)\b", v))


def classify(text):
    """(kind, sentence) when the owner stated something worth keeping, else None. Pure rules; Jev's `remember` score
    can add a request these don't catch, never remove one."""
    t = re.sub(r"^(?:hey|ok|okay)?\s*monday[,\s]+", "", (text or "").strip(), flags=re.I).strip().rstrip(".!")
    if not t or t.endswith("?"):
        return None
    for kind, rx in _RULES:
        m = rx.match(t)
        if m:
            g = {k: v for k, v in m.groupdict().items() if v}
            if kind == "fact" and not g and not _lasts(t):
                continue
            if kind == "decision" and "what" in g:
                return kind, f"Use {g['what']} for {g['scope']}"
            return kind, (g.get("text") or g.get("text2") or g.get("text3") or t).strip()
    return None


def _links(text, known):
    """Wrap the first mention of each name Monday knows (projects, agents, tools) in a [[wikilink]] so it connects in the graph. Text already
    inside a link is left alone."""
    out = text
    for name in sorted(known, key=len, reverse=True):
        parts = re.split(r"(\[\[.*?\]\])", out)  # the even parts are outside any link
        for i in range(0, len(parts), 2):
            parts[i], n = re.subn(rf"\b({re.escape(name)})\b", r"[[\1]]", parts[i], count=1, flags=re.I)
            if n:
                break
        out = "".join(parts)
    return out


def remember(kind, text, known=(), source=None):
    """Append one dated line to the vault note for `kind`. Returns the note's path."""
    VAULT.mkdir(parents=True, exist_ok=True)
    note = VAULT / NOTES.get(kind, "Notes.md")
    if not note.exists():
        note.write_text(f"# {note.stem}\n\nWritten by [[Monday]]. One dated line per item, newest last.\n\n", encoding="utf-8")
    body = _links(text.strip(), known)
    if kind == "preference" and ":" in text:  # "Voice: X" again when X is already the latest voice is not news
        key = text.split(":", 1)[0].strip()
        latest = [l for l in note.read_text(encoding="utf-8").splitlines() if f"· {key}:" in l]
        if latest and f"· {body}" in latest[-1]:
            return note
    line = f"- {time.strftime('%Y-%m-%d %H:%M')} · {body}" + (f" ({source})" if source else "") + f" #{kind}\n"
    with note.open("a", encoding="utf-8") as f:
        f.write(line)
    return note


def project_history(project, agent, task_id, title, files, known=()):
    """A coding agent finished work in a project: one line in Projects/<project>.md (the project's history)."""
    folder = VAULT / "Projects"
    folder.mkdir(parents=True, exist_ok=True)
    note = folder / f"{re.sub(r'[\\\\/:*?\"<>|]', '_', project)}.md"
    if not note.exists():
        note.write_text(f"# {project}\n\nProject history kept by [[Monday]].\n\n", encoding="utf-8")
    shown = ", ".join(f"`{f}`" for f in files[:8]) + (f" and {len(files) - 8} more" if len(files) > 8 else "")
    with note.open("a", encoding="utf-8") as f:
        f.write(f"- {time.strftime('%Y-%m-%d %H:%M')} · [[{agent}]] {title.rstrip('.')} ({task_id}); changed {shown} #history\n")
    return note


def project_lines(project, limit=PROJECT_LINES):
    """The last `limit` lines of a project's history note (project_history), oldest first; [] without one."""
    bad = set('\\/:*?"<>|')
    note = VAULT / "Projects" / ("".join("_" if ch in bad else ch for ch in project) + ".md")
    if not note.exists():
        return []
    return [l[2:].strip() for l in note.read_text(encoding="utf-8", errors="ignore").splitlines() if l.startswith("- ")][-limit:]


def gist(text, limit=160):
    """The first sentence of an answer, without its bullets and markdown, cut at a word."""
    parts = [re.sub(r"^[\s•\-*#>]+", "", p) for p in re.split(r"(?<=[.!?])\s|\n", (text or "").strip())]
    t = next((p for p in parts if p and not p.rstrip("* ").endswith(":")), parts[0]).replace("*", "")  # ("Here's the news:" only announces it)
    while re.search(r"\[[^\[\]]*\]", t):  # "[measured: 0 words]" references are for the report's reader, not for a one-line pointer
        t = re.sub(r"\s*\[[^\[\]]*\]", "", t)
    t = t.strip()
    return t if len(t) <= limit else t[:limit].rsplit(" ", 1)[0] + "…"


def short(text, limit=70):
    """A request as a title: one line, cut at a word, without an ellipsis or characters a file name can't hold."""
    t = re.sub(r"\s+", " ", re.sub(r'[\\/:*?"<>|…]', " ", text or "")).strip(" .")
    return t if len(t) <= limit else t[:limit].rsplit(" ", 1)[0]


def seed_system_note(settings: dict, projects: list, agents: list) -> None:
    """Write/overwrite Monday/System.md with real current configuration.
    Called on startup and whenever settings or projects change.
    Only non-default values are written to avoid noise on a fresh install."""
    VAULT.mkdir(parents=True, exist_ok=True)
    lines = ["# System\n\n",
             "Monday's current configuration. Written by [[Monday]] on startup.\n\n"]
    for label, key, default in (
        ("voice", "tts_provider", "browser"),
        ("coding_agent", "default_coder", "claude_code"),
        ("chat_model", "chat_model", "auto"),
    ):
        value = settings.get(key, default)
        if value and value != default:
            lines.append(f"- {label}: {value} #preference\n")
    for p in projects or []:
        name = p.get("name", "")
        path = p.get("path", "")
        if name:
            lines.append(f"- project [[{name}]] at `{path}` #project\n")
    for a in agents or []:
        if a.get("installed") and a.get("name"):
            kind = a.get("kind", "agent")
            lines.append(f"- agent [[{a['name']}]] ({kind}) #agent\n")
    (VAULT / "System.md").write_text("".join(lines), encoding="utf-8")


def keep(kind, title, text, known=(), source=None, asked=None, by=None):
    """Write what Jev rated worth keeping. -> the note written or appended to, None for a kind that never reaches the vault (ignore, session).
    decision / preference / long_term keep the owner's own words (title); research keeps the whole answer as a note of its own and points to it
    from Memories.md; project keeps a line about it."""
    if kind in ("decision", "preference", "long_term"):
        return remember(kind, title, known, source)
    if kind == "project":
        return remember(kind, f"{title}: {gist(text)}", known, source)
    if kind != "research":
        return None
    folder = VAULT / "Research"
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{short(title)} ({time.strftime('%Y-%m-%d')})"
    note, n = folder / f"{stem}.md", 2
    while note.exists():  # the same question asked again the same day is a second note, not an overwrite
        note, n = folder / f"{stem} {n}.md", n + 1
    note.write_text(f"# {title}\n\n{time.strftime('%Y-%m-%d %H:%M')} · asked: “{asked or title}”" + (f" · {source}" if source else "")
                    + (f" · written by {by}" if by else "") + f"\nKept by [[Monday]], rated research by [[Jev]].\n\n{text.strip()}\n\n#research\n", encoding="utf-8")
    remember("research", f"[[{note.stem}]]: {gist(text)}", known, source)
    return note


def context(question, session=(), limit=4, chars=CONTEXT_CHARS):
    """What a model should know before it answers: what the owner stated as a preference, what they are in the middle of (`session`), and the
    vault lines that share words with the question. "" when there is nothing, so nothing is added to the prompt."""
    lines = []
    prefs = VAULT / "Preferences.md"
    if prefs.exists():  # only the owner's own words ("(message 12)"), not Monday's settings log
        lines += [f"Preference: {l[2:].strip()}" for l in prefs.read_text(encoding="utf-8").splitlines()
                  if l.startswith("- ") and re.search(r"\(message \d+\)", l)][-5:]
    lines += [f"Right now: {s}" for s in session]
    seen = set(lines)
    lines += [f"{h['note']}: {h['text']}" for h in search(question, limit) if f"{h['note']}: {h['text']}" not in seen]
    from .recall import clean  # (here: it reads this module)
    out = ""
    for l in lines:
        l = clean(l)  # (a password or code they had Monday remember is theirs to ask for, no model's to read: 2027-01-02, any question with a word of it took it along)
        if not l.strip():
            continue
        if len(out) + len(l) + 3 > chars:
            break
        out += f"- {l}\n"
    return ("What you remember about the owner and their work (Obsidian vault and this session). Use it when it is relevant; it is not a "
            "complete record, and never claim a memory that is not listed:\n" + out) if out else ""


# words any question has: they pick no memory (2026-12-23: "the" and "what" chose which private notes went to a cloud AI, and it found "the" in "other")
COMMON = frozenset("""a an the and or but if of to in on at for with about from by is are was were be been being do does
did done i you we he she they it me my our your us what which who when where why how that this those these there then
tell told say said says remember recall recalled decide decided decision earlier before last time again please can could
would should will monday any anything something ever have has had not get got give show just now want wanna need let make know also only here than too into one
all some every each both many much more most other others another such same even still yet already back over out off away around them their his her him see
very really because while well thing things stuff what's that's it's i'm i've don't doesn't didn't can't won't isn't let's there's""".split())


def search(query, limit=8):
    """Lines in the vault that share words with the query (a word whole or from its start), the most words first, then the newest."""
    words = [w for w in dict.fromkeys(re.findall(r"[a-z0-9][a-z0-9'_-]{2,}", (query or "").lower())) if w not in COMMON]
    words = [re.compile(rf"(?<![a-z0-9]){re.escape(w)}" + ("" if len(w) > 3 else "(?![a-z0-9])")) for w in words]
    if not words or not VAULT.exists():
        return []
    hits = []
    for p in VAULT.rglob("*.md"):
        if ".obsidian" in p.parts or p.name == FORGOTTEN:
            continue
        kept = time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime))  # (a line with no date of its own: its note's)
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            low = line.lower()
            score = sum(bool(w.search(low)) for w in words)
            if line.startswith(("- ", "• ")) and score:
                at = re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d", line[2:].strip())
                hits.append((score, at[0] if at else kept, p.stem, line[2:].strip()))
    return [{"note": n, "text": t} for _, _, n, t in sorted(hits, key=lambda h: h[:2], reverse=True)[:limit]]


# -- what Monday remembers, for the owner to inspect, correct and forget -----------------------------------------
def _item_id(note, line):
    return hashlib.sha1(f"{note.relative_to(VAULT).as_posix()}|{line}".encode()).hexdigest()[:16]


def _telling(t):
    """The words of a line or a question that say what it is about."""
    return {w.replace("favorite", "favourite") for w in re.findall(r"[^\W_]+", re.sub(r"['’]s\b", "", t.lower()))} - {"when", "what", "who", "is", "was", "am", "are", "i", "m", "my", "our", "to", "the", "called", "named", "name",
                                                                                                                      "tell", "show", "give", "me", "do", "you", "know", "remember", "have"}


def _own_lines():
    return [{"id": i["id"], "text": re.sub(r"\s*\(message \d+\)$", "", i["text"])} for i in items() if i["kind"] in ("fact", "preference")]


def told(question):
    """What the owner told Monday about themselves, asked back: the kept lines ({id, text}, newest first) of the same thing and the same person ("when is my sister's
    birthday"), else those with every word that matters in the question. (2026-12-31: "when is my birthday" was answered with a brother's.)"""
    of, words = about(question), _telling(question)
    return [i for i in _own_lines() if (about(i["text"]) == of if of else words and words <= _telling(i["text"]))] or \
        [i for i in _own_lines() if of == ("name", "") and re.match(r"call me\b", i["text"], re.I)]  # (no name told, but what to call them)


_DAY_MONTH = re.compile(r"\b((?:\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?MON|MON\s+(?:the\s+)?\d{1,2}(?:st|nd|rd|th)?)\b)(?:\s*,?\s*(?:of\s+|in\s+)?((?:1[89]|20)\d\d)\b)?".replace("MON", r"(?:jan|feb|mar|apr|may|june?|july?|aug|sep|oct|nov|dec)[a-z]*"), re.I)


def told_date(text):
    """The day in a kept line ("my birthday is on March 4th, 1990") -> (its words, its year or None), or None."""
    m = _DAY_MONTH.search(text)
    return m and (m[1], m[2] and int(m[2]))


def whole(said, text):
    """Does `said` name this kept line as a whole: its thing and person, or all its words? Never forgotten for a part of it ("forget I am allergic to peanuts" took the milk along, "forget my email" a line that had the word in it)."""
    from .recall import masked
    of = about(said)
    return bool(of and of == about(text) and not _telling(said) - _telling(" ".join(of))) or _telling(said) in (_telling(text), _telling(masked(text).replace("[left out]", "")))  # ("forget my locker code": the code itself needn't be said)


def near(question, n=3):
    """Kept lines about the same person, or with a telling word of the question, for one that has no line of its own ("my sister was born on 9 May" for her birthday)."""
    of, stem = about(question), lambda ws: {w[:5] for w in ws}
    words = stem(_telling(question) - {"birthday", "anniversary", "favourite", "size", "how", "do", "you", "know", "tell", "me", "about", "last", "own"})
    out = [i["text"] for i in _own_lines() if words & stem(_telling(i["text"])) or of and (a := about(i["text"])) and (a[1] == of[1] if of[1] else a[0] == of[0])]
    return list(dict.fromkeys(out))[:n]


def items(now=None):
    """Every remembered line in the vault, newest first: {id, note, at, text, kind, stale}. The id names the exact line, so a
    line changed in Obsidian meanwhile is never the one forgotten or corrected by mistake."""
    now, out = now or time.time(), []
    if not VAULT.exists():
        return out
    for p in VAULT.rglob("*.md"):
        if ".obsidian" in p.parts or p.name == FORGOTTEN:
            continue
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            m = _ITEM.match(line)
            if not m:
                continue
            at = time.mktime(time.strptime(m["at"], "%Y-%m-%d %H:%M"))
            out.append({"id": _item_id(p, line), "note": p.relative_to(VAULT).with_suffix("").as_posix(), "at": at, "text": m["text"],
                        "kind": m["kind"], "stale": now - at > STALE_DAYS * 86400})
    return sorted(out, key=lambda x: -x["at"])


def _find(item_id):
    for p in VAULT.rglob("*.md"):
        if ".obsidian" in p.parts or p.name == FORGOTTEN:
            continue
        lines = p.read_text(encoding="utf-8").splitlines(keepends=True)
        for i, line in enumerate(lines):
            if _item_id(p, line.rstrip("\r\n")) == item_id:
                return p, lines, i
    raise KeyError("That memory isn't in the vault any more (it may have been changed in Obsidian). Reload and try again.")


def forget(item_id):
    """The owner's Forget: the line leaves its note and goes, dated, to Forgotten.md. Nothing is deleted (it can be put back by
    hand), and Forgotten.md is never searched or shown to a model."""
    p, lines, i = _find(item_id)
    line = lines.pop(i).rstrip("\r\n")
    bin_ = VAULT / FORGOTTEN  # (kept there first, then out of its note: a failure in between never loses it)
    if not bin_.exists():
        bin_.write_text("# Forgotten\n\nWhat the owner told [[Monday]] to forget. Never searched, never shown to a model; move a line back to "
                        "put it back.\n\n", encoding="utf-8")
    with bin_.open("a", encoding="utf-8") as f:
        f.write(f"- {time.strftime('%Y-%m-%d %H:%M')} · forgot, from {p.relative_to(VAULT).with_suffix('').as_posix()}: {line[2:]}\n")
    write_whole(p, "".join(lines))
    return {"note": p.stem, "line": line}


def correct(item_id, text):
    """The owner's correction: the line keeps its date and kind, says it was corrected, and holds their words."""
    text = " ".join((text or "").split())
    if not text:
        raise ValueError("A correction needs the new words.")
    p, lines, i = _find(item_id)
    m = _ITEM.match(lines[i].rstrip("\r\n"))
    lines[i] = f"- {m['at']} · {text} (corrected {time.strftime('%Y-%m-%d')})" + (f" #{m['kind']}" if m["kind"] else "") + "\n"
    write_whole(p, "".join(lines))
    return {"id": _item_id(p, lines[i].rstrip("\n")), "note": p.stem}


# -- brain graph -------------------------------------------------------------------------------------------------
_graph_cache = {}


def _graphify(project_path):
    g = Path(project_path) / "graphify-out" / "graph.json"
    if not g.exists():
        return None
    m = g.stat().st_mtime
    hit = _graph_cache.get(str(g))
    if hit and hit[0] == m:
        return hit[1]
    try:
        data = json.loads(g.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    _graph_cache[str(g)] = (m, data)
    return data


def graph(db, agents=(), focus=None, name="Monday"):
    """{"nodes": [{id, label, type, temporary?, detail?}], "links": [{source, target, kind}]} from real data only."""
    nodes, links = {}, []

    def node(nid, label, type_, **kw):
        nodes.setdefault(nid, {"id": nid, "label": label, "type": type_, **kw})
        return nid

    def link(a, b, kind="related"):
        if a != b and a in nodes and b in nodes:
            links.append({"source": a, "target": b, "kind": kind})

    me = node("monday", name, "core", detail="Monday Core: the orchestrator")
    node("jev", "Jev", "router", detail="TypeSafe System One: fast intent and tool routing")
    link(me, "jev", "routes with")
    for a in agents:
        if a.get("installed"):
            aid = node(f"agent:{a['key']}", a["name"], "agent", detail=f"{a['kind']} · {a['integration']} · login {a['auth']}")
            link(me, aid, "uses")
    node("agent:computer", "Computer", "agent", detail="Monday's own hands: apps, windows, keyboard, mouse, OCR")
    link(me, "agent:computer", "uses")
    projects = db.all("SELECT * FROM projects ORDER BY name")
    for p in projects:
        pid = node(f"project:{p['name'].lower()}", p["name"], "project", detail=p["path"])
        link(me, pid, "knows")
    for r in db.all("SELECT t.agent, p.name AS project, COUNT(*) AS n FROM tasks t JOIN projects p ON p.id=t.project_id GROUP BY 1, 2"):
        a, pj = f"agent:{r['agent']}", f"project:{r['project'].lower()}"
        if a not in nodes:
            node(a, r["agent"].replace("_", " ").title(), "agent")
            link(me, a, "uses")
        link(a, pj, f"worked on ({r['n']} task{'s' if r['n'] != 1 else ''})")
    # vault notes and their wikilinks
    if VAULT.exists():
        notes = [p for p in VAULT.rglob("*.md") if ".obsidian" not in p.parts and p.name != FORGOTTEN]
        for p in notes:  # every note first, so a link to one is never drawn as a bare "linked from the vault" node of the wrong kind
            node(f"note:{p.stem.lower()}", p.stem, "research" if p.parent.name == "Research" else "note",
                 detail=str(p.relative_to(ROOT) if p.is_relative_to(ROOT) else p))
        for p in notes:
            nid = f"note:{p.stem.lower()}"
            text = p.read_text(encoding="utf-8", errors="ignore")
            for target in dict.fromkeys(re.findall(r"\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]", text)):
                tid = _resolve(nodes, target) or node(f"note:{target.lower()}", target, "note", detail="linked from the vault")
                link(nid, tid, "links to")
    # recent tasks: temporary activity nodes (not memory)
    since = time.time() - TEMP_WINDOW_S
    for t in db.all("SELECT t.id, t.title, t.agent, t.status, t.files_changed, p.name AS project FROM tasks t "
                    "LEFT JOIN projects p ON p.id=t.project_id WHERE t.created_at >= ? ORDER BY t.created_at DESC LIMIT ?", since, TEMP_TASKS):
        tid = node(f"task:{t['id']}", t["id"], "task", temporary=True, detail=f"{t['title']} · {t['status'].lower()}")
        a = f"agent:{t['agent']}"
        if a in nodes:
            link(a, tid, "ran")
        if t["project"]:
            link(tid, f"project:{t['project'].lower()}", "in")
        for f in (t["files_changed"] or [])[:6]:
            fid = node(f"file:{f}", Path(f).name, "file", temporary=True, detail=f)
            link(tid, fid, "changed")
    if focus:
        _add_code(nodes, links, projects, focus, node, link)
        return _around(nodes, links, focus)
    return {"nodes": list(nodes.values()), "links": links, "matched": None}


def _resolve(nodes, label):
    low = label.strip().lower()
    return next((n["id"] for n in nodes.values() if n["label"].lower() == low), None)


def _add_code(nodes, links, projects, focus, node, link):
    """Graphify's code graph for a focus: matching code nodes and their direct neighbours, under their project."""
    low = focus.lower()
    for p in projects:
        g = _graphify(p["path"])
        if not g:
            continue
        by_id = {n["id"]: n for n in g.get("nodes", [])}
        hits = [n for n in g["nodes"] if low in (n.get("label") or "").lower() or low in (n.get("source_file") or "").lower()][:15]
        if not hits:
            continue
        keep = {n["id"] for n in hits}
        for e in g.get("links") or g.get("edges") or []:
            if len(keep) >= MAX_CODE_NODES:
                break
            if e["source"] in keep or e["target"] in keep:
                keep.update((e["source"], e["target"]))
        proj = f"project:{p['name'].lower()}"
        for cid in keep:
            n = by_id.get(cid)
            if n:
                node(f"code:{cid}", n.get("label") or cid, "code", detail=f"{n.get('source_file')}:{n.get('source_location', '')}".rstrip(":"))
        for n in hits:
            link(proj, f"code:{n['id']}", "contains")
        for e in g.get("links") or g.get("edges") or []:
            if e["source"] in keep and e["target"] in keep:
                link(f"code:{e['source']}", f"code:{e['target']}", e.get("relation") or "related")


def _around(nodes, links, focus):
    """Nodes within FOCUS_HOPS of anything whose label matches the focus."""
    low = focus.lower().strip()
    seeds = {n["id"] for n in nodes.values() if low in n["label"].lower() or low in (n.get("detail") or "").lower()}
    keep = set(seeds)
    frontier = set(seeds)
    for _ in range(FOCUS_HOPS):
        nxt = set()
        for l in links:
            if l["source"] in frontier and l["target"] not in keep:
                nxt.add(l["target"])
            if l["target"] in frontier and l["source"] not in keep:
                nxt.add(l["source"])
        keep |= nxt
        frontier = nxt
    return {"nodes": [dict(n, focus=n["id"] in seeds) for n in nodes.values() if n["id"] in keep],
            "links": [l for l in links if l["source"] in keep and l["target"] in keep], "focus": focus, "matched": len(seeds)}


if __name__ == "__main__":  # python -m core.memory
    assert classify("Use FastAPI for Monday backend.") == ("decision", "Use FastAPI for Monday backend")
    assert classify("Monday, remember that the staging server is on port 8080") == ("fact", "the staging server is on port 8080")
    assert classify("we decided to ship on Friday")[0] == "decision" and classify("I prefer dark mode from now on")[0] == "preference"
    assert classify("use the second voice") is None and classify("should we use FastAPI for the backend?") is None
    for x in ("my plumber is called Tomas", "my wife's name is Ana", "our landlord's name is Otto", "my sister's birthday is on 4 March", "my favourite colour is green", "I am allergic to peanuts and milk", "my shoe size is 9"):
        assert classify(x) == ("fact", x), x
    for x in ("our trip is called off", "my file's name is wrong", "my wifi password's name is Otto", "my sister's birthday is tomorrow", "my laptop is slow", "my folder is called tax, open it", "my card's name is Ana", "is my name Kiran", "my mom is coming", "my song is called Rain and play it", "my plumber is called Tomas?"):
        assert classify(x) is None, x
    assert classify("we decided it in the call") is None and classify("we decided to paint the wall green")[0] == "decision"
    for x in ("my name is on the list", "my favourite song is playing", "my favourite app is crashing", "my sister's birthday is on Friday", "my birthday is in two weeks", "my dad is called up for duty", "my order is named wrong", "my favourite app is crash", "my wife's name is no longer Ana",
              "I am allergic to nothing", "I'm allergic to nuts so order without nuts"):
        assert classify(x) is None, ("a remark, no fact", x)
    for x in ("my favourite hobby is painting", "my birthday is March 4th", "our anniversary is on the 9th of May", "my dog is named Rex", "my name is किरण"):
        assert classify(x) == ("fact", x), x
    assert classify("open chrome") is None and classify("what time is it") is None
    assert _links("Claude Code fixed the login in Monday Core", ["Claude Code", "Monday Core"]) == "[[Claude Code]] fixed the login in [[Monday Core]]"
    assert _links("[[Open chrome and search]] with Chrome", ["Chrome"]) == "[[Open chrome and search]] with [[Chrome]]", "never a link inside a link"
    assert short("Open chrome and search garbacircle.in and give me the full seo report for that?", 40) == "Open chrome and search garbacircle.in" and short("a/b: c…") == "a b c"
    nodes = {"a": {"id": "a", "label": "Jev", "type": "router"}, "b": {"id": "b", "label": "x", "type": "code"},
             "c": {"id": "c", "label": "y", "type": "code"}, "d": {"id": "d", "label": "z", "type": "code"}}
    ls = [{"source": "a", "target": "b"}, {"source": "b", "target": "c"}, {"source": "c", "target": "d"}]
    g = _around(nodes, ls, "jev")
    assert {n["id"] for n in g["nodes"]} == {"a", "b", "c"} and g["matched"] == 1
    import tempfile
    VAULT = Path(tempfile.mkdtemp())  # noqa: F811  (a throwaway vault: the check never writes to the owner's)
    for v in ("Zira", "Zira", "Heera", "Heera", "Zira"):
        remember("preference", f"Voice: {v}", ["Zira"])
    kept = [l for l in (VAULT / "Preferences.md").read_text(encoding="utf-8").splitlines() if l.startswith("- ")]
    assert len(kept) == 3, kept  # repeats of the current value are skipped, real changes are kept
    note = keep("research", "SEO report for garbacircle.in",
                "garbacircle.in has a serious crawl problem: Google sees no text.\n• the page is blank without JavaScript\n• the sitemap redirects",
                ["Jev"], "task:TASK-1", "give me the full seo report for that", "jev: research → fake-model")
    again = keep("research", "SEO report for garbacircle.in", "second run", (), "task:TASK-2")
    assert note.parent.name == "Research" and again != note and "[[Jev]]" in note.read_text(encoding="utf-8"), (note, again)
    assert keep("session", "x", "y") is None and keep("ignore", "x", "y") is None
    assert gist("• **garbacircle.in** has a serious crawl problem: Google sees no text.\nmore") == "garbacircle.in has a serious crawl problem: Google sees no text."
    assert len(gist("word " * 100)) <= 161 and gist("") == ""
    assert gist("**Here's the news:**\n\n- A bridge opens. More.") == "A bridge opens." and gist("Just this:") == "Just this:", "words that only announce an answer aren't its gist"
    assert gist("Bots see almost no content [words [0,190], headings [0,14]] on this page. More.") == "Bots see almost no content on this page."
    pointer = [l for l in (VAULT / "Memories.md").read_text(encoding="utf-8").splitlines() if l.startswith("- ")]
    assert any(f"[[{note.stem}]]: garbacircle.in has a serious crawl problem" in l and l.endswith("(task:TASK-1) #research") for l in pointer), pointer
    assert any("blank" in h["text"] for h in search("garbacircle blank")), "the bullets of a kept report are found too"
    keep("preference", "I prefer short answers", "", source="message 7")
    ctx = context("garbacircle seo", ["opened the Monday project"])
    _n = VAULT / "Notes.md"
    _was = _n.read_bytes() if _n.exists() else None
    for _t in ("my wifi password is Kite7-Lamp3", "my locker code is 4821", "my sister likes tea"):
        remember("fact", _t, source="message 8")
    _c = context("how do I change the wifi password of a router, a locker code, and tea for my sister")
    assert "likes tea" in _c and not re.search("Kite7|4821", _c), ("a kept password goes to no model", _c)
    assert [i["text"] for q in ("what's my locker code", "do you remember my wifi password", "show me my wifi password") for i in told(q)] == ["my locker code is 4821", *["my wifi password is Kite7-Lamp3"] * 2], "and they get it back"
    assert whole("my locker code", "my locker code is 4821") and not whole("my code", "my locker code is 4821")
    _n.write_bytes(_was) if _was else _n.unlink()
    assert "Preference: " in ctx and "I prefer short answers" in ctx and "Right now: opened the Monday project" in ctx and "garbacircle" in ctx, ctx
    assert len(ctx) < CONTEXT_CHARS + 300 and "garbacircle" not in context("unrelated words here"), "only what the question shares words with"
    class _NoDB:
        def all(self, *a):
            return []
    by_label = {n["label"]: n["type"] for n in graph(_NoDB())["nodes"]}
    assert by_label.get(note.stem) == "research" and by_label.get("Memories") == "note", by_label  # Memories.md links to it first; it is still a research node
    (VAULT / "Preferences.md").unlink()
    (VAULT / "Memories.md").unlink()
    assert context("nothing matches") == "", "no memory, no block"
    # graph() matched key guarantee
    class _NoDB:
        def all(self, *a, **kw): return []
        def one(self, *a, **kw): return None

    _g = graph(_NoDB())
    assert "matched" in _g, "matched key must always be present without focus"
    assert _g["matched"] is None or _g["matched"] == 0
    _gf = graph(_NoDB(), focus="jev")
    assert "matched" in _gf, "matched key must be present with focus"
    print("graph matched-key self-check: OK")
    # seed_system_note self-check
    import tempfile as _tempfile, pathlib as _pathlib, shutil as _shutil
    _sv = _pathlib.Path(_tempfile.mkdtemp())
    _orig = VAULT
    try:
        VAULT = _sv  # noqa: F811 — redirect writes to the temp vault
        seed_system_note({"chat_model": "claude", "tts_provider": "browser", "default_coder": "claude_code"},
                         [{"name": "MyProject", "path": "/x"}],
                         [{"name": "Codex", "kind": "coding agent", "installed": True}])
        _c = (_sv / "System.md").read_text(encoding="utf-8")
        assert "MyProject" in _c, "project missing from System.md"
        assert "Codex" in _c, "agent missing from System.md"
        assert "claude" in _c, "non-default chat_model missing"
        assert "tts_provider" not in _c, "default tts_provider must NOT appear"
        assert "claude_code" not in _c, "default coding agent must NOT appear"
        # idempotent: second call overwrites, not appends
        seed_system_note({"chat_model": "claude"}, [], [])
        _c2 = (_sv / "System.md").read_text(encoding="utf-8")
        assert _c2.count("# System") == 1, "overwrite not append"
        print("seed_system_note self-check: OK")
    finally:
        VAULT = _orig  # noqa: F811
        _shutil.rmtree(_sv, ignore_errors=True)
    # the owner inspects, corrects and forgets: a forgotten line leaves every search but is never deleted
    _sv = _pathlib.Path(_tempfile.mkdtemp())
    try:
        VAULT = _sv  # noqa: F811
        remember("decision", "Use FastAPI for the backend")
        remember("preference", "Dark mode everywhere", source="message 3")
        rows = items()
        assert [r["text"] for r in rows][:2] in (["Dark mode everywhere (message 3)", "Use FastAPI for the backend"],
                                                 ["Use FastAPI for the backend", "Dark mode everywhere (message 3)"]), rows
        dec = next(r for r in rows if r["kind"] == "decision")
        assert dec["note"] == "Decisions" and not dec["stale"] and items(now=dec["at"] + (STALE_DAYS + 1) * 86400)[0]["stale"]
        swap, os.replace = os.replace, lambda *a: (_ for _ in ()).throw(OSError("the disk is full"))
        kept_ = (_sv / "Decisions.md").read_bytes()
        try:  # a change that can't be written leaves the note as it was (2026-12-23: it was written in place, half of it at a power cut)
            for change in (lambda: correct(dec["id"], "x"), lambda: forget(dec["id"])):
                try:
                    change()
                    raise AssertionError("a failed write must say so")
                except OSError:
                    assert (_sv / "Decisions.md").read_bytes() == kept_
        finally:
            os.replace = swap
        (_sv / FORGOTTEN).unlink(missing_ok=True)
        new = correct(dec["id"], "Use FastAPI and SQLite for the backend")
        assert any("SQLite" in r["text"] and "corrected" in r["text"] for r in items()) and new["id"] != dec["id"]
        try:
            forget(dec["id"])
            raise AssertionError("an id from before the correction still matched")
        except KeyError:
            pass
        remember("decision", "The other invoices go out on Friday")
        assert not search("what is the time and can you tell me about that"), "words any question has pick no private note for a cloud AI (2026-12-23)"
        assert not search("what's all this and can you see the other things out there"), "nor do the ordinary words beside them (2026-12-24)"
        assert not search("start the oven") and [h["text"] for h in search("which day do invoices go out")][0].count("Friday") == 1, search("start the oven")
        remember("preference", "Start the smart meter reading at noon")
        assert not search("art") and search("meters") == [] and search("read meter"), "a word counts whole or from its start, never inside another one"
        (_sv / "Old.md").write_text("- 2020-01-01 10:00 · The backend is Flask #decision\n", encoding="utf-8")
        (_sv / "Zed.md").write_text("- 2030-01-01 10:00 · The backend is Go #decision\n", encoding="utf-8")
        assert [h["text"][:4] for h in search("backend")][0::2] == ["2030", "2020"], ("as many words each: the newest first", search("backend"))
        for gone_ in ("The other invoices", "Start the smart"):
            forget(next(r["id"] for r in items() if gone_ in r["text"]))
        (_sv / "Old.md").unlink()
        (_sv / "Zed.md").unlink()
        forget(new["id"])
        assert not search("FastAPI") and len(items()) == 1, "a forgotten line is never searched"
        assert "FastAPI and SQLite" in (_sv / FORGOTTEN).read_text(encoding="utf-8"), "…but it is kept, not deleted"
        remember("fact", "my sister's birthday is on 4 March", source="message 12"), remember("fact", "my wife is called Ana"), remember("fact", "my brother's birthday is on 9 May")
        says_ = lambda q: [i["text"] for i in told(q)]  # noqa: E731
        assert says_("when is my sister's birthday") == ["my sister's birthday is on 4 March"] and says_("what's my wife's name?") == ["my wife is called Ana"] and not says_("when is my mother's birthday") and not says_("what is my name")
        assert classify("Monday, please call me Ravi from now on") == ("preference", "call me Ravi") and classify("call me Asha Rao") == ("preference", "call me Asha Rao") and classify("from now on call me Ravi") == ("preference", "call me Ravi")
        for x in ("call me back", "call me later", "call me a taxi", "call me when it's done", "call me tomorrow", "call me on WhatsApp", "call me Ravi tomorrow", "don't call me Ravi", "call me maybe", "call me at 5", "call me", "what do you call me", "call me if anything breaks", "call mom"):
            assert classify(x) is None, x
        assert told_date("my sister's birthday is on 4 March") == ("4 March", None) and told_date("my birthday is March 4th, 1990") == ("March 4th", 1990) and told_date("my birthday is 4 March 1990") == ("4 March", 1990) and told_date("my birthday falls on the 4th of March")[0] == "4th of March" and not told_date("my wife is called Ana") and not told_date("my birthday is 4/3")
        assert remember("preference", "call me Ravi") and says_("what's my name") == ["call me Ravi"] and not says_("what's my brother's name")
        assert remember("fact", "my name is Kiran") and says_("what's my name") == ["my name is Kiran"]
        assert not says_("my birthday") and len(near("my birthday")) == 2 and forget(told("my wife's name")[0]["id"]) and not says_("what is my wife called"), (says_("my birthday"), near("my birthday"))  # (another's is no answer, 2026-12-31)
        for x_ in ("I am allergic to peanuts and milk", "I am allergic to penicillin", "the client wants every email in Hindi", "my aunt was born on 2 June"):
            remember("fact", x_)
        assert says_("what am I allergic to") == ["I am allergic to penicillin", "I am allergic to peanuts and milk"] or set(says_("what am I allergic to")) == {"I am allergic to penicillin", "I am allergic to peanuts and milk"}, says_("what am I allergic to")
        assert not says_("what's my brother's name") and near("when is my aunt's birthday") == ["my aunt was born on 2 June"], "his birthday is not his name"
        assert not whole("my email", "the client wants every email in Hindi") and not whole("I am allergic to peanuts", "I am allergic to peanuts and milk") and whole("my brother's birthday", "my brother's birthday is on 9 May") \
            and whole("my address", "my address is 4 Lamp Lane") and not whole("my brother's name", "my brother's birthday is on 9 May") and whole("I am allergic to penicillin", "I am allergic to penicillin") and whole("my cat Miso", "my cat is called Miso") and whole("my wife's name", "my wife is called Ana")
        print("memory controls self-check: OK")
    finally:
        VAULT = _orig  # noqa: F811
        _shutil.rmtree(_sv, ignore_errors=True)
    print("memory self-check: OK")
