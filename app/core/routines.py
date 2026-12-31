"""Routines (2026-10-17, after OpenMausBot's server/routines.ts, MIT, THIRD_PARTY_NOTICES.md): one of the owner's bots does something on a
schedule. A routine is a prompt for a bot, once at a date and time or every day at a time on chosen weekdays, with how long it usually takes
(for the week's calendar). When it comes due its run is queued; a run starts when that bot isn't already on a routine, as an ordinary request
in the bot's name (Monday.command: Jev and the rules decide, approvals as for anything typed), and its receipt follows how that request
went: working, waiting on the owner's OK, done, failed, cancelled. A run Monday was off for by more than CATCH_UP_S is a "missed" receipt,
never run late. Kept in data/routines.json; a run still going when Monday stopped is told as failed after a restart.

    python -m core.routines     self-check (no Monday, no bot: a made-up clock)
"""
import calendar
import json
import re
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

CATCH_UP_S = 12 * 3600   # due longer ago than this when Monday next looks (it was off): missed, not run late
MAX_RUNS = 500           # receipts kept
COPIES = 7               # days' copies of the file kept (copy_day)
TICK_S = 10.0            # how often Monday looks for a routine that's due
ALL_DAYS = [0, 1, 2, 3, 4, 5, 6]  # weekdays as OpenMausBot counts them: 0 is Sunday
DAY_NAMES = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
ACTIVE = ("running", "waiting")
WRONG = ("failed", "missed")  # how a run ends that needs the owner to look


def _days(days):
    out = sorted({d for d in days if isinstance(d, int) and 0 <= d <= 6}) if isinstance(days, (list, tuple)) else []
    return out or list(ALL_DAYS)


def clean_schedule(s):
    """{"type": "once", "at": epoch s} or {"type": "daily", "time": "HH:MM", "weekdays": [0..6]}; ValueError otherwise."""
    s = s if isinstance(s, dict) else {}
    if s.get("type") == "once":
        try:
            return {"type": "once", "at": float(s["at"])}
        except (KeyError, TypeError, ValueError):
            raise ValueError("Choose a valid date and time")
    if s.get("type") == "daily":
        t = str(s.get("time") or "")
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
            raise ValueError("Time must be HH:MM")
        return {"type": "daily", "time": t, "weekdays": _days(s.get("weekdays"))}
    raise ValueError("Choose once or every day")


def next_occurrence(s, after):
    """The next time on this computer's clock strictly after `after` (epoch s), or None (a single time already past)."""
    if s["type"] == "once":
        return s["at"] if s["at"] > after else None
    if s["type"] == "every":  # (a reminder's only, core/remind.py: "every 2 hours", with `until` (epoch s) "… until 8 pm", with `from` and `to` "every hour from 9 to 5")
        if not s.get("from"):
            at = after + s["seconds"]
            return None if s.get("until") and at > s["until"] else at
        for k in range(2):
            first, last = (datetime.fromtimestamp(after).replace(hour=int(x[:2]), minute=int(x[3:]), second=0, microsecond=0) + timedelta(days=k) for x in (s["from"], s["to"]))
            n = max(0, (after - first.timestamp()) // s["seconds"] + 1)
            if (at := first.timestamp() + n * s["seconds"]) <= last.timestamp():
                return at
        return None
    hour, minute = map(int, s["time"].split(":"))
    if s["type"] == "monthly":  # (a reminder's only: "every month on the 5th", with `month` "every year on 3 march"; a month too short for the day: its last one)
        base = datetime.fromtimestamp(after)
        for k in range(13):
            y, mo = base.year + (base.month - 1 + k) // 12, (base.month - 1 + k) % 12 + 1
            d = datetime(y, mo, min(s["day"], calendar.monthrange(y, mo)[1]), hour, minute)
            if s.get("month") in (None, mo) and d.timestamp() > after:
                return d.timestamp()
        return None
    days, base = set(_days(s.get("weekdays"))), datetime.fromtimestamp(after)
    for offset in range(9):
        d = (base + timedelta(days=offset)).replace(hour=hour, minute=minute, second=0, microsecond=0)
        if d.timestamp() > after and (d.weekday() + 1) % 7 in days:
            return d.timestamp()
    return None


def schedule_words(s):
    """"Every day at 08:30", "Weekdays at 08:30", "Mon, Wed at 18:00", "Once, Tue 21 Oct 09:00"."""
    if s["type"] == "once":
        return "Once, " + time.strftime("%a %d %b %H:%M", time.localtime(s["at"]))
    if s["type"] == "every":
        n, unit = (s["seconds"] // 3600, "hour") if s["seconds"] % 3600 == 0 else (s["seconds"] // 60, "minute")
        return (f"Every {unit}" if n == 1 else f"Every {n} {unit}s") + (f" from {s['from']} to {s['to']}" if s.get("from") else f" until {time.strftime('%H:%M', time.localtime(s['until']))}" if s.get("until") else "")
    if s["type"] == "monthly":
        n = s["day"]
        nth = "last day" if n == 31 else f"{n}{'th' if 10 < n < 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"
        return (f"Every year on {n} {calendar.month_name[s['month']]}" if s.get("month") else f"Every month on the {nth}") + f" at {s['time']}"
    days = _days(s.get("weekdays"))
    when = "Every day" if days == ALL_DAYS else "Weekdays" if days == [1, 2, 3, 4, 5] else "Weekends" if days == [0, 6] else \
        ", ".join(DAY_NAMES[d] for d in days)
    return f"{when} at {s['time']}"


def clean(d):
    """A routine as the owner wrote it, checked: name, prompt, bot, enabled, schedule, minutes (15 to 240, for the calendar)."""
    name, prompt, bot = str(d.get("name") or "").strip()[:80], str(d.get("prompt") or "").strip()[:20000], str(d.get("bot") or "").strip()
    if not name:
        raise ValueError("Give the routine a name")
    if not prompt:
        raise ValueError("Tell the bot what to do")
    if not bot:
        raise ValueError("Choose a bot")
    try:
        minutes = round(float(d.get("minutes") or 30))
    except (TypeError, ValueError):
        minutes = 30
    return {"name": name, "prompt": prompt, "bot": bot, "enabled": d.get("enabled") is not False, "schedule": clean_schedule(d.get("schedule")),
            "minutes": min(240, max(15, minutes))}


class Routines:
    """The routines and their runs (receipts). Pure bookkeeping: Monday's loop asks what's due (due), what can start (startable), and tells
    it what happened (started, task, waiting, finished)."""

    def __init__(self, path, now=time.time):
        self.path, self.now = Path(path), now
        disk, self.lost = self._read()  # lost: the file couldn't be read, and what was done about it, in words (Core tells the owner)
        self.routines, self.runs = list(disk.get("routines") or []), list(disk.get("runs") or [])
        lost = [r for r in self.runs if r["status"] in ACTIVE + ("queued",)]
        for r in lost:  # Monday stopped while these were going: nothing of this process still runs them
            r.update(status="failed", finished_at=self.now(), error="Monday restarted while this routine was running" if r["status"] != "queued"
                     else "Monday restarted before this run started")
        if lost:
            self.save()

    def _read(self):
        """-> (what the file holds, None), or ({} or the newest day's copy, what happened). Only a file that isn't there is "no routines":
        one that can't be read is kept under another name (2026-12-23: it was taken for empty, and the next save wrote over it)."""
        for wait in (0.2, 0.5, 1, 2, None):
            try:
                return json.loads(self.path.read_text(encoding="utf-8")), None
            except FileNotFoundError:
                return {}, None
            except OSError:  # (held by a scanner for a moment)
                if wait:
                    time.sleep(wait)
            except ValueError:
                break
        bad = self.path.with_name(f"{self.path.stem}.bad-{time.strftime('%Y%m%d-%H%M%S')}.json")
        try:
            self.path.replace(bad)
        except OSError:
            bad = self.path
        for copy in sorted((self.path.parent / "backups").glob(f"{self.path.stem}-????-??-??.json"), reverse=True):
            try:
                return json.loads(copy.read_text(encoding="utf-8")), (f"The list of your routines couldn't be read, so I went back to my copy of "
                                                                      f"{copy.stem[-10:]}. The damaged file is kept: {bad}.")
            except (OSError, ValueError):
                continue
        return {}, f"The list of your routines couldn't be read, and I have no copy of it, so there are none now. The file is kept: {bad}."

    def copy_day(self, day=None):
        """The file's copy of the day beside the database's (backups/routines-<day>.json), once a day, the newest COPIES kept. -> made one?"""
        folder = self.path.parent / "backups"
        dest = folder / f"{self.path.stem}-{day or time.strftime('%Y-%m-%d')}.json"
        if dest.exists() or not self.path.exists():
            return False
        folder.mkdir(exist_ok=True)
        dest.write_text(json.dumps({"version": 1, "routines": self.routines, "runs": self.runs}, ensure_ascii=False), encoding="utf-8")
        for old in sorted(folder.glob(f"{self.path.stem}-????-??-??.json"))[:-COPIES]:
            old.unlink(missing_ok=True)
        return True

    def save(self):
        del self.runs[:-MAX_RUNS]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": 1, "routines": self.routines, "runs": self.runs}, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def get(self, rid):
        return next((r for r in self.routines if r["id"] == rid), None)

    def _first(self, s, now):
        return max(s["at"], now) if s["type"] == "once" else next_occurrence(s, now)

    def create(self, d):
        c, at = clean(d), self.now()
        r = {"id": uuid.uuid4().hex[:10], **c, "next_at": self._first(c["schedule"], at) if c["enabled"] else None, "created_at": at, "updated_at": at}
        self.routines.insert(0, r)
        self.save()
        return r

    def update(self, rid, patch):
        r = self.get(rid)
        if not r:
            return None
        c = clean({**{k: r[k] for k in ("name", "prompt", "bot", "enabled", "schedule", "minutes")}, **{k: v for k, v in patch.items() if v is not None}})
        r.update(c, next_at=self._first(c["schedule"], self.now()) if c["enabled"] else None, updated_at=self.now())
        if not c["enabled"]:
            self.cancel_queued(rid, "The routine was paused before this run started")
        self.save()
        return r

    def cancel_queued(self, rid, why):
        """What waits its turn for this routine (or webhook, "hook:<id>") never starts."""
        for run in self.runs:
            if run["routine"] == rid and run["status"] == "queued":
                run.update(status="cancelled", finished_at=self.now(), error=why)
        self.save()

    def queue_hook(self, h, files=()):
        """A webhook's delivery as a run (core/webhooks.py), queued behind its bot's others; its files are what was posted."""
        run = self._run({"id": f"hook:{h['id']}", "name": h["name"], "prompt": h["prompt"], "bot": h.get("bot") or "", "minutes": 15}, self.now(), False)
        run.update(hook=h["id"], files=list(files))
        self.save()
        return run

    def pending(self, rid):
        return sum(1 for r in self.runs if r["routine"] == rid and r["status"] in ACTIVE + ("queued",))

    def attention(self):
        """The runs that went wrong and still matter (2026-12-20), newest first: failed or missed, not marked seen, and nothing of the same
        routine done since. A deleted routine's are history."""
        here, done = {r["id"] for r in self.routines}, {}
        for r in self.runs:
            if r["status"] == "completed":
                done[r["routine"]] = max(done.get(r["routine"], 0), r["scheduled_for"])
        return [r for r in reversed(self.runs) if r["status"] in WRONG and not r.get("seen") and r["scheduled_for"] > done.get(r["routine"], 0)
                and (r["routine"] in here or r.get("hook"))]

    def seen(self, run_id):
        """The owner looked at a run that went wrong: it and the same routine's earlier ones ask for nothing more."""
        run = self.find(run_id)
        if not run or run["status"] not in WRONG:
            return None
        for r in self.runs:
            if r["routine"] == run["routine"] and r["status"] in WRONG and r["scheduled_for"] <= run["scheduled_for"]:
                r["seen"] = True
        self.save()
        return run

    def pause_bot(self, bot):
        """The bot is gone (deleted): each of its routines still on is paused (its queued runs cancelled), so none comes due for no one.
        -> the routines paused. (2026-12-05: they stayed on and failed at every time, after OpenMausBot's delete.)"""
        mine = [r for r in self.routines if r["bot"].lower() == (bot or "").strip().lower() and r["enabled"]]
        return [self.update(r["id"], {"enabled": False}) for r in mine]

    def remove(self, rid):
        r = self.get(rid)
        if not r:
            return False
        self.routines.remove(r)
        self.cancel_queued(rid, "The routine was deleted before this run started")
        return True

    def _run(self, r, scheduled, manual):
        run = {"id": uuid.uuid4().hex[:10], "routine": r["id"], "name": r["name"], "prompt": r["prompt"], "bot": r["bot"], "minutes": r["minutes"],
               "scheduled_for": scheduled, "status": "queued", "manual": manual, "created_at": self.now(), "message_id": None, "task_id": None,
               "started_at": None, "finished_at": None, "output": None, "error": None}
        self.runs.append(run)
        return run

    def run_now(self, rid):
        r = self.get(rid)
        if not r:
            return None
        run = self._run(r, self.now(), True)
        self.save()
        return run

    def due(self, now=None):
        """The routines whose time has come: a queued run each (or a missed receipt, when Monday was off past CATCH_UP_S), their next time
        set; a single time is then off. -> the new runs."""
        now, out = now or self.now(), []
        for r in self.routines:
            if not r["enabled"] or r.get("next_at") is None or r["next_at"] > now:
                continue
            run = self._run(r, r["next_at"], False)
            if now - r["next_at"] > CATCH_UP_S:
                run.update(status="missed", finished_at=now, error="Monday wasn't running for more than 12 hours after its time")
            out.append(run)
            once = r["schedule"]["type"] == "once"
            r.update(next_at=None if once else next_occurrence(r["schedule"], max(now, r["next_at"])), enabled=r["enabled"] and not once, updated_at=now)
        if out:
            self.save()
        return out

    def startable(self, busy=lambda bot: False):
        """Queued runs that can start now, oldest first: one at a time per bot (a run of its already going, or the bot busy, waits)."""
        going = {r["bot"].lower() for r in self.runs if r["status"] in ACTIVE}
        out = []
        for run in sorted((r for r in self.runs if r["status"] == "queued"), key=lambda r: r["scheduled_for"]):
            if run["bot"].lower() not in going and not busy(run["bot"]):
                going.add(run["bot"].lower())
                out.append(run)
        return out

    def find(self, rid):
        return next((r for r in self.runs if r["id"] == rid), None)

    def started(self, rid, message_id):
        run = self.find(rid)
        if run:
            run.update(status="running", started_at=self.now(), message_id=message_id)
            self.save()
        return run

    def by_message(self, message_id):
        return next((r for r in self.runs if r["status"] in ACTIVE and r.get("message_id") == message_id), None) if message_id else None

    def by_task(self, task_id):
        return next((r for r in self.runs if r["status"] in ACTIVE and r.get("task_id") == task_id), None) if task_id else None

    def tasked(self, run, task_id):
        run["task_id"] = task_id
        self.save()

    def waiting(self, run, yes=True):
        run["status"] = "waiting" if yes else "running"
        self.save()

    def finished(self, run, ok, output=None, error=None, cancelled=False):
        run.update(status="cancelled" if cancelled else "completed" if ok else "failed", finished_at=self.now(),
                   output=(str(output).strip()[:2000] or None) if output else run.get("output"), error=(str(error)[:500] if error else None))
        self.save()
        return run

    def cancel(self, rid):
        run = self.find(rid)
        if not run or run["status"] not in ACTIVE + ("queued",):
            return None
        return self.finished(run, False, error="Cancelled by the owner", cancelled=True)

    def between(self, start, end):
        """Receipts scheduled in [start, end), newest first, and each routine's times in it that are still to come (the week's calendar)."""
        runs = sorted((r for r in self.runs if start <= r["scheduled_for"] < end), key=lambda r: -r["scheduled_for"])
        ahead = []
        for r in self.routines:
            t = r.get("next_at") if r["enabled"] else None
            while t is not None and t < end and len(ahead) < 200:
                if t >= start:
                    ahead.append({"routine": r["id"], "name": r["name"], "bot": r["bot"], "at": t, "minutes": r["minutes"]})
                t = None if r["schedule"]["type"] == "once" else next_occurrence(r["schedule"], t)
        return runs, sorted(ahead, key=lambda x: x["at"])


if __name__ == "__main__":
    import tempfile
    clock = [datetime(2026, 10, 19, 8, 0).timestamp()]  # a Monday, 08:00 on this computer's clock
    with tempfile.TemporaryDirectory() as d:
        R = Routines(Path(d) / "routines.json", now=lambda: clock[0])
        for bad, why in (({"name": "", "prompt": "x", "bot": "Scout", "schedule": {"type": "once", "at": 1}}, "name"),
                         ({"name": "a", "prompt": "", "bot": "Scout", "schedule": {"type": "once", "at": 1}}, "what to do"),
                         ({"name": "a", "prompt": "x", "bot": "", "schedule": {"type": "once", "at": 1}}, "bot"),
                         ({"name": "a", "prompt": "x", "bot": "Scout", "schedule": {"type": "daily", "time": "25:00"}}, "HH:MM"),
                         ({"name": "a", "prompt": "x", "bot": "Scout", "schedule": {"type": "weekly"}}, "once or every day")):
            try:
                R.create(bad)
                raise AssertionError(bad)
            except ValueError as e:
                assert why in str(e), (bad, e)
        brief = R.create({"name": "Morning brief", "prompt": "Summarize my inbox", "bot": "Scout", "minutes": 5,
                          "schedule": {"type": "daily", "time": "08:30", "weekdays": [1, 2, 3, 4, 5]}})
        assert brief["minutes"] == 15 and brief["next_at"] == datetime(2026, 10, 19, 8, 30).timestamp(), brief
        assert schedule_words(brief["schedule"]) == "Weekdays at 08:30" and schedule_words({"type": "daily", "time": "07:00", "weekdays": [1, 3]}) == "Mon, Wed at 07:00"
        hours_ = {"type": "every", "seconds": 3600, "from": "09:00", "to": "17:00"}
        nx_ = lambda s, h, mi=0: (t := next_occurrence(s, datetime(2026, 10, 23, h, mi).timestamp())) and time.strftime("%d %H:%M", time.localtime(t))
        assert [nx_(hours_, 7), nx_(hours_, 9), nx_(hours_, 12, 37), nx_(hours_, 16, 59), nx_(hours_, 17), nx_(hours_, 23)] == ["23 09:00", "23 10:00", "23 13:00", "23 17:00", "24 09:00", "24 09:00"], "every hour, in its hours only"
        end_ = {"type": "every", "seconds": 7200, "until": datetime(2026, 10, 23, 20, 0).timestamp()}
        assert nx_(end_, 18) == "23 20:00" and nx_(end_, 19) is None and schedule_words(end_) == "Every 2 hours until 20:00" and schedule_words(hours_) == "Every hour from 09:00 to 17:00", "ends when it was told to"
        assert next_occurrence(brief["schedule"], datetime(2026, 10, 23, 9, 0).timestamp()) == datetime(2026, 10, 26, 8, 30).timestamp(), "Friday after: Monday"
        once = R.create({"name": "Pay rent", "prompt": "Remind me to pay rent", "bot": "Forge", "schedule": {"type": "once", "at": clock[0] + 600}})
        assert R.due() == [], "nothing due yet"
        clock[0] += 31 * 60  # 08:31
        got = R.due()
        assert sorted(r["name"] for r in got) == ["Morning brief", "Pay rent"] and all(r["status"] == "queued" for r in got)
        assert R.get(once["id"])["enabled"] is False and R.get(once["id"])["next_at"] is None, "a single time: done, then off"
        assert R.get(brief["id"])["next_at"] == datetime(2026, 10, 20, 8, 30).timestamp(), "tomorrow"
        two = R.run_now(brief["id"])  # Run now, while Scout's scheduled run waits too
        ready = R.startable()  # oldest first: Forge's 08:10, then Scout's 08:30; Scout's Run now waits for its 08:30 one
        scout, forge = (next(r for r in ready if r["bot"] == b) for b in ("Scout", "Forge"))
        assert [r["bot"] for r in ready] == ["Forge", "Scout"] and not scout["manual"] and two not in ready, "one at a time per bot"
        R.started(scout["id"], 41)
        assert R.startable() == [forge] and R.by_message(41) is scout, "Scout busy: its next waits"
        R.tasked(scout, "TASK-1")
        R.waiting(scout)
        assert R.by_task("TASK-1")["status"] == "waiting"
        R.finished(scout, True, "Three emails need you.")
        assert R.find(scout["id"])["status"] == "completed" and R.find(scout["id"])["output"] == "Three emails need you."
        assert R.startable(busy=lambda bot: bot == "Forge") == [two], "a busy bot's run waits; Scout's Run now goes"
        assert R.cancel(two["id"])["status"] == "cancelled" and R.cancel(two["id"]) is None
        R.started(forge["id"], 42)  # Forge's run, going when Monday stops
        clock[0] = datetime(2026, 10, 21, 8, 0).timestamp()  # Monday was off for two days
        R2 = Routines(Path(d) / "routines.json", now=lambda: clock[0])
        assert R2.find(forge["id"])["status"] == "failed" and "restarted" in R2.find(forge["id"])["error"], "a run lost to a restart"
        late = R2.due()
        assert [(r["name"], r["status"]) for r in late] == [("Morning brief", "missed")] and R2.get(brief["id"])["next_at"] == \
            datetime(2026, 10, 21, 8, 30).timestamp(), "two days late: a missed receipt, then on as usual"
        # what needs the owner: the newest wrong ones, until seen or until the routine works again
        assert [(r["name"], r["status"]) for r in R2.attention()] == [("Morning brief", "missed"), ("Pay rent", "failed")], R2.attention()
        assert R2.seen(late[0]["id"])["status"] == "missed" and [r["name"] for r in R2.attention()] == ["Pay rent"] and R2.seen(scout["id"]) is None
        again = R2.run_now(once["id"])
        R2.finished(R2.started(again["id"], 43), True, "Paid.")
        assert R2.attention() == [], "done since: the old failure asks for nothing"
        hooked = [R2.queue_hook({"id": "h1", "name": "Issues", "prompt": "Summarize", "bot": "Scout"}, ["f1"]) for _ in range(2)]
        assert R2.pending("hook:h1") == 2 and hooked[0]["files"] == ["f1"] and R2.startable() == [hooked[0]], "a webhook's runs wait their turn too"
        R2.finished(R2.started(hooked[0]["id"], 44), False, error="No AI answered")
        assert R2.attention() == [hooked[0]]
        R2.cancel_queued("hook:h1", "The webhook was turned off")
        assert hooked[1]["status"] == "cancelled" and R2.pending("hook:h1") == 0
        R2.seen(hooked[0]["id"])
        R2.update(brief["id"], {"enabled": False})
        assert R2.get(brief["id"])["next_at"] is None and R2.due(datetime(2026, 10, 22, 9, 0).timestamp()) == [], "paused"
        R2.update(brief["id"], {"enabled": True, "schedule": {"type": "daily", "time": "18:00", "weekdays": [3]}})
        week = datetime(2026, 10, 19).timestamp()
        runs, ahead = R2.between(week, week + 7 * 86400)
        assert [a["at"] for a in ahead] == [datetime(2026, 10, 21, 18, 0).timestamp()] and len(runs) >= 3, (ahead, runs)
        queued = R2.run_now(brief["id"])  # Scout is deleted while a run of its waits: its routines pause, the run is cancelled, Forge's stay
        paused = R2.pause_bot("scout")
        assert [r["id"] for r in paused] == [brief["id"]] and not R2.get(brief["id"])["enabled"] and R2.find(queued["id"])["status"] == "cancelled"
        assert R2.pause_bot("Scout") == [] and R2.get(once["id"])["bot"] == "Forge", "already paused: nothing more; another bot's untouched"
        assert R2.remove(brief["id"]) and not R2.remove(brief["id"]) and R2.get(brief["id"]) is None
        # a file that can't be read is never taken for "no routines" and written over (2026-12-23): it is kept, the day's copy takes its place
        f = Path(d) / "routines.json"
        assert R2.lost is None and R2.copy_day("2026-10-21") and not R2.copy_day("2026-10-21"), "one copy a day"
        f.write_text('{"version": 1, "routines": [{"id"', encoding="utf-8")
        R3 = Routines(f, now=lambda: clock[0])
        assert [r["id"] for r in R3.routines] == [once["id"]] and "2026-10-21" in R3.lost, (R3.routines, R3.lost)
        R3.save()
        assert len(list(Path(d).glob("routines.bad-*.json"))) == 1 and Routines(f).lost is None
        for c in (Path(d) / "backups").glob("*"):
            c.unlink()
        f.write_text("half a fi", encoding="utf-8")
        R4 = Routines(f, now=lambda: clock[0])
        assert R4.routines == [] and "kept" in R4.lost, "no copy: said, and the file is still there"
        assert Routines(Path(d) / "none.json").lost is None, "no file yet: nothing lost"
    print("routines self-check: OK (checked on the way in; once and every day on chosen weekdays; due, one run at a time per bot, waiting, done, "
          "cancelled; missed when Monday was off; lost to a restart; paused, changed, deleted; the week's calendar)")
