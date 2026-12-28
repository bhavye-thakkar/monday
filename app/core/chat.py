"""Monday's chat, its words (2026-10-15, the owner: "a chat interface like the earlier one"): what core/qtwindow.py's Chat page shows,
from Core's messages and events. The WinForms view that lived here was retired on 2026-10-19; these pure parts stayed:

- md_blocks / md_spans: the markdown Monday's models write, as blocks and spans to draw (headings, lists, bold, italic, code);
- plain, when, took: a message's text without markdown, a chat's time, how long a task took;
- step_lines, tests_line: a task card's latest steps and whether the code as it stands was tested (Core's line, ✓ ✗ ? !);
- SUGGESTIONS: a new chat's four commands that fill the box (nothing is sent by itself).

    python -m core.chat --check     the pure parts (markdown, the chats' times, a task's steps and tests)
"""
import re
import time

SUGGESTIONS = ("What can you do?", "Open Notepad and write a shopping list", "Play Blinding Lights on Spotify",
               "Search the web for today's news")
STATES = {  # a task's state -> (words, palette key)
    "QUEUED": ("Queued", "AZURE"), "PLANNING": ("Planning", "AZURE"), "RUNNING": ("Running", "AZURE"), "EXECUTING": ("Running", "AZURE"),
    "WAITING_FOR_PERMISSION": ("Waiting for you", "AMBER"), "VERIFYING": ("Checking", "AZURE"), "COMPLETED": ("Done", "GOOD"),
    "FAILED": ("Failed", "BAD"), "CANCELLED": ("Stopped", "GREY"), "INTERRUPTED": ("Interrupted", "AMBER")}
RUNNING = ("QUEUED", "PLANNING", "RUNNING", "EXECUTING", "WAITING_FOR_PERMISSION", "VERIFYING")
STEPS_SHOWN = 6  # a task card's latest steps (Codex's live list); the count says how many there were
STEP_MARK = {"done": "✓", "completed": "✓", "ok": "✓", "running": "●", "failed": "✗", "error": "✗", "skipped": "–"}
PLAN_SHOWN = 8   # a task card shows an agent's whole to-do (docs/adr/0029), up to this many lines, around the step it is on
PLAN_MARK = {"pending": "○", "running": "●", "done": "✓", "failed": "✗", "skipped": "–",
             "in_progress": "●", "completed": "✓", "cancelled": "–"}  # (the second row: an agent's own words for them, as its log has them: watch.plan_rows)


def plan_lines(plan, shown=PLAN_SHOWN):
    """An agent's to-do as its card lists it: (mark, label) for every item; a longer list shows `shown` around the step it is on (None: all)."""
    rows = [(PLAN_MARK.get(str(p.get("status") or "pending").lower(), "○"), str(p.get("label") or "").strip())
            for p in plan or () if isinstance(p, dict)]
    rows = [r for r in rows if r[1]]
    if shown and len(rows) > shown:
        on = next((k for k, r in enumerate(rows) if r[0] == "●"), 0)
        start = max(0, min(on - shown // 2, len(rows) - shown))
        rows = rows[start:start + shown]
    return rows


# -- the pure parts ------------------------------------------------------------------------------------------------------------------
_TABLE_RULE = re.compile(r"\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?")


def _cells(line):
    """A table row's cells ("| a | b \\| c |" -> ["a", "b | c"])."""
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip().removeprefix("|").removesuffix("|"))]


def md_blocks(text):
    """The markdown Monday's models write, as blocks: ("h", level, text) · ("li", marker, text, depth) · ("code", lang, text) ·
    ("quote", text) · ("hr",) · ("table", header, aligns, rows) · ("p", text). A paragraph keeps its line breaks; a fence left open (a reply
    cut short) is still code."""
    out, code, lang, para, table = [], None, "", [], None

    def flush():
        if para:
            out.append(("p", "\n".join(para)))
            para.clear()
    for line in (text or "").replace("\r\n", "\n").split("\n"):
        if code is not None:
            if line.strip().startswith("```"):
                out.append(("code", lang, "\n".join(code)))
                code = None
            else:
                code.append(line)
            continue
        s = line.strip()
        if table is not None:
            if "|" in s:
                table[3].append((_cells(s) + [""] * len(table[1]))[:len(table[1])])
                continue
            table = None
        if para and "|" in s and "|" in para[-1] and _TABLE_RULE.fullmatch(s) and len(_cells(s)) == len(_cells(para[-1])):  # (2026-12-20: the row over a
            head = _cells(para.pop())                                                                                     # rule is its header)
            flush()
            table = ("table", head, ["right" if c.endswith(":") and not c.startswith(":") else "center" if c.endswith(":") and c.startswith(":") else "left" for c in _cells(s)], [])
            out.append(table)
            continue
        if s.startswith("```"):
            flush()
            code, lang = [], s[3:].strip()
            continue
        m = re.match(r"(#{1,6})\s+(.*)", s)
        if m:
            flush()
            out.append(("h", len(m.group(1)), m.group(2).strip()))
            continue
        m = re.match(r"(\s*)([-*+•]|\d+[.)])\s+(.*)", line)
        if m:
            flush()
            out.append(("li", m.group(2), m.group(3).strip(), len(m.group(1).expandtabs(4)) // 2))
            continue
        if re.fullmatch(r"(?:[-*_]\s*){3,}", s):
            flush()
            out.append(("hr",))
            continue
        if s.startswith(">"):
            flush()
            out.append(("quote", s.lstrip(">").strip()))
            continue
        if not s:
            flush()
            continue
        para.append(s)
    if code is not None:
        out.append(("code", lang, "\n".join(code)))
    flush()
    return out


_SPAN = re.compile(r"""(`[^`\n]+`|\*\*[^*\n]+\*\*|__[^_\n]+__|(?<![\w*])\*[^*\s][^*\n]*\*(?!\w)|(?<!\w)_[^_\s][^_\n]*_(?!\w)|\[[^\]\n]+\]\([^)\s]+\)"""
                   r"""|(?<!\w)(?>https?://(?:[^\s()\[\]<>"'`|…]|\([^\s()]*\))+(?<![.,;:!?*_]))(?!…))""")  # (the last: a web address as it stands)


def md_spans(text):
    """A line's inline markdown as (text, style): "" plain, "b" bold, "i" italic, "code", "link" (its words; the address stays out)."""
    out = []
    for i, part in enumerate(_SPAN.split(text or "")):
        if not part:
            continue
        if i % 2 == 0:  # (between the marks: "[1] ..." is no link)
            out.append((part, ""))
        elif part.startswith("`"):
            out.append((part[1:-1], "code"))
        elif part.startswith(("**", "__")):
            out.append((part[2:-2], "b"))
        elif part.startswith(("*", "_")):
            out.append((part[1:-1], "i"))
        elif part.startswith("["):
            out.append((re.match(r"\[([^\]]+)\]", part).group(1), "link"))
        else:
            out.append((part, ""))
    return out


# Code in a reply, coloured (2026-12-20): what most languages share, read by one pattern; a word list, not a parser, so it never fails and may colour a
# word it shouldn't. ponytail: pygments if a language ever needs its own rules
_CODE = re.compile(r"""(?P<comment>(?:\#|//)[^\n]*|/\*[\s\S]*?(?:\*/|$)|<!--[\s\S]*?(?:-->|$))|(?P<string>\"""[\s\S]*?(?:\"""|$)|"(?:\\.|[^"\\\n])*"?|'(?:\\.|[^'\\\n])*'?|`(?:\\.|[^`\\])*`?)"""
                   r"""|(?P<number>\b(?:0x[0-9a-fA-F]+|\d+(?:\.\d+)?)\b)|(?P<word>[A-Za-z_]\w*)""")
_KEYWORDS = frozenset("""and as assert async await begin bool break case catch char class const continue def default del do double elif else end enum except export extends false
 False final finally float fn for foreach from func function global go if impl implements import in include int interface is lambda let long loop match mod module mut namespace new nil none
 None not null or package param pass private protected pub public raise return self static string struct super switch then this throw throws trait true True try type typeof union
 unless until use using val var void when where while with yield select insert update delete into values create table join on order by group echo fi done esac""".split())


def code_spans(text, lang=""):
    """Code as (text, kind) pieces: "keyword", "string", "comment", "number", "call" (a name before a bracket) or ""; joined they are the code."""
    if lang.lower() in ("text", "txt", "console", "output", "log", "markdown", "md") or len(text) > 60000:
        return [(text, "")]
    out, at = [], 0
    for m in _CODE.finditer(text):
        kind = m.lastgroup
        if kind == "comment" and m.group().startswith("#") and (lang.lower() in ("c", "cpp", "c++", "cs", "csharp", "css", "html", "xml", "rust", "js", "javascript", "ts", "typescript", "json")
                                                                or m.start() and text[m.start() - 1] not in " \t\n;"):
            continue  # (a colour, an include, an anchor: not a comment there)
        if kind == "comment" and m.group().startswith("//") and (lang.lower() in ("py", "python", "sh", "bash") or m.start() and text[m.start() - 1] == ":"):
            continue  # (a division, an address)
        if kind == "word":
            kind = "keyword" if m.group() in _KEYWORDS or lang.lower() == "sql" and m.group().lower() in _KEYWORDS else "call" if text[m.end():m.end() + 1] == "(" else ""
            if not kind:
                continue
        if m.start() > at:
            out.append((text[at:m.start()], ""))
        out.append((m.group(), kind))
        at = m.end()
    if at < len(text):
        out.append((text[at:], ""))
    return out or [("", "")]


def box_words(waiting=0, hearing=False, working=0, name="Monday"):
    """The chat box's hint, by what goes on (OpenMausBot's placeholder states, 2026-12-20)."""
    if waiting:
        return f"{name} is waiting for your OK above" + (f" ({waiting} of them)" if waiting > 1 else "") + ". You can still write."
    if hearing:
        return "Hearing you…"
    if working:
        return f"{name} is at work. Ask something else, or press Stop."
    return f"Ask {name} or tell it what to do. / shows the skills, @ a bot"


def web_link(url):
    """A link clicked in a reply, as the owner's browser may open it: a web address only (a reply's words are a model's, never a way
    to start a program or open a file), else None. 2026-10-16: research answers list their sources, and a click did nothing."""
    url = (url or "").strip()
    return url if re.match(r"^https?://[^\s\"'<>]+$", url, re.I) else None


def plain(text):
    """What a formatted reply says, without its markdown: what Copy puts on the clipboard."""
    lines = []
    for b in md_blocks(text):
        if b[0] == "li":
            lines.append(("  " * b[3]) + ("• " if not b[1][0].isdigit() else b[1] + " ") + "".join(t for t, _ in md_spans(b[2])))
        elif b[0] in ("p", "quote"):
            lines.append("".join(t for t, _ in md_spans(b[1])))
        elif b[0] == "h":
            lines.append("".join(t for t, _ in md_spans(b[2])))
        elif b[0] == "table":
            lines += [" | ".join("".join(t for t, _ in md_spans(c)) for c in row) for row in (b[1], *b[3])]
        elif b[0] == "code":
            lines.append(b[2])
    return "\n".join(lines)


def when(ts, now=None):
    """A chat's time as the list shows it: 14:05 today, Mon 14:05 this week, 12 Oct earlier, N/A unknown."""
    if not ts:
        return "N/A"
    now = now or time.time()
    t, n = time.localtime(ts), time.localtime(now)
    if (t.tm_year, t.tm_yday) == (n.tm_year, n.tm_yday):
        return time.strftime("%H:%M", t)
    if now - ts < 6 * 86400:
        return time.strftime("%a %H:%M", t)
    return time.strftime("%d %b", t).lstrip("0")


def personal_suggestions(todos=(), tasks=(), projects=(), n=4):
    """A new chat's suggestions from the owner's own things (the owner, 2026-10-15: "like Meta Muse": proactive, from what they mentioned
    once): an open to-do, the last task that failed, their projects; the fixed ones fill the rest. Each only fills the box."""
    out = [f"Do my to-do: {t['title']}" for t in todos if t.get("title") and not t.get("done") and not t.get("archived")][:2]
    out += [f"Try again: {t['title']}" for t in tasks if t.get("status") == "FAILED" and t.get("title")][:1]
    out += [f"Open {p['name']} in VS Code" for p in projects if p.get("name")][:1]
    return list(dict.fromkeys(out + list(SUGGESTIONS)))[:n]


STEP_NAMES = {  # an agent's tool -> what it does, in words; another one's name is said with its underscores taken out
    "get_window_state": "Read the window", "list_windows": "See which windows are open", "list_apps": "See which apps there are",
    "launch_app": "Open the app", "bring_to_front": "Bring the window to the front", "do_steps": "Work in the window", "click": "Click",
    "type_text": "Type", "set_value": "Fill in a field", "hotkey": "Press keys", "press_key": "Press a key", "todo_write": "Its plan",
    "web_fetch": "Read a web page", "firecrawl_scrape": "Read a web page", "firecrawl_search": "Search the web", "web_search": "Search the web",
    "execute_code": "Run code", "read": "Read", "grep": "Search in files", "glob": "Find files", "bash": "Run a command", "edit": "Change", "write": "Write"}
_STEP_TOOL = re.compile(r"^(mcp__[\w-]*__|Use [\w-]+ · )?([a-z]+(?:_[a-z]+)*)(?=:|$)")


def plain_step(s):
    """An agent's step as the owner reads it: "Open the app: Photos" for "mcp__computer__launch_app: Photos", and of a tool's answer what it
    did, not the ids it gives the model (2026-12-24: 900 of the last 4,000 steps showed such a name). The stored step keeps its own."""
    s = re.sub(r"(?s)\s*\(window_id .*", "", re.sub(r"(?s)<path>(.*?)</path>.*", r"\1", str(s or "")))
    m = _STEP_TOOL.match(s)
    if m and (m[2] in STEP_NAMES or m[1] or "_" in m[2]):
        name, said = STEP_NAMES.get(m[2]) or m[2].replace("_", " ").capitalize(), s[m.end():]
        s = name if re.search(r"\bpid\b|\bhwnd\b|^:\s*\[?\{|element \[\d|\bsnapshot_id=|\bUIA\b|sha256", said) else name + said  # (an answer for the model only)
        s = re.sub(r"(?s)^((?:Search in|Find) files: Found \d+ \w+).*", r"\1", s)
    return s


def why_first(error):
    """What went wrong alone, for a place with room for a line or two: a plan's error says what worked first, then "Then: " what didn't (executor.run_plan)."""
    return str(error or "").split("\nThen: ")[-1]


def asks_back(error):
    """Whether what stopped a task is a question to the owner ("Which one do you mean?"): theirs to answer, no fault. Monday's stands first, last or after
    "Then: "; one in the middle is a program's (npm's "Did you mean this?")."""
    lines = str(error or "").splitlines()
    return any(x.rstrip().endswith("?") for i, x in enumerate(lines) if i in (0, len(lines) - 1) or x.startswith("Then: "))


def writer(name):
    """The AI that wrote an answer, as the owner knows it: three models are only called "whichever" by their maker
    (2026-12-24: "default wrote this from them" under the news)."""
    return {"default": "Codex", "auto": "FreeLLMAPI", "kilo-auto/free": "Kilo (free)"}.get(str(name).removeprefix("kilo/"), name)


def written_by(meta):
    """The small line under an answer: who wrote it, and who was asked before (2026-12-24: "auto · after ['kilo/kilo-auto/free', …] didn't answer")."""
    before = list(dict.fromkeys(map(writer, meta.get("fallback_from") or ())))
    return writer(meta["model"]) + (f" · after {' and '.join(before) if len(before) < 3 else f'{len(before)} others'} didn't answer" if before else "")


def step_lines(steps):
    """A task's steps as its card lists them: (mark, label), the latest STEPS_SHOWN."""
    out = [(STEP_MARK.get((s.get("status") or "").lower(), "·"), plain_step(s.get("label") or s.get("text") or s.get("action")))
           for s in steps or () if isinstance(s, dict)]
    return [x for x in out if x[1]][-STEPS_SHOWN:]


TEST_MARK = {"passing": ("✓", "GOOD"), "failing": ("✗", "BAD"), "unclear": ("?", "AMBER"), "stale": ("!", "AMBER"),
             "untested": ("!", "AMBER"), "running": ("●", "AZURE")}


def tests_line(t):
    """A coding task's tests as its card says them: Core's own line (core/evidence.py `line`, TASK_TESTS) with a mark, and a test the
    agent changed to make it pass said too. (text, palette key), or None when no code changed (`changed`) or Core said nothing."""
    tests = (t or {}).get("tests")
    if not tests or not tests.get("changed") or not tests.get("line"):
        return None
    mark, color = TEST_MARK.get(tests.get("state"), ("·", "MUTED"))
    if tests.get("weakened"):  # passing because a test was changed is not a pass to show in green
        return f"{mark}  {tests['line']}\n!  The agent {tests['weakened']}", "BAD" if color == "BAD" else "AMBER"
    return f"{mark}  {tests['line']}", color


def took(t):
    """How long a finished task took, from its own times; "" while it runs or when they aren't there."""
    start, end = t.get("started_at") or t.get("created_at"), t.get("completed_at") or t.get("finished_at")
    if t.get("status") in RUNNING or not (start and end) or end < start:
        return ""
    s = end - start
    return f"{s:.1f} s" if s < 60 else f"{int(s // 60)} min {int(s % 60)} s"


# -- the view --------------------------------------------------------------------------------------------------------------------------


if __name__ == "__main__":
    import sys
    if "--check" in sys.argv:
        reply = ("# Plan\nI'll do **two** things:\n- open *Notepad*\n- type `hello`\n  - then save\n1. first\n2) second\n\n"
                 "> a quote\n\n---\n```python\nprint('hi')\n```\nsee [the docs](https://x.y) and snake_case_name stays")
        b = md_blocks(reply)
        assert [x[0] for x in b] == ["h", "p", "li", "li", "li", "li", "li", "quote", "hr", "code", "p"], b
        assert b[0] == ("h", 1, "Plan") and b[4] == ("li", "-", "then save", 1) and b[5][1] == "1." and b[6][1] == "2)", b
        assert b[9] == ("code", "python", "print('hi')"), b[9]
        assert md_spans("I'll do **two** things") == [("I'll do ", ""), ("two", "b"), (" things", "")]
        assert web_link("https://example.org/a?b=1") == "https://example.org/a?b=1" and not any(
            web_link(u) for u in ("file:///C:/x", "ms-settings:privacy", "javascript:alert(1)", "C:\\Windows\\a.exe")), "a click opens web addresses only"
        assert md_spans("see [the docs](https://x.y) and snake_case_name stays") == [("see ", ""), ("the docs", "link"),
                                                                                       (" and snake_case_name stays", "")], "an address stays out"
        assert md_spans("a *b* `c`") == [("a ", ""), ("b", "i"), (" ", ""), ("c", "code")]
        # (2026-12-24) an address as it stands is a piece of its own, without the sentence's marks round it; one cut short with … is none
        assert _SPAN.findall("At https://a.in/x_(y)?b=1. (See http://b.in/c), `https://c.in` [d](https://d.in) https:// xhttps://e.in https://f.in/g…") == [
            "https://a.in/x_(y)?b=1", "http://b.in/c", "`https://c.in`", "[d](https://d.in)"]
        assert plain("[1] Rain in Surat\n- [ ] Pay the rent\n- *not closed\n\n[]") == "[1] Rain in Surat\n• [ ] Pay the rent\n• *not closed\n[]", "words that begin with a mark stay (2026-12-24)"
        assert md_blocks("```\nnot closed") == [("code", "", "not closed")], "a reply cut short is still code"
        # (2026-12-20) a table: its header, how each column stands, its rows; a line with a pipe is not one
        _t = md_blocks("Prices:\n| Item | Price |\n|:--|--:|\n| Tea \\| milk | **20** |\n| Bun |\n\nDone.")
        assert _t == [("p", "Prices:"), ("table", ["Item", "Price"], ["left", "right"], [["Tea | milk", "**20**"], ["Bun", ""]]), ("p", "Done.")], _t
        assert md_blocks("a | b\nc")[0][0] == "p" and md_blocks("x\n---")[-1] == ("hr",) and plain("| a | b |\n|--|--|\n| 1 | **2** |") == "a | b\n1 | 2", plain("| a | b |\n|--|--|\n| 1 | **2** |")
        # code, coloured: every character kept, in order
        for _code, _lang in (("def add(a, b):  # sum\n    return a + 10", "python"), ("const u = 'http://x.y'; // go\nfn(2.5)", "js"), ("a { color: #fff }", "css"), ("x = 7 // 2", "py"), ("\"open", "")):
            assert "".join(t for t, _ in code_spans(_code, _lang)) == _code, code_spans(_code, _lang)
        _k = dict((t, k) for t, k in code_spans("def add(a, b):  # sum\n    return a + 10", "python"))
        assert _k["def"] == _k["return"] == "keyword" and _k["add"] == "call" and _k["# sum"] == "comment" and _k["10"] == "number", _k
        assert not any(k == "comment" for _, k in code_spans("a { color: #fff }", "css") + code_spans("x = 7 // 2", "py") + code_spans("u = 'a' + \"http://x\"", "js"))
        assert "your OK" in box_words(2, True, 1) and box_words(0, True, 1) == "Hearing you…" and "Stop" in box_words(0, False, 1) and box_words().startswith("Ask Monday")
        assert md_blocks("line one\nline two\n\nnext") == [("p", "line one\nline two"), ("p", "next")], "a paragraph keeps its breaks"
        assert plain(reply).startswith("Plan\nI'll do two things:\n• open Notepad\n• type hello\n  • then save\n1. first"), plain(reply)
        assert "**" not in plain(reply) and "https://" not in plain(reply)
        now = time.mktime((2026, 10, 15, 17, 30, 0, 0, 0, -1))
        assert when(now - 600, now) == "17:20" and when(None) == "N/A" and when(now - 30 * 86400, now) == "15 Sep"
        assert took({"status": "COMPLETED", "started_at": 100.0, "completed_at": 104.25}) == "4.2 s"
        assert took({"status": "RUNNING", "started_at": 100.0}) == "" and took({"status": "FAILED", "started_at": 0, "completed_at": 125}) == ""
        assert took({"status": "FAILED", "created_at": 10.0, "completed_at": 135.0}) == "2 min 5 s"
        sug = personal_suggestions([{"title": "Call the bank", "done": False}, {"title": "old", "done": True}],
                                   [{"title": "Open Spotify", "status": "FAILED"}, {"title": "x", "status": "COMPLETED"}], [{"name": "Monday Core"}])
        assert sug == ["Do my to-do: Call the bank", "Try again: Open Spotify", "Open Monday Core in VS Code", SUGGESTIONS[0]], sug
        assert personal_suggestions() == list(SUGGESTIONS), "nothing of the owner's yet: the fixed ones"
        assert step_lines([{"label": "Open Notepad", "status": "done"}, {"label": "Type it", "status": "running"}, {"status": "done"}]) == \
            [("✓", "Open Notepad"), ("●", "Type it")], "a step with no words isn't listed"
        assert len(step_lines([{"label": f"s{i}", "status": "done"} for i in range(9)])) == STEPS_SHOWN
        assert [written_by({"model": m_, "fallback_from": f_}) for m_, f_ in (
            ("gpt-oss", None), ("auto", ["kilo/kilo-auto/free", "Kilo (free)"]), ("default", ["a", "b"]), ("m", ["a", "b", "c"]))] == [
            "gpt-oss", "FreeLLMAPI · after Kilo (free) didn't answer", "Codex · after a and b didn't answer", "m · after 3 others didn't answer"] and writer(None) is None
        for raw, said_ in (("mcp__computer__launch_app: Photos", "Open the app: Photos"), ("mcp__computer__click", "Click"), ("wait_agent", "Wait agent"),
                           ("mcp__integrations__firecrawler__firecrawl_search", "Search the web"), ("Use firecrawler · firecrawl_scrape", "Read a web page"),
                           ("read: <path>E:\\x\\a.py</path>\n<type>file</type>", "Read: E:\\x\\a.py"), ("news", "news"), ("Open Notepad", "Open Notepad"),
                           ('mcp__computer__launch_app: Opened Notepad.\n"Notepad" (window_id 17, pid 3), read s2', 'Open the app: Opened Notepad.\n"Notepad"'),
                           ('firecrawl_search: {"success":true}', "Search the web"), ("list_windows: - a.exe (pid 10) x", "See which windows are open"),
                           ("grep: Found 2 matches", "Search in files: Found 2 matches"),
                          ("grep: Found 5 matches\n\ncore\\a.py\nLine 600:     def f(self):", "Search in files: Found 5 matches"),  # (2026-12-24: code in Activity)
                          ('get_window_state: snapshot_id=s02: act on a control by its element_token "s02:<n>"', "Read the window"),
                          ("open the_file.txt", "open the_file.txt"), ("", ""), (None, "")):
            assert plain_step(raw) == said_ == plain_step(said_), (raw, plain_step(raw))
        assert why_first("Opened A.\nOpened B.\nThen: I couldn't find C.") == "I couldn't find C." and why_first("Then: x") == "Then: x" and why_first(None) == "", "what went wrong alone"
        assert not asks_back("npm error Missing script: \"strt\"\nDid you mean this?\n  npm run start"), "a program's own question in the middle"
        assert asks_back("Opened A.\nThen: Which one do you mean?\n1. x\n2. y") and asks_back("2 of 3 done. Which Notepad do you mean?\nOpened Calculator.") and not asks_back("Opened Calculator.\nThen: Ghost isn't installed.") and not asks_back(None), \
            "a question to the owner is none of Monday's faults, wherever it stands"
        assert plan_lines([{"label": "Read", "status": "done"}, {"label": "Edit", "status": "running"}, {"label": "Test", "status": "pending"},
                           {"label": "", "status": "pending"}, "x"]) == [("✓", "Read"), ("●", "Edit"), ("○", "Test")]
        long_plan = plan_lines([{"label": f"p{i}", "status": "done" if i < 9 else "running" if i == 9 else "pending"} for i in range(14)])
        assert len(long_plan) == PLAN_SHOWN and ("●", "p9") in long_plan, long_plan
        # a coding task's tests (the integration session's TASK_TESTS, 2026-10-17): Core's line, marked; nothing when no code changed
        assert tests_line({}) is None and tests_line({"tests": None}) is None
        assert tests_line({"tests": {"state": "passing", "changed": False, "line": "Tests passed · 3 passed (Monday ran them; no code changed)"}}) is None
        assert tests_line({"tests": {"state": "passing", "changed": True, "line": "Tests passed · 48 passed (Monday ran them after the last change)"}}) == \
            ("✓  Tests passed · 48 passed (Monday ran them after the last change)", "GOOD")
        assert tests_line({"tests": {"state": "failing", "changed": True, "line": "Tests failed · 1 failed"}}) == ("✗  Tests failed · 1 failed", "BAD")
        assert tests_line({"tests": {"state": "stale", "changed": True, "line": "Not tested since b.js changed"}}) == ("!  Not tested since b.js changed", "AMBER")
        assert tests_line({"tests": {"state": "running", "changed": True, "line": "Running the tests: npm test"}})[1] == "AZURE"
        assert tests_line({"tests": {"state": "passing", "changed": True, "line": "Tests passed · 5 passed",
                                     "weakened": "changed what an assertion expects in math.test.js"}}) == \
            ("✓  Tests passed · 5 passed\n!  The agent changed what an assertion expects in math.test.js", "AMBER"), "a pass by a changed test isn't green"
        print("chat self-check: OK")
