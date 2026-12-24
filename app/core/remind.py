"""Reminders, timers and alarms with a real clock behind them (2026-12-23). Until then "remind me at 5 to call the bank" and "set a timer for
10 minutes" matched no rule and went to an AI, which can only promise: nothing would have rung. Here the owner's words become a row in the
database, or a plain "I can't read that time"; never a promise. Monday._remind_loop rings what is due (Monday.ring): a message of Monday's
own, so the chat keeps it, the phone is told (core/notices.py), and the window says it out loud with a tone and a notification.

The time stands first or last ("remind me at 5 to call Sam", "remind me to call Sam at 5"), so a time inside what to remember stays in it
("in 10 minutes to check the 3 pm build"). Days and hours are read by core/google.py's own span and clock; a repeat's next time is
core/routines.py's. What names another app's list ("in Todoist", "to my Google calendar") isn't Monday's: None.

    python -m core.remind     self-check (no Monday: a made-up clock)
"""
import re
import time
from datetime import datetime, timedelta

from . import google, routines

LATE_S = 90              # rung this long after its time (Monday was off, the PC asleep): it says so
KINDS = {"reminder": "reminder", "timer": "timer", "alarm": "alarm"}
_N = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
                                 "eighteen nineteen".split())} | {"twenty": 20, "thirty": 30, "forty": 40, "forty five": 45, "forty-five": 45,
                                                                  "fifty": 50, "sixty": 60, "ninety": 90, "a": 1, "an": 1, "a couple of": 2}
_NUM = r"(?:\d+(?:\.\d+)?|" + "|".join(sorted(map(re.escape, _N), key=len, reverse=True)) + ")"
_UNIT = r"(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?)"
_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 7 * 86400}
_ONE = rf"(?:half\s+an?\s+(?:hour|minute)|{_NUM}\s+and\s+a\s+half\s+{_UNIT}|{_NUM}[\s-]*{_UNIT}(?:\s+and\s+a\s+half)?)"
_DUR = rf"{_ONE}(?:(?:\s*,\s*|\s+and\s+|\s+){_ONE})*"
_DAY = "|".join(google.WEEKDAYS)
_PART = r"(?:morning|afternoon|evening|night)"
_MONTHS = "january february march april may june july august september october november december".split()
_MON = "(?:" + "|".join(f"{m[:3]}(?:{m[3:]})?" if m != "may" else "may" for m in _MONTHS).replace("sep(?:tember)", "sept?(?:ember)") + ")"
_TH = r"\d{1,2}(?:st|nd|rd|th)"
_CLOCK = (r"(?:(?:at|by|for|around)\s+)?(?:\d{1,2}(?:[:.]\d{2})?\s*(?:am|pm|a\.m\.?|p\.m\.?)(?!\w)|\d{1,2}:\d{2}|noon|midnight|" + rf"{_NUM}\s+o'?\s?clock)"
          rf"|(?:at|by)\s+(?:{_NUM}|\d{{1,2}}\.\d{{2}})")
_OFTEN = rf"(?:every\s+(?P<gap>half\s+an\s+hour|(?:{_NUM}\s+)?(?:hours?|hrs?|minutes?|mins?))\b|\bhourly)"  # (by the clock's length, not at a time of day)
_EVERY = (rf"(?:{re.sub('[?]P<gap>', '?:', _OFTEN)}|every\s+(?:day|weekday|weekend|{_PART}|(?:{_DAY})(?:(?:\s*,\s*|\s+and\s+|\s*,\s*and\s+)(?:{_DAY}))*(?:\s+{_PART})?)|daily|"
          rf"on\s+(?:weekdays|weekends|(?:{_DAY})s))")
_DATE = rf"(?:on\s+)?(?:the\s+)?(?:\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MON}|{_MON}\s+(?:the\s+)?\d{{1,2}}(?:st|nd|rd|th)?)\b|on\s+the\s+{_TH}"
_TIME = (rf"(?:(?:in|after)\s+{_DUR}|{_DUR}\s+from\s+now|{_EVERY}|{_DATE}|{_CLOCK}|(?:on\s+)?(?:(?:this|next|coming)\s+)?(?:{_DAY})(?:\s+{_PART})?|"
         rf"next\s+week(?:\s+on)?|today|tonight|(?:(?:on\s+)?(?:the\s+)?day\s+after\s+)?tomorrow(?:\s+{_PART})?|(?:this|in\s+the)\s+{_PART})")
_TIMES = rf"{_TIME}(?:\s*,?\s+{_TIME})*"
_TO = r"(?:to|about|that|of)"
_ASKS = tuple(re.compile(p, re.I) for p in (
    rf"^remind\s+me\s+(?P<when>{_TIMES})\s*,?\s+{_TO}\s+(?P<what>.+)$",
    rf"^remind\s+me\s+(?:{_TO}\s+)(?P<what>.+?)\s*,?\s+(?P<when>{_TIMES})$",
    rf"^(?P<when>{_TIMES})\s*,?\s+remind\s+me\s+{_TO}\s+(?P<what>.+)$",
    rf"^remind\s+me\s+(?P<when>{_TIMES})$"))
# Time words these rules don't read, still standing in what was to be remembered (2026-12-23: they were dropped, and "every other day at 9 am" rang once,
# "before Friday" on Friday, "at 9 am and 9 pm" at 9 pm): with a time after them the reminder isn't set, and the answer says so
_REPEATS = (r"\b(?:every|each|alternate)\s+(?:(?:other|single|second|third|few|\w+)\s+)?(?:seconds?|minutes?|mins?|hours?|hrs?|days?|nights?|mornings?|afternoons?|evenings?|"
            r"weeks?|weekdays?|weekends?|months?|quarters?|years?)\b|\b(?:once|twice|thrice|(?:\d+|three|four)\s+times)\s+(?:a|per|every|each)\s+\w+|\b(?:hourly|weekly|monthly|yearly)\b")
_LEFT = re.compile(rf"{_REPEATS}|\b(?:before|until|till|from|between|and|or|after|every|each|next)$|{_TIME}\s*,?\s+(?:and|or|until|till)\b", re.I)
# ...and those of a request with no time at the end that any rule reads ("after lunch", "every hour"): never handed on as a Google Task that won't ring
_UNREAD = re.compile(rf"{_REPEATS}|\b(?:at|after|before|by|around|until|till)\s+(?:{_NUM}\b|lunch|dinner|breakfast|work|school|sunset|sunrise|(?:{_DAY})\b(?!'))|"
                     rf"\bin\s+{_DUR}|{_TIME}\s+and\s+\w", re.I)
_SAYS_WHEN = "I can set one day and time, or a repeat on days of the week. That asks for something else, so I set nothing. Say each by itself, like “remind me every day at 9 am to take my pills”."
_SET = re.compile(r"^(?:set|create|add|make|put|give\s+me|i\s+need)\s+(?:me\s+)?(?:up\s+)?(?:an?\s+|the\s+)?(?:new\s+)?reminder\s+(?:for\s+(?=" + _TIME + r"))?", re.I)
_TIMER = re.compile(rf"^(?:(?:set|start|put|make|create|give\s+me|i\s+need|run)\s+(?:on\s+)?(?:me\s+)?(?:an?\s+|the\s+)?)?(?:(?P<a>{_DUR})\s+)?(?:(?P<name>\w+)\s+)?timer"
                    rf"(?:\s+(?:for|of)\s+(?P<b>{_DUR}))?(?:\s+(?:for|to|called|named)\s+(?:the\s+|my\s+)?(?P<what>.+))?$", re.I)
_ALARM = re.compile(rf"^(?:(?:set|create|add|make|put)\s+(?:me\s+)?(?:up\s+)?(?:an?\s+|the\s+|my\s+)?alarm(?:\s+clock)?|(?P<wake>wake\s+me(?:\s+up)?))\s+(?P<when>{_TIMES})"
                    rf"(?:\s+(?:to|for|called)\s+(?P<what>.+))?$", re.I)
_ALARM_FOR = re.compile(r"^(?:(?:set|create|add|make|put)\s+(?:me\s+)?(?:up\s+)?)?(?:an?\s+|the\s+|my\s+)?(?:new\s+)?alarm(?:\s+clock)?\s+for\s+", re.I)
_LIST_DAY = re.compile(rf"\s+(?:(?:set\s+)?(?:for|on)\s+)?(?P<day>today|tonight|tomorrow|(?:this\s+|next\s+)?(?:{_DAY}))$", re.I)
_DONT = re.compile(r"^(?:don't|dont|do\s+not)\s+remind\s+me\s+(?:to|about|of|that)\s+(?P<what>.+)$", re.I)
_AGAIN = re.compile(rf"^(?:snooze(?:\s+(?:it|that|this|(?:the|my)\s+(?:alarm|reminder|timer)))?|remind\s+me\s+(?:(?:about|of)\s+(?:it|that|this)\s+)?again)"
                    rf"(?:\s+(?:for\s+)?(?:(?P<len>{_DUR})|(?P<when>{_TIMES})))?$", re.I)
AGAIN_S, JUST_RANG_S = 600, 3600  # "snooze" with no length; one that rang longer ago than this isn't what "again" means
_LIST = re.compile(r"^(?:(?:what|which)\s+(?:are\s+(?:my|the)\s+)?(?:reminders|timers|alarms)(?:\s+(?:do\s+i\s+have|are\s+(?:set|on|running|there)|have\s+i\s+set))?(?:\s+set)?|"
                   r"(?:what\s+are|show(?:\s+me)?|list|tell\s+me|read(?:\s+me)?)\s+(?:all\s+)?(?:my\s+|the\s+)?(?:reminders|timers|alarms)|(?:what(?:'?s|\s+is)\s+(?:on|in)\s+)?my\s+(?:reminders|timers|alarms)(?:\s+list)?|"
                   r"(?:(?:do\s+i\s+have|are\s+there)\s+)?(?:any|an?)\s+(?:reminders?|timers?|alarms?)(?:\s+set)?|"
                   r"(?:how\s+(?:much\s+(?:time|longer)|long)\s+(?:is\s+|do\s+i\s+have\s+)?(?:left|remaining|more)?\s*(?:is\s+)?(?:left\s+)?(?:on|for|in)\s+(?:the|my)\s+timer)|"
                   r"when\s+(?:is|does)\s+(?:my|the)\s+(?:next\s+)?(?:reminder|timer|alarm)(?:\s+(?:go\s+off|ring|end))?)$", re.I)
_CANCEL = re.compile(r"^(?:cancel|stop|delete|remove|clear|turn\s+off|switch\s+off|end|forget)\s+(?P<all>all\s+(?:of\s+)?|every\s+)?(?:my\s+|the\s+|that\s+|this\s+)?(?:(?P<name>[\w: ]+?)\s+)?"
                     r"(?P<kind>reminder|timer|alarm)(?P<many>s)?(?:\s+(?:to|about|for|at|called)\s+(?P<what>.+))?$", re.I)
# Asked for, and no rule above reads it (a time put another way, a second request in the same breath): said so, never left to an AI's promise
_MEANT = re.compile(r"^(?:remind\s+me\s+(?:in|at|on|by|after|every|tomorrow|today|tonight|this|next)\b|(?:set|start)\s+(?:me\s+)?(?:an?\s+|the\s+)?(?:new\s+)?(?:timer|alarm|reminder)\b|"
                    r"wake\s+me\s+(?:up\s+)?(?:at|in|by|on|tomorrow)\b)(?!.*\b(?:app|code|project|script|website|component|function|python|javascript|react)\b)", re.I)
_ELSEWHERE = re.compile(r"\b(?:google|todoist|calendar|outlook|notion|apple|iphone|microsoft\s+to\s?-?do|clock\s+app|windows\s+clock)\b", re.I)


def _said(c):
    """The ways a clock time is said, as the rules above read it: "half past five" 5:30, "quarter to 6" 5:45, "9 at night" 9 pm, "8 in the morning" 8 am."""
    n = lambda w: int(w) if w.isdigit() else _N[w.lower()]  # noqa: E731
    c = re.sub(rf"\bhalf\s+past\s+({_NUM})\b", lambda m: f"{n(m[1])}:30", c, flags=re.I)
    c = re.sub(rf"\b(?:a\s+)?quarter\s+past\s+({_NUM})\b", lambda m: f"{n(m[1])}:15", c, flags=re.I)
    c = re.sub(rf"\b(?:a\s+)?quarter\s+to\s+({_NUM})\b", lambda m: f"{(n(m[1]) - 2) % 12 + 1}:45", c, flags=re.I)
    c = re.sub(rf"\b({_NUM}|\d{{1,2}}:\d{{2}})\s+(?:o'?\s?clock\s+)?(?:at\s+night|in\s+the\s+(morning|afternoon|evening))\b", lambda m: _with_part(m[1], m[2]), c, flags=re.I)
    return re.sub(rf"\bevery\s+week\s+on\s+(?=(?:{_DAY})\b)", "every ", c, flags=re.I)


def _with_part(clock, part):
    clock = clock if clock[0].isdigit() else str(_N[clock.lower()])
    h = int(clock.split(":")[0])
    if not 1 <= h <= 12:
        return clock
    return f"{clock} {'am' if part == 'morning' or (not part and (h == 12 or h < 5)) else 'pm'}"


def seconds(text):
    """'an hour and 20 minutes' / 'half an hour' / 'two and a half hours' -> seconds."""
    total, t = 0.0, text.lower()
    for m in re.finditer(_ONE, t):
        p = m.group(0)
        if p.startswith("half"):
            total += 1800 if "hour" in p else 30
            continue
        n = re.match(_NUM, p).group(0)
        u = _SECONDS[re.search(rf"({_UNIT})(?:\s+and\s+a\s+half)?$", p).group(1)[0]]
        total += ((float(n) if n[0].isdigit() else _N[n]) + (0.5 if "and a half" in p else 0)) * u
    return total


def _hour(t):
    """The clock time a phrase names -> (hour, minute, said am or pm), or None; ValueError when it names one no clock has ("at 25")."""
    t = re.sub(r"(\d)\.(\d{2})\b", r"\1:\2", t.lower())
    if "midnight" in t:
        return 0, 0, True
    if "noon" in t.replace("afternoon", ""):
        return 12, 0, True
    t = re.sub(rf"\b(at|by|for|around)\s+({_NUM})\b", lambda m: f"at {m[2] if m[2][0].isdigit() else _N[m[2]]}", t)
    t = re.sub(rf"\b({_NUM})\s+o'?\s?clock", lambda m: f"at {m[1] if m[1][0].isdigit() else _N[m[1]]}", t).replace("at at", "at")
    if not re.search(r"\bat\s+\d", t):
        t = re.sub(r"\b(\d{1,2}:\d{2})", r"at \1", t, count=1)
    if not re.search(r"\bat\s+\d|\d\s*(?:am|pm|a\.m|p\.m)", t):
        return None
    got = google.clock(t)
    if not got:
        raise ValueError("no clock has that time")
    return *got, bool(re.search(r"\d\s*(?:am|pm|a\.m|p\.m)", t)) or got[0] > 12 or bool(re.search(r"\bat\s+0\d?:", t))


def when(text, now, wake=False):
    """A time phrase -> (epoch seconds, the repeat as core/routines.py's schedule or None). ValueError in the owner's words when it can't be
    set. An hour said without am or pm is the next one to come ("at 5" said at 2 pm: 17:00); on a named day 1 to 6 is the afternoon; a
    waking hour is the morning's. The answer always says the time, so a wrong guess is seen."""
    t = re.sub(r"\s+", " ", text.lower()).strip()
    m = re.search(rf"\b(?:in|after)\s+({_DUR})|({_DUR})\s+from\s+now", t)
    if m:
        s = seconds(m[1] or m[2])
        if not 1 <= s <= 366 * 86400:
            raise ValueError("I can set one from a second to a year ahead.")
        rest = f"{t[:m.start()]} {t[m.end():]}"
        if s % 86400 == 0 and re.search(_CLOCK, rest):  # "in 2 days at 3 pm": that day, at that time (2026-12-23: the time was dropped)
            d = datetime.fromtimestamp(now + s)
            return when(f"{rest} on {d.day} {_MONTHS[d.month - 1]}", now, wake)
        return now + s, None
    m = re.search(_OFTEN, t)
    if m:
        gap = m["gap"] or "hour"
        s = seconds(gap if re.match(rf"half|{_NUM}\s", gap) else f"1 {gap}")
        if not 300 <= s <= 86400:
            raise ValueError("I can repeat one every 5 minutes up to every 24 hours.")
        if t.replace(m[0], "").strip():
            raise ValueError("I can repeat by the hour, or at a time of day, not both.")
        return now + s, {"type": "every", "seconds": round(s)}
    base, part = datetime.fromtimestamp(now), re.search(r"\b(?<!after)(morning|afternoon|evening|night|tonight)\b", t)
    part = part and part[1].replace("tonight", "night")
    try:
        clock = _hour(t)
    except ValueError:
        raise ValueError("That isn't a time a clock has. Say it like “at 5 pm” or “at 17:30”.")
    h, mi, sure = clock or ({"morning": 9, "afternoon": 15, "evening": 18, "night": 20}.get(part, 7 if wake else 9), 0, True)
    if not sure and part in ("afternoon", "evening", "night") and h < 12:
        h, sure = h + 12, True
    sure = sure or part == "morning" or (wake and h < 12)
    m = re.search(_EVERY, t)
    if m:
        e = m.group(0)
        days = [1, 2, 3, 4, 5] if "weekday" in e else [0, 6] if "weekend" in e else [(i + 1) % 7 for i, d in enumerate(google.WEEKDAYS) if d in e] or list(range(7))
        every = {"type": "daily", "time": f"{h + 12 if not sure and h < 7 else h:02d}:{mi:02d}", "weekdays": sorted(days)}
        return routines.next_occurrence(every, now), every
    day, named = base.replace(hour=0, minute=0, second=0, microsecond=0), True
    m = re.search(rf"(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MON})\b|\b({_MON})\s+(?:the\s+)?(\d{{1,2}})(?!\d|:)|on the (\d{{1,2}})(?:st|nd|rd|th)", t)
    span = google.span(t, base.astimezone())
    if m:
        n = int(m[1] or m[4] or m[5])
        month = next((i for i, x in enumerate(_MONTHS, 1) if (m[2] or m[3] or "").startswith(x[:3])), None)
        try:
            day = _date(day, n, month)
        except ValueError:
            raise ValueError("The calendar has no such date.")
    elif span and re.search(rf"\b(?:today|tomorrow|next\s+week|{_DAY})\b", t):
        day = datetime(*span[0].timetuple()[:3])
    else:
        named = bool(part)
    if named and not sure and 1 <= h <= 6:
        h += 12
    at = day.replace(hour=h, minute=mi)
    if at.timestamp() <= now and not re.search(r"\b(?:today|tonight|this)\b", t):  # it has passed: the next one there is
        if re.search(rf"\b(?:{_DAY})\b", t):
            at += timedelta(days=7)
        elif not m:
            at += timedelta(hours=12) if not sure and h < 12 and at.timestamp() + 43200 > now else timedelta(days=1)
    if at.timestamp() <= now:
        raise ValueError(f"{say_time(at.timestamp(), now)} has already passed.".capitalize())
    return at.timestamp(), None


def _date(today, n, month):
    """The next day `n` (of `month`, or of this month) from today on; ValueError when there is none ("31 June")."""
    for k in range(24 if not month else 5):
        y, mo = (today.year + k, month) if month else (today.year + (today.month - 1 + k) // 12, (today.month - 1 + k) % 12 + 1)
        try:
            d = today.replace(year=y, month=mo, day=n)
        except ValueError:
            continue
        if d >= today:
            return d
    raise ValueError("no such date")


def parse(c, now=None):
    """One clause -> {"op": "set", "kind", "what", "at", "every", "for"} | {"op": "cant", "why"} | {"op": "list"} | {"op": "cancel", "kind", "what", "all"}, or None:
    not about these (or for another app's list)."""
    now = now or time.time()
    c = re.sub(r"\s+", " ", (c or "").replace("’", "'")).strip()
    if len(c) > 400 or not re.search(r"\b(?:remind|reminders?|timers?|alarms?|wake\s+me|snooze)\b", c, re.I) or _ELSEWHERE.search(c):
        return None
    day = _LIST_DAY.search(c)
    if _LIST.match(c[:day.start()] if day else c):
        return {"op": "list", "kind": next((k for k in KINDS if k in c.lower()), None), "day": day["day"].lower() if day else None}
    m = _DONT.match(c)
    if m:
        return {"op": "cancel", "kind": "reminder", "what": m["what"].strip(" ."), "all": False}
    m = _AGAIN.match(c)
    if m:
        try:
            return {"op": "again", "at": when(m["when"], now)[0] if m["when"] else now + (seconds(m["len"]) if m["len"] else AGAIN_S)}
        except ValueError as e:
            return {"op": "cant", "why": str(e)}
    m = _CANCEL.match(c)
    if m:
        return {"op": "cancel", "kind": m["kind"].lower(), "what": " ".join(x for x in (m["name"], m["what"]) if x).strip(), "all": bool(m["all"] or m["many"])}
    kind, what, phrase, wake = "reminder", "", None, False
    m = _TIMER.match(c)
    if m and (m["a"] or m["b"]):
        name = (m["name"] or "") if (m["name"] or "").lower() not in ("new", "countdown") else ""
        length = seconds(m["a"] or m["b"])
        if not 1 <= length <= 7 * 86400:
            return {"op": "cant", "why": "I can run a timer from a second to a week."}
        return {"op": "set", "kind": "timer", "what": (m["what"] or name).strip(), "at": now + length, "every": None, "for": length}
    m = _ALARM_FOR.match(c)
    if m:  # "for 6" is "at 6", "for 10 minutes" is "in 10 minutes" (2026-12-23: "couldn't read a time in that")
        rest = c[m.end():]
        c = "set an alarm " + ("in " if re.match(rf"{_DUR}\b", rest, re.I) else "at " if re.match(rf"{_NUM}(?=$|\s+(?!am\b|pm\b|[ap]\.m|o'?\s?clock|(?:of\s+)?{_MON}\b))", rest, re.I) else "") + rest
    m = _ALARM.match(c)
    if m:
        kind, what, phrase, wake = "alarm", m["what"] or ("wake up" if m["wake"] else ""), m["when"], bool(m["wake"])
        wake = wake or bool(re.search(rf"\btomorrow\b|\b(?:{_DAY})\b|{_DATE}", phrase, re.I))  # (an alarm for another day at 6 is the morning's)
    else:
        said, c = c, _said(_SET.sub("remind me ", c))
        i, m = next(((i, m) for i, m in enumerate(rx.match(c) for rx in _ASKS) if m), (0, None))
        # the time stands last: what is left before it holds more of it; it stands first: "on the 5th of every month to …" goes on with it (rang once until 2026-12-23)
        if i == 1 and _LEFT.search(m["what"]) or m and re.match(r"(?:every|each)\b", m.groupdict().get("what") or "", re.I):
            return {"op": "cant", "why": _SAYS_WHEN}
        if not m and re.match(r"remind\s+me\s+(?:to|about|that)\b", c, re.I) and _UNREAD.search(c):
            return {"op": "cant", "why": _SAYS_WHEN}
        if not m:
            return {"op": "cant", "why": "I couldn't read a time in that. Say it by itself, like “remind me at 5 pm to call the bank” or “set a timer for 10 minutes”."} \
                if _MEANT.match(said) else None
        what, phrase = m.groupdict().get("what") or "", m["when"]
    try:
        at, every = when(phrase, now, wake)
    except ValueError as e:
        return {"op": "cant", "why": str(e)}
    return {"op": "set", "kind": kind, "what": what.strip(" .,"), "at": at, "every": every, "for": None}


# -- words -------------------------------------------------------------------------------------------------------------------
def say_time(at, now):
    """'17:00' today, 'tomorrow at 09:00', 'on Friday at 09:00' within the week, else 'on 5 January at 09:00'."""
    d, days = datetime.fromtimestamp(at), (datetime.fromtimestamp(at).date() - datetime.fromtimestamp(now).date()).days
    clock = d.strftime("%H:%M")
    return clock if days == 0 else f"tomorrow at {clock}" if days == 1 else f"yesterday at {clock}" if days == -1 else \
        f"on {d.strftime('%A')} at {clock}" if 1 < days < 7 else f"on {d.day} {d.strftime('%B')} at {clock}"


def say_length(s):
    """600 -> '10 minutes'; 5400 -> '1 hour 30 minutes'."""
    out, s = [], round(s)
    for name, n in (("day", 86400), ("hour", 3600), ("minute", 60), ("second", 1)):
        if s >= n:
            out.append(f"{s // n} {name}{'s' if s // n > 1 else ''}")
            s %= n
    return " ".join(out[:2]) or "0 seconds"


def _at(at, now):
    t = say_time(at, now)
    return f"at {t}" if t[0].isdigit() else t


def line(r, now):
    """One that is set, for the list: '“call the bank” at 17:00', 'Timer: 9 minutes left'."""
    left = f": {say_length(max(0, r['at'] - now))} left" if r["kind"] == "timer" else None
    rep = f" ({routines.schedule_words(r['every'])})" if r.get("every") else ""
    return (f"“{r['text']}”" if r["text"] else KINDS[r["kind"]].capitalize()) + (left or f" {_at(r['at'], now)}") + rep


def set_words(r, now):
    if r["kind"] == "timer":
        return f"Timer set for {say_length(r['at'] - now)}{': ' + r['text'] if r['text'] else ''}. It ends at {datetime.fromtimestamp(r['at']).strftime('%H:%M')}."
    rep = f" That repeats: {routines.schedule_words(r['every'])}." if r.get("every") else ""
    if r["kind"] == "alarm":
        return f"Alarm set {'for ' if say_time(r['at'], now)[0].isdigit() else ''}{say_time(r['at'], now)}.{rep}"
    return f"I'll remind you {_at(r['at'], now)}{': ' + r['text'] if r['text'] else ''}.{rep}"


def ring_words(r, now):
    """What is said when its time comes; late (Monday was off, or the PC asleep) it says since when."""
    late = f" That was for {say_time(r['at'], now).removeprefix('on ')}: I wasn't running then." if now - r["at"] > LATE_S else ""
    if r["kind"] == "timer":
        return f"Your timer is up{': ' + r['text'] if r['text'] else ''}.{late}"
    if r["kind"] == "alarm":
        return f"It's {datetime.fromtimestamp(now).strftime('%H:%M')}{': ' + r['text'] if r['text'] else ', your alarm'}.{late}"
    return f"Reminder: {r['text'] or 'you asked me to remind you now'}.{late}"


# -- the rows ----------------------------------------------------------------------------------------------------------------
def pending(db, kind=None):
    rows = db.all("SELECT * FROM reminders WHERE rung_at IS NULL AND cancelled_at IS NULL ORDER BY at, id")
    return [r for r in rows if not kind or r["kind"] == kind]


def add(db, d, now=None):
    rid = db.insert("reminders", kind=d["kind"], text=d["what"][:300], at=d["at"], every=d["every"], created_at=now or time.time())
    return db.one("SELECT * FROM reminders WHERE id=?", rid)


def due(db, now=None):
    """What has come due, each marked rung before it is told (a Core that stops in between never rings one twice); a repeating one is set for
    its next time after now, so days Monday was off ring once, not once each."""
    now, out = now or time.time(), []
    for r in pending(db):
        if r["at"] > now:
            break
        db.update("reminders", "id", r["id"], rung_at=now)
        if r["every"]:
            db.insert("reminders", kind=r["kind"], text=r["text"], at=routines.next_occurrence(r["every"], now), every=r["every"], created_at=r["created_at"])
        out.append(r)
    return out


def shown(db, now=None):
    """Those set, as the Tasks page lists them (side.state): the words, and when with its repeat."""
    now = now or time.time()
    return [{"id": r["id"], "kind": r["kind"], "what": r["text"] or KINDS[r["kind"]].capitalize(),
             "when": ("ends " if r["kind"] == "timer" else "") + _at(r["at"], now) + (f" · {routines.schedule_words(r['every'])}" if r["every"] else "")} for r in pending(db)]


def drop(db, rid):
    """The one whose Cancel was pressed on the Tasks page."""
    if not any(r["id"] == rid for r in pending(db)):
        raise KeyError("That one has rung or was cancelled already.")
    db.update("reminders", "id", rid, cancelled_at=time.time())


def cancel(db, d, now=None):
    """The ones the owner's words name -> (the cancelled, those it could be when it isn't clear)."""
    rows, want = pending(db, d["kind"]), set(re.findall(r"\w+", (d.get("what") or "").lower())) - {"to", "the", "my", "a", "an", "for", "at", "about"}
    if want:
        rows = [r for r in rows if want <= set(re.findall(r"\w+", f"{r['text']} {datetime.fromtimestamp(r['at']).strftime('%H:%M %I %A')} "
                                                                f"{say_length(r['at'] - r['created_at'])}".lower().replace(" 0", " ")))]
    if len(rows) > 1 and not d.get("all"):
        return [], rows
    for r in rows:
        db.update("reminders", "id", r["id"], cancelled_at=now or time.time())
    return rows, []


def answer(db, d, now=None):
    """What the owner asked, done -> Monday's words for it."""
    now = now or time.time()
    if d["op"] == "cant":
        return d["why"] + " Nothing is set."
    if d["op"] == "set":
        return set_words(add(db, d, now), now)
    if d["op"] == "again":
        r = db.one("SELECT * FROM reminders WHERE rung_at>? ORDER BY rung_at DESC, id DESC LIMIT 1", now - JUST_RANG_S)
        if not r:
            return "Nothing rang just now, so I set nothing. Say what it is, like “remind me in 10 minutes to call the bank”."
        return set_words(add(db, {"kind": "reminder" if r["kind"] == "timer" else r["kind"], "what": r["text"] or f"your {r['kind']}", "at": d["at"], "every": None}, now), now)
    if d["op"] == "list":
        rows, day = pending(db, d.get("kind")), d.get("day")
        if day:
            a, b, _ = google.span(day, datetime.fromtimestamp(now).astimezone())
            rows = [r for r in rows if a.timestamp() <= r["at"] < b.timestamp()]
        none = f"You have no {d.get('kind') or 'reminder'}s set{' for ' + (day if day.startswith('to') else day.title()) if day else ''}."
        return "\n".join(f"- {line(r, now)}" for r in rows) if len(rows) > 1 else f"{line(rows[0], now)}." if rows else none
    gone, which = cancel(db, d, now)
    if which:
        return f"Which {d['kind']}? You have " + "; ".join(line(r, now) for r in which[:6]) + f". Say its words, or “cancel all {d['kind']}s”."
    return f"Cancelled: {'; '.join(line(r, now) for r in gone)}." if gone else f"There is no {d['kind']} like that set."


def _selfcheck():
    import tempfile
    from pathlib import Path

    from .db import DB
    now = datetime(2026, 12, 23, 14, 0).timestamp()  # a Wednesday, 2 pm
    at = lambda *a: datetime(*a).timestamp()  # noqa: E731
    for said, kind, what, want in (
            ("remind me in 20 minutes to call the bank", "reminder", "call the bank", now + 1200),
            ("remind me to call the bank in half an hour", "reminder", "call the bank", now + 1800),
            ("remind me in an hour and a half to stretch", "reminder", "stretch", now + 5400),
            ("remind me in two hours to stretch", "reminder", "stretch", now + 7200),
            ("remind me in 1 hour 20 minutes about the oven", "reminder", "the oven", now + 4800),
            ("remind me at 5 to call Sam", "reminder", "call Sam", at(2026, 12, 23, 17)),
            ("remind me at five to call Sam", "reminder", "call Sam", at(2026, 12, 23, 17)),
            ("remind me to call Sam at 5 pm", "reminder", "call Sam", at(2026, 12, 23, 17)),
            ("remind me to call Sam at 5:30 p.m.", "reminder", "call Sam", at(2026, 12, 23, 17, 30)),
            ("remind me at 17:30 to call Sam", "reminder", "call Sam", at(2026, 12, 23, 17, 30)),
            ("remind me at 11 to sleep", "reminder", "sleep", at(2026, 12, 23, 23)),
            ("remind me at 1 pm to eat", "reminder", "eat", at(2026, 12, 24, 13)),
            ("remind me tomorrow at 9 to pay rent", "reminder", "pay rent", at(2026, 12, 24, 9)),
            ("remind me to pay rent tomorrow at 5", "reminder", "pay rent", at(2026, 12, 24, 17)),
            ("remind me tomorrow morning to pay rent", "reminder", "pay rent", at(2026, 12, 24, 9)),
            ("remind me tonight to lock the door", "reminder", "lock the door", at(2026, 12, 23, 20)),
            ("remind me to lock the door tonight at 9", "reminder", "lock the door", at(2026, 12, 23, 21)),
            ("remind me on Friday to send the report", "reminder", "send the report", at(2026, 12, 25, 9)),
            ("remind me on Wednesday at 10 am to send it", "reminder", "send it", at(2026, 12, 30, 10)),
            ("remind me on 5 January at 11 am to renew the domain", "reminder", "renew the domain", at(2027, 1, 5, 11)),
            ("remind me to renew it on the 2nd", "reminder", "renew it", at(2027, 1, 2, 9)),
            ("in 10 minutes remind me to drink water", "reminder", "drink water", now + 600),
            ("remind me in 10 minutes to check the 3 pm build", "reminder", "check the 3 pm build", now + 600),
            ("remind me that the call is moved at 4 pm", "reminder", "the call is moved", at(2026, 12, 23, 16)),
            ("set a reminder for 6 pm to water the plants", "reminder", "water the plants", at(2026, 12, 23, 18)),
            ("set a reminder to water the plants at 6 pm", "reminder", "water the plants", at(2026, 12, 23, 18)),
            ("remind me to call Ravi day after tomorrow", "reminder", "call Ravi", at(2026, 12, 25, 9)),
            ("remind me the day after tomorrow at 5 pm to call Ravi", "reminder", "call Ravi", at(2026, 12, 25, 17)),
            ("remind me to call Ravi next week on Friday", "reminder", "call Ravi", at(2027, 1, 1, 9)),
            ("remind me to call Ravi on Friday next week at 4 pm", "reminder", "call Ravi", at(2027, 1, 1, 16)),
            ("remind me next week to call Ravi", "reminder", "call Ravi", at(2026, 12, 28, 9)),
            ("remind me to leave at half past five", "reminder", "leave", at(2026, 12, 23, 17, 30)),
            ("remind me to leave at quarter to 6", "reminder", "leave", at(2026, 12, 23, 17, 45)),
            ("remind me at quarter past four to leave", "reminder", "leave", at(2026, 12, 23, 16, 15)),
            ("remind me to lock up at 9 at night", "reminder", "lock up", at(2026, 12, 23, 21)),
            ("remind me to call Sam at 8 in the morning", "reminder", "call Sam", at(2026, 12, 24, 8)),
            ("remind me to turn the heater on at 5", "reminder", "turn the heater on", at(2026, 12, 23, 17)),
            ("set a timer for 10 minutes", "timer", "", now + 600), ("10 minute timer", "timer", "", now + 600),
            ("set a 5-minute pasta timer", "timer", "pasta", now + 300), ("start a timer for 90 seconds for the eggs", "timer", "eggs", now + 90),
            ("timer for an hour", "timer", "", now + 3600),
            ("set an alarm for 7 am", "alarm", "", at(2026, 12, 24, 7)), ("wake me up at 7", "alarm", "wake up", at(2026, 12, 24, 7)),
            ("wake me up in 30 minutes", "alarm", "wake up", now + 1800), ("wake me up tomorrow at 6:30", "alarm", "wake up", at(2026, 12, 24, 6, 30)),
            # (2026-12-23: "for 6" was refused, "at 6" worked)
            ("set an alarm for 6", "alarm", "", at(2026, 12, 23, 18)), ("set an alarm for tomorrow at 6", "alarm", "", at(2026, 12, 24, 6)),
            ("set an alarm for 6 tomorrow morning", "alarm", "", at(2026, 12, 24, 6)), ("alarm for 6 am", "alarm", "", at(2026, 12, 24, 6)),
            ("set my alarm for 6:30 tomorrow", "alarm", "", at(2026, 12, 24, 6, 30)), ("set an alarm for 10 minutes", "alarm", "", now + 600),
            ("set an alarm for 5 January at 7 am", "alarm", "", at(2027, 1, 5, 7)), ("set an alarm for 7 to catch the train", "alarm", "catch the train", at(2026, 12, 23, 19)),
            ("remind me in 2 days at 3 pm to call Ravi", "reminder", "call Ravi", at(2026, 12, 25, 15))):
        d = parse(said, now)
        assert d and (d["op"], d.get("kind"), d.get("what"), d.get("at")) == ("set", kind, what, want), (said, d, d and d.get("at") and datetime.fromtimestamp(d["at"]))
    for said, days, clock, first in (("remind me every day at 9 am to take my pills", list(range(7)), "09:00", at(2026, 12, 24, 9)),
                                     ("remind me to stretch every weekday at 4 pm", [1, 2, 3, 4, 5], "16:00", at(2026, 12, 23, 16)),
                                     ("every monday and thursday at 10 am remind me to call mum", [1, 4], "10:00", at(2026, 12, 24, 10)),
                                     ("remind me every morning to drink water", list(range(7)), "09:00", at(2026, 12, 24, 9)),
                                     ("remind me to water the plants every week on Monday at 9 am", [1], "09:00", at(2026, 12, 28, 9))):
        d = parse(said, now)
        assert d["every"] == {"type": "daily", "time": clock, "weekdays": days} and d["at"] == first, (said, d)
    for said, gap, words in (("remind me to drink water every hour", 3600, "Every hour"), ("remind me every 2 hours to drink water", 7200, "Every 2 hours"), ("remind me to stretch hourly", 3600, "Every hour"),
                             ("remind me every half an hour to look up", 1800, "Every 30 minutes"), ("remind me to blink every 90 minutes", 5400, "Every 90 minutes"), ("every hour remind me to stand", 3600, "Every hour")):
        d = parse(said, now)
        assert d["every"] == {"type": "every", "seconds": gap} and d["at"] == now + gap and routines.schedule_words(d["every"]) == words, (said, d)
    for said in ("remind me to call the bank", "what is a timer", "remind me what we decided", "add a reminder to my Google calendar at 5", "stop", "stop the music",
                 "remind me at 5 to call Sam in Todoist", "how do alarms work", "open the clock", "remind me of the meeting we had", "who invented the alarm clock",
                 "write a timer in python", "set a timer in my react app", "the timer is broken"):
        d = parse(said, now)
        assert d is None or d["what"] == "eggs", ("not a time set here", said, d)
    for said, word in (("remind me today at 1 pm to eat", "passed"), ("remind me at 25 to eat", "clock"), ("remind me on 31 June to eat", "date"),
                       ("set a timer for 0 minutes", "week"), ("set a timer", "couldn't read"), ("set a timer for 10 minutes and open Spotify", "by itself"),
                       ("remind me at sunset to look up", "couldn't read"), ("remind me every minute to breathe", "5 minutes"), ("remind me every 2 hours at 9 am to drink", "not both")):
        d = parse(said, now)
        assert d["op"] == "cant" and word in d["why"], (said, d)
    # what it can't do is said, never set for another time (2026-12-23: these rang once, or on the wrong day, or became a Google Task that never rings)
    for said in ("remind me on the 5th of every month to pay rent", "remind me on the 5th of each month to pay rent", "remind me to pay EMI on 5th of every month at 9 am", "remind me to submit the form before Friday", "remind me to take medicine every other day at 9 am",
                 "remind me to pay rent every month at 9 am", "remind me to take medicine every day until Sunday", "remind me to drink water every hour until 6 pm",
                 "remind me to take my medicine at 9 am and 9 pm", "remind me to call Sam at 5 and to email Neha at 6", "remind me to call Ravi between 5 and 6 pm",
                 "remind me to water the plants every 2 days at 9 am", "remind me to stretch twice a day", "remind me to call mom after lunch",
                 "remind me to call mom after 5", "remind me to pay rent on the 1st of every month", "remind me to call Sam in 10 mins and open YouTube"):
        d = parse(said, now)
        assert d and d["op"] == "cant" and "set nothing" in d["why"], ("can't be set: said so", said, d)
    for said in ("remind me to buy milk", "remind me to prepare for Friday's meeting", "remind me to thank everyone", "remind me to look at the report"):
        assert parse(said, now) is None, ("no time in it: not ours", said, parse(said, now))
    assert [parse(s, now)["op"] for s in ("what reminders do I have", "what are my timers", "how much time is left on my timer", "show my reminders", "list all my alarms")] == ["list"] * 5
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db = DB(Path(tmp) / "t.db")
        say = lambda text, t=now: answer(db, parse(text, t), t)  # noqa: E731
        assert say("what reminders do I have") == "You have no reminders set."
        assert say("remind me at 5 to call the bank") == "I'll remind you at 17:00: call the bank."
        assert say("remind me tomorrow at 9 to pay rent") == "I'll remind you tomorrow at 09:00: pay rent."
        assert say("set a timer for 10 minutes") == "Timer set for 10 minutes. It ends at 14:10."
        assert say("wake me up at 7") == "Alarm set tomorrow at 07:00."
        assert say("remind me every day at 9 pm to stretch") == "I'll remind you at 21:00: stretch. That repeats: " + routines.schedule_words(
            {"type": "daily", "time": "21:00", "weekdays": list(range(7))}) + "."
        assert say("how long is left on my timer", now + 60) == "Timer: 9 minutes left."
        assert say("whats on my reminders") == say("my reminders") == say("what reminders do I have") and say("any reminders today") == say("do I have any reminders today")
        assert say("what reminders do I have for tomorrow") == say("do I have any reminders tomorrow") == "“pay rent” tomorrow at 09:00.", say("what reminders do I have for tomorrow")
        assert say("do I have a reminder on Sunday") == "You have no reminders set for Sunday."
        assert say("don't remind me to call Ravi") == "There is no reminder like that set."
        assert say("remind me again in 10 minutes").startswith("Nothing rang") and say("snooze").startswith("Nothing rang")
        assert say("cancel the reminder").startswith("Which reminder?") and len(pending(db)) == 5, "not clear which: asked, none cancelled"
        assert say("cancel the reminder to pay rent") == "Cancelled: “pay rent” tomorrow at 09:00." and say("cancel the reminder about lunch") == "There is no reminder like that set."
        assert due(db, now + 599) == [] and [ring_words(r, now + 600) for r in due(db, now + 600)] == ["Your timer is up."] and due(db, now + 601) == [], "rung once"
        late = due(db, at(2026, 12, 26, 12))  # Monday was off for days: each once, and the daily one waits for its next time
        assert [ring_words(r, at(2026, 12, 26, 12)) for r in late] == [
            "Reminder: call the bank. That was for 23 December at 17:00: I wasn't running then.",
            "Reminder: stretch. That was for 23 December at 21:00: I wasn't running then.",
            "It's 12:00: wake up. That was for 24 December at 07:00: I wasn't running then."], [ring_words(r, at(2026, 12, 26, 12)) for r in late]
        assert [(r["text"], r["at"]) for r in pending(db)] == [("stretch", at(2026, 12, 26, 21))]
        assert say("cancel all reminders", at(2026, 12, 26, 12)).startswith("Cancelled: “stretch” at 21:00") and pending(db) == []
        assert say("remind me to drink water every hour") == "I'll remind you at 15:00: drink water. That repeats: Every hour."
        assert [r["at"] for r in due(db, now + 5 * 3600)] == [now + 3600] and [r["at"] for r in pending(db)] == [now + 6 * 3600], "hours the PC was off ring once"
        say("cancel all reminders")
        t1 = at(2026, 12, 26, 13)
        say("remind me in 1 minute to call Sam", t1)
        assert len(due(db, t1 + 61)) == 1 and say("remind me again in 10 minutes", t1 + 70) == "I'll remind you at 13:11: call Sam.", "the one that just rang, again"
        assert say("don't remind me to call Sam", t1 + 71) == "Cancelled: “call Sam” at 13:11." and pending(db) == []
        assert say("snooze it for 5 minutes", t1 + 80).startswith("I'll remind you at 13:06") and say("cancel all reminders", t1 + 81).startswith("Cancelled")
        assert say("snooze", t1 + 7200).startswith("Nothing rang"), "long over: not what is meant"
        say("set a timer for 10 minutes")
        say("remind me every weekday at 9 am to stand up")
        rows = shown(db, now)  # the Tasks page's: what, when, and Cancel on each
        assert [(r["kind"], r["what"]) for r in rows] == [("timer", "Timer"), ("reminder", "stand up")] and rows[0]["when"].startswith("ends at ") and " · " in rows[1]["when"], rows
        drop(db, rows[0]["id"])
        try:
            drop(db, rows[0]["id"])
            raise AssertionError("one that is gone can't be cancelled again")
        except KeyError:
            assert [r["what"] for r in shown(db, now)] == ["stand up"]
        db.c.close()
    print("reminders self-check: OK (times, repeats, what isn't ours, rung once, late ones said)")


if __name__ == "__main__":
    _selfcheck()
