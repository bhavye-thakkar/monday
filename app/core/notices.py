"""What Monday tells the owner's phone (2026-12-22, the owner: "for everything a notification to my phone": the laptop online, a fix, a task, an
answer). Monday.emit shows every event to Notices.of, which makes at most one short notice of it, kept as a NOTICE event: the phone hears it live on
its stream, or asks later for what it missed (GET /remote/notices). Told by the PC, not worked out on the phone, so both ways say the same. No push
service: nothing goes through anyone else's server."""
import re
import sys
import time

from . import remind
from .bots import worth_notifying
from .chat import why_first
from .clips import looks_secret
from .notch import LOOP_NOTIFY, LOOP_TITLES, perm_words
from .router import without_password

TEST = "preflight"      # Monday.TEST: the preflight's own rows never reach the phone (remote.py)
AWAY_S = 300.0          # the PC off, asleep or without internet at least this long: "online" is news. A restart of Monday isn't
TITLE_MOST, TEXT_MOST = 90, 400
SETTLED_S = 120.0       # one of the owner's own sessions is told done when it has stayed so this long: a turn ends and goes on (2026-12-24: 38 of 91 repeats came within it)
AGAIN_S = 3600.0        # ...and the same request at most once in this long
ASKED = "You asked: "   # how watch.py's first line of a session begins
ENDS = {"TASK_COMPLETED": "Done", "TASK_FAILED": "Failed", "TASK_INTERRUPTED": "Interrupted"}
LOOPS = (*LOOP_NOTIFY, "fixed", "blocked-ship")  # the fix loop's steps worth a look; "sent back", "tests unclear" are its way there


def _cut(text, most):
    text = re.sub(r"\*\*|`|^#+\s*", "", str(text or ""), flags=re.M).strip()
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


def away_words(s):
    m = max(1, round(s / 60))
    return f"{m} min" if m < 60 else f"{m // 60} h {m % 60} min" if m < 48 * 60 else f"{m // 1440} days"


class Notices:
    def __init__(self, db):
        self.db, self.watched, self.net_out = db, {}, None  # {session key: its last state}; since when the PC has had no internet
        self.ended, self.told = {}, {}  # {session key: (since when it is done, its request, the notice)}; {(session key, request): when it was told}

    def of(self, typ, d, now=None):
        """An event -> {key, kind, title, text, task} or None. The key: a later notice of the same key takes the first one's place."""
        n = self._of(typ, d or {}, now or time.time())
        return self._shape(n) if n and (not remind.quiet_until(self.db, now) or n[1] == "ask" or self._still(d or {})) else None

    def _still(self, d):
        """While the owner wants no disturbance (remind.quiet_until), besides what waits for their OK: a reminder they set, and an answer to the phone itself."""
        meta = (d.get("message") or {}).get("meta") or {}
        asked = self.db.one("SELECT source, created_at FROM messages WHERE id=?", meta["reply_to"]) if meta.get("reply_to") else None
        return bool(meta.get("rings") or meta.get("to_phone")) or str((asked or {}).get("source") or "").startswith("phone")

    def woke(self, gap, now=None):
        """A tick, every 3 s: `gap` s after the last one (the laptop was asleep that long); a session that has stayed done is told now."""
        n = self._back(gap) or self._settled(now or time.time())
        return None if remind.quiet_until(self.db, now) else self._shape(n)

    def _settled(self, now):
        key = next((k for k, (since, _, _) in self.ended.items() if now - since >= SETTLED_S), None)
        if key is None:
            return None
        _, asked, n = self.ended.pop(key)
        self.told = {k: at for k, at in self.told.items() if now - at < AGAIN_S} | {(key, asked): now}
        return n

    @staticmethod
    def _shape(n):
        return n and {"key": str(n[0]), "kind": n[1], "title": _cut(n[2], TITLE_MOST), "text": _cut(n[3], TEXT_MOST), "task": n[4] if len(n) > 4 else None}

    @staticmethod
    def _back(away):
        """The PC is there again after `away` seconds (switched on, awake, its internet back) -> the notice, or None for a short gap."""
        return ("online", "online", "Your laptop is online", f"Monday is ready. It was away for {away_words(away)}.") if away >= AWAY_S else None

    def _of(self, typ, d, now):
        if typ in ENDS:
            t = d.get("task") or {}
            return None if not t.get("id") or t.get("source") == TEST or d.get("goes_on") else (
                t["id"], "task", f"{ENDS[typ]}: {t.get('title') or t.get('prompt') or t['id']}", why_first(t.get("error")) or t.get("result"), t["id"])
        if typ == "MESSAGE_CREATED":
            return self._message(d.get("message") or {})
        if typ == "PERMISSION_REQUIRED" and (d.get("permission") or {}).get("id"):
            return f"p{d['permission']['id']}", "ask", "Monday needs your OK", self._what(d["permission"])
        if typ == "AGENT_ASK" and (d.get("ask") or {}).get("id"):
            a = d["ask"]
            return f"a{a['id']}", "ask", f"{a.get('agent') or 'An agent'} needs your OK", f"It wants to {a.get('what') or 'act'}"
        if typ == "AGENT_ALERT" and d.get("text"):
            return f"alert:{d.get('key') or d['text'][:60]}", "agent", f"{d.get('agent') or 'An agent'} may need a look", d["text"]
        if typ == "AGENT_LOOP" and d.get("kind") in LOOPS and d.get("text"):
            return f"loop:{d.get('key')}", "fix" if d["kind"] == "fixed" else "agent", f"{LOOP_TITLES[d['kind']]}: {d.get('project') or d.get('agent') or 'your code'}", d["text"]
        if typ == "AGENT_WATCH":
            return self._sessions(d.get("sessions") or [], now)
        if typ == "UPDATE_AVAILABLE":
            return "update", "update", "Monday has an update", d.get("detail")
        if typ == "ROUTINE_RUN" and (d.get("run") or {}).get("status") == "failed":
            r = d["run"]
            return f"run:{r.get('id')}", "routine", f"Routine failed: {r.get('name') or r.get('title') or 'a routine'}", r.get("error")
        if typ == "SYSTEM_ONLINE":  # Monday started: the last sign of life before it says how long the PC was away
            last = (self.db.one("SELECT MAX(ts) AS t FROM events WHERE ts < ?", (d.get("started_at") or now) - 1) or {}).get("t")
            return self._back(now - last) if last else None
        if typ == "COMPONENTS":
            net = ((d.get("components") or {}).get("internet") or {}).get("status")
            if net == "offline":
                self.net_out = self.net_out or now
            elif net == "online" and self.net_out:
                away, self.net_out = now - self.net_out, None
                return self._back(away)
        return None

    def _message(self, m):
        """Monday's own words: what no one asked for here (news, a fix of its own, a reminder), any answer to the phone, and an answer asked for at
        the PC only when it took so long that the owner is elsewhere (bots.worth_notifying, the rule Windows' notifications follow). A task's card and
        its words are the task's notice; a follow-up on a task (how a fix of Monday's own code went) is one of its own."""
        meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
        kind, text = m.get("kind"), (m.get("text") or "").strip()
        if (m.get("role") != "monday" or kind not in ("text", "error", "options") or not text or m.get("source") == TEST or meta.get("quiet") or meta.get("notice") is False
                or meta.get("chatroom") or m.get("task_id") and not meta.get("followup")):
            return None
        asked = self.db.one("SELECT source, created_at FROM messages WHERE id=?", meta["reply_to"]) if meta.get("reply_to") else None
        if asked and not str(asked.get("source") or "").startswith("phone") and not meta.get("followup") and not meta.get("to_phone") and not worth_notifying(
                kind, asked.get("source") != "routine", False, (m.get("created_at") or 0) - (asked.get("created_at") or 0)):
            return None
        return f"m{m.get('id')}", "message", meta.get("bot") or "Monday", text, m.get("task_id")

    @staticmethod
    def _what(p):
        """What an approval is about: its title, and its detail's first line when that says more; never one that looks like a password or key."""
        words, line = perm_words(p), next((x.strip() for x in str(p.get("detail") or "").splitlines() if x.strip()), "")
        return words if not line or looks_secret(line) or without_password(line) != line or line.rstrip(".?").lower() in words.lower() else f"{words} {_cut(line, 200)}"

    def _sessions(self, sessions, now):
        """One of the owner's own Claude Code, Codex, … sessions the PC watches went from working to done: kept until it has stayed so (_settled). The first sight of one tells nothing."""
        was, self.watched = self.watched, {s.get("key"): s.get("state") for s in sessions}
        self.ended = {k: v for k, v in self.ended.items() if self.watched.get(k) == "done"}  # (at work again, or gone)
        for s in sessions:
            k, lines = s.get("key"), s.get("lines") or []
            asked = next((x for x in lines if x.startswith(ASKED)), "")
            if s.get("state") == "done" and (k in self.ended or was.get(k) == "working") and now - self.told.get((k, asked), 0) >= AGAIN_S:
                self.ended[k] = (self.ended[k][0] if k in self.ended else now, asked, (
                    f"watch:{k}", "agent", f"{s.get('name') or s.get('agent') or 'An agent'} is done", next((x for x in lines if not x.startswith(ASKED)), "") or s.get("title")))
        return None


def _selfcheck():
    rows = {1: {"source": "phone:Test", "created_at": 100.0}, 2: {"source": "desktop", "created_at": 100.0}, 3: {"source": "routine", "created_at": 100.0}, "last": 1000.0}

    class DB:
        def one(self, q, *a):
            return {"t": rows["last"]} if "MAX(ts)" in q else rows.get(a[0])

        def setting(self, key, default=None):
            return rows.get(key, default)
    n = Notices(DB())
    say = lambda typ, d, now=None: (lambda r: r and (r["key"], r["kind"], r["title"], r["text"]))(n.of(typ, d, now))  # noqa: E731
    msg = lambda **k: {"message": {"id": 9, "role": "monday", "kind": "text", "text": "It is **9**.", "created_at": 103.0, **k}}  # noqa: E731
    for typ, d, want in (
            ("TASK_COMPLETED", {"task": {"id": "T1", "title": "Make it", "result": "Saved."}}, ("T1", "task", "Done: Make it", "Saved.")),
            ("TASK_FAILED", {"task": {"id": "T1", "title": "Make it", "error": "No."}}, ("T1", "task", "Failed: Make it", "No.")),
            ("TASK_FAILED", {"task": {"id": "T1", "title": "Make it", "result": "Done.", "error": "The screen doesn't show it."}},  # (the agent's word isn't the news)
             ("T1", "task", "Failed: Make it", "The screen doesn't show it.")),
            ("TASK_FAILED", {"goes_on": True, "task": {"id": "T1", "title": "Make it", "error": "Its AI dropped."}}, None),  # (it carries on by itself)
            ("TASK_COMPLETED", {"task": {"id": "T1", "title": "READY", "source": TEST}}, None),
            ("MESSAGE_CREATED", msg(meta={"reply_to": 1}), ("m9", "message", "Monday", "It is 9.")),          # asked from the phone: always
            ("MESSAGE_CREATED", msg(meta={"reply_to": 3}), ("m9", "message", "Monday", "It is 9.")),          # a waiting command's answer ("every day at 8 tell me …"): nobody sits there for it
            ("MESSAGE_CREATED", msg(meta={"reply_to": 3, "quiet": True}), None),
            ("MESSAGE_CREATED", msg(meta={"reply_to": 2}), None),                                              # asked here, answered at once
            ("MESSAGE_CREATED", msg(meta={"reply_to": 2}, created_at=130.0), ("m9", "message", "Monday", "It is 9.")),  # …30 s later
            ("MESSAGE_CREATED", msg(meta={"bot": "News"}), ("m9", "message", "News", "It is 9.")),             # asked by no one
            ("MESSAGE_CREATED", msg(role="user"), None), ("MESSAGE_CREATED", msg(meta={"quiet": True}), None), ("MESSAGE_CREATED", msg(meta={"notice": False}), None),
            ("MESSAGE_CREATED", msg(task_id="T1"), None),                                                       # the task's own notice says it
            ("MESSAGE_CREATED", msg(task_id="T1", meta={"followup": True}), ("m9", "message", "Monday", "It is 9.")),  # a fix of Monday's own code
            ("AGENT_LOOP", {"kind": "fixed", "text": "Tests pass.", "project": "shop", "key": "k"}, ("loop:k", "fix", "Fixed: shop", "Tests pass.")),
            ("AGENT_LOOP", {"kind": "retry", "text": "Again."}, None),
            ("PERMISSION_REQUIRED", {"permission": {"id": 4, "title": "Hermes wants to delete a file."}}, ("p4", "ask", "Monday needs your OK", "Allow Hermes to delete a file?")),
            ("TASK_STEP", {"step": {}}, None), ("NOTICE", {}, None)):
        assert say(typ, d) == want, (typ, d, say(typ, d))
    assert say("SYSTEM_ONLINE", {"started_at": 1040.0}, 1041.0) is None, "Monday restarted: no news"
    assert say("SYSTEM_ONLINE", {"started_at": 8200.0}, 8200.0) == ("online", "online", "Your laptop is online", "Monday is ready. It was away for 2 h 0 min.")
    net = lambda s, now: say("COMPONENTS", {"components": {"internet": {"status": s}}}, now)  # noqa: E731
    assert net("offline", 10) is None and net("offline", 20) is None and net("online", 100) is None, "a blip"
    assert net("offline", 200) is None and net("online", 200 + 900)[3].endswith("15 min.") and net("online", 1200) is None, "back after 15 minutes, told once"
    assert n.woke(4) is None and n.woke(7200)["title"] == "Your laptop is online"
    tick = lambda at: (lambda r: r and (r["key"], r["kind"], r["title"], r["text"]))(n.woke(3, at))  # noqa: E731
    see = lambda state, at, asked="fix the login", did="All pass": say("AGENT_WATCH", {"sessions": [{"key": "s", "name": "Fix login", "state": state, "lines": [f"You asked: {asked}", did]}]}, at) or tick(at)  # noqa: E731
    assert see("done", 1e4) is None and tick(1e4 + 500) is None, "the first sight of one tells nothing"
    assert see("working", 2e4) is None and see("done", 2e4 + 10, did="Half") is None and see("working", 2e4 + 60) is None and tick(2e4 + 200) is None, "its turn ended and went on: not done"
    assert see("done", 2e4 + 300) is None and see("done", 2e4 + 350, did="All 3 pass") is None and tick(2e4 + 419) is None, "not before it has stayed so"
    assert tick(2e4 + 421) == ("watch:s", "agent", "Fix login is done", "All 3 pass") and tick(2e4 + 424) is None, "what it did, not what was asked; once"
    assert see("working", 2e4 + 500) is None and see("done", 2e4 + 510) is None and tick(2e4 + 700) is None, "the same request isn't told again"
    assert see("working", 2e4 + 800, "now the logout") is None and see("done", 2e4 + 810, "now the logout") is None and tick(2e4 + 940), "another one is"
    ok = lambda detail: say("PERMISSION_REQUIRED", {"permission": {"id": 5, "title": "Monday's agent wants to do something Jev flagged.", "detail": detail}})[3]  # noqa: E731
    assert ok("Delete the folder old\nmore") == "Allow Monday's agent to do something Jev flagged? Delete the folder old" and ok("") == ok("sk-abcdefghijklmnopqrstuvwxyz123456") == "Allow Monday's agent to do something Jev flagged?"
    assert "Lamp3" not in ok("unlock my pc with Kite7-Lamp3"), ok("unlock my pc with Kite7-Lamp3")
    long = n.of("TASK_FAILED", {"task": {"id": "T", "title": "x" * 300, "error": "y" * 900}})
    assert len(long["title"]) == TITLE_MOST and len(long["text"]) == TEXT_MOST
    rows["quiet_until"] = 500.0  # no disturbance until then (2026-12-24)
    done_, ok_ = ("TASK_COMPLETED", {"task": {"id": "T1", "title": "Make it", "result": "Saved."}}), ("PERMISSION_REQUIRED", {"permission": {"id": 4, "action": "x"}})
    assert say(*done_, 400.0) is None and say(*done_, 501.0) and say(*ok_, 400.0)[1] == "ask", "held back, over by itself, and an OK still asked for"
    assert say("MESSAGE_CREATED", msg(meta={"to_phone": True}), 400.0), "sent to the phone on purpose"
    assert say("MESSAGE_CREATED", msg(meta={"reply_to": 1}), 400.0) and say("MESSAGE_CREATED", msg(meta={"rings": True}), 400.0) and not say("MESSAGE_CREATED", msg(meta={}), 400.0)
    del rows["quiet_until"]
    print("notices self-check: OK")


if __name__ == "__main__":
    sys.exit(_selfcheck())
