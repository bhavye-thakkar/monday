"""Workflow recorder: the owner performs a workflow once, Monday records it as structured, semantic steps, replays it on the
real laptop through the EXISTING executor (no second agent), and reports an evidence-based PASSED / FAILED / BLOCKED / CANCELLED.

How capture works (desktop): Monday watches the foreground window's UI Automation state (core/computer: `front`, `elements`) and
diffs consecutive snapshots into meaningful transitions — an app opened, a document's text changed — not raw mouse coordinates and
not every keystroke. So "open Notepad, type hello there" becomes two semantic steps with assertions, which replay through
`executor.run_plan` exactly like a normal command. Secrets are never recorded (`computer.looks_secret`, password fields skipped).

A workflow is JSON (stored in `recordings.workflow`):
  {name, created_at, target_app, initial_state, steps: [{index, kind, essential, plan, expect}]}
where `plan` is a router step (the action to replay) and `expect` is the assertion that proves the step's real outcome:
  {"type": "window", "app": "notepad"}                         -> that window is present
  {"type": "text", "app": "notepad", "contains": "hello there"}-> that text is really in the editor
  {"type": "file", "path": ..., "contains": ...}               -> the file exists / holds the text
  {"type": "media", "playing": true, "contains": ...}          -> Windows' media session is playing it
A click succeeding is never proof: only the assertion's evidence is.

The goal and the repair loop (2026-12-21; the owner: "monday does the same thing and do the qa and then reprompt it and fix it until the
desired output"; their test that day saved only "Open claude": they told Monday in chat, which the recorder never sees, and stopped before
Monday's agent began). What the owner says to Monday while recording is kept as the workflow's `goal` (goal_of), and Stop waits for a
screen task Monday started meanwhile (Monday.stop_recording). A replay that fails its checks is re-prompted (repair_prompt: the goal, the
steps, each failed check's expected and seen) to the screen agent, and the SAME checks run again, at most `test_repairs` times
(Monday.replay_recording). The checks stay the judge: an agent's "done" proves nothing.

python -m core.recorder   -> offline self-check (record -> build -> plan -> fake replay -> verify PASSED, then FAILED)
"""
import asyncio
import re
import time

from . import router
from .computer import looks_secret

CAPTURE_EVERY_S = 0.5     # how often the foreground state is sampled while recording
MAX_STEPS = 200           # a workflow's most steps; what came after them is counted (workflow["cut"]) and said when it is saved
SECRET_FIELDS = re.compile(r"password|passcode|pin|secret|token|cvv|card\s*number", re.I)


def app_name(window):
    """A stable, replayable name for the app a window belongs to: its process without .exe ("notepad"), lowercased."""
    proc = (getattr(window, "process", "") or "").strip()
    return re.sub(r"\.exe$", "", proc, flags=re.I).lower() or "the app"


async def snapshot(c):
    """The foreground app's state now: its app name, window title, and the (non-secret) text of its editable areas. The front
    window is never Monday's own (computer.front skips those)."""
    w = c.front()
    if not w:
        return {"app": None, "name": None, "title": None, "docs": {}, "at": time.time()}
    docs = {}
    try:
        for e in await c.elements(w, limit=150):
            if e.get("role") in ("Document", "Edit") and e.get("value"):
                name = e.get("name") or ""
                val = e["value"]
                if SECRET_FIELDS.search(name) or looks_secret(val) or e.get("password"):
                    continue  # never record a secret (the brief, and AGENTS rule 6)
                docs[name] = val
    except Exception:
        pass
    return {"app": app_name(w), "name": app_name(w), "title": w.title, "docs": docs, "at": time.time()}


def diff(prev, cur):
    """The meaningful transitions from one snapshot to the next: another app came to the front, or an editable area of the same app
    changed its text. The first look is where the recording starts, and what an app already shows when it comes to the front was there
    before: neither is something done (2026-12-21, the live test: the Claude window in front at Start became "Open claude" and its
    own address "Type claude-ui://…"; Notepad's restored tabs would have been typing too). Focus flicker produces nothing."""
    if not cur or not cur.get("app") or not prev:
        return []
    if cur["app"] != prev.get("app"):
        return [{"kind": "open", "app": cur["app"], "name": cur["name"], "title": cur["title"], "at": cur["at"]}]
    return [{"kind": "type", "app": cur["app"], "name": cur["name"], "field": field, "value": value,
             "before": prev["docs"].get(field, ""), "at": cur["at"]}
            for field, value in cur["docs"].items() if value and value != prev["docs"].get(field, "")]


def _open_step(index, ev):
    return {"index": index, "kind": "open", "essential": True, "_app": ev["app"],
            "plan": router.step("computer", "open", f"Open {ev['name']}", target=ev["name"]),
            "expect": {"type": "window", "app": ev["name"], "desc": f"{ev['name']} is open"}}


def join(events, ev):
    """A transition added to the ones so far. Typing on in the same field is still the same one, from what the field showed before it: until
    2026-12-23 each half second of typing was one of its own, and 200 of those were the whole recording."""
    last = events[-1] if events else None
    if last and ev["kind"] == last["kind"] == "type" and (last["app"], last["field"]) == (ev["app"], ev["field"]):
        events[-1] = {**ev, "before": last.get("before", "")}
    else:
        events.append(ev)


def _type_step(index, ev):
    text, before = ev["value"], ev.get("before") or ""
    if before and text.startswith(before):  # added to what was there: only that is typed, not the whole document again
        text = text[len(before):]
    return {"index": index, "kind": "type", "essential": True, "_app": ev["app"], "_field": ev["field"],
            "plan": router.step("computer", "type", f'Type “{text[:60]}” into {ev["name"]}', text=text, into=ev["name"]),
            "expect": {"type": "text", "app": ev["name"], "contains": text, "desc": f'the text “{text[:40]}” appears in {ev["name"]}'}}


_NAME = re.compile(r"^(?:(?:hey|hi|ok|okay)\s+)?monday[\s,]*", re.I)


def goal_of(said):
    """What the owner asked Monday for while recording, in their words: their messages without the recorder's own commands ("stop
    recording…"), each once. -> the workflow's goal, or None."""
    out = []
    for s in said or ():
        s = _NAME.sub("", (s or "").strip())
        if s and not router.record_cmd(s.rstrip(" .!?")) and s not in out:
            out.append(s)
    return " / ".join(out)[:600] or None


def build_workflow(events, name, target_app=None, goal=None):
    """Raw transitions -> a structured, replayable workflow. Continuous typing into one field is coalesced to one step with the
    final text (the brief: don't blindly replay every keystroke); every step carries the assertion that proves its real outcome."""
    steps, opened, joined = [], set(), []
    for ev in events:
        join(joined, ev)
    for ev in joined:
        if ev["kind"] == "open":
            steps.append(_open_step(len(steps) + 1, ev))
            opened.add(ev["app"])
        elif ev["kind"] == "type":
            if ev["app"] not in opened:  # typed in the app that was in front at Start: the replay opens it first
                steps.append(_open_step(len(steps) + 1, ev))
                opened.add(ev["app"])
            steps.append(_type_step(len(steps) + 1, ev))
    app = target_app or (steps[0]["_app"] if steps else None)
    clean = [{k: v for k, v in s.items() if not k.startswith("_")} for s in steps[:MAX_STEPS]]
    return {"name": name, "created_at": time.time(), "target_app": app, "goal": goal, "cut": max(0, len(steps) - MAX_STEPS),
            "initial_state": {"note": "recorded from the foreground app's UI Automation state"}, "steps": clean}


def plan_of(workflow):
    """The replayable plan: the steps' actions, in order (run through executor.run_plan, the same path a spoken command takes).
    A step the owner unticked in the workspace (essential: false) is left out, of the replay and of the checks (verify)."""
    return [dict(s["plan"]) for s in workflow.get("steps", []) if s.get("essential", True)]


# -- verification: evidence, not "the click worked" -----------------------------------------------------------------------
async def check_assertion(exp, c, files=None, media=None):
    """Evaluate one expectation against the REAL current state. -> {ok, actual, evidence}."""
    t = (exp or {}).get("type")
    if t == "window":
        appobj = await c.apps.find(exp["app"])
        wins = c.windows_for(exp["app"], appobj)
        return {"ok": bool(wins), "actual": (wins[0].title if wins else f"{exp['app']} not open"),
                "evidence": {"window": wins[0].title if wins else None}}
    if t == "text":
        appobj = await c.apps.find(exp["app"])
        w = next(iter(c.windows_for(exp["app"], appobj)), None)
        if not w:
            return {"ok": False, "actual": f"{exp['app']} not open", "evidence": {}}
        seen = await c.saw_text(w, exp["contains"])
        value = ""
        try:
            for e in await c.elements(w, limit=150):
                if e.get("role") in ("Document", "Edit") and e.get("value") and exp["contains"][:20].lower() in e["value"].lower():
                    value = e["value"]
                    break
        except Exception:
            pass
        return {"ok": bool(seen), "actual": (value[:100] if value else "the text isn't there"), "evidence": {"text": value[:300]}}
    if t == "file" and files is not None:
        import os
        path = exp.get("path", "")
        if not os.path.isfile(path):
            return {"ok": False, "actual": "the file doesn't exist", "evidence": {"path": path}}
        if exp.get("contains"):
            try:
                body = open(path, encoding="utf-8", errors="replace").read()
            except OSError as e:
                return {"ok": False, "actual": f"couldn't read it ({e.strerror})", "evidence": {"path": path}}
            ok = exp["contains"] in body
            return {"ok": ok, "actual": ("holds the text" if ok else "the text isn't in it"), "evidence": {"path": path}}
        return {"ok": True, "actual": "exists", "evidence": {"path": path}}
    if t == "media" and media is not None:
        r = await media.now_playing(exp.get("app"))
        playing = bool(r.get("media") and (r["media"].get("status") == "playing"))
        title = (r.get("media") or {}).get("title", "")
        ok = playing and (exp["contains"].lower() in title.lower() if exp.get("contains") else True)
        return {"ok": ok, "actual": r.get("text", ""), "evidence": {"media": r.get("media")}}
    return {"ok": True, "actual": "no assertion", "evidence": {}}


async def verify(workflow, c, files=None, media=None):
    """Every step's assertion against the real state -> per-step results (expected vs actual vs evidence)."""
    results = []
    for s in workflow.get("steps", []):
        exp = s.get("expect") or {}
        if not s.get("essential", True):  # unticked by the owner: not replayed (plan_of), so not checked either; said as such
            results.append({"index": s["index"], "label": s["plan"]["label"], "expected": exp.get("desc"), "status": "skipped",
                            "actual": None, "evidence": "left out of the replay"})
            continue
        r = await check_assertion(exp, c, files, media)
        results.append({"index": s["index"], "label": s["plan"]["label"], "expected": exp.get("desc"),
                        "status": "passed" if r["ok"] else "failed", "actual": r["actual"], "evidence": r.get("evidence")})
    return results


def summarize(results, duration_ms, cancelled=False, blocked_reason=None):
    """The test run's verdict from its step results: PASSED only when every assertion held; FAILED on any miss; BLOCKED when a
    precondition stopped it; CANCELLED when the owner stopped it. With the counts, so a click succeeding is never 'passed'."""
    passed = sum(r["status"] == "passed" for r in results)
    failed = sum(r["status"] == "failed" for r in results)
    skipped = sum(r["status"] == "skipped" for r in results)
    if cancelled:
        status = "CANCELLED"
    elif blocked_reason:
        status = "BLOCKED"
    elif not results:
        status = "BLOCKED"
    else:
        status = "FAILED" if failed else "PASSED"
    return {"status": status, "passed": passed, "failed": failed, "skipped": skipped, "duration_ms": duration_ms,
            "reason": blocked_reason, "results": results}


def repair_prompt(workflow, results, attempt, tries):
    """The re-prompt after a replay failed its checks, for the screen agent (Reflexion's shape: what was wanted, what was expected, what is
    really there): the owner's goal, the recorded steps, each failed check with what was seen, and what already holds (left alone)."""
    failed = [r for r in results if r.get("status") == "failed"]
    held = [r["label"] for r in results if r.get("status") == "passed"]
    steps = "\n".join(f"{s['index']}. {s['plan']['label']}" for s in workflow.get("steps", []) if s.get("essential", True))
    parts = [f"I replayed a workflow the owner recorded on this computer, and {len(failed)} of its checks failed. Put them right on the real "
             f"desktop (repair {attempt} of {tries})."]
    if workflow.get("goal"):
        parts.append(f"What the owner asked for while recording, in their words: {workflow['goal']}")
    parts.append("The recorded steps:\n" + steps)
    parts.append("The failed checks (expected → what is really there now):\n" +
                 "\n".join(f"- {r['label']}: expected {r.get('expected')} → {r.get('actual')}" for r in failed))
    if held:
        parts.append("Already true, leave them as they are: " + "; ".join(held))
    parts.append("Do only what the failed checks need, then stop. I check the screen again myself afterwards.")
    return "\n\n".join(parts)


def adopt(workflow, captured, failed):
    """A repair made the replay pass: the steps the next replay should take, or None to keep the recorded ones. `captured` is the steps
    a Recorder saw while the agent repaired (build_workflow's, each with its plan and expect); the workflow's own steps are as recorded;
    `failed` is the set of their indexes whose checks failed on the plain replay (the ones the repair put right).
    The owner's rule (2026-12-21): steps that passed stay; each failed one is swapped for what the repair did in the same app (an action
    already kept isn't taken twice). A failed step with nothing of the repair in its app: None, the way that worked isn't known."""
    if not captured or not failed:
        return None
    out = []
    for s in workflow.get("steps", []):
        if s["index"] not in failed:
            out.append(s)
            continue
        app = (s.get("expect") or {}).get("app")
        swap = [c for c in captured if (c.get("expect") or {}).get("app") == app]
        if not swap:
            return None
        out += [c for c in swap if all(c["plan"] != k["plan"] for k in out)]  # ponytail: same-app match; a repair done in another app is dropped
    return [{**s, "index": i} for i, s in enumerate(out, 1)]


class Watch:
    """A Recorder's eyes on one app's window, in front or not: a repair's agent works an app through UI Automation without bringing it
    to the front (2026-12-21, the live test: its set_value into Notepad passed the checks, and the foreground capture saw nothing to keep)."""

    def __init__(self, computer, app):
        self.c, self.app = computer, app

    def front(self):
        return next(iter(self.c.windows_for(self.app)), None)

    def __getattr__(self, name):
        return getattr(self.c, name)


class Recorder:
    """Captures the owner's foreground workflow while active. One at a time. The capture loop only reads the screen (UIA); it
    never acts. Pause/resume/stop are immediate. `on_event(ev)` (optional) lets a page show steps as they are captured."""

    def __init__(self, computer, on_event=None):
        self.c = computer
        self.on_event = on_event
        self.active = False
        self.paused = False
        self.events = []
        self.snap = None
        self.name = None
        self.started_at = None
        self._task = None
        self.said = []     # what the owner said to Monday while recording (Monday.command): the goal (goal_of)
        self.tasks = []    # the tasks Monday started while recording (Monday.create_task): Stop waits for its screen ones
        self.waiting = []  # the tasks a Stop is waiting for; a second Stop saves at once

    def state(self):
        return {"active": self.active, "paused": self.paused, "name": self.name, "steps": len(self.events),
                "started_at": self.started_at, "waiting": list(self.waiting)}

    def start(self, name="Recording", loop=None):
        if self.active:
            return False
        self.active, self.paused, self.events, self.snap = True, False, [], None
        self.said, self.tasks, self.waiting = [], [], []
        self.name, self.started_at = name, time.time()
        self._task = (loop or asyncio.get_event_loop()).create_task(self._loop())
        return True

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    async def stop(self):
        self.active = False
        if self._task:
            try:
                await asyncio.wait_for(self._task, 2)
            except Exception:
                self._task.cancel()
        self.waiting = []
        return build_workflow(self.events, self.name or "Recording", goal=goal_of(self.said))

    async def _loop(self):
        while self.active:
            try:
                if not self.paused:
                    cur = await snapshot(self.c)
                    if cur.get("app"):
                        for ev in diff(self.snap, cur):
                            join(self.events, ev)
                            if self.on_event:
                                try:
                                    self.on_event(ev)
                                except Exception:
                                    pass
                        self.snap = cur
            except Exception:
                pass
            await asyncio.sleep(CAPTURE_EVERY_S)


if __name__ == "__main__":
    import types

    class FakeWin:
        def __init__(self, title, process, hwnd=1):
            self.title, self.process, self.hwnd = title, process, hwnd

    class FakeApps:
        async def find(self, name):
            return {"name": name} if name else None

    class FakeComputer:
        """A stand-in desktop: `state` is {app_name: {"title","docs":{field:value},"open":bool}}; front() returns the app marked front."""
        def __init__(self, state, front):
            self.state, self._front, self.apps = state, front, FakeApps()

        def front(self):
            s = self.state.get(self._front)
            return FakeWin(s["title"], f"{self._front}.exe") if s and s.get("open", True) else None

        def windows_for(self, name, app=None):
            s = self.state.get(name)
            return [FakeWin(s["title"], f"{name}.exe")] if s and s.get("open", True) else []

        async def elements(self, w, limit=150):
            name = re.sub(r"\.exe$", "", w.process)
            s = self.state.get(name, {})
            return [{"role": "Document", "name": f, "value": v} for f, v in (s.get("docs") or {}).items()]

        async def saw_text(self, w, text):
            name = re.sub(r"\.exe$", "", w.process)
            return any(text[:20].lower() in (v or "").lower() for v in (self.state.get(name, {}).get("docs") or {}).values())

    async def check():
        # 1) capture: synthetic snapshots of the owner opening Notepad and typing a phrase (coalesced across keystrokes)
        snaps = [
            {"app": None, "name": None, "title": None, "docs": {}, "at": 0},
            {"app": "notepad", "name": "notepad", "title": "Untitled - Notepad", "docs": {"Text editor": ""}, "at": 1},
            {"app": "notepad", "name": "notepad", "title": "*Untitled - Notepad", "docs": {"Text editor": "hello"}, "at": 2},
            {"app": "notepad", "name": "notepad", "title": "*Untitled - Notepad", "docs": {"Text editor": "hello there recorder"}, "at": 3},
        ]
        events = []
        prev = None
        for s in snaps:
            events += diff(prev, s)
            prev = s if s.get("app") else prev
        wf = build_workflow(events, "Notepad Text Entry Test")
        kinds = [s["kind"] for s in wf["steps"]]
        assert kinds == ["open", "type"], ("one open + one coalesced type, not a step per keystroke", kinds)
        assert wf["steps"][1]["plan"]["args"]["text"] == "hello there recorder", "the final typed text, coalesced"
        assert wf["steps"][1]["plan"]["args"]["into"] == "notepad" and wf["target_app"] == "notepad"
        assert wf["steps"][0]["expect"] == {"type": "window", "app": "notepad", "desc": "notepad is open"}
        assert wf["steps"][1]["expect"]["contains"] == "hello there recorder"

        # 2) the replay plan is an ordinary plan (runs through executor.run_plan, no second agent)
        plan = plan_of(wf)
        assert [(p["tool"], p["action"]) for p in plan] == [("computer", "open"), ("computer", "type")]

        # 3) verify PASSED: the real state after replay shows Notepad open with the text
        good = FakeComputer({"notepad": {"title": "*Untitled - Notepad", "open": True, "docs": {"Text editor": "hello there recorder"}}}, "notepad")
        res = await verify(wf, good)
        out = summarize(res, 1200)
        assert out["status"] == "PASSED" and out["passed"] == 2 and out["failed"] == 0, out
        assert "hello there recorder" in res[1]["evidence"]["text"], "the evidence is the real text, not a claim"

        # 4) break the expected value -> FAILED (a click/type succeeding is not proof)
        wf2 = build_workflow(events, "Notepad Text Entry Test")
        wf2["steps"][1]["expect"]["contains"] = "a different phrase that was never typed"
        res2 = await verify(wf2, good)
        out2 = summarize(res2, 1100)
        assert out2["status"] == "FAILED" and out2["failed"] == 1, out2
        assert res2[1]["status"] == "failed" and res2[0]["status"] == "passed"

        # 5) BLOCKED: Notepad never opened (precondition), text check fails honestly
        gone = FakeComputer({"notepad": {"title": "", "open": False, "docs": {}}}, "notepad")
        res3 = await verify(wf, gone)
        assert all(r["status"] == "failed" for r in res3) and summarize(res3, 10)["status"] == "FAILED"
        assert summarize([], 10, blocked_reason="Notepad isn't installed")["status"] == "BLOCKED"
        assert summarize(res, 10, cancelled=True)["status"] == "CANCELLED"

        # 5b) (2026-12-23) ten minutes of typing are one step and what came after them is kept (200 raw looks were the whole recording); a line
        # added to a document is that line, not the document typed anew; past MAX_STEPS it says how many are missing
        o = lambda app, at: {"kind": "open", "app": app, "name": app, "title": app, "at": at}  # noqa: E731
        long = [o("notepad", 0)] + [{"kind": "type", "app": "notepad", "name": "notepad", "field": "Text editor", "value": "Old report." + "x" * n,
                                     "before": "Old report." + "x" * (n - 1), "at": n} for n in range(1, 1200)] + [o("chrome", 1300)]
        lw = build_workflow(long, "long")
        assert [s["kind"] for s in lw["steps"]] == ["open", "type", "open"] and not lw.get("cut"), [s["kind"] for s in lw["steps"]]
        assert lw["steps"][1]["plan"]["args"]["text"] == lw["steps"][1]["expect"]["contains"] == "x" * 1199, "only what was added"
        kept = []
        for ev in long:
            join(kept, ev)
        assert len(kept) == 3, ("the document isn't kept twice a second", len(kept))
        many = build_workflow([o("ab"[n % 2], n) for n in range(MAX_STEPS + 5)], "many")
        assert len(many["steps"]) == MAX_STEPS and many["cut"] == 5, (len(many["steps"]), many.get("cut"))

        # 6) a step the owner unticked in the workspace (essential: false) is neither replayed nor checked, and the run says so
        wf3 = build_workflow(events, "Notepad Text Entry Test")
        wf3["steps"][1]["essential"] = False
        assert [p["action"] for p in plan_of(wf3)] == ["open"], "the unticked type step is left out of the replay"
        res4 = await verify(wf3, gone)
        assert [r["status"] for r in res4] == ["failed", "skipped"] and res4[1]["evidence"] == "left out of the replay", res4
        assert summarize(res4, 10)["skipped"] == 1

        # 6b) (2026-12-21, live) the first look and an app's own text when it comes to the front are where things start, not typing
        assert diff(None, {"app": "claude", "name": "claude", "title": "Claude", "at": 0, "docs": {"x": "claude-ui://bundle/main"}}) == []
        assert [e["kind"] for e in diff({"app": "claude", "name": "claude", "docs": {}},
                                        {"app": "notepad", "name": "notepad", "title": "N", "at": 1, "docs": {"Text editor": "the owner's tab"}})] == ["open"]

        # 6) secrets are never captured
        assert diff({"app": "chrome", "name": "chrome", "docs": {}},
                    {"app": "chrome", "name": "chrome", "docs": {}, "title": "x", "at": 1}) == []
        s_secret = await snapshot(FakeComputer({"vault": {"title": "Vault", "open": True, "docs": {"Password": "hunter2xyz"}}}, "vault"))
        assert s_secret["docs"] == {}, "a password field is never recorded"

        # 7) the live Recorder loop builds the same workflow from a moving FakeComputer
        rec_c = FakeComputer({"notepad": {"title": "Untitled - Notepad", "open": True, "docs": {"Text editor": ""}}}, "notepad")
        rec = Recorder(rec_c)
        rec.start("Live", loop=asyncio.get_event_loop())
        await asyncio.sleep(0.01)
        rec_c.state["notepad"]["docs"]["Text editor"] = "typed while recording"
        await asyncio.sleep(CAPTURE_EVERY_S + 0.1)
        wf_live = await rec.stop()
        assert any(s["kind"] == "type" and s["plan"]["args"]["text"] == "typed while recording" for s in wf_live["steps"]), wf_live

        # 8) the goal (2026-12-21): what the owner said to Monday while recording, without its name or the recorder's own commands
        assert goal_of(["Monday, open chrome and write hello", "stop recording and save it as Hello.", "open chrome and write hello"]) \
            == "open chrome and write hello"
        assert goal_of([]) is None and wf_live["goal"] is None, "no words, no goal"
        rec2 = Recorder(rec_c)
        rec2.start("Goal", loop=asyncio.get_event_loop())
        rec2.said += ["Monday, type hello in notepad", "stop recording"]
        rec2.waiting = ["TASK-1"]
        assert rec2.state()["waiting"] == ["TASK-1"], "the page says what Stop waits for"
        wf_goal = await rec2.stop()
        assert wf_goal["goal"] == "type hello in notepad" and rec2.state()["waiting"] == [], wf_goal

        # 9) the re-prompt after a failed replay: the goal, the failed check's expected and seen, what already holds left alone
        p = repair_prompt({**wf2, "goal": "type hello there recorder"}, res2, 1, 2)
        assert "repair 1 of 2" in p and "1 of its checks failed" in p and "in their words: type hello there recorder" in p, p
        assert "the text isn't there" in p and "Already true, leave them as they are: Open notepad" in p, p
        assert "in their words" not in repair_prompt(wf2, res2, 2, 2), "no goal recorded, none claimed"
        # 10) a repair that passed: the steps that passed stay, the failed one is swapped for what the repair did in its app
        chrome = build_workflow([{"kind": "open", "app": "chrome", "name": "chrome", "title": "New Tab", "at": 1}], "c")["steps"]
        new = adopt(wf, wf_live["steps"] + chrome, {2})
        assert [(s["index"], s["plan"]["action"], s["plan"]["args"].get("text")) for s in new] == \
            [(1, "open", None), (2, "type", "typed while recording")], ("kept open, swapped type, no second open, chrome dropped", new)
        assert new[0] is not wf["steps"][0] and wf["steps"][1]["plan"]["args"]["text"] == "hello there recorder", "the recording itself untouched"
        assert adopt(wf, chrome, {2}) is None, "nothing of the repair in the failed step's app: keep the recorded steps"
        assert adopt(wf, wf_live["steps"], set()) is None and adopt(wf, [], {2}) is None

        # 11) (2026-12-21, live) a repair typed into Notepad in the background, Chrome in front: Watch still sees Notepad, and adopt keeps it
        bg = FakeComputer({"notepad": {"title": "Untitled - Notepad", "open": True, "docs": {"Text editor": "goodbye"}},
                           "chrome": {"title": "New Tab", "open": True, "docs": {}}}, "chrome")
        cap = Recorder(Watch(bg, "notepad"))
        cap.start("Repair", loop=asyncio.get_event_loop())
        await asyncio.sleep(0.01)
        bg.state["notepad"]["docs"]["Text editor"] = "hello there recorder"
        await asyncio.sleep(CAPTURE_EVERY_S + 0.1)
        got = await cap.stop()
        assert [(s["kind"], s["plan"]["args"].get("text")) for s in got["steps"]] == [("open", None), ("type", "hello there recorder")], got
        assert [s["plan"]["args"].get("text") for s in adopt(wf2, got["steps"], {2})] == [None, "hello there recorder"], "the repair's way kept"

    asyncio.run(check())
    print("recorder self-check: OK")
