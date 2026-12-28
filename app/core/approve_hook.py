"""Claude Code's and Codex's PermissionRequest hook, for the owner's own agents (2026-10-16, the owner: "set up approving my Claude Code's
prompts from the notch (Ctrl+Alt+Y / Ctrl+Alt+N)"; Codex and the terminal 2026-12-23, docs/adr/0055). When the agent is about to ask the
owner for permission, it runs this: the request goes to Monday (POST /api/agents/ask), the notch (or Monday's window, when open) shows
it, and the owner's Allow / Deny there, or Ctrl+Alt+Y / Ctrl+Alt+N from any app, is the agent's answer. Claude Code's own prompt stays up
meanwhile, and whichever answers first decides; Codex waits for the hook (CODEX_WAIT_S at most), then shows its own.

It never allows anything by itself: with Monday not running, or no answer in time, it prints nothing and the agent asks as it always
did. Standard library only (Claude Code runs it with the system Python, windowless); nothing is written anywhere.

Whose sessions (who): Claude Code in its desktop app, a terminal or VS Code (HOSTS: its own prompt shows beside the notch's card in each),
and Codex, which starts it with the word `codex`. Not Monday's own workers (MONDAY_WORKER: they already ask through Monday's approvals, so
this would ask twice), and no headless run (sdk-cli, an MCP server, a remote one): nobody sits in front of those, and a yes here would
allow what is refused there. Nor a session set never to ask (QUIET).

    "C:\\Program Files\\Python314\\pythonw.exe" E:\\monday\\app\\core\\approve_hook.py < event.json   (Claude Code does this)
    C:\\PROGRA~1\\PYTHON~1\\python.exe E:\\monday\\app\\core\\approve_hook.py codex < event.json      (Codex does this: agent_hooks.codex_line)
    python core/approve_hook.py --check                                                           (no Monday needed)
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = f"http://127.0.0.1:{os.environ.get('MONDAY_PORT', '8765')}"
WAIT_S = 110   # the owner's answer, at most this long (the hook's timeout in settings.json is 120 s); then Claude Code's prompt alone
CODEX_WAIT_S = 60  # Codex shows its own prompt only after this (its hook's timeout in hooks.json is 75 s)
POLL_S = 5     # one wait on Monday (it answers at once when the owner does): short, so Monday soon notices a hook that was killed
PLAN_NO = "The owner wants changes to this plan. Stay in plan mode and ask them what to change."  # (a no without a note)
HOSTS = {"claude-desktop": "the desktop app", "claude-desktop-3p": "the desktop app", "cli": "a terminal",
         "claude-vscode": "VS Code"}  # CLAUDE_CODE_ENTRYPOINT of the owner's own sessions (their hooks inherit it) -> where it runs, on the card
QUIET = ("dontAsk", "bypassPermissions")  # a session's permission mode that never asks its owner


def who(env, argv=()):
    """(agent, where it runs) for a session that asks through Monday, else None: Monday's own workers ask already, headless runs have no
    owner in front."""
    if env.get("MONDAY_WORKER"):
        return None
    if "codex" in argv:
        return "Codex", ""
    place = HOSTS.get(env.get("CLAUDE_CODE_ENTRYPOINT"))
    return ("Claude Code", place) if place else None


def call(method, path, body=None, timeout=5.0, base=None):
    req = urllib.request.Request((base or BASE) + path, method=method, headers={"Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def decision_json(decision, answers=None, tool_input=None, tool=None, note="", agent="Claude Code"):
    """What the agent reads: allow, deny (with why, for it), or None: nothing printed, so its own prompt decides. A question of Claude Code's
    (AskUserQuestion) allowed with the owner's picks: its input with them as "answers" (question → pick), so the app shows it answered. A plan
    (ExitPlanMode) denied, the notch's Change plan: it stays in plan mode and asks what to change (2026-12-03). note: the owner's own words with
    a no; a yes has no place for any."""
    if decision == "allow":
        d = {"behavior": "allow"}
        if agent != "Codex" and (answers or tool == "ExitPlanMode"):  # (without its input back, Claude Code ignores a plan's yes and still asks
            d["updatedInput"] = {**(tool_input or {}), **({"answers": answers} if answers else {})}  # (2026-12-23); Codex refuses one)
    elif decision == "deny":
        plan = f"The owner wants this changed in the plan: {note}. Stay in plan mode and change the plan." if note else PLAN_NO
        d = {"behavior": "deny", "message": plan if tool == "ExitPlanMode" else
             "The owner denied this in Monday's notch." + (f" They said: {note}" if note else "")}
    else:
        return None
    return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": d}}


def ask(event, wait_s=WAIT_S, base=None, agent="Claude Code", place=""):
    """The agent's event -> (the owner's "allow" / "deny" through Monday, their answers to its questions or None, their note with a no or ""),
    or (None, None, ""): Monday not there, or no answer in time. An older Monday ignores the fields it doesn't know and sends no note."""
    try:
        aid = call("POST", "/api/agents/ask", {"tool_name": event.get("tool_name") or "", "tool_input": event.get("tool_input") or {},
                                               "cwd": event.get("cwd") or "", "session_id": event.get("session_id") or "",
                                               "agent": agent, "place": place, "transcript_path": event.get("transcript_path") or "",
                                               "wait_s": wait_s},  # the notch counts it down (Dotpals' "29s")
                   timeout=9.0, base=base)["id"]  # (a commit or push: Monday looks for a password in it first, watch.LEAK_S at most)
    except (OSError, ValueError, KeyError, TypeError):
        return None, None, ""
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        wait = max(1, min(POLL_S, int(deadline - time.monotonic())))
        try:
            r = call("GET", f"/api/agents/ask/{aid}?wait={wait}", timeout=wait + 5.0, base=base)
            d, answers = r.get("decision"), r.get("answers")
        except TimeoutError:  # (a busy Monday, slow this once: its card is still up)
            continue
        except (OSError, ValueError, AttributeError):
            return None, None, ""
        if d in ("allow", "deny"):
            return d, answers if isinstance(answers, dict) else None, str(r.get("note") or "") if d == "deny" else ""
        if d == "gone":
            return None, None, ""
    try:  # no answer: the notch lets it go, and the agent's own prompt is the one to answer
        call("POST", f"/api/agents/ask/{aid}", {"decision": "gone"}, timeout=2.0, base=base)
    except (OSError, ValueError):
        pass
    return None, None, ""


def read_event(stdin=None):
    """Claude Code's event: the JSON it writes to the hook, in UTF-8, read as bytes and decoded here. Windows' Python reads a pipe in the
    ANSI code page (cp1252 on this PC), so every "·", "—", "…" or quote of a request or a question reached the notch garbled ("Â·",
    "â€”"; the owner, 2026-10-20: "sometimes i see a caped a"), and its answer went back keyed by the garbled words. None: not JSON."""
    stdin = stdin or sys.stdin
    try:
        raw = stdin.buffer.read() if hasattr(stdin, "buffer") else stdin.read()
        return json.loads(raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw)
    except ValueError:
        return None


def main():
    event, got = read_event(), who(os.environ, sys.argv[1:])
    if got is None or not isinstance(event, dict) or event.get("hook_event_name") not in (None, "PermissionRequest") or event.get("permission_mode") in QUIET:
        return
    agent, place = got
    decision, answers, note = ask(event, CODEX_WAIT_S if agent == "Codex" else WAIT_S, agent=agent, place=place)
    out = decision_json(decision, answers, event.get("tool_input") if isinstance(event.get("tool_input"), dict) else None,
                        event.get("tool_name"), note, agent)
    if out:
        print(json.dumps(out))


if __name__ == "__main__":
    if "--check" in sys.argv:
        allow, deny = decision_json("allow"), decision_json("deny")
        assert allow["hookSpecificOutput"] == {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}
        assert deny["hookSpecificOutput"]["decision"]["behavior"] == "deny" and deny["hookSpecificOutput"]["decision"]["message"]
        assert deny["hookSpecificOutput"]["decision"]["message"] == "The owner denied this in Monday's notch."
        assert decision_json("deny", tool="Bash") == deny, "any other no, as ever"
        go = decision_json("allow", tool_input={"plan": "x"}, tool="ExitPlanMode")["hookSpecificOutput"]["decision"]
        assert go == {"behavior": "allow", "updatedInput": {"plan": "x"}}, "a plan's yes carries its input back: a bare one is ignored (2026-12-23)"
        said = decision_json("deny", note="use port 9000", tool="Bash")["hookSpecificOutput"]["decision"]["message"]
        assert said == "The owner denied this in Monday's notch. They said: use port 9000"
        said = decision_json("deny", note="keep the tests", tool="ExitPlanMode")["hookSpecificOutput"]["decision"]["message"]
        assert said == "The owner wants this changed in the plan: keep the tests. Stay in plan mode and change the plan."
        for how, more in (("allow", {}), ("deny", {}), ("deny", {"note": "no"}), ("allow", {"answers": {"a": "b"}}), ("allow", {"tool": "ExitPlanMode"})):
            got = decision_json(how, tool_input={"command": "x"}, agent="Codex", **{"tool": "Bash", **more})["hookSpecificOutput"]["decision"]
            assert set(got) == ({"behavior"} if how == "allow" else {"behavior", "message"}), ("Codex refuses any other key", how, more, got)
        no = decision_json("deny", tool="ExitPlanMode")["hookSpecificOutput"]["decision"]
        assert no == {"behavior": "deny", "message": PLAN_NO} and "plan mode" in PLAN_NO, "a plan's no: Claude asks what to change"
        assert decision_json(None, tool="ExitPlanMode") is None
        assert decision_json(None) is None and decision_json("gone") is None, "no answer: nothing printed, Claude Code asks itself"
        import io
        said = {"tool_input": {"questions": [{"question": "Claude Code · voice — Open ↗ “Other…”?"}]}}
        pipe = lambda b: io.TextIOWrapper(io.BytesIO(b), encoding="cp1252")  # noqa: E731  (a pipe as Windows' Python opens it here)
        assert read_event(pipe(json.dumps(said, ensure_ascii=False).encode("utf-8"))) == said, "Claude Code's UTF-8, word for word"
        assert read_event(pipe(b"not json")) is None and read_event(pipe(b"")) is None
        qin = {"questions": [{"question": "Reload now?", "options": [{"label": "Yes"}, {"label": "No"}]}]}
        got = decision_json("allow", {"Reload now?": "Yes"}, qin)["hookSpecificOutput"]["decision"]
        assert got == {"behavior": "allow", "updatedInput": {**qin, "answers": {"Reload now?": "Yes"}}}, "its question answered with the pick"
        assert decision_json("deny", {"Reload now?": "Yes"}, qin)["hookSpecificOutput"]["decision"]["behavior"] == "deny"
        env = lambda e, **k: {"CLAUDE_CODE_ENTRYPOINT": e, **k}  # noqa: E731
        assert [who(env(e)) for e in ("claude-desktop", "cli", "claude-vscode")] == [("Claude Code", p) for p in ("the desktop app", "a terminal", "VS Code")], \
            "the owner's own sessions ask through Monday, wherever they run"
        assert who({}, ["codex"]) == ("Codex", "") and not any(who(e) for e in ({}, *map(env, ("sdk-cli", "sdk-ts", "mcp", "remote", "local-agent")))), \
            "a headless run has no owner in front"
        assert not any(who(env(e, MONDAY_WORKER="1"), a) for e in ("claude-desktop", "cli", "") for a in ([], ["codex"])), "Monday's workers ask already"
        t0 = time.monotonic()
        assert ask({"tool_name": "Bash", "tool_input": {"command": "git push"}}, base="http://127.0.0.1:9") == (None, None, ""), "Monday not there"
        assert time.monotonic() - t0 < 5, "and it doesn't keep the agent waiting"
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        asked, said = [], {"decision": "deny", "answers": None, "note": "use “9000” — ok?"}

        class Core(BaseHTTPRequestHandler):  # a stand-in for Monday Core
            def answer(self, body):
                asked.append((self.command, self.path, json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"null")))
                body = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                self.answer({"id": "a1"})

            def do_GET(self):
                self.answer(said)

            def log_message(self, *a):
                pass
        srv = HTTPServer(("127.0.0.1", 0), Core)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base, ev = f"http://127.0.0.1:{srv.server_port}", {"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": "C:/shop", "transcript_path": "C:/r.jsonl"}
        try:
            assert ask(ev, CODEX_WAIT_S, base, "Codex", "") == ("deny", None, "use “9000” — ok?"), "the owner's note comes back whole"
            assert asked[0][2] == {**ev, "session_id": "", "agent": "Codex", "place": "", "wait_s": 60} and asked[1][1] == "/api/agents/ask/a1?wait=5", asked
            said.clear()
            said.update(decision="deny", answers=None)
            assert ask(ev, 2, base, place="a terminal") == ("deny", None, "") and asked[-2][2]["place"] == "a terminal", "an older Monday: no note, still a no"
            said["decision"] = None
            assert ask(ev, 1, base) == (None, None, "") and asked[-1][0] == "POST" and asked[-1][2] == {"decision": "gone"}, "no answer in time: the card is let go"
        finally:
            srv.shutdown()
        print("approve hook self-check: OK")
        sys.exit(0)
    try:
        main()
    except Exception:  # never in Claude Code's way: its own prompt then
        pass
    sys.exit(0)
