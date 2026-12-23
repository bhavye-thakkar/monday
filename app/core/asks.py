"""What the owner's own agents ask (2026-12-23, docs/adr/0055): the pure helpers around one ask, kept apart from Monday.ask_open / ask_answer, which hold
the asks and are the only ones that decide. Nothing here allows or denies anything, and nothing keeps a state.
- log_of, key_of: the session log a hook names, only when it is one of the agents' own, and the watched session it belongs to (a note goes there).
- answered: Claude Code's log shows the same act ran or was refused after the ask came up: the owner answered in its own window.
- over: the hook stopped asking (Esc in the terminal, a killed hook) or its time is up: the card goes.
- phone_view: the one row the phone gets of an ask (core/remote.py), never its input, its log or its session.
- codex_words: Settings -> Agents' line about Codex's hook, from what Core really saw.

python -m core.asks    self-check: made-up logs in a temporary folder
"""
import json
import os
import time
from pathlib import Path

from . import watch

SILENT_S = 5.0      # a hook that hasn't asked again this long after its last wait has ended
TAIL = 512 * 1024   # how much of a log's end is read


def log_of(path, home=None):
    """The session log a hook names, or None: only a .jsonl under the agents' own folders is ever opened (`..` and links followed first)."""
    if not path:
        return None
    home = Path(home or watch.HOME)
    try:
        p = Path(str(path)).resolve()
        ok = p.suffix == ".jsonl" and p.is_file() and any(watch._under(p, (home / d).resolve()) for d in (".claude/projects", ".codex/sessions"))
    except (OSError, ValueError, RuntimeError):
        return None
    return str(p) if ok else None


def key_of(log, watched):
    """The watched session (Monday.watched) whose log that is, or None."""
    same = lambda p: os.path.normcase(os.path.realpath(str(p)))  # noqa: E731
    return next((w["key"] for w in watched or [] if w.get("key") and same(w["key"]) == same(log)), None) if log else None


def answered(log, tool, inp, at):
    """Claude Code's log has a result for the same tool and input, stamped after `at`: the owner answered in its own window (yes or no).
    ponytail: a tool_use further back than TAIL isn't found; the card then goes with its countdown."""
    said = lambda name, i: (name, watch.ask_words(name, i), watch.ask_full(name, i))  # noqa: E731
    try:
        with open(log, "rb") as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - TAIL))
            lines = f.read().split(b"\n")[1 if size > TAIL else 0:]
        want, ids = said(str(tool or ""), inp), set()
        for line in lines:
            try:
                r = json.loads(line)
                parts = r["message"]["content"]
            except (ValueError, KeyError, TypeError):
                continue
            for c in parts if isinstance(parts, list) else ():
                if not isinstance(c, dict):
                    continue
                if c.get("type") == "tool_use" and c.get("name") == tool and said(c["name"], c.get("input")) == want:
                    ids.add(c.get("id"))
                elif c.get("type") == "tool_result" and c.get("tool_use_id") in ids and (watch._ts(r.get("timestamp")) or 0) >= at:
                    return True  # (an earlier run of the same command has an earlier result)
    except (OSError, AttributeError, TypeError, ValueError):
        pass
    return False


def over(a, now):
    """An open ask nobody waits for any more. A worker's own question polls nothing and has no time: only its task ends it."""
    return a["decision"] is None and bool((a.get("polled") and now > a["polled"] + SILENT_S) or (a.get("until") and now > a["until"] + SILENT_S))


def phone_view(a):
    """An ask as the phone shows it: "Wants to run a command: git push origin main", the words whole."""
    words, plan = a.get("whole") or a.get("detail"), a.get("tool") == "ExitPlanMode"
    return {"id": a["id"], "agent": a["agent"], "place": a.get("place") or "", "what": ("Has a plan ready" if plan else f"Wants to {a['what']}")
            + (f": {words}" if words else ""), "risk": a.get("risk") or "", "asked_at": a["at"], "until": a.get("until"), "project": a.get("project"),
            "flags": a.get("flags") or [], "questions": a.get("questions") or None, "can_note": bool(a.get("can_note")), "plan": plan,
            "task_id": a.get("task")}


def codex_words(state, now=None):
    """GET /api/agents/hooks' "codex" -> (the row's words, its dot: ok | wait | off | bad). "Working" only once Codex really asked here."""
    if not state:
        return "Codex isn't on this PC", "off"
    if state.get("on") is None:
        return "Codex's hooks.json can't be read, so Monday leaves it alone", "bad"
    if not state["on"]:
        return "Not connected", "off"
    if state.get("asked_at"):
        at, today = time.localtime(state["asked_at"]), time.localtime(now)
        return f"Working. Last asked here {time.strftime('%H:%M' if at[:3] == today[:3] else '%d %b, %H:%M', at)}", "ok"
    return ("Connected. It hasn't asked here yet", "ok") if state.get("trusted") else ("One step left: in Codex type /hooks and trust Monday's", "wait")


if __name__ == "__main__":  # python -m core.asks
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        home = Path(d) / "home"
        cc, cx = home / ".claude" / "projects" / "p" / "s.jsonl", home / ".codex" / "sessions" / "2026" / "rollout-1.jsonl"
        out = Path(d) / "secret.jsonl"
        for f in (cc, cx, out, cc.with_suffix(".txt")):
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("{}\n", encoding="utf-8")
        assert log_of(cc, home) and log_of(str(cx).replace("\\", "/"), home), "the agents' own logs"
        assert not any(log_of(x, home) for x in ("", None, out, cc.with_suffix(".txt"), cc.with_name("gone.jsonl"), home / ".claude" / "projects",
                                                 str(home / ".claude" / "projects") + "/../../../secret.jsonl", "\0.jsonl")), "nothing else is ever opened"
        ws = [{"key": "other.jsonl"}, {"agent": "x"}, {"key": str(cc).upper().replace("\\", "/") if os.name == "nt" else str(cc)}]
        assert key_of(log_of(cc, home), ws) == ws[2]["key"] and key_of(log_of(cx, home), ws) is None and key_of(None, ws) is None, "case and slashes"

        stamp = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))  # noqa: E731
        use = lambda i, cmd, t, name="Bash": {"type": "assistant", "timestamp": stamp(t), "message": {"content": [  # noqa: E731
            {"type": "tool_use", "id": i, "name": name, "input": {"command": cmd, "description": "x"}}]}}
        res = lambda i, t, err=False: {"type": "user", "timestamp": stamp(t), "message": {"content": [  # noqa: E731
            {"type": "tool_result", "tool_use_id": i, "content": "ok", "is_error": err}]}}
        T, ask = 1_700_000_000, {"command": "git status\ngit push", "description": "Push"}
        log = Path(d) / "log.jsonl"

        def wrote(*rows, head=""):
            log.write_text(head + "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            return answered(str(log), "Bash", ask, T)
        same = "git status\ngit push"
        assert not wrote(use("1", same, T - 1)), "asked, not answered"
        assert not wrote(use("0", same, T - 90), res("0", T - 60), use("1", same, T - 1)), "the same command run earlier"
        assert not wrote(use("1", same, T - 1), use("2", "git status", T - 1), res("2", T + 5)), "another command's result"
        assert wrote(use("1", same, T - 1), res("1", T + 5)) and wrote(use("1", same, T - 1), res("1", T + 5, True)), "allowed there, or refused there"
        assert wrote({"type": "summary"}, use("1", same, T - 1), res("1", T + 5), head='not json\n[1]\n{"message": 3}\n'), "lines it doesn't know"
        assert wrote(use("1", same, T - 1), res("1", T + 5), head='{"cut": "' + "x" * TAIL + '"}\n'), "a long log: its end"
        assert not answered(str(Path(d) / "gone.jsonl"), "Bash", ask, T)

    a = {"id": "q", "agent": "Codex", "what": "run a command", "detail": "git push origin…", "whole": "git push origin main\necho done", "tool": "Bash", "risk": "HIGH",
         "at": 5.0, "until": None, "polled": None, "decision": None, "project": "shop", "place": "", "flags": [], "questions": None, "can_note": True, "task": None,
         "input": {"command": "secret-ish"}, "log": "C:/x.jsonl", "key": "C:/x.jsonl"}
    assert not over(a, 1e12), "a worker's question: no hook, no time"
    assert not over({**a, "polled": 100.0}, 104) and over({**a, "polled": 100.0}, 106) and not over({**a, "polled": 100.0, "decision": "allow"}, 106)
    assert over({**a, "until": 100.0}, 106) and not over({**a, "until": 100.0}, 104)
    v = phone_view(a)
    assert v["what"] == "Wants to run a command: git push origin main\necho done" and v["can_note"] and not v["plan"], v
    assert not {"input", "log", "key", "answers", "note", "decision"} & set(v) and "x.jsonl" not in json.dumps(v) and "secret-ish" not in json.dumps(v)
    v = phone_view({**a, "tool": "ExitPlanMode", "what": "start on its plan", "detail": "Fix it", "whole": "# Fix it\n\nsteps"})
    assert v["what"] == "Has a plan ready: # Fix it\n\nsteps" and v["plan"]
    q = [{"question": "Which?", "header": "", "multi": False, "options": []}]
    assert phone_view({**a, "what": "ask you", "detail": "Which?", "whole": "", "questions": q})["questions"] == q
    now = time.time()
    said = [codex_words(s, now) for s in (None, {"on": None}, {"on": False, "asked_at": now}, {"on": True, "trusted": False}, {"on": True, "trusted": True},
                                          {"on": True, "trusted": True, "asked_at": now})]
    assert [x[1] for x in said] == ["off", "bad", "off", "wait", "ok", "ok"] and [x[0].startswith("Working") for x in said] == [False] * 5 + [True], said
    assert said[5][0] == f"Working. Last asked here {time.strftime('%H:%M')}" and "/hooks" in said[3][0]
    assert "," in codex_words({"on": True, "asked_at": now - 3 * 86400}, now)[0], "another day says which"
    print("asks self-check: OK")
