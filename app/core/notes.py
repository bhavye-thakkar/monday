"""Monday's notes (2026-11-03, the owner's brief "Notch: Complete Notes Experience"): the notes the owner writes in the notch and the ones
Monday makes or extends for them ("create a note about today's meeting", "add this point to my project notes", "turn these points into a
checklist", "continue the previous note", "find the note where I mentioned …"), in the one database (`notes`, db migration 14).

A note's `body` is Markdown as the notch's editor writes it (core/qtnotes.py; GitHub's dialect: `- [ ]` checklists nested by four spaces,
headings, lists, code fences, `---`, links; `<u>…</u>` and `<span style="background-color:#…">…</span>` for underline and highlight,
which Markdown has no sign for). `text` is the words alone (text_of), kept beside it for search, snippets and a model. Nothing here
needs Qt: Core edits a note as text (append_md, to_checklist; todo_count for a list row's "2/5 done"), the notch turns the Markdown into
its document and back.

Deleting is soft (`deleted_at`: Undo in the notch puts it back; ponytail: nothing purges the deleted ones yet, add a sweep when they
weigh anything); archiving keeps a note out of the list until asked for. Search is SQL LIKE over the title and the words (ponytail: FTS5
when the notes outgrow it). Self-check: python -m core.notes
"""
import re
import time
import uuid

ID_CHARS = 12
TITLE_MAX = 200
TAGS_MAX = 20          # tags on one note, each TAG_MAX characters
TAG_MAX = 40
FOLDER_MAX = 60
SNIPPET = 140          # a list row's second line
LIST_MAX = 500         # rows a listing returns at most
FIND_MAX = 5           # "find the note about …": the best matches named
CHECK_INDENT = "    "  # a nested checklist item: four spaces (CommonMark reads them under "- " and "1. " alike)
_FENCE = re.compile(r"^\s*```")
_RULE = re.compile(r"^(?:-\s*){3,}$|^(?:\*\s*){3,}$|^(?:_\s*){3,}$")
_ITEM = re.compile(r"^(?P<indent>\s*)(?P<mark>[-*+]|\d+[.)])\s+(?:\[(?P<box>[ xX])\]\s+)?(?P<text>.*)$")
_HEAD = re.compile(r"^(#{1,6})\s+(.*)$")
_TAG = re.compile(r"<[^>]+>")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_ESC = re.compile(r"\\([\\`*_{}\[\]()#+\-.!<>|~])")


def new_id():
    return uuid.uuid4().hex[:ID_CHARS]


# -- the words of a note (no Qt) ----------------------------------------------------------------------------------------------------------
def text_of(md):
    """The words alone, one line per block: fences, markers, checkboxes, tags, links' addresses and emphasis signs gone."""
    out, fence = [], False
    for ln in str(md or "").splitlines():
        if _FENCE.match(ln):
            fence = not fence
            continue
        if fence:
            out.append(ln.rstrip())
            continue
        s = ln.strip()
        if not s:
            out.append("")
            continue
        if _RULE.match(s):
            continue
        m = _ITEM.match(ln)
        if m:
            s = m["text"].strip()
        m = _HEAD.match(s)
        if m:
            s = m.group(2).strip()
        s = re.sub(r"^(?:>\s?)+", "", s)
        s = _TAG.sub("", s)
        s = _LINK.sub(r"\1", s)
        s = re.sub(r"\*\*|__|~~|`", "", s)
        s = re.sub(r"(?<![\w\\])[*_](?=\S)(.{1,300}?)(?<=\S)[*_](?!\w)", r"\1", s)  # ponytail: 300 characters at most (to the line's end, a pasted line of JSON with many "_id" took seconds)
        s = _ESC.sub(r"\1", s)
        out.append(s.strip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def title_of(md, fallback="Untitled"):
    """A note's own title when it has none: its first heading, else its first line of words (cut to 80), else the fallback."""
    for ln in str(md or "").splitlines():
        m = _HEAD.match(ln.strip())
        if m and m.group(2).strip():
            return text_of(m.group(2))[:80] or fallback
    t = text_of(md)
    first = next((x.strip() for x in t.splitlines() if x.strip()), "")
    return (first[:79].rstrip() + "…" if len(first) > 80 else first) or fallback


def snippet(text, title="", n=SNIPPET):
    """A row's second line: the words after the title line, on one line, cut at n."""
    lines = [x.strip() for x in str(text or "").splitlines() if x.strip()]
    if lines and title and lines[0].strip() == title.strip():
        lines = lines[1:]
    s = re.sub(r"\s+", " ", " · ".join(lines)).strip()
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def append_md(body, text):
    """`text` (Markdown or plain lines) at the end of `body`: its own block, or the next items of the list the body ends in (a line added to
    a checklist becomes an item of it)."""
    body, text = str(body or "").rstrip(), str(text or "").strip()
    if not text:
        return body + ("\n" if body else "")
    last = next((ln for ln in reversed(body.splitlines()) if ln.strip()), "")
    tail = _ITEM.match(last)
    if tail and not _FENCE.match(last):
        box = "[ ] " if tail["box"] is not None else ""
        lines = [ln if _ITEM.match(ln) or not ln.strip() else f"- {box}{ln.strip()}" for ln in text.splitlines()]
        return body + "\n" + "\n".join(lines) + "\n"
    return (body + "\n\n" if body else "") + text + "\n"


def boxes(md):
    """A checklist's items: [(line number, words, done)]."""
    found = ((i, _ITEM.match(ln)) for i, ln in enumerate(str(md or "").splitlines()))
    return [(i, m["text"].strip(), m["box"] in "xX") for i, m in found if m and m["box"] is not None]


def on_list(md, words, done=False):
    """The owner's list with each of `words` open (added when it isn't there yet) or, done, ticked off. -> (the text, the items that changed)"""
    md, did = str(md or ""), []
    for w in words:
        rows = boxes(md)
        hit = next((r for r in rows if r[1].lower() == w.lower()), None) or \
            next((r for r in rows if done and not r[2] and re.search(rf"(?<!\w){re.escape(w)}(?!\w)", r[1], re.I)), None)  # ("milk": "2 l of milk")
        if hit and hit[2] != done:
            lines = md.splitlines()
            lines[hit[0]] = re.sub(r"\[[ xX]\]", "[x]" if done else "[ ]", lines[hit[0]], count=1)
            md = "\n".join(lines) + "\n"
        elif not hit and not done:
            md = append_md(md, f"- [ ] {w}")
        else:
            continue
        did.append(hit[1] if hit else w)
    return md, did


def in_order(md):
    """The list with its items from A to Z, those ticked off after the open ones; every other line stays where it is. None: items under items, whose order says what belongs to what."""
    lines, rows = str(md or "").splitlines(), boxes(md)
    if any(_ITEM.match(lines[i])["indent"] for i, *_ in rows):
        return None
    was = list(lines)
    for (i, *_), (j, *_) in zip(rows, sorted(rows, key=lambda r: (r[2], r[1].lower()))):
        lines[i] = was[j]
    return "\n".join(lines) + "\n"


def reword(md, pairs):
    """One open item of a list said anew. `pairs`: each way to read "go to the bank to go to the post office" as (what is there, what it becomes); the item called exactly so comes first, then
    the longest words found in one. -> (the text, the item as it was, as it is now), or (md, None, None)."""
    rows = [r for r in boxes(md) if not r[2]]
    for old, new in sorted(pairs, key=lambda p: (all(r[1].lower() != p[0].lower() for r in rows), -len(p[0]))):
        for i, was, _ in sorted(rows, key=lambda r: r[1].lower() != old.lower()):
            now = re.sub(rf"(?<!\w){re.escape(old)}(?!\w)", lambda _: new, was, count=1, flags=re.I)
            if now != was:
                lines = md.splitlines()
                head, _, tail = lines[i].rpartition(was)
                lines[i] = head + now + tail
                return "\n".join(lines) + "\n", was, now
    return md, None, None


def is_on(md, words):
    """(the words that are open on a list as they stand there, those that are ticked off, those that aren't on it)"""
    rows, open_, off, no = boxes(md), [], [], []
    for w in words:
        hits = [r for r in rows if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", r[1], re.I)]
        live = next((r for r in hits if not r[2]), None)
        (open_ if live else off if hits else no).append(live[1] if live else hits[0][1] if hits else w)
    return open_, off, no


def todo_count(md):
    """The checklist boxes of a note: {"done", "total"}, or None without any (a list row's "2/5 done"; fences left out)."""
    done = total = 0
    fence = False
    for ln in str(md or "").splitlines():
        if _FENCE.match(ln):
            fence = not fence
            continue
        m = None if fence else _ITEM.match(ln)
        if m and m["box"] is not None:
            total += 1
            done += m["box"] in "xX"
    return {"done": done, "total": total} if total else None


def to_checklist(md):
    """Every line of words as a checklist item: a bullet or a numbered item keeps its nesting, a checklist item stays as it is, a plain line
    becomes an item; headings, fences, rules and blank lines are left alone."""
    out, fence = [], False
    for ln in str(md or "").splitlines():
        if _FENCE.match(ln):
            fence = not fence
            out.append(ln)
            continue
        s = ln.strip()
        if fence or not s or _RULE.match(s) or _HEAD.match(s):
            out.append(ln)
            continue
        m = _ITEM.match(ln)
        if m:
            if m["box"] is not None:
                out.append(ln)
            else:
                depth = len(m["indent"].replace("\t", CHECK_INDENT)) // 2
                out.append(f"{CHECK_INDENT * (depth // 2) if depth >= 2 else ''}- [ ] {m['text']}")
            continue
        out.append(f"- [ ] {re.sub(r'^(?:>\\s?)+', '', s)}")
    return "\n".join(out) + ("\n" if out else "")


def from_checklist(md):
    """Checklist items back to plain bullets (the box gone, the nesting kept)."""
    out = []
    for ln in str(md or "").splitlines():
        m = _ITEM.match(ln)
        out.append(f"{m['indent']}- {m['text']}" if m and m["box"] is not None else ln)
    return "\n".join(out) + ("\n" if out else "")


def has_checklist(md):
    return any(m and m["box"] is not None for m in (_ITEM.match(ln) for ln in str(md or "").splitlines()))


# -- the rows -----------------------------------------------------------------------------------------------------------------------------
def _title(t):
    return re.sub(r"\s+", " ", str(t or "")).strip()[:TITLE_MAX]


def _tags(tags):
    seen, out = set(), []
    for t in tags or []:
        t = re.sub(r"\s+", " ", str(t or "")).strip().lstrip("#")[:TAG_MAX]
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out[:TAGS_MAX]


def _folder(f):
    f = re.sub(r"\s+", " ", str(f or "")).strip()[:FOLDER_MAX]
    return f or None


def _row(r):
    if r is None:
        raise KeyError("No such note.")
    r["pinned"] = bool(r.get("pinned"))
    r["archived"] = r.get("archived_at") is not None
    r["deleted"] = r.get("deleted_at") is not None
    if not isinstance(r.get("tags"), list):
        r["tags"] = []
    return r


def get(db, nid):
    return _row(db.one("SELECT * FROM notes WHERE id=?", str(nid or "")))


def create(db, title="", body="", tags=(), folder=None, source="desktop", pinned=False):
    nid, now, body = new_id(), time.time(), str(body or "")
    db.insert("notes", id=nid, title=_title(title), body=body, text=text_of(body), tags=_tags(tags), folder=_folder(folder),
              pinned=int(bool(pinned)), created_at=now, updated_at=now, source=source)
    return get(db, nid)


FIELDS = ("title", "body", "tags", "folder", "pinned", "archived")


def update(db, nid, fields):
    """Only the fields given change. Writing the title or the body is an edit (updated_at moves); pinning, archiving, a folder or tags
    only mark the note. -> the row."""
    r = get(db, nid)
    bad = [k for k in fields if k not in FIELDS]
    if bad:
        raise ValueError(f"A note has no {', '.join(bad)}.")
    cols = {}
    if "title" in fields:
        cols["title"] = _title(fields["title"])
    if "body" in fields:
        cols["body"] = str(fields["body"] or "")
        cols["text"] = text_of(cols["body"])
    if "tags" in fields:
        cols["tags"] = _tags(fields["tags"])
    if "folder" in fields:
        cols["folder"] = _folder(fields["folder"])
    if "pinned" in fields:
        cols["pinned"] = int(bool(fields["pinned"]))
    if "archived" in fields:
        cols["archived_at"] = time.time() if fields["archived"] else None
    if "title" in cols or "body" in cols:
        cols["updated_at"] = time.time()
    if cols:
        db.update("notes", "id", r["id"], **cols)
    return get(db, nid)


def delete(db, nid):
    r = get(db, nid)
    db.update("notes", "id", r["id"], deleted_at=time.time())
    return get(db, nid)


def restore(db, nid):
    r = get(db, nid)
    db.update("notes", "id", r["id"], deleted_at=None, archived_at=None)
    return get(db, nid)


def duplicate(db, nid):
    r = get(db, nid)
    return create(db, (r["title"] or title_of(r["body"])) + " (copy)", r["body"], r["tags"], r["folder"], r.get("source") or "desktop")


def append(db, nid, text, source=None):
    r = get(db, nid)
    return update(db, nid, {"body": append_md(r["body"], text)})


def checklist(db, nid, on=True):
    r = get(db, nid)
    return update(db, nid, {"body": to_checklist(r["body"]) if on else from_checklist(r["body"])})


def list_(db, q=None, archived=False, folder=None, tag=None, limit=LIST_MAX):
    """The rows without their bodies, pinned first then the latest edited: the live ones (archived False), the archived ones (True), or
    every note that isn't deleted (None). q: words in the title or the text, case-insensitively; tag: one tag."""
    sql, args = "SELECT id, title, text, body, tags, folder, pinned, archived_at, created_at, updated_at, source FROM notes WHERE deleted_at IS NULL", []
    if archived is not None:
        sql += " AND archived_at IS " + ("NOT NULL" if archived else "NULL")
    if folder:
        sql += " AND folder=?"
        args.append(folder)
    if tag:
        sql += " AND tags LIKE ?"
        args.append(f'%"{_tags([tag])[0] if _tags([tag]) else tag}"%')
    words = [w for w in re.split(r"\s+", str(q or "").strip()) if w]
    for w in words:
        sql += " AND (title LIKE ? OR text LIKE ?)"
        args += [f"%{w}%", f"%{w}%"]
    sql += " ORDER BY pinned DESC, updated_at DESC LIMIT ?"
    args.append(max(1, min(int(limit or LIST_MAX), LIST_MAX)))
    out = []
    for r in db.all(sql, *args):
        r = _row(r)
        r["todo"] = todo_count(r.pop("body", ""))
        t = r.pop("text") or ""
        hit = next((x.strip() for x in t.splitlines() if words and all(w.lower() in x.lower() for w in words[:1])), "")
        r["snippet"] = snippet(hit or t, "" if hit else r["title"])
        r["empty"] = not (r["title"] or t.strip())
        out.append(r)
    return out


def find(db, q, limit=FIND_MAX):
    """The notes a request means by its words ("the note about the Harness architecture"): every note that isn't deleted, title hits first.
    The little words say nothing ("the plumber" is found in "Plumber: ring after six"), and a plural finds the one ("taxes": "tax")."""
    from .memory import COMMON
    words = [w.lower().strip(".,?!'\"“”") for w in re.split(r"\s+", str(q or "").strip())]
    words = [w for w in words if w and w not in COMMON] or [w for w in words if w]
    rows = list_(db, " ".join(words), archived=None, limit=LIST_MAX)
    if not rows and any(len(w) > 4 and w.endswith("s") for w in words):
        rows = list_(db, " ".join(re.sub(r"(?<=\w{3})(?:es|s)$", "", w) for w in words), archived=None, limit=LIST_MAX)
    score = lambda r: (sum(w in (r["title"] or "").lower() for w in words), r["pinned"], r["updated_at"])  # noqa: E731
    return sorted(rows, key=score, reverse=True)[:limit]


def titled(db, q):
    """The notes called `q`, else those with all its words in their title: only what is surely meant may be opened or deleted by its name (2027-01-01)."""
    words = lambda x: re.findall(r"\w+", str(x or "").casefold())  # noqa: E731
    said, rows = words(q), list_(db, archived=None, limit=LIST_MAX)
    return said and ([r for r in rows if words(r["title"]) == said] or [r for r in rows if set(said) <= set(words(r["title"]))]) or []


def of_day(db, day, now=None, limit=FIND_MAX):
    """The notes made or changed on that day ("yesterday", "monday": the last one, "this week", "last month"), newest first."""
    from datetime import datetime, timedelta
    t0 = datetime.fromtimestamp(now or time.time()).replace(hour=0, minute=0, second=0, microsecond=0)
    if day.endswith("week"):
        a = t0 - timedelta(days=t0.weekday() + (7 if day.startswith("last") else 0)); b = a + timedelta(days=7)
    elif day.endswith("month"):
        b = (t0.replace(day=1) + timedelta(days=32)).replace(day=1); a = t0.replace(day=1)
        if day.startswith("last"):
            a, b = (a - timedelta(days=1)).replace(day=1), a
    else:
        names = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
        a = t0 - timedelta(days=0 if day == "today" else 1 if day == "yesterday" else (t0.weekday() - names.index(day)) % 7); b = a + timedelta(days=1)
    a, b = a.timestamp(), b.timestamp()
    return sorted((r for r in list_(db, archived=None, limit=LIST_MAX) if a <= r["created_at"] < b or a <= r["updated_at"] < b), key=lambda r: r["updated_at"], reverse=True)[:limit]


def last(db):
    """The note last edited (the one "the previous note" or "my note" means when nothing names one), or None."""
    r = db.one("SELECT * FROM notes WHERE deleted_at IS NULL ORDER BY updated_at DESC LIMIT 1")
    return _row(r) if r else None


def last_deleted(db):
    """The note deleted last, or None."""
    r = db.one("SELECT * FROM notes WHERE deleted_at IS NOT NULL ORDER BY deleted_at DESC LIMIT 1")
    return _row(r) if r else None


def resolve(db, query=None, note_id=None, last_id=None):
    """The note a request is about: the one named by id (the context engine's pick), else the best match for its words, else the one Monday
    last touched (last_id, the `notes_last` setting), else the one last edited. None when there is none."""
    if note_id:
        try:
            r = get(db, note_id)
            if not r["deleted"]:
                return r
        except KeyError:
            pass
    if query:
        hits = find(db, query, 1)
        return hits[0] if hits else None
    if last_id:
        try:
            r = get(db, last_id)
            if not r["deleted"]:
                return r
        except KeyError:
            pass
    return last(db)


def meta(db):
    """The folders and tags in use (for the notch's filter menu), and how many notes are live, archived and deleted."""
    rows = db.all("SELECT folder, tags, archived_at, deleted_at FROM notes")
    folders, tags = set(), {}
    live = archived = deleted = 0
    for r in rows:
        if r.get("deleted_at") is not None:
            deleted += 1
            continue
        archived += r.get("archived_at") is not None
        live += r.get("archived_at") is None
        if r.get("folder"):
            folders.add(r["folder"])
        for t in r.get("tags") or []:
            tags[t] = tags.get(t, 0) + 1
    return {"folders": sorted(folders, key=str.lower), "tags": [t for t, _n in sorted(tags.items(), key=lambda kv: (-kv[1], kv[0].lower()))],
            "counts": {"live": live, "archived": archived, "deleted": deleted}}


def words_for(rows, q=None):
    """What Monday says about the notes it found."""
    if not rows:
        return f"I found no note about {q}." if q else "You have no notes yet."
    names = [f"“{r['title'] or 'Untitled'}”" for r in rows[:FIND_MAX]]
    if len(rows) == 1:
        return f"Found it: {names[0]}."
    return f"{len(rows)} notes" + (f" about {q}" if q else "") + ": " + ", ".join(names) + ("…" if len(rows) > FIND_MAX else ".")


if __name__ == "__main__":  # python -m core.notes: the rows on a temporary database, and the Markdown helpers
    import tempfile
    from pathlib import Path
    from .db import DB

    from datetime import datetime as _dt
    with tempfile.TemporaryDirectory() as _d:  # by its name (2027-01-01)
        _db = DB(Path(_d) / "n.db")
        _a, _b, _c = (create(_db, t, "roses")["id"] for t in ("Garden ideas", "Garden ideas for May", "Trip"))
        assert [r["id"] for r in titled(_db, "garden ideas")] == [_a] and {r["id"] for r in titled(_db, "ideas garden")} == {_a, _b} and [r["id"] for r in titled(_db, "garden may")] == [_b]
        assert titled(_db, "roses") == titled(_db, "garden shed") == titled(_db, " ?") == [], "its name, not what stands in it"
        delete(_db, _a)
        assert {r["id"] for r in titled(_db, "garden ideas")} == {_b}
        _db.c.close()
    with tempfile.TemporaryDirectory() as _d:  # notes of a day (2026-12-26 is a Saturday)
        _db = DB(Path(_d) / "n.db")
        _at = lambda *x: _dt(2026, *x).timestamp()  # noqa: E731
        for _t, _w in (("sat", _at(12, 26, 9)), ("fri", _at(12, 25, 23, 59)), ("mon", _at(12, 21, 0)), ("sunday before", _at(12, 20, 23)), ("november", _at(11, 30, 12))):
            _db.update("notes", "id", create(_db, _t, "x")["id"], created_at=_w, updated_at=_w)
        for _day, _want in (("today", ["sat"]), ("yesterday", ["fri"]), ("friday", ["fri"]), ("saturday", ["sat"]), ("sunday", ["sunday before"]), ("this week", ["sat", "fri", "mon"]), ("last week", ["sunday before"]),
                            ("this month", ["sat", "fri", "mon", "sunday before"]), ("last month", ["november"]), ("tuesday", [])):
            assert [r["title"] for r in of_day(_db, _day, _at(12, 26, 12))] == _want, (_day, [r["title"] for r in of_day(_db, _day, _at(12, 26, 12))])
        _db.c.close()
    md = "# Meeting\n\nPlain **bold** and <u>under</u> [a link](https://x.y) `code`.\n\n- [ ] one\n    - [x] nested\n- two\n\n```py\nprint(1)\n```\n\n---\n\n> quoted\n"
    t0 = time.process_time()
    assert text_of("some *words* and _more_ " + '{"_id":"5f1a","name":"x"},' * 4000).startswith("some words and more {") and time.process_time() - t0 < 2, "a long pasted line costs no time"
    assert text_of(md) == "Meeting\n\nPlain bold and under a link code.\n\none\nnested\ntwo\n\nprint(1)\n\nquoted", repr(text_of(md))
    assert title_of(md) == "Meeting" and title_of("just words\nmore") == "just words" and title_of("") == "Untitled"
    assert title_of("x" * 100).endswith("…") and len(title_of("x" * 100)) == 80
    assert snippet("Meeting\nPlain bold\nmore", "Meeting") == "Plain bold · more"
    assert todo_count("- [ ] a\n- [x] b\n    - [X] c\n- d\n```\n- [ ] e\n```\n1. [ ] f") == {"done": 2, "total": 4} and todo_count("- a\nb") is None
    assert append_md("a", "b") == "a\n\nb\n" and append_md("", "b") == "b\n" and append_md("a\n", "") == "a\n"
    assert append_md("- [ ] one\n", "two\n- [x] three") == "- [ ] one\n- [ ] two\n- [x] three\n", repr(append_md("- [ ] one\n", "two\n- [x] three"))
    assert append_md("- a\n", "b") == "- a\n- b\n", "a line added after a list joins it"
    cl = to_checklist("# Head\n\nfirst\n- second\n    - third\n- [x] done\n1. num\n")
    assert cl == "# Head\n\n- [ ] first\n- [ ] second\n    - [ ] third\n- [x] done\n- [ ] num\n", repr(cl)
    assert from_checklist(cl) == "# Head\n\n- first\n- second\n    - third\n- done\n- num\n", repr(from_checklist(cl))
    assert has_checklist(cl) and not has_checklist("- plain\n")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:  # (Windows: the database file stays open until the end)
        db = DB(Path(d) / "t.db")
        a = create(db, "Project notes", "- first point\n", ["work"], "Projects", "desktop")
        b = create(db, "", "# Harness architecture\n\nJev decides, the harness runs.\n", [], None, "monday")
        assert a["id"] != b["id"] and len(a["id"]) == ID_CHARS and a["tags"] == ["work"] and a["folder"] == "Projects" and not a["pinned"]
        rows = list_(db)
        assert [r["id"] for r in rows] == [b["id"], a["id"]] and rows[1]["snippet"] == "first point" and "body" not in rows[0], rows
        assert [r["id"] for r in find(db, "harness architecture")] == [b["id"]] and find(db, "nothing here") == []
        assert [r["id"] for r in list_(db, "point")] == [a["id"]] and [r["id"] for r in list_(db, tag="work")] == [a["id"]]
        assert [r["id"] for r in list_(db, folder="Projects")] == [a["id"]]
        update(db, a["id"], {"pinned": True})
        assert [r["id"] for r in list_(db)] == [a["id"], b["id"]], "pinned first"
        assert get(db, a["id"])["updated_at"] == a["updated_at"], "pinning isn't an edit"
        a2 = append(db, a["id"], "- second point")
        assert a2["body"] == "- first point\n- second point\n" and a2["updated_at"] > a["updated_at"] and "second point" in a2["text"]
        a3 = checklist(db, a["id"])
        assert a3["body"] == "- [ ] first point\n- [ ] second point\n", repr(a3["body"])
        assert checklist(db, a["id"], on=False)["body"] == "- first point\n- second point\n"
        assert resolve(db, "harness")["id"] == b["id"] and resolve(db, None, None, a["id"])["id"] == a["id"] and resolve(db)["id"] == a["id"]
        assert resolve(db, note_id=b["id"])["id"] == b["id"] and resolve(db, note_id="nope")["id"] == a["id"]
        update(db, b["id"], {"archived": True})
        assert [r["id"] for r in list_(db)] == [a["id"]] and [r["id"] for r in list_(db, archived=True)] == [b["id"]]
        assert find(db, "harness")[0]["id"] == b["id"], "an archived note is still found by its words"
        c = duplicate(db, a["id"])
        assert c["title"] == "Project notes (copy)" and c["body"] == get(db, a["id"])["body"] and c["id"] != a["id"]
        delete(db, c["id"])
        assert all(r["id"] != c["id"] for r in list_(db, archived=None)) and get(db, c["id"])["deleted"]
        assert restore(db, c["id"])["deleted"] is False and any(r["id"] == c["id"] for r in list_(db))
        m = meta(db)
        assert m["folders"] == ["Projects"] and m["tags"] == ["work"] and m["counts"] == {"live": 2, "archived": 1, "deleted": 0}, m
        try:
            update(db, a["id"], {"nope": 1})
            raise AssertionError("an unknown field is refused")
        except ValueError:
            pass
        try:
            get(db, "missing")
            raise AssertionError("a missing note raises KeyError")
        except KeyError:
            pass
        _md, _did = on_list("", ["milk", "2 l of juice"])
        assert _md == "- [ ] milk\n- [ ] 2 l of juice\n" and _did == ["milk", "2 l of juice"], repr(_md)
        assert on_list(_md, ["Milk"]) == (_md, []) and on_list(_md, ["juice", "bread"], done=True) == ("- [ ] milk\n- [x] 2 l of juice\n", ["2 l of juice"])
        assert in_order("Shop\n- [ ] tea\n- [x] bread\n- [ ] Eggs\nend\n") == "Shop\n- [ ] Eggs\n- [ ] tea\n- [x] bread\nend\n" and in_order("- [ ] b\n  - [ ] under b\n- [ ] a\n") is None
        assert on_list("- [x] milk\n", ["milk", "eggs"])[0] == "- [ ] milk\n- [ ] eggs\n", "bought before: open again, not twice there"
        assert words_for([], "x") == "I found no note about x." and words_for(list_(db)).startswith("2 notes:")
        assert words_for(find(db, "harness")) == "Found it: “Untitled”."
        p_ = create(db, title="Plumber", body="Ring after six, 40 rupees of tax")
        assert [r["id"] for r in find(db, "the plumber")] == [r["id"] for r in find(db, "my plumbers?")] == [p_["id"]] and find(db, "taxes")[0]["id"] == p_["id"] and find(db, "the electrician") == []
        assert find(db, "the")[0]["id"], "only little words: they are looked for as they are"
        db.c.close()
    print("notes self-check: OK")
