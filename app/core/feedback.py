"""Feedback: the evidence of how Monday's work went, kept for learning (the owner's brief, 2026-11-12, Part 8). Collection and analysis
only. Nothing here trains a model, changes a permission or a rule, or applies anything: it is FEEDBACK-DRIVEN ADAPTATION, not
reinforcement learning. Separate from memory (core/memory.py: what happened, the owner's preferences), from skills (core/learn.py
recipes: procedures proven on screen) and from what is learned (core/learn.py: promoted on evidence, forgotten on the first failure).
One database: the `feedback` table (db migration 27).

- kinds: outcome (a task ended: its status, whether it was checked, the agent, the model, the error's class), correction (the owner said
  the last result was wrong: their words, scoped to that task's project), false_completion (an agent said done and the check, or the
  owner, said no), clarification (Monday asked instead of doing), verdict (the owner's explicit good or bad).
- scope: "project:<id>" or "global". Corrections are read back only within their scope: a fix for one project never reaches another.
- privacy: words at most WORDS_MAX characters, anything after "password", "pin", "token", "key", "secret" masked; no transcripts.

python -m core.feedback: self-check on a scratch database.
"""
import re
import time

WORDS_MAX = 300             # the owner's words kept with a correction
KEEP_DAYS = 120             # rows older than this are dropped by prune()
CORRECTIONS_SHOWN = 5       # an agent's prompt gets this project's newest corrections
KINDS = ("outcome", "correction", "false_completion", "clarification", "verdict")
_SECRETISH = re.compile(r"(?i)\b(password|passcode|pin|token|api[ _-]?key|secret)(\s*(?:is|:|=)?\s*)\S+")
# The owner telling Monday its last result was wrong (2026-11-05, from their phone: "No you haven't…", "No you didn't…", "And why didn't you…")
CORRECTION = re.compile(r"^(?:(?:no|nope|nah|wrong)\b|that'?s\s+(?:not|wrong)|(?:you|it)\s+(?:didn'?t|haven'?t|did\s+not|have\s+not|never)\b|"
                        r"(?:and\s+)?why\s+(?:didn'?t|haven'?t)\s+you\b|not\s+(?:that|this|what\s+i)|i\s+(?:said|asked\s+for|meant)\b|"
                        r"(?:it'?s|that'?s)\s+not\s+(?:done|working|right|closed|open))", re.I)
ERROR_CLASSES = (  # (class, pattern on the error's words), first match wins
    ("model refused", r"usage is used up|isn'?t signed in to ollama|unauthori[sz]ed|\b40[12]\b|no language model answered"),
    ("out of memory", r"out[- ]of[- ]memory|failed to allocate"),
    ("not installed", r"isn'?t installed|couldn'?t be located|not found on this pc"),
    ("no such window", r"can'?t find an open window|no window"),
    ("not seen on screen", r"the screen doesn'?t show it|i looked and|didn'?t see"),
    ("tests failed", r"tests? (?:fail|that fail)|failing"),
    ("permission denied", r"denied|refused|not allowed"),
    ("stopped", r"you (?:stopped|paused) it|stopped by the owner|cancelled|paused by the owner"),
    ("timeout", r"didn'?t answer within|timed out|no answer within|hadn'?t started answering"),
    ("crash", r"traceback|internal error|exception|\berror:\s"),
)


def mask(text):
    """The owner's words as kept: shortened, anything after a password-like word hidden."""
    return _SECRETISH.sub(lambda m: f"{m.group(1)}{m.group(2)}«hidden»", " ".join(str(text or "").split()))[:WORDS_MAX]


def error_class(text):
    t = str(text or "")
    return next((name for name, rx in ERROR_CLASSES if re.search(rx, t, re.I)), "other" if t.strip() else None)


def record(db, kind, *, task_id=None, message_id=None, project_id=None, agent=None, model=None, **detail):
    """One row of evidence. -> its id. A kind not in KINDS is refused (ValueError): the table holds evidence, not anything else."""
    if kind not in KINDS:
        raise ValueError(f"not a feedback kind: {kind}")
    if "words" in detail:
        detail["words"] = mask(detail["words"])
    return db.insert("feedback", ts=time.time(), kind=kind, task_id=task_id, message_id=message_id, project_id=project_id, agent=agent,
                     model=model, scope=f"project:{project_id}" if project_id else "global", detail=detail)


def verdict(db, task, good_or_bad, note="", by="owner"):
    """The owner's 👍 / 👎 on a finished task (the window's card, the phone's card: 2026-12-01). -> the verdict row's id. A 👎 on a task
    Monday called COMPLETED is a false completion too, and a 👎 with words is a correction, so it reaches that project's agents."""
    if good_or_bad not in ("good", "bad"):
        raise ValueError(f"not a verdict: {good_or_bad}")
    kw = dict(task_id=task["id"], project_id=task.get("project_id"), agent=task.get("agent"))
    fid = record(db, "verdict", **kw, verdict=good_or_bad, words=note, by=by)
    if good_or_bad == "bad":
        if task.get("status") == "COMPLETED":
            record(db, "false_completion", **kw, by=by)
        if str(note or "").strip():
            record(db, "correction", **kw, words=note, by=by)
    return fid


def verdict_of(db, task_id):
    """The newest verdict on a task: "good", "bad" or None (the cards show which thumb is lit)."""
    r = db.one("SELECT detail FROM feedback WHERE kind='verdict' AND task_id=? ORDER BY id DESC LIMIT 1", task_id)
    return ((r or {}).get("detail") or {}).get("verdict")


def corrections(db, project_id, limit=CORRECTIONS_SHOWN):
    """This project's corrections, newest first: [{"words", "task_id", "ts"}]; none for a request without a project (never another's)."""
    if not project_id:
        return []
    rows = db.all("SELECT task_id, ts, detail FROM feedback WHERE kind='correction' AND scope=? ORDER BY id DESC LIMIT ?", f"project:{project_id}", limit)
    return [{"words": (r["detail"] or {}).get("words"), "task_id": r["task_id"], "ts": r["ts"]} for r in rows if (r["detail"] or {}).get("words")]


def prompt_lines(db, project_id):
    """The block an agent's prompt gets (Monday.memory_block): the owner's corrections of earlier work in this project, as data."""
    c = corrections(db, project_id)
    return ("The owner corrected earlier work in this project (newest first; check whether each applies before relying on it):\n"
            + "\n".join(f"- “{x['words']}”" + (f" (about {x['task_id']})" if x["task_id"] else "") for x in c)) if c else ""


def summary(db, days=30):
    """The learning view (GET /api/learning): counts by kind, per agent how its tasks ended and how many were checked, the error classes
    that repeat, the newest corrections (masked), false completions, clarifications. Only what the rows say."""
    since = time.time() - days * 86400
    rows = db.all("SELECT kind, task_id, agent, model, project_id, detail, ts FROM feedback WHERE ts >= ? "
                  "AND (task_id IS NULL OR task_id NOT IN (SELECT id FROM tasks WHERE source = 'preflight')) ORDER BY id", since)  # (Monday's own tests aren't the owner's work)
    kinds = {k: sum(r["kind"] == k for r in rows) for k in KINDS}
    agents = {}
    for r in rows:
        if r["kind"] != "outcome":
            continue
        a = agents.setdefault(r["agent"] or "?", {"tasks": 0, "completed": 0, "checked": 0, "failed": 0, "cancelled": 0})
        d = r["detail"] or {}
        a["tasks"] += 1
        a[{"COMPLETED": "completed", "FAILED": "failed"}.get(d.get("status"), "cancelled")] += 1
        a["checked"] += bool(d.get("checked"))
    classes = {}
    for r in rows:
        c = (r["detail"] or {}).get("error_class")
        if r["kind"] == "outcome" and c:
            classes[c] = classes.get(c, 0) + 1
    repeated = sorted(([c, n] for c, n in classes.items() if n >= 3), key=lambda x: -x[1])
    latest = [{"words": (r["detail"] or {}).get("words"), "task_id": r["task_id"], "ts": r["ts"]} for r in rows if r["kind"] == "correction"][-8:][::-1]
    return {"days": days, "counts": kinds, "agents": agents, "error_classes": classes, "repeated": repeated, "corrections": latest,
            "false_completions": [{"task_id": r["task_id"], "agent": r["agent"], "by": (r["detail"] or {}).get("by")} for r in rows
                                  if r["kind"] == "false_completion"][-8:][::-1],
            "method": "feedback-driven adaptation: evidence rows, corrections read back per project, learned items promoted on verified "
                      "success and forgotten on the first failure, and changes to Monday's own code only with the owner's yes. "
                      "No model is trained; this is not reinforcement learning."}


def prune(db, keep_days=KEEP_DAYS):
    db.c.execute("DELETE FROM feedback WHERE ts < ?", (time.time() - keep_days * 86400,))


if __name__ == "__main__":
    import tempfile
    from pathlib import Path
    from .db import DB
    with tempfile.TemporaryDirectory() as d:
        db = DB(Path(d) / "f.db")
        assert mask("my password is Kite7-Lamp3 and pin 4321") == "my password is «hidden» and pin «hidden»"
        assert all(CORRECTION.match(x) for x in ("No you haven't closed all the apps yet", "And why didn't you send hii", "that's not done",
                                                  "You didn't close it", "I said file manager"))
        assert not any(CORRECTION.match(x) for x in ("open notepad", "now lock the pc", "nothing else", "nobody asked"))
        assert error_class("Ollama's cloud usage is used up for now") == "model refused" and error_class("I can't find an open window for x") \
            == "no such window" and error_class("llama-server reported out-of-memory") == "out of memory" and error_class("") is None
        record(db, "correction", task_id="T1", project_id=1, words="No, the config is in app/config.yaml, not config.yml")
        record(db, "correction", task_id="T9", project_id=2, words="use the staging branch")
        record(db, "outcome", task_id="T1", project_id=1, agent="codex", status="COMPLETED", checked=True)
        for _ in range(3):
            record(db, "outcome", agent="hermes", status="FAILED", checked=False, error_class="not seen on screen")
        record(db, "false_completion", task_id="T5", agent="hermes", by="screen")
        try:
            record(db, "rule", words="x")
            raise AssertionError("only evidence kinds")
        except ValueError:
            pass
        assert [c["words"] for c in corrections(db, 1)] == ["No, the config is in app/config.yaml, not config.yml"], "its own project's"
        assert corrections(db, 3) == [] and corrections(db, None) == [], "never another project's, never without one"
        assert "app/config.yaml" in prompt_lines(db, 1) and "staging" not in prompt_lines(db, 1) and prompt_lines(db, 3) == ""
        s = summary(db)
        assert s["counts"]["correction"] == 2 and s["agents"]["hermes"] == {"tasks": 3, "completed": 0, "checked": 0, "failed": 3, "cancelled": 0}
        assert s["agents"]["codex"]["checked"] == 1 and s["repeated"] == [["not seen on screen", 3]] and s["false_completions"][0]["task_id"] == "T5"
        assert "not reinforcement learning" in s["method"]
        db.c.execute("INSERT INTO tasks (id, title, prompt, agent, status, source, created_at) VALUES ('T-test', 'a check', 'a check', 'codex', 'COMPLETED', 'preflight', ?)", (time.time(),))
        record(db, "outcome", task_id="T-test", agent="codex", status="COMPLETED", checked=True)
        assert summary(db)["agents"] == s["agents"], "Monday's own tests aren't counted as the owner's tasks (2026-12-26: 113 for 27)"
        # the owner's thumbs (2026-12-01): 👍 is one row; 👎 on a "done" task is a false completion, and its words a correction for that project
        assert verdict_of(db, "T7") is None
        verdict(db, {"id": "T7", "status": "FAILED", "agent": "codex", "project_id": 1}, "good", by="phone:Infinix")
        assert verdict_of(db, "T7") == "good" and corrections(db, 1)[0]["task_id"] == "T1"
        verdict(db, {"id": "T7", "status": "COMPLETED", "agent": "codex", "project_id": 1}, "bad", "it opened the wrong file")
        assert verdict_of(db, "T7") == "bad", "the newest verdict wins"
        assert corrections(db, 1)[0] == {"words": "it opened the wrong file", "task_id": "T7", "ts": corrections(db, 1)[0]["ts"]}
        assert summary(db)["counts"]["verdict"] == 2 and summary(db)["false_completions"][0]["task_id"] == "T7"
        verdict(db, {"id": "T8", "status": "COMPLETED"}, "bad")
        assert summary(db)["counts"]["correction"] == 3, "a 👎 without words is no correction"
        try:
            verdict(db, {"id": "T8"}, "meh")
            raise AssertionError("good or bad only")
        except ValueError:
            pass
        db.c.close()  # (Windows keeps an open database file: the folder couldn't go)
    print("feedback self-check: OK (masking, corrections scoped per project, error classes, the summary, evidence kinds only, the owner's thumbs)")
