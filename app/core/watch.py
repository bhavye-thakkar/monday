"""The owner's own coding agents, watched (2026-10-15, the owner's Dotpals reference: "see what your coding agent actually did", "it
lives in your notch"). Claude Code, Codex and Gemini CLI write every session to a log on this PC (~/.claude/projects/<project>/<session>.jsonl,
~/.codex/sessions/YYYY/MM/DD/rollout-….jsonl, ~/.gemini/tmp/<project>/chats/session-….jsonl). This reads the logs that changed lately,
each from where it left off, and says, per session: what was asked, the plan and where it is, the steps (a command run, a file edited or
read), the last edit as a diff, whether the tests passed and what changed since, and once it ended, how long it took and its own last
words; and, on the owner's click, the day's story. Codex's log carries its plan's limits too (5-hour and week use); the others' don't,
so theirs show N/A. Monday's own runs of these CLIs (in its data folder) aren't the owner's and are left out.

Read only: nothing is written, nothing leaves this PC, and Monday Core keeps the summaries in memory only (AGENT_WATCH is never stored).

    python -m core.watch          the readers on made-up logs (no files)
    python -m core.watch --now    the sessions on this PC now
"""
import base64
import difflib
import functools
import glob
import json
import os
import re
import sqlite3
import subprocess
import time
import zlib
from datetime import datetime, timedelta
from pathlib import Path

from . import evidence, probes

HOME = Path(os.path.expanduser("~"))
ACTIVE_S = 90.0          # a log written this recently, with no end since the last request: the agent is at work
RAN_KEPT = 40            # a request's commands kept for the history (searched, and copied with how each went)
RECENT_S = 1800.0        # a session shows this long after its log last changed
TAIL_BYTES = 1_500_000   # a log seen for the first time is read from its last 1.5 MB; after that, only the lines it gained
STEPS_KEPT = 24          # a request's steps kept (reads and searches too; the timeline shows its runs and edits)
STEPS_SHOWN = 8          # of those, the latest the notch's Steps view lists
HELPERS_S = 60.0         # a helper agent that finished stays listed this long (Dotpals')
DIFF_LINES = 30   # an edit's removed and added lines kept (the notch's rows when the agent's log has no hunks of its own)
DIFF_ROWS, DIFF_CHARS = 60, 400  # the rows of the last edit sent to the notch (diff_words), and a row's text at most
STORY_KEPT = 50          # finished requests a summary keeps for the day's story
STORY_SHOWN = 1          # requests the notch shows of it, as Dotpals' panel does (Copy today has them all; 2 made it 1,000 px tall)
PUSH = re.compile(r"\bgit\s+push\b")
APPDATA = Path(os.environ.get("APPDATA") or HOME / "AppData" / "Roaming")
KIRO = APPDATA / "Kiro" / "User" / "globalStorage" / "kiro.kiroagent"  # Kiro's own agent: a file per request, in a folder per workspace
KIRO_RUNS = "414d1636299d2b9e4ce7e17fb11f63e9"  # (that folder's name in each workspace's: the same hash in every one here, 2026-10-21)
LOGS = (("Claude Code", str(HOME / ".claude" / "projects" / "*" / "*.jsonl")), ("Codex", str(HOME / ".codex" / "sessions" / "**" / "rollout-*.jsonl")),
        ("Gemini CLI", str(HOME / ".gemini" / "tmp" / "*" / "chats" / "session-*.jsonl")),
        # the owner, 2026-10-21: "the chatgpt and the other ides" too. Kilo Code in any VS Code-like editor (VS Code, Cursor, Kiro,
        # Antigravity: each keeps its extensions' data under its own name), and Kiro's own agent. ponytail: Windows' folders only
        ("Kilo Code", str(APPDATA / "*" / "User" / "globalStorage" / "kilocode.kilo-code" / "tasks" / "*" / "ui_messages.json")),
        ("Kiro", str(KIRO / "*" / KIRO_RUNS / "*")),
        ("Copilot CLI", str(HOME / ".copilot" / "session-state" / "*" / "events.jsonl")))  # (2026-12-08, Phase 4)
AGENTS = tuple(dict.fromkeys(a for a, _p in LOGS)) + ("Antigravity", "Cursor", "opencode", "Any agent")  # every agent Monday can watch (Settings
#                                                                     → Agents; "Any agent": what agents report themselves, POST /api/agents/ingest)
OFF = set()  # those the owner turned off there (setting "agents_off", Monday.agents_off keeps this): none of their logs is read (2026-12-08)
# Antigravity, its IDE and its CLI (the owner, 2026-12-05: "other ais too like claude code, antigravity"): no log of turns to read (they
# are protobuf), but a table with a row per conversation, its title, where it ran and its run's status
AGY_DBS = tuple(HOME / ".gemini" / d / "conversation_summaries.db" for d in ("antigravity", "antigravity-cli"))
AGY_IDLE = "CASCADE_RUN_STATUS_IDLE"
# and Cursor and opencode (the owner, 12-05: "Yes, add them"): Cursor's chats are a header row each, their state in cursorDiskKV;
# opencode's sessions a row each in its database (never its account tables: they hold its keys)
CURSOR_DB = APPDATA / "Cursor" / "User" / "globalStorage" / "state.vscdb"
OPENCODE_DB = HOME / ".local" / "share" / "opencode" / "opencode.db"
MONDAY_DATA = Path(__file__).resolve().parent.parent / "data"   # Monday's own runs of these CLIs (data/cli-chat) aren't the owner's
# Claude Code's hooks ask about a session (core/agent_hooks.py, the owner's OK 2026-10-17): Dotpals' fix loop, commit gate, two-agents guard
FIX_TRIES = 2            # times one request's stop is sent back (the tests failed after its change, or it claims a pass its log doesn't show)
GUARD_S = 600.0          # another session's edit of the same file this recent: the next edit asks the owner first
EDITS_KEPT = 200         # files a session remembers editing (full paths, with when), across its requests
# Dotpals' alerts and brief (its bridge/ui/story.js stuck, brief.js): going in circles, two agents on one file, the day's brief
STUCK_TIMES, STUCK_QUIET_S = 3, 600.0   # a command failing this many times (its last try too); or nothing working this long, still trying
STUCK_FLIPS = 2                         # one file changed back and forth: an edit undoing an earlier one this many times
LIVE_S = 300.0                          # a session with something in its log this recently is still working, not unfinished


def _ts(v):
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def _new(agent):
    return _fresh({"agent": agent, "project": None, "cwd": None, "plan": [], "tests": None, "limits": None, "last": None, "story": [],
                   "name": None,  # the session's name as its app shows it (Claude Code's custom-title record): the notch's title (the owner, 2026-10-20)
                   "context": None,  # context: {"used": tokens of the agent's last call, "window": what fits, when its log says}
                   "entry": None,  # where it runs, as its log says: Claude Code's entrypoint, Codex's originator (agent_window)
                   "kit": {"skills": {}, "tools": {}, "helpers": 0},
                   "test_cmd": None})  # how the session last ran its tests, as one would type it again (trouble's "untested")  # Dotpals' "Using": skills, MCP tools, helper agents (the session's)


def _fresh(s, asked=None, started=None):
    """A summary's per-request part, empty: what the owner asked, and what the agent did about it since."""
    s.update(asked=asked, started=started, steps=[], diff=None, done_at=None, took=None, said=None,
             files={}, runs=0, read=set(), test_runs=[], run_words=[], ran=[], test_label=None, pushed=False, sent_back=0,
             flagged=[], cut_at=None, code_after=[], edit_count={}, committed=False,
             bluff_sent=False, unclear_sent=False, usage={})  # the fix loop: changed tests and an unreadable run are each sent back once a request  # Dotpals' flags, why it stopped, readiness, Files
    return s


def _entry(s):
    """A request as the day's story tells it, with the verdicts on it made while its steps are still there (2026-12-05, Phase 2: the
    report card, recap, today, the brief and risky_steps read these): its code changed, held up (tested after its last change and passed,
    not because a test changed), untested, faked, the claims its last words made that didn't happen, going in circles, the tries its fixed
    failures took, what was risky, why it stopped and why its tests failed."""
    dirs = {Path(p).parent.name for p in s["read"]}
    code, last = bool(_code(s)), (s["test_runs"][-1] if s["test_runs"] else None)
    faked = bool(code and last and evidence.weakened(_ev_steps(s), s.get("cwd")))
    run = next((x for x in reversed(s["steps"]) if x["kind"] == "RUN" and x["test"] and x.get("out")), None)
    r = evidence.reason(run["out"]) if run and last is False else None
    at = max([x["at"] or 0 for x in s["steps"]] or [0])
    return {"asked": s["asked"], "started": s["started"], "said": s["said"], "done_at": s["done_at"], "took": s["took"],
            "files": {k: list(v) for k, v in s["files"].items()}, "runs": s["runs"], "reads": len(s["read"]),
            "read_in": next(iter(dirs)) if len(dirs) == 1 else None, "test_runs": list(s["test_runs"]),
            "test_label": s["test_label"], "pushed": s["pushed"], "tokens": tokens(s),
            "run_words": list(s.get("run_words") or []), "ran": [list(x) for x in s.get("ran") or []],
            # (held: never on an agent's own word, an ingested session's: 2026-12-20, the overview counted those as tested and passed)
            "code": code, "faked": faked, "held": bool(code and last is True and not s["code_after"] and not faked and not s.get("untrusted")),
            "untested": bool(code and (not s["test_runs"] or s["code_after"])), "committed": s["committed"],
            "claims": [evidence.claim_line(c) for c in claims_of(s)], "circles": bool(at and stuck({**s, "done_at": None}, at)),
            "fix_tries": fix_tries(s), "risky": [f["text"] for f in flags_of(s) if f["level"] == "warn"], "why": why_stopped(s),
            "failed_why": f"{r['why']}{' (' + r['where'] + ')' if r.get('where') else ''}" if r else None}


def fix_tries(s):
    """The tries each failure this request fixed took (Dotpals' retries: a run or an edit that failed, then the same one worked): [2, 3]."""
    seen, out = {}, []
    for st in s["steps"]:
        k = (st["kind"], st["label"])
        seen[k] = seen.get(k, 0) + 1
        st["_try"] = seen[k]
    for i, st in enumerate(s["steps"]):
        if st["ok"] is False and not any((x["kind"], x["label"]) == (st["kind"], st["label"]) for x in s["steps"][:i] if x["ok"] is False):
            fix = next((x["_try"] for x in s["steps"][i + 1:] if (x["kind"], x["label"]) == (st["kind"], st["label"]) and x["ok"]), None)
            if fix:
                out.append(fix)
    for st in s["steps"]:
        st.pop("_try", None)
    return out


def _changed(old, new):
    """The lines an edit really removed and added (difflib), not the whole text it replaced."""
    a, b = old.splitlines(), new.splitlines()
    minus, plus = [], []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != "equal":
            minus += a[i1:i2]
            plus += b[j1:j2]
    return minus, plus


def _cut(x, n):
    """One line, cut at a word with "…" when longer than n."""
    x = " ".join(str(x).split())
    return x if len(x) <= n else x[:n].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _under(p, root):
    return os.path.normcase(str(p)).startswith(os.path.normcase(str(root)).rstrip("\\/") + os.sep)


def _ours(s, path):
    """A file of the session's project (a relative path is): a scratch file elsewhere isn't code its tests cover."""
    p, root = str(path or ""), s.get("cwd")
    return not root or not os.path.isabs(p) or _under(p, root)


def _mondays(s):
    """A session Monday ran itself, in its own data folder (its chats through the CLIs): not one of the owner's agents."""
    return bool(s.get("cwd")) and _under(s["cwd"], MONDAY_DATA)


def _request(s, text, ts):
    """A new request from the owner: the one before it goes to the day's story, this one starts empty."""
    if s["asked"]:
        s["story"].append(_entry(s))
        del s["story"][:-STORY_KEPT]
    _fresh(s, " ".join(text.split())[:300], ts)


def _step(s, kind, label, sid=None, test=False, push=False, path=None, cmd=None):
    """A step the agent took, from the record being read (its time is s["last"]); _result says how it went and how long it took."""
    s["steps"].append({"kind": kind, "label": " ".join(str(label).split())[:120], "ok": None, "id": sid, "test": test, "push": push,
                       "at": s["last"], "took": None, "cmd": cmd})
    del s["steps"][:-STEPS_KEPT]
    if kind == "RUN":
        s["runs"] += 1
        s["steps"][-1]["ran"] = row = [s["steps"][-1]["label"], None, bool(test)]  # (kept for the whole request: its commands are searched and copied)
        s["ran"] = (s.get("ran") or [])[-(RAN_KEPT - 1):] + [row]
        if cmd:  # Dotpals' "worth a second look", kept for the whole request (its steps are only the last STEPS_KEPT)
            _flag(s, evidence.flags([(cmd, None)]))
    elif kind == "READ" and path:
        s["read"].add(str(path))
        _flag(s, evidence.flags(read=[path]))


def _flag(s, found):
    s["flagged"] += [f for f in found if f not in s["flagged"]]


def _ok(x):
    """How a step went: a test run by what its output said (evidence.verdict), anything else by its exit."""
    return x.get("passed", x["ok"]) if x["test"] else x["ok"]


def _notified(s, text, ts):
    """Claude Code's note that something it started in the background ended (a helper agent, a command): that step's result now."""
    sid, status = re.search(r"<tool-use-id>([^<\s]+)</tool-use-id>", text), re.search(r"<status>(\w+)</status>", text)
    st = next((x for x in s["steps"] if sid and x["id"] == sid.group(1) and x.get("bg")), None)
    if st and status:
        st["bg"] = False
        _result(s, st["id"], status.group(1) == "completed", ts)


def _result(s, sid, ok, ts, out=""):
    for st in reversed(s["steps"]):
        if st["id"] == sid:
            if st.get("bg") and ok:
                return  # started in the background: its call returns at once, its task notification says how it ended (_notified)
            st["ok"] = ok
            if st.get("ran"):
                st["ran"][1] = ok
            st["took"] = round(ts - st["at"], 3) if ts and st["at"] else None
            if st["test"]:  # the tests' own output decides, as Dotpals reads it (core/evidence.py): unclear is None, never a pass
                v = evidence.verdict({"done": True, "ok": ok, "out": evidence.clip(out), "cmd": st.get("cmd") or ""})
                passed = {"passed": True, "failed": False}.get(v["state"])
                s["tests"] = {"ok": passed, "at": ts, "changed_since": [], "evidence": evidence.evidence_text(v)}
                s["test_runs"].append(passed)
                s.setdefault("run_words", []).append(evidence.evidence_text(v))
                s["test_label"], st["passed"], s["code_after"] = st["label"], passed, []
                st["out"] = evidence.clip(out)  # (what failed and whether it failed before: trouble; 2026-12-05)
                s["test_cmd"] = evidence.test_command(st.get("cmd") or "") or s.get("test_cmd")
            s["pushed"] = s["pushed"] or (st["push"] and ok)
            s["committed"] = s["committed"] or bool(ok and st.get("cmd") and any(evidence.GIT_COMMIT.match(x) for x in evidence.parts(st["cmd"])))
            return


def _edited(s, path, minus, plus):
    full = str(path or "")
    full = full if os.path.isabs(full) else os.path.join(s["cwd"], full) if s.get("cwd") and full and full != "?" else None
    if full:  # the two-agents guard: which files this session edited, and when (kept across its requests)
        edits = s.setdefault("edits", {})
        edits.pop(norm := os.path.normcase(os.path.normpath(full)), None)
        edits[norm] = s["last"]
        paths = s.setdefault("edit_paths", {})  # (as the agent wrote them, for Copy /compact and the notes)
        paths.pop(norm, None)
        paths[norm] = full
        for k in list(edits)[:-EDITS_KEPT]:
            del edits[k]
            paths.pop(k, None)
    name = Path(path or "?").name
    s["diff"] = {"file": name, "path": str(path or "?"), "minus": minus[:DIFF_LINES], "plus": plus[:DIFF_LINES], "removed": len(minus),
                 "added": len(plus)}
    _flag(s, evidence.flags(changed=[path or ""]))
    step = s["steps"][-1] if s["steps"] else {}
    if step.get("kind") == "EDIT" and step["label"] == name:  # one file's edit
        step["path"] = full or str(path or "")
        if minus or plus:  # what it took out and put in (stuck's flip)
            step["swap"] = (os.path.normcase(str(path)), *(zlib.crc32("\n".join(sorted(x)).encode()) for x in (minus, plus)))
        if evidence.TEST_FILE.search(str(path or "")):  # a test file's lines, for the tests-weakened check (readiness)
            step["patch"] = {"minus": minus[:200], "plus": plus[:200]}
    if not _ours(s, path):
        return  # a scratch file elsewhere: shown as the last edit, not counted as the project's change
    f = s["files"].setdefault(name, [0, 0])
    f[0], f[1] = f[0] + len(plus), f[1] + len(minus)
    s["edit_count"][name] = s["edit_count"].get(name, 0) + 1
    if s["test_runs"] and not evidence.NOT_CODE.search(name) and name not in s["code_after"]:
        s["code_after"].append(name)  # changed after this request's last test run
    if s["tests"] and s["tests"]["ok"] and name not in s["tests"]["changed_since"] and not evidence.NOT_CODE.search(name):
        s["tests"]["changed_since"].append(name)  # the tests passed before this change: not tested since (a doc or an image isn't code)


def _plan_set(s, items, done_states=("completed", "done")):
    s["plan"] = [[str(it.get("content") or it.get("step") or ""), str(it.get("status") or "pending")] for it in items or [] if isinstance(it, dict)]
    s["plan_at"] = s["last"]


def _plan_advance(s):
    """The desktop app's update_plan {"advance": true}: the step in progress is done, the next pending one starts."""
    s["plan_at"] = s["last"]
    for it in s["plan"]:
        if it[1] == "in_progress":
            it[1] = "completed"
            break
    for it in s["plan"]:
        if it[1] == "pending":
            it[1] = "in_progress"
            break


def _plan_mark(s, done, start):
    """The desktop app's update_plan {"done": [2, 3], "start": 4}: those steps (1-based) done, that one started."""
    s["plan_at"] = s["last"]
    for n in [*(done or []), start]:
        if isinstance(n, int) and 0 < n <= len(s["plan"]):
            s["plan"][n - 1][1] = "in_progress" if n == start else "completed"


_PASTED = re.compile(r"<pasted_content\b[^>]*>.*?</pasted_content>", re.S)


def _owner_text(c):
    """What the owner typed, from a user record's content, or None (tool results, injected context, interruptions). A picture sent
    with the words (an image block beside the text) is still their words (2026-10-20: a screenshot made the request invisible, and the
    session read as idle); words after a pasted block are the ask, the paste itself isn't."""
    if isinstance(c, list):
        if not c or not all(isinstance(b, dict) and b.get("type") in ("text", "image") for b in c):
            return None
        t = " ".join(b.get("text") or "" for b in c if b.get("type") == "text")
    else:
        t = c if isinstance(c, str) else ""
    t = t.strip()
    if t.startswith("<pasted_content"):
        rest = _PASTED.sub("", t).strip()
        t = rest or t
    return t if t and not t.startswith(("<", "[Request interrupted", "Caveat:")) else None


def _patched(s, tr):
    """Claude Code's own result of the last edit (a record's toolUseResult): its hunks, with their line numbers and the lines around
    them (structuredPatch), for the notch (the owner, 2026-10-20: "i want to see the real edits too in the notch"); a new file has
    none, so its content is its hunk, from line 1. Another file's result, or one with neither, leaves the edit as it was."""
    d = s.get("diff")
    if not d or Path(str(tr.get("filePath") or "")).name != d["file"]:
        return
    hunks = [{"old": h.get("oldStart"), "new": h.get("newStart"), "lines": [str(x) for x in (h.get("lines") or [])[:DIFF_ROWS * 2]]}
             for h in tr.get("structuredPatch") or [] if isinstance(h, dict)]
    if not hunks and tr.get("type") == "create" and isinstance(tr.get("content"), str):
        hunks = [{"old": 0, "new": 1, "lines": ["+" + x for x in tr["content"].splitlines()[:DIFF_ROWS * 2]]}]
    if hunks:
        d["hunks"], d["path"] = hunks, str(tr["filePath"])


def claude(records, s=None):
    """Claude Code's transcript records (the desktop app's sessions are the same format) -> the session's summary (s, carried on)."""
    s = s or _new("Claude Code")
    for r in records:
        ts, t, msg = _ts(r.get("timestamp")), r.get("type"), r.get("message") or {}
        s["last"] = ts or s["last"]
        if r.get("cwd"):
            s["cwd"], s["project"] = r["cwd"], Path(r["cwd"]).name
        s["entry"] = r.get("entrypoint") or s["entry"]  # "claude-desktop", "cli", "claude-vscode"…
        if t == "custom-title":  # the session's name, as the Claude app's sidebar has it (the last one written wins)
            s["name"] = " ".join(str(r.get("customTitle") or "").split())[:80] or s["name"]
        c = msg.get("content")
        if t == "attachment" and "<task-notification>" in str((r.get("attachment") or {}).get("prompt") or ""):
            _notified(s, r["attachment"]["prompt"], ts)  # a background task's end comes as an attachment
        if t == "user" and not (r.get("isMeta") or r.get("isCompactSummary")):  # Claude Code's own context summary isn't the owner asking
            said = _owner_text(c)
            if said:
                _request(s, said, ts)
            text = c if isinstance(c, str) else " ".join(str(b.get("text") or "") for b in c if isinstance(b, dict)) if isinstance(c, list) else ""
            if "<task-notification>" in text:
                _notified(s, text, ts)
            elif "[Request interrupted" in text and s["asked"] and not s["done_at"]:
                s["cut_at"] = s["cut_at"] or ts  # the owner stopped it before it finished (Dotpals' "cut")
            for b in c if isinstance(c, list) else ():
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    out = b.get("content")
                    out = out if isinstance(out, str) else "\n".join(x.get("text") or "" for x in out if isinstance(x, dict)) if isinstance(out, list) else ""
                    _result(s, b.get("tool_use_id"), not b.get("is_error"), ts, out)
            if isinstance(r.get("toolUseResult"), dict) and "structuredPatch" in r["toolUseResult"]:
                _patched(s, r["toolUseResult"])
        elif t == "assistant":
            u = msg.get("usage")
            if isinstance(u, dict) and s["started"] and not r.get("isSidechain"):  # this request's tokens: each reply's last usage (tokens)
                s["usage"][msg.get("id") or r.get("uuid") or len(s["usage"])] = [u.get("input_tokens") or 0, u.get("output_tokens") or 0,
                                                                              u.get("cache_read_input_tokens") or 0, u.get("cache_creation_input_tokens") or 0]
            if isinstance(u, dict):  # what the model read for this call: its context now (Claude Code's log doesn't say how much fits)
                s["context"] = {"used": sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")),
                                "window": None}
            for b in c if isinstance(c, list) else ():
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "text" and b.get("text", "").strip():
                    s["said"] = " ".join(b["text"].split())[:2000]  # its closing words: the claim check reads them
                if b.get("type") != "tool_use":
                    continue
                n, i = b.get("name") or "", b.get("input") or {}
                if n in ("Edit", "MultiEdit", "Write", "NotebookEdit"):
                    _step(s, "EDIT", Path(i.get("file_path") or i.get("notebook_path") or "?").name, b.get("id"))
                    if n == "Write":
                        _edited(s, i.get("file_path"), [], (i.get("content") or "").splitlines())
                    else:
                        minus, plus = [], []
                        for e in i.get("edits") or [i]:
                            m, p = _changed(e.get("old_string") or "", e.get("new_string") or "")
                            minus, plus = minus + m, plus + p
                        _edited(s, i.get("file_path"), minus, plus)
                elif n in ("Bash", "PowerShell"):
                    cmd = i.get("command") or ""
                    _step(s, "RUN", i.get("description") or cmd.splitlines()[0] if cmd else "a command", b.get("id"), evidence.is_test(cmd),
                          bool(PUSH.search(cmd)), cmd=cmd)
                    s["steps"][-1]["bg"] = bool(i.get("run_in_background"))
                elif n in ("Agent", "Task"):  # a helper agent (Dotpals' helpers): done when its result comes, or its task notification
                    _step(s, "AGENT", i.get("description") or i.get("subagent_type") or "a helper", b.get("id"))
                    s["steps"][-1].update(who=i.get("subagent_type") or "helper", bg=bool(i.get("run_in_background")))
                    s["kit"]["helpers"] += 1
                elif n == "Skill" and i.get("skill"):
                    plugin, _, skill = str(i["skill"]).rpartition(":")
                    _kit(s, "skills", f"{skill} ({plugin})" if plugin else skill)
                elif n == "Read":
                    _step(s, "READ", Path(i.get("file_path") or "?").name, b.get("id"), path=i.get("file_path"))
                elif n in ("Grep", "Glob"):
                    _step(s, "SEARCH", i.get("pattern") or "", b.get("id"))
                elif n == "TodoWrite":
                    _plan_set(s, i.get("todos"))
                elif n.endswith("update_plan"):
                    if i.get("items"):
                        _plan_set(s, i["items"])
                    elif i.get("advance"):
                        _plan_advance(s)
                    else:
                        _plan_mark(s, i.get("done"), i.get("start"))
                elif n.startswith("mcp__"):  # Dotpals' "Using": the MCP tools it called (the app's own plan list above isn't one)
                    _kit(s, "tools", _server(n))
            if msg.get("stop_reason") == "end_turn" and s["started"]:
                s["done_at"] = ts
                s["took"] = round(ts - s["started"], 1) if ts and s["started"] else None
            elif msg.get("stop_reason") == "tool_use" and s["done_at"]:  # at work again after its turn ended (a Stop hook sent it back,
                s["done_at"] = s["took"] = None  # the owner's words woke it, a cut reply went on): 2026-10-22, it read "done" and took none
    return s


def _kit(s, kind, name):
    k = s["kit"][kind]
    k[name] = k.get(name, 0) + 1


def _server(tool):
    """An MCP tool's server, as Dotpals names it: "mcp__plugin_engineering_github__create_issue" is github (engineering); a claude.ai
    connector's server is an id, so it is a connector."""
    server = tool.split("__")[1] if tool.count("__") >= 2 else tool[5:]
    m = re.match(r"^plugin[ _]([\w-]+?)[ _]([\w-]+)$", server)
    return f"{m.group(2)} ({m.group(1)})" if m else "connector" if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f-]{27}", server) else server


BUILD = re.compile(r"\b(build|tsc|make|compile|cargo\s+check)\b", re.I)
_CMD = re.compile(r"""\bcmd\s*:\s*(["'`])((?:\\.|(?!\1)[^\\])*)\1""", re.S)  # (one reading of a backslash: evidence.VALUES)
_PATCH_FILE = re.compile(r"^\*\*\* (?:Update|Add|Delete) File: (.+)$", re.M)
_PATCH_PATH = re.compile(r"^\s*\*\*\* (?:(?:Update|Add|Delete) File|Move to): (.+)$", re.M)  # (Codex reads a patch's lines trimmed)


def patch_files(inp):
    """Every file Codex's apply_patch names, where one is moved to included (what is allowed must not hide a path)."""
    inp = inp if isinstance(inp, dict) else {}
    return list(dict.fromkeys(x.strip() for x in _PATCH_PATH.findall(str(inp.get("command") or inp.get("input") or ""))))


def net_target(tool, inp):
    """The address, when Codex asks whether a command may reach the internet ("network-access api.github.com:443" beside the command), else "".
    An agent writes a command's description itself, so this is only ever a word on the card: the risk goes by the command (router.ask_kind)."""
    said = str(inp.get("description") or "") if tool == "Bash" else ""
    return _cut(said[len("network-access "):], 120) if said.startswith("network-access ") else ""


def _codex_call(s, code, sid):
    code = code if isinstance(code, str) else json.dumps(code)
    if "*** Begin Patch" in code:
        files = _PATCH_FILE.findall(code)
        _step(s, "EDIT", ", ".join(Path(f).name for f in files) or "a patch", sid)
        lines = code.splitlines()
        _edited(s, files[-1] if files else "?", [ln[1:] for ln in lines if ln.startswith("-") and not ln.startswith("---")],
                [ln[1:] for ln in lines if ln.startswith("+") and not ln.startswith("+++")])
        return
    m = _CMD.search(code)
    cmd = (m.group(2).encode().decode("unicode_escape", "ignore") if m else code).strip()
    _step(s, "RUN", evidence.shown(cmd.splitlines()[0]) if cmd else "a command", sid, evidence.is_test(cmd), bool(PUSH.search(cmd)), cmd=cmd)


def codex(records, s=None):
    """Codex's rollout records -> the session's summary (its rate limits included; s, carried on)."""
    s = s or _new("Codex")
    for r in records:
        ts, p = _ts(r.get("timestamp")), r.get("payload") or {}
        s["last"] = ts or s["last"]
        ty = p.get("type")
        if r.get("type") == "session_meta" and p.get("cwd"):
            s["cwd"], s["project"], s["entry"] = p["cwd"], Path(p["cwd"]).name, p.get("originator") or s["entry"]  # "Codex Desktop", …
        elif ty == "message" and p.get("role") == "user":
            said = _owner_text([{"type": "text", "text": c.get("text") or ""} for c in p.get("content") or [] if c.get("type") == "input_text"])
            if said:
                _request(s, said, ts)
                s["usage_base"] = list(s.get("codex_total") or [0, 0, 0, 0])
        elif ty == "message" and p.get("role") == "assistant":
            text = " ".join(c.get("text") or "" for c in p.get("content") or [] if c.get("type") == "output_text").strip()
            if text:
                s["said"] = " ".join(text.split())[:600]
        elif ty in ("custom_tool_call", "function_call") and p.get("name") == "update_plan":
            try:
                _plan_set(s, json.loads(p.get("arguments") or p.get("input") or "{}").get("plan"))
            except (ValueError, AttributeError):
                pass
        elif ty in ("custom_tool_call", "function_call"):
            _codex_call(s, p.get("input") or p.get("arguments") or "", p.get("call_id"))
        elif ty in ("custom_tool_call_output", "function_call_output"):
            out = p.get("output")
            text = " ".join(o.get("text") or "" for o in out if isinstance(o, dict)) if isinstance(out, list) else str(out or "")
            _result(s, p.get("call_id"), not re.search(r"(?i)exit code:?\s*[1-9]|script failed|\berror:", text), ts, text)
        elif ty == "token_count":
            rl, lim = p.get("rate_limits") or {}, {}
            for w in (rl.get("primary"), rl.get("secondary")):
                if isinstance(w, dict) and w.get("used_percent") is not None:
                    lim[window_name(w.get("window_minutes") or 0)] = round(float(w["used_percent"]))
            s["limits"] = lim or s["limits"]
            info = p.get("info") or {}
            tot = info.get("total_token_usage")
            if isinstance(tot, dict):  # this request's tokens: the session's total now, less the total when the request began
                now_ = [(tot.get("input_tokens") or 0) - (tot.get("cached_input_tokens") or 0), tot.get("output_tokens") or 0,
                        tot.get("cached_input_tokens") or 0, tot.get("cache_write_input_tokens") or 0]
                base = s.get("usage_base") if s.get("usage_base") is not None else s.get("codex_total") or [0, 0, 0, 0]
                s["usage_base"] = base if s["started"] else None
                if s["started"]:
                    s["usage"] = {"codex": [max(0, a - b) for a, b in zip(now_, base)]}
                s["codex_total"] = now_
            if isinstance(info.get("last_token_usage"), dict):  # Codex says how much its last call read, and how much fits
                s["context"] = {"used": info["last_token_usage"].get("total_tokens") or 0, "window": info.get("model_context_window")}
        elif ty == "task_complete":
            s["done_at"] = ts
            s["took"] = round((p.get("duration_ms") or 0) / 1000, 1) or (round(ts - s["started"], 1) if ts and s["started"] else None)
            if p.get("last_agent_message"):
                s["said"] = " ".join(str(p["last_agent_message"]).split())[:600]
    return s


# GitHub Copilot CLI (2026-12-08, Phase 4; Dotpals' adapters/copilot.js): each session's events in ~/.copilot/session-state/<id>/events.jsonl,
# written by the CLI and by VS Code's Copilot agent (client "vscode-agent-host"); VS Code's older chatSessions JSON isn't read (none newer than
# January here). Its tools as Claude Code's, so the steps, edits and test runs read the same.
COPILOT_TOOLS = {"powershell": "PowerShell", "bash": "Bash", "shell": "Bash", "view": "Read", "read": "Read", "glob": "Glob", "rg": "Grep",
                 "grep": "Grep", "edit": "Edit", "str_replace": "Edit", "create": "Write", "write": "Write", "task": "Agent", "web_fetch": "WebFetch"}
COPILOT_QUIET = ("report_intent", "update_todo", "read_powershell", "write_powershell", "stop_powershell", "list_powershell", "read_bash",
                 "write_bash", "stop_bash", "list_bash")  # (its intent, its to-do, a running shell read or written: not steps)
_COPILOT_EXIT = re.compile(r"completed with exit code (-?\d+)")  # (its result says success for a command that failed: the code says)


def _copilot_input(a):
    """Copilot's arguments in Claude Code's names (path → file_path, old_str → old_string, file_text → content)."""
    a = a if isinstance(a, dict) else {}
    return {**a, "file_path": a.get("path") or a.get("file_path"), "old_string": a.get("old_str", a.get("old_string")),
            "new_string": a.get("new_str", a.get("new_string")), "content": a.get("file_text", a.get("content")), "pattern": a.get("pattern") or a.get("query")}


def copilot_step(name, a):
    """One of Copilot's tool calls as a step of its chat -> (kind, what), or None."""
    if name == "apply_patch":
        return codex_step(a)
    return None if name in COPILOT_QUIET else tool_step(COPILOT_TOOLS.get(name, name), _copilot_input(a))


def _copilot_tool(s, name, a, sid):
    if name == "apply_patch":  # (the patch format Codex writes)
        return _codex_call(s, a if isinstance(a, str) else json.dumps(a), sid)
    n, i = COPILOT_TOOLS.get(name), _copilot_input(a)
    if n in ("Edit", "Write"):
        _step(s, "EDIT", Path(str(i.get("file_path") or "?")).name, sid)
        minus, plus = _changed(str(i.get("old_string") or ""), str(i.get("new_string") or "")) if n == "Edit" else ([], str(i.get("content") or "").splitlines())
        _edited(s, i.get("file_path"), minus, plus)
    elif n in ("Bash", "PowerShell"):
        cmd = str(i.get("command") or "")
        _step(s, "RUN", i.get("description") or (cmd.splitlines()[0] if cmd else "a command"), sid, evidence.is_test(cmd), bool(PUSH.search(cmd)), cmd=cmd)
    elif n == "Read":
        _step(s, "READ", Path(str(i.get("file_path") or "?")).name, sid, path=i.get("file_path"))
    elif n in ("Grep", "Glob"):
        _step(s, "SEARCH", i.get("pattern") or "", sid)
    elif n == "Agent":
        _step(s, "AGENT", i.get("description") or "a helper", sid)
        s["kit"]["helpers"] += 1


def copilot(records, s=None):
    """Copilot CLI's session events -> the session's summary (s, carried on): where it ran, the owner's messages, its tools as steps with
    their results (a command's exit code read from its output), its words, and its turn's end (a new turn opens it again)."""
    s = s or _new("Copilot CLI")
    for r in records:
        if not isinstance(r, dict):
            continue
        ts, t, d = _ts(r.get("timestamp")), r.get("type"), r.get("data") if isinstance(r.get("data"), dict) else {}
        s["last"] = ts or s["last"]
        if t in ("session.start", "session.resume"):
            cwd = (d.get("context") or {}).get("cwd") if isinstance(d.get("context"), dict) else None
            if cwd:
                s["cwd"], s["project"] = cwd, Path(cwd).name
        elif t == "user.message":
            said = _owner_text(str(d.get("content") or ""))
            if said:
                _request(s, said, ts)
        elif t == "assistant.message" and str(d.get("content") or "").strip():
            s["said"] = " ".join(str(d["content"]).split())[:2000]
        elif t == "tool.execution_start":
            _copilot_tool(s, d.get("toolName") or "", d.get("arguments"), d.get("toolCallId"))
        elif t == "tool.execution_complete":
            res = d.get("result")
            out = res.get("content") if isinstance(res, dict) else res
            out = out if isinstance(out, str) else json.dumps(out or "")[:20000]
            code = _COPILOT_EXIT.findall(out)
            _result(s, d.get("toolCallId"), d.get("success") is not False and (not code or code[-1] == "0"), ts, out)
        elif t == "assistant.turn_start" and s["done_at"]:
            s["done_at"] = s["took"] = None  # (at work again: a turn ended between its tool calls)
        elif t == "assistant.turn_end" and s["started"]:
            s["done_at"] = ts
            s["took"] = round(ts - s["started"], 1) if ts and s["started"] else None
    return s


def window_name(mins):
    """A rate limit's window in the owner's words: "5-hour", "week", "month" (Codex's Go plan writes 43,200 minutes, seen 2026-10-26: it
    read as "week" before)."""
    return "month" if mins >= 40000 else "week" if mins >= 10000 else f"{round(mins / 60)}-hour"


LIMITS_TAIL = 400_000   # bytes of a Codex log read from its end for the limits it last wrote


def plan_use(logs=None):
    """The owner's plan use as their agents' own logs last said it (the 2026-10-26 recording: "Your plan, always in sight"). Codex writes
    its limits into its session log (token_count's rate_limits: used %, the window, when it resets, the plan); Claude Code's log doesn't,
    so Claude isn't here (the notch says N/A). -> [{"agent", "plan", "windows": [{"name", "used", "resets_at"}], "at"}]; [] when no log
    has them. Reads the newest few logs' ends only."""
    try:
        files = sorted(glob.glob(logs or LOGS[1][1], recursive=True), key=os.path.getmtime, reverse=True)[:3]
    except OSError:
        return []
    for f in files:
        try:
            with open(f, "rb") as fh:
                fh.seek(max(0, os.path.getsize(f) - LIMITS_TAIL))
                tail = fh.read().decode("utf-8", "replace")
        except OSError:
            continue
        for line in reversed(tail.splitlines()):
            if '"rate_limits"' not in line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            rl = (rec.get("payload") or {}).get("rate_limits") or {}
            wins = [{"name": window_name(w.get("window_minutes") or 0), "used": round(float(w["used_percent"])), "resets_at": w.get("resets_at")}
                    for w in (rl.get("primary"), rl.get("secondary")) if isinstance(w, dict) and w.get("used_percent") is not None]
            if wins:
                return [{"agent": "Codex", "plan": str(rl.get("plan_type") or "").capitalize() or None, "windows": wins,
                         "at": _ts(rec.get("timestamp")) or os.path.getmtime(f)}]
    return []


def _gemini_call(s, tc, ts):
    """One of Gemini CLI's tool calls (its result is in the same record)."""
    n, a, sid = tc.get("name") or "", tc.get("args") or {}, tc.get("id")
    path = a.get("file_path") or a.get("absolute_path") or a.get("path")
    if n in ("replace", "edit"):
        _step(s, "EDIT", Path(path or "?").name, sid)
        _edited(s, path, *_changed(a.get("old_string") or "", a.get("new_string") or ""))
    elif n == "write_file":
        _step(s, "EDIT", Path(path or "?").name, sid)
        _edited(s, path, [], (a.get("content") or "").splitlines())
    elif n == "run_shell_command":
        cmd = a.get("command") or ""
        _step(s, "RUN", a.get("description") or cmd.splitlines()[0] if cmd else "a command", sid, evidence.is_test(cmd), bool(PUSH.search(cmd)), cmd=cmd)
    elif n in ("read_file", "read_many_files"):
        _step(s, "READ", Path(path or "?").name, sid, path=path)
    elif n in ("glob", "search_file_content", "grep", "list_directory"):
        _step(s, "SEARCH", a.get("pattern") or path or "", sid)
    elif n == "write_todos":
        _plan_set(s, [{"content": t.get("description"), "status": t.get("status")} for t in a.get("todos") or [] if isinstance(t, dict)])
        return
    else:
        return
    if tc.get("status") in ("success", "error", "cancelled"):
        _result(s, sid, tc["status"] == "success", _ts(tc.get("timestamp")) or ts, tc.get("resultDisplay") if isinstance(tc.get("resultDisplay"), str) else "")


def gemini(records, s=None):
    """Gemini CLI's chat records -> the session's summary. Each "$set" line carries the whole message list, so the summary is built
    again from the newest one (where it ran, set from its folder by _place, carries on)."""
    msgs = next((r["$set"]["messages"] for r in reversed(records) if isinstance(r.get("$set"), dict)
                 and isinstance(r["$set"].get("messages"), list)), None)
    if msgs is None:
        return s or _new("Gemini CLI")
    old, s = s or {}, _new("Gemini CLI")
    s.update(project=old.get("project"), cwd=old.get("cwd"))
    for m in msgs:
        if not isinstance(m, dict):
            continue
        ts, c = _ts(m.get("timestamp")), m.get("content")
        s["last"] = ts or s["last"]
        text = c if isinstance(c, str) else " ".join(p.get("text") or "" for p in c if isinstance(p, dict)) if isinstance(c, list) else ""
        if m.get("type") == "user":
            said = _owner_text(text)
            if said:
                _request(s, said, ts)
        elif m.get("type") == "gemini":
            if text.strip():
                s["said"] = " ".join(text.split())[:600]
            tk = m.get("tokens")
            if isinstance(tk, dict) and (tk.get("input") or tk.get("total")):  # (its log doesn't say how much fits either)
                s["context"] = {"used": tk.get("input") or tk.get("total"), "window": None}
            for tc in m.get("toolCalls") or []:
                if isinstance(tc, dict):
                    _gemini_call(s, tc, ts)
            # its turn ends with an answer that calls no tool; one that calls tools goes on
            s["done_at"] = None if m.get("toolCalls") or not text.strip() or not s["started"] else ts
            s["took"] = round(ts - s["started"], 1) if s["done_at"] and ts else None
    return s


KILO_EDITS = ("appliedDiff", "editedExistingFile", "newFileCreated", "insertContent", "searchAndReplace")
KILO_SEARCHES = ("searchFiles", "listFilesTopLevel", "listFilesRecursive", "codebaseSearch", "listCodeDefinitionNames")
_SEARCH_REPLACE = re.compile(r"<<<<<<< SEARCH\n(?::start_line:\s*\d+\n)?(?:-+\n)?(.*?)\n?=======\n(.*?)\n?>>>>>>> REPLACE", re.S)
KIRO_EDITS = ("replace", "create", "write", "fsWrite", "fsAppend", "strReplace")
EDITORS = {"code": "vscode", "cursor": "cursor", "kiro": "kiro", "antigravity": "antigravity", "windsurf": "windsurf"}  # its folder -> APPS


def _hunks_of(old, new, around=3):
    """An edit's real hunks from the whole file before and after it (as Claude Code's structuredPatch gives them): each with its first
    line's numbers and its " " / "-" / "+" lines."""
    a, b = old.splitlines(), new.splitlines()
    out = []
    for group in difflib.SequenceMatcher(None, a, b, autojunk=False).get_grouped_opcodes(around):
        lines = []
        for op, i1, i2, j1, j2 in group:
            lines += [" " + x for x in a[i1:i2]] if op == "equal" else ["-" + x for x in a[i1:i2]] + ["+" + x for x in b[j1:j2]]
        out.append({"old": group[0][1] + 1, "new": group[0][3] + 1, "lines": lines[:DIFF_ROWS * 2]})
    return out


def kilo(records, s=None):
    """Kilo Code's task (the extension's ui_messages.json, in VS Code or another editor; rewritten whole as it works) -> the session's
    summary, built again from the newest list (where it runs carries on: _place reads it once). Its first words are the task, "user_
    feedback" the owner's next requests; its tools (reads, searches, edits as SEARCH/REPLACE blocks or a new file's lines), its commands,
    and its closing "completion_result". A step is taken as done when the agent goes on past it, failed on its "diff_error"."""
    msgs = next((r for r in reversed(records) if isinstance(r, list)), None)
    if msgs is None:
        return s or _new("Kilo Code")
    old, s = s or {}, _new("Kilo Code")
    s.update(project=old.get("project"), cwd=old.get("cwd"), entry=old.get("entry"))
    for m in (m for m in msgs if isinstance(m, dict)):
        ts, kind, text, ask = (m.get("ts") or 0) / 1000 or None, m.get("say") or m.get("ask"), str(m.get("text") or ""), m.get("type") == "ask"
        s["last"] = ts or s["last"]
        if not ask and (kind == "user_feedback" or (kind in ("text", "task") and not s["asked"])):
            if text.strip():
                _request(s, text, ts)
        elif ask and kind == "tool":
            try:
                t = json.loads(text)
            except ValueError:
                continue
            name, path = t.get("tool"), str(t.get("path") or "")
            if name in KILO_EDITS:
                _step(s, "EDIT", Path(path or "?").name, ts)
                minus, plus, diff = [], [], str(t.get("diff") or "")
                for a, b in _SEARCH_REPLACE.findall(diff):
                    mm, pp = _changed(a, b)
                    minus, plus = minus + mm, plus + pp
                if name == "newFileCreated":
                    plus = str(t.get("content") or "").splitlines()
                elif not minus and not plus:  # (a unified diff)
                    minus = [x[1:] for x in diff.splitlines() if x.startswith("-") and not x.startswith("---")]
                    plus = [x[1:] for x in diff.splitlines() if x.startswith("+") and not x.startswith("+++")]
                _edited(s, path, minus, plus)
            elif name == "readFile":
                _step(s, "READ", Path(path or "?").name, ts, path=path)
            elif name == "updateTodoList":
                _plan_set(s, t.get("todos"))
            elif name in KILO_SEARCHES:
                _step(s, "SEARCH", t.get("regex") or t.get("query") or path or "", ts)
        elif ask and kind == "command" and text.strip():
            _step(s, "RUN", evidence.shown(text.splitlines()[0]), ts, evidence.is_test(text), bool(PUSH.search(text)), cmd=text)
        elif kind == "diff_error" and s["steps"]:
            s["steps"][-1]["ok"] = False
        elif not ask and kind == "completion_result":
            s["said"], s["done_at"] = " ".join(text.split())[:600] or s["said"], ts
            s["took"] = round(ts - s["started"], 1) if ts and s["started"] else None
        elif not ask and kind == "text" and text.strip():
            s["said"] = " ".join(text.split())[:600]
        for st in s["steps"][:-1]:  # (gone past it: done, unless it said it failed)
            st["ok"] = True if st["ok"] is None else st["ok"]
    if s["done_at"] and s["steps"] and s["steps"][-1]["ok"] is None:
        s["steps"][-1]["ok"] = True
    return s


def kiro(records, s=None):
    """Kiro's own agent, one request (its execution file, rewritten whole as it works) -> the session's summary: the owner's prompt,
    its actions (reads, searches, commands, edits: the whole file before and after, so the last edit has its real hunks), its words,
    and how it ended (succeed; failed or aborted: stopped before it finished)."""
    d = next((r for r in reversed(records) if isinstance(r, dict) and isinstance(r.get("actions"), list)), None)
    if d is None:
        return s or _new("Kiro")
    old, s = s or {}, _new("Kiro")
    s.update(project=old.get("project"), cwd=old.get("cwd"), entry="kiro", chat=d.get("chatSessionId"))
    t0 = (d.get("startTime") or 0) / 1000 or None
    s["last"] = t0
    asked = ((d.get("input") or {}).get("data") or {}).get("userPrompt") if isinstance((d.get("input") or {}).get("data"), dict) else None
    asked = re.split(r"\s*<(?:EnvironmentContext|environment_details)>", str(asked or ""))[0]  # (the context Kiro adds isn't the owner's)
    if asked:
        _request(s, asked, t0)
    last_edit = None
    for a in (a for a in d["actions"] if isinstance(a, dict)):
        ts = (a.get("emittedAt") or a.get("endTime") or 0) / 1000 or None
        s["last"] = ts or s["last"]
        kind, inp, sid = a.get("actionType"), a.get("input") if isinstance(a.get("input"), dict) else {}, a.get("actionId")
        if kind in KIRO_EDITS:
            path = str(inp.get("file") or inp.get("path") or "?")
            _step(s, "EDIT", Path(path).name, sid)
            _edited(s, path, *_changed(str(inp.get("original") or ""), str(inp.get("modified") or inp.get("content") or "")))
            last_edit = inp
        elif kind in ("readFiles", "readFile"):
            files = [f for f in inp.get("files") or [inp] if isinstance(f, dict) and f.get("path")]
            if not files:
                continue
            _step(s, "READ", ", ".join(Path(str(f["path"])).name for f in files), sid, path=files[0]["path"])
        elif kind == "search":
            _step(s, "SEARCH", inp.get("query") or inp.get("pattern") or inp.get("regex") or "", sid)
        elif kind == "runCommand":
            cmd = str(inp.get("command") or "")
            _step(s, "RUN", evidence.shown(cmd.splitlines()[0]) if cmd else "a command", sid, evidence.is_test(cmd), bool(PUSH.search(cmd)), cmd=cmd)
        elif kind == "say" and isinstance(a.get("output"), dict) and a["output"].get("message"):
            s["said"] = " ".join(str(a["output"]["message"]).split())[:600]
            continue
        elif kind == "displayError" and s["steps"]:
            s["steps"][-1]["ok"] = False
            continue
        else:
            continue
        if a.get("actionState") in ("Success", "Accepted", "Error"):
            _result(s, sid, a["actionState"] != "Error", ts)
    if last_edit and isinstance(last_edit.get("originalContent"), str) and isinstance(last_edit.get("modifiedContent"), str) and s.get("diff"):
        s["diff"]["hunks"] = _hunks_of(last_edit["originalContent"], last_edit["modifiedContent"])
    if d.get("status") in ("succeed", "failed", "aborted") and d.get("endTime"):
        s["done_at"] = d["endTime"] / 1000
        s["took"] = round(s["done_at"] - t0, 1) if t0 else None
        if d["status"] != "succeed":
            s["cut_at"] = s["done_at"]
    return s


def _kilo_place(path, s):
    """A Kilo Code task's folder (its first request says "Current Workspace Directory (…)") and its editor (VS Code, Cursor, Kiro…:
    the folder its data is under), read once."""
    task = Path(path).parent
    try:
        with open(task / "api_conversation_history.json", "rb") as f:
            m = re.search(rb"Current Workspace Directory \(([^)]+)\)", f.read(400_000))
        s["cwd"] = os.path.normpath(m.group(1).decode("utf-8", "replace")) if m else None
    except OSError:
        s["cwd"] = None
    s["entry"] = EDITORS.get(task.parents[4].name.lower()) if len(task.parents) > 4 else None  # (<editor>\User\globalStorage\…\tasks\<id>)


KILO_TOOLS = {"apply_diff": "EDIT", "write_to_file": "EDIT", "insert_content": "EDIT", "search_and_replace": "EDIT", "edit_file": "EDIT",
              "delete_file": "EDIT", "read_file": "READ", "search_files": "SEARCH", "list_files": "SEARCH", "codebase_search": "SEARCH",
              "list_code_definition_names": "SEARCH", "execute_command": "RUN"}


def _kilo_history(task, s):
    """The current request's steps from Kilo Code's API history, when its message list shows none: a step it runs without asking is
    only there (each tool call with its time; a result marked is_error failed). Its edits' SEARCH / REPLACE lines too."""
    try:
        h = json.loads((task / "api_conversation_history.json").read_bytes())
    except (OSError, ValueError):
        return
    since = (s.get("started") or 0) * 1000
    bad = {b.get("tool_use_id") for m in h if isinstance(m, dict) and m.get("role") == "user" and isinstance(m.get("content"), list)
           for b in m["content"] if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("is_error")}
    for m in (m for m in h if isinstance(m, dict) and m.get("role") == "assistant" and (m.get("ts") or 0) >= since):
        for b in (b for b in m.get("content") or [] if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in KILO_TOOLS):
            i, kind, sid = b.get("input") if isinstance(b.get("input"), dict) else {}, KILO_TOOLS[b["name"]], b.get("id")
            path, cmd = str(i.get("path") or ""), str(i.get("command") or "")
            if kind == "RUN":
                _step(s, "RUN", evidence.shown(cmd.splitlines()[0]) if cmd else "a command", sid, evidence.is_test(cmd), bool(PUSH.search(cmd)), cmd=cmd)
            elif kind == "READ":
                _step(s, "READ", Path(path or "?").name, sid, path=path)
            elif kind == "SEARCH":
                _step(s, "SEARCH", i.get("regex") or i.get("query") or path, sid)
            else:
                _step(s, "EDIT", Path(path or "?").name, sid)
                pairs = [_changed(a, z) for a, z in _SEARCH_REPLACE.findall(str(i.get("diff") or ""))]
                plus = str(i.get("content") or "").splitlines() if b["name"] == "write_to_file" else [x for _m, p in pairs for x in p]
                _edited(s, path, [x for mm, _p in pairs for x in mm], plus)
            s["steps"][-1]["ok"] = sid not in bad


def _kiro_place(s):
    """A Kiro request's folder: its chat's file sits in a folder named for the workspace (base64, "=" written "_")."""
    for f in glob.glob(str(KIRO / "workspace-sessions" / "*" / f"{s.get('chat') or '-'}.json")):
        try:
            s["cwd"] = base64.b64decode(Path(f).parent.name.replace("_", "=").replace("-", "/")).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            pass
        return


def _place(agent, path, s):
    """Where a session ran when its log doesn't say: a Gemini CLI session's folder (~/.gemini/tmp/<project>/, with .project_root), a Kilo
    Code task's (its first request) and its editor, a Kiro request's (its chat's workspace)."""
    if agent == "Kilo Code" and not s.get("cwd"):
        _kilo_place(path, s)
    if agent == "Kilo Code" and s.get("asked") and not s["steps"]:
        _kilo_history(Path(path).parent, s)
    if agent == "Kiro" and not s.get("cwd"):
        _kiro_place(s)
    if agent in ("Kilo Code", "Kiro"):
        s["project"] = Path(s["cwd"]).name if s.get("cwd") else s.get("project")
    if agent == "Gemini CLI" and not s.get("cwd"):
        d = Path(path).parent.parent
        try:
            s["cwd"] = (d / ".project_root").read_text(encoding="utf-8").strip() or None
        except OSError:
            pass
        s["project"] = Path(s["cwd"]).name if s.get("cwd") else d.name
    return s


READERS = {"Claude Code": claude, "Codex": codex, "Gemini CLI": gemini, "Kilo Code": kilo, "Kiro": kiro, "Copilot CLI": copilot}


def read_new(path, start=None, n=TAIL_BYTES):
    """A JSON-lines log's whole lines from byte start on (None: its last n bytes, the first line, cut, skipped) -> (records, where the
    next read starts). A line still being written waits for that next read. A JSON file its agent rewrites whole as it works (Kilo Code's
    task, Kiro's request): all of it, as one record ([] when caught mid-write: read again when it next changes)."""
    if not str(path).endswith(".jsonl"):
        with open(path, "rb") as f:
            data = f.read()
        try:
            return [json.loads(data)], len(data)
        except ValueError:
            return [], 0
    with open(path, "rb") as f:
        size = f.seek(0, 2)
        cut = start is None and size > n
        start = max(0, size - n) if start is None else start
        f.seek(start)
        data = f.read(size - start)
    end = data.rfind(b"\n") + 1
    out = []
    for ln in data[:end].split(b"\n")[1 if cut else 0:]:
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out, start + end


def state(s, mtime, now=None):
    """working / done / idle for a summary, from its own end and how recently its log changed."""
    now = now or time.time()
    if not s["done_at"] and not s.get("cut_at") and now - mtime <= ACTIVE_S and (s["asked"] or s["steps"]):  # a long request can be older than the first read
        return "working"
    return "done" if s["done_at"] else "idle"


def plan_line(s):
    """ "2/4 · Fixing the rounding in billing.ts" from the plan, or None."""
    if not s["plan"]:
        return None
    done = sum(st in ("completed", "done") for _, st in s["plan"])
    now = next((c for c, st in s["plan"] if st == "in_progress"), None) or next((c for c, st in s["plan"] if st == "pending"), None)
    return f"{min(done + 1, len(s['plan']))}/{len(s['plan'])} · {now}" if now else f"{done}/{len(s['plan'])} done"


def plan_rows(s):
    """The to-do the notch's agent view lists, as the agent last wrote it: [{"label", "status"}] with its own words for a status
    (chat.plan_lines reads them and Run.plan's). [] when the list is older than the request on now: an earlier request's list isn't what it
    is doing, and the view says N/A until it writes or moves one."""
    if s.get("started") and (s.get("plan_at") or 0) < s["started"]:
        return []
    return [{"label": c, "status": st} for c, st in s["plan"] if c]


def summary(path, cache, agent="Claude Code"):
    """One log's summary, read on from where the cache left it (scan reads them all this way; a hook asks about one session)."""
    st = os.stat(path)
    hit = cache.get(path)
    if not hit or hit[0] != st.st_mtime or hit[1] != st.st_size:
        go_on = hit and st.st_size >= hit[2]  # a log cut short (rewritten) is read afresh
        recs, end = read_new(path, hit[2] if go_on else None)
        cache[path] = hit = (st.st_mtime, st.st_size, end, _place(agent, path, READERS[agent](recs, hit[3] if go_on else None)))
    c = hit[3].get("context")
    if agent == "Claude Code" and c and c.get("used") and not c.get("window"):  # (2026-12-05: Claude's % from its status line)
        c["window"] = claude_window(Path(path).stem) or (1_000_000 if c["used"] > BIG_CONTEXT else None)
    return hit[3]


def _code(s):
    return [n for n in s["files"] if not evidence.NOT_CODE.search(n)]


def flags_of(s):
    """Dotpals' "worth a second look" for the request: what was flagged as it happened, and the same command failing 3 times."""
    out = list(s["flagged"])
    for f in evidence.flags([(x["cmd"], _ok(x)) for x in s["steps"] if x["kind"] == "RUN" and x.get("cmd") and x["ok"] is not None]):
        if all(f["text"] != g["text"] for g in out):
            out.append(f)
    return out


def helpers(s, now=None):
    """Dotpals' helpers: the helper agents this request started that still work, or finished in the last HELPERS_S."""
    now = now or time.time()
    return [x for x in s["steps"] if x["kind"] == "AGENT" and (x["ok"] is None or now - (x["at"] or 0) - (x["took"] or 0) <= HELPERS_S)]


def helpers_line(s, now=None):
    """"Helpers · 1 working: Explore: find the VAT code ✓, general-purpose: review the fix", or ""."""
    hs = helpers(s, now)
    busy = sum(x["ok"] is None for x in hs)
    return f"Helpers · {f'{busy} working' if busy else 'all done'}: " + ", ".join(
        f"{x.get('who') or 'helper'}: {_cut(x['label'], 40)}" + ("" if x["ok"] is None else " ✓" if x["ok"] else " ✗") for x in hs[-3:]) if hs else ""


def toolkit_line(s):
    """Dotpals' "Using" row: the skills, MCP tools and helper agents the session used, the most used first; "" when none."""
    k = s.get("kit") or {}
    top = lambda d: ", ".join(n for n, _ in sorted(d.items(), key=lambda kv: -kv[1])[:5])  # noqa: E731
    bits = ([f"skills {top(k['skills'])}"] if k.get("skills") else []) + ([f"tools {top(k['tools'])}"] if k.get("tools") else []) + \
        ([_n(k["helpers"], "helper agent")] if k.get("helpers") else [])
    return "Using · " + " · ".join(bits) if bits else ""


def _left_failing(s, once=False):
    """What the request left failing: a command whose last tries all failed (2 or more; with once, a test or build that failed once)."""
    runs = {}
    for x in s["steps"]:
        if x["kind"] == "RUN" and x.get("cmd") and x["ok"] is not None:
            runs.setdefault(" ".join(x["cmd"].split())[:200], []).append(_ok(x))
    for cmd, oks in reversed(list(runs.items())):
        n = next((i for i, ok in enumerate(reversed(oks)) if ok is not False), len(oks))  # its last tries that failed, in a row
        if n >= 2:
            return f"`{_cut(cmd, 60)}` still fails after {n} tries"
        if n == 1 and once and (evidence.is_test(cmd) or BUILD.search(cmd)):
            return f"`{_cut(cmd, 60)}` failed and wasn't fixed"
    return None


def why_stopped(s):
    """Why the request ended, in plain words, as Dotpals reads it from what happened (agents don't say), or None while it goes on."""
    if s.get("cut_at"):
        return "Stopped before it finished (interrupted)"
    if not s.get("done_at"):
        return None
    gave_up = _left_failing(s)
    if gave_up:
        return f"Stopped trying: {gave_up.replace(' still fails ', ' still failed ')}"
    if s["test_runs"] and s["test_runs"][-1] is False:
        return "Said it was done, but the tests are failing"
    if any(re.search(r"\?\s*\**\s*$", x) for x in re.split(r"(?<=[.!?])\s+", (s.get("said") or "").strip())[-2:]):
        return "Finished with a question for you"
    return "Finished: the agent said it was done"


def ended(it):
    """How a session of scan() ended, for its pill's badge: "failed" (its own last test run, or a command it gave up on, says so), "done", or
    None: at work, interrupted, or quiet without an end. Never guessed."""
    s = it["summary"]
    if it["state"] != "done" or s.get("cut_at"):
        return None
    return "failed" if _left_failing(s) or (s.get("test_runs") and s["test_runs"][-1] is False) else "done"


def claims_of(s):
    """Dotpals' claim check of the request's closing words against its log: files, tests, a commit, a push (core/evidence.py)."""
    if not s.get("done_at") or not s.get("said"):
        return []
    changed = list(s["files"]) + list((s.get("edits") or {})) + [p for x in s["steps"] if x["kind"] == "RUN" and x.get("cmd")
                                                                 for p in evidence.command_edits({"kind": "run", "done": True, "ok": x["ok"], "cmd": x["cmd"]})]
    ran = [("git commit", True)] * s["committed"] + [("git push", True)] * bool(s["pushed"])  # kept for the whole request, unlike its steps
    tests = {"ran": bool(s["test_runs"]), "ok": s["test_runs"][-1] if s["test_runs"] else None, "since": s["code_after"]}
    return evidence.claim_check(s["said"], changed, ran, tests)


def _ev_steps(s):
    """The request's kept runs and edits as core/evidence.py reads steps (its tests-weakened rule)."""
    out = []
    for x in s["steps"]:
        if x["kind"] == "RUN" and x.get("cmd") and x["ok"] is not None:
            out.append({"kind": "run", "at": x["at"] or 0, "cmd": x["cmd"], "done": True, "ok": x["ok"], "out": x.get("out") or ""})
        elif x["kind"] == "EDIT" and x.get("path") and x["ok"] is not False:
            out.append({"kind": "edit", "at": x["at"] or 0, "files": [x["path"]], "patch": x.get("patch") or {"minus": [], "plus": []}, "ok": x["ok"]})
    return out


def _commit_tested(s):
    """Whether the request's last commit came after a passing test run, with no code changed between; None when it made no commit."""
    steps = [x for x in s["steps"] if x["ok"] is not None]
    commits = [x for x in steps if x["kind"] == "RUN" and x["ok"] and x.get("cmd") and any(evidence.GIT_COMMIT.match(p) for p in evidence.parts(x["cmd"]))]
    if not commits:
        return None
    at = commits[-1]["at"] or 0
    runs = [x for x in steps if x["kind"] == "RUN" and x["test"] and (x["at"] or 0) < at]
    return bool(runs) and _ok(runs[-1]) is True and not any(
        x["kind"] == "EDIT" and (runs[-1]["at"] or 0) < (x["at"] or 0) < at and not evidence.NOT_CODE.search(x["label"]) for x in steps)


def readiness(s):
    """Dotpals' "Ready to merge?" for a finished request that changed code: the checks a reviewer would make. {"ready", "checks": [[ok,
    text]], "problems"} or None (still working, or no code changed). Only the tests the agent ran count: Monday can't see the owner's, or CI."""
    if not s.get("done_at") or not _code(s) or s.get("untrusted"):  # (untrusted: an agent's own report, not a log Monday read; until 2026-12-20 the
        return None                                                 # notch said "Ready to merge" on its word)
    ran = bool(s["test_runs"])
    checks = [[ran, "Tests ran" if ran else "No tests ran"]]
    if ran:
        since, last = s["code_after"], s["test_runs"][-1]
        checks += [[not since, f"Changed {', '.join(since[:3])}{f' +{len(since) - 3}' if len(since) > 3 else ''} after the last test run" if since
                    else "Tests ran after the last change"],
                   [last is True, ("Tests passed" if last else "Tests are failing" if last is False else "Test result unclear") +
                    (" (read by Jev: the output alone doesn't show it)" if s.get("jev_read") and last is not None else "")]]
        weak = last and evidence.weakened(_ev_steps(s), s.get("cwd"))
        if weak:  # green because the tests changed, not the code
            checks.append([False, f"Changed the tests to make them pass: {weak['text']}"])
    left = _left_failing(s, once=True)
    checks.append([not left, left or "No failures left behind"])
    risky = [f["text"] for f in flags_of(s) if f["level"] == "warn"]
    checks.append([not risky, risky[0] if risky else "Nothing risky"])
    tested = _commit_tested(s)
    if tested is not None:
        checks.append([tested, "The commit was tested" if tested else "Committed without a passing test run after the last change"])
    checks += [[False, evidence.claim_line(c)] for c in claims_of(s) if c["rule"] != "tests-pass"]  # the test checks above say why
    g = s.get("git")  # (git as it stands, read by Monday's watch when the request ended: git_now; 2026-12-05)
    if g and g.get("changed"):
        checks.append([False, f"Not committed yet: {uncommitted(g)}. A merge wouldn't include it"])
    problems = [text for ok, text in checks if not ok]
    return {"ready": not problems, "checks": checks, "problems": problems, "branch": (g or {}).get("branch")}


def readiness_line(r):
    """"✓ Ready to merge: …" or "! Not ready to merge: Tests are failing · Changed .env, which usually holds secrets", for the card."""
    if not r:
        return ""
    on = f" ({r['branch']})" if r.get("branch") else ""
    if r["ready"]:
        return f"✓ Ready to merge{on}: tests ran after the last change and passed, nothing risky"
    more = len(r["problems"]) - 3
    return f"! Not ready to merge{on}: " + " · ".join(r["problems"][:3]) + (f" · and {more} more" if more > 0 else "")


def check_words(s):
    """The Steps' Check: Ready to merge? as a checklist (else why it stopped and what it said it did that it didn't), then what's worth a
    second look. [] while there's nothing to say."""
    r = readiness(s)
    if r:
        out = [("Ready to merge" if r["ready"] else "Not ready to merge") + (f" · branch {r['branch']}" if r.get("branch") else "")] + [("✓ " if ok else "! ") + text for ok, text in r["checks"]]
    else:
        out = [x for x in [why_stopped(s)] if x] + ["! " + evidence.claim_line(c) for c in claims_of(s)]
    return out + [("! " if f["level"] == "warn" else "· ") + f["text"] for f in flags_of(s) if "! " + f["text"] not in out] + ["· " + w for w in git_moved(s)]


def trouble(s, stopping=False):
    """What is wrong with this request's tests, worth sending the agent back for (Dotpals' testTrouble, 2026-12-05): {"kind": "failing"
    (unless every failure was failing before its first change: found, not caused) | "unclear" (its last run can't be read) | "stale" (code
    changed after its last run) | "untested" (at Stop only: code changed, no test ran, in a session that ran them before: so the project
    has tests, and `command` is how), "words", "why"?, "command"?}, or None."""
    t, runs = s.get("tests"), s["test_runs"]
    named = lambda xs: ", ".join(xs[:4]) + (f" +{len(xs) - 4}" if len(xs) > 4 else "")  # noqa: E731
    if runs and t and t["ok"] is False:
        steps = _ev_steps(s)
        last = next((x for x in reversed(steps) if x["kind"] == "run" and evidence.is_test(x["cmd"])), None)
        if last and last.get("out") and evidence.only_old(evidence.verdict(last), evidence.failing_before(steps, s.get("cwd"))):
            return None
        r = evidence.reason(last.get("out")) if last and last.get("out") else None
        return {"kind": "failing", "words": t["evidence"], "why": f"{r['why']}{' (' + r['where'] + ')' if r.get('where') else ''}" if r else ""}
    if runs and runs[-1] is None:
        return {"kind": "unclear", "words": (t or {}).get("evidence") or "its output doesn't show the result"}
    since = s["code_after"] or ((t or {}).get("changed_since") or [] if runs else [])
    if runs and since:
        return {"kind": "stale", "words": named(since)}
    if stopping and not runs and s.get("test_cmd"):
        return {"kind": "untested", "command": s["test_cmd"], "words": named(_code(s))}
    return None


def stop_check(s, tries):
    """Claude Code wants to stop (its Stop hook): Dotpals' fix loop and claim check on the session's own log (2026-10-17; its stale, untested,
    unreadable and changed-tests rules 2026-12-05). -> {"reason": what it is sent back to do, else None to let it stop; "kind": "sent-back" |
    "gave-up" | "ask-you" | None, for the owner; "text": what the owner is told}. Only a request that changed code is held up; at most
    FIX_TRIES times (tries: this request's so far), changed tests once and an unreadable run once more besides."""
    none = {"reason": None, "kind": None, "text": None}
    if not _code(s):
        return none
    who, t = s.get("agent") or "The agent", s.get("tests")
    weak = t and t["ok"] and s["test_runs"] and evidence.weakened(_ev_steps(s), s.get("cwd"))
    if weak and not s.get("bluff_sent"):  # green because the tests changed, not the code: back once to put them back or say why
        s["bluff_sent"] = True
        return {"reason": f"Monday's check: you made the tests pass by changing them ({weak['text']}). Put the test back and fix the code, or "
                          "tell the owner why the test was wrong, before you finish.",
                "kind": "sent-back", "text": f"{who} changed the tests to make them pass. Sent it back to fix the code, or to say why the test was wrong."}
    tr, claim = trouble(s, stopping=True), evidence.claims_pass(s.get("said") or "")
    if tr and tr["kind"] == "unclear":
        if s.get("unclear_sent"):  # asked to run them again, and still unreadable: the owner looks
            return {**none, "kind": "ask-you", "text": f"Couldn't tell whether {who}'s tests passed ({tr['words']}). Please take a look."}
        s["unclear_sent"] = True
        return {"reason": f"Monday's check: it can't tell whether the last test run passed ({tr['words']}). Run the tests again without cutting "
                          "their output (no | tail, head or grep), so the counts and the exit code show, and say what they show.",
                "kind": "sent-back", "text": f"Couldn't tell if {who}'s tests passed. Asked it to run them again."}
    if tr and (tries >= FIX_TRIES or (tr["kind"] == "failing" and tries and not claim)):
        # sent back as often as it may be, or once and now it says how it stands: let go, and the owner told
        return {**none, "kind": "gave-up", "text": f"{who} stopped, but the tests still fail ({tr['words']}{': ' + tr['why'] if tr.get('why') else ''})."
                if tr["kind"] == "failing" else f"{who} stopped, but the tests weren't run after {'its changes' if tr['kind'] == 'untested' else 'its last change'}."}
    if tr and tr["kind"] == "failing":
        return {"reason": f"Monday's check: the tests failed after your change ({tr['words']}{': ' + tr['why'] if tr.get('why') else ''}). Fix the "
                          "code, not the tests, and run them again. If they were failing before your change too, say so plainly instead.",
                "kind": "sent-back", "text": f"{who} tried to finish with failing tests. Sent it back to fix them."}
    if tr and tr["kind"] == "stale":
        return {"reason": f"Monday's check: you changed {tr['words']} after the last test run. Run the tests again before you finish.",
                "kind": "sent-back", "text": f"{who} changed {tr['words']} after the last test run. Sent it back to run them."}
    if tr and tr["kind"] == "untested":
        return {"reason": f"Monday's check: you changed {tr['words']} but didn't run the tests. Run `{tr['command']}` before you finish.",
                "kind": "sent-back", "text": f"{who} changed {tr['words']} without running the tests. Sent it back to run `{tr['command']}`."}
    if claim and tries < FIX_TRIES and (not t or t["ok"] is None or t["changed_since"]):  # a pass it claims that its log doesn't show
        why = (f"{', '.join(t['changed_since'][:4])} changed after they last passed" if t and t["changed_since"] else
               "their output didn't show a pass" if t else "no test ran for this request")
        return {"reason": f"Monday's check: you said “{claim[:120]}”, but {why}. Run the tests and say what they show.",
                "kind": "sent-back", "text": f"{who} said the tests pass, but {why}. Sent it back to run them."}
    return none


def stop_reason(s, tries):
    """stop_check's reason alone (what the Stop hook hands back), or None."""
    return stop_check(s, tries)["reason"]


SHIP_WORDS = ((re.compile(r"\bgh\s+pr\s+create\b"), "open the pull request"), (re.compile(r"\bnpm\s+publish\b"), "publish"),
              (re.compile(r"\bgh\s+release\s+create\b"), "make the release"), (PUSH, "push"))


def gate_reason(s, cmd):
    """A commit, push, pull request or publish (its PreToolUse hook; evidence.ships, 2026-12-05: not `npm test && git commit`, which only
    commits when the tests pass), Dotpals' gate: ("deny", why) while the tests fail after this request's change (not when every failure was
    failing before it), ("ask", why) when no passing run came after it, else None. A request that changed no code isn't gated."""
    code = _code(s)
    if not code or not evidence.ships(cmd or ""):
        return None
    what, t, tr = next((w for rx, w in SHIP_WORDS if rx.search(cmd or "")), "commit"), s["tests"], trouble(s)
    if tr and tr["kind"] == "failing":
        return "deny", (f"Monday's gate: the tests failed after this change ({tr['words']}{': ' + tr['why'] if tr.get('why') else ''}). Fix them "
                        f"before you {what}, or ask the owner to {what} anyway.")
    if t and t["ok"] is False and not tr:
        return None  # failing before this request changed anything: found, not caused
    if not t or t["ok"] is None or t["changed_since"]:
        changed = t["changed_since"] if t and t["changed_since"] else code
        return "ask", f"Monday's gate: {', '.join(changed[:4])} changed and no passing test run came after. {what[0].upper() + what[1:]} anyway?"
    return None


_OWN_SECRET = re.compile(r"\b(?:password|passcode|passwort|otp|pin)\b\s*(?:is|:|=)?\s+(\S*\d\S*)|"
                         r"(?<!\S)(?!\S+@\S+\.[a-z])((?=\S*[a-z])(?=\S*\d)(?=\S*[@#$%^&*!~]\S)[\w@#$%^&*!~+=.-]{7,40})(?!\S)", re.I)


def own_secrets(texts, env=None):
    """What must never be published: password-like words in the owner's own messages (after "password", or letters, digits and a sign in one word: not
    a path, a web or mail address or code) and the secrets in .env. Only compared, on this PC."""
    found = {(m.group(1) or m.group(2)).strip(" .,;!?\"'") for t in texts for m in _OWN_SECRET.finditer(t or "")}
    return {v for v in found if len(v) >= 6} | {v for k, v in (env or {}).items() if len(v) >= (6 if "PASSWORD" in k else 12) and (evidence._SECRET_NAME.search(k) or "ngrok" in v)}


def leak_reason(cmd, cwd, secrets, only=None):
    """("ask", why) when what a commit or push would publish (the changed lines, new files, commits not pushed yet, the command) holds one of `secrets`, else
    None: what is published once can't be taken back (2026-12-24). `only`: of the changes, these files of `cwd` alone (Monday's own pull request)."""
    said = [os.path.join(cwd or "", os.path.expanduser(re.sub(r"^/([a-zA-Z])/", r"\1:/", p.strip("\"'")))) for p in re.findall(r"(?:\b(?i:cd|pushd|set-location)|\s-C)\s+(\"[^\"]+\"|'[^']+'|[^\s;&|]+)", cmd or "")]
    said = [Path(p) for p in (*said, cwd) if p and os.path.isabs(p) and os.path.isdir(p)]  # (never a folder of the same name beside Core: 2026-12-26, "cd docs && git commit")
    root = next((str(p) for p in said if any((d / ".git").exists() for d in (p, *p.parents))), said and str(said[0]))  # ("cd <a work folder> && ... && cd <the project> && git push")
    if not root or not secrets:
        return None
    end, late = time.monotonic() + LEAK_S, []

    def git(*a):
        try:
            r = subprocess.run([*probes.GIT, "-c", "core.quotepath=false", "-C", root, *a], capture_output=True, encoding="utf-8", errors="replace", timeout=max(0.1, min(GIT_TIMEOUT_S, end - time.monotonic())),
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return r.stdout if r.returncode == 0 else ""
        except subprocess.TimeoutExpired:  # (a full PC, a repository too big: asked about below)
            late.append(a[0])
        except (OSError, subprocess.SubprocessError):
            pass
        return ""
    if only is None:  # (its files are said from `cwd`: git's answers too, then)
        root = git("rev-parse", "--show-toplevel").strip() or root
    part = ["--", *(only or ())]
    lines, new = [("the command", x) for x in cmd.splitlines()], []
    for a in (*([] if only == [] else [["diff", "--relative", "-U0", "HEAD" if git("rev-parse", "-q", "--verify", "HEAD") else "--cached", *part]]),
              *([["log", "-p", "-U0", "--format=%x00%B", "HEAD", "--not", "--remotes"]] if git("remote").strip() else [])):
        where = "a commit message"
        for x in git(*a).splitlines():
            if x[:1] == "\0":  # (the next commit's message: a "-" there is a list, no line taken out)
                where, x = "a commit message", x[1:]
            if x.startswith("+++ "):
                where = x[6:]
            elif m := re.match(r"Binary files .* and b/(.+) differ$", x):  # (Windows PowerShell's ">" writes UTF-16: git calls it that)
                new.append(m[1])
            elif where == "a commit message" or not x.startswith("-"):
                lines.append((where, x))
    if only or only is None and re.search(r"\b(?:add|stage|publish|release)\b", cmd):  # (a new file stays here until it is added: no question about it before)
        new += git("ls-files", "-o", "--exclude-standard", *part).splitlines()
    if len(new) > 300:  # ponytail: a new file over 1 MB isn't looked at (asking about every picture would teach the owner to say yes)
        late.append("files")
    for f in new[:300]:
        if time.monotonic() > end:
            late.append("files")
            break
        p = Path(root) / f
        try:
            lines += [(f, x) for x in p.read_bytes().replace(b"\0", b"").decode("utf-8", "replace").splitlines()] if p.stat().st_size < 1_000_000 else []
        except OSError:
            pass
    hit = next(((w, x) for w, x in lines if any(v in x for v in secrets)), None)
    if not hit:
        return ("ask", "Monday's gate: I couldn't look at all of it (git is slow just now, or there are too many new files), so it may hold a password or key from the owner's own messages or .env. "
                       "Try again in a moment, or look at the changes first: once it is published it can't be taken back. Go on anyway?") if late else None
    where, line = hit
    for v in sorted(secrets, key=len, reverse=True):  # (the asking agent reads this too: the line, never the value or how long it is)
        line = line.replace(v, "•••")
    return "ask", (f"Monday's gate: {where} holds a password or key from the owner's own messages or .env, in the line: {line.lstrip('+').strip()[:120]} - "
                   "put an invented one there: once it is published it can't be taken back. Go on anyway?")


def guard_reason(sessions, me, path, now, window=GUARD_S):
    """The two-agents guard (its PreToolUse hook on an edit): another of the owner's sessions edited this file in the last `window` seconds
    (Settings: guard_minutes, GUARD_S by default). Why to ask first (or tell, by guard_mode), or None. sessions: {its log: its summary}; me:
    this session's log."""
    p = os.path.normcase(os.path.normpath(str(path or "")))
    if not os.path.isabs(p):
        return None
    for key, s in sessions.items():
        at = (s.get("edits") or {}).get(p)
        if at and key != me and now - at <= window and not _mondays(s):
            mins = max(1, round((now - at) / 60))
            return (f"Monday's guard: {s['agent']}{' in ' + s['project'] if s.get('project') else ''} edited {Path(path).name} {mins} min "
                    "ago in another session. Edit it here too?")
    return None


# -- 2026-12-05 (Phase 1, Dotpals' recap.js, story.js and statusline.js): tokens per request, Claude's context window, Copy /compact, git as it
# stands, two sessions on one file, and what the owner's other agents did (Share with your agents)
CLAUDE_LIMITS = MONDAY_DATA / "claude-limits.json"   # agent_hooks.statusline keeps each Claude Code session's context window size here
BIG_CONTEXT = 200_000      # Claude Code past this many tokens is on its 1M window (Dotpals' rule, when the status line didn't say)
COMPACT_PCT, COMPACT_USED = 0.6, 120_000   # Copy /compact is offered from 60% full, or 120k tokens when the window isn't known (Dotpals')
CROSS_S, CROSS_WITHIN_S, CROSS_MAX = 2 * 3600.0, 30 * 60.0, 4   # Share with your agents and the crossing note: the last 2 h, 30 min apart
GIT_TIMEOUT_S = 3.0
LEAK_S = 6.0               # leak_reason's git calls and new files together: its answer must be there before the agent's hook gives up on Monday (10 s) and lets it go
_window_cache = [None, {}]  # (claude-limits.json's mtime, its sizes)


def short(n):
    """52000 -> "52k", 1200000 -> "1.2M" (Dotpals' short)."""
    return f"{n / 1e6:.1f}".rstrip("0").rstrip(".") + "M" if n >= 1e6 else f"{round(n / 1e3)}k" if n >= 1e4 else \
        f"{n / 1e3:.1f}".rstrip("0").rstrip(".") + "k" if n >= 1e3 else str(n)


def tokens(s):
    """The tokens this request used, from its replies' own usage: {"input", "output", "cache_read", "cache_write", "replies"}, or None when
    the agent's log doesn't say (Claude Code's and Codex's do)."""
    k = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "replies": 0}
    for i, o, cr, cw in (s.get("usage") or {}).values():
        k["input"], k["output"], k["cache_read"], k["cache_write"], k["replies"] = k["input"] + i, k["output"] + o, k["cache_read"] + cr, k["cache_write"] + cw, k["replies"] + 1
    return k if k["replies"] else None


def token_line(k):
    """"52k tokens in · 3.1k out · 1.2M cached" or "": in is what the model read new (cache writes are new input too), cached what it read
    again from the cache (Dotpals' tokenLine). Nothing counted is nothing said."""
    if not k or not (k["input"] + k["cache_write"] + k["output"] + k["cache_read"]):
        return ""
    return " · ".join([f"{short(k['input'] + k['cache_write'])} tokens in", f"{short(k['output'])} out"] +
                      ([f"{short(k['cache_read'])} cached"] if k["cache_read"] else []))


def claude_window(session_id, path=None):
    """How many tokens fit in a Claude Code session's context, as its status line last said (agent_hooks.statusline), or None."""
    path = path or CLAUDE_LIMITS
    try:
        mt = os.stat(path).st_mtime
        if _window_cache[0] != mt:
            _window_cache[:] = [mt, json.loads(Path(path).read_text(encoding="utf-8")).get("sizes") or {}]
        w = _window_cache[1].get(str(session_id))
        return int(w) if w else None
    except (OSError, ValueError, TypeError):
        return None


def compact_offer(s):
    """Copy /compact is worth offering: the context is COMPACT_PCT full, or COMPACT_USED tokens when Monday doesn't know what fits."""
    c = s.get("context") or {}
    return bool(c.get("used")) and (c["used"] / c["window"] >= COMPACT_PCT if c.get("window") else c["used"] >= COMPACT_USED)


def compact_note(s):
    """A `/compact` command with a note on what to keep, from the session's own log (Dotpals' compactNote): the original request and the
    latest, the instructions between, what's still on the plan, the files changed, and how the tests stand."""
    clip = lambda x, n: _cut(x, n)  # noqa: E731
    asks = [e["asked"] for e in s.get("story") or [] if e.get("asked")] + ([s["asked"]] if s.get("asked") else [])
    original, goal = (asks[0], asks[-1]) if asks else (None, None)
    todo = [clip(t, 60) for t, st in s.get("plan") or [] if st not in ("completed", "done")][:4]
    files = list(reversed(list((s.get("edit_paths") or {}).values())))[:8] or list(s.get("files") or {})[:8]
    t, tr = s.get("tests"), trouble(s)
    tests = None
    if _code(s) and not s.get("test_runs") and not t:
        tests = "no tests run by the agent after changing code"
    elif tr and tr["kind"] == "stale":
        tests = f"tests passed, but {tr['words']} changed since; not tested since"
    elif t:
        tests = ("tests passed" if t["ok"] else "tests are failing" if t["ok"] is False else "the last test run was unclear") + \
            (f" ({t['evidence']})" if t.get("evidence") else "") + (f" ({s['test_cmd']})" if s.get("test_cmd") else "")
    between = [a for a in asks[1:-1]][-3:]
    parts = [f'Keep the original request and constraints: "{clip(original, 800)}"' if original and original != goal else None,
             "Recent instructions (newer ones override older ones): " + "; ".join(f'"{clip(a, 400)}"' for a in between) if between else None,
             f'Keep the current goal and constraints: "{clip(goal, 800)}"' if goal else None,
             "Still to do: " + "; ".join(todo) if todo else None,
             "Recent changed paths: " + ", ".join(clip(f, 160) for f in files) if files else None,
             f"Test evidence: {tests}" if tests else None]
    parts = [p for p in parts if p]
    return "/compact " + (". ".join(parts) + "." if parts else "Keep the current goal and the files changed so far.")


def git_now(cwd, run=subprocess.run):
    """The project's git as it stands: {"branch", "head", "changed": [paths not committed], "more"}, or None (not a repository, no git, too
    slow). Read only: `git status` and `git rev-parse`, never anything that writes."""
    if not cwd or not os.path.isdir(cwd):
        return None
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        st = run([*probes.GIT, "-C", str(cwd), "status", "--porcelain=v1", "-b", "--untracked-files=normal"], capture_output=True, text=True,
                 encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT_S, creationflags=flags)
        if st.returncode:
            return None
        head = run([*probes.GIT, "-C", str(cwd), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=GIT_TIMEOUT_S, creationflags=flags)
    except (OSError, subprocess.SubprocessError):
        return None
    lines = st.stdout.splitlines()
    top = lines[0][3:] if lines and lines[0].startswith("## ") else ""
    branch = None if top.startswith(("HEAD (no branch)", "No commits yet")) else top.split("...")[0].strip() or None
    changed = [ln[3:].split(" -> ")[-1].strip().strip('"') for ln in lines[1:] if len(ln) > 3]
    return {"branch": branch, "head": head.stdout.strip() or None if head.returncode == 0 else None, "changed": changed[:20],
            "more": max(0, len(changed) - 20)}


def git_moved(s):
    """What git says changed while the request ran, beside its own log (Dotpals' ground truth: git at its start and its end; 2026-12-20): its commits, and
    the files that changed but that it didn't edit itself. [] when the start wasn't seen, or a list was cut."""
    was, now = s.get("git_was"), s.get("git")
    if not was or not now or was.get("more") or now.get("more"):
        return []
    out = [f"Git went from {was['head']} to {now['head']} while it worked"] if was.get("head") and now.get("head") and was["head"] != now["head"] else []
    own = {re.split(r"[\\/]", n)[-1].lower() for n in [*s.get("files", {}), *(s.get("edits") or {})]}
    others = [p for p in now["changed"] if p not in was["changed"] and not p.endswith("/") and p.rsplit("/", 1)[-1].lower() not in own]
    if others:
        out.append(f"Also changed while it worked, not by its own edits (a command it ran, another agent or you): {', '.join(others[:3])}"
                   + (f" +{len(others) - 3}" if len(others) > 3 else ""))
    return out


def uncommitted(g):
    """"math.js, test/math.test.js +3" (Dotpals'), or ""."""
    if not g or not g.get("changed"):
        return ""
    n = len(g["changed"]) + (g.get("more") or 0)
    return ", ".join(g["changed"][:5]) + (f" +{n - 5}" if n > 5 else "")


def crossings(items, key, now, within=CROSS_WITHIN_S):
    """Dotpals' overlaps for one session: files it changed in the last CROSS_S that another of the owner's sessions changed within `within`
    of it. -> ["billing.ts was changed by Claude Code and Codex, 12 min apart: check they didn't undo each other"]."""
    me = next((it["summary"] for it in items if it["key"] == key), None)
    if not me:
        return []
    out = []
    for path, at in (me.get("edits") or {}).items():
        if not at or now - at > CROSS_S:
            continue
        for it in items:
            o = it["summary"]
            b = (o.get("edits") or {}).get(path)
            if it["key"] != key and b and abs(b - at) <= within and not _mondays(o):
                mins = max(1, round(abs(b - at) / 60))
                out.append(f"{Path((me.get('edit_paths') or {}).get(path) or path).name} was changed by {me.get('agent')} and {o.get('agent')}, "
                           f"{mins} min apart: check they didn't undo each other")
                break
    return out[:3]


def cross_recap(items, me, cwd, now, states=None, max_n=CROSS_MAX):
    """Dotpals' "Share with your agents": what the owner's other sessions did in the same project (by its folder's name) in the last CROSS_S,
    for a session starting there: {"text", "newest"} or None. Only one that changed files or ran tests is worth a line."""
    label = Path(str(cwd or "")).name.lower()
    if not label:
        return None
    lines, newest = [], 0.0
    others = [it for it in items if it["key"] != me and (it["summary"].get("project") or "").lower() == label and not _mondays(it["summary"])
              and now - (it["summary"].get("last") or 0) <= CROSS_S]
    for it in sorted(others, key=lambda it: -(it["summary"].get("last") or 0)):
        s = it["summary"]
        files = [Path((s.get("edit_paths") or {}).get(p) or p).name for p, at in (s.get("edits") or {}).items() if at and now - at <= CROSS_S]
        t = None if s.get("untrusted") else s.get("tests")  # (an agent's own word on its tests is passed on to no other)
        if not files and not t:
            continue  # only looked around
        newest = max(newest, s.get("last") or 0)
        mins = round((now - (s.get("last") or now)) / 60)
        status = "working now" if it.get("state") == "working" else f"last active {'just now' if mins < 1 else f'{mins} min ago' if mins < 60 else f'{round(mins / 60)}h ago'}"
        parts = ([f"changed {', '.join(files[-5:])}" + (f" and {len(files) - 5} more" if len(files) > 5 else "")] if files else []) + \
            ([("its last test run failed" if t["ok"] is False else "its tests passed" if t["ok"] else "its last test run was unclear") +
              (f" ({t['evidence']})" if t.get("evidence") else "")] if t else []) + ([f'it was asked: "{_cut(s["asked"], 80)}"'] if s.get("asked") else [])
        lines.append(f"- {s.get('agent') or 'Another agent'} (session {str(it['key'])[-12:-6]}, {status}): {'; '.join(parts)}.")
        if len(lines) >= max_n:
            break
    if not lines:
        return None
    return {"newest": newest, "text": "\n".join([f"Monday: other coding agents worked in this project ({Path(str(cwd)).name}) recently:", *lines,
                                                  "Check these files for their changes before editing them, and avoid undoing their work."])}


# -- the MCP server's answers (2026-12-05, Phase 2: Dotpals' bridge/mcp.js, its report.js and brief.js), read from the agents' own logs ---
MCP_RECENT_S = 2 * 3600.0   # agents_now: the sessions that worked this recently
MCP_SHOWN = 20              # requests a recap or today lists (the newest)
ONLY_THEIRS = "Only tests an agent ran count: Monday can't see the ones you run yourself, or CI."


def history(cache, since, now=None, logs=None):
    """Every one of the owner's sessions whose log changed since `since`, newest first, as scan's items with "entries": its requests that
    started since then, the one going on last (marked current). Read through the watch's cache (a log's last TAIL_BYTES the first time),
    so a long session's oldest requests may not be in it. ponytail: tail-limited, read whole on demand if that ever matters."""
    now = now or time.time()
    out = []
    for agent, path in logs if logs is not None else log_files():
        try:
            mtime = os.stat(path).st_mtime
            if mtime < since or "subagents" in path:
                continue
            s = summary(path, cache, agent)
        except (OSError, ValueError):
            continue
        if _mondays(s):
            continue
        entries = [e for e in s["story"] + ([{**_entry(s), "current": True}] if s.get("asked") else []) if (e.get("started") or 0) >= since]
        out.append({"key": path, "state": state(s, mtime, now), "summary": s, "mtime": mtime, "entries": entries})
    for it in [x for x in antigravity(now, recent=now - since) + cursor(now, recent=now - since) + opencode(now, recent=now - since)
               if x["summary"].get("agent") not in OFF] if logs is None else ():  # (2026-12-20: offered in its list of agents, never in it)
        s, at = it["summary"], it["summary"].get("started") or 0
        out.append({**it, "entries": [{**_entry(s), "current": True, "started": at if at >= since else it["mtime"], "thin": True}] if s.get("asked") else []})
    for it in ingested(since, now) if logs is None else ():  # (what agents reported themselves, marked untrusted: Agent history shows it)
        s = it["summary"]
        out.append({**it, "entries": [e for e in s["story"] + ([{**_entry(s), "current": True}] if s.get("asked") else []) if (e.get("started") or 0) >= since]})
    return sorted(out, key=lambda x: -x["mtime"])


def _norm(p):
    return os.path.normcase(os.path.normpath(str(p))).rstrip("\\/") if p else ""


def _near(cwd, project):
    """How close a session's folder is to the project's (Dotpals'): 3 the same, 2 inside it, 1 around it, 0 apart; the home folder or a
    drive's root holds every project, so a session started there is near none."""
    a, b = _norm(cwd), _norm(project)
    wide = lambda p: p == _norm(HOME) or re.fullmatch(r"[a-z]:", p or "") is not None  # noqa: E731
    if a == b:
        return 3
    if wide(a) or wide(b):
        return 0
    return 2 if a.startswith(b + os.sep) else 1 if b.startswith(a + os.sep) else 0


def mcp_pick(items, project=None, session=None, cwd=None):
    """The sessions a tool's `session` (its id, or the first characters of it) or `project` (a folder's path, else a name) picks, the closest
    first, then the newest; with neither, the folder the asking agent runs in (`cwd`)."""
    if session:
        return [it for it in items if Path(it["key"]).stem.startswith(session) or str(it["key"]).startswith(session)]
    if project and not re.search(r"[\\/]", project):
        return [it for it in items if (it["summary"].get("project") or "").lower() == project.strip().lower()]
    where = project or cwd
    if not where:
        return list(items)
    scored = [(_near(it["summary"].get("cwd"), where) if it["summary"].get("cwd") else
               3 * ((it["summary"].get("project") or "").lower() == Path(where).name.lower()), i, it) for i, it in enumerate(items)]
    return [it for n, _i, it in sorted((x for x in scored if x[0]), key=lambda x: (-x[0], x[1]))]


def mcp_none(items, project=None, session=None, cwd=None):
    if session:
        return f"Monday has no session {session}. agents_now lists the recent ones."
    known = list(dict.fromkeys(it["summary"].get("cwd") or it["summary"].get("project") for it in items if it["summary"].get("cwd") or it["summary"].get("project")))[:8]
    return f"Monday has seen no agent working in {project or cwd or 'this folder'}." + (f" Projects it knows: {', '.join(known)}. Pass one as `project`." if known else "")


def session_id(it):
    return Path(str(it["key"])).stem if not str(it["key"]).startswith(("cursor:", "opencode:", "agy:")) else str(it["key"])


def _named(it):
    s = it["summary"]
    return f"{s.get('agent') or 'An agent'} in {s.get('project') or 'an unknown folder'}"


def _ago(at, now):
    m = round((now - (at or now)) / 60)
    return "just now" if m < 1 else f"{m} min ago" if m < 60 else f"{round(m / 60)}h ago" if m < 48 * 60 else f"{round(m / 1440)} days ago"


def _when(at, now):
    midnight = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    return time.strftime("%H:%M", time.localtime(at)) if at >= midnight else time.strftime("%b %d %H:%M", time.localtime(at))


def mcp_header(it, now):
    """"Claude Code in shop: finished 3 min ago (session 1f2e…)", with why it stopped when that's news."""
    s, st = it["summary"], it["state"]
    why = why_stopped(s)
    state_ = "working" if st == "working" else (f"{'finished' if s.get('done_at') else 'stopped'} {_ago(it['mtime'], now)}" +
                                                 (f": {why}" if why and not why.startswith("Finished: ") else ""))
    return f"{_named(it)}: {state_} (session {session_id(it)})"


def tests_line(s):
    """"Tests passed · 48 passed · billing.ts changed since: not tested", or None (no test ran in the session)."""
    t = s.get("tests")
    if not t:
        code = _code(s)
        return f"No tests run · {_n(len(code), 'code file')} changed" if code else None
    said = "Tests passed" if t["ok"] else "Tests unclear" if t["ok"] is None else "Tests failed"
    return said + (f" · {t['evidence']}" if t.get("evidence") else "") + \
        (f" · {', '.join(t['changed_since'][:3])} changed since: not tested" if t["ok"] and t["changed_since"] else "")


def failed_why(s):
    """Why the last test run failed, from its output: "Why: expected 3, got -1 (test/math.test.js:5)", or ""."""
    t = s.get("tests")
    run = next((x for x in reversed(s.get("steps") or []) if x["kind"] == "RUN" and x["test"] and x.get("out")), None)
    r = evidence.reason(run["out"]) if t and t["ok"] is False and run else None
    return f"Why: {r['why']}{' (' + r['where'] + ')' if r.get('where') else ''}" if r else ""


def entry_sentence(e):
    """One request in one plain sentence (Dotpals' simple): "Changed 2 files · Tests failed once, then passed · Committed · Pushed"."""
    bits = [f"Changed {_n(len(e['files']), 'file')}" if e.get("files") else "No files changed"]
    if e.get("test_runs"):
        bits.append(_tests(e["test_runs"]))
    elif e.get("code"):
        bits.append("No tests run")
    bits += ["Committed"] * bool(e.get("committed")) + ["Pushed"] * bool(e.get("pushed"))
    return " · ".join(bits)


def entry_lines(e):
    """A request's result: its sentence, then what's worth a look (tests changed to pass, claims, risky steps) and why its tests failed."""
    return [entry_sentence(e)] + (["⚠ Tests passed only after they were changed"] if e.get("faked") else []) + \
        [f"⚠ {c}" for c in e.get("claims") or []] + [f"⚠ {r}" for r in (e.get("risky") or [])[:3]] + \
        ([f"Why: {e['failed_why']}"] if e.get("failed_why") else [])


def report_card(items):
    """Dotpals' agent report card: each agent's numbers over its requests (items' entries), busiest first. Per agent: requests; changed
    code (finished requests); held (tested after the last change and passed, not faked); untested; faked; claims; circles; tries per fixed
    failure; tokens per request; new tokens (input, cache writes, output: cache reads cost a fraction) per change that held up, and on
    changes that didn't; time. Monday's logs don't say which reply came after a failure, so Dotpals' "tokens on retries" isn't here."""
    by = {}
    for it in items:
        if it["summary"].get("untrusted"):
            continue  # (an agent's own report of its work: never on its report card)
        by.setdefault(it["summary"].get("agent") or "An agent", []).extend(it["entries"])
    out = []
    for agent, es in by.items():
        if not es:
            continue  # (its log changed in the period, but no request of its started in it)
        a = {"name": agent, "requests": len(es), "changed": 0, "held": 0, "untested": 0, "faked": 0, "claims": 0, "circles": 0, "fix_tries": None,
             "tokens": None, "per_held": None, "wasted": None, "total": None, "time": 0.0}
        fixes, used, held_cost, wasted = [], [], [], 0
        for e in es:
            a["time"] += e.get("took") or 0
            a["circles"] += bool(e.get("circles"))
            fixes += e.get("fix_tries") or []
            k = e.get("tokens")
            new = k["input"] + k["cache_write"] + k["output"] if k else None
            if k:
                used.append(k)
            if not e.get("done_at"):
                continue
            a["claims"] += len(e.get("claims") or [])
            a["faked"] += bool(e.get("faked"))
            if not e.get("code"):
                continue
            a["changed"] += 1
            a["held"] += bool(e.get("held"))
            a["untested"] += bool(e.get("untested"))
            if new is not None:
                if e.get("held"):
                    held_cost.append(new)
                else:
                    wasted += new
        if fixes:
            a["fix_tries"] = sum(fixes) / len(fixes)
        if used:
            a["tokens"] = {k: round(sum(u[k] for u in used) / len(used)) for k in ("input", "output", "cache_read", "cache_write")} | {"replies": len(used)}
            a["total"] = sum(u["input"] + u["cache_write"] + u["output"] for u in used)
            a["per_held"] = round(sum(held_cost) / len(held_cost)) if held_cost else None
            a["wasted"] = wasted
        out.append(a)
    return sorted(out, key=lambda a: (-a["requests"], -a["changed"]))


def report_rows(card):
    """The card's rows: (label, [(text, warn) per agent]); the second is the headline (did the code it changed hold up)."""
    pct = lambda n, of: f"{round(n / of * 100)}%" if of else ""  # noqa: E731
    row = lambda label, cell: (label, [cell(a) for a in card])  # noqa: E731
    return [row("Requests", lambda a: (str(a["requests"]), False)),
            row("Changed code, tested and passed", lambda a: (f"{a['held']} of {a['changed']} ({pct(a['held'], a['changed'])})" if a["changed"] else "—",
                                                              a["changed"] > 0 and a["held"] < a["changed"])),
            row("Changed code, not tested after", lambda a: (str(a["untested"]), a["untested"] > 0)),
            row("Tries to fix a failure", lambda a: ("—" if a["fix_tries"] is None else f"{a['fix_tries']:.1f}", False)),
            row("Tests changed to pass", lambda a: (str(a["faked"]), a["faked"] > 0)),
            row("Claims that didn't happen", lambda a: (str(a["claims"]), a["claims"] > 0)),
            row("Went in circles", lambda a: (str(a["circles"]), a["circles"] > 0)),
            row("Tokens per request", lambda a: (token_line(a["tokens"]) if a["tokens"] else "—", False)),
            row("New tokens per change that held up", lambda a: (short(a["per_held"]) if a["per_held"] is not None else "—", False)),
            row("New tokens on changes that didn't", lambda a: (f"{short(a['wasted'])}" + (f" ({pct(a['wasted'], a['total'])})" if a["total"] else "")
                                                                if a["wasted"] is not None else "—",
                                                                bool(a["total"]) and (a["wasted"] or 0) / a["total"] >= 0.25)),
            row("Time on requests", lambda a: (_dur(a["time"]) if a["time"] else "—", False))]


def report_markdown(title, card):
    """The card as Markdown: a table, one column per agent, for a PR, a standup or a post."""
    if not card:
        return f"## {title}\n\nNo agent work in this period."
    cell = lambda c: (("⚠ " if c[1] else "") + c[0]).replace("|", "\\|")  # noqa: E731
    lines = [f"## {title}", "", "| | " + " | ".join(a["name"] for a in card) + " |", "|---|" + "|".join("---:" for _ in card) + "|"]
    lines += [f"| {label} | " + " | ".join(cell(c) for c in cells) + " |" for label, cells in report_rows(card)]
    n = sum(a["requests"] for a in card)
    return "\n".join(lines + ["", f"_{_n(n, 'request')} · read from what the agents did (their steps and test output), not what they said. "
                                    "Only tests an agent ran count._"])


def brief_markdown(title, items):
    """Dotpals' morning brief or weekly recap as Markdown, per project: what the agents did (requests, files changed, tokens), what's
    unfinished (stopped, given up, failing, a question for you), what's failing now, and what's worth a check (tests changed to pass,
    claims that didn't happen). "" sections are left out."""
    projects = {}
    for it in items:
        if it["entries"]:
            projects.setdefault(it["summary"].get("project") or "a project", []).append(it)
    if not projects:
        return f"## {title}\n\nNo agent work in this period."
    out = [f"## {title}"]
    for name, its in projects.items():
        es = [e for it in its for e in it["entries"]]
        files = {f for e in es for f in e["files"]}
        used = [e["tokens"] for e in es if e.get("tokens")]
        k = {x: sum(u[x] for u in used) for x in ("input", "output", "cache_read", "cache_write")} if used else None
        out += ["", f"### {name}", f"- Did: {_n(len(es), 'request')} · {_n(len(files), 'file')} changed" + (f" · {token_line(k)}" if k else "")]
        left = [f"{it['summary'].get('agent')}: {_cut(e['asked'] or '', 80)} ({e['why'] or 'stopped'})" for it in its for e in it["entries"]
                if e.get("why") and not e["why"].startswith("Finished: the agent")]
        failing = [f"{it['summary'].get('agent')}: {tests_line(it['summary'])}" for it in its
                   if (t := it["summary"].get("tests")) and (t["ok"] is False or (t["ok"] and t["changed_since"]))]
        check = [f"{it['summary'].get('agent')}: {_cut(e['asked'] or '', 60)}: " + ("tests changed to pass" if e.get("faked") else "; ".join(e["claims"]))
                 for it in its for e in it["entries"] if e.get("faked") or e.get("claims")]
        out += [f"- Unfinished: {x}" for x in left[:5]] + [f"- Failing now: {x}" for x in failing[:5]] + [f"- Worth a check: {x}" for x in check[:5]]
    return "\n".join(out)


# -- the agents history window (2026-12-08, Phase 3: Dotpals' dashboard, in Monday's window) -----------------------------------------------
# Read from the agents' own logs on each ask (history(), story's whole read), nothing kept: the sessions, each request as Simple (its result)
# or Detailed (its own turns), its Markdown with the evidence, the files, the log and a replay, the overview, the report card, the map, the recap.
LOG_TURNS = 600        # a session's log in the window: its last turns (a whole read; steps grouped as the notch shows them)
SAID_MAX = 2000        # an agent's last words, as a request shows them
TREE_MAX = 300         # files in one agent's tree on the map


def _hit(e, q):
    """A request a search finds: every word of it in what was asked, the agent's last words, a command it ran or a file's name."""
    text = " ".join([e.get("asked") or "", e.get("said") or "", e.get("test_label") or "", *(r[0] for r in e.get("ran") or [])] + list(e.get("files") or [])).lower()
    return all(w in text for w in str(q or "").lower().split())


THIN = "Its app's own table gives only its name, its folder and when it worked: no steps, files or tests."
MATTERS = re.compile(r"\b(build|compile|commit|push|merge|install|publish|deploy|migrat\w*|lint|format|release)\b", re.I)


def request_markdown(e, agent=None, project=None):
    """One request as Markdown (Dotpals' Copy as Markdown): what was asked, its result, each test run with its evidence (✅ ran and passed,
    ❌ failed, ❔ unclear, ⚪ not run after the change), the files, and what's worth a look. Read from the log, not from what the agent said."""
    what = " · ".join(x for x in (agent, project) if x)
    if e.get("thin"):
        return "\n".join([f"### {_cut(e.get('asked') or 'A chat', 100)}", ""] + ([f"_{what}_", ""] if what else []) + [f"- {THIN}"])
    out = [f"### {_cut(e.get('asked') or 'A request', 100)}", ""] + ([f"_{what}_", ""] if what else []) + [f"- Result: {entry_sentence(e)}"]
    cmd = _cut(e.get("test_label") or "Tests", 80)  # (how it ran them, as its log names the run: a command, or the agent's words for it)
    runs = e.get("test_runs") or []
    words_ = e.get("run_words") or []
    for i, r in enumerate(runs):
        last, said = i == len(runs) - 1, words_[i] if i < len(words_) else ""
        why = e["failed_why"] if last and e.get("failed_why") else said
        out.append(f"- ✅ {cmd}: passed" + (f" ({said})" if said else "") if r else f"- ❔ {cmd}: {said or 'the output did not say'}" if r is None else
                   f"- ❌ {cmd}: failed" + (f" ({why})" if why else ""))
    done = [x for x in e.get("ran") or [] if not x[2] and x[1] is not None and (x[1] is False or MATTERS.search(x[0]))]  # (what else it ran that counts)
    out += [f"- {'✅' if x[1] else '❌'} `{_cut(x[0], 100)}`: {'ran' if x[1] else 'failed'}" for x in done[-8:]]
    if e.get("code") and (not runs or e.get("untested")):
        out.append("- ⚪ Not run after the last change" if runs else "- ⚪ No tests run")
    files = e.get("files") or {}
    if files:
        out.append("- Files: " + ", ".join(f"{n} (+{a} −{r})" for n, (a, r) in list(files.items())[:20]) + (" …" if len(files) > 20 else ""))
    out += ["- ⚠ Tests passed only after they were changed"] * bool(e.get("faked")) + [f"- ⚠ {c}" for c in e.get("claims") or []]
    out += [f"- ⚠ {r}" for r in (e.get("risky") or [])[:3]] + ([f"- Stopped: {e['why']}"] if e.get("why") else [])
    return "\n".join(out)


def entry_view(e, agent=None, project=None):
    """A request as the window shows it: its fields, its lines (Simple) and its Markdown."""
    return {**e, "said": _cut(e["said"], SAID_MAX) if e.get("said") else e.get("said"),
            "tokens": token_line(e["tokens"]) if e.get("tokens") else None, "lines": [THIN] if e.get("thin") else entry_lines(e),
            "markdown": request_markdown(e, agent, project)}


def session_row(it, q=None):
    """One session in the history's list: who, where, when, its requests (those a search finds), their files and how its tests stand."""
    s = it["summary"]
    es = [e for e in it["entries"] if not q or _hit(e, q)]
    used = [e["tokens"] for e in es if e.get("tokens")]
    return {"key": it["key"], "agent": s.get("agent"), "project": s.get("project"), "cwd": s.get("cwd"), "name": s.get("name"),
            "untrusted": bool(s.get("untrusted")),
            "state": it["state"], "mtime": it["mtime"], "started": min([e.get("started") or it["mtime"] for e in es] or [it["mtime"]]),
            "requests": len(es), "files": len({f for e in es for f in e.get("files") or {}}),
            "tests": tests_line(s) if s.get("tests") else None,
            "tokens": token_line({k: sum(u[k] for u in used) for k in ("input", "output", "cache_read", "cache_write")}) if used else None,
            "asked": [_cut(e.get("asked") or "", 120) for e in es][-3:] or ([_cut(s["asked"], 120)] if s.get("asked") else []),
            "entries": [entry_view(e, s.get("agent"), s.get("project")) for e in es]}


def overview(items, since, now=None):
    """Dotpals' overview for the period: tiles, requests per day by agent, each agent's lane (its requests over time, how each ended) and
    requests by project."""
    now = now or time.time()
    es = [(it["summary"].get("agent") or "An agent", it["summary"].get("project") or "a project", e) for it in items for e in it["entries"]]
    used = [e["tokens"] for *_x, e in es if e.get("tokens")]
    day0 = datetime.fromtimestamp(since).replace(hour=0, minute=0, second=0, microsecond=0)
    days = []
    while day0.timestamp() <= now:
        days.append({"date": day0.strftime("%Y-%m-%d"), "agents": {}})
        day0 += timedelta(days=1)
    for agent, _p, e in es:
        d = datetime.fromtimestamp(e.get("started") or now).strftime("%Y-%m-%d")
        for row in days:
            if row["date"] == d:
                row["agents"][agent] = row["agents"].get(agent, 0) + 1
    lanes = {}
    for it in items:  # (a request with no end: on till now if its session is working, else till its log last changed)
        working = it["state"] == "working"
        for e in it["entries"]:
            end = "held" if e.get("held") else "failed" if (e.get("test_runs") or [None])[-1] is False else \
                "untested" if e.get("untested") else "working" if working and e.get("current") and not e.get("done_at") else "done"
            stop = e.get("done_at") or (now if working and e.get("current") else it["mtime"])
            lanes.setdefault(it["summary"].get("agent") or "An agent", []).append([max(since, e.get("started") or since), max(since, stop), end])
    projects = {}
    for _a, p, _e in es:
        projects[p] = projects.get(p, 0) + 1
    changed = [e for *_x, e in es if e.get("code") and e.get("done_at")]
    return {"since": since, "now": now, "days": days, "lanes": lanes, "projects": sorted(projects.items(), key=lambda kv: -kv[1]),
            "tiles": {"sessions": sum(1 for it in items if it["entries"]), "requests": len(es),
                      "files": len({(p, f) for _a, p, e in es for f in e.get("files") or {}}), "changed": len(changed),
                      "held": sum(bool(e.get("held")) for e in changed), "untested": sum(bool(e.get("untested")) for e in changed),
                      "tokens": short(sum(u["input"] + u["cache_write"] + u["output"] for u in used)) if used else None}}


def map_view(items, since):
    """Dotpals' map: the files more than one session changed in the period (where agents crossed: each session's agent and project, and
    when it last changed it), and each agent's changed files as a tree under its projects' folders."""
    touched, trees = {}, {}
    for it in items:
        s = it["summary"]
        paths, edits = s.get("edit_paths") or {}, s.get("edits") or {}
        for norm, at in edits.items():
            if (at or 0) < since:
                continue
            full, root = paths.get(norm) or norm, s.get("cwd") or ""
            if not root or not _under(full, root):
                continue  # (the project's own files: not a scratch file, a note or a memory file elsewhere)
            touched.setdefault(norm, []).append({"agent": s.get("agent"), "project": s.get("project"), "at": at, "path": full, "key": it["key"]})
            rel = os.path.relpath(full, root)
            tree = trees.setdefault(s.get("agent") or "An agent", {}).setdefault(s.get("project") or "a project", set())
            if len(tree) < TREE_MAX:
                tree.add(rel.replace("\\", "/"))
    crossed = [{"path": v[-1]["path"], "sessions": sorted(v, key=lambda x: x["at"] or 0)} for v in touched.values() if len({x["key"] for x in v}) > 1]
    return {"crossed": sorted(crossed, key=lambda c: -(c["sessions"][-1]["at"] or 0)),
            "trees": {a: {p: sorted(fs) for p, fs in ps.items()} for a, ps in trees.items()}}


def requests_of(path, agent):
    """Every request of one session, its log read whole (story's read, not only today's), with its summary: ([], None) for an agent
    without a log of turns (Antigravity, Cursor, opencode: their rows say what there is)."""
    if str(path).startswith("ingest:") and path in INGESTED:  # (what an agent reported itself: as it was kept)
        s = INGESTED[path]["summary"]
        return s["story"] + ([{**_entry(s), "current": True}] if s["asked"] else []), s
    if agent not in READERS:
        return [], None
    s = _place(agent, path, READERS[agent](read_new(path, 0)[0]))
    return s["story"] + ([{**_entry(s), "current": True}] if s["asked"] else []), s


def chapters(entries, turns):
    """Each request's place in the log: the index of the turn where the owner asked it (matched by its words, in order), or None when the
    log's last LOG_TURNS don't reach back to it. Its chapter (Detailed) is its turns up to the next request's."""
    asks = [i for i, t in enumerate(turns) if t["who"] == "you"]
    out, j = [], 0
    for e in entries:
        want = " ".join(str(e.get("asked") or "").split())[:60].lower()
        hit = next((k for k in range(j, len(asks)) if want and " ".join(turns[asks[k]]["text"].split())[:60].lower() == want), None)
        out.append(asks[hit] if hit is not None else None)
        j = hit + 1 if hit is not None else j
    return out


def files_view(entries, s):
    """The session's files: each with the requests that changed it, the lines added and removed, and where it is when its log says."""
    full = {Path(p).name: p for p in ((s or {}).get("edit_paths") or {}).values()}
    by = {}
    for i, e in enumerate(entries):
        for name, (a, r) in (e.get("files") or {}).items():
            f = by.setdefault(name, {"name": name, "path": full.get(name), "added": 0, "removed": 0, "requests": []})
            f["added"], f["removed"] = f["added"] + a, f["removed"] + r
            f["requests"].append(i)
    return sorted(by.values(), key=lambda f: -len(f["requests"]))


def session_markdown(agent, project, entries):
    """A whole session as Markdown (Export): its requests, oldest first, each with its evidence."""
    head = f"## {agent or 'An agent'}" + (f" · {project}" if project else "")
    return "\n\n".join([head] + ([request_markdown(e) for e in entries] or ["No requests in its log."]))


def since_of(v, now=None):
    """`since`: minutes ago ("90") or a time ("2026-10-04T09:00") -> epoch s; ValueError otherwise."""
    v = str(v or "").strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", v):
        return max(0.0, (now or time.time()) - float(v) * 60)  # (never before 1970: Windows can't say such a time)
    try:
        return datetime.fromisoformat(v).timestamp()
    except ValueError:
        raise ValueError('since: give minutes ("90") or a time ("2026-10-04T09:00")')


def mcp_text(tool, args, live, hist, now=None, cwd=None, git=None):
    """What one of the MCP server's read-only tools answers (Dotpals' bridge/mcp.js), from the owner's sessions: `live` (scan over
    MCP_RECENT_S: what goes on now) and `hist` (history over the tool's period; a callable since -> items, read only when the tool needs
    it). git(cwd) -> git_now's answer. check_my_work and handoff_note are Monday's own (they need more than this): mcp_check."""
    now = now or time.time()
    a = {k: str(v).strip() for k, v in (args or {}).items() if v is not None and str(v).strip()}
    midnight = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    if tool == "agents_now":
        recent = [it for it in live if now - it["mtime"] < MCP_RECENT_S]
        if not recent:
            return "No agent has worked in the last 2 hours."
        blocks = []
        for it in recent[:10]:
            s = it["summary"]
            lines = [mcp_header(it, now), f"  Asked: “{_cut(s.get('asked') or '(no request seen)', 160)}”"]
            if it["state"] == "working":
                last = next((x for x in reversed(s.get("steps") or []) if x["label"]), None)
                verb = {"EDIT": "Editing ", "READ": "Reading ", "SEARCH": "Searching ", "AGENT": "A helper: "}.get(last["kind"], "") if last else ""
                lines.append(f"  Now: {verb}{last['label']}" if last else "  Now: thinking…")  # (a run says itself, as words() has it)
            elif s.get("asked"):
                lines += [f"  {'Result: ' if i == 0 else ''}{x}" for i, x in enumerate(entry_lines(_entry(s)))]
            t = tests_line(s)
            if t:
                lines.append(f"  {t}")
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks + ([f"and {_n(len(recent) - 10, 'older session')}"] if len(recent) > 10 else []))
    if tool in ("test_status", "ready_to_merge"):
        picked = mcp_pick(live, a.get("project"), a.get("session"), cwd)
        if tool == "ready_to_merge" and a.get("branch"):
            picked = [it for it in picked + list(live) if (it["summary"].get("git") or {}).get("branch") == a["branch"]]
            if not picked:
                return f"Monday hasn't seen an agent finish work on branch {a['branch']}. It notes the branch when an agent's request ends in a git repository."
        if not picked:
            return mcp_none(live, a.get("project"), a.get("session"), cwd)
        it, s = picked[0], picked[0]["summary"]
        if tool == "test_status":
            return "\n".join(x for x in [mcp_header(it, now), tests_line(s) or "No code changed and no tests ran in this session.", failed_why(s)] if x)
        g = git(s.get("cwd")) if git and s.get("cwd") else s.get("git")
        top = [mcp_header(it, now)] + ([f"On branch {g['branch']}" + (f" at {g['head']}" if g.get("head") else "")] if g and g.get("branch") else [])
        r = readiness({**s, "done_at": s.get("done_at") or s.get("last"), "git": g})
        if not r:
            return "\n".join(top + ["Nothing changed yet: no code changed in this request."] + ([f"Not committed (git): {uncommitted(g)}"] if g and g.get("changed") else []))
        return "\n".join(top + (["Still working, so this is how it stands right now:"] if it["state"] == "working" else []) +
                         ["✅ Ready to merge" if r["ready"] else "⚠ Not ready to merge"] + [("✓ " if ok else "✗ ") + text for ok, text in r["checks"]] + [ONLY_THEIRS])
    if tool in ("recap", "today", "risky_steps"):
        since = midnight if tool == "today" else since_of(a["since"], now) if a.get("since") else 0 if a.get("session") else now - 86400
        items = hist(since)
        picked = mcp_pick(items, a.get("project"), a.get("session"), cwd)
        if not picked:
            return mcp_none(items, a.get("project"), a.get("session"), cwd)
        title = _named(picked[0]) if a.get("session") else picked[0]["summary"].get("project") or "this project"
        rows = sorted(((it, e) for it in picked for e in it["entries"]), key=lambda x: x[1].get("started") or 0)
        when_ = f" since {_when(since, now)}" if since else ""
        if tool == "risky_steps":
            found = [(it, e, r) for it, e in rows for r in e.get("risky") or []]
            if not found:
                return f"Nothing risky from {title}{when_}."
            return "\n".join([f"{title}: {_n(len(found), 'risky step')}{when_}"] +
                             [f"{_when(e.get('started') or now, now)} · {_named(it)}: {r}" for it, e, r in found[-30:]])
        if not rows:
            return f"Nothing from {title}{' today' if tool == 'today' else when_}."
        if tool == "today":
            agents = {}
            for it, e in rows:
                agents.setdefault(it["summary"].get("agent"), []).append((it, e))
            out = [f"Today in {title}"]
            for agent, es in agents.items():
                files = {f for _it, e in es for f in e["files"]}
                k = [e["tokens"] for _it, e in es if e.get("tokens")]
                used = token_line({x: sum(u[x] for u in k) for x in ("input", "output", "cache_read", "cache_write")}) if k else ""
                out.append("\n".join([f"{agent}: {_n(len(es), 'request')} · {_n(len(files), 'file')} changed · "
                                      f"{_n(sum(len(e['test_runs']) for _it, e in es), 'test run')}" + (f" · {used}" if used else "")] +
                                     [f"  {_when(e.get('started') or now, now)} “{_cut(e['asked'] or '', 120)}”\n" + "\n".join(f"    {x}" for x in entry_lines(e))
                                      for _it, e in es[-MCP_SHOWN:]]))
            return "\n\n".join(out)
        shown = rows[-MCP_SHOWN:]
        return "\n\n".join([f"{title}: {_n(len(rows), 'request')}{when_}" + (f" (the last {len(shown)} below)" if len(shown) < len(rows) else "")] +
                           ["\n".join([f"{_when(e.get('started') or now, now)} · {_named(it)}: “{_cut(e['asked'] or '', 160)}”"] + [f"  {x}" for x in entry_lines(e)] +
                                      ([f"  Files: {', '.join(list(e['files'])[:8])}" + (f" +{len(e['files']) - 8} more" if len(e["files"]) > 8 else "")] if e["files"] else []) +
                                      ([f"  Tokens: {token_line(e['tokens'])}"] if e.get("tokens") else [])) for it, e in shown])
    if tool == "report_card":
        since = since_of(a["since"], now) if a.get("since") else midnight - 6 * 86400
        items = hist(since)
        picked = mcp_pick(items, a.get("project"), None, None) if a.get("project") else items
        if a.get("project") and not picked:
            return mcp_none(items, a.get("project"))
        return report_markdown(f"Agent report card{' · ' + a['project'] if a.get('project') else ''} · since {_when(since, now)}", report_card(picked))
    if tool == "brief":
        if a.get("period") not in (None, "day", "week"):
            raise ValueError('period: "day" or "week"')
        week = a.get("period") == "week"
        items = hist(midnight - (6 if week else 1) * 86400)
        picked = mcp_pick(items, a.get("project"), None, None) if a.get("project") else items
        return brief_markdown(("The last 7 days" if week else "Since yesterday") + (f" · {a['project']}" if a.get("project") else ""), picked)
    raise ValueError(f"Monday has no tool {tool}.")


def mcp_check(live, now=None, cwd=None, project=None, session=None, client=None, git=None):
    """check_my_work, as Dotpals' reads it (2026-12-05): the asking agent's own session in this project, as a reviewer would (tests after
    the last change, passed and not because a test changed, nothing failing left, nothing risky, what git says isn't committed) -> its
    answer, or None when Monday can't find the session (Monday.mcp then runs the project's tests itself, as before)."""
    now = now or time.time()
    mine = mcp_pick(live, project, session, cwd)
    it = next((x for x in mine if client and client in (x["summary"].get("agent") or "").lower().replace(" ", "")), None) or (mine[0] if mine else None)
    if not it:
        return None
    s, of = it["summary"], f"{_named(it)}, session {session_id(it)}"
    if any(x["kind"] == "RUN" and x["test"] and x["ok"] is None for x in (s.get("steps") or [])[-3:]):
        return f"Your tests are still running, as far as Monday knows ({of}). Wait for them to finish, then call check_my_work again."
    g = git(s.get("cwd")) if git and s.get("cwd") else None
    tr, line = trouble(s), tests_line(s)
    r = readiness({**s, "done_at": s.get("done_at") or s.get("last"), "git": g})
    t = s.get("tests")
    old = bool(t and t["ok"] is False and s["test_runs"] and not tr)
    problems = list(r["problems"]) if r else ([line] if t and t["ok"] is not True and not old else [])
    if old:
        problems = [p for p in problems if p != "Tests are failing" and "failed and wasn't fixed" not in p and "still fails after" not in p]
    notes = (["The failing tests were failing before this session changed anything, so they aren't yours to fix unless the owner asks: tell them."]
             if old else []) + ([f"Not committed yet (git): {uncommitted(g)}."] if g and g.get("changed") and not r else [])
    if not problems:
        return "\n".join([f"Looks done ({of}): " + ("for your part" if old else "tests passed after the last change, nothing risky" if r else
                                                     "no code changed that Monday saw") + "." + (f" {line}." if line else "")] + notes)
    nxt = ("Fix the failing tests, then run them again and call check_my_work again." if tr and tr["kind"] == "failing" else
           "Run the tests, then call check_my_work again." if (tr and tr["kind"] in ("stale", "untested")) or (r and not s["test_runs"]) else
           "Run the tests again so their output shows how many passed and failed (no pipe), then call check_my_work again." if tr and tr["kind"] == "unclear" else
           "Fix these, or tell the owner why they're fine, then call check_my_work again.")
    return "\n".join([f"Not done yet ({of}):"] + [f"✗ {p}" for p in problems] + ([line] if line and r else []) + [x for x in [failed_why(s)] if x] + notes + [nxt])


def stuck(s, now):
    """Dotpals' "going in circles", while a request is still going: the same command failed STUCK_TIMES times and its last try failed too,
    or an edit to one file did; or that file keeps changing back and forth (an edit putting back what an earlier one took out, and taking
    out what it put in, STUCK_FLIPS times); or nothing has worked for STUCK_QUIET_S though it keeps trying (2+ steps failed since). A step
    still running may settle it, and a log quiet for STUCK_QUIET_S isn't going any more: no alert then. -> (a key, told once per request,
    and the words) or None."""
    steps = [x for x in s.get("steps") or [] if x["kind"] in ("RUN", "EDIT")]
    if s.get("done_at") or not steps or steps[-1]["ok"] is None or now - max(x["at"] or 0 for x in steps) > STUCK_QUIET_S:
        return None
    runs = {}
    for x in steps:
        if x["kind"] == "RUN" and x.get("cmd"):
            runs.setdefault(" ".join(x["cmd"].split())[:200], []).append(x)
        elif x["kind"] == "EDIT":
            runs.setdefault(("edit", x["label"]), []).append(x)
    for cmd, xs in runs.items():
        failed = sum(x["ok"] is False for x in xs)
        if failed >= STUCK_TIMES and xs[-1]["ok"] is False:
            what = f"Editing `{cmd[1]}`" if isinstance(cmd, tuple) else f"`{_cut(cmd, 60)}`"
            return f"repeat:{cmd}", f"Going in circles? {what} still fails after {failed} tries"
    undone, done = {}, []
    for x in steps:
        if x["kind"] == "EDIT" and x["ok"] and x.get("swap"):
            path, gone, put = x["swap"]
            if (path, put, gone) in done:
                undone[x["label"]] = undone.get(x["label"], 0) + 1
            done.append(x["swap"])
    name, n = max(undone.items(), key=lambda kv: kv[1], default=(None, 0))
    if n >= STUCK_FLIPS:  # one key for the reason, whichever file: told once per request (Dotpals')
        return "flip", f"`{name}` keeps changing back and forth: an edit undone {n} times"
    ok_at = max([x["at"] or 0 for x in steps if x["ok"]] or [s.get("started") or 0])
    failed_since = [x for x in steps if x["ok"] is False and (x["at"] or 0) > ok_at]
    if ok_at and now - ok_at >= STUCK_QUIET_S and len(failed_since) >= 2:
        return f"quiet:{ok_at}", f"Nothing has worked for {round((now - ok_at) / 60)} minutes: {len(failed_since)} steps failed since"
    return None


def clashes(sessions, now):
    """Dotpals' two agents, one file: two of the owner's sessions edited the same file within GUARD_S of each other. -> [(a key, told once,
    the words: "Codex is editing billing.ts, which Claude Code (shop) changed 2 min ago")]."""
    out, seen = [], {}
    for key, s in sessions.items():
        for path, at in (s.get("edits") or {}).items():
            seen.setdefault(path, []).append((at or 0, key, s))
    for path, hits in seen.items():
        hits.sort(key=lambda h: h[0])
        for (a_at, a_key, a), (b_at, b_key, b) in zip(hits, hits[1:]):
            if a_key != b_key and b_at - a_at <= GUARD_S and now - b_at <= GUARD_S and not _mondays(a) and not _mondays(b):
                mins = max(1, round((b_at - a_at) / 60))
                out.append((f"clash:{path}:{a_key}:{b_key}", f"{b['agent']} is editing {Path(path).name}, which {a['agent']}"
                            f"{' (' + a['project'] + ')' if a.get('project') else ''} changed {mins} min ago"))
    return out


def alerts(items, now, told):
    """The alerts not told yet for scan()'s sessions: going in circles, then two agents on one file. told (kept by the caller) remembers
    each one told, its last 200. -> the AGENT_ALERT data: [{"kind", "text", "agent", "project"}]."""
    found = [("stuck", it["summary"], (it["key"], it["summary"].get("started"), why[0]), why[1]) for it in items if (why := stuck(it["summary"], now))]
    found += [("clash", {}, (key,), words) for key, words in clashes({it["key"]: it["summary"] for it in items}, now)]
    out = []
    for kind, s, key, words in found:
        if key not in told:
            told[key] = now
            out.append({"kind": kind, "text": words, "agent": s.get("agent"), "project": s.get("project")})
    for k in list(told)[:-200]:
        del told[k]
    return out


def brief(now=None, logs=None):
    """Dotpals' morning brief: what the owner's agents did since yesterday began, per project: its requests, the ones left unfinished, tests
    failing or untested, claims of passing tests the log doesn't show. Read from the logs changed since then (their last TAIL_BYTES)."""
    now = now or time.time()
    since = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp() - 86400
    projects = {}
    for agent, path in logs if logs is not None else log_files():
        try:
            mtime = os.stat(path).st_mtime
            if mtime < since or "subagents" in path:
                continue
            s = READERS[agent](read_new(path)[0])
        except (OSError, ValueError):
            continue
        if _mondays(s):
            continue
        entries = [e for e in s["story"] + ([_entry(s)] if s.get("asked") else []) if (e.get("started") or 0) >= since]
        if not entries:
            continue
        pr = projects.setdefault(s.get("project") or "a project", {"requests": 0, "unfinished": 0, "failing": False, "check": 0})
        pr["requests"] += len(entries)
        if s.get("asked") and not s.get("done_at") and now - mtime > LIVE_S:
            pr["unfinished"] += 1
        code = [n for n in s["files"] if not evidence.NOT_CODE.search(n)]
        t = s.get("tests")
        if (t and t["ok"] is False) or (code and (not t or t["changed_since"])):
            pr["failing"] = True
        if evidence.claims_pass(s.get("said") or "") and not (t and t["ok"] and not t["changed_since"]):
            pr["check"] += 1
    return projects


def brief_line(projects, label="Since yesterday"):
    """One line for the notch, as Dotpals' pal says it: "Since yesterday: 9 requests in 2 projects · 1 unfinished · tests failing or
    untested in shop · 2 things to check", or "" when nothing happened."""
    if not projects:
        return ""
    n = sum(p["requests"] for p in projects.values())
    left, check = sum(p["unfinished"] for p in projects.values()), sum(p["check"] for p in projects.values())
    failing = [name for name, p in projects.items() if p["failing"]]
    return " · ".join(x for x in (f"{label}: {_n(n, 'request')} in {_n(len(projects), 'project')}", f"{left} unfinished" if left else "",
                                  f"tests failing or untested in {', '.join(failing[:3])}" + (f" +{len(failing) - 3}" if len(failing) > 3 else "") if failing else "",
                                  f"{_n(check, 'thing')} to check" if check else "") if x)


def _file_path(uri):
    """A workspace's file:/// URI as a path on this PC ("file:///E:/monday" -> "E:/monday"), or None."""
    from urllib.parse import unquote, urlparse
    u = urlparse(str(uri or ""))
    p = unquote(u.path)
    return (p[1:] if re.match(r"^/[A-Za-z]:", p) else p) if u.scheme == "file" and p else None


def _rows(db, sql, args=()):
    """An app's own SQLite table, read-only (never written): its rows, or [] when it can't be read now (missing, locked, another shape)."""
    try:
        c = sqlite3.connect(f"{Path(db).as_uri()}?mode=ro", uri=True, timeout=1)
        try:
            return c.execute(sql, args).fetchall()
        finally:
            c.close()
    except (sqlite3.Error, ValueError):
        return []


def _db_item(agent, key, t, working, done, name=None, asked=None, cwd=None, started=None):
    """A session read from an app's table, not a log (who, what and the state; its steps aren't read), as scan's item; None for Monday's
    own runs. Its key isn't a file: chat_view and story say nothing for it."""
    s = _new(agent)
    s.update(name=(name or "").strip() or None, asked=(asked or name or "").strip() or None, cwd=cwd or None, started=started)
    s["project"] = Path(cwd).name if cwd else None
    if _mondays(s):  # (Monday's own runs of a CLI, in data/cli-chat)
        return None
    s["done_at"] = t if done and not working else None
    return {"key": key, "state": "working" if working else "done" if s["done_at"] else "idle", "summary": s, "mtime": t}


def antigravity(now=None, dbs=AGY_DBS, recent=RECENT_S):
    """Antigravity's conversations changed in the last RECENT_S: working while its run isn't idle, done once it is after the owner asked."""
    now, rows = now or time.time(), {}
    for db in dbs:
        for r in _rows(db, "SELECT conversation_id, title, preview, last_modified_time, status, not_fully_idle, killed, workspace_uris,"
                           " last_user_input_time FROM conversation_summaries"):
            t = _ts(r[3]) or 0
            if now - t <= recent and t >= (rows.get(r[0]) or (0,))[0]:
                rows[r[0]] = (t, *r[1:])
    out = []
    for cid, (t, title, preview, _, status, busy, killed, uris, asked_at) in rows.items():
        try:
            where = json.loads(uris or "[]")
        except ValueError:
            where = []
        working = bool((status and status != AGY_IDLE or busy) and not killed)
        out.append(_db_item("Antigravity", f"antigravity:{cid}", t, working, not killed and bool(title or preview), title, title or preview,
                            _file_path(where[0]) if where else None, _ts(asked_at)))
    return [x for x in out if x]


def cursor(now=None, db=CURSOR_DB, recent=RECENT_S):
    """Cursor's chats changed in the last RECENT_S: working while it generates, done once completed (stopped by the owner: idle)."""
    now, out = now or time.time(), []
    for cid, value in _rows(db, "SELECT composerId, value FROM composerHeaders WHERE lastUpdatedAt >= ? AND coalesce(isSubagent, 0) = 0"
                                " AND coalesce(isArchived, 0) = 0", ((now - recent) * 1000,)):
        try:
            h = json.loads(value or "{}")
            d = json.loads((_rows(db, "SELECT value FROM cursorDiskKV WHERE key = ?", (f"composerData:{cid}",)) or [("{}",)])[0][0] or "{}")
        except (ValueError, TypeError):
            continue
        if h.get("isDraft"):
            continue
        working = d.get("status") == "generating" or bool(d.get("generatingBubbleIds"))
        where = ((h.get("workspaceIdentifier") or {}).get("uri") or {}).get("fsPath")
        out.append(_db_item("Cursor", f"cursor:{cid}", (h.get("lastUpdatedAt") or 0) / 1000, working, d.get("status") == "completed",
                            h.get("name"), h.get("name") or h.get("subtitle"), where))
    return [x for x in out if x]


def opencode(now=None, db=OPENCODE_DB, recent=RECENT_S):
    """opencode's sessions changed in the last RECENT_S: working while a message came after its last idle, done once idle again (opencode
    stamps time_idle and idle_outcome when a run succeeds, fails or is interrupted: each is a finish)."""
    now, out = now or time.time(), []
    sec = lambda v: (v or 0) / 1000 if (v or 0) > 1e11 else (v or 0)  # noqa: E731  (milliseconds in its rows)
    for sid, title, where, updated, idle, last in _rows(db, "SELECT s.id, s.title, s.directory, s.time_updated, s.time_idle, (SELECT max("
                                                            "m.time_created) FROM session_message m WHERE m.session_id = s.id) FROM session_v2 s"
                                                            " WHERE s.parent_id IS NULL AND s.time_archived IS NULL"):
        t = max(sec(updated), sec(idle), sec(last))
        if now - t <= recent:
            working = bool(last) and (idle is None or last > idle)
            out.append(_db_item("opencode", f"opencode:{sid}", t, working, idle is not None, title, title, where))
    return [x for x in out if x]


LOOK_S = 12.0  # a caller that looks every few seconds (scan's `quick`) has the folders searched this often: a new session shows up that much later


def _stamp(p):
    try:
        st = os.stat(p)
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def scan(cache=None, now=None, recent=RECENT_S, quick=None):
    """The sessions whose logs changed in the last RECENT_S, newest first: [{"key", "state", "summary", "mtime"}]. cache (a dict kept by
    the caller) holds each log's last (mtime, size, where its read ended, summary): a log that didn't change isn't read again, one that
    grew is read from where it ended, its summary carried on. quick (a dict kept by the caller): between two searches of the folders
    (LOOK_S) only the logs that were recent then, and an app's table only when its file changed (all of it took 0.4 s of processor, 2026-12-24)."""
    now, cache, quick = now or time.time(), cache if cache is not None else {}, quick if quick is not None else {}
    look, out, live = not 0 <= now - quick.get("at", 0) < LOOK_S, [], []
    for agent, p in log_files() if look else [x for x in quick["files"] if x[0] not in OFF]:
        try:
            st = os.stat(p)
        except OSError:
            continue
        if now - st.st_mtime > recent or "subagents" in p:
            continue
        live.append((agent, p))
        try:
            s = summary(p, cache, agent)
        except OSError:
            continue
        if not _mondays(s):
            out.append({"key": p, "state": state(s, st.st_mtime, now), "summary": s, "mtime": st.st_mtime})
    stamp = [_stamp(f"{db}{end}") for db in (*AGY_DBS, CURSOR_DB, OPENCODE_DB) for end in ("", "-wal")]
    if look or stamp != quick["stamp"]:
        quick.update(stamp=stamp, apps=antigravity(now) + cursor(now) + opencode(now))
    if look:
        quick.update(at=now, files=live)
    out += [x for x in quick["apps"] if x["summary"].get("agent") not in OFF] + ingested(now - recent, now)
    return sorted(out, key=lambda x: -x["mtime"])


def log_files():
    """Every log of the agents Monday watches: (agent, path), those the owner turned off left out (OFF)."""
    return [(a, p) for a, pattern in LOGS if a not in OFF for p in glob.glob(pattern, recursive=True)]


# Any agent (2026-12-08, Phase 4; Dotpals' generic adapter): an agent Monday has no reader for reports its own activity to POST /api/agents/ingest
# (this computer only). It shows like the others (the notch, Agent history), but it is the agent's own word, not a log Monday read: marked
# untrusted, it never satisfies a gate, check_my_work, an MCP answer or the report card. Kept in memory only, the newest INGEST_MAX.
INGEST_MAX, INGEST_TEXT = 20, 4000
INGEST_KINDS = ("prompt", "run", "edit", "read", "search", "result", "said", "done")
INGESTED = {}  # "ingest:<agent>:<session>" -> {"mtime", "summary"}


def ingest(ev, now=None):
    """One activity an agent reports itself -> its session's key; ValueError for a kind it doesn't know. ev: {agent, session, kind, text
    (what was asked, the command, its output, its words), cwd, path (an edit or a read), id (a run and its result), ok (a result)}."""
    now = now or time.time()
    kind = ev.get("kind")
    if kind not in INGEST_KINDS:
        raise ValueError(f"kind: one of {', '.join(INGEST_KINDS)}")
    name = re.sub(r"[^\w .+-]", "", str(ev.get("agent") or ""))[:40].strip() or "An agent"
    sess = re.sub(r"[^\w.-]", "", str(ev.get("session") or ""))[:64] or "default"
    key = f"ingest:{name}:{sess}"
    s = (INGESTED.get(key) or {}).get("summary") or {**_new(name), "untrusted": True}
    text, path, sid = str(ev.get("text") or "")[:INGEST_TEXT], str(ev.get("path") or "")[:400], str(ev.get("id") or "")[:64] or None
    if ev.get("cwd") and not s.get("cwd"):
        s["cwd"] = str(ev["cwd"])[:400]
        s["project"] = Path(s["cwd"]).name
    s["last"] = now
    if kind == "prompt" and text.strip():
        _request(s, text.strip(), now)
    elif kind == "run":
        _step(s, "RUN", text.splitlines()[0][:160] if text.strip() else "a command", sid, evidence.is_test(text), bool(PUSH.search(text)), cmd=text)
    elif kind == "edit":
        _step(s, "EDIT", Path(path or "?").name, sid)
        _edited(s, path or "?", [], [])
    elif kind == "read":
        _step(s, "READ", Path(path or "?").name, sid, path=path or None)
    elif kind == "search":
        _step(s, "SEARCH", text[:160], sid)
    elif kind == "result":
        _result(s, sid, ev.get("ok") is not False, now, text)
    elif kind == "said" and text.strip():
        s["said"] = " ".join(text.split())[:2000]
    elif kind == "done" and s["started"]:
        s["done_at"], s["took"] = now, round(now - s["started"], 1)
    INGESTED[key] = {"mtime": now, "summary": s}
    for k in sorted(INGESTED, key=lambda k: INGESTED[k]["mtime"])[:-INGEST_MAX]:
        del INGESTED[k]
    return key


def ingested(since, now):
    """The reported sessions changed since `since`, as scan's items (none while the owner turned "Any agent" off)."""
    return [] if "Any agent" in OFF else [{"key": k, "state": state(v["summary"], v["mtime"], now), "summary": v["summary"], "mtime": v["mtime"]}
                                          for k, v in list(INGESTED.items()) if v["mtime"] >= since]


CHAT_TURNS = 16  # a session's chat in the notch: its last turns (its thinking is a turn between them since 2026-11-04, its steps since 2026-11-19)
STEP_VERB = {"run": "Ran", "edit": "Edited", "read": "Read", "search": "Searched for", "web": "Looked up", "agent": "Asked a helper:", "tool": "Used"}


def tool_step(name, i):
    """One of Claude Code's tool calls as a step of its chat -> (kind, what), or None for one that isn't work to show (its to-do, a skill)."""
    i = i if isinstance(i, dict) else {}
    if name in ("Bash", "PowerShell"):
        cmd = str(i.get("command") or "")
        return "run", i.get("description") or (cmd.splitlines()[0] if cmd else "a command")
    if name in ("Edit", "MultiEdit", "Write", "NotebookEdit"):
        return "edit", Path(str(i.get("file_path") or i.get("notebook_path") or "")).name or "a file"
    if name == "Read":
        return "read", Path(str(i.get("file_path") or "")).name or "a file"
    if name in ("Grep", "Glob"):
        return "search", i.get("pattern") or ""
    if name in ("WebFetch", "WebSearch"):
        return "web", i.get("url") or i.get("query") or ""
    if name in ("Agent", "Task"):
        return "agent", i.get("description") or i.get("subagent_type") or "a helper"
    if name in ("TodoWrite", "Skill", "ToolSearch") or name.endswith("update_plan"):
        return None
    return "tool", name.split("__")[-1].replace("_", " ")


def codex_step(code):
    """One of Codex's calls (a patch, a shell command) as a step -> (kind, what)."""
    if isinstance(code, dict) and isinstance(code.get("command"), list):  # (local_shell_call's action)
        return "run", " ".join(map(str, code["command"]))[:160]
    if isinstance(code, str) and code.lstrip().startswith("{"):  # (a function call's JSON arguments: {"cmd": …} or {"command": ["bash", "-lc", …]})
        try:
            code = json.loads(code)
        except ValueError:
            pass
    if isinstance(code, dict) and (code.get("cmd") or code.get("command")):
        c = code.get("cmd") or code.get("command")
        c = c[-1] if isinstance(c, list) and c else c
        return "run", str(c).strip().splitlines()[0][:160] if str(c).strip() else "a command"
    code = code if isinstance(code, str) else json.dumps(code)
    if "*** Begin Patch" in code:
        return "edit", ", ".join(Path(f).name for f in _PATCH_FILE.findall(code)) or "a patch"
    m = _CMD.search(code)
    cmd = (m.group(2).encode().decode("unicode_escape", "ignore") if m else code).strip()
    return "run", cmd.splitlines()[0] if cmd else "a command"


@functools.lru_cache(maxsize=256)  # (the notch reads a session's chat again every second: a long edit is compared once)
def _edit_counts(old, new):
    minus, plus = _changed(old, new)
    return len(plus), len(minus)


def step_counts(call):
    """(lines added, lines removed) of a Claude Code edit's input or a Codex patch, for its step's words ("Edited app.py  +3 −1"), or None where the log
    doesn't hold both sides of it: no count rather than a wrong one (2026-12-03, Coucou 0.9.1's, MIT)."""
    if isinstance(call, dict):
        edits = call.get("edits") if isinstance(call.get("edits"), list) and call["edits"] else [call]
        if not all(isinstance(e, dict) and isinstance(e.get("old_string"), str) and isinstance(e.get("new_string"), str) and not e.get("replace_all")
                   for e in edits):  # (replace_all: as often as the file had it, which the log doesn't say)
            return None
        return tuple(map(sum, zip(*(_edit_counts(e["old_string"], e["new_string"]) for e in edits))))
    if not isinstance(call, str) or "*** Begin Patch" not in call or "*** Delete File" in call:
        return None
    lines = call.split("*** Begin Patch", 1)[1].split("*** End Patch", 1)[0].splitlines()
    got = sum(x.startswith("+") for x in lines), sum(x.startswith("-") for x in lines)
    return got if any(got) else None


def _counted(c):
    return f"  +{c[0]} −{c[1]}" if c else ""


def steps_head(items):
    """A run of steps in one line, as the Claude app heads them: "Ran 3 commands, edited app.py, read 2 files  +3 −1" (the lines its edits added and
    removed, when every one of them says so: step_counts)."""
    n = lambda k: sum(1 for x, *_ in items if x == k)  # noqa: E731
    files = list(dict.fromkeys(w for k, w, _ in items if k == "edit"))
    counts = [c for k, _, c in items if k == "edit"]
    parts = [f"ran {n('run')} command{'s' if n('run') != 1 else ''}" if n("run") else "",
             f"edited {', '.join(files[:2])}{f' and {len(files) - 2} more' if len(files) > 2 else ''}" if files else "",
             (f"read {next(w for k, w, _ in items if k == 'read')}" if n("read") == 1 else f"read {n('read')} files") if n("read") else "",
             f"searched {n('search')} time{'s' if n('search') != 1 else ''}" if n("search") else "",
             f"looked up {n('web')} page{'s' if n('web') != 1 else ''}" if n("web") else "",
             f"asked {n('agent')} helper{'s' if n('agent') != 1 else ''}" if n("agent") else "",
             f"used {n('tool')} tool{'s' if n('tool') != 1 else ''}" if n("tool") else ""]
    head = ", ".join(x for x in parts if x)
    return head[:1].upper() + head[1:] + _counted(tuple(map(sum, zip(*counts))) if counts and all(counts) else None)
NOTE_MARK ="A message from the user, typed in Monday's notch:"  # the owner's words Monday's hooks hand a session (Monday.take_notes)
NOTE_MARKS = (NOTE_MARK, "A message from the user, typed in Monday's notch while you worked:")  # (and as it read until 2026-10-22)


def _note_in(r):
    """The owner's words Monday's hooks handed a session (NOTE_MARKS), from the record Claude Code wrote for them: Stop's feedback (a meta
    user message), PreToolUse's added context (an attachment) or the wake hook's note (a task notification: an attachment's prompt, or
    a user message); None for any other record (never the agent's own words, nor a tool's output that quotes them)."""
    a = r.get("attachment") or {}
    c = (r.get("message") or {}).get("content") if r.get("type") == "user" and not r.get("isCompactSummary") else \
        a.get("content") or a.get("prompt") if r.get("type") == "attachment" else None
    for s in c if isinstance(c, list) else [c]:
        s = s.get("text") if isinstance(s, dict) else s
        mark = next((m for m in NOTE_MARKS if isinstance(s, str) and m in s), None)
        if mark:
            return s.split(mark, 1)[1].strip()
    return None


def chat_turns(path, agent, n=CHAT_TURNS):
    """chat_view's turns alone: the words, without its steps."""
    return chat_view(path, agent, n, steps=False)["turns"]


def chat_view(path, agent, n=CHAT_TURNS, steps=True):
    """A watched session's chat for the notch (the owner, 2026-10-17: "if the Claude is working, show the Claude chat there"): {"turns": its
    last n turns, oldest first, [{"who": "you" | agent | "thinking", "text"}]: the owner's words, the agent's own and, in their place, its
    thinking where its log keeps the words (the owner, 2026-11-03: "what are they thinking?"), from its log's tail (not its tools);
    "thinking": "shown"; "hidden" (the log has thinking with no words to read: Codex's encrypted reasoning, a signed block with none); None
    (no thinking in the log: it is off, or this agent's log doesn't carry it, as Gemini CLI's here)}. A log gets a whole block at a time,
    so these words come as its log gets them, never word by word."""
    out, seen, calls, found = [], set(), {}, []  # calls: a tool call's id -> (its turn, its command); found: (a turn, what happened there)
    if agent not in READERS:  # (Antigravity: no log of turns, see antigravity)
        return {"turns": [], "thinking": None}

    def result(cid, ok, text):
        """A step's result, for the replay's marks (2026-12-20; Dotpals' replay.js): how its tests went, or that it failed."""
        turn, cmd = calls.pop(cid, (None, ""))
        if turn is None:
            return
        if evidence.is_test(cmd):
            v = evidence.verdict({"done": True, "ok": ok, "out": evidence.clip(text or ""), "cmd": cmd})
            found.append((turn, f"tests {v['state']}"))
        elif not ok:
            found.append((turn, "a step failed"))

    def add(who, text):
        text = (text or "").strip()
        if text:
            if out and out[-1]["who"] == who and who != "you":  # one answer said in several pieces is one turn
                out[-1]["text"] += "\n" + text
            else:
                out.append({"who": who, "text": text})

    def thought(text):
        seen.add("shown" if str(text or "").strip() else "hidden")
        add("thinking", text)

    def step(got, call=None, cid=None):  # a tool call: one run of steps between its words, opened and closed in the notch
        if not got or not steps:
            return
        if not (out and out[-1]["who"] == "steps"):
            out.append({"who": "steps", "items": []})
        cmd = str((call or {}).get("command") or (call or {}).get("cmd") or "") if isinstance(call, dict) else str(call or "") if got[0] == "run" else ""
        if cid:
            calls[cid] = (out[-1], cmd)
        if cmd and any(f["level"] == "warn" for f in evidence.flags([(cmd, None)])):
            found.append((out[-1], "worth a second look"))
        out[-1]["items"].append((got[0], " ".join(str(got[1] or "").split())[:160], step_counts(call) if got[0] == "edit" else None))
    for r in read_new(path, None)[0]:
        if isinstance(r, list) and agent == "Kilo Code":  # its task: the first words and "user_feedback" are the owner's
            for i, m in enumerate(x for x in r if isinstance(x, dict) and x.get("type") == "say"):
                kind = m.get("say")
                if kind == "user_feedback" or (kind == "text" and i == 0):
                    add("you", m.get("text"))
                elif kind in ("text", "completion_result"):
                    add(agent, m.get("text"))
                elif kind == "reasoning":
                    thought(m.get("text"))
            continue
        if isinstance(r, dict) and agent == "Kiro":  # one request: the owner's prompt, then its words
            add("you", str(((r.get("input") or {}).get("data") or {}).get("userPrompt") or "") if isinstance((r.get("input") or {}).get("data"), dict) else "")
            for a in r.get("actions") or []:
                if isinstance(a, dict) and a.get("actionType") == "say" and isinstance(a.get("output"), dict):
                    add(agent, a["output"].get("message"))
                elif isinstance(a, dict) and a.get("actionType") == "reasoning" and isinstance(a.get("output"), dict):
                    thought(a["output"].get("message"))
            continue
        if not isinstance(r, dict):
            continue
        if agent == "Copilot CLI":  # (2026-12-08) its events: the owner's messages, its reasoning and words, its tools as steps
            d = r.get("data") if isinstance(r.get("data"), dict) else {}
            if r.get("type") == "user.message":
                add("you", _owner_text(str(d.get("content") or "")))
            elif r.get("type") == "assistant.message":
                if str(d.get("reasoningText") or "").strip():
                    thought(d["reasoningText"])
                add(agent, str(d.get("content") or ""))
            elif r.get("type") == "tool.execution_start":
                step(copilot_step(d.get("toolName") or "", d.get("arguments")), d.get("arguments"))
            continue
        msg, p = r.get("message") or {}, r.get("payload") or {}
        note = _note_in(r) if agent == "Claude Code" else None
        if note:  # what the owner wrote from the notch, where Claude Code read it
            add("you", note)
        elif agent == "Claude Code" and r.get("type") == "user" and not (r.get("isMeta") or r.get("isCompactSummary")):
            add("you", _owner_text(msg.get("content")))
        elif agent == "Claude Code" and r.get("type") == "assistant" and isinstance(msg.get("content"), list):
            for b in (x for x in msg["content"] if isinstance(x, dict)):
                if b.get("type") in ("thinking", "redacted_thinking"):
                    thought(b.get("thinking"))
                elif b.get("type") == "text":
                    add(agent, b.get("text"))
                elif b.get("type") == "tool_use":
                    step(tool_step(b.get("name") or "", b.get("input")), b.get("input"), b.get("id"))
        elif agent == "Codex" and p.get("type") == "reasoning":  # (its summary's words; the rest of it is encrypted_content)
            thought("\n".join(str(x.get("text") or "") for x in p.get("summary") or [] if isinstance(x, dict)))
        elif agent == "Codex" and p.get("type") in ("custom_tool_call", "function_call", "local_shell_call") and p.get("name") != "update_plan":
            call = p.get("input") or p.get("arguments") or p.get("action") or ""
            step(codex_step(call), call)
        elif agent == "Codex" and p.get("type") == "message" and p.get("role") in ("user", "assistant"):
            kind = "input_text" if p["role"] == "user" else "output_text"
            text = [{"type": "text", "text": c.get("text") or ""} for c in p.get("content") or [] if c.get("type") == kind]
            add("you", _owner_text(text)) if p["role"] == "user" else add(agent, " ".join(b["text"] for b in text))
        if agent == "Claude Code" and r.get("type") == "user" and isinstance(msg.get("content"), list):
            for b in (x for x in msg["content"] if isinstance(x, dict) and x.get("type") == "tool_result"):
                said = b.get("content")
                result(b.get("tool_use_id"), not b.get("is_error"), said if isinstance(said, str) else "\n".join(str(x.get("text") or "") for x in said or [] if isinstance(x, dict)))
    for t in out:  # (a run of steps: its head, then a line a step)
        if t["who"] == "steps":
            items = t.pop("items")
            t["text"] = steps_head(items) + "\n" + "\n".join(f"{STEP_VERB[k]} {w}".strip() + _counted(c) for k, w, c in items)
    place = {id(t): i for i, t in enumerate(out[-n:])}
    events = [{"turn": place[id(t)], "what": w} for t, w in found if id(t) in place]
    return {"turns": out[-n:], "thinking": "shown" if "shown" in seen else "hidden" if seen else None, **({"events": events} if events else {})}


def story(path, agent, now=None):
    """Dotpals' Story for one log, on the owner's click: today's requests (local time) as entries, oldest first, and the summary they
    came from. The log is read whole, unlike the watch's tail ponytail: ~0.5 s for a 36 MB session here; a per-day offset if it drags)."""
    midnight = datetime.fromtimestamp(now or time.time()).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    if agent not in READERS:  # (Antigravity: no log of turns, see antigravity)
        return [], _new(agent)
    s = _place(agent, path, READERS[agent](read_new(path, 0)[0]))
    entries = s["story"] + ([{**_entry(s), "current": True}] if s["asked"] else [])
    return [e for e in entries if (e["started"] or 0) >= midnight], s


def _dur(took):
    return f"{int(took // 3600)}h {int(took % 3600 // 60)}m" if took >= 3600 else f"{int(took // 60)}m {int(took % 60)}s" if took >= 60 \
        else f"{took:.0f}s"


def _n(k, word):
    return f"{k} {word}" + ("" if k == 1 else "s")


def _tests(runs):
    """A request's test runs in plain words: "Tests failed once, then passed"; an unclear last run (None) is said as unclear."""
    if runs[-1] is None:
        return "Tests unclear (the output didn't say)"
    if not runs[-1]:
        return "Tests failed"
    fails = runs.count(False)
    return "Tests passed" if not fails else f"Tests failed {'once' if fails == 1 else f'{fails} times'}, then passed"


def story_words(agent, entries, s, shown=None):
    """The day in plain words, as Dotpals' Story tells it: the totals, tests gone stale, then each request, newest first (all of them,
    or the last `shown`)."""
    hm = lambda t: time.strftime("%H:%M", time.localtime(t)) if t else "?"  # noqa: E731
    files = {f for e in entries for f in e["files"]}
    work = sum(e["took"] or 0 for e in entries)
    lines = [f"Today · {_n(len(entries), 'request')} · {_n(len(files), 'file')} changed · {_n(sum(e['runs'] for e in entries), 'command')}"
             f" · {_dur(work)} of agent work"] + [x for x in [toolkit_line(s)] if x]
    t = s.get("tests")
    if t and t["ok"] and t["changed_since"]:
        lines.append(f"! Tests passed at {hm(t['at'])}; {', '.join(t['changed_since'][:3])} changed since: not tested")
    for e in list(reversed(entries))[:shown]:
        lines += ["", f"{hm(e['started'])} You asked: {_cut(e['asked'], 160)}"]
        if e["said"]:
            lines.append(f"{agent}: {_cut(e['said'], 300)}")
        lines += [f"· Changed {name}  +{a} −{r}" for name, (a, r) in list(e["files"].items())[:3]]
        if len(e["files"]) > 3:
            lines.append(f"· …and {_n(len(e['files']) - 3, 'more file')}")
        if e["test_runs"]:
            lines.append(f"· {_tests(e['test_runs'])}" + (f" ({e['test_label']})" if e["test_label"] else ""))
        if e["pushed"]:
            lines.append("· Pushed")
        if e["reads"]:
            lines.append(f"· Looked through {_n(e['reads'], 'file')}" + (f" in {e['read_in']}/" if e["read_in"] else ""))
        lines.append(f"✓ Done in {_dur(e['took'] or 0)}" if e["done_at"] else "Working…" if e.get("current") else "Stopped before it ended")
    if shown and len(entries) > shown:
        lines += ["", f"(Copy today has all {len(entries)} requests.)"]
    return lines


QUESTIONS_MAX, OPTIONS_MAX = 4, 6   # Claude Code's AskUserQuestion: at most this many questions, options each, as the notch shows them


def ask_questions(tool, inp):
    """Claude Code asking the owner (AskUserQuestion, through its PermissionRequest hook): [{question, header, multi, options:
    [{label, description}]}] for the notch and the window to offer, or None for anything else. Words are cut, never invented."""
    if str(tool or "") != "AskUserQuestion" or not isinstance(inp, dict) or not isinstance(inp.get("questions"), list):
        return None
    out = []
    for q in inp["questions"][:QUESTIONS_MAX]:
        if not isinstance(q, dict) or not str(q.get("question") or "").strip():
            continue
        opts = [{"label": _cut(o.get("label"), 80), "description": _cut(o.get("description") or "", 200)}
                for o in (q.get("options") if isinstance(q.get("options"), list) else [])[:OPTIONS_MAX]
                if isinstance(o, dict) and str(o.get("label") or "").strip()]
        out.append({"question": str(q["question"]).strip(), "header": _cut(q.get("header") or "", 24), "multi": q.get("multiSelect") is True,
                    "options": opts})
    return out or None


def answers_cover(questions, answers):
    """The owner answered every one of Claude Code's questions (answers: question → their pick, a multi-select's picks joined)."""
    return isinstance(answers, dict) and all(isinstance(answers.get(q["question"]), str) and answers[q["question"]].strip()
                                             for q in questions or ())


def ask_words(tool, inp):
    """What an agent asks permission for, in words (Claude Code's PermissionRequest hook, core/approve_hook.py): (what, detail)."""
    tool, inp = str(tool or ""), inp if isinstance(inp, dict) else {}
    if net_target(tool, inp):
        return "run a command online", _cut(f"{net_target(tool, inp)} · {(str(inp.get('command') or '').strip() or '?').splitlines()[0]}", 160)
    if tool == "apply_patch":  # (Codex's own way to edit)
        files = patch_files(inp)
        return f"edit {len(files)} files" if len(files) > 1 else "edit a file", _cut(", ".join(files) or "a patch that names no file", 160)
    if tool in ("Bash", "PowerShell"):
        return "run a command", _cut((inp.get("command") or "").splitlines()[0] if inp.get("command") else inp.get("description") or "", 160)
    if tool in ("Edit", "MultiEdit", "Write", "NotebookEdit"):
        return ("write a file" if tool == "Write" else "edit a file"), str(inp.get("file_path") or inp.get("notebook_path") or "")
    if tool == "WebFetch":
        return "open a web page", str(inp.get("url") or "")
    if tool == "WebSearch":
        return "search the web", _cut(inp.get("query") or "", 160)
    if tool == "AskUserQuestion":  # a question, not a permission: the notch shows its options (ask_questions)
        qs = ask_questions(tool, inp) or [{"question": ""}]
        return "ask you" + (f" {len(qs)} questions" if len(qs) > 1 else ""), _cut(qs[0]["question"], 160)
    if tool == "ExitPlanMode":  # its plan, waiting for the owner's go
        plan = next((ln.strip("# ").strip() for ln in str(inp.get("plan") or "").splitlines() if ln.strip("# ").strip()), "")
        return "start on its plan", _cut(plan, 160)
    if tool.startswith("mcp__"):
        return f"use {tool.split('__')[-1].replace('_', ' ')}", _cut(json.dumps(inp, ensure_ascii=False), 160)
    return f"use {tool or 'a tool'}", _cut(json.dumps(inp, ensure_ascii=False), 160)


ASK_FULL = 4000  # the most of a command or plan the notch and the window show; what is past it is said, never dropped silently


def ask_full(tool, inp):
    """All of what ask_words' detail shortens (a command's other lines, the whole plan, a tool's whole input), so the owner sees what they
    allow; "" when the detail already has it all."""
    tool, inp = str(tool or ""), inp if isinstance(inp, dict) else {}
    if tool in ("WebFetch", "AskUserQuestion"):
        return ""  # (an address is always whole; a question is shown with its options)
    if tool == "Write":
        return shown(str(inp.get("content") or "").strip("\n"))
    if tool in ("Edit", "MultiEdit", "NotebookEdit"):  # what it takes out and puts in: the detail has only the path
        return shown("\n\n".join(filter(None, ("\n".join([f"- {x}" for x in str(e.get("old_string") or "").splitlines()] +
                                                         [f"+ {x}" for x in str(e.get("new_string") or e.get("new_source") or "").splitlines()])
                                               for e in inp.get("edits") or [inp] if isinstance(e, dict)))))
    text = {"Bash": "command", "PowerShell": "command", "WebSearch": "query", "ExitPlanMode": "plan", "apply_patch": "command"}.get(tool)
    text = str(inp.get(text) or "").strip() if text else json.dumps(inp, ensure_ascii=False)
    if net_target(tool, inp):
        text = f"{net_target(tool, inp)} · {text}"
    if " ".join(text.split()) == " ".join(ask_words(tool, inp)[1].split()):
        return ""
    return shown(text)


def shown(text):
    return text if len(text) <= ASK_FULL else f"{text[:ASK_FULL]}\n… {len(text) - ASK_FULL:,} more characters, not shown here: read them in the agent's own window."


HANDOFF_AGENTS = {"codex": ("Codex", ()), "claude_code": ("Claude Code", ()), "gemini_cli": ("Gemini CLI", ("-i",))}  # Dotpals' three


def handoff_prompt(path):
    """The next agent's first words for a hand-off: they only name the note (Dotpals'), so nothing of the session's is on a command line."""
    return f"Read {path} and continue the work it describes."


def handoff_command(exe, args):
    """The console command that starts the next agent (Dotpals' launchCommand, on Windows): `cmd /s /k` with the agent's full path (a bare
    name would be looked for in the project's folder first) and each of its words quoted. ValueError for a quote, a % or a line break,
    which cmd can't keep literal inside quotes."""
    words = [str(exe), *map(str, args)]
    if any(re.search(r'["%\r\n]', w) for w in words):
        raise ValueError("The agent's path or the note's has characters a console can't take safely.")
    return 'cmd.exe /s /k "' + " ".join(w if w.startswith("-") and " " not in w else f'"{w}"' for w in words) + '"'


_PASTED = re.compile(r"<pasted_content[^>]*>.*?(?:</pasted_content>|$)", re.S)  # the desktop app's pasted text, in the owner's words


def _plain(text):
    """The owner's words without the desktop app's pasted-content wrapping (the pasted text itself stays in the session's log)."""
    return _PASTED.sub("[pasted text]", str(text or ""))


def _quoted(text, n=2000):
    """Words as a Markdown block quote (the owner's, or an agent's), cut at n."""
    t = _plain(text).strip()
    t = t if len(t) <= n else t[:n - 1] + "…"
    return "\n".join(f"> {ln}".rstrip() for ln in t.replace("\r\n", "\n").split("\n"))


def handoff_note(agent, entries, s, now=None):
    """Dotpals' hand-off note: what one of the owner's sessions asked for and did, for another agent to pick up (Continue in, or Copy).
    Markdown from the session's own log (story: today's requests, and the summary): the asks, the latest request, the files it changed,
    how the tests stand, what's left on its plan, what's worth a second look and its last words. None when there's nothing yet."""
    if not entries and not s.get("asked") and not s.get("edits"):
        return None
    now, cwd = now or time.time(), s.get("cwd")
    asks = [e["asked"] for e in entries if e.get("asked")]
    first, last = (asks[0], asks[-1]) if asks else (s.get("asked"), s.get("asked"))
    out = [f"# Hand-off from {agent}" + (f" · {s['project']}" if s.get("project") else ""), "",
           "You're continuing work another agent started. Read this, check the current state (the files below, `git status`, the tests), "
           "then continue: " + (f"“{_cut(_plain(last), 200)}”." if last else "the work described below."), ""]
    if first:
        out += ["## The original ask", "", _quoted(first), ""]
    if last and last != first:
        out += ["## The last request", "", _quoted(last), ""]
    if entries:  # the latest request in a few lines, the ones before it a sentence each
        e = entries[-1]
        out += ["## What was done", ""]
        if e.get("files"):
            out.append("Changed: " + ", ".join(f"`{n}` +{a} −{r}" for n, (a, r) in list(e["files"].items())[:12]) + ("…" if len(e["files"]) > 12 else ""))
        if e.get("test_runs"):
            out.append(_tests(e["test_runs"]) + (f" ({e['test_label']})" if e.get("test_label") else ""))
        if e.get("pushed"):
            out.append("Pushed.")
        out.append("Finished." if e.get("done_at") else "Still working, or stopped before it ended.")
        before = entries[:-1][-4:]
        if before:
            out += ["", "Before that:"] + [f"- “{_cut(_plain(b.get('asked')), 100)}”: " + (_cut(b["said"], 140) if b.get("said") else
                                           f"changed {_n(len(b['files']), 'file')}" if b.get("files") else "no changes") for b in before]
        out.append("")
    root = os.path.normcase(os.path.normpath(cwd)) if cwd else None
    edits = list(s.get("edits") or {})
    paths = [p for p in edits if not root or _under(p, root)][-30:]  # the project's: its scratch files and notes elsewhere are its own
    if paths:
        away = len(edits) - len([p for p in edits if not root or _under(p, root)])
        out += ["## Files changed in this session", ""] + [f"- `{os.path.relpath(p, root) if root else p}`" for p in paths] + \
            ([f"- and {_n(away, 'file')} outside the project (scratch files, notes)"] if away else []) + [""]
    t = s.get("tests")
    if t:
        said = "Tests passed" if t["ok"] else "Tests unclear" if t["ok"] is None else "Tests failed"
        out += ["## Tests", "", said + (f": {t['evidence']}" if t.get("evidence") else "")
                + (f"; {', '.join(t['changed_since'][:6])} changed since, not tested" if t["ok"] and t.get("changed_since") else "")
                + ". (Only the tests the agent ran: run them again to be sure.)", ""]
    todo = [(text, st) for text, st in s.get("plan") or [] if st not in ("completed", "done")]
    if todo:
        out += [f"## Still on its plan ({len(s['plan']) - len(todo)} of {len(s['plan'])} done)", ""] + \
            [f"- [ ] {_cut(text, 160)}" + (" (it was on this one)" if st == "in_progress" else "") for text, st in todo[:12]] + [""]
    warn = [f["text"] for f in flags_of(s) if f["level"] == "warn"]
    if warn:
        out += ["## Worth a second look", ""] + [f"- {w}" for w in warn[-6:]] + [""]
    said = s.get("said") or next((e["said"] for e in reversed(entries) if e.get("said")), None)
    if said:
        out += [f"## {agent}'s last message", "", _quoted(said, 2500), ""]
    out += ["---", f"_Written by Monday from {agent}'s session in {cwd or 'a folder its log leaves out'}, "
            f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(now))}. Monday only sees what the agent did through its tools: check the files "
            "for how things really stand._"]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip() + "\n"


def ask_flags(tool, inp):
    """Dotpals' flags for a step about to happen, for the approval card: "Force-pushes to git", "Changes .env, which usually holds secrets"."""
    tool, inp = str(tool or ""), inp if isinstance(inp, dict) else {}
    path = inp.get("file_path") or inp.get("notebook_path")
    cmds = [(inp["command"], None)] if tool in ("Bash", "PowerShell") and inp.get("command") else []
    return [f["text"] for f in evidence.flags(cmds, changed=patch_files(inp) if tool == "apply_patch" else [path] if path and tool != "Read" else [], read=[path] if path and tool == "Read" else [],
                                              before=True)]


def now_line(item):
    """What a session at work is doing now: its plan's step, else its last one ("Editing billing.ts"); "" when it isn't at work."""
    s = item["summary"]
    last = next((x for x in reversed(s["steps"]) if x["label"]), None) if item["state"] == "working" else None
    verb = {"EDIT": "Editing ", "READ": "Reading ", "SEARCH": "Searching ", "AGENT": "A helper: "}.get(last["kind"], "") if last else ""  # a run says itself
    return (plan_line(s) or (verb + last["label"] if last else "")) if item["state"] == "working" else ""


def words(item):
    """A watched session for the notch: (title, detail lines). The title says who and what now; the lines what was asked and the tests
    (the last edit is diff_words: the notch's code card; the plan, the context and the limits are meters: its bars)."""
    s, st = item["summary"], item["state"]
    # the session's own name first, as its app shows it ("/loop , /ponytail:ponytail-gain": the owner, 2026-10-20), else who and where
    who = (s.get("name") or (f"{s['agent']}" + (f" · {s['project']}" if s.get("project") else ""))) + (" (its own report)" if s.get("untrusted") else "")
    if st == "working":
        title = f"{who} · " + (now_line(item) or "working")
    elif st == "done":
        title = f"{who} · done" + (f" in {_dur(s['took'])}" if s.get("took") else "")
    else:
        title = f"{who} · quiet"
    lines = []
    if s.get("asked"):
        lines.append(f"You asked: {_cut(s['asked'], 160)}")
    if st == "working":  # Dotpals' helpers, and anything worth a second look as it happens
        warn = [f["text"] for f in flags_of(s) if f["level"] == "warn"]
        lines += [x for x in [helpers_line(s), "Worth a second look: " + " · ".join(warn[:2]) if warn else ""] if x]
    if st == "done":  # Dotpals' "Done. In plain words": its own last words and what it changed, the diff is in the Story
        if s.get("said"):
            lines.append(_cut(s["said"], 300))
        if s["files"]:
            lines.append(f"Changed {_n(len(s['files']), 'file')}: {', '.join(list(s['files'])[:3])}" + ("…" if len(s["files"]) > 3 else ""))
        if token_line(tokens(s)):  # Dotpals' "✓ Done in 2m 14s · 52k tokens in · 3.1k out · 1.2M cached"
            lines.append(token_line(tokens(s)))
        r = readiness(s)  # Dotpals' Ready to merge?, or why it stopped and what it said it did that it didn't
        why = why_stopped(s) if not r else None
        lines += [readiness_line(r)] if r else [why] * bool(why and not why.startswith("Finished: ")) + \
            ["! " + evidence.claim_line(c) for c in claims_of(s)[:2]]
    elif s.get("cut_at"):
        lines.append(why_stopped(s))
    t = s.get("tests")
    if t:  # what the output itself said ("Tests passed · 48 passed"), core/evidence.py; unclear is never said as passed or failed
        said = "Tests passed" if t["ok"] else "Tests unclear" if t["ok"] is None else "Tests failed"
        lines.append(said + (f" · {t['evidence']}" if t.get("evidence") and t["ok"] is not None else f": {t['evidence']}" if t.get("evidence") else "")
                     + (f" · {', '.join(t['changed_since'][:3])} changed since: not tested" if t["ok"] and t["changed_since"] else ""))
    if s.get("sent_back"):  # Dotpals' fix loop, through Claude Code's Stop hook (core/agent_hooks.py)
        lines.append(f"Monday sent it back to check its work ({s['sent_back']} of {FIX_TRIES})")
    return title, lines


def meters(item):
    """Dotpals' bars under the card: the plan (the step it is on, of all, while it works), the context (a bar only where the log says
    what fits) and the agent's limits (Codex's 5-hour and week). Each {"kind", "label", "of"}: "of" fills the bar, None is words only,
    never a guessed bar."""
    s, out = item["summary"], []
    if item["state"] == "working" and plan_line(s):
        done = sum(x in ("completed", "done") for _, x in s["plan"])
        on = any(x in ("in_progress", "pending") for _, x in s["plan"])
        out.append({"kind": "plan", "label": f"Plan {plan_line(s)}", "of": round(min(done + on, len(s["plan"])) / len(s["plan"]), 3)})
    if context_meter(s.get("context")):
        out.append(context_meter(s["context"]))
    lim = s.get("limits")
    return out + ([{"kind": "use", "label": f"{s['agent']} {k} {v}%", "of": round(min(max(v, 0), 100) / 100, 3)} for k, v in lim.items()]
                  if lim else [{"kind": "use", "label": f"{s['agent']} use: N/A (its log doesn't say)", "of": None}])


def diff_words(item):
    """The last edit, for the notch's code card (the owner, 2026-10-20: "i want to see the real edits too in the notch like this one",
    the Claude app's diff): {"path", "file", "removed", "added", "rows": [[sign, old line, new line, text]], "more"}. Claude Code's own
    hunks with their line numbers and the lines around them ("@" where one starts, " " around, "-" removed, "+" added); where the
    agent's log has none (Codex, Gemini, or before Claude Code's result is read), its removed lines then its added ones, no numbers made
    up. At most DIFF_ROWS rows; "more" counts the lines not sent. Kept while the session shows, done too. [] before any edit."""
    d = item["summary"].get("diff")
    if not d:
        return []
    rows = []
    for h in d.get("hunks") or [{"old": None, "new": None, "lines": ["-" + x for x in d["minus"]] + ["+" + x for x in d["plus"]]}]:
        o, n = h.get("old"), h.get("new")
        rows.append(["@", o, n, ""])
        for ln in h["lines"]:
            if ln.startswith("\\"):  # ("\ No newline at end of file": the patch's own note, not a line)
                continue
            sign, text = (ln[:1], ln[1:]) if ln[:1] in ("-", "+", " ") else (" ", ln)
            rows.append([sign, o if sign != "+" else None, n if sign != "-" else None, text[:DIFF_CHARS]])
            o = o + 1 if o is not None and sign != "+" else o
            n = n + 1 if n is not None and sign != "-" else n
    more = sum(r[0] != "@" for r in rows[DIFF_ROWS:]) + (0 if d.get("hunks") else
                                                        d["removed"] - len(d["minus"]) + d["added"] - len(d["plus"]))
    return {"path": d.get("path") or d["file"], "file": d["file"], "removed": d["removed"], "added": d["added"], "rows": rows[:DIFF_ROWS],
            "more": more}


APPS = {  # an agent that lives in an app (its log's entry -> the app's processes), and the dock's editors (their keys)
    "claude-desktop": ("claude.exe",), "claude-vscode": ("code.exe",), "codex_vscode": ("code.exe",), "Codex Desktop": ("chatgpt.exe", "codex.exe"),
    "codex_work_desktop": ("chatgpt.exe", "codex.exe"),  # (the ChatGPT app's Codex names itself this since 2026-10: the owner's, 2026-10-21)
    "antigravity": ("antigravity.exe",), "cursor": ("cursor.exe",), "kiro": ("kiro.exe",), "vscode": ("code.exe",),
}


IDES = {  # an open IDE (or agent app) window is one of the notch's agents (the owner, 2026-10-17: "whichever IDE, its logo ... two Kiros,
    # two agents with the folder name"): its process -> (key, name). No CLIs and no Hermes: they have no window of their own to show
    "code.exe": ("vscode", "VS Code"), "cursor.exe": ("cursor", "Cursor"), "kiro.exe": ("kiro", "Kiro"), "antigravity.exe": ("antigravity", "Antigravity"), "antigravity ide.exe": ("antigravity", "Antigravity"),
    "windsurf.exe": ("windsurf", "Windsurf"), "trae.exe": ("trae", "Trae"), "void.exe": ("void", "Void"), "zed.exe": ("zed", "Zed"),
    "devenv.exe": ("visualstudio", "Visual Studio"), "idea64.exe": ("idea", "IntelliJ IDEA"), "pycharm64.exe": ("pycharm", "PyCharm"),
    "webstorm64.exe": ("webstorm", "WebStorm"), "rider64.exe": ("rider", "Rider"), "studio64.exe": ("androidstudio", "Android Studio"),
    "claude.exe": ("claude", "Claude"), "codex.exe": ("codex", "Codex"),
    "chatgpt.exe": ("codex", "ChatGPT"),  # (the ChatGPT app is where its Codex chats run: OpenAI.Codex's ChatGPT.exe, 2026-10-21)
}


def ide_folder(title):
    """The folder an IDE window has open, from its title: "app.py - monday - Visual Studio Code" and "monday - Kiro" -> "monday",
    JetBrains' "monday – app.py" -> "monday"; "" when it says none ("app.py - Visual Studio Code", the Claude app's "Claude")."""
    t = re.sub(r"^[●•*]\s*|\s*\[[^\]]*\]$", "", title or "").strip()
    if " – " in t and " - " not in t:
        return t.split(" – ")[0].strip()
    parts = [x.strip() for x in t.split(" - ") if x.strip()]
    if len(parts) < 2 or (len(parts) == 2 and re.search(r"\.\w{1,6}$", parts[0])):
        return ""
    return re.sub(r"\s*\((?:Workspace|Untrusted|Restricted Mode)\)$", "", parts[-2] if len(parts) > 2 else parts[0])


def ide_windows(wins, exe_of=lambda pid: None):
    """Every open IDE window (wins: [(hwnd, pid, title, process)], top first) as one of the notch's agents: [{key, name, folder, hwnd,
    pid, exe}]; exe_of(pid) gives its program, for its own logo."""
    return [{"key": IDES[p.lower()][0], "name": IDES[p.lower()][1], "folder": ide_folder(t), "hwnd": h, "pid": pid, "exe": exe_of(pid)}
            for h, pid, t, p in wins if (p or "").lower() in IDES and (t or "").strip()]


def context_meter(c):
    """Dotpals' context bar: how full the agent's context is when its log says what fits (Codex), else only what it used (no bar)."""
    if not c or not c.get("used"):
        return None
    used = f"{round(c['used'] / 1000)}k"
    if not c.get("window"):
        return {"kind": "context", "label": f"Context {used} tokens (its log doesn't say how many fit)", "of": None}
    of = min(1.0, c["used"] / c["window"])
    return {"kind": "context", "label": f"Context {round(of * 100)}% ({used} of {round(c['window'] / 1000)}k)", "of": round(of, 3)}


def _took(t):
    return f"{round(t * 1000)} ms" if t < 1 else _dur(t)


VIEWS = {  # Dotpals' filters of the timeline: what each shows, its chip, the noun its count takes
    "key": (lambda st: st["kind"] in ("RUN", "EDIT"), "Key steps", "key step"),
    "changes": (lambda st: st["kind"] == "EDIT", "Changes", "change"),
    "commands": (lambda st: st["kind"] == "RUN", "Commands", "command"),
    "problems": (lambda st: st["ok"] is False, "Problems", "problem"),
    "all": (lambda st: True, "All", "step"),
}


def steps_words(s, shown=STEPS_SHOWN, view="key"):
    """Dotpals' step timeline for the request now, through one of its filters (VIEWS; key steps: the runs and edits), oldest first,
    each with how long it took, which try it was, and a failure a later try fixed; the first line sums them up."""
    steps, wanted = s["steps"], VIEWS[view][0]
    seen, tries = {}, []
    for st in steps:  # tries count over every step: a filter doesn't renumber them
        k = (st["kind"], st["label"])
        seen[k] = seen.get(k, 0) + 1
        tries.append(seen[k])
    lines, n, bad, fixed = [], 0, 0, 0
    for i, st in enumerate(steps):
        if not wanted(st):
            continue
        fix = next((tries[j] for j in range(i + 1, len(steps)) if (steps[j]["kind"], steps[j]["label"]) == (st["kind"], st["label"])
                    and steps[j]["ok"]), None) if st["ok"] is False else None
        n, bad, fixed = n + 1, bad + (st["ok"] is False), fixed + bool(fix)
        bits = [st["kind"], st["label"]] + ([f"try {tries[i]}"] if tries[i] > 1 else []) + ([_took(st["took"])] if st["took"] else [])
        lines.append(" · ".join(bits) + (" ✓" if st["ok"] else " ✗" if st["ok"] is False else " …") + (f" fixed on try {fix}" if fix else ""))
    if not n:
        return []
    mend = ", fixed" if fixed == bad else f", {fixed} fixed" if fixed else ""
    head = _n(bad, "problem") + mend if view == "problems" else \
        _n(n, VIEWS[view][2]) + (f" · {_n(bad, 'problem')}{mend}" if bad else " · no problems")
    return [head] + lines[-shown:]


def steps_views(s):
    """The notch's Steps, as Dotpals' Tools and Files: [view, its chip with its count, its lines] for each filter with something in
    it, then the files this request changed (+ / −). [] before the request's first run or edit."""
    if not steps_words(s):
        return []
    out = [[v, f"{chip} {sum(map(want, s['steps']))}", steps_words(s, view=v)] for v, (want, chip, _) in VIEWS.items() if any(map(want, s["steps"]))]
    only = sorted({Path(x).name for x in s["read"]} - set(s["files"]), key=str.lower)
    if s["files"] or only:  # Dotpals' Files: what it changed (+ −, how often), then what it only read
        out.append(["files", f"Files {len(s['files'])}", [f"Changed · {len(s['files'])}" if s["files"] else "Nothing changed yet"]
                    + [f"{name}  +{a} −{r}" + (f" · edited {s['edit_count'][name]}×" if s["edit_count"].get(name, 0) > 1 else "")
                       for name, (a, r) in s["files"].items()]
                    + ([f"Only read · {len(only)}: {', '.join(only[:8])}" + (f" and {len(only) - 8} more" if len(only) > 8 else "")] if only else [])])
    check = check_words(s)
    if check:  # Dotpals' Ready to merge?, why it stopped, the claim check and the flags
        bad = sum(x.startswith("! ") for x in check)
        out.append(["check", f"Check {bad}" if bad else "Check ✓", check])
    return out


if __name__ == "__main__":
    import sys
    if "--now" in sys.argv:
        for it in scan():
            t, ls = words(it)
            print(f"[{it['state']}] {t}")
            d = diff_words(it)
            edit = [f"{d['path']}  −{d['removed']} +{d['added']}"] + [f"{r[0]} {r[2] if r[0] != '-' else r[1] or ''} {r[3]}"
                                                                      for r in d["rows"] if r[0] != "@"] if d else []
            for ln in ls + edit + [m["label"] for m in meters(it)]:
                print("    " + ln)
        sys.exit(0)
    assert [ide_folder(t) for t in ("app.py - monday - Visual Studio Code", "monday - Kiro", "● notch.py - app - Cursor", "Welcome - shop - Kiro",
                                    "app.py - Visual Studio Code", "Claude", "monday – notch.py", "shop (Workspace) - Visual Studio Code [Administrator]")] \
        == ["monday", "monday", "app", "shop", "", "", "monday", "shop"], "an IDE window's folder, from its title"
    import tempfile as _tf
    with _tf.TemporaryDirectory() as _d:  # a session's chat: the owner's words and the agent's, not its tools or injected context
        _log = Path(_d) / "s.jsonl"
        _log.write_text("\n".join(json.dumps(r) for r in [
            {"type": "user", "message": {"content": "Fix the rounding"}},
            {"type": "user", "isMeta": True, "message": {"content": "<system-reminder>x</system-reminder>"}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "Looking."}, {"type": "tool_use", "name": "Bash", "input": {}}]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t", "content": "ok"}]}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "Fixed it."}]}},
            {"type": "user", "message": {"content": "thanks"}},
            {"type": "attachment", "attachment": {"type": "hook_additional_context", "hookEvent": "PreToolUse",
                                                  "content": [NOTE_MARK + "\nuse port 9000"]}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "Quoting: " + NOTE_MARK + " no"}]}},
            {"type": "user", "isMeta": True, "message": {"content": "Stop hook feedback:\n" + NOTE_MARK + "\nand add a test"}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t2", "content": "grep: " + NOTE_MARK + " x"}]}},
            {"type": "user", "isMeta": True, "message": {"content": "Stop hook feedback:\n" + NOTE_MARKS[1] + "\nas it read before"}},
            {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "<task-notification>\n<summary>Monday: your words from "
                                                  "the notch</summary>\n</task-notification>\nMonday: " + NOTE_MARK + "\nare you there?"}}]) + "\n",
            encoding="utf-8")
        assert chat_turns(_log, "Claude Code") == [{"who": "you", "text": "Fix the rounding"}, {"who": "Claude Code", "text": "Looking.\nFixed it."},
                                                   {"who": "you", "text": "thanks"}, {"who": "you", "text": "use port 9000"},
                                                   {"who": "Claude Code", "text": "Quoting: " + NOTE_MARK + " no"},
                                                   {"who": "you", "text": "and add a test"}, {"who": "you", "text": "as it read before"},
                                                   {"who": "you", "text": "are you there?"}], \
            ("the owner's words from the notch show where Claude Code read them (its hooks' records: the wake hook's too), never from its "
             "own words or a tool's output", chat_turns(_log, "Claude Code"))
        # its thinking, where its log keeps the words (the notch's AI view, 2026-11-04): in its place, or said to have none
        _th = Path(_d) / "t.jsonl"

        def _lines(*recs):
            _th.write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
            return _th
        _say = lambda *blocks: {"type": "assistant", "message": {"content": list(blocks)}}  # noqa: E731
        assert chat_view(_lines({"type": "user", "message": {"content": "Fix it"}}, _say({"type": "thinking", "thinking": "The floor drops a cent.", "signature": "x"}),
                                _say({"type": "tool_use", "id": "t", "name": "Read", "input": {}}),
                                _say({"type": "thinking", "thinking": "So round up."}, {"type": "text", "text": "Fixed."})), "Claude Code") == {
            "thinking": "shown", "turns": [{"who": "you", "text": "Fix it"}, {"who": "thinking", "text": "The floor drops a cent."},
                                           {"who": "steps", "text": "Read a file\nRead a file"}, {"who": "thinking", "text": "So round up."},
                                           {"who": "Claude Code", "text": "Fixed."}]}, "Claude Code's thinking and its steps between its words (the Claude app's, 2026-11-19)"
        assert chat_view(_lines(_say({"type": "tool_use", "id": "a", "name": "Bash", "input": {"command": "npm test", "description": "Run the tests"}},
                                     {"type": "tool_use", "id": "b", "name": "Edit", "input": {"file_path": "E:/x/app.py"}},
                                     {"type": "tool_use", "id": "c", "name": "Bash", "input": {"command": "git status"}},
                                     {"type": "tool_use", "id": "d", "name": "TodoWrite", "input": {}})), "Claude Code")["turns"] == [
            {"who": "steps", "text": "Ran 2 commands, edited app.py\nRan Run the tests\nEdited app.py\nRan git status"}], "a run of steps: its head, a line each; its to-do isn't one"
        _call = lambda code: {"type": "response_item", "payload": {"type": "function_call", "name": "shell", "arguments": code}}  # noqa: E731
        assert chat_view(_lines(_call('{"cmd": "rg -n wake core"}'), _call("*** Begin Patch\n*** Update File: core/hear.py\n+x\n*** End Patch")), "Codex")["turns"] == [
            {"who": "steps", "text": "Ran 1 command, edited hear.py  +1 −0\nRan rg -n wake core\nEdited hear.py  +1 −0"}], "Codex's commands and patches too"
        _edit = lambda f, **kw: {"type": "tool_use", "id": f, "name": "MultiEdit" if "edits" in kw else "Edit", "input": {"file_path": f"E:/x/{f}", **kw}}  # noqa: E731
        _two = [_edit("billing.ts", old_string="a\nb\nc", new_string="a\nx\ny\nz\nc"), _edit("tax.ts", edits=[{"old_string": "1", "new_string": "2"}, {"old_string": "", "new_string": "3"}])]
        assert chat_view(_lines(_say(*_two)), "Claude Code")["turns"][0]["text"] == \
            "Edited billing.ts, tax.ts  +5 −2\nEdited billing.ts  +3 −1\nEdited tax.ts  +2 −1", "the lines an edit added and removed, by its log's own words"
        assert chat_view(_lines(_say(*_two, _edit("all.ts", old_string="a", new_string="b", replace_all=True))), "Claude Code")["turns"][0]["text"] == \
            "Edited billing.ts, tax.ts and 1 more\nEdited billing.ts  +3 −1\nEdited tax.ts  +2 −1\nEdited all.ts", "one that can't be counted: no sum, no guess"
        assert [step_counts(x) for x in ({"file_path": "x", "content": "a"}, None, "ls", "*** Begin Patch\n*** Delete File: a.py\n*** End Patch")] == [None] * 4
        assert chat_view(_lines(_say({"type": "thinking", "thinking": "", "signature": "x"}), _say({"type": "text", "text": "Done."})), "Claude Code") == {
            "thinking": "hidden", "turns": [{"who": "Claude Code", "text": "Done."}]}, "a signed block with no words: thinking, but none to read"
        assert chat_view(_lines(_say({"type": "text", "text": "Done."})), "Claude Code")["thinking"] is None, "none in its log"
        # (2026-12-20) the replay's marks: how its tests went, what failed, what was risky, each at its turn
        _use = lambda i, cmd: _say({"type": "tool_use", "id": i, "name": "Bash", "input": {"command": cmd}})  # noqa: E731
        _got = lambda i, text, bad=False: {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": i, "is_error": bad, "content": text}]}}  # noqa: E731
        _rv = chat_view(_lines({"type": "user", "message": {"content": "Fix it"}}, _use("a", "pytest -q"), _got("a", "1 failed, 3 passed in 0.1s", True), _say({"type": "text", "text": "Hm."}),
                               _use("b", "cat nope"), _got("b", "No such file", True), _say({"type": "text", "text": "So."}), _use("c", "pytest -q"), _got("c", "4 passed in 0.1s")), "Claude Code")
        assert [(x["turn"], x["what"]) for x in _rv["events"]] == [(1, "tests failed"), (3, "a step failed"), (5, "tests passed")], (_rv.get("events"), [t["who"] for t in _rv["turns"]])
        _reason = lambda *text: {"type": "response_item", "payload": {"type": "reasoning", "encrypted_content": "x", "summary": [  # noqa: E731
            {"type": "summary_text", "text": t} for t in text]}}
        assert chat_view(_lines(_reason("**Planning**"), _reason()), "Codex") == {"thinking": "shown", "turns": [{"who": "thinking", "text": "**Planning**"}]}, \
            "Codex's reasoning: its summary's words"
        assert chat_view(_lines(_reason()), "Codex") == {"thinking": "hidden", "turns": []}, "Codex's encrypted reasoning: no words to read, never made up"
        _th2 = Path(_d) / "ui_messages.json"
        _th2.write_text(json.dumps([{"ts": 1000, "type": "say", "say": "text", "text": "Fix it"}, {"ts": 2000, "type": "say", "say": "reasoning", "text": "Look first."},
                                    {"ts": 3000, "type": "ask", "ask": "tool", "text": json.dumps({"tool": "updateTodoList", "todos": [{"id": "1", "content": "Look", "status": "in_progress"}]})}]), encoding="utf-8")
        assert chat_view(_th2, "Kilo Code") == {"thinking": "shown", "turns": [{"who": "you", "text": "Fix it"}, {"who": "thinking", "text": "Look first."}]}, "Kilo Code's reasoning"
        assert plan_rows(kilo(read_new(_th2)[0])) == [{"label": "Look", "status": "in_progress"}], "Kilo Code's to-do (updateTodoList)"
        _th3 = Path(_d) / "kiro-run"
        _th3.write_text(json.dumps({"input": {"data": {"userPrompt": "Fix it"}}, "actions": [{"actionType": "reasoning", "output": {"message": "Look first."}},
                                                                                             {"actionType": "say", "output": {"message": "Fixed."}}]}), encoding="utf-8")
        assert chat_view(_th3, "Kiro") == {"thinking": "shown", "turns": [{"who": "you", "text": "Fix it"}, {"who": "thinking", "text": "Look first."}, {"who": "Kiro", "text": "Fixed."}]}, "Kiro's reasoning"
    _todo = {"type": "assistant", "timestamp": "2026-11-04T10:00:05Z", "message": {"content": [
        {"type": "tool_use", "id": "t1", "name": "TodoWrite", "input": {"todos": [{"content": "Fix", "status": "in_progress"}, {"content": "Test", "status": "pending"}]}}]}}
    _pl = claude([{"type": "user", "timestamp": "2026-11-04T10:00:00Z", "message": {"content": "Fix it"}}, _todo])
    assert plan_rows(_pl) == [{"label": "Fix", "status": "in_progress"}, {"label": "Test", "status": "pending"}], plan_rows(_pl)
    claude([{"type": "user", "timestamp": "2026-11-04T10:09:00Z", "message": {"content": "Now the docs"}}], _pl)
    assert plan_rows(_pl) == [], "an earlier request's to-do isn't what it is doing now"
    claude([{"type": "assistant", "timestamp": "2026-11-04T10:09:05Z", "message": {"content": [{"type": "tool_use", "id": "t2", "name": "mcp__ccd_turn__update_plan", "input": {"advance": True}}]}}], _pl)
    assert plan_rows(_pl) == [{"label": "Fix", "status": "completed"}, {"label": "Test", "status": "in_progress"}], "…until it moves it on"
    found = ide_windows([(1, 10, "monday - Kiro", "Kiro.exe"), (2, 11, "Windows Terminal", "WindowsTerminal.exe"), (3, 12, "shop - Kiro", "kiro.exe"),
                         (4, 13, "Claude", "claude.exe"), (5, 14, "Hermes", "python.exe")], exe_of=lambda pid: f"C:\\x\\{pid}.exe")
    assert [(a["name"], a["folder"], a["exe"]) for a in found] == [("Kiro", "monday", "C:\\x\\10.exe"), ("Kiro", "shop", "C:\\x\\12.exe"),
                                                                   ("Claude", "", "C:\\x\\13.exe")], "two Kiros, two agents; no terminal, no Hermes"
    T = lambda s: f"2026-10-15T20:{s}Z"  # noqa: E731
    recs = [
        {"type": "user", "timestamp": T("10:00"), "cwd": r"C:\Users\dev\shop", "message": {"role": "user", "content": "Fix the VAT rounding, then push to main"}},
        {"type": "assistant", "timestamp": T("10:05"), "message": {"content": [
            {"type": "tool_use", "id": "t1", "name": "TodoWrite", "input": {"todos": [{"content": "Find the VAT rounding bug", "status": "completed"},
                                                                                   {"content": "Fix the rounding in billing.ts", "status": "in_progress"},
                                                                                   {"content": "Run the tests", "status": "pending"}, {"content": "Push", "status": "pending"}]}},
            {"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "npm test", "description": "Run the tests"}}]}},
        {"type": "user", "timestamp": T("10:20"), "message": {"content": [{"type": "tool_result", "tool_use_id": "t2", "content": "48 passed"}]}},
        {"type": "assistant", "timestamp": T("10:30"), "message": {"content": [{"type": "tool_use", "id": "t3", "name": "Edit", "input": {
            "file_path": r"C:\Users\dev\shop\src\billing.ts", "old_string": "const vat = Math.floor(net * rate * 100) / 100;",
            "new_string": "const vat = Math.round(net * rate * 100) / 100;"}}]}},
        {"type": "user", "isMeta": True, "timestamp": T("10:31"), "message": {"content": "<system-reminder>ignore me</system-reminder>"}},
    ]
    s = claude(recs)
    assert s["asked"] == "Fix the VAT rounding, then push to main" and s["project"] == "shop", s
    assert _owner_text([{"type": "image", "source": {}}, {"type": "text", "text": "continue and fix it"}]) == "continue and fix it", "a screenshot with the words"
    assert _owner_text([{"type": "text", "text": "<system-reminder>x</system-reminder>"}]) is None and _owner_text([{"type": "tool_result"}]) is None
    assert _owner_text('<pasted_content id="1">the whole spec\nmore</pasted_content>\n\n and also do X') == "and also do X", "the words after a paste"
    assert _owner_text('<pasted_content id="1">only a paste</pasted_content>') is None and _owner_text("[Request interrupted by user]") is None
    assert plan_line(s) == "2/4 · Fix the rounding in billing.ts", plan_line(s)
    assert s["diff"] == {"file": "billing.ts", "path": r"C:\Users\dev\shop\src\billing.ts", "minus": ["const vat = Math.floor(net * rate * 100) / 100;"],
                         "plus": ["const vat = Math.round(net * rate * 100) / 100;"], "removed": 1, "added": 1}
    assert s["tests"] == {"ok": True, "at": _ts(T("10:20")), "changed_since": ["billing.ts"], "evidence": "48 passed"}, \
        "what its output said, and changed after the tests passed: not tested since"
    assert words({"summary": s, "state": "working"})[1][-1] == "Tests passed · 48 passed · billing.ts changed since: not tested"
    assert words({"summary": s, "state": "working"})[0].startswith("Claude Code · shop · "), "no name in the log: who and where"
    named = claude([{"type": "custom-title", "customTitle": "/loop , /ponytail:ponytail-gain", "sessionId": "x"}], s)  # the app's sidebar name
    assert named["name"] == "/loop , /ponytail:ponytail-gain" and words({"summary": named, "state": "working"})[0].startswith("/loop , /ponytail:ponytail-gain · "), \
        "the session's name leads the title (the owner, 2026-10-20)"
    assert words({"summary": named, "state": "done"})[0] == "/loop , /ponytail:ponytail-gain · done", words({"summary": named, "state": "done"})[0]
    # Claude Code's hooks (core/agent_hooks.py): the fix loop on Stop, the commit gate, the two-agents guard, on this made-up log
    assert s["edits"] == {os.path.normcase(r"C:\Users\dev\shop\src\billing.ts"): _ts(T("10:30"))}, s["edits"]
    assert "you changed billing.ts after the last test run" in stop_reason(s, 0), "changed since the pass: back to run them (2026-12-05, Dotpals' stale)"
    s["said"] = "Fixed the rounding. All 48 tests pass."
    assert "you changed billing.ts after the last test run" in stop_reason(s, 0) and stop_reason(s, FIX_TRIES) is None, stop_reason(s, 0)
    assert gate_reason(s, "git commit -m vat")[0] == "ask" and "billing.ts" in gate_reason(s, "git push origin main")[1]
    s["tests"] = {**s["tests"], "ok": False, "evidence": "1 failed, 47 passed · test_vat_rounding"}
    assert "failed after your change (1 failed, 47 passed" in stop_reason(s, 0) and gate_reason(s, "git push")[0] == "deny"
    assert stop_reason(s, 1) and not stop_reason({**s, "said": "The rounding test still fails; it failed before my change too."}, 1), \
        "sent back once: again only while it claims a pass"
    s["tests"], s["code_after"] = {**s["tests"], "ok": True, "changed_since": [], "evidence": "48 passed"}, []  # (a passing run clears both)
    assert stop_reason(s, 0) is None and gate_reason(s, "git commit -m x") is None, "a pass after the last change: nothing to say"
    assert gate_reason({**s, "files": {"README.md": [1, 0]}}, "git push") is None, "no code changed: not gated"
    def leaks():  # (a function of its own: its names touch none of the module's)
        _own = own_secrets(["lock it and open it again using this password Kite7-Lamp3", "is 5 p.m. ok? see app/x.py:12", "my pin is 4821"], {"X_API_KEY": "sk-or-v1-0a1b2c3d4e5f", "MODEL": "some-model-name"})
        assert _own == {"Kite7-Lamp3", "sk-or-v1-0a1b2c3d4e5f"}, _own  # (a key in small letters only too: in .env its name says what it is)
        assert not own_secrets([r"open E:\monday\app2", "https://x.example/a?q=1&b=2", "<h1>Hi</h1>", "[link](a1.md)", "me@mail7.example", "use app2go!", "v1.2.3-beta+4"])
        assert own_secrets(["it is Kite7@Lamp3 ok"]) == {"Kite7@Lamp3"}, "without the word password, as people type one"
        import tempfile as _tl
        with _tl.TemporaryDirectory(ignore_cleanup_errors=True) as _d:  # a real repository: a changed line, a new file, a commit not pushed yet
            _g = lambda *a, at="r": subprocess.run([*probes.GIT, "-C", os.path.join(_d, at), "-c", "user.name=t", "-c", "user.email=t@t.example", *a], capture_output=True, check=True)  # noqa: E731
            for _n in ("r", "far"):
                os.mkdir(os.path.join(_d, _n))
            _r, _f = os.path.join(_d, "r"), Path(_d) / "r" / "a.py"
            _g("init", "-q", "--bare", at="far"), _g("init", "-q"), _f.write_text("x = 1\n", encoding="utf-8"), _g("add", "."), _g("commit", "-qm", "one")
            _g("remote", "add", "origin", os.path.join(_d, "far")), _g("push", "-q", "origin", "HEAD")
            assert leak_reason("git commit -am two", _r, _own) is None and leak_reason("git commit -m Kite7-Lamp3", _r, _own)[0] == "ask"
            (_f.parent / "new.py").write_text("p = 'Kite7-Lamp3'\n", encoding="utf-8")
            _why = leak_reason(f'git -C "{_r}" add -A && git commit -m two', "", _own)
            assert _why[0] == "ask" and "new.py" in _why[1] and "p = '•••'" in _why[1] and "Kite7" not in _why[1], _why
            _g("add", "."), _g("commit", "-qm", "two")
            assert "new.py" in leak_reason("git push", _r, _own)[1], "committed, not pushed yet: asked before it is public"
            _g("push", "-q", "origin", "HEAD")
            assert leak_reason("git push", _r, _own) is None and leak_reason("git push", os.path.join(_d, "none"), _own) is None
            _deep = _f.parent / "core" / "deep.py"  # (Core runs beside a folder of that name)
            _deep.parent.mkdir(), _deep.write_text("p = 'Kite7-Lamp3'\n", encoding="utf-8")
            assert os.path.isdir("core") and "deep.py" in (leak_reason("cd core && git add -A && git commit -m x", _r, _own) or ("", ""))[1], "a folder named in the command is the project's"
            assert leak_reason("cd core && git commit -m x", "", _own) is None, "no project known: never Core's own folder"
            assert "deep.py" in (leak_reason(f'cd "{_d}" && ls && cd "{_r}" && git add -A && git commit -m x', _d, _own) or ("", ""))[1], "the first folder named that is in a repository"
            assert leak_reason("git commit -am x", _r, _own) is None and leak_reason("git push", _r, _own) is None, "a new file nobody adds stays here: no question"
            _deep.unlink(), _deep.parent.rmdir()
            for _name, _code in (("caf\u00e9.py", "utf-8"), ("note.txt", "utf-16"), ("old.txt", "cp1252")):  # (a name git writes in quotes; what Windows PowerShell's ">" writes)
                (_f.parent / _name).write_text("caf\u00e9 = 'Kite7-Lamp3'\n", encoding=_code)
                assert _name in (leak_reason("git add -A", _r, _own) or ("", ""))[1], f"a new file {_name}"
                _g("add", ".")
                assert _name in (leak_reason("git commit -m x", _r, _own) or ("", ""))[1], f"added before: {_name}"
                _g("rm", "-qf", _name)
            _f.write_text("x = 5\n", encoding="utf-8"), _g("commit", "-qam", "the words\n\n- signing in with Kite7-Lamp3")
            _f.write_text("x = 6\n", encoding="utf-8"), _g("commit", "-qam", "after it")
            assert "a commit message holds" in (leak_reason("git push", _r, _own) or ("", ""))[1], "a list in a commit's message isn't a line taken out"
            _g("reset", "-q", "--hard", "HEAD~2")
            _real, _given, _budget = subprocess.run, [], LEAK_S

            def _slow(cmd, **k):  # git gives no answer in time (2026-12-26: it was let through without a word)
                _given.append(k.get("timeout"))
                if "diff" in cmd:
                    raise subprocess.TimeoutExpired(cmd, k.get("timeout"))
                return _real(cmd, **k)
            subprocess.run = _slow
            try:
                _late = leak_reason("git commit -am three", _r, _own)
                assert _late and _late[0] == "ask" and "couldn't look at all" in _late[1], _late
                assert "Kite7" not in _late[1] and "password or key" in leak_reason("git commit -m Kite7-Lamp3", _r, _own)[1], "what was seen is still said"
                assert leak_reason("git commit -am three", _r, set()) is None and max(_given) <= GIT_TIMEOUT_S, "nothing to look for: nothing asked"
                (_f.parent / "late.py").write_text("p = 'Kite7-Lamp3'\n", encoding="utf-8")
                subprocess.run = lambda cmd, **k: _real(cmd, **{**k, "timeout": 20})  # git answers, but the time is up before the new files are read
                globals()["LEAK_S"] = -1.0
                assert "couldn't look at all" in leak_reason("git add -A", _r, _own)[1], "the new files count against the same time"
            finally:
                subprocess.run = _real
                globals()["LEAK_S"] = _budget
            assert "late.py" in leak_reason("git add -A", _r, _own)[1], "with time enough it is found"
            for _i in range(301):
                (_f.parent / f"n{_i}.txt").write_text("x", encoding="utf-8")
            (_f.parent / "late.py").unlink()
            assert leak_reason("git commit -m four", _r, _own) is None and leak_reason("git add -A", _r, _own)[0] == "ask", "too many new files: asked only when they go in"
            os.mkdir(os.path.join(_r, "sub")), (_f.parent / "sub" / "mine.py").write_text("p = 'Kite7-Lamp3'\n", encoding="utf-8")  # Monday's own pull request: these files only
            assert leak_reason("", _r, _own, []) is None and leak_reason("", _r, _own, ["n1.txt"]) is None, "another file's password isn't in it"
            assert "mine.py" in leak_reason("", _r, _own, ["sub/mine.py"])[1] and "mine.py" in leak_reason("", os.path.join(_r, "sub"), _own, ["mine.py"])[1], "a new one, and from a project inside it"
            _f.write_text("x = 1\np = 'Kite7-Lamp3'\n", encoding="utf-8")
            assert "a.py" in leak_reason("", _r, _own, ["a.py"])[1] and leak_reason("", _r, _own, ["n1.txt"]) is None, "a changed one"
    leaks()
    other = claude([{**recs[0], "cwd": r"C:\Users\dev\shop"}, recs[3]])
    me = {"edits": {}}
    now = _ts(T("15:30"))  # (T takes minutes:seconds: five minutes after the edit)
    assert "Claude Code in shop edited billing.ts 5 min ago" in guard_reason({"other.jsonl": other, "me.jsonl": me}, "me.jsonl",
                                                                               r"C:\Users\dev\shop\src\billing.ts", now)
    assert guard_reason({"other.jsonl": other}, "other.jsonl", r"C:\Users\dev\shop\src\billing.ts", now) is None, "its own edit"
    assert guard_reason({"other.jsonl": other}, "me.jsonl", r"C:\Users\dev\shop\src\billing.ts", now + GUARD_S) is None, "long ago"
    assert guard_reason({"other.jsonl": other}, "me.jsonl", r"C:\Users\dev\shop\src\cart.ts", now) is None, "another file"
    # 2026-12-05 (Dotpals' fix loop, the rest): stale, untested, unreadable, changed tests, failures found not caused, the ship gate, the guard's
    # own window; each on a made-up log of its own
    def session(*steps):
        recs, n = [{"type": "user", "timestamp": T("00:01"), "cwd": r"C:\Users\dev\shop", "message": {"content": "Fix the rounding"}}], 1
        for kind, a, b in steps:
            n += 1
            at = T(f"{n:02d}:00")
            if kind == "run":  # a: the command; b: (exit ok, its output)
                recs += [{"type": "assistant", "timestamp": at, "message": {"content": [{"type": "tool_use", "id": f"r{n}", "name": "Bash", "input": {"command": a}}]}},
                         {"type": "user", "timestamp": at, "message": {"content": [{"type": "tool_result", "tool_use_id": f"r{n}", "is_error": not b[0], "content": b[1]}]}}]
            else:  # an edit: a the file, b (old, new)
                recs += [{"type": "assistant", "timestamp": at, "message": {"content": [{"type": "tool_use", "id": f"e{n}", "name": "Edit", "input": {
                    "file_path": "C:\\Users\\dev\\shop\\" + a, "old_string": b[0], "new_string": b[1]}}]}},
                         {"type": "user", "timestamp": at, "message": {"content": [{"type": "tool_result", "tool_use_id": f"e{n}", "content": "ok"}]}}]
        return claude(recs)
    fix = ("edit", "src\\billing.ts", ("floor(x)", "round(x)"))
    green, red = "Tests:       3 passed, 3 total", "FAIL test/a.test.js\n  ● vat › rounds\n\nTests:       1 failed, 2 passed, 3 total"
    old_red = "FAIL test/a.test.js\n  ● old › breaks\n\nTests:       1 failed, 2 passed, 3 total"
    u = session(fix)
    assert stop_check(u, 0)["reason"] is None, "untested work in a project whose tests Monday doesn't know: never held up"
    u["test_cmd"] = "npm test"
    c = stop_check(u, 0)
    assert c["kind"] == "sent-back" and "didn't run the tests. Run `npm test`" in c["reason"] and "without running the tests" in c["text"], c
    assert session(("run", "cd app && CI=1 npm test 2>&1 | tail -5", (True, green)))["test_cmd"] == "npm test", "how it ran them, typed again"
    st_ = session(("run", "npm test", (True, green)), fix)
    c = stop_check(st_, 0)
    assert c["kind"] == "sent-back" and "you changed billing.ts after the last test run" in c["reason"], c
    assert gate_reason(st_, "gh pr create --fill") == ("ask", "Monday's gate: billing.ts changed and no passing test run came after. Open the pull request anyway?"), \
        gate_reason(st_, "gh pr create --fill")
    assert gate_reason(st_, "npm test && git commit -m vat") is None, "a commit only if the tests pass: not gated (evidence.ships)"
    un = session(fix, ("run", "npm test | tail -3", (True, "done")))
    c1 = stop_check(un, 0)
    c2 = stop_check(un, 1)
    assert c1["kind"] == "sent-back" and "without cutting their output" in c1["reason"] and c2["reason"] is None and c2["kind"] == "ask-you" \
        and "Please take a look" in c2["text"], (c1, c2)
    bl = session(("run", "npm test", (False, red)), ("edit", "test\\vat.test.js", ("expect(vat(10)).toBe(2);\nexpect(vat(3)).toBe(1);", "expect(vat(10)).toBe(2);")),
                 ("run", "npm test", (True, green)))
    c1 = stop_check(bl, 0)
    assert c1["kind"] == "sent-back" and "made the tests pass by changing them" in c1["reason"] and stop_check(bl, 1)["reason"] is None, \
        ("tests changed to pass: back once to put them back or say why", c1)
    found = session(("run", "npm test", (False, old_red)), fix, ("run", "npm test", (False, old_red)))
    assert trouble(found) is None and stop_check(found, 0)["reason"] is None and gate_reason(found, "git commit -m x") is None, \
        "failing before its first change, and only that: found, not caused"
    caused = session(("run", "npm test", (True, green)), fix, ("run", "npm test", (False, red)))
    c = stop_check(caused, 0)
    assert c["kind"] == "sent-back" and "failed after your change (1 failed, 2 passed" in c["reason"] and gate_reason(caused, "git push")[0] == "deny", c
    g = stop_check(caused, FIX_TRIES)
    assert g["reason"] is None and g["kind"] == "gave-up" and "stopped, but the tests still fail (1 failed, 2 passed" in g["text"], g
    assert guard_reason({"other.jsonl": other}, "me.jsonl", r"C:\Users\dev\shop\src\billing.ts", now, window=60) is None, "the owner's shorter window"
    # Dotpals' alerts: going in circles, two agents on one file (once each), and the morning brief
    st = lambda ok, cmd="npm test", at=0.0: {"kind": "RUN", "label": cmd, "ok": ok, "id": None, "test": True, "push": False, "at": at, "took": 1, "cmd": cmd}  # noqa: E731
    circling = {**_new("Codex"), "steps": [st(False, at=1), st(False, at=2), st(True, "ls", 3), st(False, at=4)], "started": 1}
    assert stuck(circling, 10)[1] == "Going in circles? `npm test` still fails after 3 tries" and stuck({**circling, "done_at": 9}, 10) is None
    assert stuck({**circling, "steps": circling["steps"][:2]}, 10) is None and stuck({**circling, "steps": circling["steps"] + [st(None, at=5)]}, 10) is None
    assert stuck(circling, 4 + STUCK_QUIET_S + 1) is None, "left going in circles long ago (a Monday restart reads it again): not going any more"
    flipper = _new("Claude Code")
    flipper["cwd"] = r"C:\Users\dev\shop"
    for n_, (old, new) in enumerate([("a = 1", "a = 2"), ("a = 2", "a = 1"), ("a = 1", "a = 2"), ("a = 2", "a = 1")]):
        flipper["last"] = 10.0 + n_
        _step(flipper, "EDIT", "app.py", f"e{n_}")
        _edited(flipper, "app.py", *_changed(old, new))
        flipper["steps"][-1]["ok"] = True
    sw = [x["swap"] for x in flipper["steps"]]
    assert sw[0] == sw[2] and sw[1] == (sw[0][0], sw[0][2], sw[0][1]), sw
    assert stuck({**flipper, "steps": flipper["steps"][:2]}, 20) is None, "undone once: not yet"
    assert stuck(flipper, 20) == ("flip", "`app.py` keeps changing back and forth: an edit undone 3 times"), stuck(flipper, 20)
    misses = {**_new("Claude Code"), "steps": [{**x, "ok": False} for x in flipper["steps"][:3]], "started": 9}
    assert stuck(misses, 20)[1] == "Going in circles? Editing `app.py` still fails after 3 tries", "an edit to one file failing 3 times"
    _step(flipper, "EDIT", "a.py, b.py", "e9")
    _edited(flipper, "b.py", ["x"], ["y"])
    assert "swap" not in flipper["steps"][-1], "a patch over several files mixes their lines: not one file's edit"
    quiet = {**_new("Codex"), "steps": [st(True, "ls", 100), st(False, "make a", 300), st(False, "make b", 500)], "started": 50}
    assert stuck(quiet, 500) is None and stuck(quiet, 100 + STUCK_QUIET_S + 1)[1].startswith("Nothing has worked for 10 minutes: 2 steps failed")
    later = claude([{**recs[0], "cwd": r"C:\Users\dev\shop"}, recs[3]])
    later["agent"], later["edits"] = "Codex", {k: v + 120 for k, v in other["edits"].items()}
    found = clashes({"a.jsonl": other, "b.jsonl": later}, now)
    assert len(found) == 1 and found[0][1] == "Codex is editing billing.ts, which Claude Code (shop) changed 2 min ago", found
    assert not clashes({"a.jsonl": other}, now) and not clashes({"a.jsonl": other, "b.jsonl": later}, now + 2 * GUARD_S), "one session, or long ago"
    told = {}
    said = alerts([{"key": "c.jsonl", "summary": circling}], 10, told)
    assert [(a["kind"], a["agent"], a["text"]) for a in said] == [("stuck", "Codex", "Going in circles? `npm test` still fails after 3 tries")], said
    assert alerts([{"key": "c.jsonl", "summary": circling}], 11, told) == [], "told once"
    pair = [{"key": "a.jsonl", "summary": other}, {"key": "b.jsonl", "summary": later}]
    said = alerts(pair, now, told)
    assert [(a["kind"], a["agent"]) for a in said] == [("clash", None)] and said[0]["text"].startswith("Codex is editing billing.ts") and not alerts(pair, now + 1, told)
    told = dict.fromkeys(range(250), 0)
    assert alerts([], 0, told) == [] and len(told) == 200 and 249 in told, "it remembers the last 200"
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        log = Path(d) / "s.jsonl"
        log.write_text("\n".join(json.dumps({**r, "timestamp": datetime.fromtimestamp(time.time() - 3600).isoformat()}) for r in recs[:4]) + "\n", encoding="utf-8")
        os.utime(log, (time.time() - 3600, time.time() - 3600))  # its last line an hour ago: no longer working, so unfinished
        pr = brief(time.time(), [("Claude Code", str(log))])
        assert pr == {"shop": {"requests": 1, "unfinished": 1, "failing": True, "check": 0}}, pr
        assert brief_line(pr) == "Since yesterday: 1 request in 1 project · 1 unfinished · tests failing or untested in shop", brief_line(pr)
        assert brief_line({}) == "" and brief(time.time(), [("Claude Code", str(Path(d) / "gone.jsonl"))]) == {}
    piped = claude([recs[0], {"type": "assistant", "timestamp": T("10:05"), "message": {"content": [
        {"type": "tool_use", "id": "p1", "name": "Bash", "input": {"command": "npm test | tail -3"}}]}},
        {"type": "user", "timestamp": T("10:06"), "message": {"content": [{"type": "tool_result", "tool_use_id": "p1", "content": "done"}]}}])
    assert piped["tests"]["ok"] is None and words({"summary": piped, "state": "working"})[1][-1].startswith("Tests unclear: its output went through a pipe"), \
        ("a piped run's exit code is the pipe's: unclear, never passed", piped["tests"])
    grep = claude([recs[0], {"type": "assistant", "timestamp": T("10:05"), "message": {"content": [
        {"type": "tool_use", "id": "g1", "name": "Bash", "input": {"command": "grep -rn \"npm test\" README.md"}}]}}])
    assert not grep["steps"][-1]["test"], "a command that mentions a test command isn't a test run"
    assert state(s, mtime=_ts(T("10:31")), now=_ts(T("10:50"))) == "working" and s["done_at"] is None
    s2 = claude(recs + [{"type": "assistant", "timestamp": T("11:47"), "message": {"stop_reason": "end_turn", "content": [
        {"type": "text", "text": "Fixed the VAT rounding in billing.ts: it rounded down. All 48 tests pass."}]}}])
    assert state(s2, mtime=_ts(T("11:47")), now=_ts(T("11:50"))) == "done" and s2["took"] == 107.0
    title, lines = words({"summary": s2, "state": "done"})
    assert title == "Claude Code · shop · done in 1m 47s" and lines[1].startswith("Fixed the VAT rounding"), (title, lines)
    s3 = claude(recs + [{"type": "assistant", "timestamp": T("10:40"), "message": {"content": [{"type": "tool_use", "id": "t4", "name": "Write", "input": {
        "file_path": r"C:\Users\dev\AppData\Local\Temp\try.ps1", "content": "# a scratch try, " + "word " * 40}}]}}])
    assert s3["tests"]["changed_since"] == ["billing.ts"] and s3["diff"]["file"] == "try.ps1", "a scratch file outside the project isn't untested code"
    whole = diff_words({"summary": s3, "state": "working"})
    assert whole["rows"][1] == ["+", None, None, "# a scratch try, " + "word " * 40] and whole["path"].endswith("try.ps1"), \
        "a line whole, not cut at a word: the notch wraps it"
    assert diff_words({"summary": s, "state": "working"}) == {"path": r"C:\Users\dev\shop\src\billing.ts", "file": "billing.ts", "removed": 1,
                                                              "added": 1, "more": 0, "rows": [["@", None, None, ""],
                                                              ["-", None, None, "const vat = Math.floor(net * rate * 100) / 100;"],
                                                              ["+", None, None, "const vat = Math.round(net * rate * 100) / 100;"]]}, \
        "the code card's rows before Claude Code's own result is read: removed then added, no line numbers made up"
    assert diff_words({"summary": s2, "state": "done"})["file"] == "billing.ts" and diff_words({"summary": claude(recs[:1]), "state": "working"}) == [], \
        "done: its last edit still shown (the owner wants the real edits); no edit yet: no card"
    real = claude(recs + [{"type": "user", "timestamp": T("10:31"), "toolUseResult": {  # Claude Code's own result of that edit
        "filePath": r"C:\Users\dev\shop\src\billing.ts", "oldString": "x", "newString": "y", "structuredPatch": [
            {"oldStart": 11, "oldLines": 3, "newStart": 11, "newLines": 3, "lines": [
                " export function vat(net, rate) {", "-  const vat = Math.floor(net * rate * 100) / 100;",
                "+  const vat = Math.round(net * rate * 100) / 100;", "   return vat", "\\ No newline at end of file"]},
            {"oldStart": 40, "oldLines": 1, "newStart": 40, "newLines": 2, "lines": [" }", "+export const RATE = 0.2"]}]},
        "message": {"content": [{"type": "tool_result", "tool_use_id": "t3", "content": "The file has been updated."}]}}])
    assert diff_words({"summary": real, "state": "working"})["rows"] == [
        ["@", 11, 11, ""], [" ", 11, 11, "export function vat(net, rate) {"], ["-", 12, None, "  const vat = Math.floor(net * rate * 100) / 100;"],
        ["+", None, 12, "  const vat = Math.round(net * rate * 100) / 100;"], [" ", 13, 13, "  return vat"],
        ["@", 40, 40, ""], [" ", 40, 40, "}"], ["+", None, 41, "export const RATE = 0.2"]], \
        "Claude Code's own hunks: each line by its number, the old for a removed one and the new for an added one, the lines around kept"
    other = claude(recs + [{"type": "user", "toolUseResult": {"filePath": r"C:\x\other.ts", "structuredPatch": [{"oldStart": 1, "newStart": 1,
                                                                                                                "lines": ["+z"]}]}}])
    assert "hunks" not in other["diff"], "another file's result isn't this edit's"
    made = claude(recs + [{"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t9", "name": "Write", "input": {
        "file_path": r"C:\Users\dev\shop\src\new.ts", "content": "a\nb"}}]}},
        {"type": "user", "toolUseResult": {"type": "create", "filePath": r"C:\Users\dev\shop\src\new.ts", "content": "a\nb", "structuredPatch": []},
         "message": {"content": [{"type": "tool_result", "tool_use_id": "t9", "content": "File created"}]}}])
    assert diff_words({"summary": made, "state": "working"})["rows"] == [["@", 0, 1, ""], ["+", None, 1, "a"], ["+", None, 2, "b"]], \
        "a new file: its lines from 1"
    long = claude(recs + [{"type": "user", "toolUseResult": {"filePath": r"C:\Users\dev\shop\src\billing.ts", "structuredPatch": [
        {"oldStart": 1, "newStart": 1, "lines": [f"+line {i}" for i in range(100)]}]}}])
    lw = diff_words({"summary": long, "state": "working"})
    assert len(lw["rows"]) == DIFF_ROWS and lw["more"] == 101 - DIFF_ROWS and lw["rows"][-1][2] == DIFF_ROWS - 1, \
        "at most DIFF_ROWS rows to the notch, the rest counted"
    assert not any(x.startswith(("− ", "+ ")) for x in words({"summary": s, "state": "working"})[1]), "the edit is the card's, not the words'"
    assert meters({"summary": s, "state": "working"}) == [{"kind": "plan", "label": "Plan 2/4 · Fix the rounding in billing.ts", "of": 0.5},
                                                          {"kind": "use", "label": "Claude Code use: N/A (its log doesn't say)", "of": None}], \
        "Dotpals' bars: the plan on step 2 of 4; Claude's limits aren't in its log, so words only"
    assert [m["kind"] for m in meters({"summary": s2, "state": "done"})] == ["use"], "done: no plan bar"
    assert not any(x.startswith(("Plan ", "Context ")) or " use: " in x for x in words({"summary": s, "state": "working"})[1]), \
        "the plan, the context and the limits are the bars', not the words'"
    assert words({"summary": claude(recs[:1] + recs[3:4]), "state": "working"})[0] == "Claude Code · shop · Editing billing.ts"
    up = lambda i, inp: {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": i, "name": "mcp__ccd_turn__update_plan", "input": inp}]}}  # noqa: E731
    p = claude([up("p1", {"items": [{"content": c, "status": "pending"} for c in "abcd"]}), up("p2", {"done": [2, 1], "start": 3}),
                up("p3", {"done": [9]})])
    assert plan_line(p) == "3/4 · c", "the app's done/start marks, a step out of range ignored"
    tool = lambda at, *uses: {"type": "assistant", "timestamp": T(at), "message": {"content": [  # noqa: E731
        {"type": "tool_use", "id": i, "name": n, "input": inp} for i, n, inp in uses]}}
    res = lambda at, *rs: {"type": "user", "timestamp": T(at), "message": {"content": [  # noqa: E731
        {"type": "tool_result", "tool_use_id": i, "content": out, "is_error": bad} for i, out, bad in rs]}}
    day = [recs[0], tool("10:02", ("r1", "Read", {"file_path": r"C:\Users\dev\shop\src\billing.ts"}), ("b1", "Bash", {"command": "npm test"})),
           res("10:03", ("b1", "1 failed, 47 passed", True)), recs[3],
           tool("10:40", ("b2", "Bash", {"command": "npm test"}), ("b3", "Bash", {"command": "git push origin main", "description": "Push to main"})),
           res("10:41", ("b2", "48 passed", False), ("b3", "main -> main", False)),
           {"type": "assistant", "timestamp": T("11:47"), "message": {"stop_reason": "end_turn", "content": [
               {"type": "text", "text": "Fixed the VAT rounding in billing.ts: it rounded down. All 48 tests pass, and it's pushed to main."}]}},
           {"type": "user", "timestamp": T("12:00"), "message": {"content": "Make the checkout button bigger"}},
           tool("12:05", ("e2", "Edit", {"file_path": r"C:\Users\dev\shop\src\app.tsx", "old_string": '<div>\n  <Button size="s" />\n</div>',
                                         "new_string": '<div>\n  <Button size="l" />\n</div>'}))]
    sd = claude(day)
    entries = sd["story"] + [{**_entry(sd), "current": True}]
    e1 = entries[0]
    assert [e["asked"] for e in entries] == ["Fix the VAT rounding, then push to main", "Make the checkout button bigger"], entries
    assert (e1["files"], e1["test_runs"], e1["pushed"], e1["reads"], e1["read_in"], e1["runs"], e1["took"]) == \
        ({"billing.ts": [1, 1]}, [False, True], True, 1, "src", 3, 107.0), e1
    assert entries[1]["files"] == {"app.tsx": [1, 1]}, "difflib: the one line that changed, not the three replaced"
    hm = lambda at: time.strftime("%H:%M", time.localtime(_ts(T(at))))  # noqa: E731
    assert story_words("Claude Code", entries, sd) == [
        "Today · 2 requests · 2 files changed · 3 commands · 1m 47s of agent work",
        f"! Tests passed at {hm('10:41')}; app.tsx changed since: not tested",
        "", f"{hm('12:00')} You asked: Make the checkout button bigger", "· Changed app.tsx  +1 −1", "Working…",
        "", f"{hm('10:00')} You asked: Fix the VAT rounding, then push to main",
        "Claude Code: Fixed the VAT rounding in billing.ts: it rounded down. All 48 tests pass, and it's pushed to main.",
        "· Changed billing.ts  +1 −1", "· Tests failed once, then passed (npm test)", "· Pushed", "· Looked through 1 file in src/",
        "✓ Done in 1m 47s"], story_words("Claude Code", entries, sd)
    assert story_words("Claude Code", entries, sd, shown=1)[-1] == "(Copy today has all 2 requests.)"
    assert _tests([False, False, True]) == "Tests failed 2 times, then passed" and _tests([True, False]) == "Tests failed"
    assert steps_words(claude(day[:7])) == [  # the first request, to its end: Dotpals' "fixed on try 2"
        "4 key steps · 1 problem, fixed", "RUN · npm test · 1s ✗ fixed on try 2", "EDIT · billing.ts …",  # (T("10:02") is 20:10:02)
        "RUN · npm test · try 2 · 1s ✓", "RUN · Push to main · 1s ✓"], steps_words(claude(day[:7]))
    assert steps_words(claude(recs[:1])) == [] and (_took(0.65), _took(65)) == ("650 ms", "1m 5s")
    first = claude(day[:7])  # Dotpals' filters of the same request: its chips count, its tries stay numbered
    assert steps_words(first, view="problems") == ["1 problem, fixed", "RUN · npm test · 1s ✗ fixed on try 2"], steps_words(first, view="problems")
    assert steps_words(first, view="changes") == ["1 change · no problems", "EDIT · billing.ts …"] and \
        steps_words(first, view="commands")[0] == "3 commands · 1 problem, fixed", steps_words(first, view="commands")
    assert [(v, chip) for v, chip, _ in steps_views(first)] == [("key", "Key steps 4"), ("changes", "Changes 1"), ("commands", "Commands 3"),
                                                                ("problems", "Problems 1"), ("all", "All 5"), ("files", "Files 1"),
                                                                ("check", "Check ✓")], steps_views(first)
    assert steps_views(first)[-2][2] == ["Changed · 1", "billing.ts  +1 −1"] and steps_views(claude(recs[:1])) == [], \
        "Dotpals' Files: what this request changed; no steps yet, no Steps"
    # Dotpals' Ready to merge?, why it stopped, the claim check, the flags, the helpers and "Using" (pass 9)
    assert steps_views(first)[-1][2] == ["Ready to merge", "✓ Tests ran", "✓ Tests ran after the last change", "✓ Tests passed",
                                         "✓ No failures left behind", "✓ Nothing risky"], steps_views(first)[-1][2]
    assert readiness_line(readiness(first)) == "✓ Ready to merge: tests ran after the last change and passed, nothing risky" and \
        readiness_line(readiness(first)) in words({"summary": first, "state": "done"})[1] and readiness(sd) is None, "the next request: still working"
    bad = claude([{"type": "user", "timestamp": T("30:00"), "cwd": r"C:\Users\dev\shop", "message": {"content": "Wire the payment key"}},
                  tool("30:01", ("k1", "Edit", {"file_path": r"C:\Users\dev\shop\.env", "old_string": "KEY=", "new_string": "KEY=abc"}),
                       ("k2", "Edit", {"file_path": r"C:\Users\dev\shop\src\pay.ts", "old_string": "a", "new_string": "b"}),
                       ("k3", "Bash", {"command": "npm test"})),
                  res("30:02", ("k1", "ok", False), ("k2", "ok", False), ("k3", "1 failed, 47 passed", True)),
                  {"type": "assistant", "timestamp": T("30:03"), "message": {"stop_reason": "end_turn", "content": [
                      {"type": "text", "text": "Wired the key in pay.ts and committed the fix."}]}}])
    r = readiness(bad)
    assert r["problems"] == ["Tests are failing", "`npm test` failed and wasn't fixed", "Changed .env, which usually holds secrets",
                             "Said it committed, but no commit ran"], r
    assert readiness_line(r) == ("! Not ready to merge: Tests are failing · `npm test` failed and wasn't fixed · Changed .env, which usually holds "
                                 "secrets · and 1 more") and readiness_line(r) in words({"summary": bad, "state": "done"})[1]
    assert why_stopped(bad) == "Said it was done, but the tests are failing" and [c["rule"] for c in claims_of(bad)] == ["commit"]
    asked = claude([recs[0], {"type": "assistant", "timestamp": T("31:00"), "message": {"stop_reason": "end_turn", "content": [
        {"type": "text", "text": "I found two places that round. Which one should I change?"}]}}])
    assert [ended({"summary": x, "state": st}) for x, st in ((bad, "done"), (asked, "done"), (bad, "working"), (asked, "idle"),
                                                             ({**bad, "cut_at": 9}, "done"), ({**bad, "steps": [], "test_runs": [False, True]}, "done"))] ==         ["failed", "done", None, None, None, "done"], "a pill's badge: only what the session's own log says"
    assert why_stopped(asked) == "Finished with a question for you" and readiness(asked) is None and \
        words({"summary": asked, "state": "done"})[1][-1] == "Finished with a question for you", "no code changed: why it stopped instead"
    hp = claude([recs[0], tool("40:00", ("a1", "Agent", {"description": "Find the VAT code", "subagent_type": "Explore"}),
                               ("a2", "Agent", {"description": "Review the fix", "subagent_type": "general-purpose", "run_in_background": True})),
                 res("40:30", ("a1", "Found it in billing.ts", False), ("a2", "Async agent launched", False)),
                 tool("40:31", ("k1", "Skill", {"skill": "ponytail:ponytail-gain"}), ("k2", "Skill", {"skill": "loop"}), ("k3", "Skill", {"skill": "loop"}),
                      ("m1", "mcp__plugin_engineering_github__create_issue", {}), ("m2", "mcp__fec71dca-d3ec-4e60-a9c9-5e566e637d4b__firecrawl_search", {}),
                      ("m3", "mcp__ccd_session__mark_chapter", {}), ("m4", "mcp__ccd_session__start_session", {}),
                      ("m5", "mcp__ccd_turn__update_plan", {"items": [{"content": "x", "status": "in_progress"}]}))])
    assert helpers_line(hp, _ts(T("40:40"))) == "Helpers · 1 working: Explore: Find the VAT code ✓, general-purpose: Review the fix", \
        helpers_line(hp, _ts(T("40:40")))
    assert toolkit_line(hp) == "Using · skills loop, ponytail-gain (ponytail) · tools ccd_session, github (engineering), connector · 2 helper agents", \
        toolkit_line(hp)
    assert plan_line(hp) == "1/1 · x", "the app's plan tool is still the plan, not one of the tools it used"
    claude([{"type": "attachment", "timestamp": T("41:00"), "attachment": {"type": "queued_command", "prompt":
             "<task-notification>\n<task-id>x</task-id>\n<tool-use-id>a2</tool-use-id>\n<status>completed</status>\n</task-notification>"}}], hp)
    assert [x["ok"] for x in hp["steps"] if x["kind"] == "AGENT"] == [True, True] and helpers_line(hp, _ts(T("43:00"))) == "", \
        "a background helper ends with its task notification; a finished one goes after HELPERS_S"
    bgr = claude([recs[0], tool("50:00", ("g1", "Bash", {"command": "npm test", "run_in_background": True})),
                  res("50:01", ("g1", "Command running in background with ID: b1", False))])
    assert bgr["steps"][-1]["ok"] is None and not bgr["test_runs"], "a background run isn't over when its call returns"
    claude([{"type": "user", "timestamp": T("52:00"), "message": {"content": "<task-notification>\n<tool-use-id>g1</tool-use-id>\n<status>failed</status>"
                                                                          "\n</task-notification>"}}], bgr)
    assert bgr["steps"][-1]["ok"] is False and bgr["test_runs"] == [False] and bgr["asked"] == recs[0]["message"]["content"], \
        "its notification ends it, and isn't the owner asking"
    claude([{"type": "user", "timestamp": T("52:05"), "message": {"content": [{"type": "text", "text": "[Request interrupted by user]"}]}}], bgr)
    assert why_stopped(bgr) == "Stopped before it finished (interrupted)" and state(bgr, _ts(T("52:05")), _ts(T("52:06"))) == "idle" and \
        "Stopped before it finished (interrupted)" in words({"summary": bgr, "state": "idle"})[1]
    fv = claude([recs[0], tool("60:00", ("f1", "Read", {"file_path": r"C:\Users\dev\shop\src\cart.ts"}),
                               ("f2", "Read", {"file_path": r"C:\Users\dev\shop\src\billing.ts"})),
                 recs[3], tool("60:05", ("f3", "Edit", {"file_path": r"C:\Users\dev\shop\src\billing.ts", "old_string": "round", "new_string": "ceil"}))])
    assert dict((v, ls) for v, _, ls in steps_views(fv))["files"] == ["Changed · 1", "billing.ts  +2 −2 · edited 2×", "Only read · 1: cart.ts"], \
        steps_views(fv)
    risky = claude([recs[0], tool("70:00", ("x1", "Bash", {"command": "git push --force origin main"}))])
    assert "Worth a second look: Force-pushed to git" in words({"summary": risky, "state": "working"})[1] and \
        steps_views(risky)[-1][:2] == ["check", "Check 1"], "a flag as it happens, before the request ends"
    assert ask_flags("Bash", {"command": "git push --force origin main"}) == ["Force-pushes to git (can overwrite others' work)"]
    # Dotpals' hand-off note (Continue in, Copy) from this made-up day, and the console command that starts the next agent
    note = handoff_note("Claude Code", entries, sd, now=_ts(T("12:10")))
    assert note.startswith("# Hand-off from Claude Code · shop\n\nYou're continuing work another agent started.") and \
        "then continue: “Make the checkout button bigger”." in note, note[:300]
    assert "## The original ask\n\n> Fix the VAT rounding, then push to main\n" in note and "## The last request\n\n> Make the checkout button bigger\n" in note
    assert "## What was done\n\nChanged: `app.tsx` +1 −1\nStill working, or stopped before it ended." in note, note
    assert "- “Fix the VAT rounding, then push to main”: Fixed the VAT rounding in billing.ts: it rounded down." in note
    assert "## Files changed in this session\n\n- `src\\billing.ts`\n- `src\\app.tsx`\n" in note, note
    assert "## Tests\n\nTests passed: 48 passed; app.tsx changed since, not tested. (Only the tests the agent ran" in note
    assert "## Claude Code's last message\n\n> Fixed the VAT rounding in billing.ts: it rounded down." in note and note.endswith("really stand._\n")
    assert handoff_note("Codex", [], _new("Codex")) is None, "nothing to hand off yet"
    sd2 = claude(day[:1] + [tool("10:01", ("w1", "Write", {"file_path": r"C:\Users\dev\AppData\Local\Temp\scratch\probe.py", "content": "x"}))], claude(day))
    sd2["asked"] = 'look at this <pasted_content id="a1">LONG LOG\nmore</pasted_content> and fix it'
    n2 = handoff_note("Claude Code", [], sd2)
    assert "- and 1 file outside the project (scratch files, notes)" in n2 and "probe.py" not in n2, n2
    assert "> look at this [pasted text] and fix it" in n2 and "pasted_content" not in n2, n2
    exe, nf = r"C:\Users\me\AppData\Local\OpenAI\Codex\bin\x\codex.exe", r"E:\monday\app\data\handoff\n.md"
    assert handoff_command(exe, [handoff_prompt(nf)]) == f'cmd.exe /s /k ""{exe}" "Read {nf} and continue the work it describes.""'
    assert handoff_command(r"C:\npm\gemini.CMD", ["-i", "Read x.md"]) == 'cmd.exe /s /k ""C:\\npm\\gemini.CMD" -i "Read x.md""'
    for bad in ('a"b', "100%", "x\ny"):
        try:
            handoff_command(exe, [bad])
            raise AssertionError(bad)
        except ValueError:
            pass
    assert ask_flags("Edit", {"file_path": r"C:\shop\.env"}) == ["Changes .env, which usually holds secrets"] and \
        ask_flags("Read", {"file_path": r"C:\Users\dev\.ssh\id_rsa"}) == ["Reads id_rsa, which usually holds secrets"] and \
        ask_flags("Bash", {"command": "npm test"}) == []
    assert claude([{"type": "user", "entrypoint": "claude-desktop", "cwd": r"E:\monday", "message": {"content": "hi"}}])["entry"] == \
        "claude-desktop" and codex([{"type": "session_meta", "payload": {"cwd": r"C:\shop", "originator": "Codex Desktop"}}])["entry"] == \
        "Codex Desktop", "where each runs, from its own log"
    assert ask_words("Bash", {"command": "git push origin main\necho done", "description": "Push"}) == ("run a command", "git push origin main")
    q2 = {"questions": [{"question": "Which pills?", "header": "Pills", "multiSelect": True,
                         "options": [{"label": "Agents", "description": "yours"}, {"label": ""}, "x", {"label": "IDE"}]},
                        {"question": "  ", "options": []}, {"question": "Reload now?", "options": [{"label": "Yes"}, {"label": "No"}]}]}
    assert ask_questions("AskUserQuestion", q2) == [
        {"question": "Which pills?", "header": "Pills", "multi": True, "options": [{"label": "Agents", "description": "yours"},
                                                                                     {"label": "IDE", "description": ""}]},
        {"question": "Reload now?", "header": "", "multi": False, "options": [{"label": "Yes", "description": ""}, {"label": "No", "description": ""}]}], \
        "Claude Code's questions with their options, blanks dropped, nothing invented"
    assert ask_questions("Bash", q2) is None and ask_questions("AskUserQuestion", {"questions": "x"}) is None
    qq = ask_questions("AskUserQuestion", q2)
    assert answers_cover(qq, {"Which pills?": "Agents, IDE", "Reload now?": "Yes"}) and not answers_cover(qq, {"Which pills?": "Agents"}) \
        and not answers_cover(qq, {"Which pills?": " ", "Reload now?": "Yes"}) and not answers_cover(qq, None), "every question answered"
    assert ask_words("AskUserQuestion", q2) == ("ask you 2 questions", "Which pills?") and ask_words("AskUserQuestion", {})[0] == "ask you"
    assert ask_words("ExitPlanMode", {"plan": "# Fix the notch\n\nsteps"}) == ("start on its plan", "Fix the notch")
    assert ask_full("Bash", {"command": "git status\nrm -rf C:/shop"}) == "git status\nrm -rf C:/shop" and ask_full("Bash", {"command": " npm  test\n"}) == "", \
        "every line of a command, and nothing when its one line is already shown"
    assert ask_full("PowerShell", {"command": "x " * 200}).endswith("x") and ask_full("ExitPlanMode", {"plan": "# Fix\n\nsteps"}) == "# Fix\n\nsteps"
    assert ask_full("mcp__m__t", {"a": "b " * 200}).startswith('{"a": "b b') and ask_full("mcp__m__t", {"a": 1}) == "" == ask_full("Edit", {"file_path": "x"}) == ask_full(None, None)
    assert (_f := ask_full("Bash", {"command": "a" * 5000})).startswith("a" * ASK_FULL + "\n… 1,000 more characters"), _f[-90:]
    # an edit is allowed for what it changes, not only for where (2026-12-23: the card had the path alone)
    assert ask_full("Edit", {"file_path": "x", "old_string": "a = 1\nb = 2", "new_string": "a = 3"}) == "- a = 1\n- b = 2\n+ a = 3"
    assert ask_full("MultiEdit", {"file_path": "x", "edits": [{"old_string": "a", "new_string": "b"}, {"old_string": "c", "new_string": ""}]}) == "- a\n+ b\n\n- c"
    assert ask_full("Write", {"file_path": "x", "content": "one\ntwo\n"}) == "one\ntwo" and ask_full("NotebookEdit", {"notebook_path": "x", "new_source": "print(1)"}) == "+ print(1)"
    assert ask_full("Write", {"file_path": "x", "content": "a" * 5000}).endswith("in the agent's own window.") and ask_full("WebFetch", {"url": "x"}) == ""
    assert ask_words("Edit", {"file_path": r"C:\shop\billing.ts"}) == ("edit a file", r"C:\shop\billing.ts")
    p1 = {"command": "*** Begin Patch\n*** Update File: src/a.ts\n@@\n-x\n+y\n*** End Patch"}  # Codex's edits (docs/adr/0055)
    p3 = {"command": "*** Begin Patch\n*** Update File: src/a.ts\n*** Move to: ../out/a.ts\n@@\n+y\n  *** Add File: .env\n+KEY=1\n*** End Patch"}
    assert ask_words("apply_patch", p1) == ("edit a file", "src/a.ts") and ask_words("apply_patch", p3) == ("edit 3 files", "src/a.ts, ../out/a.ts, .env")
    assert ask_words("apply_patch", {"command": "x"})[1] == "a patch that names no file" and ask_full("apply_patch", p1) == p1["command"], "the whole patch can be read"
    assert any(".env" in f for f in ask_flags("apply_patch", p3)) and not ask_flags("apply_patch", p1), ask_flags("apply_patch", p3)
    net = {"command": "gh pr list", "description": "network-access api.github.com:443"}
    assert ask_words("Bash", net) == ("run a command online", "api.github.com:443 · gh pr list") and ask_full("Bash", net) == "", "the address and the command, both"
    assert ask_full("Bash", {**net, "command": "gh pr list\nrm -rf x"}) == "api.github.com:443 · gh pr list\nrm -rf x"
    assert ask_words("PowerShell", net)[0] == "run a command" == ask_words("Bash", {**net, "description": "about network-access x"})[0]
    assert ask_words("mcp__github__create_issue", {"title": "x"}) == ("use create issue", '{"title": "x"}') and ask_words(None, None)[0] == "use a tool"
    c1 = claude([{"type": "assistant", "timestamp": T("12:00"), "message": {"content": [], "usage": {
        "input_tokens": 1200, "cache_creation_input_tokens": 30000, "cache_read_input_tokens": 20000, "output_tokens": 300}}}])
    assert c1["context"] == {"used": 51200, "window": None} and \
        context_meter(c1["context"]) == {"kind": "context", "label": "Context 51k tokens (its log doesn't say how many fit)", "of": None}, \
        "Claude's log doesn't say what fits: tokens in words, no bar"
    c2 = codex([{"type": "event_msg", "timestamp": T("12:00"), "payload": {"type": "token_count", "info": {
        "last_token_usage": {"total_tokens": 22189}, "model_context_window": 258400}}}])
    assert context_meter(c2["context"]) == {"kind": "context", "label": "Context 9% (22k of 258k)", "of": 0.086} and context_meter(None) is None, \
        context_meter(c2["context"])
    assert (_dur(18868), _dur(107), _dur(58)) == ("5h 14m", "1m 47s", "58s")
    import tempfile
    with tempfile.TemporaryDirectory() as d:  # the Story reads the log whole, today only (yesterday's request isn't in today's story)
        p = os.path.join(d, "s.jsonl")
        with open(p, "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(r) + "\n" for r in [{"type": "user", "timestamp": "2026-10-14T10:00:00Z", "message": {"content": "Old one"}}, *day]))
        got, _ = story(p, "Claude Code", now=_ts(T("12:10")))
        assert [e["asked"] for e in got] == [e["asked"] for e in entries] and got[-1].get("current"), got
        ctx = {"id": "m0", "timestamp": T("00:00"), "type": "user", "content": [{"text": "<session_context>This is the Gemini CLI.</session_context>"}]}
        gm = [{"sessionId": "x", "projectHash": "h", "startTime": T("00:00"), "kind": "main"}, {"$set": {"messages": [ctx]}},
              {"$set": {"messages": [ctx, {"id": "m1", "timestamp": T("00:01"), "type": "user", "content": [{"text": "Make the install one line"}]},
                                     {"id": "m2", "timestamp": T("00:02"), "type": "gemini", "content": "", "toolCalls": [
                                         {"id": "g1", "name": "write_todos", "status": "success", "args": {"todos": [
                                             {"description": "Edit install.md", "status": "in_progress"}, {"description": "Check it", "status": "pending"}]}},
                                         {"id": "g2", "name": "read_file", "status": "success", "args": {"absolute_path": r"E:\docs\install.md"}},
                                         {"id": "g3", "name": "replace", "status": "success", "args": {"file_path": r"E:\docs\install.md",
                                          "old_string": "## Install\nnpm install -g dotpals", "new_string": "## Install in one line\nnpx dotpals setup"}},
                                         {"id": "g4", "name": "run_shell_command", "status": "error", "args": {"command": "npm test"}}]},
                                     {"id": "m3", "timestamp": T("00:30"), "type": "gemini", "content": [{"text": "Install is one line now."}]}]}}]
        slug = os.path.join(d, "docs-slug")  # ~/.gemini/tmp/<project>/ with .project_root
        os.makedirs(os.path.join(slug, "chats"))
        with open(os.path.join(slug, ".project_root"), "w", encoding="utf-8") as f:
            f.write(r"E:\docs")
        g = _place("Gemini CLI", os.path.join(slug, "chats", "session-1.jsonl"), gemini(gm))
        assert (g["project"], g["asked"], plan_line(g), g["said"], g["took"]) == ("docs", "Make the install one line", "1/2 · Edit install.md",
                                                                                "Install is one line now.", 29.0), g
        assert g["files"] == {"install.md": [2, 2]} and len(g["read"]) == 1 and g["test_runs"] == [False] and \
            state(g, mtime=_ts(T("00:30")), now=_ts(T("00:40"))) == "done", g
        assert gemini(gm, g)["cwd"] == r"E:\docs", "where it ran carries on from read to read"
        assert gemini(gm[:2])["asked"] is None, "Gemini's own context isn't the owner asking"
    assert _mondays({"cwd": str(MONDAY_DATA / "cli-chat")}) and not _mondays({"cwd": r"E:\unispace\land prediction"}) and not _mondays({})
    with tempfile.TemporaryDirectory() as d:  # a log read as it grows, a line caught half-written, = the log read at once
        p = os.path.join(d, "s.jsonl")
        third = json.dumps(recs[2])
        with open(p, "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(r) + "\n" for r in recs[:2]) + third[:20])
        got, end = read_new(p)
        s4 = claude(got)
        assert s4["tests"] is None and plan_line(s4), "the half-written result isn't read yet"
        with open(p, "a", encoding="utf-8") as f:
            f.write(third[20:] + "\n" + "".join(json.dumps(r) + "\n" for r in recs[3:]))
        got, end2 = read_new(p, end)
        assert claude(got, s4) == claude(recs) and end2 == os.path.getsize(p), "read as it grows = read at once"
    assert claude([{"type": "user", "message": {"content": "[Request interrupted by user]"}}])["asked"] is None
    assert claude([{"type": "user", "isCompactSummary": True, "message": {"content": "This session is being continued from a previous conversation"}}])["asked"] is None
    turn = [{"type": "user", "timestamp": T("10:00"), "message": {"content": "fix the tests"}},
            {"type": "assistant", "timestamp": T("10:05"), "message": {"stop_reason": "end_turn", "content": [{"type": "text", "text": "Done."}]}}]
    again = turn + [{"type": "user", "isMeta": True, "timestamp": T("10:06"), "message": {"content": "Stop hook feedback:\nthe tests failed"}},
                    {"type": "assistant", "timestamp": T("10:07"), "message": {"stop_reason": "tool_use", "content": [
                        {"type": "tool_use", "id": "t9", "name": "Bash", "input": {"command": "npm test"}}]}}]
    assert claude(turn)["done_at"] and claude(again)["done_at"] is None and claude(again)["asked"] == "fix the tests" and \
        state(claude(again), _ts(T("10:07")), now=_ts(T("10:08"))) == "working", "at work again after its turn ended: working, not done"
    assert claude(again + [turn[1] | {"timestamp": T("10:09")}])["took"] == 9.0, "and done when it ends again"
    cx = [{"type": "session_meta", "timestamp": T("00:00"), "payload": {"cwd": r"E:\monday\app"}},
          {"type": "response_item", "timestamp": T("00:01"), "payload": {"type": "message", "role": "user", "content": [
              {"type": "input_text", "text": "<environment_context>…</environment_context>"}]}},
          {"type": "response_item", "timestamp": T("00:02"), "payload": {"type": "message", "role": "user", "content": [
              {"type": "input_text", "text": "add a rate limit to login"}]}},
          {"type": "response_item", "timestamp": T("00:03"), "payload": {"type": "custom_tool_call", "name": "exec", "call_id": "c1",
                                                                         "input": 'const r = await tools.exec_command({cmd:"pytest -q"})'}},
          {"type": "response_item", "timestamp": T("00:04"), "payload": {"type": "custom_tool_call_output", "call_id": "c1", "output": [
              {"type": "input_text", "text": "Script completed\nOutput:\n1 failed, Exit code: 1"}]}},
          {"type": "response_item", "timestamp": T("00:05"), "payload": {"type": "custom_tool_call", "name": "exec", "call_id": "c2", "input":
              "tools.apply_patch(`*** Begin Patch\n*** Update File: src/routes/login.ts\n-app.post('/login', login);\n+app.post('/login', limiter, login);\n*** End Patch`)"}},
          {"type": "event_msg", "timestamp": T("00:06"), "payload": {"type": "token_count", "rate_limits": {
              "primary": {"used_percent": 64.2, "window_minutes": 300}, "secondary": {"used_percent": 30.0, "window_minutes": 10080}}}},
          {"type": "event_msg", "timestamp": T("01:00"), "payload": {"type": "task_complete", "duration_ms": 58000, "last_agent_message": "Added a limiter."}}]
    c = codex(cx)
    assert c["asked"] == "add a rate limit to login" and c["project"] == "app" and c["limits"] == {"5-hour": 64, "week": 30}, c
    assert [(m["label"], m["of"]) for m in meters({"summary": c, "state": "working"}) if m["kind"] == "use"] == \
        [("Codex 5-hour 64%", 0.64), ("Codex week 30%", 0.3)], "Dotpals' limits bars, from Codex's own log"
    assert [(x["kind"], x["label"], x["ok"]) for x in c["steps"]] == [("RUN", "pytest -q", False), ("EDIT", "login.ts", None)], c["steps"]
    assert c["tests"]["ok"] is False and c["diff"]["file"] == "login.ts" and c["diff"]["added"] == 1 and c["took"] == 58.0 and c["said"] == "Added a limiter."
    # 2026-10-21, the owner: "the chatgpt and the other ides" too. Kilo Code's task as its ui_messages.json has it (a list, rewritten whole)
    K = lambda ts, typ, kind, text="": {"ts": ts * 1000, "type": typ, typ: kind, "text": text}  # noqa: E731
    tool = lambda **t: json.dumps(t)  # noqa: E731
    task = [K(100, "say", "text", "Fix the logo size"), K(101, "say", "api_req_started", "{}"),
            K(102, "ask", "tool", tool(tool="readFile", path="lib/main.dart")),
            K(103, "ask", "tool", tool(tool="appliedDiff", path="pubspec.yaml", diff="<<<<<<< SEARCH\nsize: 48\n=======\nsize: 64\n>>>>>>> REPLACE")),
            K(104, "say", "diff_error", "no match"), K(105, "ask", "command", "flutter test"), K(106, "say", "command_output", "All passed"),
            K(110, "say", "completion_result", "The logo is 64 now."), K(120, "say", "user_feedback", "and the splash too"),
            K(121, "ask", "tool", tool(tool="newFileCreated", path="lib/splash.dart", content="class Splash {}\n// done"))]
    k1 = kilo([task[:8]])
    assert (k1["agent"], k1["asked"], k1["said"], k1["done_at"], k1["took"]) == ("Kilo Code", "Fix the logo size", "The logo is 64 now.", 110, 10.0), k1
    assert [(x["kind"], x["label"], x["ok"]) for x in k1["steps"]] == [("READ", "main.dart", True), ("EDIT", "pubspec.yaml", False),
                                                                     ("RUN", "flutter test", True)], k1["steps"]
    assert (k1["diff"]["minus"], k1["diff"]["plus"]) == (["size: 48"], ["size: 64"]), "a SEARCH / REPLACE block: its lines out and in"
    k2 = kilo([task], {**k1, "cwd": r"C:\x\app", "entry": "vscode"})
    assert k2["asked"] == "and the splash too" and k2["story"][0]["asked"] == "Fix the logo size" and not k2["done_at"] \
        and k2["diff"]["plus"] == ["class Splash {}", "// done"] and (k2["cwd"], k2["entry"]) == (r"C:\x\app", "vscode"), \
        "its next request, rebuilt from the whole list, where it runs carried on"
    assert kilo([], k2) is k2 and kilo([{"not": "a list"}]) == _new("Kilo Code"), "caught mid-write: the last summary stands"
    with _tf.TemporaryDirectory() as _d:  # where a task runs and in which editor: its first request, its editor's folder
        tdir = Path(_d) / "Code" / "User" / "globalStorage" / "kilocode.kilo-code" / "tasks" / "t1"
        tdir.mkdir(parents=True)
        (tdir / "ui_messages.json").write_text(json.dumps(task[:8]), encoding="utf-8")
        (tdir / "api_conversation_history.json").write_text(json.dumps([{"role": "user", "content": [{"type": "text", "text":
            "<environment_details># Current Workspace Directory (c:/Users/x/garba/frontend) Files</environment_details>"}]}]), encoding="utf-8")
        placed = _place("Kilo Code", str(tdir / "ui_messages.json"), kilo(read_new(str(tdir / "ui_messages.json"))[0]))
        assert (placed["cwd"], placed["project"], placed["entry"]) == (os.path.normpath("c:/Users/x/garba/frontend"), "frontend", "vscode"), placed
        assert chat_turns(str(tdir / "ui_messages.json"), "Kilo Code") == [{"who": "you", "text": "Fix the logo size"},
                                                                         {"who": "Kilo Code", "text": "The logo is 64 now."}]
        quiet = Path(_d) / "Code" / "User" / "globalStorage" / "kilocode.kilo-code" / "tasks" / "t2"  # its steps run without asking: history only
        quiet.mkdir(parents=True)
        (quiet / "ui_messages.json").write_text(json.dumps([K(300, "say", "text", "Zoom the map"), K(320, "say", "completion_result", "Done.")]),
                                                encoding="utf-8")
        (quiet / "api_conversation_history.json").write_text(json.dumps([
            {"role": "user", "ts": 300_000, "content": [{"type": "text", "text": "# Current Workspace Directory (c:/x/maps) Files"}]},
            {"role": "assistant", "ts": 305_000, "content": [{"type": "tool_use", "id": "u1", "name": "apply_diff", "input": {"path": "lib/map.dart",
                                                         "diff": "<<<<<<< SEARCH\nzoom: false\n=======\nzoom: true\n>>>>>>> REPLACE"}}]},
            {"role": "user", "ts": 306_000, "content": [{"type": "tool_result", "tool_use_id": "u1", "content": "ok"}]},
            {"role": "assistant", "ts": 310_000, "content": [{"type": "tool_use", "id": "u2", "name": "execute_command", "input": {"command": "flutter build"}}]},
            {"role": "user", "ts": 311_000, "content": [{"type": "tool_result", "tool_use_id": "u2", "is_error": True, "content": "failed"}]}]),
            encoding="utf-8")
        q = summary(str(quiet / "ui_messages.json"), {}, "Kilo Code")
        assert [(x["kind"], x["label"], x["ok"]) for x in q["steps"]] == [("EDIT", "map.dart", True), ("RUN", "flutter build", False)] \
            and (q["diff"]["minus"], q["diff"]["plus"]) == (["zoom: false"], ["zoom: true"]), \
            "steps it ran without asking aren't in its message list: from its history (2026-10-21, the owner's newest task had none listed)"
    # Kiro's own agent: one request's execution file (rewritten whole); its last edit has the whole file before and after
    before, after = "a\nb\nc\nd\ne\nf\ng\nh\n", "a\nb\nc\nD\ne\nf\ng\nh\n"
    run = {"executionId": "e1", "chatSessionId": "c1", "status": "succeed", "startTime": 200_000, "endTime": 260_000,
           "input": {"data": {"userPrompt": "Rename d", "previousMessages": []}},
           "actions": [{"actionType": "readFiles", "actionId": "1", "actionState": "Accepted", "emittedAt": 201_000, "input": {"files": [{"path": "src/x.py"}]}},
                       {"actionType": "replace", "actionId": "2", "actionState": "Accepted", "emittedAt": 230_000,
                        "input": {"file": "src/x.py", "original": "d", "modified": "D", "originalContent": before, "modifiedContent": after}},
                       {"actionType": "runCommand", "actionId": "3", "actionState": "Error", "emittedAt": 240_000, "input": {"command": "pytest"}},
                       {"actionType": "say", "actionId": "4", "actionState": "Success", "emittedAt": 250_000, "output": {"message": "Renamed it."}}]}
    r1 = kiro([run])
    assert (r1["agent"], r1["entry"], r1["asked"], r1["said"], r1["took"]) == ("Kiro", "kiro", "Rename d", "Renamed it.", 60.0), r1
    assert [(x["kind"], x["label"], x["ok"]) for x in r1["steps"]] == [("READ", "x.py", True), ("EDIT", "x.py", True), ("RUN", "pytest", False)]
    assert diff_words({"summary": r1, "state": "done"})["rows"][:5] == [["@", 1, 1, ""], [" ", 1, 1, "a"], [" ", 2, 2, "b"], [" ", 3, 3, "c"],
                                                                         ["-", 4, None, "d"]], "its last edit with real line numbers"
    assert kiro([{**run, "status": "aborted"}])["cut_at"] == 260 and not kiro([{**run, "status": "running", "endTime": None}])["done_at"]
    assert kiro([{**run, "input": {"data": {"userPrompt": "Rename d <EnvironmentContext>OS: Windows</EnvironmentContext>"}}}])["asked"] == "Rename d", \
        "the context Kiro adds to a prompt isn't the owner's words"
    # plan use (2026-10-26): the newest Codex log's own limits, as this PC's Go plan writes them (a 30-day window is a month, not a week)
    assert (window_name(300), window_name(10080), window_name(43200)) == ("5-hour", "week", "month")
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "2026", "10", "21"))
        line = {"timestamp": "2026-10-21T10:00:00Z", "type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
            "limit_id": "codex", "primary": {"used_percent": 3.0, "window_minutes": 43200, "resets_at": 1795170812}, "secondary": None,
            "plan_type": "go"}}}
        with open(os.path.join(d, "2026", "10", "21", "rollout-a.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"timestamp": "2026-10-21T09:59:00Z", "type": "event_msg", "payload": {"type": "user_message"}}) + "\n")
            fh.write(json.dumps(line) + "\n" + json.dumps({"type": "event_msg", "payload": {"type": "agent_message"}}) + "\n")
        got = plan_use(os.path.join(d, "**", "rollout-*.jsonl"))
        assert got == [{"agent": "Codex", "plan": "Go", "windows": [{"name": "month", "used": 3, "resets_at": 1795170812}],
                        "at": _ts("2026-10-21T10:00:00Z")}], got
        assert plan_use(os.path.join(d, "none", "*.jsonl")) == [], "no log: nothing, never a guess"
    # Antigravity (2026-12-05): its table's rows as sessions, working while its run isn't idle, Monday's own CLI runs and old ones left out
    with tempfile.TemporaryDirectory() as d:
        db, t0 = Path(d) / "conversation_summaries.db", 1_796_000_000.0
        iso = lambda t: datetime.fromtimestamp(t).astimezone().isoformat(sep=" ")  # noqa: E731
        c = sqlite3.connect(db)
        c.execute("CREATE TABLE conversation_summaries (conversation_id text, title text, preview text, last_modified_time datetime, status text,"
                  " not_fully_idle numeric, killed numeric, workspace_uris text, last_user_input_time datetime)")
        c.executemany("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?)", [
            ("a", "Fix the login", "", iso(t0 - 5), "CASCADE_RUN_STATUS_RUNNING", 0, 0, '["file:///E:/shop"]', iso(t0 - 60)),
            ("b", "", "Add a dark mode", iso(t0 - 9), AGY_IDLE, 0, 0, '["file:///E:/site"]', iso(t0 - 99)),
            ("c", "", "You check a web page", iso(t0 - 9), AGY_IDLE, 0, 0, json.dumps([MONDAY_DATA.joinpath("cli-chat").as_uri()]), iso(t0 - 20)),
            ("d", "Old", "", iso(t0 - RECENT_S - 60), AGY_IDLE, 0, 0, "[]", iso(t0 - RECENT_S - 99))])
        c.commit()
        c.close()
        got = {x["key"]: (x["state"], x["summary"]["asked"], x["summary"]["project"]) for x in antigravity(t0, (db, Path(d) / "none.db"))}
        assert got == {"antigravity:a": ("working", "Fix the login", "shop"), "antigravity:b": ("done", "Add a dark mode", "site")}, got
        assert chat_view("antigravity:a", "Antigravity")["turns"] == [] and story("antigravity:a", "Antigravity")[0] == []
    # Cursor and opencode (2026-12-05): generating / a message after the last idle is working; completed / idle again is done
    with tempfile.TemporaryDirectory() as d:
        db, t0 = Path(d) / "state.vscdb", 1_796_000_000.0
        c = sqlite3.connect(db)
        c.execute("CREATE TABLE composerHeaders (composerId TEXT PRIMARY KEY, lastUpdatedAt INTEGER, isArchived INTEGER, isSubagent INTEGER, value TEXT)")
        c.execute("CREATE TABLE cursorDiskKV (key TEXT PRIMARY KEY, value TEXT)")
        head = lambda i, name, t: (i, t * 1000, 0, None, json.dumps({"name": name, "lastUpdatedAt": t * 1000, "workspaceIdentifier": {  # noqa: E731
            "uri": {"fsPath": "c:\\Users\\me\\shop"}}}))
        c.executemany("INSERT INTO composerHeaders VALUES (?,?,?,?,?)", [head("g", "Fix the cart", t0 - 3), head("c", "Add tests", t0 - 30),
                                                                         head("x", "Stopped", t0 - 40), head("o", "Old", t0 - RECENT_S - 9)])
        c.executemany("INSERT INTO cursorDiskKV VALUES (?,?)", [(f"composerData:{i}", json.dumps({"status": st})) for i, st in
                                                                (("g", "generating"), ("c", "completed"), ("x", "aborted"), ("o", "completed"))])
        c.commit()
        c.close()
        got = {x["key"]: (x["state"], x["summary"]["name"], x["summary"]["project"]) for x in cursor(t0, db)}
        assert got == {"cursor:g": ("working", "Fix the cart", "shop"), "cursor:c": ("done", "Add tests", "shop"),
                       "cursor:x": ("idle", "Stopped", "shop")}, got
        db = Path(d) / "opencode.db"
        c = sqlite3.connect(db)
        c.execute("CREATE TABLE session_v2 (id text, parent_id text, directory text, title text, time_updated integer, time_idle integer,"
                  " time_archived integer)")
        c.execute("CREATE TABLE session_message (id text, session_id text, time_created integer)")
        ms = lambda t: int(t * 1000)  # noqa: E731
        c.executemany("INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?)", [("w", None, "E:/api", "Speed up search", ms(t0 - 2), ms(t0 - 600), None),
                                                                      ("f", None, "E:/api", "Write docs", ms(t0 - 20), ms(t0 - 20), None),
                                                                      ("k", "w", "E:/api", "A helper", ms(t0 - 2), None, None)])
        c.executemany("INSERT INTO session_message VALUES (?,?,?)", [("1", "w", ms(t0 - 5)), ("2", "f", ms(t0 - 60))])
        c.commit()
        c.close()
        got = {x["key"]: (x["state"], x["summary"]["asked"]) for x in opencode(t0, db)}
        assert got == {"opencode:w": ("working", "Speed up search"), "opencode:f": ("done", "Write docs")}, got
        assert cursor(t0, Path(d) / "none.vscdb") == [] and opencode(t0, Path(d) / "none.db") == [], "no app, no sessions"
    # 2026-12-05 (Phase 1): tokens per request, Claude's window, Copy /compact, git as it stands, the crossing note, Share with your agents
    import tempfile as _tf
    rec = lambda mid, i, o, cr, cw, t: {"type": "assistant", "timestamp": T(t), "message": {"id": mid, "usage": {  # noqa: E731
        "input_tokens": i, "output_tokens": o, "cache_read_input_tokens": cr, "cache_creation_input_tokens": cw}, "content": []}}
    tk = claude([{"type": "user", "timestamp": T("00:01"), "message": {"content": "Fix it"}},
                 rec("m1", 10, 5, 1000, 200, "00:02"), rec("m1", 10, 40, 1000, 200, "00:03"),  # one reply, two content blocks: its last usage
                 rec("m2", 30, 60, 50_000, 0, "00:04")])
    assert tokens(tk) == {"input": 40, "output": 100, "cache_read": 51_000, "cache_write": 200, "replies": 2}, tokens(tk)
    assert token_line(tokens(tk)) == "240 tokens in · 100 out · 51k cached" and token_line(None) == ""
    assert (short(999), short(3100), short(52_000), short(1_200_000)) == ("999", "3.1k", "52k", "1.2M")
    cx = codex([{"timestamp": T("00:01"), "type": "response_item", "payload": {"type": "token_count", "info": {"total_token_usage": {
        "input_tokens": 1000, "cached_input_tokens": 600, "output_tokens": 50}}}},
                {"timestamp": T("00:02"), "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Go on"}]}},
                {"timestamp": T("00:03"), "type": "response_item", "payload": {"type": "token_count", "info": {"total_token_usage": {
                    "input_tokens": 5000, "cached_input_tokens": 3600, "output_tokens": 250}}}}])
    assert tokens(cx) == {"input": 1000, "output": 200, "cache_read": 3000, "cache_write": 0, "replies": 1}, ("Codex: the total less the request's start", tokens(cx))
    with _tf.TemporaryDirectory() as d:
        f = Path(d) / "claude-limits.json"
        f.write_text(json.dumps({"five_hour": {"used_percentage": 3}, "sizes": {"abc": 200000}}), encoding="utf-8")
        assert claude_window("abc", f) == 200000 and claude_window("nope", f) is None and claude_window("abc", Path(d) / "gone.json") is None
    assert compact_offer({"context": {"used": 130_000, "window": 200_000}}) and not compact_offer({"context": {"used": 100_000, "window": 200_000}})
    assert compact_offer({"context": {"used": 125_000, "window": None}}) and not compact_offer({"context": None}), "unknown window: 120k tokens"
    cn = {**_new("Claude Code"), "story": [{"asked": "Build the VAT report, no new dependencies"}], "asked": "Now fix the rounding",
          "plan": [["Find it", "completed"], ["Fix the rounding in billing.ts", "in_progress"], ["Run the tests", "pending"]],
          "edit_paths": {"x": r"C:\shop\src\billing.ts"}, "files": {"billing.ts": [1, 1]}, "test_runs": [True], "code_after": [],
          "tests": {"ok": True, "changed_since": [], "evidence": "48 passed"}, "test_cmd": "npm test"}
    note = compact_note(cn)
    assert note.startswith('/compact Keep the original request and constraints: "Build the VAT report, no new dependencies". Keep the current goal '
                           'and constraints: "Now fix the rounding". Still to do: Fix the rounding in billing.ts; Run the tests. Recent changed paths: '
                           r'C:\shop\src\billing.ts. Test evidence: tests passed (48 passed) (npm test).'), note
    assert compact_note(_new("Codex")) == "/compact Keep the current goal and the files changed so far."
    ran = []

    def fake_git(cmd, **k):
        ran.append(next(x for x in cmd if x in ("status", "rev-parse")))
        out = "## feat/vat...origin/feat/vat [ahead 1]\n M src/billing.ts\n?? notes.md\nR  a.ts -> b.ts\n" if ran[-1] == "status" else "abc1234\n"
        return type("R", (), {"returncode": 0, "stdout": out})()
    with _tf.TemporaryDirectory() as d:
        g = git_now(d, fake_git)
        assert g == {"branch": "feat/vat", "head": "abc1234", "changed": ["src/billing.ts", "notes.md", "b.ts"], "more": 0} and ran == ["status", "rev-parse"], g
        assert uncommitted(g) == "src/billing.ts, notes.md, b.ts" and git_now(Path(d) / "gone", fake_git) is None
    moved = {**cn, "git": {**g, "head": "def5678"}, "git_was": {"branch": "feat/vat", "head": "abc1234", "changed": ["notes.md"], "more": 0}}
    assert git_moved(moved) == ["Git went from abc1234 to def5678 while it worked",
                                "Also changed while it worked, not by its own edits (a command it ran, another agent or you): b.ts"], git_moved(moved)
    assert git_moved({**moved, "git_was": None}) == [] and git_moved({**moved, "git_was": {**moved["git_was"], "more": 4}}) == [], "its start not seen, or cut: nothing said"
    r = readiness({**cn, "done_at": 5.0, "steps": [], "flagged": [], "said": "", "git": g})
    assert not r["ready"] and "Not committed yet: src/billing.ts, notes.md, b.ts. A merge wouldn't include it" in r["problems"], r
    a, b = {**_new("Claude Code"), "edits": {"p": now - 600}, "edit_paths": {"p": r"C:\shop\src\billing.ts"}, "last": now}, \
        {**_new("Codex"), "edits": {"p": now - 60}, "last": now - 60, "project": "shop", "tests": {"ok": False, "evidence": "1 failed"}, "asked": "Speed it up"}
    items = [{"key": "me.jsonl", "summary": a, "state": "working"}, {"key": "C:/x/rollout-abcdefghijkl.jsonl", "summary": b, "state": "done"}]
    assert crossings(items, "me.jsonl", now) == ["billing.ts was changed by Claude Code and Codex, 9 min apart: check they didn't undo each other"], \
        crossings(items, "me.jsonl", now)
    assert crossings(items, "me.jsonl", now, within=60) == [], "further apart than the window"
    cr = cross_recap(items, "me.jsonl", r"C:\work\shop", now)
    assert cr["text"].splitlines()[0] == "Monday: other coding agents worked in this project (shop) recently:" and \
        '- Codex (session ghijkl, last active 1 min ago): changed p; its last test run failed (1 failed); it was asked: "Speed it up".' in cr["text"], cr
    assert cross_recap(items, "me.jsonl", r"C:\work\other", now) is None and cross_recap(items, "me.jsonl", "", now) is None
    # 2026-12-05 (Phase 2): the MCP server's answers on made-up logs (session(), fix, green and red from the fix loop's checks above)
    end = lambda s, words, t: claude([{"type": "assistant", "timestamp": T(t), "message": {"stop_reason": "end_turn", "content": [  # noqa: E731
        {"type": "text", "text": words}]}}], s)
    good = end(session(("run", "npm test", (False, red)), fix, ("run", "npm test", (True, green))), "Fixed the rounding. Tests pass.", "09:00")
    assert fix_tries(good) == [2], ("failed, then the same run worked on its second try", fix_tries(good))
    e = _entry(good)
    assert (e["code"], e["held"], e["untested"], e["faked"], e["claims"], e["fix_tries"], e["why"]) == (True, True, False, False, [], [2],
                                                                                                      "Finished: the agent said it was done"), e
    weak = end(session(("run", "npm test", (False, red)), ("edit", "test\\vat.test.js", ("expect(vat(10)).toBe(2);\nexpect(vat(3)).toBe(1);", "expect(vat(10)).toBe(2);")),
                       ("run", "npm test", (True, green))), "All tests pass now.", "09:00")
    assert _entry(weak)["faked"] and not _entry(weak)["held"], _entry(weak)
    stale = session(("run", "npm test", (True, green)), fix)
    it = lambda s, key, st="done", mt=None: {"key": key, "state": st, "summary": s, "mtime": mt or now, "entries": [_entry(s)]}  # noqa: E731
    items = [it(good, r"C:\u\.claude\projects\shop\1f2e3d4c-aaaa.jsonl"), it(weak, r"C:\u\.claude\projects\shop\9a8b7c6d-bbbb.jsonl", mt=now - 60),
             it(stale, r"C:\u\.claude\projects\shop\55554444-cccc.jsonl", "working", now - 120)]
    assert [session_id(x) for x in mcp_pick(items, session="9a8b")] == ["9a8b7c6d-bbbb"] and len(mcp_pick(items, project="SHOP")) == 3
    assert len(mcp_pick(items, cwd=r"C:\Users\dev\shop")) == 3 and len(mcp_pick(items, cwd=r"C:\Users\dev\shop\src")) == 3, "inside the project: near"
    assert mcp_pick(items, cwd=r"C:\Users\dev\other") == [] and mcp_pick(items, cwd=str(HOME)) == [], "apart, or the home folder: none"
    assert "Projects it knows: C:\\Users\\dev\\shop" in mcp_none(items, cwd=r"C:\x")
    assert _near(r"C:\work", r"C:\work\pkg") == 1 and _near(r"C:\work\pkg", r"C:\work") == 2 and _near("C:\\", r"C:\work") == 0
    hist = lambda since: [x for x in items if (x["entries"][0].get("started") or 0) >= since]  # noqa: E731
    an = mcp_text("agents_now", {}, items, hist, now)
    assert an.startswith("Claude Code in shop: finished") and "(session 1f2e3d4c-aaaa)" in an and "Result: Changed 1 file · Tests failed once, then passed" in an \
        and "Now: " in an and "⚠ Tests passed only after they were changed" in an, an
    ts = mcp_text("test_status", {"session": "5555"}, items, hist, now)
    assert "Tests passed · 3 passed · billing.ts changed since: not tested" in ts, ts
    g = {"branch": "feat/vat", "head": "abc1234", "changed": ["src/billing.ts"], "more": 0}
    rm = mcp_text("ready_to_merge", {"session": "1f2e"}, items, hist, now, git=lambda c: g)
    assert "On branch feat/vat at abc1234" in rm and "⚠ Not ready to merge" in rm and "✗ Not committed yet: src/billing.ts" in rm and rm.endswith(ONLY_THEIRS), rm
    good["git"] = {**g, "changed": []}
    assert "✅ Ready to merge" in mcp_text("ready_to_merge", {"branch": "feat/vat"}, items, hist, now), "found by the branch its request ended on"
    assert since_of("100000000", now) == 0.0, "minutes reaching past 1970: from the start"
    rc = mcp_text("recap", {"project": "shop", "since": "100000"}, items, hist, now)
    assert rc.startswith("shop: 3 requests since") and "Files: billing.ts" in rc and "vat.test.js" in rc, rc
    rs = mcp_text("risky_steps", {"session": "1f2e"}, items, hist, now)
    assert rs.startswith("Nothing risky from Claude Code in shop"), rs
    assert report_card(items + [{"key": "g.jsonl", "state": "idle", "summary": _new("Gemini CLI"), "mtime": now, "entries": []}]) == report_card(items), \
        "an agent with no request in the period: no column"
    assert token_line({"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "replies": 1}) == "", "nothing counted, nothing said"
    card = report_card(items)
    assert [(a["name"], a["requests"], a["changed"], a["held"], a["faked"], a["fix_tries"]) for a in card] == [("Claude Code", 3, 2, 1, 1, 2.0)], card
    md = report_markdown("Agent report card", card)
    assert "| Changed code, tested and passed | ⚠ 1 of 2 (50%) |" in md and "| Tests changed to pass | ⚠ 1 |" in md and "_3 requests ·" in md, md
    assert report_markdown("x", []) == "## x\n\nNo agent work in this period."
    bm = brief_markdown("Since yesterday", items)
    assert "### shop" in bm and "- Did: 3 requests · 2 files changed" in bm and "- Failing now: Claude Code: Tests passed · 3 passed · billing.ts changed since" in bm \
        and "- Worth a check: Claude Code: Fix the rounding: tests changed to pass" in bm, bm
    try:
        mcp_text("brief", {"period": "month"}, items, hist, now)
        raise AssertionError("a period it doesn't know")
    except ValueError:
        pass
    assert abs(since_of("90", now) - (now - 5400)) < 1 and since_of("2026-10-04T09:00") > 0
    ok = mcp_check(items, now, session="1f2e")
    assert ok.startswith("Looks done (Claude Code in shop, session 1f2e3d4c-aaaa): tests passed after the last change, nothing risky."), ok
    no = mcp_check(items, now, session="5555")
    assert no.startswith("Not done yet (Claude Code in shop, session 55554444-cccc):") and "✗ Changed billing.ts after the last test run" in no \
        and no.endswith("Run the tests, then call check_my_work again."), no
    assert mcp_check(items, now, cwd=r"C:\elsewhere") is None, "no session of its own here: Monday runs the project's tests instead"
    # 2026-12-08 (Phase 3): the agents history window, on the same made-up sessions
    e0 = items[0]["entries"][0]
    md0 = request_markdown(e0, "Claude Code", "shop")
    assert md0.startswith("### Fix the rounding\n\n_Claude Code · shop_") and "- ❌ " in md0 and "- ✅ " in md0 \
        and md0.index("- ❌ ") < md0.index("- ✅ ") and "billing.ts (+1 −1)" in md0, ("each run, in order, with its evidence", md0)
    assert "- ⚠ Tests passed only after they were changed" in request_markdown(items[1]["entries"][0]), "faked: said"
    assert "- ⚪ Not run after the last change" in request_markdown(items[2]["entries"][0]), "changed after its last run: said"
    assert _hit(e0, "ROUNDING billing") and not _hit(e0, "rounding nowhere"), "every word, in what was asked or a file's name"
    row = session_row(items[0])
    assert (row["agent"], row["project"], row["requests"], row["files"]) == ("Claude Code", "shop", 1, 1) and row["entries"][0]["lines"][0] \
        == entry_sentence(e0) and session_row(items[0], "zzz")["requests"] == 0, row
    ov = overview(items, now - 3600, now)
    assert (ov["tiles"]["requests"], ov["tiles"]["changed"], ov["tiles"]["held"], ov["tiles"]["untested"]) == (3, 2, 1, 0),         ("the changed tiles count finished requests: the one still going isn't one", ov["tiles"])
    assert sum(sum(d["agents"].values()) for d in ov["days"]) == 3 and ov["projects"] == [("shop", 3)], ov
    assert sorted(x[2] for x in ov["lanes"]["Claude Code"]) == ["done", "held", "untested"], ov["lanes"]
    mp = map_view(items, now - 3600)
    assert [(c["path"].endswith("billing.ts"), len(c["sessions"])) for c in mp["crossed"]] == [(True, 2)], ("two sessions changed billing.ts", mp)
    assert mp["trees"] == {"Claude Code": {"shop": ["src/billing.ts", "test/vat.test.js"]}}, mp["trees"]
    assert map_view(items, now + 60)["crossed"] == [], "before the period: nothing"
    fv = files_view(items[0]["entries"], good)
    assert [(f["name"], f["added"], f["removed"], f["requests"], f["path"]) for f in fv] == \
        [("billing.ts", 1, 1, [0], "C:\\Users\\dev\\shop\\src\\billing.ts")], fv
    turns = [{"who": "you", "text": "hello"}, {"who": "Claude Code", "text": "hi"}, {"who": "you", "text": "Fix the  rounding"},
             {"who": "steps", "text": "Ran npm test"}]
    assert chapters([{"asked": "Fix the rounding"}, {"asked": "not in the log"}], turns) == [2, None], "matched by its words; one not there: None"
    assert session_markdown("Claude Code", "shop", []) == "## Claude Code · shop\n\nNo requests in its log."
    OFF.add("Claude Code")
    try:
        assert all(a != "Claude Code" for a, _p in log_files()), "an agent turned off: none of its logs"
    finally:
        OFF.discard("Claude Code")
    assert "Claude Code" in AGENTS and "opencode" in AGENTS and "Copilot CLI" in AGENTS
    import tempfile as _tf  # the look every 3 s (scan's quick, 2026-12-24): the folders searched every LOOK_S, what is known to be live seen at once
    with _tf.TemporaryDirectory() as _d:
        _line = lambda words, at: json.dumps({"type": "user", "timestamp": at, "cwd": "C:/Users/dev/shop", "message": {"role": "user", "content": words}}) + "\n"  # noqa: E731
        _a, _b, _old, _t, _searched = Path(_d) / "a.jsonl", Path(_d) / "b.jsonl", Path(_d) / "old.jsonl", time.time(), []
        _a.write_text(_line("Fix the rounding", "2026-12-24T10:00:00.000Z"), encoding="utf-8")
        _old.write_text(_line("Long ago", "2026-12-20T10:00:00.000Z"), encoding="utf-8")
        os.utime(_old, (_t - 2 * RECENT_S,) * 2)
        _real, log_files = log_files, lambda: _searched.append(1) or [(_x, str(_p)) for _x, _p in (("Claude Code", _a), ("Claude Code", _b), ("Claude Code", _old)) if _p.exists() and _x not in OFF]
        _apps = antigravity, cursor, opencode
        antigravity = cursor = opencode = lambda now=None: []
        try:
            _c, _q = {}, {}
            _seen = lambda at: sorted(Path(x["key"]).name for x in scan(_c, now=at, quick=_q))  # noqa: E731
            assert _seen(_t) == ["a.jsonl"] and _q["files"] == [("Claude Code", str(_a))], _q
            _b.write_text(_line("Another one", "2026-12-24T10:00:01.000Z"), encoding="utf-8")
            with open(_a, "a", encoding="utf-8") as _f:
                _f.write(_line("Now the tests", "2026-12-24T10:00:02.000Z"))
            assert _seen(_t + 3) == ["a.jsonl"] and len(_searched) == 1 and _c[str(_a)][3]["asked"] == "Now the tests", "what is live is read at once, without a search"
            OFF.add("Claude Code")
            assert _seen(_t + 6) == [], "turned off: gone at the next look"
            OFF.discard("Claude Code")
            assert _seen(_t + LOOK_S) == ["a.jsonl", "b.jsonl"] and len(_searched) == 2, "a new session is found by the next search"
            assert len(scan(_c, now=_t + 1)) == 2 and len(_searched) == 3 and _seen(_t - 60) and len(_searched) == 4, "without quick every look searches; a clock set back too"
        finally:
            log_files, (antigravity, cursor, opencode) = _real, _apps
            OFF.discard("Claude Code")
    # 2026-12-08 (Phase 4): GitHub Copilot CLI's session events, made up in its shape
    ev = lambda t, at, **d: {"type": t, "timestamp": T(at), "data": d}  # noqa: E731
    cp = copilot([ev("session.start", "00:00", context={"cwd": r"C:\Users\dev\shop"}), ev("user.message", "00:01", content="Fix the rounding"),
                  ev("assistant.turn_start", "00:02"),
                  ev("tool.execution_start", "00:03", toolName="report_intent", arguments={"intent": "Fixing"}, toolCallId="i1"),
                  ev("tool.execution_start", "00:04", toolName="view", arguments={"path": r"C:\Users\dev\shop\src\billing.ts"}, toolCallId="v1"),
                  ev("tool.execution_complete", "00:05", toolCallId="v1", success=True, result={"content": "floor(x)"}),
                  ev("tool.execution_start", "00:06", toolName="edit", toolCallId="e1",
                     arguments={"path": r"C:\Users\dev\shop\src\billing.ts", "old_str": "floor(x)", "new_str": "round(x)"}),
                  ev("tool.execution_complete", "00:07", toolCallId="e1", success=True, result={"content": "ok"}),
                  ev("assistant.turn_end", "00:08"), ev("assistant.turn_start", "00:09"),
                  ev("tool.execution_start", "00:10", toolName="powershell", arguments={"command": "npm test", "description": "Run the tests"}, toolCallId="p1"),
                  ev("tool.execution_complete", "00:11", toolCallId="p1", success=True, result={"content": red + "\n<shellId: 1 completed with exit code 1>"}),
                  ev("tool.execution_start", "00:12", toolName="powershell", arguments={"command": "npm test", "description": "Run the tests"}, toolCallId="p2"),
                  ev("tool.execution_complete", "00:13", toolCallId="p2", success=True, result={"content": green + "\n<shellId: 2 completed with exit code 0>"}),
                  ev("assistant.message", "00:14", content="Fixed the rounding. Tests pass."), ev("assistant.turn_end", "00:15")])
    ce = _entry(cp)
    assert (cp["project"], cp["asked"], cp["test_runs"], ce["files"], ce["held"], ce["fix_tries"]) == ("shop", "Fix the rounding", [False, True],
                                                                                                    {"billing.ts": [1, 1]}, True, [2]), (cp, ce)
    assert [x["kind"] for x in cp["steps"]] == ["READ", "EDIT", "RUN", "RUN"] and cp["done_at"] == _ts(T("00:15")), "its intent isn't a step; done at its last turn's end"
    assert copilot([ev("user.message", "00:01", content="x"), ev("assistant.turn_end", "00:02"), ev("assistant.turn_start", "00:03")])["done_at"] is None, \
        "a turn ended between its tool calls: still working"
    assert copilot_step("apply_patch", "*** Begin Patch\n*** Update File: a.py\n@@\n-x\n+y\n*** End Patch") == ("edit", "a.py") and \
        copilot_step("powershell", {"command": "npm test", "description": "Run the tests"}) == ("run", "Run the tests") and copilot_step("read_powershell", {}) is None
    # 2026-12-08 (Phase 4): any agent's own report, shown but untrusted (never on the report card, never a verdict)
    INGESTED.clear()
    t0 = _ts(T("00:00"))
    k = ingest({"agent": "My<Bot>", "session": "s/1", "kind": "prompt", "text": "Fix the rounding", "cwd": r"C:\Users\dev\shop"}, t0)
    ingest({"agent": "My<Bot>", "session": "s/1", "kind": "edit", "path": r"C:\Users\dev\shop\src\billing.ts"}, t0 + 1)
    ingest({"agent": "My<Bot>", "session": "s/1", "kind": "run", "text": "npm test", "id": "r1"}, t0 + 2)
    ingest({"agent": "My<Bot>", "session": "s/1", "kind": "result", "text": green, "id": "r1"}, t0 + 3)
    ingest({"agent": "My<Bot>", "session": "s/1", "kind": "done"}, t0 + 4)
    rs = INGESTED[k]["summary"]
    # (2026-12-20) ...so on its own word it is never ready to merge, never held, and says whose word it is; the same log read by Monday is
    _own = {**rs, "done_at": rs["done_at"] or t0 + 4}
    _read = {**_own, "untrusted": False, "git": {"branch": "fix-vat", "changed": 0}}
    assert readiness(_own) is None and _entry(_own)["held"] is False and "(its own report)" in words({"summary": _own, "state": "done"})[0], words({"summary": _own, "state": "done"})
    assert not any("Ready to merge" in x for x in words({"summary": _own, "state": "done"})[1] + check_words(_own))
    if readiness(_read):
        assert check_words(_read)[0].endswith(" · branch fix-vat") and "(fix-vat)" in readiness_line(readiness(_read)), check_words(_read)[0]
    # a request's commands: searched, and copied with how each went; each test run with what its output said
    _c = _fresh(_new("Claude Code"), "Ship it", t0)
    _c["last"] = t0
    for _i, (_cmd, _test, _good, _out) in enumerate((("pytest -q", True, False, "1 failed, 3 passed in 0.10s"), ("pytest -q", True, True, "4 passed in 0.10s"), ("ls -la", False, True, "x"),
                                                     ("npm run build", False, True, "done"), ("git commit -m fix", False, False, "nothing to commit"))):
        _step(_c, "RUN", _cmd, f"c{_i}", _test, cmd=_cmd)
        _result(_c, f"c{_i}", _good, t0 + _i, _out)
    _e = _entry(_c)
    _md = request_markdown(_e)
    assert _hit(_e, "npm build") and _hit(_e, "commit") and not _hit(_e, "yarn") and len(_e["ran"]) == 5, _e["ran"]
    assert "passed (4 passed)" in _md and "❌ pytest -q: failed" in _md and "✅ `npm run build`: ran" in _md and "❌ `git commit -m fix`: failed" in _md and "ls -la" not in _md, _md
    assert "only its name" in request_markdown({"asked": "A chat", "thin": True}) and entry_view({"asked": "A chat", "thin": True, "said": None})["lines"] == [THIN]
    assert k == "ingest:MyBot:s1" and rs["untrusted"] and rs["project"] == "shop" and rs["test_runs"] == [True] and rs["done_at"] == t0 + 4, rs
    try:
        ingest({"agent": "x", "kind": "delete everything"})
        raise AssertionError("a kind it doesn't know")
    except ValueError:
        pass
    seen = ingested(t0, t0 + 5)
    assert any(x["key"] == k for x in seen) and report_card([{**x, "entries": [_entry(x["summary"])]} for x in seen if x["key"] == k]) == [], \
        "shown with the sessions, never on the report card"
    OFF.add("Any agent")
    try:
        assert ingested(t0, t0 + 5) == [], "Any agent turned off: none of it shown"
    finally:
        OFF.discard("Any agent")
    for i in range(INGEST_MAX + 3):
        ingest({"agent": "b", "session": str(i), "kind": "said", "text": "hi"}, t0 + 10 + i)
    assert len(INGESTED) == INGEST_MAX and k not in INGESTED, "the newest INGEST_MAX kept, in memory only"
    INGESTED.clear()
    print("watch self-check: OK")
