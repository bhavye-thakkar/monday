"""A spoken call with one of the owner's bots, or with a room of them (2026-12-20, Phase 9; after OpenMausBot's CallView.tsx, GroupCallView.tsx
and lib/group-call.ts, MIT, THIRD_PARTY_NOTICES.md). This is the turn-taking alone, no window, microphone or voice in it: core/qtwindow.py's
CallWindow is its hands (`act`), so it can be checked with a made-up clock.

One side at a time: the microphone is open only while nobody in the call is speaking or working, so a bot's own voice never comes back as the
owner's words. The owner's sentence goes to Core like any other (Jev, the rules, approvals); what comes back is said in that bot's voice, long
work shows its step on the window and is never narrated (the owner's rule), and an agent's question is read out and answered by voice. An approval is never given by voice (AGENTS.md rule 3; the
plan's D3): the call says what waits for the owner's OK, and the answer is their click or keys.

    python -m core.call     self-check
"""
import re
import time

WAIT_S = 90.0       # nothing at all came back for this long: the microphone opens again
FAILS = 3           # sentences that ended within SHORT_S without a word, one after another: the microphone isn't working
SHORT_S = 1.0
HANG_UP = re.compile(r"(?:(?:ok|okay|alright)[, ]+)?(?:hang up|end (?:the |this )?call|good ?bye|bye(?:[, ]+bye)?)(?:[, ]+\w+)?[.! ]*", re.I)
ORDINALS = {"first": 0, "second": 1, "third": 2, "fourth": 3, "one": 0, "two": 1, "three": 2, "four": 3, "1": 0, "2": 1, "3": 2, "4": 3}


def spoken_to(text, members):
    """A sentence said in a room, as the room takes it: "Atlas, …" / "hey Atlas …" -> "@Atlas …", "everyone, …" -> "@everyone …"; one
    that names nobody as it came. -> (text, whether it names someone)."""
    t = " ".join(str(text or "").split())
    if any(re.search(rf"(?<![\w@])@{re.escape(n)}(?!\w)", t, re.I) for n in [*members, "everyone"]):
        return t, True
    for n, as_ in [("everyone", "everyone"), ("everybody", "everyone"), *((m, m) for m in sorted(members, key=len, reverse=True))]:
        m = re.match(rf"(?:hey\s+)?{re.escape(n)}(?!\w)[\s,:.!?-]*", t, re.I)
        if m:
            return f"@{as_} {t[m.end():]}".strip(), True
    return t, False


def picked(said, options):
    """What the owner said to a question: the option they named, or pointed at ("the second one"), else their own words."""
    t = re.sub(r"[^\w ]", " ", str(said or "").lower())
    words = t.split()
    named = [o for o in options if o and re.search(rf"(?<!\w){re.escape(re.sub(r'[^\w ]', ' ', o.lower()).strip())}(?!\w)", t)]
    if named:
        return max(named, key=len)
    rest = [w for w in words if w not in ("the", "option", "number", "one")] or words[-1:]
    i = ORDINALS.get(rest[0]) if len(rest) == 1 else None
    return options[i] if i is not None and i < len(options) else str(said or "").strip()


class Call:
    """The call. target: {"name", "bot": True} or {"name", "id", "members", "responder"} (a room). act: listen(), hush() (the microphone
    closes), say(text, bot), quiet() (the voice stops), send(text), stop(task ids), answer(ask id, {question: answer}), over(), drawn()."""

    def __init__(self, target, act, clock=time.monotonic, short=lambda t: t):
        self.target, self.act, self.clock, self.short = target, act, clock, short  # short: a reply as it is said (native.speakable)
        self.phase, self.heard, self.note, self.step = "listening", "", "", ""
        self.last = None
        self.queue, self.saying = [], None              # what is still to be said, and what is being said: (text, bot)
        self.mine, self.early, self.ended = set(), [], set()  # the owner's messages of this call; replies that came before their number did; rounds over
        self.tasks, self.due = set(), False             # its tasks still going; a reply (or a room's turn) still owed
        self.ask, self.answers, self.warned = None, {}, set()  # an agent's question and its answers so far; approvals already told
        self.opened = self.moved = clock()              # the microphone opened; something happened
        self.fails = 0

    @property
    def room(self):
        return None if self.target.get("bot") else self.target

    def who(self):
        """Whose turn it is in the call: the one speaking, else the bot itself ("" in a room: nobody alone)."""
        return (self.saying[1] if self.saying else "") or ("" if self.room else self.target["name"])

    def _to(self, phase):
        self.phase, self.moved = phase, self.clock()
        self.act.drawn()

    # -- the owner's turn ----------------------------------------------------------------------------------------------------------------
    def listen(self, note=""):
        self.heard, self.note, self.step, self.opened = "", note, "", self.clock()
        self._to("listening")
        self.act.listen()

    def words(self, text):
        """The sentence so far."""
        if self.phase == "listening":
            self.heard = text
            self.act.drawn()

    def said(self, text):
        """The sentence, whole."""
        text = " ".join(str(text or "").split())
        if self.phase != "listening" or not text:
            return
        self.heard, self.note, self.fails = text, "", 0
        if HANG_UP.fullmatch(text):
            return self.hang_up()
        from .router import route
        if any(route(text, [], name=n).get("rule") == "voice:again" for n in ("Monday", *(self.target.get("members") or [self.target["name"]]))):  # "(Scout,) what did you say?": the call's own
            return self._say(*(self.last or ("I haven't said anything in this call yet.", "")))                                             # last words, asked of nobody (2026-12-25)
        if self.ask:
            return self._answered(text)
        if self.room:
            text, named = spoken_to(text, self.target["members"])
            if not named and self.target.get("responder") == "mentions":
                return self.listen(f"Say who it is for: {', '.join(self.target['members'])}, or everyone.")
        elif not re.match(rf"@?{re.escape(self.target['name'])}\s*[,:]", text, re.I):
            text = f"{self.target['name']}, {text}"
        self.due = True
        self._to("sending")
        self.act.send(text)

    def sent(self, mid, err=None):
        """Core took the sentence (its message's number), or why not."""
        if self.phase == "over":
            return
        if err or mid is None:
            self.due = False
            return self.listen(err or "That wasn't taken. Say it again?")
        self.mine.add(mid)
        early, self.early = self.early, []
        for m in early:
            self.message(m)
        if self.phase == "sending":
            self._to("working")
        if mid in self.ended:
            self.room_done(mid)

    def turn_over(self):
        """The microphone's sentence ended. Nothing said: it opens again, unless it keeps ending at once (it isn't working then)."""
        if self.phase != "listening":
            return
        self.fails = self.fails + 1 if self.clock() - self.opened < SHORT_S else 0
        if self.fails < FAILS:
            return self.listen(self.note)
        self.fails, self.note = 0, "The microphone doesn't open. Check it in Settings, then press Talk."
        self._to("stuck")

    # -- the bots' turn ------------------------------------------------------------------------------------------------------------------
    def message(self, m):
        """A message from Core (MESSAGE_CREATED)."""
        meta, kind = m.get("meta") or {}, m.get("kind")
        if self.phase == "over" or m.get("role") != "monday":
            return
        if self.room and meta.get("chatroom") != self.target["id"]:
            return
        if meta.get("reply_to") not in self.mine:  # (another request's, or one the owner interrupted)
            if self.phase == "sending":
                self.early.append(m)  # (the stream can be quicker than the answer to the POST)
            return
        self.moved = self.clock()
        if kind == "task":
            if m.get("task_id"):
                self.tasks.add(m["task_id"])
                if self.phase == "listening" and not self.heard:  # (Monday tries again by itself after a failure)
                    self.act.hush()
                if self.phase != "speaking":
                    self._to("working")
            return
        if kind not in ("text", "error", "completion", "options") or (meta.get("quiet") and kind == "system"):
            return
        if not self.room:
            self.due = False
        more = f" The options are {', '.join(str(o) for o in meta['options'])}." if kind == "options" and meta.get("options") else ""
        self._say(self.short(m.get("text") or "") + more, meta.get("bot") or self.who())

    def task(self, typ, tid, step=""):
        """A task's event: TASK_STEP / TASK_PROGRESS with what it does now, or its end."""
        if tid not in self.tasks:
            return
        self.moved = self.clock()
        if typ in ("TASK_COMPLETED", "TASK_FAILED", "TASK_CANCELLED", "TASK_INTERRUPTED"):
            self.tasks.discard(tid)
            return self._next() if not self.saying else None
        step = " ".join(str(step or "").split())[:120]
        if not step:
            return
        self.step = step  # (shown, never said: the owner's rule is no narration; until 2026-12-20 17:20 a step was read out every 7 s)
        self.act.drawn()

    def room_done(self, mid):
        """Every member this sentence was for has had its turn (Core's ROOM_TURNS_DONE)."""
        self.ended.add(mid)
        if self.room and mid in self.mine:
            self.due = False
            if not self.saying and self.phase != "listening":
                self._next()

    def permission(self, pid, tid, title, bot=""):
        """Something waits for the owner's OK: told once; the answer is their click or keys, never a word in the call."""
        if tid in self.tasks and pid not in self.warned:
            self.warned.add(pid)
            self._say(f"{bot or self.who() or 'A bot'} needs your OK: {title}. Please approve or deny it on the screen.", bot)

    def question(self, ask):
        """An agent of this call asks the owner something (AGENT_ASK with its task)."""
        if ask.get("task") in self.tasks and ask.get("questions"):
            self.ask, self.answers = ask, {}
            self._read_out()

    def question_gone(self, aid):
        """Answered on the notch, or given up."""
        if self.ask and self.ask["id"] == aid:
            self.ask = None
            if self.phase == "listening":
                self.act.hush()
                self._to("working")

    def _open_question(self):
        return next(q for q in self.ask["questions"] if q["question"] not in self.answers)

    def _read_out(self):
        q = self._open_question()
        names = [o.get("label") for o in q.get("options") or [] if o.get("label")]
        self._say(q["question"] + (f" The options are {', '.join(names)}." if names else ""), self.who())

    def _answered(self, text):
        q = self._open_question()
        self._to("working")
        self.answers[q["question"]] = picked(text, [o.get("label") or "" for o in q.get("options") or []])
        if len(self.answers) < len(self.ask["questions"]):
            return self._read_out()
        aid, self.ask = self.ask["id"], None
        self.act.answer(aid, self.answers)

    # -- the voice -----------------------------------------------------------------------------------------------------------------------
    def _say(self, text, bot=""):
        text = " ".join(str(text or "").split())
        if text:
            self.queue.append((text, bot))
        if not self.saying:
            self._next()

    def spoken(self):
        """The voice finished what it was saying."""
        if self.saying:
            self.saying = None
            self._next()

    def _next(self):
        if self.phase == "over":
            return
        if self.queue:
            if self.phase == "listening":
                self.act.hush()
            self.saying = self.last = self.queue.pop(0)
            self._to("speaking")
            self.act.say(*self.saying)
        elif self.ask or not (self.tasks or self.due):
            if self.phase != "listening":
                self.listen(self.note)
        else:
            self._to("working")

    # -- the owner's buttons, and the clock ------------------------------------------------------------------------------------------------
    def interrupt(self):
        """Interrupt (Space): the voice stops, the work this call started stops too, and the microphone opens. While it listens: nothing."""
        if self.phase in ("listening", "over"):
            return
        tasks, work = sorted(self.tasks), bool(self.tasks or self.room and self.due)  # (a room's round still going is work too)
        self.queue, self.saying, self.early, self.due = [], None, [], False
        self.mine.clear(), self.tasks.clear()
        self.act.quiet()
        if work:
            self.act.stop(tasks)
        self.ask = None
        self.listen("Stopped." if work else "")

    def hang_up(self):
        if self.phase == "over":
            return
        self.queue, self.saying = [], None
        self.act.quiet()
        self.act.hush()
        self._to("over")  # (its tasks go on: hanging up on someone doesn't stop their work)
        self.act.over()

    def tick(self):
        """Now and then: a reply that never came doesn't leave the owner waiting for ever."""
        if self.phase in ("sending", "working") and not self.tasks and self.clock() - self.moved >= WAIT_S:
            self.due = False
            self.listen("Nothing came back. Say it again?")


def _check():
    class Act:
        def __init__(self):
            self.did = []

        def __getattr__(self, name):
            return lambda *a: self.did.append((name, *a)) if name != "drawn" else None

        def take(self):
            got, self.did = self.did, []
            return got
    now = [100.0]
    act = Act()
    c = Call({"name": "Scout", "bot": True}, act, clock=lambda: now[0])
    say = lambda n, text, kind="text", to=7, **k: c.message({"id": n, "role": "monday", "kind": kind, "text": text, "meta": {"bot": "Scout", "reply_to": to}, **k})  # noqa: E731
    c.listen()
    c.words("what is")
    c.said("what is six times seven")
    assert act.take() == [("listen",), ("send", "Scout, what is six times seven")] and c.phase == "sending"
    say(8, "42.")  # (quicker than the POST's own answer)
    assert act.take() == [] and c.phase == "sending", "not known yet as this call's"
    c.sent(7)
    assert act.take() == [("say", "42.", "Scout")] and c.phase == "speaking" and c.who() == "Scout", "the microphone stays shut while it speaks"
    c.turn_over()
    c.words("forty two")
    c.said("forty two")
    assert act.take() == [] and c.heard != "forty two", "its own voice is never taken as the owner's"
    c.spoken()
    assert act.take() == [("listen",)] and c.phase == "listening"
    for said in ("what did you say?", "Scout, say that again"):
        c.said(said)
        assert act.take()[-1] == ("say", "42.", "Scout") and c.phase == "speaking", "its own last words, sent to nobody"
        c.spoken()
    assert act.take() == [("listen",)] and c.phase == "listening"
    say(9, "The morning brief.", to=1)
    assert act.take() == [], "another request's reply isn't this call's"
    # nothing said: it opens again; ending at once, again and again: said, and not tried for ever
    now[0] += 8
    c.turn_over()
    assert act.take() == [("listen",)]
    for _ in range(FAILS):
        c.turn_over()
    assert c.phase == "stuck" and "microphone" in c.note and act.take() == [("listen",)] * (FAILS - 1), act.did
    c.interrupt()
    assert act.take() == [("quiet",), ("listen",)], "Talk: tried again"
    # work: its steps shown and never said, an approval told once and never answered by voice, a retry followed, then the answer
    c.said("Scout, find a laptop")
    c.sent(7)
    say(10, "On it", kind="task", task_id="T1")
    c.task("TASK_STEP", "T1", "Open the shop")
    assert act.take() == [("send", "Scout, find a laptop")] and c.step == "Open the shop", "its name isn't said twice"
    for step in ("Read the prices", "Compare them"):
        now[0] += 60
        c.task("TASK_STEP", "T1", step)
        assert act.take() == [] and c.step == step and c.phase == "working", "however long it works, a step is shown and never said (the owner's rule: no narration)"
    c.permission(3, "T1", "Run a command")
    c.permission(3, "T1", "Run a command")
    c.permission(4, "T-other", "Delete it")
    (_s, words, _b), = act.take()
    assert "needs your OK: Run a command" in words and "on the screen" in words and c.phase == "speaking"
    c.said("yes")
    assert act.take() == [], "a yes by voice is no approval"
    c.spoken()
    assert c.phase == "working" and act.take() == [], "still at work: the microphone stays shut"
    say(11, "The page didn't open.", kind="error", task_id="T1")
    c.task("TASK_FAILED", "T1")
    c.spoken()
    assert act.take() == [("say", "The page didn't open.", "Scout"), ("listen",)]
    say(12, "Trying again", kind="task", task_id="T2")
    assert act.take() == [("hush",)] and c.phase == "working", "Monday tries again by itself: back to waiting"
    # its agent asks: read out, answered by voice, each question in turn
    ask = {"id": "Q", "task": "T2", "questions": [{"question": "Which size?", "options": [{"label": "13 inch"}, {"label": "15 inch"}]}, {"question": "Any colour?", "options": []}]}
    c.question({**ask, "task": "T9"})
    assert act.take() == [], "another task's question is the notch's"
    c.question(ask)
    c.spoken()
    c.said("the second one")
    c.spoken()
    c.said("something dark")
    assert act.take() == [("say", "Which size? The options are 13 inch, 15 inch.", "Scout"), ("listen",), ("say", "Any colour?", "Scout"), ("listen",),
                          ("answer", "Q", {"Which size?": "15 inch", "Any colour?": "something dark"})] and c.phase == "working"
    c.question({**ask, "id": "Q2"})
    c.spoken()
    c.question_gone("Q2")
    assert act.take()[-1] == ("hush",) and c.phase == "working", "answered on the notch meanwhile"
    c.interrupt()
    assert act.take() == [("quiet",), ("stop", ["T2"]), ("listen",)] and c.note == "Stopped."
    say(13, "Too late")
    assert act.take() == [], "what was interrupted is over"
    c.said("are you there")
    c.sent(None, "Not for me")
    assert c.phase == "listening" and c.note == "Not for me" and act.take() == [("send", "Scout, are you there"), ("listen",)]
    c.said("hello")
    c.sent(20)
    now[0] += WAIT_S
    c.tick()
    assert c.phase == "listening" and "Nothing came back" in c.note
    act.take()
    c.said("Okay, hang up.")
    assert act.take() == [("quiet",), ("hush",), ("over",)] and c.phase == "over"
    c.turn_over(), c.spoken(), c.tick(), c.sent(21)
    assert act.take() == [], "over is over"
    assert not HANG_UP.fullmatch("say goodbye to the old website") and HANG_UP.fullmatch("bye bye Scout")
    # a room: who a sentence is for, each member in its own voice, one after another, the microphone after the last
    room = {"name": "Launch", "id": "r1", "members": ["Atlas", "Atlas 2", "Nova"], "responder": "mentions"}
    assert spoken_to("hey Atlas 2, go on", room["members"]) == ("@Atlas 2 go on", True) and spoken_to("Everybody: hello", room["members"]) == ("@everyone hello", True)
    assert spoken_to("ask @Nova about it", room["members"])[1] and spoken_to("Atlassian is down", room["members"]) == ("Atlassian is down", False)
    g = Call(room, act, clock=lambda: now[0])
    g.listen()
    g.said("what first")
    assert "Atlas, Atlas 2, Nova, or everyone" in g.note and act.take() == [("listen",), ("listen",)], "nobody named, in a room that waits for a name"
    g.said("everyone, what first?")
    g.sent(30)
    for n, (b, t) in enumerate((("Atlas", "Ship it."), ("Nova", "Test it first."))):
        g.message({"id": 31 + n, "role": "monday", "kind": "text", "text": t, "meta": {"chatroom": "r1", "bot": b, "reply_to": 30}})
    g.message({"id": 40, "role": "monday", "kind": "text", "text": "Elsewhere", "meta": {"chatroom": "r2", "bot": "Nova", "reply_to": 30}})
    assert act.take() == [("send", "@everyone what first?"), ("say", "Ship it.", "Atlas")] and g.who() == "Atlas"
    g.spoken()
    assert act.take() == [("say", "Test it first.", "Nova")] and g.who() == "Nova"
    g.spoken()
    assert g.phase == "working" and act.take() == [], "another may still answer"
    g.room_done(30)
    assert g.phase == "listening" and act.take() == [("listen",)]
    g.said("Atlas, and then?")
    g.sent(50)
    act.take()
    g.interrupt()
    assert act.take() == [("quiet",), ("stop", []), ("listen",)], "a room's round is stopped, though nobody in it started a task"
    g.said("Nova, you say")
    g.sent(51)
    act.take()
    g.message({"id": 52, "role": "monday", "kind": "text", "text": "Then rest.", "meta": {"chatroom": "r1", "bot": "Atlas", "reply_to": 50}})
    g.room_done(50)
    assert g.phase == "working" and act.take() == [], "what was interrupted neither speaks nor ends the new round"
    g.message({"id": 53, "role": "monday", "kind": "text", "text": "Me first.", "meta": {"chatroom": "r1", "bot": "Nova", "reply_to": 51}})
    g.room_done(51)
    g.spoken()
    assert act.take() == [("say", "Me first.", "Nova"), ("listen",)]
    g.said("everyone: bye for now then")
    g.room_done(60)
    g.sent(60)
    assert g.phase == "listening", "a round over before its number was known"
    act.take()
    assert picked("13 inch please", ["13 inch", "15 inch"]) == "13 inch" and picked("number two", ["a x", "b y"]) == "b y" and picked("neither", ["a x"]) == "neither"
    assert picked("yes", ["Yes", "No"]) == "Yes" and picked("I know", ["Yes", "No"]) == "I know"
    print("call self-check: OK (one side at a time; replies by their request, early ones too; steps shown and never said, retries, questions by voice, approvals never; "
          "interrupt, a dead microphone, no answer, hang up; a room's names, voices and turns)")


if __name__ == "__main__":
    _check()
