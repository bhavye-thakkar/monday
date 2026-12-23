"""Everyone at work on this PC, for the office (core/qtoffice.py; docs/adr/0062): the owner's coding agents from their own logs with the helpers they
started, Monday's tasks, the bots, and what waits for the owner. Real states only; nothing is stored and nothing is asked of an AI.

    python -m core.crew     self-check
"""
import json
import os
from pathlib import Path

PEOPLE_MAX, HELPERS_MAX, HELPER_LOGS, DONE_S = 12, 3, 24, 600  # desks; helpers beside one; their logs looked at; an ended task keeps its desk this long
ORDER = ("asks", "working", "failed", "done", "quiet")
_ENDED = {"COMPLETED": "done", "FAILED": "failed", "INTERRUPTED": "failed"}


def helpers(key, s, cache, now):
    """The helper agents a session started that work now, or ended a moment ago -> (at most HELPERS_MAX, how many more). Claude Code keeps a log of
    each beside its own, a workflow's too; without those, the ones its log names (watch.helpers). cache: the caller's own, pruned here."""
    from . import watch
    base, logs, out = Path(key).with_suffix("") / "subagents", [], []
    try:
        for d in (base, *(x for x in (base / "workflows").glob("*") if x.is_dir())) if base.is_dir() else ():
            with os.scandir(d) as files:
                logs += [(f.stat().st_mtime, f.path) for f in files if f.name.startswith("agent-") and f.name.endswith(".jsonl")]
    except OSError:
        pass
    fresh = sorted((x for x in logs if now - x[0] <= watch.ACTIVE_S + watch.HELPERS_S), reverse=True)[:HELPER_LOGS]
    for mtime, p in fresh:
        try:
            meta = json.loads(Path(p).with_suffix(".meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
        try:
            h = watch.summary(p, cache, "Claude Code")
        except (OSError, ValueError):
            continue
        st = "done" if meta.get("finished") is True else watch.state(h, mtime, now)
        who = str(meta.get("agentType") or "Helper")
        out.append({"key": p, "who": "Helper" if who == "workflow-subagent" else who[:40], "what": watch._cut(str(meta.get("description") or h.get("asked") or ""), 60),
                    "step": watch.now_line({"summary": h, "state": st}), "state": "done" if st == "done" else "working"})
    for x in [x for x in cache if str(x).startswith(str(base)) and x not in {p for _m, p in fresh}]:
        del cache[x]
    if not fresh:
        out = [{"key": f"{key}#{i}", "who": x.get("who") or "Helper", "what": watch._cut(x["label"] or "", 60), "step": "",
                "state": "working" if x["ok"] is None else "done" if x["ok"] else "failed"} for i, x in enumerate(watch.helpers(s, now))]
    out.sort(key=lambda h: h["state"] != "working")
    return out[:HELPERS_MAX], max(0, len(out) - HELPERS_MAX)


def _person(key, kind, name, agent, state, **more):
    return {"key": key, "kind": kind, "name": name, "agent": agent, "state": state, "project": None, "title": None, "step": "", "asked": None, "said": None, "since": None,
            "done_at": None, "took": None, "why": None, "plan": None, "helpers": [], "more_helpers": 0, "asks": [], "perms": [], "task": None, "bot": None, "look": None, **more}


def feed(items, tasks, roster, asks, perms, now, name="Monday", helping=lambda it: ([], 0)):
    """items: watch.scan's; tasks: Monday's running and lately ended ones; roster: its bots with their status; asks: the agents' requests as AGENT_ASK sent
    them, each with its log; perms: Monday's own PENDING permissions -> {"people": the neediest first, "more", "asks", "perms", "now"}."""
    from . import watch
    people, bots = [], {}
    kept = {str((t.get("route") or {}).get("acp_session") or "") for t in tasks} - {""}  # (Monday's own coding task is one person, not its log's too)
    for it in items:
        s, st = it["summary"], it["state"]
        if any(k in str(it["key"]) for k in kept):
            continue
        end = watch.ended(it) if st == "done" else None
        plan = watch.plan_rows(s) if st == "working" else []
        hs, more = helping(it) if st == "working" else ([], 0)
        people.append(_person(it["key"], "session", s.get("agent") or "An agent", s.get("agent"), {"working": "working", "done": "failed" if end == "failed" else "done"}.get(st, "quiet"),
                              project=s.get("project"), title=s.get("name"), step=watch.now_line(it)[:160], asked=watch._cut(s.get("asked") or "", 160) or None,
                              said=watch._cut(s.get("said") or "", 200) if st == "done" else None, since=s.get("started") if st == "working" else it["mtime"], done_at=s.get("done_at"),
                              took=s.get("took"), why=watch.why_stopped(s) if end == "failed" else None, helpers=hs, more_helpers=more,
                              plan={"done": sum(r["status"] in ("completed", "done") for r in plan), "total": len(plan)} if plan else None))
    for b in roster:
        if b.get("hidden"):
            continue
        st = (b.get("status") or {}).get("state")
        bots[b["name"].lower()] = p = _person(f"bot:{b['name']}", "bot", b["name"], None, "asks" if st == "waiting" else "working" if st in ("working", "reviewing") else "quiet",
                                              title=b.get("role"), bot=b["name"], look=b.get("look"), step="Answering" if st == "working" else "")
        people.append(p)
    for t in tasks:
        st, bot = t["status"], bots.get(str((t.get("route") or {}).get("bot") or "").lower())
        if st == "CANCELLED" or (st in _ENDED and now - (t.get("finished_at") or 0) > DONE_S) or t.get("source") == "preflight":
            continue
        facts = dict(state=_ENDED.get(st) or ("asks" if st.startswith("WAITING_FOR") else "working"), project=t.get("project"), title=t.get("title"), task=t["id"],
                     step=str(t.get("current_action") or "")[:160] if st not in _ENDED else "", since=t.get("started_at") or t.get("created_at"), done_at=t.get("finished_at"),
                     took=(t["finished_at"] - t["started_at"]) if t.get("finished_at") and t.get("started_at") else None,
                     why=(str(t.get("error") or "").splitlines() or [None])[0] if st in ("FAILED", "INTERRUPTED") else None)
        if bot is None:
            people.append(_person(f"task:{t['id']}", "task", name, t.get("agent"), **facts))
        elif bot["task"] is None or ORDER.index(facts["state"]) < ORDER.index(bot["state"]):  # (its neediest task)
            bot.update({**facts, "title": t.get("title") or bot["title"]})
    for a in asks:
        log = a.get("key") or a.get("log")
        same = [p for p in people if p["kind"] == "session" and p["agent"] == a["agent"] and p["project"] == a.get("project")]
        p = next((p for p in people if (log and p["key"] == log) or (a.get("task") and p["task"] == a["task"])), None) or (same[0] if len(same) == 1 else None)
        if p is None:  # nobody it can be told to belong to: a desk of its own, never lost
            people.append(p := _person(f"ask:{a['agent']}:{a.get('project')}", "ask", a["agent"], a["agent"], "asks", project=a.get("project"), since=a.get("at")))
        p.update(state="asks", step=f"Wants to {a['what']}"[:160])
        p["asks"].append(a["id"])
    for q in perms:
        for p in people:
            if q.get("task_id") and p["task"] == q["task_id"]:
                p.update(state="asks", step=f"Wants to: {q['title']}"[:160])
                p["perms"].append(q["id"])
    people.sort(key=lambda p: (ORDER.index(p["state"]), -(p["done_at"] or p["since"] or 0)))
    return {"now": now, "people": people[:PEOPLE_MAX], "more": max(0, len(people) - PEOPLE_MAX), "asks": [a["view"] for a in asks if a.get("view")], "perms": list(perms)}


def _selfcheck():
    import tempfile
    from . import watch
    now = 1.79e9

    def item(key, state="working", **s):
        return {"key": key, "state": state, "mtime": now - 5, "summary": {**watch._new("Claude Code"), "project": "monday", "asked": "Fix it", "started": now - 60, "done_at": now - 9 if state == "done" else None, **s}}
    step = {"kind": "EDIT", "label": "billing.ts", "ok": None, "at": now - 3, "took": None}
    task = {"id": "T1", "status": "RUNNING", "title": "Find GPUs", "agent": "computer", "route": {}, "current_action": "Reading a page", "created_at": now - 30}
    bot = {"name": "Scout", "role": "researcher", "look": {"kind": "maus"}, "status": {"state": "idle"}}
    ask = {"id": "a1", "agent": "Claude Code", "what": "run npm test", "project": "monday", "log": "s1", "view": {"id": "a1"}}
    got = feed([item("s1", steps=[step]), item("s2", "done", took=134), item("s3", "idle")], [task, {**task, "id": "T2", "route": {"bot": "scout"}},
               {**task, "id": "T3", "source": "preflight"}, {**task, "id": "T4", "status": "FAILED", "error": "No net\nmore", "finished_at": now - 10}, {**task, "id": "T5", "status": "COMPLETED", "finished_at": now - 9999}],
               [bot, {**bot, "name": "Pixel", "hidden": True}], [ask], [], now)
    by = {p["key"]: p for p in got["people"]}
    assert set(by) == {"s1", "s2", "s3", "task:T1", "bot:Scout", "task:T4"}, set(by)
    assert by["s1"]["state"] == "asks" and by["s1"]["asks"] == ["a1"] and by["s1"]["step"] == "Wants to run npm test" and got["people"][0]["key"] == "s1" and got["asks"] == [{"id": "a1"}]
    assert (by["s2"]["state"], by["s2"]["took"], by["s3"]["state"], by["s3"]["step"]) == ("done", 134, "quiet", ""), "a quiet one never shows a step as now"
    assert by["bot:Scout"]["state"] == "working" and by["bot:Scout"]["task"] == "T2" and by["bot:Scout"]["step"] == "Reading a page", "a bot's task is the bot's, once"
    assert by["task:T4"]["state"] == "failed" and by["task:T4"]["why"] == "No net"
    one = feed([item("s1", steps=[step])], [], [], [], [], now)["people"][0]
    assert one["step"] == "Editing billing.ts", one["step"]
    lost = lambda a, items: next(p for p in feed(items, [], [], [a], [], now)["people"] if p["asks"])  # noqa: E731
    assert lost({**ask, "log": None}, [item("s1")])["key"] == "s1", "no log: the only session of that agent there"
    assert lost({**ask, "log": None}, [item("s1"), item("s2")])["kind"] == "ask", "two could be it: a desk of its own, never a guess"
    assert feed([], [task], [], [], [{"id": 7, "task_id": "T1", "title": "Send it"}], now)["people"][0]["perms"] == [7]
    assert feed([item("x/abc123.jsonl")], [{**task, "route": {"acp_session": "abc123"}}], [], [], [], now)["people"][0]["kind"] == "task", "Monday's own coding task isn't there twice"
    full = feed([item(f"s{i}") for i in range(14)], [], [], [], [], now)
    assert len(full["people"]) == 12 and full["more"] == 2
    with tempfile.TemporaryDirectory() as td:
        t, log = Path(td), str(Path(td) / "s.jsonl")
        d = t / "s" / "subagents" / "workflows" / "wf_x"
        d.mkdir(parents=True)
        real, cache = os.path.getmtime(td), {}
        line = json.dumps({"type": "user", "message": {"role": "user", "content": "Look for the bug"}, "timestamp": "2026-12-23T10:00:00Z"}) + "\n"
        for n, meta in (("1", '{"agentType": "workflow-subagent", "description": "find:bug"}'), ("2", '{"agentType": "Explore", "finished": true}'), ("3", "{broken"), ("4", "{}"), ("5", "{}")):
            (d / f"agent-{n}.jsonl").write_text(line, encoding="utf-8")
            (d / f"agent-{n}.meta.json").write_text(meta, encoding="utf-8")
        os.utime(d / "agent-5.jsonl", (real - 9999, real - 9999))
        hs, more = helpers(log, watch._new("Claude Code"), cache, real)
        assert len(hs) == 3 and more == 1 and all(h["state"] == "working" for h in hs) and ("Helper", "find:bug") in {(h["who"], h["what"]) for h in hs}, hs
        assert len(cache) == 4 and helpers(str(t / "none.jsonl"), {**watch._new("Claude Code"), "steps": [{"kind": "AGENT", "label": "review", "who": "Plan", "ok": None, "at": now, "took": None}]}, {}, now)[0][0]["who"] == "Plan"
        assert helpers(log, watch._new("Claude Code"), cache, real + 9999) == ([], 0) and not cache, "old ones go, from the cache too"
    print("crew self-check: OK")


if __name__ == "__main__":
    _selfcheck()
