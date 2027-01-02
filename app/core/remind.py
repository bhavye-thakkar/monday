"""Reminders, timers and alarms with a real clock behind them (2026-12-23). Until then "remind me at 5 to call the bank" and "set a timer for
10 minutes" matched no rule and went to an AI, which can only promise: nothing would have rung. Here the owner's words become a row in the
database, or a plain "I can't read that time"; never a promise. Monday._remind_loop rings what is due (Monday.ring): a message of Monday's
own, so the chat keeps it, the phone is told (core/notices.py), and the window says it out loud with a tone and a notification.

The time stands first or last ("remind me at 5 to call Sam", "remind me to call Sam at 5"), so a time inside what to remember stays in it
("in 10 minutes to check the 3 pm build"). Days and hours are read by core/google.py's own span and clock; a repeat's next time is
core/routines.py's. What names another app's list ("in Todoist", "to my Google calendar") isn't Monday's: None.

    python -m core.remind     self-check (no Monday: a made-up clock)
"""
import calendar
import functools
import re
import secrets
import time
import zoneinfo
from datetime import datetime, timedelta

from . import google, hinglish, routines

LATE_S = 90              # rung this long after its time (Monday was off, the PC asleep): it says so
KINDS = {"reminder": "reminder", "timer": "timer", "alarm": "alarm", "when": "reminder", "job": "command"}  # (job: a command that waits for its time, `later`)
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
_NTH = r"(?:the\s+)?(?:\d{1,2}(?:st|nd|rd|th)|last\s+day)"
_DAY_MON = rf"(?:the\s+)?(?:\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MON}|{_MON}\s+(?:the\s+)?\d{{1,2}}(?:st|nd|rd|th)?)"
_MONTHLY = (rf"(?:(?:every|each)\s+month\s+on\s+{_NTH}|(?:on\s+)?{_NTH}\s+(?:of\s+)?(?:every|each)\s+month|(?:every|each)\s+year\s+on\s+{_DAY_MON}|(?:on\s+)?{_DAY_MON}\s+(?:every|each)\s+year)")
_EVERY = (rf"(?:{_MONTHLY}|{re.sub('[?]P<gap>', '?:', _OFTEN)}|every\s+(?:day|weekday|weekend|{_PART}|(?:{_DAY})(?:(?:\s*,\s*|\s+and\s+|\s*,\s*and\s+)(?:{_DAY}))*(?:\s+{_PART})?)|daily|"
          rf"on\s+(?:weekdays|weekends|(?:{_DAY})s))")
_YEAR = r"(?:\s*,?\s+(?:of\s+)?20\d\d(?!\s*(?:[ap]\.?m\b|hours|hrs)|:))?"  # ("… on 15 august 2028 at 10 am" was set for tomorrow at 10 until 2026-12-24)
# the days whose date is the same every year (the owner is in India); in a reminder only after "on" or "at" ("buy a Christmas cake" names no day), and
# not with another day after it ("ask what we do on new year's eve tomorrow at 5 pm" is for tomorrow)
_FEASTS = {"christmas eve": (24, 12), "christmas": (25, 12), "new year eve": (31, 12), "new year": (1, 1), "republic day": (26, 1), "valentine": (14, 2), "independence day": (15, 8),
           "uttarayan": (14, 1), "gandhi jayanti": (2, 10)}
_FIXED = r"(?:christmas(?:\s+(?:day|eve))?|new\s+year(?:'?s)?(?:\s+(?:day|eve))?|republic\s+day|valentine'?s?(?:\s+day)?|independence\s+day|uttarayan|gandhi\s+jayanti)\b"
_MOVES = {"diwali": "diya", "deepavali": "diya", "deepawali": "diya", "holi": "colours"}  # on another day each year: notch.FESTIVALS has the dates
_FEAST = rf"(?:{_FIXED}|(?:{'|'.join(_MOVES)})\b)"
_DATE = rf"(?:on|at)\s+{_FEAST}(?!\s+(?:(?:on|this|next|coming)\s+)?(?:today|tonight|tomorrow|{_DAY})\b|\s+(?:on\s+)?(?:{_DAY_MON}\b|the\s+{_TH}|(?:the\s+)?day\s+after\s+tomorrow)|\s+(?:next\s+(?:week|month)|this\s+{_PART}|every|daily)\b|\s+(?:in|after)\s+{_DUR})|(?:on\s+)?(?:the\s+)?(?:\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MON}|{_MON}\s+(?:the\s+)?\d{{1,2}}(?:st|nd|rd|th)?){_YEAR}\b|on\s+the\s+{_TH}|(?:on\s+)?the\s+last\s+day\s+of\s+(?:the|this)\s+month"
_TIME = (rf"(?:(?:in|after)\s+{_DUR}|{_DUR}\s+from\s+now|{_EVERY}|{_DATE}|{_CLOCK}|(?:on\s+)?(?:(?:this|next|coming)\s+)?(?:{_DAY})(?:\s+{_PART})?|"
         rf"next\s+week(?:\s+on)?|today|tonight|(?:(?:on\s+)?(?:the\s+)?day\s+after\s+)?tomorrow(?:\s+{_PART})?|(?:this|in\s+the)\s+{_PART})")
_TIMES = rf"(?:{_DUR}\s+before\s+)?{_TIME}(?:\s*,?\s+{_TIME})*"
_TO = r"(?:to|about|that|of)"
_ASKS = tuple(re.compile(p, re.I) for p in (
    rf"^remind\s+me\s+(?P<when>{_TIMES})\s*,?\s+{_TO}\s+(?P<what>.+)$",
    rf"^remind\s+me\s+(?:{_TO}\s+)(?P<what>\S.*?)\s*,?\s+(?P<when>{_TIMES})$",
    rf"^(?P<when>{_TIMES})\s*,?\s+remind\s+me\s+{_TO}\s+(?P<what>.+)$",
    rf"^remind\s+me\s+(?P<when>{_TIMES})$"))
# Time words these rules don't read, still standing in what was to be remembered (2026-12-23: they were dropped, and "every other day at 9 am" rang once,
# "before Friday" on Friday, "at 9 am and 9 pm" at 9 pm): with a time after them the reminder isn't set, and the answer says so
_REPEATS = (r"\b(?:every|each|alternate)\s+(?:(?:other|single|second|third|few|\w+)\s+)?(?:seconds?|minutes?|mins?|hours?|hrs?|days?|nights?|mornings?|afternoons?|evenings?|"
            r"weeks?|weekdays?|weekends?|months?|quarters?|years?)\b|\b(?:once|twice|thrice|(?:\d+|three|four)\s+times)\s+(?:a|per|every|each)\s+\w+|\b(?:hourly|weekly|monthly|yearly)\b")
_LEFT = re.compile(rf"{_REPEATS}|\b(?:before|until|till|from|between|and|or|after|every|each|next)$|{_TIME}\s*,?\s+(?:and|or|until|till)\b", re.I)
# ...and those of a request with no time at the end that any rule reads ("after lunch", "every hour"): never handed on as a Google Task that won't ring
_UNREAD = re.compile(rf"{_REPEATS}|{hinglish.UNSURE}$|\b(?:at|after|before|by|around|until|till)\s+(?:{_NUM}\b|lunch|dinner|breakfast|work|school|sunset|sunrise|(?:{_DAY})\b(?!'))|"
                     rf"\bin\s+{_DUR}|{_TIME}\s+and\s+\w", re.I)
_TAIL_REPEAT = re.compile(rf"\s+({_EVERY})$", re.I)  # "at 9 am to take my medicine every day"
_TAIL_CLOCK = re.compile(rf"\s+(at\s+(?:\d{{1,2}}(?:[:.]\d{{2}})?(?:\s*(?:am|pm|a\.m\.?|p\.m\.?))?|noon|midnight|{_NUM}))$", re.I)  # "tomorrow to pay rent at 5 pm"; "by 6 pm" and "for 7 pm" are the thing's own
_TAIL_MORE = re.compile(rf"\band\s+(?:again\s+|then\s+)?(?:at|in)\s+(?:{_NUM}|\d)[^,]*$|\s(?:every|each)\s+(?:other\s+|second\s+|{_NUM}\s+)?(?:days?|weeks?|months?|years?)$", re.I)
# Short ways to say it (2026-12-24), as the rules above read them
_ORD = ("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth twenty-first twenty-second twenty-third "
        "twenty-fourth twenty-fifth twenty-sixth twenty-seventh twenty-eighth twenty-ninth thirtieth thirty-first").split()
# "at 6 30", "at six thirty", "until 630" (2026-12-29: "wake me up at 6 30" was refused, "remind me to stretch at 6 30 every day" was set for 9:00, "close Chrome at 10 45" looked for a program of that name)
_HOUR_WORDS, _ONES = "|".join(list(_N)[1:13]), "|".join(list(_N)[1:10])
_ENDS = rf"(?=\s*(?:$|[,;.!?]|[ap]\.?m\b|(?:at|to|about|on|by|and|then|or|for|that|today|tomorrow|tonight|every|each|daily|please|sharp|exactly|this|next|in\s+the|{_DAY})\b))"
_SPACED = re.compile(rf"\b(at|by|until|till|around|(?:alarm|reminder)s?(?:\s+clock)?\s+(?:for|to))\s+(\d{{1,2}}|{_HOUR_WORDS})\s+([0-5]\d|(?:twenty|thirty|forty|fifty)(?:[\s-]+(?:{_ONES}))?|{'|'.join(list(_N)[10:20])}|(?:oh|o|zero)[\s-]+(?:{_ONES}))" + _ENDS, re.I)
_COMPACT = re.compile(r"\b(at|until|till|alarms?(?:\s+clock)?\s+for)\s+([1-9]|[01]\d|2[0-3])([0-5]\d)" + _ENDS, re.I)
_NO_CLOCK = re.compile(r"\b(?:volume|brightness|zoom|speed|quality|resolution|video|server|port|localhost|percent|pages?|lines?|price|rupees|rs|dollars|temperature|fps|dpi|opacity|size|scale|rate|level)\b|[%₹$]", re.I)
_THEN = r"(?=\s*(?:$|,|(?:at|to|about|on|by|today|tomorrow|tonight)\b))"  # what may follow a time that is one: its day or hour, what to remember, nothing
_CLOCKS = (  # a time alone, whatever it is for: reminders, commands that wait and "shut down my pc" read it through here (2026-12-26: 21 of 81 everyday ways weren't read)
          (re.compile(r"\btoday\s+(?=(?:morning|afternoon|evening)\b(?!'))", re.I), "this "), (re.compile(r"\btoday\s+night\b(?!')", re.I), "tonight"), (re.compile(r"\b(at|by|until|till)\s+midday\b", re.I), r"\1 noon"),
          (re.compile(r"\bin\s+a\s+quarter\s+of\s+an\s+hour\b", re.I), "in 15 minutes"), (re.compile(r"\bin\s+a\s+few\s+min(?:ute)?s\b", re.I), "in 5 minutes"), (re.compile(r"\bin\s+a\s+few\s+(hours|days)\b", re.I), r"in 3 \1"),
          (re.compile(r"\b(at|by|around|for)\s+(\d{1,2})([0-5]\d)\s*(?=(?:am|pm|a\.m|p\.m)\b)", re.I), r"\1 \2:\3 "), (re.compile(r"\bat\s+([01]\d|2[0-3])([0-5]\d)\s*(?:hours|hrs)\b", re.I), r"at \1:\2"),  # ("at 530 pm": as the ear writes it)
          (re.compile(rf"\bat\s+(1[3-9]|2[0-3])\s+([0-5]\d){_THEN}", re.I), r"at \1:\2"), (re.compile(rf"({_CLOCK})\s+(?:sharp|exactly|on\s+the\s+dot){_THEN}", re.I), r"\1"))
_SHORT = (*_CLOCKS,
          # other words for the same (2026-12-30: "stop reminding me to drink water" stopped Monday's own work and the reminder went on; "alert me at 5 to leave" went to the chat, which can set nothing)
          (re.compile(r"^(?:please\s+)?(?:stop|quit)\s+reminding\s+me(?:\s+(?:every|each)\s+(?:\S+\s+)?\S+?)?\s+(?=(?:to|about|of|that)\b)", re.I), "don't remind me "),
          (re.compile(r"^(?:please\s+)?(?:stop|quit)\s+reminding\s+me(?:\s+(?:now|please|any\s?more))?$", re.I), "cancel my reminder"),
          (re.compile(r"^(?:don't|dont|do\s+not)\s+remind\s+me\s+(.+?)\s+(?:any\s?more|any\s+longer|ever\s+again|again)$", re.I), r"don't remind me \1"), (re.compile(r"^no\s+more\s+([\w ]+?)\s+reminders?$", re.I), r"cancel the \1 reminder"),
          (re.compile(rf"^(?:(?:please|can\s+you|could\s+you)\s+)*(?:alert|nudge|buzz|poke|ping|notify|prompt)\s+me\s+(?={_TIMES}(?:$|\s))(?!.*\b(?:if|when|whenever|once|unless|as\s+soon)\b)", re.I), "remind me "),
          (re.compile(rf"^(?:(?:please|can\s+you|could\s+you)\s+)*tell\s+me\s+(?=to\s+.+\s{_TIMES}$|{_TIMES}\s+to\s)", re.I), "remind me "),
          (re.compile(rf"^(?:make\s+sure\s+(?:that\s+)?i\s+(?:don't|do\s+not|never)\s+forget|(?:please\s+)?(?:don't|dont|do\s+not)\s+let\s+me\s+forget|help\s+me\s+(?:to\s+)?remember)\s+(?:(to|about)\s+)?(?=.*{_TIMES}(?:$|\s))", re.I),
           lambda m: f"remind me {(m[1] or 'about').lower()} "),
          (re.compile(rf"^i\s+(?:need|have|want|(?:'ve\s+)?got)\s+to\s+(.+\s{_TIMES}|{_TIMES}\s.+?)\s*,?\s+(?:so\s+)?(?:please\s+)?remind\s+me$", re.I), r"remind me to \1"),
          (re.compile(rf"\b({_DAY_MON}|on\s+the\s+{_TH})\s+(?={_PART}\b(?!'))", re.I), r"\1 in the "),  # ("on 30 december morning")
          (re.compile(rf"\bon\s+the\s+({'|'.join(sorted((x.replace('-', '[ -]') for x in _ORD), key=len, reverse=True))})(?=\s*(?:$|,|(?:at|to|about)\b|of\s+(?:{_MON}|next|the|this|every|each)\b))", re.I),
           lambda m: f"on the {_ORD.index(m[1].lower().replace(' ', '-')) + 1}th"),
          (re.compile(r"\b(?:at|by|on)\s+(?:the\s+)?end\s+of\s+(?:the|this)\s+month\b", re.I), "on the last day of this month"),
          (re.compile(rf"\b({_DUR})\s+from\s+today\b", re.I), r"in \1"), (re.compile(rf"^(remind\s+me\s+(?:to\s+.+\s+)?)(?:after\s+)?({_DUR})\s+later{_THEN}", re.I), r"\1in \2"),
          (re.compile(rf"\b(?:weekly|once\s+a\s+week)\s+on\s+(?=(?:{_DAY})\b)", re.I), "every "),
          (re.compile(r"^(?:get\s+me\s+up|make\s+sure\s+(?:that\s+)?i(?:'m|\s+am)\s+(?:up|awake))\s+(?=(?:at|by|in|on|tomorrow|every)\b)", re.I), "wake me up "),
          (re.compile(r"^(?:don't|dont|do\s+not)\s+let\s+me\s+(?:over)?sleep\s+(?:past|after|beyond)\s+(?=\w)", re.I), "wake me up at "),
          (re.compile(r"^(?:an?\s+|the\s+|my\s+)?(\d{1,2}(?::\d{2})?\s?(?:am|pm)|\d{1,2}:\d{2})\s+alarm$", re.I), r"set an alarm at \1"),
          (re.compile(r"^add\s+(\w+)\s+more\s+", re.I), r"add \1 "), (re.compile(r"^alarm\s+(?=(?:at|for|in)\b|\d)", re.I), "set an alarm "), (re.compile(rf"^(?:timer|countdown)\s+(?:for\s+|of\s+)?(?={_DUR}$)", re.I), "set a timer for "),
          (re.compile(rf"^(?:(?:set|start|run|give\s+me|do)\s+)?(?:an?\s+|the\s+)?(?:count\s?down\s+(?:for\s+|of\s+|from\s+)?({_DUR})|({_DUR})\s+count\s?down)$", re.I), lambda m: f"set a timer for {m[1] or m[2]}"),
          (re.compile(r"\b(?:at|by)\s+(?:the\s+)?end\s+of\s+(?:the\s+)?day\b", re.I), "at 6 pm"), (re.compile(r"\bthis\s+weekend\b", re.I), "on saturday"),
          (re.compile(rf"^((?:set|create|add|make|put|give\s+me|i\s+need)\s.*?\b(?:reminder|alarm))\s+for\s+(?={_FEAST}\s*(?:$|,|(?:at|to|about|in)\b))", re.I), r"\1 on "),  # (not "a reminder for Christmas shopping")
          (re.compile(rf"\b(?:the\s+day|a\s+day)\s+before\s+(?=(?:{_FEAST}|{_DAY_MON})\s*(?:$|,|(?:at|to|about)\b))", re.I), "1 day before "),
          (re.compile(rf"\b({_DUR}\s+before)\s+(?={_FEAST}\s*(?:$|,|(?:at|to|about)\b))", re.I), r"\1 on "),
          (re.compile(rf"\bevery\s+({_TH})(?:\s+of\s+(?:the|every|each)\s+month)?(?=\s*(?:$|,|(?:at|to|about)\b))", re.I), r"every month on the \1"),  # (not "every 2nd day")
          (re.compile(rf"^(?:every|each)\s+({_FIXED})\s*,?\s+remind\s+me\s+(?=to\b|about\b)", re.I), r"remind me every \1 "),  # ("every new year remind me to …" looked for a calendar)
          (re.compile(rf"\bevery\s+(?:year\s+(?:on|at)\s+)?({_FIXED})(?=\s*(?:$|,|(?:at|to|about)\b))", re.I), lambda m: "every year on {} {}".format(_feast(m[1])[0], _MONTHS[_feast(m[1])[1] - 1])))
_HOUR_SAID = r"(?:\d{1,2}(?:[:.]\d{2})?(?:\s*(?:[ap]\.?m\b\.?|o'?\s?clock))?|noon|midnight)"
_BARE = re.compile(rf"^remind\s+me\s+(?P<when>{_TIMES})\s*[,:]?\s+(?P<what>.+)$", re.I)  # "add a reminder tomorrow 9 am dentist": only after "add a reminder"
_LATER = re.compile(r"remind\s+me\s+(?:later|soon|some\s?time)\b|remind\s+me\s+(?:to|about)\s+.+\s+(?:later|soon)$", re.I)
_PLACE = re.compile(r"remind\s+me\s+(?:(?:to|about|that)\s+.+\s+)?(?:when(?:ever)?|once|as\s+soon\s+as)\s+(?:i|we)(?:'m|\s+am)?\s+(?:get|reach|arrive|leave|am|back|at|come|enter|near)\b(?!\s+(?:a|an|the)\s+(?:email|mail|message|call|reply))", re.I)
_UNSEEN = re.compile(r"remind\s+me\s+(?:(?:to|about)\s+(?!(?:ask|check|find|see|know|tell|say|decide|confirm|remember|figure|look|note|write|learn|read)\b)[^,]+?,?\s+)?(?:when(?:ever)?|once|as\s+soon\s+as)\s+"
                     r"(?:i|we|he|she|they|(?!(?:an?|the|my|our|is|are|was|to|it'?s?|this|that|every|per|in|on|at)\b)[a-z]+)\s+(?!(?:a|an|the|week|month|day|year|hour)\b)[a-z']+", re.I)
_SAYS_WHEN = ("I can set one day and time, or a repeat: on days of the week, or on one day of every month or year. That asks for something else, so I set nothing. Say each by itself, like "
              "“remind me every day at 9 am to take my pills” or “remind me every month on the 5th to pay rent”.")
_SET = re.compile(r"^(?:set|create|add|make|put|give\s+me|i\s+need)\s+(?:me\s+)?(?:up\s+)?(?:an?\s+|the\s+)?(?:new\s+)?reminder\s+(?:for\s+(?=" + _TIME + r"))?", re.I)
_TIMER = re.compile(rf"^(?:(?:set|start|put|make|create|give\s+me|i\s+need|run)\s+(?:on\s+)?(?:me\s+)?(?:an?\s+|the\s+)?)?(?:(?P<a>{_DUR})\s+)?(?:(?P<name>\w+)\s+)?timer"
                    rf"(?:\s+(?:for|of)\s+(?P<b>{_DUR}))?(?:\s+(?:for|to|called|named)\s+(?:the\s+|my\s+)?(?P<what>.+))?$", re.I)
# "a timer for the eggs, 8 minutes", "timer for pasta 10 minutes": its length last (2026-12-24)
_TIMER_LAST = re.compile(rf"^(?:(?:set|start|put|make|create|give\s+me|i\s+need|run)\s+(?:on\s+)?(?:me\s+)?(?:an?\s+|the\s+)?)?timer\s+(?:for|to|called|named)\s+(?:the\s+|my\s+)?(?!{_DUR})"
                         rf"(?P<what>[^,]{{1,60}}?)\s*,?\s+(?:(?:for|of|in)\s+)?(?P<b>{_DUR})$", re.I)
_ALARM = re.compile(rf"^(?:(?:set|create|add|make|put)\s+(?:me\s+)?(?:up\s+)?(?:an?\s+|the\s+|my\s+)?alarm(?:\s+clock)?|(?P<wake>wake\s+me(?:\s+up)?))\s+(?P<when>{_TIMES})"
                    rf"(?:\s+(?:to|for|called)\s+(?P<what>.+))?$", re.I)
_ALARM_FOR = re.compile(r"^(?:(?:set|create|add|make|put)\s+(?:me\s+)?(?:up\s+)?)?(?:an?\s+|the\s+|my\s+)?(?:new\s+)?alarm(?:\s+clock)?\s+for\s+", re.I)
_LIST_DAY = re.compile(rf"\s+(?:(?:set\s+)?(?:for|on)\s+)?(?P<day>today|tonight|tomorrow|(?:this\s+|next\s+)?(?:{_DAY}))$", re.I)
_DONT = re.compile(r"^(?:don't|dont|do\s+not)\s+remind\s+me\s+(?:to|about|of|that)\s+(?P<what>.+)$", re.I)
# One that is set, moved (2026-12-24): "move my 5 pm reminder to 6", "push the alarm back by 10 minutes", "add 5 minutes to the timer"
_HOURS = rf"(?:at\s+)?(?:\d{{1,2}}(?:[:.]\d{{2}})?|{'|'.join(list(_N)[1:13])})(?:\s*(?:am|pm|a\.m\.?|p\.m\.?))?(?=$|\s*,?\s+{_TIME})"
_WHICH = r"(?:my|the|that|this)\s+(?P<next>next\s+)?(?:(?P<name>[\w: '’]+?)\s+)?(?P<kind>reminder|alarm|timer)"
_MOVE = (re.compile(rf"^(?:move|change|shift|push|reschedule|postpone|delay|update|extend)\s+{_WHICH}(?:\s+(?:to|about|for|at|from)\s+(?P<what>.+?))??\s+(?:(?:back|out)\s+)?"
                    rf"(?:(?:by\s+)?(?P<len>{_DUR})(?:\s+(?P<early>earlier|sooner)|\s+later)?|to\s+(?P<whole>{_DUR})|(?:to|till|until|for|at)\s+(?P<to>{_HOURS}(?:\s*,?\s+{_TIMES})?|{_TIMES}))$", re.I),
         re.compile(rf"^add\s+(?P<len>{_DUR})\s+(?:to|on)\s+{_WHICH}$", re.I))
_RANG = re.compile(r"^(?:(?:did|have)\s+i\s+miss(?:ed)?\s+(?:any|an?|my|the)\s+(?P<a>reminder|alarm|timer)s?|(?:what|which)\s+(?P<b>reminder|alarm|timer)s?\s+(?:(?:did|have)\s+i\s+miss(?:ed)?|rang|went\s+off)|"
                   r"(?:(?:any|my|show(?:\s+me)?(?:\s+my)?)\s+)?missed\s+(?P<c>reminder|alarm|timer)s?|did\s+(?:my|the|any|an?)\s+(?P<d>reminder|alarm|timer)s?\s+(?:already\s+)?(?:ring|go\s+off))(?:\s+(?:today|this\s+morning|last\s+night|yet))?$", re.I)
_LAST = re.compile(r"^(?:(?:what(?:'s|\s+is|\s+was)|show(?:\s+me)?|tell\s+me|read(?:\s+me)?)\s+(?:my|the|your)\s+last\s+(?P<a>reminder|alarm)(?:\s+(?:about|for|that\s+rang))?|(?:what|which)\s+(?P<b>reminder|alarm)\s+(?:just\s+rang|rang\s+last|was\s+that)|"
                   r"what\s+(?:did\s+you\s+(?:just|last)\s+remind\s+me\s+(?:of|about)|was\s+that\s+(?P<c>reminder|alarm)(?:\s+(?:about|for))?))(?:\s+just\s+now)?$", re.I)  # (2027-01-01: "what was my last reminder" went to the calendar)
_AGAIN = re.compile(rf"^(?:snooze(?:\s+(?:it|that|this|(?:the|my|that|this)\s+(?:alarm|reminder|timer)))?|remind\s+me\s+(?:(?:about|of)\s+(?:it|that|this)\s+)?again)"
                    rf"(?:\s+(?:(?:for|until|till)\s+)?(?:(?P<len>{_DUR})|(?P<when>{_TIMES})))?$", re.I)
AGAIN_S, JUST_RANG_S = 600, 3600  # "snooze" with no length; one that rang longer ago than this isn't what "again" means
_LIST = re.compile(r"^(?:(?:what|which)\s+(?:are\s+(?:my|the)\s+)?(?:reminders|timers|alarms)(?:\s+(?:do\s+i\s+have|are\s+(?:set|on|running|there)|have\s+i\s+set))?(?:\s+set)?|"
                   r"(?:what\s+are|show(?:\s+me)?|list|tell\s+me|read(?:\s+me)?)\s+(?:all\s+)?(?:my\s+|the\s+)?(?:reminders|timers|alarms)|(?:what(?:'?s|\s+is)\s+(?:on|in)\s+)?my\s+(?:reminders|timers|alarms)(?:\s+list)?|"
                   r"(?:(?:do\s+i\s+have|are\s+there)\s+)?(?:any|an?)\s+(?:reminders?|timers?|alarms?)(?:\s+set)?|"
                   r"(?:how\s+(?:much\s+(?:time|longer)|long)\s+(?:is\s+|do\s+i\s+have\s+)?(?:left|remaining|more)?\s*(?:is\s+)?(?:left\s+)?(?:on|for|in)\s+(?:the|my)\s+timer)|"
                   r"(?:what(?:'?s|\s+is)|show(?:\s+me)?|tell\s+me)\s+(?:my|the)\s+next\s+(?:reminder|timer|alarm)|which\s+(?:reminder|timer|alarm)\s+(?:is|rings|comes)\s+(?:up\s+)?next|"
                   r"(?:(?:for|at)\s+)?(?:when(?:'?s|\s+is|\s+does)|what\s+time(?:'?s|\s+is|\s+does))\s+(?:my|the)\s+(?:next\s+)?(?:reminder|timer|alarm)(?:\s+(?:go\s+off|ring|end|set(?:\s+(?:for|to|at))?))?|"
                   r"how\s+many\s+(?:reminders|timers|alarms)(?:\s+(?:do\s+i\s+have|are\s+(?:there|set|on|running)|have\s+i\s+set))?(?:\s+(?:set|now))?|"
                   r"what(?:'?s|\s+is)\s+(?:my|the)\s+(?:next\s+)?(?:alarm|reminder|timer)\s+set\s+(?:for|to|at))$", re.I)
# "Don't disturb me until 5 pm" (2026-12-24). "Be quiet" alone is Monday's voice, and focus mode is about the other apps
# ...and so is Windows' own switch: "turn on do not disturb" stays the screen's, as before
_QUIET = re.compile(r"^(?:(?P<off>(?:end|stop|cancel)\s+(?:the\s+)?quiet\s+time|you\s+(?:can|may)\s+(?:disturb|notify)\s+me(?:\s+(?:again|now))*)|"
                    r"(?P<ask>are\s+you\s+(?:being\s+|staying\s+)?quiet(?:\s+now)?|how\s+long\s+(?:are\s+you|will\s+you\s+be)\s+(?:staying\s+)?quiet)|"
                    r"(?:(?:please\s+)?(?:do\s+not|don'?t)\s+disturb(?:\s+me)?|(?:hold|pause|silence|mute)\s+your\s+notifications)"
                    r"(?:\s+(?P<how>until|till|for)\s+(?P<when>.+))?|(?:(?:be|stay|keep)\s+quiet|leave\s+me\s+alone)\s+(?P<how2>until|till|for)\s+(?P<when2>.+)|"
                    # ("stop notifications for an hour" stopped Monday's own work until 2026-12-28; without a time, or for one app, it's Windows' switch)
                    r"(?:please\s+)?(?:(?P<all>(?:stop|pause|silence|mute|hold|block|no|(?:turn|switch)\s+off)\s+(?:all\s+)?(?:of\s+)?(?:the\s+|my\s+)?notifications|silence\s+everything)|(?:do\s+not|don'?t)\s+notify\s+me)"
                    r"\s+(?P<how3>until|till|for(?=\s+(?!.*\bfor\b)(?:\S+\s+){0,3}(?:min(?:ute)?s?|hours?|hrs?)$))\s+(?P<when3>.+))$", re.I)
_TIMED = re.compile(rf"\bat\s+(?!an?\b){_NUM}\b|\d[:.]\d\d|\bfrom\s+now\b|\bin\s+\d|\d\s*(?:[ap]\.?m\b|o'?\s?clock)|\b{_NUM}\s+o'?\s?clock|\d(?:st|nd|rd|th)\b|\b{_MON}\s+\d|\d\s+{_MON}\b|\b(?:noon|midday|midnight|tonight|tomorrow|morning|afternoon|evening|night|(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b", re.I)
QUIET_S = 3600  # said without an end: an hour, never for good (a forgotten one would hide every notice)
_NEXT = re.compile(r"\bnext\s+(?:reminder|timer|alarm)\b", re.I)
# A stopwatch (2026-12-24): when it was started, kept as a setting, so a restart of Monday doesn't stop it
_WATCH = re.compile(r"^(?:(?P<start>(?:start|begin|run|set|restart|reset)\s+(?:a\s+|the\s+|my\s+)?(?:new\s+)?stop\s?watch)|(?P<stop>(?:stop|end|cancel|finish)\s+(?:the\s+|my\s+)?stop\s?watch)|"
                    r"(?:(?:check|show|read)\s+(?:me\s+)?(?:the\s+|my\s+)?|(?:what(?:'s|\s+is)|what\s+does)\s+(?:the\s+time\s+)?(?:on\s+)?(?:the\s+|my\s+)|how\s+(?:long|much\s+time)\s+(?:is\s+|has\s+)?(?:on\s+)?(?:the\s+|my\s+)?)"
                    r"stop\s?watch(?:\s+(?:say|at|show|running|been\s+running|now))*)$", re.I)
# Asked about one that is set, or told something about it (2026-12-26): a chat AI answered these, which can't see the list and could only guess
_KIND_WORD = r"(?:reminder|timer|alarm)"
_IS_SET = re.compile(rf"^(?:(?:is|are)\s+(?:my|the|that)\s+{_KIND_WORD}s?\s+(?:still\s+)?(?:set|on|running|active|there)|is\s+there\s+(?:still\s+)?an?\s+{_KIND_WORD}(?:\s+(?:set|on|running))?|(?:did|have)\s+you\s+set\s+(?:my|the|an?|that)\s+{_KIND_WORD}|"
                     rf"how\s+(?:long|much\s+(?:time|longer))(?:\s+(?:is|do\s+i\s+have))?(?:\s+(?:is\s+)?left)?\s+(?:until|till|before|to|on)\s+(?:my|the)\s+(?:next\s+)?{_KIND_WORD}(?:\s+(?:rings|goes\s+off|ends|is\s+up))?)$", re.I)
_SKIP = re.compile(r"^(?:(?:skip|cancel|stop|turn\s+off|switch\s+off|disable|delete|remove)\s+(?:(?:my|the)\s+)?(?:(?P<day>today|tonight|tomorrow)(?:'s)?\s+(?P<k>alarm|reminder)|(?P<next>next)\s+(?P<k2>alarm|reminder)|(?P<k3>alarm|reminder)\s+(?:for\s+)?(?P<day2>today|tonight|tomorrow))|"
                   r"(?:no|i\s+(?:don'?t|do\s+not)\s+need\s+(?:an|my|the))\s+(?P<k4>alarm)\s+(?:for\s+)?(?P<day3>today|tonight|tomorrow)|(?:don'?t|do\s+not)\s+wake\s+me(?:\s+up)?\s+(?P<day4>today|tomorrow))$", re.I)
_BACK_ON = re.compile(r"^(?:(?:turn|switch|put)\s+(?:my|the|that)\s+(?P<k>alarm|reminder)\s+(?:back\s+)?on(?:\s+again)?|(?:turn|switch)\s+(?:back\s+)?on\s+(?:my|the|that)\s+(?P<k2>alarm|reminder)(?:\s+again)?|"
                      r"(?:bring|put)\s+(?:back\s+(?:my|the|that)\s+(?P<k3>alarm|reminder)|(?:my|the|that)\s+(?P<k4>alarm|reminder)\s+back))$", re.I)
_REPEAT = re.compile(r"^(?:(?:repeat|ring)\s+(?:my|the|that)\s+(?P<k>alarm|reminder)|make\s+(?:my|the|that)\s+(?P<k2>alarm|reminder)\s+(?:repeat|ring))\s+(?P<to>every\s+.+|daily|(?:on\s+)?weekdays|(?:on\s+)?weekends)$", re.I)
_TIMER_HOLD = re.compile(r"^(?:(?P<on>resume|unpause|continue|carry\s+on\s+with)|pause|hold|freeze)\s+(?:my|the|that|this)\s+timer$", re.I)
# "set two timers for 5 and 10 minutes" (the agent went to the Clock app), "a timer for 5 minutes and another for 10" (it "couldn't read a time in that", 2026-12-26)
_TIMERS = re.compile(rf"^(?:set|start|put|make|create|run)\s+(?:on\s+)?(?:me\s+)?(?:(?:(?P<n>two|three|four|five|[2-5]|some|a\s+few)\s+)?timers\s+(?:for|of|at)\s+|(?:an?|one)\s+timer\s+(?:for|of)\s+(?={_DUR}(?:\s*,)?\s+and\s+(?:another|an?|one|a\s+second)\b)|(?P<n2>two|three|four|five|[2-5])\s+timers\s*[,:]?\s+(?=\d))(?P<all>.+)$", re.I)
# "set alarms for 6:30 and 7 am", "wake me up at 6 and 6:30" (2026-12-29: a chat answered, or no time could be read)
_ONE_AT = rf"(?:\d{{1,2}}(?:[:. ][0-5]\d)?|{_HOUR_WORDS})(?:\s*[ap]\.?m\b\.?)?"
_ALARMS = re.compile(rf"^(?:(?:set|create|add|make|put)\s+(?:me\s+)?(?:up\s+)?)?(?:(?:(?P<n>two|three|four|five|[2-5]|some|a\s+few)\s+)?(?:alarms|an?\s+alarm|one\s+alarm)\s+(?:for|at)|wake\s+me(?:\s+up)?\s+at)\s+"
                     rf"(?P<all>{_ONE_AT}(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+)(?:again\s+)?(?:another\s+(?:one\s+)?|(?:an?|one)\s+(?=(?:at|for)\s))?(?:(?:at|for)\s+)?{_ONE_AT})+)(?P<rest>\s+(?:tomorrow|today|tonight|every|each|daily|on|this|next)\b.*)?$", re.I)
_TIMER_AGAIN = re.compile(r"^(?:(?:restart|reset)\s+(?:my|the|that)\s+timer|(?:start|run|set)\s+(?:(?:my|the|that)\s+timer|the\s+same\s+timer)\s+again)$", re.I)
_CANCEL = re.compile(r"^(?P<verb>cancel|stop|delete|remove|clear|turn\s+off|switch\s+off|shut\s+off|disable|silence|mute|shut\s+up|end|forget)\s+(?P<all>all\s+(?:of\s+)?|every\s+)?(?:my\s+|the\s+|that\s+|this\s+)?(?:(?P<name>[\w: '’]+?)\s+)?"
                     r"(?P<kind>reminder|timer|alarm)(?P<many>s)?(?:\s+(?:to|about|for|at|called)\s+(?P<what>.+))?$", re.I)
# Asked for, and no rule above reads it (a time put another way, a second request in the same breath): said so, never left to an AI's promise
_MEANT = re.compile(r"^(?:remind\s+me\s+(?:in|at|on|by|after|every|tomorrow|today|tonight|this|next)\b|(?:set|start)\s+(?:me\s+)?(?:an?\s+|the\s+)?(?:new\s+)?(?:timer|alarm|reminder)\b|"
                    r"wake\s+me\s+(?:up\s+)?(?:at|in|by|on|before|after|around|when|tomorrow)\b)(?!.*\b(?:app|code|project|script|website|component|function|python|javascript|react)\b)", re.I)
_ELSEWHERE = re.compile(r"\b(?:google|todoist|calendar|outlook|notion|apple|iphone|microsoft\s+to\s?-?do|clock\s+app|windows\s+clock)\b", re.I)


def later(c, now=None):
    """“play lofi at 6 pm”, "in 10 minutes open Chrome", "every day at 9 am open Chrome" -> {"op": "set", "kind": "job", "what": the command, "at", "every", "bare"}, or None. The time as a reminder's
    is read (parse). bare: "at 6" with nothing after it. loose: only a day or a part of it, once ("play see you tomorrow" is a song, never that). Which commands may wait is the router's to say."""
    c = re.sub(r"\s+", " ", (c or "").replace("’", "'")).strip(" .!?,")
    c = clock_words(c) if len(c) <= 200 else c
    if len(c) > 200 or re.search(r"\bremind|\b(?:timer|alarm|snooze)", c, re.I):
        return None
    first = re.match(rf"(?P<when>{_TIMES})\s*,?\s+(?P<what>\S.*)$", c, re.I)
    d = parse(f"remind me {first['when']} to {first['what']}" if first else f"remind me to {c}", now)
    what = (d or {}).get("what") or ""
    if not d or d["op"] != "set" or not what or what.lower() not in c.lower():
        return None
    if not first and re.search(r"\b(?:for|by|of|from|about|until|till|before|after|since)$", what, re.I):
        return None  # ("make a presentation about sales for tomorrow at 10", "research tea by friday at 5 pm": what it is for, or due by, 2026-12-28; it was started only then, its subject cut off)
    when_ = c.lower().replace(what.lower(), " ", 1)
    clocked = re.search(rf"\b(?:in|after|every)\s+{_DUR}|\bfrom\s+now\b|\bat\s+\S|\bat\s+(?:noon|midnight)\b", when_, re.I)
    if not clocked and (len(what.split()) < 2 or not d.get("every") and re.match(r"(?:play|search|google|find|type|write|say)\b", what, re.I) or re.search(r"\b(?:i|we|he|she|they|that|which|who)\b", what, re.I) or not d.get("every") and not re.search(rf"\btonight\b|\btomorrow\b|\b(?:this|the)\s+{_PART}\b", when_)):
        return None  # ("every hour", "every morning", "tomorrow morning" are times too, 2026-12-28: "open Spotify tomorrow morning" opened it at once)
    if re.search(r"\bat\s", when_) and re.search(r"\b(?:i|we|he|she|they|that|which|who|from|sent|saved|made|taken|received|came|scheduled)\b", what, re.I) and not first:
        return None  # ("open the file I saved at 5 pm": the time is the file's)
    return {**d, "kind": "job", "bare": bool(re.search(rf"\bat\s+{_NUM}\s*$", when_, re.I)), "loose": not clocked and not d.get("every")}


def spaced(c):
    """A clock time said or typed without its colon, with it: "at 6 30", "at six thirty", "at 630" -> "at 6:30"."""
    def full(m):
        mins = [_N[w] for w in re.split(r"[\s-]+", m[3].lower()) if w in _N] if not m[3].isdigit() else [int(m[3])]
        h = int(m[2]) if m[2].isdigit() else _N[m[2].lower()]
        return f"{m[1]} {h}:{sum(mins):02d}" if h < 24 else m[0]
    c = _SPACED.sub(full, c)
    c = re.sub(r"\b(my|the|that)\s+(\d{1,2})\s+([0-5]\d)(?=(?:\s*[ap]\.?m\.?)?\s+(?:alarm|reminder)\b)", r"\1 \2:\3", c, flags=re.I)  # ("cancel my 6 30 alarm")
    return c if _NO_CLOCK.search(c) and not re.search(r"\b(?:remind|alarm|wake\s+me)", c, re.I) else _COMPACT.sub(r"\1 \2:\3", c)


def clock_words(c):
    """A command with its time as _CLOCK and _DUR read it: "shut down at 1130 pm sharp" -> "shut down at 11:30 pm"."""
    c = spaced(c)
    for rx, full in _CLOCKS:
        c = rx.sub(full, c)
    return _said(c)


def _said(c):
    """The ways a clock time is said, as the rules above read it: "half past five" 5:30, "quarter to 6" 5:45, "9 at night" 9 pm, "8 in the morning" 8 am."""
    n = lambda w: int(w) if w.isdigit() else _N[w.lower()]  # noqa: E731
    c = re.sub(rf"\bhalf\s+past\s+({_NUM})\b", lambda m: f"{n(m[1])}:30", c, flags=re.I)
    c = re.sub(rf"\b(?:a\s+)?quarter\s+past\s+({_NUM})\b", lambda m: f"{n(m[1])}:15", c, flags=re.I)
    # "every weekday morning", "every weekday evening at 7" (2026-12-28: no time could be read in them, and "open Spotify every weekday morning" opened a program of that name)
    c = re.sub(rf"\b(every\s+(?:weekday|weekend|{_DAY}))\s+(morning|afternoon|evening|night)(?:\s+at\s+({_NUM}|\d{{1,2}}:\d\d)(\s*[ap]\.?m\b)?)?(?![\w:])(?!\s+at\b)",
               lambda m: f"{m[1]} at " + (m[3] + m[4] if m[4] else _with_part(m[3], m[2].lower() if m[2].lower() != "night" else "") if m[3] else {"morning": "9 am", "afternoon": "3 pm", "evening": "6 pm", "night": "8 pm"}[m[2].lower()]), c, flags=re.I)
    c = re.sub(rf"\b(?:a\s+)?quarter\s+to\s+({_NUM})\b", lambda m: f"{(n(m[1]) - 2) % 12 + 1}:45", c, flags=re.I)
    c = re.sub(rf"\b({_NUM}|\d{{1,2}}:\d{{2}})\s+(?:o'?\s?clock\s+)?(?:at\s+night|in\s+the\s+(morning|afternoon|evening))\b", lambda m: _with_part(m[1], m[2]), c, flags=re.I)
    c = re.sub(r"^((?:.*\s)?(?:timer|alarm)\b.*?)\s+and\s+(?:call|name|label)\s+it\s+", r"\1 called ", c, flags=re.I)  # ("set a timer for 5 minutes and call it pasta")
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
    if re.search(r"\bnew\s+year(?:'?s)?\s+eve\b", t):  # ("on new year's eve at 12": nobody means noon)
        t = re.sub(r"\bat\s+(?:12|twelve)\b(?!\s*(?:[:.]\s*\d|noon|[ap]\.?m\b))", "at 12 am", t)
    late = re.search(r"\bmidnight\b|\b12(?:[:.]\d\d)?\s*(?:am\b|a\.m)", t)

    def named_day(m):  # midnight on New Year's Eve is the one that begins the 1st
        if moves := _moving(m[0], datetime.fromtimestamp(now)):
            return f"on {moves.day} {_MONTHS[moves.month - 1]} {moves.year}"
        if any(x in m[0] for x in _MOVES):
            raise ValueError("I don't have that festival's date yet. Say the date itself.")
        d, mo = _feast(m[0])
        d, mo = (d + 1, mo) if late and m[0].endswith("eve") and d < 31 else (1, 1) if late and m[0].endswith("eve") else (d, mo)
        return f"on {d} {_MONTHS[mo - 1]}"
    if not re.search(rf"\b(?:today|tonight|tomorrow|next\s+(?:week|month)|{_DAY})\b|\b{_DAY_MON}\b|\bon\s+the\s+{_TH}|\b(?:in|after)\s+{_DUR}", t):
        t = re.sub(rf"\b(?:on|at)\s+{_FEAST}", named_day, t)  # ("add christmas party tomorrow at 7 pm": the feast is the party's name)
    m = re.match(rf"({_DUR})\s+before\s+(.+)$", t)
    if m:  # "10 minutes before 5 pm"
        at, every = when(m[2], now, wake)
        if every:
            raise ValueError("I can't count back from a repeat. Say the time itself.")
        at -= seconds(m[1])
        if at <= now:
            raise ValueError(f"{say_time(at, now)} has already passed.".capitalize())
        return at, None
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
    m = re.search(_MONTHLY, t)
    if m:
        n, month = re.search(r"\d{1,2}", m[0]), next((i for i, x in enumerate(_MONTHS, 1) if re.search(rf"\b{x[:3]}", m[0])), None)
        n = int(n[0]) if n else 31
        if not 1 <= n <= (calendar.monthrange(2028, month)[1] if month else 31):
            raise ValueError("The calendar has no such date.")
        every = {"type": "monthly", "time": f"{h + 12 if not sure and h < 7 else h:02d}:{mi:02d}", "day": n, **({"month": month} if month else {})}
        return routines.next_occurrence(every, now), every
    m = re.search(_EVERY, t)
    if m:
        e = m.group(0)
        days = [1, 2, 3, 4, 5] if "weekday" in e else [0, 6] if "weekend" in e else [(i + 1) % 7 for i, d in enumerate(google.WEEKDAYS) if d in e] or list(range(7))
        every = {"type": "daily", "time": f"{h + 12 if not sure and h < 7 else h:02d}:{mi:02d}", "weekdays": sorted(days)}
        return routines.next_occurrence(every, now), every
    day, named = base.replace(hour=0, minute=0, second=0, microsecond=0), True
    m = re.search(rf"(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MON})\b|\b({_MON})\s+(?:the\s+)?(\d{{1,2}})(?!\d|:)|on the (\d{{1,2}})(?:st|nd|rd|th)(?!\s+(?:of\s+)?{_MON}\b)", t)  # ("on the 2nd of february" was 2 january until 2026-12-26)
    year = m and re.match(rf"(?:st|nd|rd|th)?{_YEAR}", t[m.end():])
    year = re.search(r"20\d\d", year[0]) if year else None
    span = google.span(t, base.astimezone())
    if re.search(r"\blast\s+day\s+of\s+(?:the|this)\s+month\b", t):
        day = day.replace(day=calendar.monthrange(day.year, day.month)[1])
    elif m:
        n = int(m[1] or m[4] or m[5])
        month = next((i for i, x in enumerate(_MONTHS, 1) if (m[2] or m[3] or "").startswith(x[:3])), None)
        try:
            day = datetime(int(year[0]), month, n) if year and month else _date(day, n, month)
        except ValueError:
            raise ValueError("The calendar has no such date.")
    elif span and re.search(rf"\b(?:today|tomorrow|next\s+week|{_DAY})\b", t):
        day = datetime(*span[0].timetuple()[:3])
    else:
        named = bool(part)
    if named and not sure and 1 <= h <= 6:
        h += 12
    at = day.replace(hour=h, minute=mi)
    if at.timestamp() <= now and h < 6 and "tonight" in t:  # "tonight at midnight", "tonight at 1 am": the night's other half
        at += timedelta(days=1)
    if at.timestamp() <= now and part and not clock and re.search(r"\b(?:today|tonight|this)\b", t):  # "this evening" at half past six (2026-12-28: "18:00 has already passed"): in an hour, to the quarter, while it is evening
        end = (day + timedelta(hours={"morning": 12, "afternoon": 17, "evening": 22, "night": 24}[part])).timestamp()
        at = datetime.fromtimestamp(min(-(-(now + 3600) // 900) * 900, end)) if end - now > 300 else at
    if at.timestamp() <= now and not re.search(r"\b(?:today|tonight|this)\b", t):  # it has passed: the next one there is
        if re.search(rf"\b(?:{_DAY})\b", t):
            at += timedelta(days=7)
        elif not m:
            at += timedelta(hours=12) if not sure and h < 12 and at.timestamp() + 43200 > now else timedelta(days=1)
    if at.timestamp() <= now:
        raise ValueError(f"{say_time(at.timestamp(), now)} has already passed.".capitalize())
    return at.timestamp(), None


def _in_words(c):
    """"15/8/2027" and "2027-08-15" as "15 august 2027", the day first as it is written in India; anything else as it stands."""
    def said(m):
        d, mo, y = (int(x) for x in (m.group(1, 2, 3) if m[1] else m.group(6, 5, 4)))
        return f"{d} {_MONTHS[mo - 1]} {y}" if 1 <= mo <= 12 and 1 <= d <= 31 else m[0]
    c = re.sub(rf"\b(for|in|after)\s+(?:about|around|roughly|approximately|like)\s+(?={_DUR})", r"\1 ", c, flags=re.I)
    c = re.sub(r"\bthree\s+quarters\s+of\s+an\s+hour\b", "45 minutes", c, flags=re.I)
    c = re.sub(r"\b(twenty|thirty|forty|fifty)[\s-]+(one|two|three|four|five|six|seven|eight|nine)\b", lambda m: str(_N[m[1].lower()] + _N[m[2].lower()]), c, flags=re.I)  # ("twenty five minutes" was 5)
    return re.sub(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](20\d\d)\b|\b(20\d\d)-(\d{1,2})-(\d{1,2})\b", said, c)


def _moving(text, today, year=None):
    """The day Diwali or Holi is on: the next one, or that year's. None when `text` names neither, or the table ends before it."""
    from .notch import FESTIVALS
    what = next((v for k, v in _MOVES.items() if re.search(rf"\b{k}\b", text.lower())), None)
    days = sorted(datetime(*d) for d, v in FESTIVALS.items() if v == what)
    return next((d for d in days if (d.year == year if year else d.date() >= today.date())), None)


def _feast(text):
    """(day, month) of a day with a name in `text`, else (None, None)."""
    t = re.sub(r"\s+", " ", text.lower().replace("'s", "").replace("years", "year"))
    return next((v for k, v in _FEASTS.items() if k in t), (None, None))


SOME_DAY = (rf"(?:the\s+)?(?:(?:\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MON}|{_MON}\s+(?:the\s+)?\d{{1,2}}(?:st|nd|rd|th)?)(?:\s*,?\s+(?:of\s+)?\d{{4}})?|\d{{1,2}}[/.-]\d{{1,2}}[/.-]20\d\d|"
            rf"{_FEAST}(?:\s+(?:in\s+)?20\d\d|\s+(?:this|next|last)\s+year)?|end\s+of\s+(?:the|this)\s+(?:year|month|week))")


# A day said from today: "next friday", "in 10 days", "yesterday"
NEAR_DAY = (rf"(?:tomorrow|yesterday|(?:the\s+)?day\s+(?:after\s+tomorrow|before\s+yesterday)|(?:(?:this(?:\s+coming)?|next|last|coming)\s+)?(?:mon|tues|wednes|thurs|fri|satur|sun)day|"
            rf"in\s+(?:\d{{1,3}}|an?|{'|'.join(_N)})\s+(?:day|week|month|year)s?|(?:\d{{1,3}}|an?|{'|'.join(_N)})\s+(?:day|week|month|year)s?\s+(?:from\s+(?:now|today)|ago))")


def near_day(text, now=None):
    """The date NEAR_DAY's words are on. A weekday ahead is the one a reminder said the same way would be set for (`when`)."""
    now, t = now or time.time(), " ".join(text.lower().split())
    today = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    fixed = {"tomorrow": 1, "yesterday": -1, "day after tomorrow": 2, "day before yesterday": -2}.get(t.removeprefix("the "))
    m = re.match(rf"(?:in\s+)?({_NUM})\s+(day|week|month|year)s?\b(?!\s+(?:after|before))", t)
    if fixed is None and m and m[2] in ("month", "year"):  # (a month on from the 31st is the last day of a shorter one)
        n = (int(m[1]) if m[1].isdigit() else _N.get(m[1], 1)) * (12 if m[2] == "year" else 1) * (-1 if t.endswith("ago") else 1)
        y, mo = divmod(today.year * 12 + today.month - 1 + n, 12)
        return today.replace(year=y, month=mo + 1, day=min(today.day, calendar.monthrange(y, mo + 1)[1]))
    if fixed is None and m:
        fixed = (int(m[1]) if m[1].isdigit() else _N.get(m[1], 1)) * (7 if m[2] == "week" else 1) * (-1 if t.endswith("ago") else 1)
    if fixed is None and t.startswith("last "):
        fixed = -((today.weekday() - ("mon", "tue", "wed", "thu", "fri", "sat", "sun").index(t.split()[-1][:3])) % 7 or 7)
    return today + timedelta(days=fixed) if fixed is not None else datetime.fromtimestamp(when(re.sub(r"^(?:this\s+)?(?:coming|this)\s+", "", t) + " at 11:59 pm", now)[0]).replace(hour=0, minute=0, second=0, microsecond=0)


def say_n(n, word):
    return f"{n} {word}{'s' if n != 1 else ''}"


def day_of(text, now=None):
    """The date a day is on: "15 august 2027", "christmas" (the next one, when no year is said). None when the calendar has no such date."""
    today, t = datetime.fromtimestamp(now or time.time()).replace(hour=0, minute=0, second=0, microsecond=0), _in_words(text.lower())
    if m := re.search(r"\bend\s+of\s+(?:the|this)\s+(year|month|week)", t):
        return today + timedelta(days=6 - today.weekday()) if m[1] == "week" else today.replace(month=12, day=31) if m[1] == "year" else today.replace(day=calendar.monthrange(today.year, today.month)[1])
    t = re.sub(r"\b(this|next|last)\s+year$", lambda m: str(today.year + ("last", "this", "next").index(m[1]) - 1), t)
    year = re.search(r"\b\d{4}\b", t)
    if any(re.search(rf"\b{x}\b", t) for x in _MOVES):
        return _moving(t, today, year and int(year[0]))
    n, month = _feast(t)
    if not n:
        n = re.search(r"\b(\d{1,2})(?!\d)", t)
        month = next((i for i, x in enumerate(_MONTHS, 1) if re.search(rf"\b{x[:3]}", t)), None)
        if not n or not month:
            return None
        n = int(n[1])
    try:
        return datetime(int(year[0]), month, n) if year else _date(today, n, month)
    except ValueError:
        return None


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


# -- told when something happens on this PC (2026-12-28: "tell me when the download is done" went to the chat, the calendar or the screen agent, and nobody looked) ----------------
WHEN_S, WHEN_LOOK_S = 7 * 86400, 15  # how long it is waited for · how often Monday looks (computer.happened), only while one is set
_WHEN_ASK = (r"(?:(?:please|can\s+you|could\s+you|will\s+you)\s+)*(?:(?:tell|alert|notify|warn|ping|inform|message)\s+me|let\s+me\s+know|give\s+me\s+a\s+(?:shout|heads[\s-]?up|ping)|remind\s+me(?:\s+to\s+(?P<what>\S.{0,120}?))?)")
_WHEN = r"(?:when(?:ever)?|once|as\s+soon\s+as|if)"
_WHEN_SET = [re.compile(x, re.I) for x in (rf"^{_WHEN_ASK},?\s+{_WHEN}\s+(?P<cond>\S.{{0,120}})$", rf"^{_WHEN}\s+(?P<cond>\S.{{0,120}}?),?\s+(?:then\s+)?{_WHEN_ASK}$")]
_ITS = r"(?:(?:my|the|this|our)\s+)?(?:(?:laptop|pc|computer|phone\s+charger)(?:'s)?\s+)?"
_COND = [(of, re.compile(rf"^(?:{rx})(?:\s+(?:now|again))?$", re.I)) for of, rx in (
    ("battery", rf"{_ITS}(?:battery|charge)(?:\s+level)?\s+(?:(?:is|gets|goes|falls|drops|reaches|hits|has|comes|charges)\s+)?(?:(?P<dir>down|up)\s+)?(?:to\s+)?(?:(?P<side>below|under|less\s+than|above|over|more\s+than)\s+|at\s+)?(?P<n>\d{{1,3}})\s*(?:%|percent|per\s+cent)?"
                rf"|(?:(?:my|the|this)\s+)?(?:laptop|pc|computer)\s+(?:is|gets|has)\s+(?:charged\s+)?(?P<dir2>up\s+)?(?:to|at)\s+(?P<n2>\d{{1,3}})\s*(?:%|percent|per\s+cent)?"
                rf"|{_ITS}battery\s+(?:is|gets|runs)\s+(?:(?:getting|very|too)\s+)?(?P<low>low)"),
    ("full", r"(?:(?:my|the|this)\s+)?(?:laptop|pc|computer|battery)\s+(?:(?:is|gets)\s+)?(?:(?:done|finished|finishes)\s+charging|(?:(?:fully|completely)\s+)?charged(?:\s+(?:up|fully|completely))?|full)"),
    ("mains", rf"{_ITS}charger\s+(?:is|gets|comes)\s+(?:(?P<off>unplugged|disconnected|out|off|loose|removed)|plugged(?:\s+in)?|connected|in)|(?:(?:my|the|this)\s+)?(?:laptop|pc|computer)\s+(?P<off2>stops\s+charging|is\s+unplugged)|(?:the\s+)?(?:power|light|electricity)\s+(?:(?P<off3>goes(?:\s+(?:out|off))?|is\s+gone)|(?:is|comes)\s+back)"),
    ("download", r"(?:(?:the|my|this|that|all(?:\s+(?:the|my))?)\s+)?downloads?\s+(?:(?:is|are|has|have|gets)\s+)?(?:done|finish(?:ed|es)?|complete[ds]?|over|ready|ends?|ended)|(?:it|this|that)(?:'s|\s+is|\s+has)\s+(?:done|finished)\s+downloading"),
    ("internet", r"(?:(?:the|my|our)\s+)?(?:internet|wi-?\s?fi|network|net|connection)(?:\s+connection)?\s+(?:(?P<off>goes(?:\s+(?:down|off|away|out))?|drops|is\s+(?:gone|down|off)|stops(?:\s+working)?|disconnects)|(?:is|comes|works|gets|starts)(?:\s+(?:back|again|up|online|on|working|there|connected))*)"),
    ("app", r"(?P<name>[a-z0-9][\w .+&'-]{0,30}?)\s+(?:(?P<off>closes|(?:is|gets|has)\s+closed|quits|exits|crashes|shuts(?:\s+down)?)|opens|(?:is|has)\s+opened|is\s+open|starts)"
            r"|i\s+(?:(?P<off4>close|quit|exit)|open|start|launch)\s+(?:up\s+)?(?P<name2>[a-z0-9](?:(?!\sto\s)[\w .+&'-]){0,30}?)"))]


def condition(words):
    """“my battery is at 20 percent” -> {"of": battery | full | mains | download | internet | app, "is": it is so / it is over, "n", "name"}, None: nothing this PC can look at."""
    c = re.sub(r"\s+", " ", str(words or "").replace("’", "'")).strip(" .!?")
    of, m = next(((of, m) for of, rx in _COND if (m := rx.match(c))), (None, None))
    if not m:
        return None
    g = {k: v for k, v in m.groupdict().items() if v}
    if of == "battery":
        n, side = 20 if g.get("low") else int(g.get("n") or g["n2"]), re.sub(r"\s.*", "", (g.get("side") or ("below" if g.get("low") else {"down": "below", "up": "above"}.get((g.get("dir") or "").lower(), ""))).lower())
        return {"of": of, "n": n, "side": {"under": "below", "less": "below", "over": "above", "more": "above"}.get(side, side)} if 0 < n <= 100 else None
    return {"of": of, "is": not any(k.startswith("off") for k in g), **({"name": g.get("name") or g["name2"]} if of == "app" else {})}


def when_asked(c, apps=False):
    """“Tell me when the download is done”, “remind me to unplug it when my battery is full” -> the "set" of a kind "when", None: not that. `apps`: a program that opens or closes too, for a caller that
    knows whether there is one of that name ("tell me when the shop opens")."""
    c = re.sub(r"\s+", " ", str(c or "").replace("’", "'")).strip(" .!?")
    m = next((m for rx in _WHEN_SET if (m := rx.match(c))), None)
    of = m and condition(m["cond"])
    if not of and (m := re.match(rf"^remind\s+me,?\s+(?P<when>{_WHEN}\s+(?P<rest>\S.*))$", c, re.I)):  # "remind me when I open Chrome to check mail": the "to" after which it is no condition any more
        for x in re.finditer(r",?\s+to\s+(?=[a-z])", m["rest"], re.I):
            if of := condition(m["rest"][:x.start()]):
                m = {"what": m["rest"][x.end():], "cond": m["rest"][:x.start()]}
                break
    if not of or of["of"] == "app" and not apps:
        return None
    return {"op": "set", "kind": "when", "what": f"{m['what'] + ' ' if m['what'] else ''}when {m['cond']}", "of": of}


def toward(d, n):
    """“When my battery is at 80 percent”: up to it or down to it, by how it stands (n) as this is set; the row's words say which, as they are all that is kept."""
    if d["of"]["of"] != "battery" or d["of"]["side"] or n is None:
        return d
    up = n < d["of"]["n"]
    return {**d, "of": {**d["of"], "side": "above" if up else "below"}, "what": f"{when_parts(d['what'])[0]} when my battery is {'up' if up else 'down'} to {d['of']['n']} percent".strip()}


_WHEN_CLOCK = re.compile(rf"^{_WHEN_ASK},?\s+(?:when|once|as\s+soon\s+as)\s+it(?:'s|\s+is|\s+gets)\s+(?P<t>noon|midnight|\d{{1,2}}(?:[:.]\d\d)?(?:\s*(?:[ap]\.?m\.?|o'?\s?clock))?)$", re.I)


def when_parts(text):
    """A row's text -> (what to remind of, the condition's words)."""
    what, _, cond = f" {text}".rpartition(" when ")
    return what.strip(), cond


def yours(text):
    return re.sub(r"\bmy\b", "your", text, flags=re.I)


def happened_words(r, how):
    what = when_parts(r["text"])[0]
    return f"Reminder: {yours(what)}. {how}" if what else f"You wanted to know: {how}"


# a reminder on a day they told Monday, its parts in any order: "remind me (every year) (at 6 pm) (to call her) 3 days before my sister's birthday (every year) (at 6 pm) (to call her)"
_TOLD_WHEN = r"(?:\s+(?:every|each)\s+year|\s+at\s+\d{1,2}(?:[:.]\d\d)?(?:\s*[ap]\.?m\.?)?(?:\s+(?:in\s+the\s+(?:morning|afternoon|evening)|at\s+night))?)*"
_TOLD_BACK = r"(?:(?:the|an?|one|two|three|four|five|six|seven|ten|\d{1,2})\s+(?:day|week|month)s?\s+(?:before|ahead\s+of|in\s+advance\s+of|in\s+advance|earlier))"
_TOLD = re.compile(rf"^(?:please\s+|(?:can|could)\s+you\s+)?(?:remind\s+me|(?:don'?t|do\s+not)\s+let\s+me\s+forget|(?:set|make|add|create)\s+(?:me\s+)?(?:a\s+)?(?P<y>yearly\s+)?reminder(?:\s+for\s+me)?)(?P<w1>{_TOLD_WHEN})(?:\s+to\s+(?P<to1>\S.*?))?"
                   rf"(?:\s+(?:(?P<b1>{_TOLD_BACK})|(?P<on>on)|of|about|for|(?:when|that)\s+it(?:'s|\s+is)))?\s+(?P<x>(?:my|our)\s+(?:[\w'’-]+\s+){{0,3}}?(?:birthday|anniversary))(?:\s+(?P<b2>{_TOLD_BACK}))?(?P<w2>{_TOLD_WHEN})(?:\s+to\s+(?P<to2>\S.*?))?\s*[.!?]?$", re.I)


def on_told(d, line, now=None):
    """The reminder `parse` read as "told", on the day in `line` ("my sister's birthday is on 9 May", what they told Monday); no such line, or no day in it: what to say instead (2027-01-02)."""
    from . import memory
    now = now or time.time()
    day = line and memory.told_date(line)
    on = day and day_of(day[0], now)
    if not on:  # (before, it spoke of Google Calendar and that "nothing was changed")
        return {"op": "cant", "kind": "reminder", "why": (f"You told me: “{line}”. I can't read a day of the calendar in that." if line else f"I don't know when {re.sub(r'^(?:my|our)', 'your', d['of'], flags=re.I)} is.") + f" Say it with the day, like “remind me of {d['of']} on 4 March”."}
    n, unit = d["back"] or (0, "day")
    y, mo = divmod(on.year * 12 + on.month - 1 - n, 12)
    ring = on.replace(year=y, month=mo + 1, day=min(on.day, calendar.monthrange(y, mo + 1)[1])) if unit == "month" else on - timedelta(days=n * (7 if unit == "week" else 1))
    if ring.date() <= datetime.fromtimestamp(now).date():  # (today's, or its week before has begun: next year's)
        ring, on = (day_of(f"{z.day} {_MONTHS[z.month - 1]} {z.year + 1}", now) or z.replace(year=z.year + 1, month=3, day=1) for z in (ring, on))
    it = parse(f"remind me {'every year ' if d['yearly'] else ''}on {ring.day} {_MONTHS[ring.month - 1]}{'' if d['yearly'] else f' {ring.year}'}{' ' + d['at'] if d['at'] else ''} to remember it", now)
    return {**it, "what": d["what"] or d["of"] + (f" on {on.day} {on:%B}" if n else "")} if it and it["op"] == "set" else {"op": "cant", "kind": "reminder", "why": "I couldn't make that reminder. Say it with the day, like “remind me on 4 March at 9 to call her”."}


def parse(c, now=None):
    """One clause -> {"op": "set", "kind", "what", "at", "every", "for"} | {"op": "cant", "why"} | {"op": "list"} | {"op": "cancel", "kind", "what", "all"}, or None:
    not about these (or for another app's list)."""
    now = now or time.time()
    c = spaced(_in_words(re.sub(r"\s+", " ", (c or "").replace("’", "'")).strip()))
    for rx, full in _SHORT:
        c = rx.sub(full, c)
    if (m := _TOLD.match(c)) and not (m["to1"] and m["to2"]):
        back, at = (m["b1"] or m["b2"] or "").lower().split()[:2], re.search(r"\bat\s+.*?(?=\s+(?:every|each)\s|$)", m["w1"] + m["w2"], re.I)
        if m["on"] or back or not (at or m["to1"]):  # ("… of my sister's birthday at 9": today at 9; "to buy a gift for …": no day said. Both as before)
            return {"op": "told", "kind": "reminder", "of": m["x"], "back": back and [int(back[0]) if back[0].isdigit() else _N.get(back[0], 1), back[1].rstrip("s")], "at": at and at[0],
                    "yearly": bool(m["y"] or re.search(r"\b(?:every|each)\s+year", m["w1"] + m["w2"], re.I)), "what": m["to1"] or m["to2"]}
    ahead = _MONTHS[datetime.fromtimestamp(now).month % 12]  # ("the 30th of next month" was set in this one until 2026-12-26)
    c = re.sub(rf"\b(?:on\s+)?(?:the\s+)?({_TH})\s+(?:of\s+)?next\s+month\b|\bnext\s+month\s+on\s+(?:the\s+)?({_TH})\b", lambda m: f"on {m[1] or m[2]} {ahead}", c, flags=re.I)
    m = _QUIET.match(c)
    if m:
        return quiet_said(m, now)
    if _LIST_JOBS.fullmatch(c.strip(" .!?")):  # "what have I scheduled"
        return {"op": "list", "kind": None, "day": None}
    if w := when_asked(c):
        return w
    if m := _WHEN_CLOCK.match(re.sub(r"\s+", " ", c.replace("’", "'")).strip(" .!?")):  # ("tell me when it's 5 pm")
        return parse(f"set an alarm for {m['t']}", now)
    if m := re.search(rf"\s+(?:(?:from|between)\s+(?P<a>{_HOUR_SAID})\s*(?:to|till|until|and|-)\s*(?P<b>{_HOUR_SAID})|(?:until|till)\s+(?P<u>{_HOUR_SAID}))(?=$|[\s,])", c, re.I):  # "every hour from 9 to 5", "every 2 hours until 8 pm" (2026-12-30: "couldn't read a time in that")
        d = parse(c[:m.start()] + c[m.end():], now)
        if d and d["op"] == "set" and (d["every"] or {}).get("type") == "every":
            a, b = _hour(f"at {m['a']}") if m["a"] else None, _hour(f"at {m['b'] or m['u']}")
            if a:
                a, b = (a[0] + 12 * (not a[2] and a[0] < 6), a[1]), (b[0], b[1], b[2])
                b = (b[0] + 12 * (not b[2] and b[0] <= a[0] and b[0] < 12) or 24 * (m["b"].lower() == "midnight"), b[1])
                if not a < b or b[0] > 23:
                    return {"op": "cant", "why": "I can repeat it between two hours of the same day, like “every hour from 9 to 5”. Those two I couldn't read that way, so I set nothing."}
                d["every"] = {**d["every"], "from": f"{a[0]:02d}:{a[1]:02d}", "to": f"{b[0]:02d}:{b[1]:02d}"}
                return {**d, "at": routines.next_occurrence(d["every"], now)}
            end = datetime.fromtimestamp(now).replace(hour=b[0], minute=b[1], second=0, microsecond=0).timestamp()
            end += 0 if end > now else 43200 if not b[2] and b[0] < 12 and end + 43200 > now else 86400
            if d["at"] > end:
                return {"op": "cant", "why": f"The first one would come at {datetime.fromtimestamp(d['at']):%H:%M}, after {datetime.fromtimestamp(end):%H:%M}. So I set nothing."}
            return {**d, "every": {**d["every"], "until": end}}
    c = _said(c)  # (for all of them: "set an alarm for half past six" was "couldn't read a time" until 2026-12-26, only reminders knew it)
    if len(c) > 400 or not re.search(r"\b(?:remind|reminders?|timers?|alarms?|wake\s+me|snooze|stop\s?watch)\b", c, re.I) or _ELSEWHERE.search(c):
        return None
    m = _WATCH.match(c)
    if m:
        return {"op": "watch", "do": "start" if m["start"] else "stop" if m["stop"] else "read"}
    day = _LIST_DAY.search(c)
    asked = _IS_SET.match(c[:day.start()] if day else c)
    if asked or _LIST.match(c[:day.start()] if day else c):
        left = bool(asked) and c.lower().startswith("how")
        return {"op": "list", "kind": next((k for k in KINDS if k in c.lower()), None), "day": day["day"].lower() if day else None, **({"next": True} if _NEXT.search(c) or left else {}), **({"left": True} if left else {})}
    m = _SKIP.match(c)
    if m:
        g = m.groupdict()
        return {"op": "skip", "kind": (g["k"] or g["k2"] or g["k3"] or "alarm").lower(), "day": (g["day"] or g["day2"] or g["day3"] or g["day4"] or "").lower() or None}
    m = _BACK_ON.match(c)
    if m:
        return {"op": "back", "kind": next(filter(None, m.groups())).lower()}
    m = _REPEAT.match(c)
    if m:
        to = re.sub(r"^(?:on\s+)?(weekday|weekend)s$", r"every \1", re.sub(r"^daily$", "every day", m["to"], flags=re.I), flags=re.I)
        return {"op": "move", "kind": (m["k"] or m["k2"]).lower(), "what": "", "next": False, "to": to, "by": None}
    if _TIMER_AGAIN.match(c):
        return {"op": "restart", "kind": "timer"}
    m = _TIMER_HOLD.match(c)
    if m:
        return {"op": "resume" if m["on"] else "pause", "kind": "timer"}
    m = _TIMERS.match(c)
    if m:
        parts = [re.sub(r"^(?:(?:another|an?|one|a\s+second|the\s+other)\s+)?(?:(?:one|timer)\s+)?(?:for\s+|of\s+)", "", x.strip(), flags=re.I) for x in re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+", m["all"])]
        unit = ""
        for i in range(len(parts) - 1, -1, -1):  # ("5 and 10 minutes": the unit that follows)
            u = re.search(r"[a-z]+$", parts[i], re.I)
            unit = u[0] if u else unit
            parts[i] = parts[i] if u else f"{parts[i]} {unit}".strip()
        for i in range(1, len(parts)):  # ("5 minutes and one for 10": the unit before it)
            parts[i] = parts[i] if re.search(r"[a-z]+$", parts[i], re.I) else f"{parts[i]} {(re.search(r'[a-z]+$', parts[i - 1], re.I) or [''])[0]}"
        said = m["n"] or m["n2"] or ""
        n = {"two": 2, "three": 3, "four": 4, "five": 5}.get(said.lower(), int(said) if said.isdigit() else 0)
        each = [parse(f"set a timer for {x}", now) for x in parts]
        if 1 < len(each) <= 5 and n in (0, len(each)) and all(x and x["op"] == "set" and x["kind"] == "timer" for x in each):
            return {"op": "several", "kind": "timer", "all": each}
        return {"op": "cant", "why": "Tell me how long each one runs, like “set two timers for 5 and 10 minutes”."}
    m = _ALARMS.match(c)
    if m:
        said = re.findall(r"[ap]\.?m\b", m["all"], re.I)
        half, each = said[-1] if said else "", []  # ("6 am and another at 7": in the morning too)
        for x in reversed(re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+", m["all"])):  # ("6 and 7 am": both in the morning)
            x = re.sub(r"^(\d{1,2})[ .]([0-5]\d)", r"\1:\2", re.sub(r"^(?:again\s+|another\s+|an?\s+(?=at\s|for\s)|one\s+(?=at\s|for\s)|at\s+|for\s+)+", "", x, flags=re.I))
            own = re.search(r"[ap]\.?m\b", x, re.I)
            half = own[0] if own else half
            each.insert(0, parse(f"{'wake me up at' if 'wake' in c.lower() else 'set an alarm for'} {x if own else f'{x} {half}'.strip()}{m['rest'] or ''}", now) or {"op": "cant", "why": "I couldn't read one of those times."})
        n = {"two": 2, "three": 3, "four": 4, "five": 5}.get((m["n"] or "").lower(), int(m["n"]) if (m["n"] or "").isdigit() else 0)
        if bad := next((x for x in each if x["op"] != "set"), None):
            return {"op": "cant", "why": bad.get("why") or _SAYS_WHEN}
        return {"op": "several", "kind": "alarm", "all": each} if len(each) <= 5 and n in (0, len(each)) else {"op": "cant", "why": "Tell me the time of each one, like “set alarms for 6:30 and 7 am”."}
    m = _DONT.match(c)
    if m:
        return {"op": "cancel", "kind": "reminder", "what": m["what"].strip(" ."), "all": False}
    m = next(filter(None, (rx.match(c) for rx in _MOVE)), None)
    if m:
        g = m.groupdict()
        to = f"in {g['whole']}" if g.get("whole") else g.get("to")
        return {"op": "move", "kind": m["kind"].lower(), "what": " ".join(filter(None, (m["name"], g.get("what")))), "next": bool(m["next"]),
                "to": re.sub(rf"^(?={_HOURS})(?!at\b)", "at ", to, flags=re.I) if to else None, "by": seconds(m["len"]) * (-1 if g.get("early") else 1) if m["len"] else None}
    if m := _LAST.match(c):
        return {"op": "rang", "kind": next(filter(None, m.groups()), "reminder").lower(), "last": True}
    m = _RANG.match(c)
    if m:
        return {"op": "rang", "kind": next(filter(None, m.groups())).lower()}
    m = _AGAIN.match(c)
    if m:
        try:
            return {"op": "again", "at": when(m["when"], now)[0] if m["when"] else now + (seconds(m["len"]) if m["len"] else AGAIN_S)}
        except ValueError as e:
            return {"op": "cant", "why": str(e)}
    m = _CANCEL.match(c)
    if m:
        d = {"op": "cancel", "kind": m["kind"].lower(), "what": " ".join(x for x in (m["name"], m["what"]) if x).strip(), "all": bool(m["all"] or m["many"])}
        return {**d, "hush": "only" if re.match(r"silence|mute|shut\s+up", m["verb"], re.I) else True} if not d["what"] and not d["all"] and re.match(r"stop|end|turn|switch|silence|mute|shut|disable", m["verb"], re.I) else d
    kind, what, phrase, wake = "reminder", "", None, False
    m = _TIMER.match(c)
    m = m if m and (m["a"] or m["b"]) else _TIMER_LAST.match(c)
    m = None if m and m.re is _TIMER_LAST and re.search(rf"(?:^|\s)(?:{_NUM}|quarters?|to|or|and)$", m["what"], re.I) else m  # ("10 to 15 minutes": no timer called "10 to")
    if m:
        g = {"a": None, "name": None, **m.groupdict()}
        name = (g["name"] or "") if (g["name"] or "").lower() not in ("new", "countdown") else ""
        length = seconds(g["a"] or g["b"])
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
        said, c = c, re.sub(rf"^remind me (?:called|named|titled|saying)\s+(.+?)(?:\s+for)?\s+(?={_TIMES}$)", r"remind me to \1 ", _SET.sub("remind me ", c), flags=re.I)
        i, m = next(((i, m) for i, m in enumerate(rx.match(c) for rx in _ASKS) if m), (0, None))
        if not m and _SET.match(said):
            i, m = 1, _BARE.match(c)
        # the time stands last: what is left before it holds more of it; it stands first: "on the 5th of every month to …" goes on with it (rang once until 2026-12-23)
        if i == 1 and m and _LEFT.search(m["what"]) or m and re.match(r"(?:every|each)\b", m.groupdict().get("what") or "", re.I):
            return {"op": "cant", "why": _SAYS_WHEN}
        if not m and re.match(r"remind\s+me\s+(?:to|about|that)\b", c, re.I) and _UNREAD.search(c):
            return {"op": "cant", "why": _SAYS_WHEN}
        if not m and _LATER.match(c):
            return {"op": "cant", "why": "Tell me when, and I'll set it: like “remind me at 7 pm to call mom”."}
        if not m and _PLACE.match(c):  # (never on as a Google Task: that rings nowhere either)
            return {"op": "cant", "why": "I can't tell where you are, so I can't remind you at a place. Give me a time instead, like “remind me at 7 pm to call mom”."}
        if not m and _UNSEEN.match(c) and not when_asked(c, apps=True):  # (a to-do of "… when Ravi replies" never rings, and nobody said so, 2026-12-30)
            return {"op": "cant", "why": "I can't see when that happens. What I can wait for on this PC: a download that is done, the battery, the charger, the internet, and an app that opens or closes. Or give me a time, like “remind me at 7 pm to send the file”."}
        two = None if m else re.match(r"(?P<a>.+?)\s*,?\s+(?:and|then)\s+(?:then\s+|after\s+that\s+)?(?P<b>[a-z].*)$", said, re.I)
        a = parse(two["a"], now) if two and re.search(r"\b(?:timer|alarm|wake)\b", two["a"], re.I) else None
        if a and a["op"] == "set" and a["kind"] in ("timer", "alarm") and not re.match(rf"(?:\d|(?:{_NUM}|not?|a|an|another|one|at|in|for|on)\b)", two["b"], re.I):  # ("a timer for 20 minutes and lock my pc", 2026-12-29: "couldn't read a time in that")
            say = f"in {say_length(a['for'])}" if a["for"] else f"at {datetime.fromtimestamp(a['at']).strftime('%H:%M')}"
            return {"op": "cant", "why": f"“{yours(two['b'])}”: now, or when the {a['kind']} rings? I've set nothing yet. Say the {a['kind']} by itself, and then “{two['b']}” for now or “{two['b']} {say}” for then."}
        if not m:
            return {"op": "cant", "why": "I couldn't read a time in that. Say it by itself, like “remind me at 5 pm to call the bank” or “set a timer for 10 minutes”."} \
                if _MEANT.match(said) else None
        what, phrase = m.groupdict().get("what") or "", m["when"]
        if i in (0, 2) and what:  # the time stood first: the rest of it may stand last
            short = re.search(r"\b(?:min(?:ute)?s?|hours?|hrs?|sec(?:ond)?s?)\b", phrase, re.I)
            tail = _TAIL_REPEAT.search(what) or (None if short or re.search(_CLOCK, phrase, re.I) else _TAIL_CLOCK.search(what))
            what = what[:tail.start()] if tail else what
            if _TAIL_MORE.search(what) or tail and (short or re.search(_EVERY, phrase, re.I) and re.search(_EVERY, tail[1], re.I)):
                return {"op": "cant", "why": _SAYS_WHEN}
            if tail:
                phrase += f" {tail[1]}"
        wake = bool(re.match(r"wake\s+up\b|get\s+up$", what, re.I))  # ("remind me to wake up at 6" is the morning's)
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
        f"on {d.strftime('%A')} at {clock}" if 1 < days < 7 else f"on {d.day} {d.strftime('%B')}{f' {d.year}' if abs(days) > 300 else ''} at {clock}"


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
    if r["kind"] == "when":
        return f"“{yours(r['text'])}”"
    left = f": {say_length(max(0, r['at'] - now))} left" if r["kind"] == "timer" else None
    rep = f" ({routines.schedule_words(r['every'])})" if r.get("every") else ""
    return (f"{'I do ' if r['kind'] == 'job' else ''}“{r['text']}”" if r["text"] else KINDS[r["kind"]].capitalize()) + (left or f" {_at(r['at'], now)}") + rep


_IT_TO = re.compile(r"^(?:(?:no|sorry|actually|wait|oh)[,\s]+)*(?:(?:change|move|make|set|push|shift|update)\s+(?:it|that|this)(?:\s+one)?\s+)(?P<to>.+?)(?:\s+instead)?(?:\s+please)?$", re.I)
_IT_OFF = re.compile(r"^(?:(?:no|sorry|actually|wait|oh)[,\s]+)*(?:cancel|delete|remove|undo)\s+(?:it|that|this)(?:\s+one)?(?:\s+please)?$", re.I)


def follow(text, last, now=None):
    """"change it to 6 pm", "make it 10 minutes later", "cancel it" said right after a reminder, timer or alarm was set or moved: that one (its row's `id`), else None. `last`: {"id", "kind"}."""
    c = re.sub(r"\s+", " ", (text or "").replace("’", "'")).strip(" .!")
    if _IT_OFF.match(c):
        return {"op": "cancel", "kind": last["kind"], "what": "", "all": False, "id": last["id"]}
    m = _IT_TO.match(c)
    for to in (m["to"], f"to {m['to']}") if m else ():
        d = parse(f"change my {'reminder' if last['kind'] == 'job' else last['kind']} {to}", now)
        if d and d["op"] == "move" and not d["what"]:
            return {**d, "id": last["id"]}
    return None


_THAT_ONE = re.compile(r"(?:do\s+)?(?:this|that|it)", re.I)


def about(d, asked, answer):
    """"remind me about that": the reminder with what was just said in it (bots.just_said), the owner's own words before Monday's; else why not. It rang with "that" until 2026-12-24."""
    if d.get("op") != "set" or not _THAT_ONE.fullmatch(d.get("what") or ""):
        return d
    said = asked or re.sub(r"[*_`#>]", "", re.sub(r"^Reminder:\s*", "", answer)).strip()
    said = re.sub(r"\s+", " ", said.splitlines()[0]) if said else ""
    if not said:
        return {"op": "cant", "why": f"Nothing was said here just before, so I don't know what “{d['what']}” is. Say it in the reminder, like “remind me at 5 pm to call the bank”."}
    return {**d, "what": f"“{said if len(said) <= 160 else said[:160].rsplit(' ', 1)[0] + '…'}”"}


SLEEPS_S = 1800  # an alarm or a command this far off: the PC may sleep before it, and then nothing rings


def awake_words(r, now):
    return " This PC has to be awake then." if r["kind"] in ("job", "alarm") and (r["at"] - now > SLEEPS_S or r.get("every")) else ""


def set_words(r, now):
    if r["kind"] == "when":
        what, cond = when_parts(r["text"])
        return f"I'll {'remind you to ' + yours(what) if what else 'tell you'} when {yours(cond)}, once. I look every {WHEN_LOOK_S} seconds, for a week at most."
    if r["kind"] == "timer":
        return f"Timer set for {say_length(r['at'] - now)}{': ' + r['text'] if r['text'] else ''}. It ends at {datetime.fromtimestamp(r['at']).strftime('%H:%M')}."
    rep = (f" That repeats: {routines.schedule_words(r['every'])}." if r.get("every") else "") + awake_words(r, now)
    if r["kind"] == "job":
        return f"I'll do this {_at(r['at'], now)}: {r['text']}. Say “cancel it” to call it off.{rep}"
    if r["kind"] == "alarm":
        return f"Alarm set {'for ' if say_time(r['at'], now)[0].isdigit() else ''}{say_time(r['at'], now)}.{rep}"
    return f"I'll remind you {_at(r['at'], now)}{': ' + r['text'] if r['text'] else ''}.{rep}"


def ring_words(r, now):
    """What is said when its time comes; late (Monday was off, or the PC asleep) it says since when."""
    late = f" That was for {say_time(r['at'], now).removeprefix('on ')}: I wasn't running then." if now - r["at"] > LATE_S else ""
    if r["kind"] == "timer":
        return f"Your timer is up{': ' + r['text'] if r['text'] else ''}.{late}"
    if r["kind"] == "job":
        return f"I was to do this {say_time(r['at'], now)}: {r['text']}. I wasn't running then, so I left it. Say it again if you still want it."
    if r["kind"] == "when":
        return f"I looked for a week: “{yours(r['text'])}” hasn't happened, so I stopped looking."
    if r["kind"] == "alarm":
        return f"It's {datetime.fromtimestamp(now).strftime('%H:%M')}{': ' + r['text'] if r['text'] else ', your alarm'}.{late}"
    return f"Reminder: {r['text'] or 'you asked me to remind you now'}.{late}"


# -- the rows ----------------------------------------------------------------------------------------------------------------
def pending(db, kind=None):
    rows = db.all("SELECT * FROM reminders WHERE rung_at IS NULL AND cancelled_at IS NULL ORDER BY at, id")
    return [r for r in rows if not kind or r["kind"] == kind or kind == "reminder" and r["kind"] in ("job", "when")]  # (a command that waits is among the reminders)


def rings_in(rows, a, b):
    """Those of `rows` that ring from `a` until `b`, one that repeats at its first time in there (its next ring alone said nothing about tomorrow, 2027-01-01)."""
    out = []
    for r in rows:
        at = r["at"]
        while at and at < a and r["every"]:
            at = routines.next_occurrence(r["every"], at)
        if at and a <= at < b and r["kind"] != "when":
            out.append({**r, "at": at})
    return sorted(out, key=lambda r: r["at"])


def add(db, d, now=None):
    now = now or time.time()
    rid = db.insert("reminders", kind=d["kind"], text=d["what"][:300], at=now + WHEN_S if d["kind"] == "when" else d["at"], every=d.get("every"), created_at=now)
    return db.one("SELECT * FROM reminders WHERE id=?", rid)


def due(db, now=None):
    """What has come due, each marked rung before it is told (a Core that stops in between never rings one twice); a repeating one is set for
    its next time after now, so days Monday was off ring once, not once each."""
    now, out = now or time.time(), []
    for r in pending(db):
        if r["at"] > now:
            break
        db.update("reminders", "id", r["id"], rung_at=now)
        if r["every"] and (nxt := routines.next_occurrence(r["every"], now)):  # (None: "until 8 pm" has come)
            db.insert("reminders", kind=r["kind"], text=r["text"], at=nxt, every=r["every"], created_at=r["created_at"])
        out.append(r)
    return out


def shown(db, now=None):
    """Those set, as the Tasks page lists them (side.state): the words, and when with its repeat."""
    now = now or time.time()
    return [{"id": r["id"], "kind": "reminder" if r["kind"] in ("job", "when") else r["kind"], "what": (f"I do: {r['text']}" if r["kind"] == "job" else r["text"][:1].upper() + r["text"][1:] if r["kind"] == "when" else r["text"]) or KINDS[r["kind"]].capitalize(),
             "when": "I look until then" if r["kind"] == "when" else ("ends " if r["kind"] == "timer" else "") + _at(r["at"], now) + (f" · {routines.schedule_words(r['every'])}" if r["every"] else "")} for r in pending(db)]


def drop(db, rid):
    """The one whose Cancel was pressed on the Tasks page."""
    if not any(r["id"] == rid for r in pending(db)):
        raise KeyError("That one has rung or was cancelled already.")
    db.update("reminders", "id", rid, cancelled_at=time.time())


_LIST_JOBS = re.compile(r"(?:what|which)\s+(?:(?:commands|things)\s+)?(?:have\s+i|did\s+i|do\s+i\s+have)\s+scheduled(?:\s+with\s+you)?|which\s+commands\s+are\s+(?:waiting|scheduled)|what\s+(?:will\s+you|are\s+you\s+going\s+to)\s+do\s+later|"
                        r"(?:show(?:\s+me)?|list|tell\s+me)\s+(?:my\s+|the\s+|all\s+|your\s+)*(?:scheduled|waiting)\s+(?:commands|things|jobs)", re.I)
_END_JOB = re.compile(r"^(?:please\s+|you\s+|can\s+you\s+)*(?:(?P<plain>cancel|unschedule|no\s+need\s+to|needn'?t|(?:don'?t|do\s+not)\s+(?:have|need)\s+to)|stop\s+(?P<work>(?:checking|opening|closing|making|researching|starting|locking|turning)\s.*)|"
                      r"stop|end|delete|remove|quit|no(?:\s+more)?|don'?t|do\s+not)(?:\s+(?P<x>\S.*))?$", re.I)
_JOB_VERBS = set("check checking tell telling show showing open opening close closing make making research researching read reading give giving play playing turn turning do doing get getting start starting lock locking".split())
_JOB_TIME = set("every each daily hourly hour day night morning afternoon evening tonight tomorrow today noon midnight weekday weekend week am pm anymore longer more any now on from in at minute scheduled schedule planned "
                "monday tuesday wednesday thursday friday saturday sunday".split())
_JOB_FILLER = set("me my the a an of to for it that this please again about job command".split())
_JOB_ASKED = set("how much many is are left what when if whether i do did have has was today know let".split())  # (a question's own small words: "tell me how much battery is left" is "the battery" when it is called off, 2026-12-31)


_HOW_LONG_LEFT = re.compile(r"how\s+(?:much\s+(?:more\s+)?time|much\s+longer|many\s+(?:more\s+)?(?:minutes|seconds))(?:\s+(?:is|are|do\s+i\s+have))?(?:\s+(?:there\s+)?(?:left|remaining|to\s+go))?(?:\s+now)?$", re.I)


def ends(db, text, busy=False):
    """“Stop checking my mail every morning”, “cancel the morning news”: one of the commands that wait, named by what it does -> a cancel as `parse` gives it, None (2026-12-28: these stopped Monday's own
    work, or went to the chat). Its own words and a time, nothing else: "don't open Chrome for links" ends none. Without a time only a word that can mean nothing else ("cancel …", "you don't have to …"):
    "stop the news" is the one being read out, "remove the mail" a mail. A day ("no news tomorrow") is that day's only. busy: Monday is at work, so only words with a time in them."""
    c = re.sub(r"\s+", " ", re.sub(r"'s\b", "", (text or "").replace("’", "'"))).strip(" .!?,")
    if not busy and _HOW_LONG_LEFT.match(c) and pending(db, "timer"):  # (2027-01-01: with a timer running the chat asked "left for what?")
        return {"op": "list", "kind": "timer", "day": None, "next": True, "left": True}
    m = _END_JOB.match(c)
    x = m and (m["work"] or m["x"])
    rows = [r for r in pending(db) if r["kind"] == "job"] if x and not re.search(r"\bnow\b", x, re.I) else []
    if not rows:
        return None
    if re.fullmatch(r"(?:all|everything)\s+(?:of\s+)?(?:(?:my|the|your|that|you|i|is|have)\s+)*(?:scheduled|waiting|planned)(?:\s+(?:commands?|things|jobs|tasks))?", x, re.I):
        return {"op": "cancel", "kind": "job", "what": "", "all": True}
    words = lambda t: {w if len(w) < 4 or w in _JOB_VERBS | _JOB_TIME else w.rstrip("s") for w in re.findall(r"\w+", t.lower())}  # noqa: E731
    said = words(x)
    time_ = {w for w in said if w in _JOB_TIME - {"it", "on", "more", "any", "now", "from", "in"} or w[0].isdigit()}
    asked = _JOB_ASKED if m["plain"] or said & {"tell", "telling", "show", "showing", "give", "giving"} else set()  # (not "stop my pc from charging at night")
    own = lambda r: (w := words(r["text"]) - _JOB_VERBS - _JOB_FILLER) - asked or w  # noqa: E731
    hit = [r for r in rows if own(r) and own(r) <= said and not said - own(r) - _JOB_VERBS - _JOB_TIME - _JOB_FILLER - asked - time_] if time_ or (m["plain"] or m["work"]) and not busy else []
    if len(hit) > 1:  # (the one at that hour, or of that part of the day)
        part = {"morning": range(3, 12), "afternoon": range(12, 17), "evening": range(16, 22), "night": range(19, 24)}
        at = lambda r: datetime.fromtimestamp(r["at"])  # noqa: E731
        near = [r for r in hit if any(w in said and at(r).hour in h for w, h in part.items()) or {str(at(r).hour), str(at(r).hour % 12 or 12)} & said]
        hit = near or hit
    if not hit:
        return None
    day = next((w for w in ("tomorrow", "today", "tonight", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday") if w in said), None)
    if day and len(hit) == 1 and hit[0]["every"] and "every" not in said:
        return {"op": "skip", "kind": "job", "day": "today" if day == "tonight" else day, "id": hit[0]["id"]}
    return {"op": "cancel", "kind": "reminder", "what": "", "all": False, "id": hit[0]["id"]} if len(hit) == 1 else {"op": "cancel", "kind": "reminder", "what": " ".join(w for w in re.findall(r"\w+", hit[0]["text"].lower()) if words(w) <= own(hit[0])), "all": False}


def named(db, d):
    """The ones that are set and the owner's words name."""
    if d.get("id"):  # (the one just set: follow)
        return [r for r in pending(db) if r["id"] == d["id"]]
    rows, want = pending(db, d["kind"]), set(re.findall(r"\w+", (d.get("what") or "").lower())) - {"to", "the", "my", "a", "an", "for", "at", "about"}
    if want:
        rows = [r for r in rows if want <= set(re.findall(r"\w+", f"{r['text']} {datetime.fromtimestamp(r['at']).strftime('%H:%M %I %p %A')} "
                                                                f"{say_length(r['at'] - r['created_at'])}".lower().replace(" 0", " ")))]
    return rows


def moved(r, d, now):
    """The new time for one that is set -> (epoch seconds, its repeat). A clock alone keeps its day (an hour said without am or pm: the one nearest to the old time), a day alone keeps its
    clock, and a repeating one keeps its days. ValueError in the owner's words when it can't be."""
    old, every, t = datetime.fromtimestamp(r["at"]), r["every"], d["to"]
    if every and (not t or every["type"] == "every" and not re.search(_EVERY, t, re.I)):
        raise ValueError("That one repeats. Tell me its new time or its new days, like “change it to 10 am” or “to every Monday at 9”.")
    if d["by"]:
        at = r["at"] + d["by"]
    else:
        clock, day = _hour(t), re.sub(_CLOCK, "", t, flags=re.I).strip(" ,")
        if clock and not day:
            h, mi, sure = clock
            if not sure:
                h = min((h % 12, h % 12 + 12), key=lambda x: abs(x * 60 + mi - old.hour * 60 - old.minute))
            if every:
                every = {**every, "time": f"{h:02d}:{mi:02d}"}
                return routines.next_occurrence(every, now), every
            at = old.replace(hour=h, minute=mi, second=0, microsecond=0).timestamp()
        else:
            at, again = when(t if clock or re.search(rf"\b(?:{_PART}|tonight|in|from\s+now)\b", t, re.I) else f"{t} at {old:%H:%M}", now)
            if every and not again:
                raise ValueError("That one repeats, and that is one day only. Say its new time, or a repeat like “every Monday at 9”.")
            return at, again
    if at <= now:
        raise ValueError(f"{say_time(at, now)} has already passed.".capitalize())
    return at, every


def cancel(db, d, now=None):
    """The ones the owner's words name -> (the cancelled, those it could be when it isn't clear)."""
    rows = named(db, d)
    if len(rows) > 1 and not d.get("all"):
        return [], rows
    for r in rows:
        db.update("reminders", "id", r["id"], cancelled_at=now or time.time())
    return rows, []


def quiet_said(m, now):
    """_QUIET's words -> {"op": "quiet", "until": epoch | 0 (over) | None (asked)}, or "cant" when the time in them can't be read."""
    if m["off"] or m["ask"]:
        return {"op": "quiet", "until": 0 if m["off"] else None}
    how, said = (m["how"] or m["how2"] or m["how3"] or "").lower(), (m["when"] or m["when2"] or m["when3"] or "").strip(" .")
    if not said:
        return {"op": "quiet", "until": now + QUIET_S}
    said = _said(said) if how != "for" else said
    said = re.sub(r"\bfrom$", "from now", said, flags=re.I)  # (the router takes a last "now" for a filler)
    said = f"at {said}" if how != "for" and re.match(rf"(?!an?\b){_NUM}(?=\s*(?:$|o'?\s?clock|sharp|tonight|today|tomorrow|in\s+the|this|on|{_DAY})\b|\s*$)", said, re.I) else said  # ("until 5", "until 10 tonight": a clock time, else tomorrow at 9)
    try:
        at = now + seconds(said) if how == "for" else when(said, now)[0] if _TIMED.search(said) else 0  # ("until the meeting is over" is no time: `when` would make it tomorrow at 9)
    except ValueError as e:
        return {"op": "cant", "why": str(e)}
    return {"op": "quiet", "until": at, **({"all": True} if m["all"] else {})} if at - now >= 60 else {"op": "cant", "why": f"I couldn't read until when from “{said}”."}


def quiet_until(db, now=None):
    """Until when the owner wants no disturbance (epoch seconds), or 0: not now."""
    at = db.setting("quiet_until", 0) or 0
    return at if at > (now or time.time()) else 0


def answer(db, d, now=None):
    """What the owner asked, done -> Monday's words for it."""
    now = now or time.time()
    if d["op"] == "cant":
        return d["why"] + " Nothing is set."
    if d["op"] == "quiet":
        was = quiet_until(db, now)
        if d["until"] is None:
            return f"Yes, until {say_time(was, now)}." if was else "No, I'm not holding anything back."
        db.set_setting("quiet_until", d["until"])
        if not d["until"]:
            return "You get my notices again." if was else "I wasn't holding anything back."
        return (f"Quiet until {say_time(d['until'], now)}: I send no notices to your phone. Reminders you set and questions that need your OK still come. "
                "Say “you can disturb me again” to end it sooner."
                + (" The notifications of your other apps still show: Windows' own Do not disturb is for those." if d.get("all") else ""))
    if d["op"] == "watch":
        since = db.setting("stopwatch")
        if d["do"] == "start":
            db.set_setting("stopwatch", now)
            return "The stopwatch is running." + (f" It was at {say_length(now - since)}, and starts from zero again." if since else "")
        if not since:
            return "No stopwatch is running. Say “start a stopwatch”."
        if d["do"] == "stop":
            db.set_setting("stopwatch", None)
        return f"{'Stopped at' if d['do'] == 'stop' else 'The stopwatch is at'} {say_length(now - since)}."
    if d["op"] == "set":
        row = add(db, d, now)
        d["id"] = row["id"]  # (what "change it to 6 pm" means next)
        return set_words(row, now)
    if d["op"] == "again":
        r = db.one("SELECT * FROM reminders WHERE rung_at>? AND kind!='job' ORDER BY rung_at DESC, id DESC LIMIT 1", now - JUST_RANG_S)
        if not r:
            return "Nothing rang just now, so I set nothing. Say what it is, like “remind me in 10 minutes to call the bank”."
        return set_words(add(db, {"kind": "reminder" if r["kind"] == "timer" else r["kind"], "what": r["text"] or f"your {r['kind']}", "at": d["at"], "every": None}, now), now)
    if d["op"] == "list":
        rows, day = pending(db, None if d.get("next") and d.get("kind") == "reminder" else d.get("kind")), d.get("day")  # (the next one to ring, an alarm too)
        if day:
            a, b, _ = google.span(day, datetime.fromtimestamp(now).astimezone())
            rows = rings_in(rows, a.timestamp(), b.timestamp())
        rows = sorted((r for r in rows if r["kind"] != "when"), key=lambda r: r["at"])[:1] if d.get("next") else rows
        if d.get("left") and rows and rows[0]["kind"] != "timer":  # (a timer's line says it anyway)
            return f"{line(rows[0], now)}. That is in {say_length(max(60, round((rows[0]['at'] - now) / 60) * 60))}."
        d["rows"] = [[r["id"], r["kind"]] for r in rows]  # ("cancel the second one", next)
        none = f"You have no {d.get('kind') or 'reminder'}s set{' for ' + (day if day.startswith('to') else day.title()) if day else ''}."
        return "\n".join(f"- {line(r, now)}" for r in rows) if len(rows) > 1 else f"{line(rows[0], now)}." if rows else none
    if d["op"] == "skip":  # that day's only: one that repeats goes on after it (2026-12-26)
        rows, end = sorted((r for r in pending(db, d["kind"]) if d.get("id") in (None, r["id"])), key=lambda r: r["at"]), None
        if d["day"]:
            a, b, _ = google.span(d["day"], datetime.fromtimestamp(now).astimezone())
            rows, end = [r for r in rows if a.timestamp() <= r["at"] < b.timestamp()], b.timestamp()
        else:
            rows = rows[:1]
        if not rows:
            left = [r for r in pending(db, d["kind"]) if d.get("id") in (None, r["id"])]
            return f"There is no {'command' if d['kind'] == 'job' else d['kind']} set" + (f" for {d['day']}." if d["day"] else ".") + (f" Set: {'; '.join(line(r, now) for r in left[:6])}." if left else "")
        said = []
        for r in rows:
            at = routines.next_occurrence(r["every"], r["at"]) if r["every"] else None
            while at and end and at < end:
                at = routines.next_occurrence(r["every"], at)
            db.update("reminders", "id", r["id"], **({"at": at} if at else {"cancelled_at": now}))
            said.append(f"Skipped: {line({**r, 'every': None}, now)}. It goes on after that: {line({**r, 'at': at}, now)}." if at else f"Cancelled: {line(r, now)}.")
        return " ".join(said)
    if d["op"] == "back":
        rows = pending(db, d["kind"])
        if rows:
            return f"{'It is' if len(rows) == 1 else 'They are'} on: {'; '.join(line(r, now) for r in rows[:6])}."
        r = db.one("SELECT * FROM reminders WHERE kind=? AND cancelled_at>? AND rung_at IS NULL ORDER BY cancelled_at DESC, id DESC LIMIT 1", d["kind"], now - 7 * 86400)
        at = r and (r["at"] if r["at"] > now else routines.next_occurrence(r["every"], now) if r["every"] else None)
        if not at:
            return f"I have no {d['kind']} to turn back on. Say its time, like “{'wake me up at 7' if d['kind'] == 'alarm' else 'remind me at 5 pm to call the bank'}”."
        db.update("reminders", "id", r["id"], at=at, cancelled_at=None)
        d["id"] = r["id"]
        return f"Back on: {line({**r, 'at': at}, now)}.{awake_words({**r, 'at': at}, now)}"
    if d["op"] == "several":
        return " ".join(answer(db, x, now) for x in d["all"])
    if d["op"] == "pause":
        rows = pending(db, "timer")
        if len(rows) != 1:
            return f"Which timer? You have {'; '.join(line(r, now) for r in rows[:6])}. I can pause one when it's the only one." if rows else "No timer is running with me. For the one in the notch, say “pause the focus timer”."
        db.update("reminders", "id", rows[0]["id"], cancelled_at=now)
        return f"Paused, with {say_length(max(1, round(rows[0]['at'] - now)))} left. Say “resume the timer” to go on."
    if d["op"] == "resume":
        r = db.one("SELECT * FROM reminders WHERE kind='timer' AND rung_at IS NULL AND cancelled_at>? AND at>cancelled_at ORDER BY cancelled_at DESC, id DESC LIMIT 1", now - 86400)
        if not r:
            rows = pending(db, "timer")
            return f"It is running: {'; '.join(line(x, now) for x in rows[:6])}." if rows else "No timer is paused. Say how long, like “set a timer for 10 minutes”."
        held = now - r["cancelled_at"]  # (both moved by as long as it stood still: "restart the timer" still knows how long it was asked for)
        db.update("reminders", "id", r["id"], at=r["at"] + held, created_at=r["created_at"] + held, cancelled_at=None)
        d["id"] = r["id"]
        return f"Going on: {line({**r, 'at': r['at'] + held}, now)}."
    if d["op"] == "restart":  # as long again as it was asked for
        rows = pending(db, "timer") or db.all("SELECT * FROM reminders WHERE kind='timer' AND rung_at>? ORDER BY rung_at DESC, id DESC LIMIT 1", now - JUST_RANG_S)
        if len(rows) != 1:
            return f"Which timer? You have {'; '.join(line(r, now) for r in rows[:6])}. Say which one to cancel, then set it again." if rows else "No timer runs or rang just now. Say how long, like “set a timer for 10 minutes”."
        if rows[0]["rung_at"] is None:
            db.update("reminders", "id", rows[0]["id"], cancelled_at=now)
        return answer(db, {"op": "set", "kind": "timer", "what": rows[0]["text"], "at": now + rows[0]["at"] - rows[0]["created_at"], "every": None}, now)
    if d["op"] == "rang" and d.get("last"):
        r = db.one("SELECT * FROM reminders WHERE rung_at IS NOT NULL AND kind=? ORDER BY rung_at DESC, id DESC LIMIT 1", d["kind"])
        return f"Your last {d['kind']}" + (f", “{r['text']}”," if r["text"] else "") + f" rang {re.sub(r'^(?=\d)', 'at ', say_time(r['rung_at'], now))}." if r else f"No {d['kind']} has rung yet."
    if d["op"] == "rang":
        rows = [r for r in db.all("SELECT * FROM reminders WHERE rung_at>? ORDER BY rung_at, id", now - 86400) if r["kind"] == d["kind"]]
        clock = lambda t: ("" if datetime.fromtimestamp(t).date() == datetime.fromtimestamp(now).date() else "yesterday at ") + datetime.fromtimestamp(t).strftime("%H:%M")  # noqa: E731
        said = [(f"“{r['text']}” " if r["text"] else "") + f"rang {clock(r['rung_at'])}" + (f", late: it was for {clock(r['at'])} and I wasn't running then" if r["rung_at"] - r["at"] > LATE_S else "") for r in rows]
        return f"No {d['kind']} rang in the last 24 hours, so you missed none." if not said else f"In the last 24 hours: {'; '.join(said)}."
    if d["op"] == "move":
        rows = [r for r in named(db, d) if r["kind"] != "when"][:1 if d["next"] else None]  # (one that waits for something has no time to move)
        if len(rows) != 1:
            return f"Which {d['kind']}? You have " + "; ".join(line(r, now) for r in rows[:6]) + ". Say its words or its time." if rows else f"There is no {d['kind']} like that set."
        try:
            at, every = moved(rows[0], d, now)
        except ValueError as e:
            return f"{e} Nothing is changed."
        db.update("reminders", "id", rows[0]["id"], at=at, every=every)
        d["id"] = rows[0]["id"]
        r = {**rows[0], "at": at, "every": every}
        return f"Changed: {line(r, now)}.{awake_words(r, now)}"
    if d.get("hush"):  # just after a ring it means the one that rang: a daily alarm "stopped" at 7:01 was cancelled for good (2026-12-26)
        rang, left = db.one("SELECT * FROM reminders WHERE rung_at>? AND kind=? ORDER BY rung_at DESC, id DESC LIMIT 1", now - AGAIN_S, d["kind"]), pending(db, d["kind"])
        if rang and all(r["created_at"] <= rang["rung_at"] for r in left):
            still = f" Still set: {'; '.join(line(r, now) for r in left[:6])}. To end {'it' if len(left) == 1 else 'one'} too, say “cancel” and its words." if left else ""
            return f"That {d['kind']} is over, it rang at {datetime.fromtimestamp(rang['rung_at']):%H:%M}.{still}"
        if d["hush"] == "only":
            return "Nothing is ringing now." + (f" Set: {'; '.join(line(r, now) for r in left[:6])}." if left else "")
    gone, which = cancel(db, d, now)
    if which:
        return f"Which {d['kind']}? You have " + "; ".join(line(r, now) for r in which[:6]) + f". Say its words, or “cancel all {d['kind']}s”."
    return f"Cancelled: {'; '.join(line(r, now) for r in gone)}." if gone else f"There is no {d['kind']} like that set."


# -- the time somewhere else (2026-12-24: "what's the time in London" was an AI's guess: it wasn't told the time zone) --------------------------------------------
# Places people name that aren't a zone's own city ("Europe/London" is found by its name). A country with several zones answers with its two best known.
_PLACES = {
    "Asia/Kolkata": "india, mumbai, bombay, delhi, new delhi, bangalore, bengaluru, chennai, hyderabad, pune, ahmedabad, surat, vadodara, rajkot, jaipur, gujarat, ist",
    "Europe/London": "uk, the uk, england, britain, scotland, wales, united kingdom, manchester, birmingham", "Europe/Berlin": "germany, munich, frankfurt, hamburg, cologne",
    "Europe/Paris": "france", "Europe/Madrid": "spain, barcelona", "Europe/Rome": "italy, milan", "Europe/Amsterdam": "netherlands, the netherlands, holland", "Europe/Zurich": "switzerland, geneva",
    "Europe/Vienna": "austria", "Europe/Brussels": "belgium", "Europe/Stockholm": "sweden", "Europe/Oslo": "norway", "Europe/Copenhagen": "denmark", "Europe/Helsinki": "finland",
    "Europe/Athens": "greece", "Europe/Kyiv": "ukraine, kiev", "Asia/Dubai": "uae, the uae, abu dhabi, sharjah", "Asia/Riyadh": "saudi arabia, saudi, jeddah, mecca", "Asia/Qatar": "doha",
    "Asia/Shanghai": "china, beijing, shenzhen, guangzhou", "Asia/Seoul": "korea, south korea", "Asia/Bangkok": "thailand, phuket", "Asia/Ho_Chi_Minh": "vietnam, hanoi", "Asia/Manila": "philippines, the philippines",
    "Asia/Kuala_Lumpur": "malaysia", "Asia/Makassar": "bali", "Asia/Karachi": "pakistan, lahore, islamabad", "Asia/Dhaka": "bangladesh", "Asia/Colombo": "sri lanka", "Asia/Kathmandu": "nepal",
    "Asia/Tokyo": "osaka, kyoto", "Pacific/Auckland": "new zealand, wellington", "Africa/Johannesburg": "south africa, cape town", "Africa/Nairobi": "kenya", "Africa/Lagos": "nigeria",
    "America/New_York": "washington, washington dc, boston, miami, atlanta, philadelphia, new jersey, florida, nyc, est, eastern time",
    "America/Los_Angeles": "california, san francisco, seattle, las vegas, san diego, silicon valley, la, pst, pacific time", "America/Chicago": "texas, houston, dallas, austin, cst, central time",
    "America/Toronto": "ottawa, montreal", "America/New_York America/Los_Angeles": "usa, the usa, us, the us, america, united states, the united states", "America/Toronto America/Vancouver": "canada",
    "Australia/Sydney Australia/Perth": "australia", "Australia/Sydney": "canberra", "America/Sao_Paulo": "brazil, rio, rio de janeiro", "Europe/Moscow": "russia", "America/Mexico_City": "mexico"}


@functools.lru_cache(maxsize=1)
def _zones():
    names = sorted(zoneinfo.available_timezones(), key=lambda z: "/" in z)  # (a zone's city outranks an old one-word name)
    known = {z.rsplit("/", 1)[-1].replace("_", " ").lower(): (z,) for z in names if not z.startswith(("Etc/", "SystemV/", "posix", "right")) and z not in ("Factory", "localtime")}
    return known | {place: tuple(zones.split()) for zones, places in _PLACES.items() for place in places.split(", ")}


def zones_of(place):
    """The time zones a place's name means here, or () when it's no place this PC knows."""
    return _zones().get(re.sub(r"\s+", " ", str(place or "").strip().lower()), ())


def time_until(text, now=None, weeks=False):
    """"3 hours 52 minutes until 18:00.", for a clock time as `when` reads it; for a day "Sunday, 15 August 2027: 234 days from now."."""
    now = now or time.time()
    if text in ("week number", "day of the year"):  # (2026-12-26: Jev called it the PC's state, or an AI guessed it)
        d = datetime.fromtimestamp(now)
        y, w, _ = d.isocalendar()
        return f"It's week {w} of {y}." if text == "week number" else f"Today is day {d.timetuple().tm_yday} of {d.year}."
    if re.fullmatch(rf"{SOME_DAY}|{NEAR_DAY}", text.strip(), re.I):
        d = day_of(text, now) if re.fullmatch(SOME_DAY, text.strip(), re.I) else near_day(text, now)
        n = (d.date() - datetime.fromtimestamp(now).date()).days
        far = {0: "today", 1: "tomorrow", -1: "yesterday"}.get(n) or f"{abs(n):,} days {'from now' if n > 0 else 'ago'}"
        if n == 1 and (d.day, d.month) == (1, 1):  # (New Year's Eve: the hours are what is asked)
            far += f", in {say_length(max(60, round((d.timestamp() - now) / 60) * 60))}"
        if weeks and n >= 7:
            far = f"{say_n(n // 7, 'week')}{' and ' + say_n(n % 7, 'day') if n % 7 else ''} from now"
        return f"{d.strftime('%A')}, {d.day} {d.strftime('%B')} {d.year}: {far}."
    if re.fullmatch(rf"in\s+{_DUR}", text.strip(), re.I):  # ("what time will it be in 90 minutes")
        there = datetime.fromtimestamp(now + seconds(text))
        return f"It will be {there:%H:%M}" + ("." if there.date() == datetime.fromtimestamp(now).date() else f" on {there:%A}, {there.day} {there:%B %Y}.")
    at = when(text, now)[0]
    return f"{say_length(max(60, round((at - now) / 60) * 60))} until {say_time(at, now)}."


# A coin, a die, a number (2026-12-24): drawn here. A language model asked for one only writes the likeliest word
CHANCE = re.compile(r"^(?:(?P<coin>(?:flip|toss)\s+(?:a|the)\s+coin|heads\s+or\s+tails)|(?:roll|throw)\s+(?:(?P<n>an?|the|one|two|three|four|five|six|[1-9])\s+)?(?P<die>dice|die)|"
                    r"(?:(?:pick|choose|give\s+me|tell\s+me|say|generate|draw)\s+)?(?:a|any)\s+(?:random\s+)?number\s+(?:between|from)\s+(?P<a>\d{1,9})\s+(?:and|to)\s+(?P<b>\d{1,9}))$", re.I)


def chance(text):
    """The draw, in words: "Heads." / "You rolled 3 and 5: 8 together." / "17." """
    m = CHANCE.match(text)
    if m["coin"]:
        return secrets.choice(("Heads.", "Tails."))
    if m["die"]:
        n = (m["n"] or "one").lower()
        rolled = [str(1 + secrets.randbelow(6)) for _ in range(int(n) if n.isdigit() else _N.get(n, 1))]
        return f"You rolled {' and '.join(filter(None, (', '.join(rolled[:-1]), rolled[-1])))}" + (f": {sum(map(int, rolled))} together." if len(rolled) > 1 else ".")
    a, b = sorted((int(m["a"]), int(m["b"])))
    return f"{a + secrets.randbelow(b - a + 1)}."


def _said_place(place):
    bare = re.sub(r"^the\s+", "", place.strip(), flags=re.I)
    name = bare.upper() if bare.lower() in ("uk", "us", "usa", "uae", "la", "nyc", "est", "pst", "cst", "ist", "utc", "gmt") else bare.title() if bare == bare.lower() else bare
    return ("the " if bare.lower() in ("uk", "uae", "netherlands", "philippines", "united kingdom") else "") + name


def days_between(a, b=None, weeks=False, now=None):
    """How long since a day ("Friday, 25 December 2026: 4 days ago."), or from one day to another ("45 days from 1 March to 15 April 2027.")."""
    now = now or time.time()
    x = day_of(a, now)
    if b is None:
        if x.timestamp() > now:
            x = day_of(a, now - 365 * 86400)  # (no year said: the last one, not the next)
        n = (datetime.fromtimestamp(now).date() - x.date()).days
    else:
        y = day_of(b, now)
        y = y if y >= x else day_of(b, x.timestamp())
        x, y = sorted((x, y))
        n = (y.date() - x.date()).days
    far = f"{say_n(abs(n) // 7, 'week')}{' and ' + say_n(abs(n) % 7, 'day') if n % 7 else ''}" if weeks and abs(n) >= 7 else say_n(abs(n), "day")
    if b is None:
        return f"{x:%A}, {x.day} {x:%B} {x.year}: " + ("today." if n == 0 else f"{far} {'ago' if n > 0 else 'from now'}.")
    return f"{far[:1].upper()}{far[1:]} from {x.day} {x:%B}{f' {x.year}' if x.year != y.year else ''} to {y.day} {y:%B} {y.year}."


def years_since(day, born=False, now=None):
    """“How old is someone born on 4 May 1999?”, “how long ago was …” (2027-01-01: counted here; an AI guessed, and a day of birth is nobody else's business)."""
    now = now or time.time()
    today, x = datetime.fromtimestamp(now).date(), day_of(day, now).date()
    on = f"{x.day} {x:%B} {x.year}"
    if x > today:
        return f"{on} is still to come."

    def after(n):  # (born on 29 February: 1 March in the other years)
        try:
            return x.replace(year=x.year + n)
        except ValueError:
            return x.replace(year=x.year + n, month=3, day=1)
    n = today.year - x.year - (after(today.year - x.year) > today)
    if born == "days":
        return f"Born on {on}, a {x:%A}: {(today - x).days:,} days old."
    if born:
        return f"Born on {on}, a {x:%A}: {say_n(n, 'year')} old" + (" today." if n and after(n) == today else f" now, and {n + 1} in {say_n((after(n + 1) - today).days, 'day')}.")
    m = ((today.year - x.year) * 12 + today.month - x.month - (today.day < x.day)) % 12
    far = " and ".join(say_n(k, w) for k, w in ((n, "year"), (m, "month")) if k) or say_n((today - x).days, "day")
    return f"{on}, a {x:%A}, was {far} ago."


def time_there(place, zones, now=None):
    """"It's 07:52 in London, 5 h 30 min behind you." for one zone or several; the weekday when it isn't today there."""
    here, bits = (now or datetime.now()).astimezone(), []
    for z in zones:
        t = here.astimezone(zoneinfo.ZoneInfo(z))
        off = int((t.utcoffset() - here.utcoffset()).total_seconds() // 60)
        h, m = divmod(abs(off), 60)
        far = " ".join(x for x in (f"{h} h" if h else "", f"{m} min" if m else "") if x)
        name = z.rsplit("/", 1)[-1].replace("_", " ") if len(zones) > 1 else _said_place(place)
        bits.append(f"{t:%H:%M} in {name}" + (f" on {t:%A}" if t.date() != here.date() else "") + (f", {far} {'ahead of' if off > 0 else 'behind'} you" if off else ", the same as yours"))
    return "It's " + "; ".join(bits) + "."


# The time between two places, and a time of one place in another (2026-12-28: an AI guessed it, and one such question started a research).
_PL, _HERE = r"(?!(?:here|now|my|our|me|you)\b)[a-z][a-z .'-]{1,30}?", r"(?:here|my\s+time|our\s+time|local\s+time|me|my\s+place)"  # ("us" is the country: "3 pm in India to US")
_T = rf"(?:noon|midday|midnight|(?:\d{{1,2}}(?:[:.]\d\d)?|{_NUM})(?:\s*(?:[ap]\.?m\.?|o'?\s?clock))?)"
_WHATS = r"(?:(?:what(?:'s|\s+is)|tell\s+me|what\s+will\s+be)\s+)?(?:the\s+)?"
_BETWEEN = [re.compile(rf"^(?:{x})(?:\s+(?:right\s+)?now)?$", re.I) for x in (
    rf"{_WHATS}time\s+(?:zone\s+)?(?:difference|gap)\s+(?:between\s+(?:(?P<a>{_PL})|{_HERE})\s+and\s+(?:(?P<b>{_PL})|{_HERE})|(?:with|to|from|of|in)\s+(?P<c>{_PL}))",
    rf"how\s+(?:(?:many|much)\s+hours?|far|much)\s+(?:ahead|behind)\s+(?:of\s+(?:(?P<a>{_PL})|{_HERE})\s+)?is\s+(?P<b>{_PL})",
    rf"how\s+(?:(?:many|much)\s+hours?|far|much)\s+is\s+(?P<b>{_PL})\s+(?:ahead|behind)(?:\s+(?:of\s+)?(?:(?P<a>{_PL})|{_HERE}))?",
    rf"(?:what\s+time\s+(?:is\s+it|will\s+it\s+be)|what(?:'s|\s+is|\s+will\s+be)\s+the\s+time)\s+(?:in\s+(?P<b>{_PL})|here)\s+(?:when|if)\s+it(?:'s|\s+is)\s+(?P<t>{_T})\s+(?:in\s+(?P<a>{_PL})|here)",
    rf"(?:when|if)\s+it(?:'s|\s+is)\s+(?P<t>{_T})\s+(?:in\s+(?P<a>{_PL})|here),?\s+what(?:'s|\s+is|\s+will\s+be)?\s+(?:the\s+)?time\s+(?:(?:is\s+it|will\s+it\s+be)\s+)?(?:in\s+(?P<b>{_PL})|here)",
    rf"(?:(?:what(?:'s|\s+is)|convert|change)\s+)?(?P<t>{_T})\s+(?:in\s+)?(?:(?P<a>{_PL})|{_HERE})(?:\s+time)?\s+(?:in|to|into)\s+(?:(?P<b>{_PL})(?:\s+time)?|{_HERE})",
    rf"is\s+it\s+(?:already\s+|still\s+)?(?:morning|afternoon|evening|night(?:\s*time)?|day(?:\s*time)?|late|early|dark)\s+(?:right\s+now\s+|now\s+)?in\s+(?P<now>{_PL})",
    rf"what(?:'s|\s+is)?\s+(?:the\s+)?(?:day|date)\s+(?:is\s+it\s+)?(?:right\s+now\s+|now\s+|today\s+)?in\s+(?P<now>{_PL})")]


def _clock(t):
    """“9”, “3 pm”, “noon” -> _hour's answer; ValueError when no clock has it."""
    return _hour(re.sub(r"^midday$", "noon", t.lower()) if not re.fullmatch(rf"\d{{1,2}}|{_NUM}", t, re.I) else f"at {t.lower()}")


def between(text):
    """“Time difference between Delhi and Sydney”, “3 pm London time in India”, “is it night in New York” -> {"a", "b": places ("": here), "t": a time of `a`, None: now}, None: no such question
    about places this PC knows."""
    c = re.sub(r"\s+", " ", str(text or "").replace("’", "'")).strip(" ?.!")
    m = next((m for rx in _BETWEEN if (m := rx.match(c))), None)
    if not m:
        return None
    g = {k: v for k, v in m.groupdict().items() if v}
    a, b = g.get("a", ""), g.get("now") or g.get("b") or g.get("c") or ""
    if a == b or any(x and not zones_of(x) for x in (a, b)):
        return None
    try:
        if g.get("t") and not _clock(g["t"]):
            return None
    except ValueError:  # ("what is 30 in China in India")
        return None
    return {"a": a, "b": b, "t": g.get("t"), **({"now": True} if g.get("now") else {})}


def time_between(ask, now=None):
    """The answer to `between`, from the PC's own time zones (summer time as it is today); an hour said bare is the day's: 7 to 12 in the morning, 1 to 6 after noon."""
    here = (now or datetime.now()).astimezone()
    one = lambda z: here.astimezone(zoneinfo.ZoneInfo(z)) if z else here  # noqa: E731
    named = lambda x, z, zs: "here" if not z else z.rsplit("/", 1)[-1].replace("_", " ") if len(zs) > 1 else _said_place(x)  # noqa: E731
    A, B = zones_of(ask["a"]) if ask["a"] else ("",), zones_of(ask["b"]) if ask["b"] else ("",)
    if ask.get("now"):
        return "It's " + "; ".join(f"{one(z):%H:%M} on {one(z):%A} in {named(ask['b'], z, B)}" for z in B) + "."
    out = []
    for za in A:
        for zb in B:
            at = one(za)
            if ask["t"]:
                h, mi, sure = _clock(ask["t"])
                at = at.replace(hour=h + 12 if not sure and 1 <= h <= 6 else h, minute=mi, second=0)
            to = at.astimezone(zoneinfo.ZoneInfo(zb) if zb else here.tzinfo)
            na, nb, days = named(ask["a"], za, A), named(ask["b"], zb, B), (to.date() - at.date()).days
            day = {1: " the next day", -1: " the day before"}.get(days, "")
            if ask["t"]:
                out.append(f"When it's {at:%H:%M} {'here' if not za else 'in ' + na}, it's {to:%H:%M}{day} {'here' if not zb else 'in ' + nb}.")
                continue
            off = int((to.utcoffset() - at.utcoffset()).total_seconds() // 60)
            far = " ".join(x for x in (f"{abs(off) // 60} h" if abs(off) >= 60 else "", f"{abs(off) % 60} min" if off % 60 else "") if x)
            first, than = (nb, na) if zb else (na, nb)
            off = off if zb else -off
            other, own = (to, at) if zb else (at, to)
            out.append(f"{first[0].upper()}{first[1:]} is {far + (' ahead of ' if off > 0 else ' behind ') + ('you' if than == 'here' else than) if off else 'on the same time as ' + ('you' if than == 'here' else than)}"
                       f": it's {other:%H:%M} there" + (f" on {other:%A}" if other.date() != own.date() else "") + (f" and {own:%H:%M} in {than}" if than != "here" else "") + ".")
    return " ".join(out)


def _selfcheck():
    import tempfile
    from pathlib import Path
    # a reminder on a day they told Monday (2027-01-02)
    _noon, _told = datetime(2027, 1, 2, 12).timestamp(), {"my birthday": "my birthday is on March 4th, 1990", "my sister's birthday": "my sister's birthday is on 2 January", "our anniversary": "our anniversary is 9/5"}

    def _on(x):
        d = parse(x, _noon)
        d = d and d["op"] == "told" and on_told(d, _told.get(d["of"]), _noon)
        return d and ((d["what"], datetime.fromtimestamp(d["at"]).strftime("%Y-%m-%d %H:%M"), (d["every"] or {}).get("month")) if d["op"] == "set" else d["why"])
    for x, want_ in (("remind me of my birthday", ("my birthday", "2027-03-04 09:00", None)), ("remind me a week before my birthday to book a table", ("book a table", "2027-02-25 09:00", None)), ("remind me the day before my birthday", ("my birthday on 4 March", "2027-03-03 09:00", None)),
                     ("remind me on my birthday every year at 7 pm to call mom", ("call mom", "2027-03-04 19:00", 3)), ("remind me to call her on my sister's birthday", ("call her", "2028-01-02 09:00", None)), ("remind me to order a cake 2 days before my birthday at 18:30", ("order a cake", "2027-03-02 18:30", None)),
                     ("remind me of my birthday a week before", ("my birthday on 4 March", "2027-02-25 09:00", None)), ("remind me every year on my birthday", ("my birthday", "2027-03-04 09:00", 3)), ("set a yearly reminder for my birthday", ("my birthday", "2027-03-04 09:00", 3)), ("remind me when it's my birthday", ("my birthday", "2027-03-04 09:00", None)),
                     ("remind me at 7 pm to pack one day before my birthday", ("pack", "2027-03-03 19:00", None)), ("remind me one day before my birthday at 8 in the evening", ("my birthday on 4 March", "2027-03-03 20:00", None)), ("remind me 1 month before my birthday", ("my birthday on 4 March", "2027-02-04 09:00", None)),
                     ("remind me of my brother's birthday", "I don't know when your brother's birthday is. Say it with the day, like “remind me of my brother's birthday on 4 March”.")):
        assert _on(x) == want_, (x, _on(x), want_)
    assert "9/5" in _on("remind me of our anniversary") and parse("remind me of my brother's birthday on 4 March", _noon)["op"] == "set"
    assert not any(_on(x) for x in ("remind me of my birthday at 9", "remind me about my birthday party tomorrow", "remind me to buy a gift for my birthday", "remind me to call mom on my birthday to say hi", "when is my birthday"))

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
            ("set a timer for the eggs, 8 minutes", "timer", "eggs", now + 480), ("set a timer for the eggs for 8 minutes", "timer", "eggs", now + 480),
            ("timer for pasta 10 minutes", "timer", "pasta", now + 600), ("set a timer for 1 hour and 5 minutes", "timer", "", now + 3900),
            ("set a 5-minute pasta timer", "timer", "pasta", now + 300), ("start a timer for 90 seconds for the eggs", "timer", "eggs", now + 90),
            ("timer for an hour", "timer", "", now + 3600),
            ("set an alarm for half past six", "alarm", "", at(2026, 12, 23, 18, 30)), ("wake me at half past six tomorrow", "alarm", "wake up", at(2026, 12, 24, 6, 30)), ("wake me at quarter to seven", "alarm", "wake up", at(2026, 12, 24, 6, 45)),
            ("get me up at 7", "alarm", "wake up", at(2026, 12, 24, 7)), ("make sure i'm up by 7 am", "alarm", "wake up", at(2026, 12, 24, 7)), ("don't let me sleep past 8", "alarm", "wake up", at(2026, 12, 24, 8)), ("6 am alarm", "alarm", "", at(2026, 12, 24, 6)),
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
    # said in other words, a repeat with its hours (2026-12-30)
    for said, want in (("alert me at 5 to leave", ("set", "leave", at(2026, 12, 23, 17))), ("please nudge me in 10 minutes", ("set", "", now + 600)), ("tell me to leave at 5", ("set", "leave", at(2026, 12, 23, 17))),
                       ("don't let me forget to call the clinic at 5", ("set", "call the clinic", at(2026, 12, 23, 17))), ("make sure I don't forget the keys at 5", ("set", "the keys", at(2026, 12, 23, 17))),
                       ("I need to call the clinic at 5, remind me", ("set", "call the clinic", at(2026, 12, 23, 17))), ("stop reminding me to drink water", ("cancel", "drink water", None)), ("stop reminding me every hour to drink water", ("cancel", "drink water", None)),
                       ("don't remind me to drink water anymore", ("cancel", "drink water", None)), ("no more water reminders", ("cancel", "water", None)), ("stop reminding me", ("cancel", "", None))):
        d = parse(said, now) or {}
        assert (d.get("op"), d.get("what"), d.get("at")) == want, (said, d)
    assert not any((parse(x, now) or {}).get("op") == "set" for x in ("tell me at what time the shop opens", "tell me about the war of 1812", "alert me when it rains at 5", "ping me", "tell me in 5 minutes how magnets work", "i need to be at work at 9"))
    win_ = parse("remind me every hour from 9 to 5 to stretch", now)
    assert (win_["what"], win_["every"]) == ("stretch", {"type": "every", "seconds": 3600, "from": "09:00", "to": "17:00"}) and win_["at"] == routines.next_occurrence(win_["every"], now) > now, win_
    end_ = parse("remind me every 2 hours until 8 pm to stretch", now)
    assert (end_["what"], end_["at"], end_["every"]["until"]) == ("stretch", now + 7200, at(2026, 12, 23, 20)) and parse("remind me to look up every 30 minutes until 6", now)["every"]["until"] == at(2026, 12, 23, 18), end_
    sip_ = parse("remind me to drink water every hour until 6 pm", now)  # (refused until 2026-12-30: a repeat knew no end)
    assert (sip_["op"], sip_["what"], sip_["at"], sip_["every"]) == ("set", "drink water", now + 3600, {"type": "every", "seconds": 3600, "until": at(2026, 12, 23, 18)}), sip_
    assert parse("remind me every hour from 10 pm to 6 am to check", now)["op"] == "cant" and parse("remind me every 12 hours until 5 pm to stretch", now)["op"] == "cant"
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
    for said in ("remind me to submit the form before Friday", "remind me to take medicine every other day at 9 am",
                 "remind me to pay rent every month at 9 am", "remind me to take medicine every day until Sunday",
                 "remind me to take my medicine at 9 am and 9 pm", "remind me to call Sam at 5 and to email Neha at 6", "remind me to call Ravi between 5 and 6 pm",
                 "remind me to water the plants every 2 days at 9 am", "remind me to stretch twice a day", "remind me to call mom after lunch",
                 "remind me to call mom after 5", "remind me to call Sam in 10 mins and open YouTube"):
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
        for s, asked, told, want in (("remind me about that tomorrow", "when does my passport expire?", "On 3 January.", "“when does my passport expire?”"),  # 2026-12-24: it rang with "that"
                                       ("remind me to do that in 2 hours", "", "Reminder: call the bank", "“call the bank”"), ("remind me of this at 6 pm", "word " * 60, "", "“" + "word " * 31 + "word…”"),
                                       ("remind me about this email tomorrow", "hello", "hi", "this email")):
            assert about(parse(s, now), asked, told)["what"] == want, (s, about(parse(s, now), asked, told))
        one = {"id": 7, "kind": "reminder"}
        for s, want in (("change it to 6 pm", "at 6 pm"), ("make it 6 pm", "at 6 pm"), ("no, make that 7 instead", "at 7"), ("move it to tomorrow at 9", "tomorrow at 9"), ("change it to every Monday at 9", "every Monday at 9")):
            got = follow(s, one, now)
            assert got and (got["op"], got["id"]) == ("move", 7) and (got["to"] or "").lower() == want.lower(), (s, got)
        assert follow("make it 10 minutes later", one, now)["by"] == 600 and follow("cancel it", one)["op"] == follow("no, delete that", one)["op"] == "cancel"
        assert not any(follow(s, one, now) for s in ("make it shorter", "change it to blue", "make it a pdf", "set it on the table", "cancel my flight", "stop", "move it to documents", "open it"))
        assert "Nothing was said" in about(parse("remind me about that tomorrow", now), "", "")["why"] and about({"op": "list"}, "a", "b") == {"op": "list"}
        assert say("wake me up at 7") == "Alarm set tomorrow at 07:00. This PC has to be awake then."
        assert "awake" not in say("wake me up in 20 minutes") and "awake" not in say("remind me tomorrow at 9 to pay the gas"), "soon, or a reminder (it is told late): not said"
        assert awake_words({"kind": "alarm", "at": now + 600, "every": {"type": "daily"}}, now) and not awake_words({"kind": "alarm", "at": now + 600, "every": None}, now), \
            "a repeating one rings again long after"
        db.c.execute("DELETE FROM reminders WHERE text = 'pay the gas' OR (kind = 'alarm' AND at < ?)", (now + 3600,))
        assert say("remind me every day at 9 pm to stretch") == "I'll remind you at 21:00: stretch. That repeats: " + routines.schedule_words(
            {"type": "daily", "time": "21:00", "weekdays": list(range(7))}) + "."
        assert say("how long is left on my timer", now + 60) == "Timer: 9 minutes left."
        assert say("whats on my reminders") == say("my reminders") == say("what reminders do I have") and say("any reminders today") == say("do I have any reminders today")
        assert say("what reminders do I have for tomorrow") == say("do I have any reminders tomorrow") == "- “pay rent” tomorrow at 09:00\n- “stretch” tomorrow at 21:00 (Every day at 21:00)", say("what reminders do I have for tomorrow")
        assert re.fullmatch(r"“stretch” .*\b21:00 \(Every day at 21:00\)\.", say("do I have a reminder on Sunday")) and say("do I have an alarm on Sunday") == "You have no alarms set for Sunday.", say("do I have a reminder on Sunday")  # (a daily one rings then too)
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
        assert say("are you quiet", t1) == "No, I'm not holding anything back." and quiet_until(db, t1) == 0
        assert say("don't disturb me for 30 minutes", t1).startswith(f"Quiet until {say_time(t1 + 1800, t1)}:") and quiet_until(db, t1 + 1700) == t1 + 1800 and quiet_until(db, t1 + 1801) == 0, "it ends by itself"
        assert say("stop notifications for an hour", t1).endswith("is for those.") and quiet_until(db, t1) == t1 + 3600 and "other apps" not in say("don't notify me for 30 minutes", t1)
        assert parse("turn off my notifications until 5 pm", t1)["until"] == when("5 pm", t1)[0] and not any((parse(x, t1) or {}).get("op") == "quiet" for x in (
            "stop notifications", "turn off notifications for WhatsApp", "mute notifications for WhatsApp for an hour", "stop notifications from Chrome", "turn on notifications for an hour"))
        assert say("are you being quiet now", t1 + 60).startswith("Yes, until") and say("you can disturb me again", t1 + 60) == "You get my notices again." and quiet_until(db, t1 + 60) == 0
        assert say("do not disturb", t1).startswith("Quiet until") and quiet_until(db, t1) == t1 + QUIET_S and say("end the quiet time", t1).startswith("You get")
        assert parse("don't disturb me until 5 pm", t1)["until"] == when("5 pm", t1)[0] and parse("be quiet for an hour", t1)["until"] == t1 + 3600 and parse("don't disturb me until the meeting is over", t1)["op"] == "cant"
        assert not any((parse(x, t1) or {}).get("op") == "quiet" for x in ("be quiet", "quiet", "don't disturb the other tasks", "turn on focus mode", "start a 25 minute focus timer", "leave me alone", "disturb me", "turn on do not disturb", "turn off do not disturb", "do not disturb mode on"))
        thu = datetime(2026, 12, 24, 16, 0).timestamp()  # a Thursday
        dec_, late_ = at(2026, 12, 24, 10), at(2028, 10, 20, 10)
        for said_, now_, want_ in (("diwali", dec_, "Friday, 29 October 2027: 309 days from now."), ("holi", dec_, "Monday, 22 March 2027: 88 days from now."), ("diwali this year", dec_, "Sunday, 8 November 2026: 46 days ago."),
                                   ("diwali", late_, "Monday, 5 November 2029: 381 days from now."), ("uttarayan", dec_, "Thursday, 14 January 2027: 21 days from now."), ("christmas next year", dec_, "Saturday, 25 December 2027: 366 days from now.")):
            assert time_until(said_, now_) == want_, (said_, time_until(said_, now_))
        assert parse("remind me on diwali at 7 pm to light the lamps", dec_)["at"] == at(2027, 10, 29, 19) and day_of("diwali 2050", dec_) is None, "the table ends: no day is made up"
        for said_, at_ in (("remind me a week before christmas to buy gifts", at(2027, 12, 18, 9)), ("remind me to book tickets 2 weeks before diwali", at(2027, 10, 15, 9)), ("remind me the day before 15 january to pay", at(2027, 1, 14, 9)), ("remind me the day before holi at 6 pm to call dad", at(2027, 3, 21, 18))):
            assert (parse(said_, dec_ + 2 * 86400) or {}).get("at") == at_, (said_, parse(said_, dec_ + 2 * 86400))
        assert (parse("remind me every diwali to light the lamps", dec_) or {}).get("op") != "set", "never the same date every year"
        for said_, want_ in (("tomorrow", "Friday, 25 December 2026: tomorrow."), ("last friday", "Friday, 18 December 2026: 6 days ago."), ("in 10 days", "Sunday, 3 January 2027: 10 days from now."),
                             ("two weeks ago", "Thursday, 10 December 2026: 14 days ago."), ("the day after tomorrow", "Saturday, 26 December 2026: 2 days from now."), ("last thursday", "Thursday, 17 December 2026: 7 days ago.")):
            assert time_until(said_, thu) == want_, (said_, time_until(said_, thu))
        assert all(time_until(x, thu).startswith("Friday, ") for x in ("friday", "this friday", "next friday", "this coming friday")) and time_until("a week from now", thu).startswith("Thursday, 31 December"), "the Friday a reminder would be set for"
        assert say("how long has the stopwatch been running", t1) == "No stopwatch is running. Say “start a stopwatch”." and say("start a stopwatch", t1) == "The stopwatch is running."
        assert say("check the stopwatch", t1 + 190) == "The stopwatch is at 3 minutes 10 seconds." and say("stop the stopwatch", t1 + 200) == "Stopped at 3 minutes 20 seconds." and say("stop the stopwatch", t1 + 201).startswith("No stopwatch")
        assert {chance("flip a coin") for _ in range(200)} == {"Heads.", "Tails."} and {chance("roll a dice") for _ in range(400)} == {f"You rolled {i}." for i in range(1, 7)}
        assert {chance("pick a number between 3 and 1") for _ in range(200)} == {"1.", "2.", "3."} and re.fullmatch(r"You rolled \d and \d: \d+ together\.", chance("roll two dice"))
        assert not any(CHANCE.match(x) for x in ("flip the image", "roll back the change", "pick a colour", "write a function that rolls a dice", "a number"))
        # one that is set, moved (2026-12-24): a clock keeps its day, a day its clock, a repeat its days; what isn't clear or has passed changes nothing
        t2 = at(2026, 12, 28, 14, 40)
        for s in ("remind me at 5 pm to call Mia", "remind me every day at 9 am to take my pills", "set an alarm for 6 am tomorrow", "set a timer for 10 minutes"):
            say(s, t2)
        assert parse("move my 5 o'clock reminder to 6", now)["op"] == "move" and parse("cancel my 5 o'clock reminder", now)["op"] == "cancel", "o'clock is a time too (it went to the calendar, 2026-12-30)"
        for s, want in (("move my 5 pm reminder to 6", "Changed: “call Mia” at 18:00."), ("change the reminder to call Mia to tomorrow", "Changed: “call Mia” tomorrow at 18:00."),
                        ("push my call Mia reminder back by 30 minutes", "Changed: “call Mia” tomorrow at 18:30."), ("move the call Mia reminder to 4 pm", "Changed: “call Mia” tomorrow at 16:00."),
                        ("change the pills reminder to 10", "Changed: “take my pills” tomorrow at 10:00 (Every day at 10:00)."), ("move my pills reminder to every monday at 8 am", "Changed: “take my pills” on 4 January at 08:00 (Mon at 08:00)."),
                        ("change my alarm from 6 to 7", "Changed: Alarm tomorrow at 07:00. This PC has to be awake then."), ("move my alarm 10 minutes earlier", "Changed: Alarm tomorrow at 06:50. This PC has to be awake then."), ("add 5 minutes to the timer", "Changed: Timer: 15 minutes left."),
                        ("change the timer to 20 minutes", "Changed: Timer: 20 minutes left."), ("move my reminder to 6", "Which reminder? You have "), ("move my dentist reminder to 6", "There is no reminder like that set."),
                        ("push my pills reminder by 10 minutes", "That one repeats."), ("move the pills reminder to tomorrow", "That one repeats, and that is one day only.")):
            before = [(r["id"], r["at"], r["every"]) for r in pending(db)]
            got = say(s, t2)
            assert got.startswith(want) and (got.startswith("Changed") or got.endswith("Nothing is changed.") or "Which" in got or "no reminder" in got), (s, got)
            assert got.startswith("Changed") or before == [(r["id"], r["at"], r["every"]) for r in pending(db)], (s, "changed though it said no")
        assert say("cancel my 4 pm reminder", t2) == "Cancelled: “call Mia” tomorrow at 16:00." and say("remind me tomorrow at 4 pm to call Mia", t2)
        assert "has already passed. Nothing is changed." in say("move the call Mia reminder to today at 9 am", t2)
        assert [parse(s, t2) and parse(s, t2)["op"] for s in ("snooze that reminder for 10 minutes", "snooze it until 6 pm", "add 10 more minutes to my timer", "move my meeting to 6", "change my reminder to buy milk", "set the alarm for 7 am")] == ["again", "again", "move", None, None, "set"]
        for r in pending(db):
            drop(db, r["id"])
        assert say("did i miss any reminders", t2 + 5 * 86400).startswith("No reminder rang in the last 24 hours")
        add(db, {"kind": "reminder", "what": "call Mia", "at": t2, "every": None}, t2 - 60), due(db, t2 + 3600)
        last_ = [say("what was my last reminder", t2 + 5 * 86400), say("what did you just remind me of", t2 + 3700), say("which alarm just rang", t2 + 3700)]
        assert last_ == ["Your last reminder, “call Mia”, rang on 28 December at 15:40.", "Your last reminder, “call Mia”, rang at 15:40.", "Your last alarm, “wake up”, rang on 26 December at 12:00."] and answer(db, {"op": "rang", "kind": "timer", "last": True}, 0).startswith(("No timer has rung", "Your last timer")), last_
        assert not any(_LAST.match(x) for x in ("what was my last meeting", "what's my next reminder", "delete my last reminder", "what was that", "show my last alarm clock app"))
        assert say("did i miss any reminders", t2 + 3700) == "In the last 24 hours: “call Mia” rang 15:40, late: it was for 14:40 and I wasn't running then."
        db.c.execute("DELETE FROM reminders WHERE text='call Mia'")
        assert say("snooze it for 5 minutes", t1 + 80).startswith("I'll remind you at 13:06") and say("cancel all reminders", t1 + 81).startswith("Cancelled")
        assert say("snooze", t1 + 7200).startswith("Nothing rang"), "long over: not what is meant"
        # about one that is set (2026-12-26): asked, skipped for a day, back on, repeated, silenced
        t4 = at(2027, 1, 4, 22, 0)
        assert say("is my alarm on", t4) == "You have no alarms set." and say("mute the alarm", t4) == "Nothing is ringing now." and say("turn my alarm back on", t4).startswith("I have no alarm to turn back on")
        say("set an alarm for 7 am every day", t4)
        for s in ("is my alarm on", "did you set the alarm", "is there an alarm set for tomorrow", "is there an alarm for tomorrow"):
            assert say(s, t4).startswith("Alarm tomorrow at 07:00"), (s, say(s, t4))
        assert say("how long until my alarm rings", t4).endswith("That is in 9 hours.") and say("silence the alarm", t4).startswith("Nothing is ringing now. Set: Alarm tomorrow")
        got = say("skip tomorrow's alarm", t4)
        assert got.startswith("Skipped: Alarm tomorrow at 07:00. It goes on after that: Alarm") and [r["at"] for r in pending(db, "alarm")] == [at(2027, 1, 6, 7, 0)], got
        assert say("no alarm tomorrow", t4).startswith("There is no alarm set for tomorrow. Set: ") and len(pending(db, "alarm")) == 1
        assert say("repeat my alarm every weekday", t4).startswith("Changed: Alarm") and pending(db, "alarm")[0]["every"]["time"] == "07:00"
        say("cancel my alarm", t4)
        got = say("turn my alarm back on", t4)
        assert got.startswith("Back on: Alarm") and len(pending(db, "alarm")) == 1 and say("turn on my alarm", t4).startswith("It is on: Alarm"), got
        say("cancel all alarms", t4), say("wake me up at 6 am tomorrow", t4)
        assert say("don't wake me up tomorrow", t4).startswith("Cancelled: ") and not pending(db, "alarm")
        say("set a timer for 10 minutes", t4)
        got = say("restart the timer", t4 + 300)
        assert [r["at"] for r in pending(db, "timer")] == [t4 + 900], (got, pending(db, "timer"))
        due(db, t4 + 901)
        assert say("start the timer again", t4 + 960) and [r["at"] for r in pending(db, "timer")] == [t4 + 1560]
        db.c.execute("DELETE FROM reminders WHERE kind!='reminder' AND created_at>=?", (t4,))
        for s in ("is there an alarm app for windows", "how long is the timer function", "did the alarm component get fixed", "repeat my alarm code", "turn on the alarm light", "is the timer in python precise", "skip the reminder email", "restart the timer service"):
            assert parse(s, t4) is None or parse(s, t4)["op"] not in ("list", "skip", "back", "restart", "move"), (s, parse(s, t4))
        # a time without its colon, and several alarms (2026-12-29)
        noon = at(2026, 12, 23, 12, 0)
        for x, want in (("set a timer for 5 minutes and one for 10", (5, 10)), ("set two timers, 5 minutes and 10 minutes", (5, 10)), ("set three timers for 5, 10 and 15 minutes", (5, 10, 15)), ("set a timer for 1 hour and another for 90 minutes", (60, 90))):
            assert [round((r["at"] - noon) / 60) for r in parse(x, noon)["all"]] == list(want), (x, parse(x, noon))
        assert parse("set a timer for 5 minutes and one for the pasta", noon)["op"] == "cant" and [r["at"] for r in parse("set an alarm for 6 am and another at 7", noon)["all"]] == [at(2026, 12, 24, 6, 0), at(2026, 12, 24, 7, 0)]
        assert [r["at"] for r in parse("set an alarm for 6 and one for 6:15", noon)["all"]] == [at(2026, 12, 23, 18, 0), at(2026, 12, 23, 18, 15)]
        for x, want in (("wake me up at 6 30", (24, 6, 30)), ("wake me up at six thirty", (24, 6, 30)), ("wake me up at 630", (24, 6, 30)), ("set an alarm for 6 30", (23, 18, 30)), ("set an alarm for seven fifteen tomorrow", (24, 7, 15)), ("remind me at 5 45 to call the bank", (23, 17, 45)),
                        ("remind me at five forty five to call the bank", (23, 17, 45)), ("remind me tomorrow at 10 30 to run", (24, 10, 30)), ("remind me at 9 oh five pm to run", (23, 21, 5)), ("alarm at 7 15 pm", (23, 19, 15)), ("remind me to stretch at 6 30 every day", (23, 18, 30))):
            assert parse(x, noon).get("at") == at(2026, 12, *want), (x, parse(x, noon))
        assert parse("remind me to stretch at 6 30 every day", noon)["what"] == "stretch" and parse("remind me to buy 6 30 watt bulbs at 7", noon)["what"] == "buy 6 30 watt bulbs" and parse("remind me at 5 30 pages to read", noon)["op"] == "cant"
        assert [clock_words(x) for x in ("close Chrome at 10 45", "play lofi at 9 15 pm", "lock my pc at 630", "set the volume at 100", "play the video at 720", "start the server at 1200", "open it at 5 people")] == \
            ["close Chrome at 10:45", "play lofi at 9:15 pm", "lock my pc at 6:30", "set the volume at 100", "play the video at 720", "start the server at 1200", "open it at 5 people"]
        assert parse("move my alarm to 6 45", noon)["to"] == "at 6:45" and parse("cancel my 6 30 alarm", noon) == parse("cancel my 6:30 alarm", noon) and parse("change my 6 30 am alarm to 7", noon)["what"] == "6:30 am"
        for x, want in (("set alarms for 6 and 7 am", [(24, 6, 0), (24, 7, 0)]), ("wake me up at 6 and 6 30", [(24, 6, 0), (24, 6, 30)]), ("set an alarm for 6 am and another for 7 am", [(24, 6, 0), (24, 7, 0)]), ("set two alarms for 6 and 6:30 am tomorrow", [(24, 6, 0), (24, 6, 30)]),
                        ("set alarms for 6, 6:15 and 6:30 am", [(24, 6, 0), (24, 6, 15), (24, 6, 30)])):
            d = parse(x, noon)
            assert d["op"] == "several" and [r["at"] for r in d["all"]] == [at(2026, 12, *w) for w in want], (x, d)
        assert parse("set three alarms for 6 and 7 am", noon)["op"] == "cant"
        for x, want in (("set a timer for 20 minutes and lock my pc", "“lock your pc”: now, or when the timer rings? I've set nothing yet. Say the timer by itself, and then “lock my pc” for now or “lock my pc in 20 minutes” for then."),
                        ("set an alarm for 7 am and play some music", "“play some music”: now, or when the alarm rings? I've set nothing yet. Say the alarm by itself, and then “play some music” for now or “play some music at 07:00” for then.")):
            assert parse(x, noon) == {"op": "cant", "why": want}, parse(x, noon)
        # paused, several at once (2026-12-26)
        for r in pending(db, "timer"):
            db.update("reminders", "id", r["id"], cancelled_at=1.0)
        tell = lambda x, at: answer(db, parse(x, at), at)  # noqa: E731
        assert tell("pause the timer", t4).startswith("No timer is running with me.") and tell("resume the timer", t4).startswith("No timer is paused")
        tell("set a timer for 10 minutes", t4)
        assert tell("pause the timer", t4 + 240).startswith("Paused, with 6 minutes left") and not pending(db, "timer") and tell("resume the timer", t4 + 1240).startswith("Going on: ")
        assert [round(r["at"] - t4) for r in pending(db, "timer")] == [1600] and tell("resume my timer", t4 + 1241).startswith("It is running: ")
        tell("restart the timer", t4 + 1300)
        assert [round(r["at"] - t4) for r in pending(db, "timer")] == [1900], "as long as it was asked for, the pause left out"
        for x, want in (("set two timers for 5 and 10 minutes", [300, 600]), ("set a timer for 5 minutes and another for 10 minutes", [300, 600]), ("set timers for 1, 2 and 3 minutes", [60, 120, 180]),
                        ("set a timer for 30 seconds and a timer for 1 hour", [30, 3600])):
            assert [round(y["at"] - t4) for y in parse(x, t4)["all"]] == want, (x, parse(x, t4))
        assert parse("set a timer for 1 hour and 10 minutes", t4)["op"] == "set" and parse("set two timers for 5 minutes", t4)["op"] == "cant" and parse("set three timers for 5 and 10 minutes", t4)["op"] == "cant"
        assert tell("set two timers for 5 and 10 minutes", t4 + 1300).count("imer") >= 2 and len(pending(db, "timer")) == 3 and tell("pause the timer", t4 + 1301).startswith("Which timer?")
        for x in ("pause the music", "resume the meeting", "hold the timer for me", "continue the timer app"):
            assert parse(x, t4) is None or parse(x, t4)["op"] not in ("pause", "resume"), x
        db.c.execute("DELETE FROM reminders WHERE kind='timer'")
        # "stop the alarm" as it rings: that ring, never tomorrow's; "cancel" means what it says, and so does "stop" for one set since, or long after the ring (2026-12-26)
        t3 = at(2027, 1, 4, 7, 0)
        say("set an alarm for 7 am every day", t3 - 3600)
        assert [r["kind"] for r in due(db, t3 + 1)] == ["alarm"]
        for s in ("stop the alarm", "turn off the alarm", "turn off my alarm"):
            got = say(s, t3 + 60)
            assert got.startswith("That alarm is over, it rang at 07:00. Still set: Alarm tomorrow at 07:00") and len(pending(db, "alarm")) == 1, (s, got)
        assert say("stop the alarm", t3 + 3600).startswith("Cancelled: Alarm tomorrow") and not pending(db, "alarm"), "an hour later: the one that is set"
        say("set a timer for 1 minute", t3), due(db, t3 + 61)
        assert say("stop the timer", t3 + 70) == "That timer is over, it rang at 07:01."
        say("set a timer for 10 minutes", t3 + 80)
        assert say("stop the timer", t3 + 90).startswith("Cancelled: Timer"), "set after the ring: that one"
        db.c.execute("DELETE FROM reminders WHERE kind!='reminder' AND created_at>=?", (t3 - 3600,))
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
    at_ = datetime(2026, 12, 24, 3, 0, tzinfo=zoneinfo.ZoneInfo("Asia/Kolkata"))
    # New Year is near (2026-12-26): a day with a name in a reminder, only after "on" or "at"; its eve; and the next Friday, said on a Friday
    monday_, friday_ = at(2026, 12, 28, 10), at(2027, 1, 1, 0, 30)
    for said_, then_ in (("remind me on new year's eve at 6 pm to buy cake", at(2026, 12, 31, 18)), ("remind me to call home on christmas", at(2027, 12, 25, 9)), ("remind me at new year to call home", at(2027, 1, 1, 9)),
                         ("remind me on christmas eve at 7 pm to call home", at(2027, 12, 24, 19)), ("remind me to buy a christmas cake tomorrow at 5 pm", at(2026, 12, 29, 17)), ("set a reminder for new year's eve at 6 pm", at(2026, 12, 31, 18)),
                         ("set an alarm for new year's day at 8 am", at(2027, 1, 1, 8)), ("set a reminder for christmas shopping", None),
                         ("remind me on new year's eve at midnight to call mom", at(2027, 1, 1)), ("set an alarm for midnight on new year's eve", at(2027, 1, 1)), ("remind me on christmas eve at 12 am to call mom", at(2027, 12, 25)),
                         ("remind me on new year's day at midnight to call mom", at(2027, 1, 1)), ("remind me to ask what we do on new year's eve tomorrow at 5 pm", at(2026, 12, 29, 17)), ("remind me tonight at midnight to call mom", at(2026, 12, 29)),
                         ("remind me tonight at 8 to call mom", at(2026, 12, 28, 20)), ("remind me next friday to water the plants", at(2027, 1, 1, 9))):
        assert (got_ := parse(said_, monday_)).get("at") == then_, (said_, got_)
    for said_, then_, day_ in (("remind me every 5th to pay rent", at(2027, 1, 5, 9), 5), ("remind me every 5th of the month at 10 am to pay rent", at(2027, 1, 5, 10), 5), ("remind me to pay rent every 31st", at(2026, 12, 31, 9), 31),
                               ("remind me every christmas to call home", at(2027, 12, 25, 9), 25), ("remind me every year on new year's day at 8 am to call home", at(2027, 1, 1, 8), 1)):
        assert (got_ := parse(said_, monday_)).get("at") == then_ and got_["every"]["day"] == day_, (said_, got_)
    for way_, then_ in (("on the 30th of next month", at(2027, 1, 30, 9)), ("next month on the 5th at 6 pm", at(2027, 1, 5, 18)), ("on the first", at(2027, 1, 1, 9)), ("on the thirty first at 5 pm", at(2026, 12, 31, 17)),
                        ("on the second of february", at(2027, 2, 2, 9)), ("on the 2nd of february", at(2027, 2, 2, 9)), ("on the 5th march at 6 pm", at(2027, 3, 5, 18)), ("on the 15th of august 2028", at(2028, 8, 15, 9)), ("at the end of the month", at(2026, 12, 31, 9)), ("today evening", at(2026, 12, 28, 18)), ("today night at 10", at(2026, 12, 28, 22)),
                        ("at midday", at(2026, 12, 28, 12)), ("in a quarter of an hour", at(2026, 12, 28, 10, 15)), ("in a few minutes", at(2026, 12, 28, 10, 5)), ("a week from today", at(2027, 1, 4, 10)), ("two hours later", at(2026, 12, 28, 12)),
                        ("at 530 pm", at(2026, 12, 28, 17, 30)), ("at 1230 pm", at(2026, 12, 28, 12, 30)), ("at 17 30", at(2026, 12, 28, 17, 30)), ("at 1730 hours", at(2026, 12, 28, 17, 30)), ("at 5 pm sharp", at(2026, 12, 28, 17)),
                        ("weekly on friday", at(2027, 1, 1, 9)), ("on 30 december morning", at(2026, 12, 30, 9)), ("on the 31st evening", at(2026, 12, 31, 18)), ("on 30 december night", at(2026, 12, 30, 20))):
        for said_ in (f"remind me {way_} to call home", f"remind me to call home {way_}"):
            assert ((got_ := parse(said_, monday_)) or {}).get("at") == then_ and got_["what"] == "call home", (said_, got_)
    assert [parse(x, monday_)["what"] for x in ("remind me tomorrow at 9 to buy the first book of the series", "remind me at 6 pm to ask about the end of the month sale", "remind me tomorrow to sell it at 2000 rupees")] == [
        "buy the first book of the series", "ask about the end of the month sale", "sell it at 2000 rupees"], "words of what is to be remembered stay"
    assert [parse(x, monday_)["op"] for x in ("remind me every 2nd day to water the plants", "remind me every 5th friday to pay")] == ["cant"] * 2, "no day of the month"
    for said_, then_, what_ in (("remind me to order cake for the party on new year's eve on 30 december at 5 pm", at(2026, 12, 30, 17), "order cake for the party on new year's eve"),
                                ("remind me to check the sale on new year next week", at(2027, 1, 4, 9), "check the sale on new year"), ("remind me on new year's eve at 12 to wish everyone", at(2027, 1, 1), "wish everyone"),
                                ("remind me on new year's eve at 12 noon to cook", at(2026, 12, 31, 12), "cook"), ("remind me on new year's eve at 12:30 pm to cook", at(2026, 12, 31, 12, 30), "cook")):
        got_ = parse(said_, monday_)
        assert (got_.get("at"), got_.get("what")) == (then_, what_), (said_, got_)
    for said_, then_ in (("add christmas party tomorrow at 7 pm to my calendar", at(2026, 12, 29, 19)), ("add a new year party on 31 december at 9 pm to my calendar", at(2026, 12, 31, 21)), ("add republic day rehearsal on friday at 8 am to my calendar", at(2027, 1, 1, 8)),
                         ("add new year party at 9 pm to my calendar", at(2026, 12, 28, 21)), ("add dinner on new year's eve at 8 pm to my calendar", at(2026, 12, 31, 20))):
        assert when(said_, monday_)[0] == then_, (said_, when(said_, monday_))
    for x, of, text in (("tell me when the download is done", {"of": "download", "is": True}, "when the download is done"), ("let me know when my battery is at 20 percent", {"of": "battery", "n": 20, "side": ""}, "when my battery is at 20 percent"),
                        ("remind me to unplug the charger when the laptop is fully charged", {"of": "full", "is": True}, "unplug the charger when the laptop is fully charged"), ("when the wifi is back, tell me", {"of": "internet", "is": True}, "when the wifi is back"),
                        ("remind me when my battery drops below 30%", {"of": "battery", "n": 30, "side": "below"}, "when my battery drops below 30%"), ("warn me if the charger gets unplugged", {"of": "mains", "is": False}, "when the charger gets unplugged"),
                        ("alert me when the battery is low", {"of": "battery", "n": 20, "side": "below"}, "when the battery is low"), ("tell me once the internet drops", {"of": "internet", "is": False}, "when the internet drops")):
        got = parse(x, now)
        assert got and (got["kind"], got["of"], got["what"]) == ("when", of, text) and condition(when_parts(text)[1]) == of, (x, got)
    up_, down_ = (toward(parse("remind me to unplug it when my battery is at 80%", now), n) for n in (50, 97))
    assert up_["what"] == "unplug it when my battery is up to 80 percent" and condition(when_parts(up_["what"])[1]) == up_["of"] == {"of": "battery", "n": 80, "side": "above"}, up_
    assert down_["of"]["side"] == "below" and condition(when_parts(down_["what"])[1]) == down_["of"] and toward(up_, 97) is up_ and toward(down_, None) is down_, down_
    assert condition("the laptop is charged to 80") == {"of": "battery", "n": 80, "side": ""} and (c_ := parse("tell me when it's 5 pm", now))["kind"] == "alarm" and c_["at"] == at(2026, 12, 23, 17), c_
    for x, what_ in (("remind me when I open Chrome to check mail", "check mail when I open Chrome"), ("remind me to check mail when I open Chrome", "check mail when I open Chrome"), ("when I open Chrome remind me to check mail", "check mail when I open Chrome"),
                     ("remind me when my battery gets to 80 percent to unplug it", "unplug it when my battery gets to 80 percent"), ("remind me when the download is done to open it", "open it when the download is done"), ("remind me to save it when I close Word", "save it when I close Word")):
        w_ = when_asked(x, apps=True)
        assert w_ and w_["what"] == what_ and condition(when_parts(w_["what"])[1]) == w_["of"] and w_["of"].get("name", "Chrome") in ("Chrome", "Word") and w_["of"].get("is", True) is ("close" not in x), (x, w_)
    for x in ("remind me to send the file when Ravi replies", "remind me to buy milk when I go out", "remind me to stretch when I finish this", "remind me when Asha calls to pay her"):
        assert "can't see when that happens" in (parse(x, now) or {}).get("why", ""), (x, parse(x, now))
    assert not any("can't see" in (parse(x, now) or {}).get("why", "") for x in ("remind me to ask Ravi when he is coming", "remind me to check when the exam is", "remind me to take my pills once a week", "remind me to call the bank", "remind me to check mail when Chrome opens", "remind me to pay when the shop opens at 5 pm"))
    assert [parse(x, now)["op"] for x in ("what time is my alarm", "what time is my next reminder", "what's my alarm set for", "what time does my timer end")] == ["list"] * 4
    assert when_asked("let me know when Chrome closes", apps=True)["of"] == {"of": "app", "is": False, "name": "Chrome"} and parse("let me know when Chrome closes") is None
    assert not any(parse(x, now) for x in ("tell me when the internet was invented", "tell me when my battery will be empty", "tell me when the shop opens", "let me know if you need anything", "when is the download done", "tell me when the next train is",
                                           "how do I know when my battery is full", "tell me if the wifi password is on the clipboard"))
    told_ = DB(Path(tempfile.mkdtemp(prefix="monday-when-")) / "w.db")
    w_ = add(told_, parse("remind me to unplug it when my battery is full", now), now)
    assert set_words(w_, now).startswith("I'll remind you to unplug it when your battery is full, once.") and happened_words(w_, "The battery is at 100%.") == "Reminder: unplug it. The battery is at 100%." and line(w_, now) == "“unplug it when your battery is full”"
    assert w_ in pending(told_, "reminder") and w_["id"] in [r["id"] for r in shown(told_, now)] and w_ not in due(told_, now + 86400) and "hasn't happened" in ring_words(w_, now + WHEN_S)
    assert answer(told_, parse("cancel the reminder to unplug it", now), now).startswith("Cancelled") and w_["id"] not in [r["id"] for r in pending(told_)]
    for x, said, want in (("this evening", at(2026, 12, 26, 18, 20), at(2026, 12, 26, 19, 30)), ("tonight", at(2026, 12, 26, 23, 30), at(2026, 12, 27)), ("this evening", at(2026, 12, 26, 21, 30), at(2026, 12, 26, 22)),
                          ("this evening", at(2026, 12, 26, 9), at(2026, 12, 26, 18)), ("tonight at 8", at(2026, 12, 26, 20, 30), None), ("this evening", at(2026, 12, 26, 23), None), ("this afternoon", at(2026, 12, 26, 18), None)):
        assert parse(f"remind me {x} to call mom", said).get("at") == want, (x, said, parse(f"remind me {x} to call mom", said))
    for x, want in (("open Spotify every weekday morning", ("09:00", [1, 2, 3, 4, 5])), ("check my mail every monday morning", ("09:00", [1])), ("every friday evening open Chrome", ("18:00", [5])), ("open Spotify every weekday evening at 7", ("19:00", [1, 2, 3, 4, 5]))):
        assert (later(x, now) or {}).get("every") and (later(x, now)["every"]["time"], later(x, now)["every"]["weekdays"]) == want, (x, later(x, now))
    assert parse("remind me every weekday evening at 7 to walk", now)["every"]["time"] == "19:00" and parse("remind me every weekday morning at 7 am to walk", now)["every"]["time"] == "07:00"
    from .db import DB  # commands that wait, ended by what they do (2026-12-28)
    import tempfile
    from pathlib import Path
    jobs = DB(Path(tempfile.mkdtemp(prefix="monday-jobs-")) / "t.db")
    ids = [add(jobs, later(x, now), now)["id"] for x in ("check my mail every morning at 9", "tell me the news every morning at 8", "tell me the news every evening at 6", "open Spotify every day at 9")]
    for x, want in (("stop checking my mail every morning", ids[0]), ("don't check my mail anymore", ids[0]), ("cancel the mail check", ids[0]), ("you don't have to check my mail every day anymore", ids[0]), ("cancel my 9 am mail", ids[0]),
                    ("cancel the morning news", ids[1]), ("no more news in the evening", ids[2]), ("cancel the news at 8", ids[1]), ("stop opening Spotify every morning", ids[3])):
        assert (ends(jobs, x) or {}).get("id") == want, (x, ends(jobs, x))
    for x in ("stop the news", "stop telling me the news", "don't open Spotify", "remove my mail", "don't tell me the news now", "stop", "stop it", "stop everything", "don't open Spotify links in Chrome", "cancel my order", "don't mail Asha", "stop the music", "cancel the meeting in the morning", "delete the mail from the bank", "check my mail", "don't"):
        assert ends(jobs, x) is None, (x, ends(jobs, x))
    for x, want in (("don't open Spotify tomorrow", ids[3]), ("cancel tomorrow's mail check", ids[0]), ("no news tomorrow morning", ids[1])):  # (that day only)
        assert (ends(jobs, x) or {}).get("id") == want and ends(jobs, x)["op"] == "skip" and ends(jobs, x)["day"] == "tomorrow", (x, ends(jobs, x))
    assert ends(jobs, "how much time is left") is None, "no timer runs: the chat's"
    add(jobs, parse("set a timer for 10 minutes", now), now)
    assert all((ends(jobs, x) or {}).get("left") for x in ("how much time is left?", "how much longer", "how many minutes are left", "how much time do I have left"))
    assert not any(ends(jobs, x) for x in ("how much time is left in the film", "how much is left", "how many minutes in a day")) and ends(jobs, "how much longer", busy=True) is None, "Monday at work: the work's"
    jobs.update("reminders", "id", pending(jobs, "timer")[0]["id"], cancelled_at=now)
    assert ends(jobs, "cancel the news", busy=True) is None and "id" not in ends(jobs, "cancel the news") and len(named(jobs, ends(jobs, "cancel the news"))) == 2
    assert answer(jobs, ends(jobs, "cancel the morning news"), now).startswith("Cancelled") and len(pending(jobs)) == 3 and parse("what have I scheduled")["op"] == parse("show my scheduled commands")["op"] == "list"
    assert answer(jobs, ends(jobs, "cancel all my scheduled commands"), now) and not pending(jobs)
    ids = [add(jobs, later(x, now), now)["id"] for x in ("every day at 8 tell me how much battery is left", "every day at 9 pm tell me what i downloaded today", "every morning at 7 tell me a joke", "every evening at 7 tell me what i did today", "every day at 10 tell me if my pc is charging", "every morning at 9 tell me the dollar rate")]
    for x, want in (("stop telling me the battery every day", ids[0]), ("cancel the battery at 8", ids[0]), ("don't tell me the battery anymore", ids[0]), ("stop telling me how much battery is left every day", ids[0]), ("stop telling me what I downloaded every day", ids[1]), ("no more jokes in the morning", ids[2]),
                    ("stop telling me what I did today every evening", ids[3]), ("stop telling me if my pc is charging every day", ids[4]), ("cancel the daily dollar rate", ids[5])):
        assert (ends(jobs, x) or {}).get("id") == want, (x, ends(jobs, x))
    for x in ("stop telling me how much it is", "why is my battery draining every day", "don't let my battery die today", "stop my pc from charging at night", "cancel my dollar order", "stop telling me what to do", "don't tell me what to do every day"):
        assert ends(jobs, x) is None, (x, ends(jobs, x))
    assert [parse(x, monday_)["op"] for x in ("cancel the reminder for new year", "cancel the alarm for new year's day", "cancel my reminder for christmas", "move my reminder for new year to 8 am")] == ["cancel"] * 3 + ["move"]
    assert parse("remind me to ask what we do on new year's eve tomorrow at 5 pm", monday_)["what"] == "ask what we do on new year's eve"
    assert [parse(f"remind me on new year's eve at {x} to call mom", at(2026, 12, 31, 20)).get("at") for x in ("6 pm", "midnight")] == [None, at(2027, 1, 1)], "said that evening: 6 pm has passed, midnight is to come"
    assert parse("remind me tonight at 1 am to sleep", at(2026, 12, 29, 0, 30))["at"] == at(2026, 12, 29, 1), "said after midnight: this night's"
    assert parse("remind me to buy a christmas cake tomorrow at 5 pm", monday_)["what"] == "buy a christmas cake" and parse("remind me next friday to water the plants", friday_)["at"] == at(2027, 1, 8, 9)
    assert [time_until(x, monday_) for x in ("new year's eve", "new years eve", "christmas", "new year's day", "valentine's day")] == ["Thursday, 31 December 2026: 3 days from now."] * 2 + [
        "Saturday, 25 December 2027: 362 days from now.", "Friday, 1 January 2027: 4 days from now.", "Sunday, 14 February 2027: 48 days from now."]
    assert zones_of("London") == zones_of("the UK") == ("Europe/London",) and zones_of("new  york") == ("America/New_York",) and zones_of("Narnia") == zones_of("the morning") == zones_of("") == ()
    assert all(zoneinfo.ZoneInfo(z) for zs in _PLACES for z in zs.split()), "every zone in the list is one"
    here_ = at_.astimezone()
    there_ = time_there("tokyo", zones_of("tokyo"), here_)
    assert there_.startswith("It's 06:30 in Tokyo") and "Wednesday" in time_there("london", zones_of("london"), here_) if here_.utcoffset() == timedelta(hours=5, minutes=30) else True, there_
    assert [_said_place(x) for x in ("uk", "the netherlands", "new york", "New York", "nyc")] == ["the UK", "the Netherlands", "New York", "New York", "NYC"]
    if here_.utcoffset() == timedelta(hours=5, minutes=30):  # (as this is read in India; the zones' own summer time in December)
        for said_, want_ in (("what's the time difference between Delhi and Sydney?", "Sydney is 5 h 30 min ahead of Delhi: "), ("time difference with London", "London is 5 h 30 min behind you: "), ("how many hours ahead is Tokyo", "Tokyo is 3 h 30 min ahead of you: "),
                             ("what time is it in London when it's 5 pm here", "When it's 17:00 here, it's 11:30 in London."), ("when it's 9 am in New York, what time is it here", "When it's 09:00 in New York, it's 19:30 here."),
                             ("what's 3 pm London time in India", "When it's 15:00 in London, it's 20:30 in India."), ("convert 3 pm EST to IST", "When it's 15:00 in EST, it's 01:30 the next day in IST."), ("what is 10 am PST in my time", "When it's 10:00 in PST, it's 23:30 here."),
                             ("if it's noon in Dubai what time is it in Paris", "When it's 12:00 in Dubai, it's 09:00 in Paris."), ("is it night in New York now", "It's "), ("what day is it in Auckland", "It's "), ("time difference between here and Dubai", "Dubai is 1 h 30 min behind you: ")):
            assert between(said_) and time_between(between(said_), here_).startswith(want_), (said_, between(said_), between(said_) and time_between(between(said_), here_))
        assert time_between(between("time difference between India and the US"), here_).count(" behind India") == 2
    assert not any(between(x) for x in ("what's the difference between tea and coffee", "how far is Sydney", "is it dark in the kitchen", "what is 3 in roman numerals", "convert 5 km to miles", "what's 10 am tomorrow", "is it late", "time difference between the two runs",
                                        "how far behind is the project", "convert 30 euros to rupees", "what's the time"))
    assert time_there("usa", zones_of("usa"), here_).count(" in ") == 2 and "New York" in time_there("usa", zones_of("usa"), here_)
    noon_ = datetime(2026, 12, 24, 14, 8).timestamp()
    for said_, at_, what_, every_ in (("remind me at 9 am to take my medicine every day", (2026, 12, 25, 9), "take my medicine", "Every day at 09:00"), ("remind me tomorrow to pay rent at 5 pm", (2026, 12, 25, 17), "pay rent", ""),
                                      ("remind me at 8 am to stand up on weekdays", (2026, 12, 25, 8), "stand up", "Weekdays at 08:00"), ("remind me every day to take my medicine at 8 pm", (2026, 12, 24, 20), "take my medicine", "Every day at 20:00"),
                                      ("remind me at 9 am to send the report every monday and thursday", (2026, 12, 28, 9), "send the report", "Mon, Thu at 09:00"), ("remind me at 9 am to pay rent on the 5th of every month", (2027, 1, 5, 9), "pay rent", "Every month on the 5th at 09:00"),
                                      ("remind me tomorrow to submit the form by 6 pm", (2026, 12, 25, 9), "submit the form by 6 pm", ""), ("remind me at 6 pm to watch the match at 7", (2026, 12, 24, 18), "watch the match at 7", ""),
                                      ("remind me in 10 minutes to join the call at 3 pm", (2026, 12, 24, 14, 18), "join the call at 3 pm", ""), ("remind me tonight to pack for tomorrow", (2026, 12, 24, 20), "pack for tomorrow", "")):
        d_ = parse(said_, noon_)
        assert (d_.get("at"), d_.get("what"), d_.get("every") and routines.schedule_words(d_["every"]) or "") == (datetime(*at_).timestamp(), what_, every_), (said_, d_)
    for said_ in ("remind me at 9 am to take my medicine and at 9 pm", "remind me in 10 minutes to check the oven and again in 20 minutes", "remind me on 5 january to pay rent every month", "remind me at 9 am to water the plants every other day",
                  "remind me in 10 minutes to stretch every day"):
        assert "set nothing" in (parse(said_, noon_) or {}).get("why", ""), (said_, parse(said_, noon_))
    for said_, at_, every_ in (("remind me on the 5th of every month to pay rent", (2027, 1, 5, 9), "Every month on the 5th at 09:00"), ("remind me on the 5th of each month to pay rent", (2027, 1, 5, 9), "Every month on the 5th at 09:00"),
                               ("remind me to pay EMI on 5th of every month at 9 am", (2027, 1, 5, 9), "Every month on the 5th at 09:00"), ("remind me to pay rent on the 1st of every month", (2027, 1, 1, 9), "Every month on the 1st at 09:00"),
                               ("remind me every month on the 28th at 8 pm to pay rent", (2026, 12, 28, 20), "Every month on the 28th at 20:00"), ("remind me on the last day of every month to send invoices", (2026, 12, 31, 9), "Every month on the last day at 09:00"),
                               ("remind me every year on 3 march to wish asha", (2027, 3, 3, 9), "Every year on 3 March at 09:00")):
        d_ = parse(said_, noon_)
        assert d_["op"] == "set" and d_["at"] == datetime(*at_).timestamp() and routines.schedule_words(d_["every"]) == every_ and d_["what"] in ("pay rent", "pay EMI", "send invoices", "wish asha"), (said_, d_)
    last_, at_ = {"type": "monthly", "time": "09:00", "day": 31}, datetime(2027, 1, 31, 9).timestamp()
    assert routines.next_occurrence(last_, at_) == datetime(2027, 2, 28, 9).timestamp() and routines.next_occurrence({**last_, "day": 3, "month": 3}, datetime(2027, 3, 3, 9).timestamp()) == datetime(2028, 3, 3, 9).timestamp()
    for said_, at_, what_ in (("remind me 10 minutes before 5 pm to leave", (2026, 12, 24, 16, 50), "leave"), ("remind me to renew 2 days before 15 january", (2027, 1, 13, 9), "renew"), ("alarm at 6:30 am", (2026, 12, 25, 6, 30), ""),
                              ("timer 10 minutes", (2026, 12, 24, 14, 18), ""), ("remind me to wake up at 6", (2026, 12, 25, 6), "wake up"), ("remind me to get up and stretch at 4", (2026, 12, 24, 16), "get up and stretch"), ("remind me at the end of the day to push my code", (2026, 12, 24, 18), "push my code"),
                              ("remind me this weekend to clean the car", (2026, 12, 26, 9), "clean the car"), ("remind me on the last day of the month to send invoices", (2026, 12, 31, 9), "send invoices"),
                              ("create a reminder called rent for 1 january at 9 am", (2027, 1, 1, 9), "rent"), ("add a reminder tomorrow 9 am dentist", (2026, 12, 25, 9), "dentist")):
        d_ = parse(said_, noon_) or {}
        assert (d_.get("at"), d_.get("what")) == (datetime(*at_).timestamp(), what_), (said_, d_)
    assert {k: v for k, v in parse("every new year remind me to back up my photos", noon_).items() if k != "said"} == {k: v for k, v in parse("remind me every new year to back up my photos", noon_).items() if k != "said"}
    assert "Tell me when" in parse("remind me later to call mom", noon_)["why"] and "already passed" in parse("remind me 2 hours before 3 pm to leave", noon_)["why"] and "no such date" in parse("remind me every year on 31 june to look", noon_)["why"]
    assert parse("remind me what we decided", noon_) is None and parse("my alarm clock is broken", noon_) is None
    for said_, at_ in (("remind me to renew my passport on 15 august 2028 at 10 am", (2028, 8, 15, 10)), ("remind me on 3 january 2027 at 9 am to pay rent", (2027, 1, 3, 9)), ("remind me to pay rent on 3 january 2027", (2027, 1, 3, 9)),
                       ("remind me on august 15, 2028 at 9 am to renew", (2028, 8, 15, 9)), ("set an alarm for 6 am on 3 march 2029", (2029, 3, 3, 6)), ("remind me on 15/8/2027 to renew", (2027, 8, 15, 9)),
                       ("remind me to renew on 2027-08-15", (2027, 8, 15, 9)), ("remind me on 5 january to pay rent", (2027, 1, 5, 9)), ("remind me on 5 january at 20:15 to pay rent", (2027, 1, 5, 20, 15))):
        assert (parse(said_, noon_) or {}).get("at") == datetime(*at_).timestamp(), (said_, parse(said_, noon_))
    assert parse("remind me to renew my passport on 15 august 2028 at 10 am", noon_)["what"] == "renew my passport"
    assert "already passed" in parse("remind me on 3 january 2026 at 9 am to pay rent", noon_)["why"] and "no such date" in parse("remind me on 31 june 2027 at 9 am to pay rent", noon_)["why"]
    assert say_time(datetime(2028, 8, 15, 10).timestamp(), noon_) == "on 15 August 2028 at 10:00" and say_time(datetime(2027, 1, 5, 9).timestamp(), noon_) == "on 5 January at 09:00"
    d29_ = datetime(2026, 12, 29, 15).timestamp()
    for a_, b_, wk_, want_ in (("christmas", None, False, "Friday, 25 December 2026: 4 days ago."), ("30 december", None, False, "Tuesday, 30 December 2025: 364 days ago."), ("29 december", None, False, "Tuesday, 29 December 2026: today."),
                               ("1 december", None, True, "Tuesday, 1 December 2026: 4 weeks ago."), ("15 august 2020", None, False, "Saturday, 15 August 2020: 2327 days ago."), ("1 march", "15 april", False, "45 days from 1 March to 15 April 2027."),
                               ("1 december", "15 january", False, "45 days from 1 December 2027 to 15 January 2028."), ("1 march 2027", "15 march 2027", True, "2 weeks from 1 March to 15 March 2027.")):
        _ny = datetime(2027, 1, 1, 12).timestamp()
    assert years_since("4 may 1999", True, _ny) == "Born on 4 May 1999, a Tuesday: 27 years old now, and 28 in 123 days.", years_since("4 may 1999", True, _ny)
    assert years_since("1 january 2000", True, _ny).endswith("27 years old today.") and years_since("29 february 2004", True, _ny).endswith("22 years old now, and 23 in 59 days.")
    assert years_since("4 may 1999", "days", _ny) == "Born on 4 May 1999, a Tuesday: 10,104 days old."
    assert years_since("4 may 1999", now=_ny) == "4 May 1999, a Tuesday, was 27 years and 7 months ago." and years_since("20 december 2026", now=_ny).endswith("was 12 days ago.") and years_since("4 may 2030", now=_ny).endswith("still to come.")
    assert days_between(a_, b_, wk_, d29_).replace(",", "") == want_.replace(",", ""), (a_, b_, days_between(a_, b_, wk_, d29_))
    assert time_until("1 march", datetime(2026, 12, 25, 12).timestamp(), weeks=True) == "Monday, 1 March 2027: 9 weeks and 3 days from now.", time_until("1 march", datetime(2026, 12, 25, 12).timestamp(), weeks=True)
    assert time_until("1 january", datetime(2026, 12, 25, 12).timestamp(), weeks=True) == "Friday, 1 January 2027: 1 week from now." and time_until("christmas", datetime(2026, 12, 24, 12).timestamp(), weeks=True) == "Friday, 25 December 2026: tomorrow."
    for said_, want_ in (("15 august 2027", "Sunday, 15 August 2027: 234 days from now."), ("christmas", "Friday, 25 December 2026: tomorrow."), ("15 august 1947", "Friday, 15 August 1947: 28,986 days ago."),
                         ("24 december", "Thursday, 24 December 2026: today."), ("new year's day", "Friday, 1 January 2027: 8 days from now.")):
        assert time_until(said_, noon_) == want_, (said_, time_until(said_, noon_))
    assert day_of("31 june 2027", noon_) is None and day_of("29 february", noon_) == datetime(2028, 2, 29)
    for said_ in ("remind me when I get home to call mom", "remind me to call mom when I get home", "remind me to buy milk when I leave the office"):
        assert "where you are" in (parse(said_, noon_) or {}).get("why", ""), (said_, parse(said_, noon_))
    assert parse("remind me to call mom at 6 pm when I get home", noon_) != None and "where you are" not in str(parse("remind me to reply when I get an email from Asha", noon_))
    assert time_until("new year", datetime(2026, 12, 31, 22, 58).timestamp()) == "Friday, 1 January 2027: tomorrow, in 1 hour 2 minutes.", time_until("new year", datetime(2026, 12, 31, 22, 58).timestamp())
    assert time_until("6 pm", noon_) == "3 hours 52 minutes until 18:00." and time_until("7 am", noon_) == "16 hours 52 minutes until tomorrow at 07:00."
    assert parse("what's my next reminder", noon_)["next"] and parse("when's my next alarm", noon_)["kind"] == "alarm" and "next" not in parse("show my reminders", noon_)
    import tempfile as _tf
    from pathlib import Path as _P
    from .db import DB as _DB
    with _tf.TemporaryDirectory() as _d:
        _nd = _DB(_P(_d) / "r.db")
        for _w, _h in (("later", 5), ("sooner", 1)):
            add(_nd, {"kind": "reminder", "what": _w, "at": noon_ + _h * 3600, "every": None}, noon_)
        till_ = {"type": "every", "seconds": 3600, "until": noon_ - 72000}
        add(_nd, {"kind": "reminder", "what": "stand up tall", "at": noon_ - 79200, "every": till_}, noon_ - 80000)
        rang_ = [[r["text"] for r in due(_nd, noon_ - t)].count("stand up tall") for t in (79200, 75600, 72000, 68400)]
        assert rang_ == [1, 1, 1, 0] and not any(r["text"] == "stand up tall" for r in pending(_nd)), ("a repeat until an hour ends there", rang_)
        assert answer(_nd, parse("what's my next reminder", noon_), noon_) == "“sooner” at 15:08.", answer(_nd, parse("what's my next reminder", noon_), noon_)
        _nd.c.close()
    _2pm = datetime(2027, 3, 3, 14, 0).timestamp()
    for _t, _h in (("don't disturb me until 5", 17), ("be quiet till five", 17), ("leave me alone until 5 pm", 17), ("be quiet until half past five", 17.5), ("don't disturb me for twenty five minutes", 14 + 25 / 60)):
        _q = parse(_t, _2pm)
        assert _q["op"] == "quiet" and abs(_q["until"] - _2pm - (_h - 14) * 3600) < 1, (_t, _q)
    for _t, _h in (("don't disturb me until 10 tonight", 22), ("don't disturb me until 7 tomorrow", 31), ("don't disturb me until five o'clock", 17), ("be quiet until 15 minutes from now", 14.25), ("be quiet until 15 minutes from", 14.25)):
        assert abs((parse(_t, _2pm).get("until") or 0) - _2pm - (_h - 14) * 3600) < 1, (_t, parse(_t, _2pm))
    for _t in ("set a timer for about 10 minutes", "set a timer for around 10 minutes", "remind me in about 10 minutes to call Raj"):
        assert round((parse(_t, _2pm)["at"] - _2pm) / 60) == 10, (_t, parse(_t, _2pm))
    for _t, _w, _h in (("play lofi at 6 pm", "play lofi", 18), ("open Chrome in 10 minutes", "open Chrome", 14 + 1 / 6), ("in half an hour close Chrome", "close Chrome", 14.5), ("pause the music after 5 mins", "pause the music", 14 + 1 / 12),
                       ("at 5 pm open Notepad", "open Notepad", 17), ("every day at 9 am open Chrome", "open Chrome", 33)):
        _d = later(_t, _2pm) or {}
        assert _d.get("what") == _w and abs(_d["at"] - _2pm - (_h - 14) * 3600) < 1 and bool(_d["every"]) == _t.startswith("every"), (_t, _d)
    for _t in ("play see you tomorrow", "play 3 am", "play lofi", "open the 5 pm meeting notes", "set volume to 5", "remind me at 5 pm to play lofi", "play 5 minutes of lofi", "set a timer for 10 minutes", "open the file i saved at 5 pm", "open the email from raj at 5 pm"):
        assert later(_t, _2pm) is None, (_t, later(_t, _2pm))
    assert later("set volume at 5", _2pm)["bare"] and not later("play lofi at 5 pm", _2pm)["bare"]
    for _t in ("don't disturb me until I finish 3 tasks", "be quiet until the meeting is over"):
        assert parse(_t, _2pm)["op"] == "cant", (_t, parse(_t, _2pm))
    for _t, _m in (("set a timer for twenty five minutes", 25), ("start a timer for thirty-five minutes", 35), ("set a timer for three quarters of an hour", 45), ("timer for pasta 10 minutes", 10), ("set a timer for forty five minutes", 45)):
        assert round((parse(_t, _2pm)["at"] - _2pm) / 60) == _m, (_t, parse(_t, _2pm))
    assert not (parse("set a timer for 10 to 15 minutes", _2pm) or {}).get("at"), parse("set a timer for 10 to 15 minutes", _2pm)
    print("reminders self-check: OK (times, repeats, what isn't ours, rung once, late ones said)")


if __name__ == "__main__":
    _selfcheck()
