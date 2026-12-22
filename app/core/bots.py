"""Bots with roles (2026-10-13, after the owner's MausBot reference: "Scout" researches, "Pixel" designs, "Forge" builds). A bot is a name,
a role, standing instructions and the agent that does its work; it is Monday underneath, with the same router, permissions and receipts:
- "Scout, find …" / "ask Scout to …" / "… with Scout" addresses it (address()); the workspace's composer can be pointed at it too;
- its agent is "auto" (Monday decides, as for any request) or a fixed one (Claude Code, Codex, Gemini CLI, Grok Build, Hermes, Monday's own
  computer loop, a custom ACP engine): a fixed agent gets every request as a task, its instructions first (persona());
- its tasks land in its own sidebar group (core/side.py), and its replies carry its name (meta.bot), so each bot's work reads apart;
- nothing a bot asks for skips Monday's rules: the permission engine, approvals and "payments wait for the owner" apply unchanged.
- after OpenMausBot's bot profiles (2026-10-17, its source): a bot may have its own chat model (`model`, an id from Monday's own registry,
  checked when saved; its chat turns use it, the rest falls back as usual) and its computer access (`computer`, on unless turned off: a bot
  without it never gets Hermes or Monday's own hands, refused in Monday._dispatch); `status` says what each is doing now, from its tasks.
Stored in settings.bots (SQLite). Self-check: python -m core.bots
"""
import re
import unicodedata

from . import router, side
from .db import ACTIVE

KEY = "bots"
NAME_MAX, ROLE_MAX, TEXT_MAX = 24, 40, 600
# OpenMausBot's roster (2026-10-17, the owner: all of it, with its UI): each bot has a face, one of the notch's pets in its own colours
# (core/notch.py PETS: its check keeps the two lists equal), pinned to the top or hidden from the roster, and an unread count.
PET_KINDS = ("witch", "blob", "bot", "cat", "fox", "gem", "maus", "blu", "hop", "sunny", "lovi", "muse", "grok", "nova", "byte", "webby")  # + Dotpals' nine; the witch is the notch's reference mascot (2026-10-17)
# a new bot is a Maus in OpenMausBot's ten colours, in turn by its name (its src/lib/mascot.ts MAUS_COLORS); the owner can pick another face
LOOKS = tuple(("maus", c, "#FFFFFF") for c in ("#009957", "#377FE6", "#D94B52", "#E78531", "#8057C8", "#0EA5C6", "#D84F8B", "#D8A729",
                                               "#01A492", "#E5634E"))
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
# The reference's three, as starting points the owner adds with one click (their wording, Monday's rules)
TEMPLATES = {
    "scout": {"name": "Scout", "role": "Researcher", "agent": "auto",
              "instructions": "Find things out: search the web and read pages, compare sources, and answer with what you found and where each fact "
                              "came from. Say plainly when something couldn't be confirmed."},
    "pixel": {"name": "Pixel", "role": "Designer", "agent": "auto",
              "instructions": "Work on how things look and read: layouts, copy, colours and screens. Show the change and say what it improves."},
    "forge": {"name": "Forge", "role": "Engineer", "agent": "auto",
              "instructions": "Build and fix code in the owner's projects: make the change, run the project's checks, and report what changed and "
                              "how it was verified."},
}


def all_(db):
    return [b for b in (db.setting(KEY) or []) if isinstance(b, dict) and b.get("name")]


def find(db, name):
    n = (name or "").strip().lower()
    return next((b for b in all_(db) if b["name"].lower() == n), None)


# OpenMausBot's names for a new bot (its server/names.ts: short, friendly, a little pet-like) and its first card (store.ts onboardingCard)
NAMES = ("Scout", "Pixel", "Atlas", "Nova", "Juno", "Koda", "Miso", "Mochi", "Biscuit", "Pepper", "Clover", "Ember", "Willow", "Comet",
         "Orbit", "Echo", "Indigo", "Sage", "Zephyr", "Poppy", "Maple", "Cosmo", "Luna", "Otto", "Ivy", "Finch", "Wren", "Basil", "Hazel",
         "Nimbus", "Onyx", "Pearl", "Quill", "Rocket", "Sunny", "Tango", "Vega", "Waffle", "Ziggy", "Noodle", "Pickle", "Churro", "Panko",
         "Dumpling", "Pesto", "Olive", "Cocoa", "Taffy", "Bramble", "Fig", "Juniper", "Moss", "Pebble", "Rio", "Skye", "Tuli", "Ursa", "Yuki",
         "Zuko", "Momo", "Kiwi", "Plum", "Sprout", "Turnip")
WELCOME_CARD = {"title": "What do you mostly want help with?", "note": "Pick whatever's closest; we can always expand from there.",
                "options": ["Work & projects", "Writing & research", "Life admin", "A bit of everything"]}


def pick_name(taken, rng=None):
    """A friendly name no bot has yet; when all are taken, one numbered ("Scout 2")."""
    import random
    rng = rng or random
    used = {str(n).strip().lower() for n in taken}
    free = [n for n in NAMES if n.lower() not in used]
    if free:
        return rng.choice(free)
    base = rng.choice(NAMES)
    return next(f"{base} {i}" for i in range(2, 10000) if f"{base} {i}".lower() not in used)


# The face a bot rests with (2026-12-19, Phase 7; OpenMausBot's expression picker): name -> (its words, the face qtkit.PetArt draws). Only
# at rest: working, waiting and a failed last task keep their own faces, so a chosen one never says a state the bot isn't in (no worried
# face here: that is a failed task's)
EXPRESSIONS = {"cheerful": ("Cheerful", None), "calm": ("Calm", "calm"), "dozing": ("Dozing", "sleepy"), "deadpan": ("Deadpan", "flat"),
               "delighted": ("Delighted", "happy"), "curious": ("Curious", "hearing"), "wide-eyed": ("Wide-eyed", "listening"),
               "dazed": ("Dazed", "dizzy"), "shy": ("Shy", "shy"), "thoughtful": ("Thoughtful", "thinking")}
SPEAKS = {"": "As Monday does", "always": "Always, typed questions too", "never": "Never"}  # whether a bot's replies are read aloud (native.to_say)
_VOICE = re.compile(r"^[a-z][a-z_]{1,19}:\S.{0,199}$")  # a bot's own voice: "<provider>:<voice id>"


def look(name, d=None):
    """A bot's face: {"kind", "body", "accent"}, each part checked; what isn't given comes from its name (the same name, the same face).
    "expression" (EXPRESSIONS) only when one was chosen."""
    k = LOOKS[sum(ord(c) for c in (name or "").lower()) % len(LOOKS)]
    d = d if isinstance(d, dict) else {}
    return {"kind": d["kind"] if d.get("kind") in PET_KINDS else k[0],
            **{part: d[part].upper() if isinstance(d.get(part), str) and _HEX.match(d[part]) else dflt
               for part, dflt in (("body", k[1]), ("accent", k[2]))},
            **({"expression": d["expression"]} if d.get("expression") in EXPRESSIONS and d["expression"] != "cheerful" else {})}


def roster(bots):
    """The roster's order: pinned first, then as they were made; hidden ones last (the window folds them away)."""
    return sorted(bots, key=lambda b: (bool(b.get("hidden")), not b.get("pinned")))


def save(db, name, role="", instructions="", agent="auto", project=None, assistant="Monday", model=None, computer=None,
         face=None, pinned=None, hidden=None, voice=None, speak=None, notify=None, auto=None):
    """Add or update a bot; its sidebar group is made (or reused) under its name. -> the bot. model / computer / face / pinned / hidden /
    voice / speak / notify / auto None keep what the bot has (a window that doesn't send them changes neither); model "" is Monday's own
    choice again, voice "" Monday's own voice. auto: its requests that a standing yes may cover go ahead without asking
    (Monday.request_permission); off until the owner turns it on."""
    name = re.sub(r"\s+", " ", (name or "").strip())[:NAME_MAX]
    if not re.fullmatch(r"[A-Za-z][\w' -]*", name or ""):
        raise ValueError("A bot needs a name that starts with a letter.")
    taken = {assistant.lower(), *(v.lower() for v in router.AGENT_NAMES.values()), *router.AGENT_NAMES}
    if name.lower() in taken:
        raise ValueError(f"{name} is already the name of {assistant} or an agent. Pick another.")
    if agent != "auto" and agent not in router.AGENT_NAMES or agent == "chat":
        raise ValueError(f"{agent} isn't an agent Monday has.")
    if voice and not _VOICE.match(voice):
        raise ValueError("A bot's voice is a voice's provider and id, or empty for Monday's own.")
    if speak and speak not in SPEAKS:
        raise ValueError(f"Reading a bot's replies aloud is one of: {', '.join(k or 'as Monday does' for k in SPEAKS)}.")
    g = db.one("SELECT id FROM groups WHERE lower(name)=lower(?)", name)
    gid = g["id"] if g else side.group_create(db, name)
    old = find(db, name) or {}
    bot = {"name": name, "role": (role or "").strip()[:ROLE_MAX], "instructions": (instructions or "").strip()[:TEXT_MAX],
           "agent": agent, "project": (project or None), "group_id": gid,
           "model": old.get("model") if model is None else (str(model).strip()[:200] or None),
           "computer": old.get("computer", True) if computer is None else bool(computer),
           "look": look(name, old.get("look") if face is None else face),
           "pinned": bool(old.get("pinned")) if pinned is None else bool(pinned),
           "hidden": bool(old.get("hidden")) if hidden is None else bool(hidden),
           "voice": old.get("voice") or "" if voice is None else voice, "speak": old.get("speak") or "" if speak is None else speak,
           "notify": bool(old.get("notify")) if notify is None else bool(notify),
           "auto": bool(old.get("auto")) if auto is None else bool(auto),
           "seen_at": old.get("seen_at"), "threads": old.get("threads") or [], "thread": old.get("thread") or ""}  # (its conversations stay)
    db.set_setting(KEY, [b for b in all_(db) if b["name"].lower() != name.lower()] + [bot])
    return bot


def duplicate(db, name, assistant="Monday"):
    """OpenMausBot's Duplicate: the same bot under the next free name ("Scout 2"), with a group of its own, not pinned. Its auto mode isn't
    copied: going ahead without asking is given to one bot at a time."""
    b = find(db, name)
    if not b:
        raise KeyError(f"No bot called {name}.")
    names = {x["name"].lower() for x in all_(db)}
    base = re.sub(r"\s+\d+$", "", b["name"])[:NAME_MAX - 3]
    new = next(f"{base} {n}" for n in range(2, 1000) if f"{base} {n}".lower() not in names)
    return save(db, new, b.get("role", ""), b.get("instructions", ""), b.get("agent", "auto"), b.get("project"), assistant,
                b.get("model") or "", b.get("computer", True), b.get("look"), False, False, b.get("voice") or "", b.get("speak") or "",
                bool(b.get("notify")), False)


# -- a bot's conversations (2026-12-20; after OpenMausBot's tasks inside a bot: server/store.ts TaskRecord, TaskPicker.tsx, MIT) --------------
# One endless conversation let every job leak into the next. Each is a context of its own: what the bot reads, what a follow-up may mean, and
# the agent session that goes on. A bot starts with one, whose id is "" (so everything said before 2026-12-20 is in it).
THREADS_MAX, NEW_THREAD = 60, "New conversation"
RUNS = "runs"  # the conversation a bot's routine and webhook runs go to
# The conversation a message belongs to, in SQL over its meta: "" the main chat's, "Scout" a bot's first, "Scout/1f2e" another of its, "room:<id>" a room's
CONV_SQL = ("COALESCE('room:' || json_extract(meta, '$.chatroom'), COALESCE(json_extract(meta, '$.to_bot'), json_extract(meta, '$.bot'), '') || "
            "COALESCE('/' || NULLIF(json_extract(meta, '$.thread'), ''), ''))")


def conv(name, thread=""):
    """A bot's conversation as CONV_SQL names it."""
    return f"{name}/{thread}" if thread else name or ""


def _kept(b):
    return b.get("threads") or [{"id": "", "title": "", "at": 0}]


def _put(db, name, **to):
    db.set_setting(KEY, [{**b, **to} if b["name"].lower() == name.lower() else b for b in all_(db)])
    return find(db, name)


def threads(db, b):
    """A bot's conversations, the latest used first: [{"id", "title", "at", "last_at", "messages", "open"}]. One without a name of its own is
    called by the first thing the owner said in it."""
    rows = {r["c"]: r for r in db.all(f"SELECT {CONV_SQL} AS c, MAX(created_at) AS last_at, COUNT(*) AS n, MIN(CASE WHEN role='user' THEN id END) AS first "
                                      "FROM messages WHERE COALESCE(json_extract(meta, '$.to_bot'), json_extract(meta, '$.bot')) = ? GROUP BY c", b["name"])}
    out = []
    for t in _kept(b):
        r = rows.get(conv(b["name"], t["id"])) or {}
        title = t.get("title")
        if not title and r.get("first"):
            said = " ".join(((db.one("SELECT text FROM messages WHERE id=?", r["first"]) or {}).get("text") or "").split())
            said = (address(said, [b]) or (b, said))[1]
            title = said[:47] + "…" if len(said) > 48 else said
        out.append({**t, "title": title or NEW_THREAD, "last_at": r.get("last_at"), "messages": r.get("n") or 0, "open": t["id"] == (b.get("thread") or "")})
    return sorted(out, key=lambda t: -(t["last_at"] or t["at"] or 0))


def thread_new(db, name, title="", tid=None, to_open=True):
    """A conversation of its own for this bot, opened (the one open now when nothing was said in it yet: empty ones don't pile up) -> its id."""
    import time
    import uuid
    b = find(db, name)
    if not b:
        raise KeyError(f"No bot called {name}.")
    here = next((t for t in threads(db, b) if t["open"]), None)
    if tid is None and here and not here["messages"] and not title:
        return here["id"]
    kept = _kept(b)
    if len(kept) >= THREADS_MAX:
        raise ValueError(f"{b['name']} keeps at most {THREADS_MAX} conversations. Remove one first.")
    t = {"id": tid or uuid.uuid4().hex[:8], "title": " ".join(str(title or "").split())[:80], "at": time.time()}
    _put(db, name, threads=[*kept, t], **({"thread": t["id"]} if to_open else {}))
    return t["id"]


def _thread(db, name, tid):
    b = find(db, name)
    if not b or all(t["id"] != tid for t in _kept(b)):
        raise KeyError("No such conversation.")
    return b


def thread_open(db, name, tid):
    _thread(db, name, tid)
    return _put(db, name, thread=tid)


def thread_rename(db, name, tid, title):
    b = _thread(db, name, tid)
    return _put(db, name, threads=[{**t, "title": " ".join(str(title or "").split())[:80]} if t["id"] == tid else t for t in _kept(b)])


def thread_remove(db, name, tid):
    """Taken from the bot: it reads it no more. What was said stays in the owner's chat history. A bot keeps at least one."""
    b = _thread(db, name, tid)
    left = [t for t in _kept(b) if t["id"] != tid]
    if not left:
        raise ValueError(f"{b['name']} keeps at least one conversation.")
    b = _put(db, name, threads=left)
    if (b.get("thread") or "") == tid:
        b = _put(db, name, thread=min(threads(db, b), key=lambda t: t["id"].startswith("with-") or t["id"] == RUNS)["id"])  # (the latest of the owner's own; another
    return b                                                                                                # bot's only when nothing else is left)


def thread_for(db, b, source=""):
    """Where a request to this bot goes: another bot's (source "bot:Scout") into a conversation of theirs, so its work never mixes with the
    owner's; anything else into the one open now."""
    source = str(source or "")
    if source in ("routine", "webhook"):  # (its runs: each reads only itself, and the owner's conversation isn't filled with them)
        tid, title = RUNS, "Routines and webhooks"
    elif source.startswith("bot:"):
        tid, title = "with-" + re.sub(r"[^a-z0-9]+", "-", source[4:].lower()).strip("-"), f"With {source[4:]}"
    else:
        return b.get("thread") or ""
    if all(t["id"] != tid for t in _kept(b)):
        try:
            thread_new(db, b["name"], title, tid, to_open=False)
        except ValueError:  # (as many as it keeps: the open one, then)
            return b.get("thread") or ""
    return tid


def seen(db, name, now):
    """The owner opened this bot's conversation: its replies up to now are read."""
    db.set_setting(KEY, [{**b, "seen_at": now} if b["name"].lower() == (name or "").strip().lower() else b for b in all_(db)])


def unread(db, b):
    """The bot's replies since the owner last looked (OpenMausBot's unread badge): Monday's messages that carry its name."""
    r = db.one("SELECT count(*) AS n FROM messages WHERE role='monday' AND json_extract(meta, '$.bot')=? AND created_at>?",
               b["name"], b.get("seen_at") or 0)
    return r["n"] if r else 0


def unseen(db, name):
    """OpenMausBot's Mark as unread: the bot's newest reply counts as unread again."""
    b = find(db, name)
    r = db.one("SELECT max(created_at) AS t FROM messages WHERE role='monday' AND json_extract(meta, '$.bot')=?", b["name"]) if b else None
    if r and r["t"]:
        seen(db, b["name"], r["t"] - 0.001)
        return True
    return False


# -- OpenMausBot's team files (`openmaus.team` v1, from its server/team-manifest.ts, MIT: THIRD_PARTY_NOTICES.md) ----------------------
TEAM_FORMAT, TEAM_VERSION, TEAM_MAX, TEAM_BYTES = "openmaus.team", 1, 50, 1 << 20
MAUS_COLOURS = {"green": "#009957", "blue": "#377FE6", "red": "#D94B52", "orange": "#E78531", "purple": "#8057C8", "cyan": "#0EA5C6",
                "pink": "#D84F8B", "yellow": "#D8A729", "teal": "#01A492", "coral": "#E5634E"}
_TEAM_KEY = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def _colour_name(hexs):
    """The nearest of OpenMausBot's ten colours to a face's colour (a team file carries one of their names)."""
    rgb = lambda h: tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))  # noqa: E731
    c = rgb(hexs if isinstance(hexs, str) and _HEX.match(hexs) else "#377FE6")
    return min(MAUS_COLOURS, key=lambda k: sum((a - b) ** 2 for a, b in zip(rgb(MAUS_COLOURS[k]), c)))


def team_read(d):
    """An untrusted team file -> the same file with every part checked against OpenMausBot's own limits, or ValueError saying what is wrong."""
    def text(v, field, most, need=False):
        if v is None or (isinstance(v, str) and not v.strip()):
            if need:
                raise ValueError(f"{field} is required.")
            return ""
        if not isinstance(v, str):
            raise ValueError(f"{field} must be text.")
        if len(v.strip()) > most:
            raise ValueError(f"{field} is too long.")
        return v.strip()
    if not isinstance(d, dict) or d.get("format") != TEAM_FORMAT:
        raise ValueError("This isn't an OpenMaus team file.")
    if d.get("version") != TEAM_VERSION:
        raise ValueError(f"Team file version {d.get('version')} isn't supported.")
    t = d.get("team")
    if not isinstance(t, dict):
        raise ValueError("The file has no team in it.")
    name, about = text(t.get("name"), "team.name", 100, True), text(t.get("description"), "team.description", 2000)
    ms = t.get("members")
    if not isinstance(ms, list) or not ms:
        raise ValueError("A team needs at least one member.")
    if len(ms) > TEAM_MAX:
        raise ValueError(f"A team can have at most {TEAM_MAX} members.")
    keys, members = set(), []
    for i, m in enumerate(ms):
        f = f"team.members[{i}]"
        if not isinstance(m, dict):
            raise ValueError(f"{f} must be an object.")
        key = text(m.get("key"), f"{f}.key", 64, True)
        if not _TEAM_KEY.match(key):
            raise ValueError(f"{f}.key may only hold lowercase letters, numbers, - and _.")
        if key in keys:
            raise ValueError(f"Two members have the key {key}.")
        keys.add(key)
        look_ = m.get("appearance")
        if not isinstance(look_, dict) or look_.get("color") not in MAUS_COLOURS:
            raise ValueError(f"{f}.appearance.color isn't one OpenMausBot knows.")
        members.append({"key": key, "name": text(m.get("name"), f"{f}.name", 100, True), "title": text(m.get("title"), f"{f}.title", 200),
                        "description": text(m.get("description"), f"{f}.description", 4000), "appearance": {"color": look_["color"]}})
    room = t.get("room")
    if not isinstance(room, dict):
        raise ValueError("team.room is required.")
    r = room.get("defaultResponder")
    kind = r.get("kind") if isinstance(r, dict) else None
    if kind in ("everyone", "mentions"):
        who = {"kind": kind}
    elif kind == "member":
        who = {"kind": "member", "member": text(r.get("member"), "team.room.defaultResponder.member", 64, True)}
        if who["member"] not in keys:
            raise ValueError(f"The room's lead {who['member']} isn't one of the members.")
    else:
        raise ValueError("team.room.defaultResponder is required.")
    return {"format": TEAM_FORMAT, "version": TEAM_VERSION,
            "team": {"name": name, **({"description": about} if about else {}), "members": members,
                     "room": {"name": text(room.get("name"), "team.room.name", 100, True), "bulletin": text(room.get("bulletin"), "team.room.bulletin", 12000),
                              "defaultResponder": who}}}


def team_file(bots, name):
    """These bots as OpenMausBot's team file: only what another app may know (name, role, instructions, colour), never a bot's agent, model,
    computer access, project or what it did; the room as OpenMausBot writes one (no bulletin, everyone responds)."""
    used, members = set(), []
    for i, b in enumerate(bots[:TEAM_MAX]):
        stem = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", b["name"]).encode("ascii", "ignore").decode().lower()).strip("-")[:48]
        stem = stem or f"member-{i + 1}"
        key, n = stem, 2
        while key in used:
            key, n = f"{stem}-{n}", n + 1
        used.add(key)
        members.append({"key": key, "name": b["name"], "title": b.get("role") or "", "description": b.get("instructions") or "",
                        "appearance": {"color": _colour_name((b.get("look") or look(b["name"]))["body"])}})
    name = re.sub(r"\s+", " ", name or "").strip()[:100] or "My team"
    return team_read({"format": TEAM_FORMAT, "version": TEAM_VERSION, "team": {"name": name, "members": members,
                      "room": {"name": name, "bulletin": "", "defaultResponder": {"kind": "everyone"}}}})


def team_import(db, d, assistant="Monday"):
    """A team file's members as new bots and its room, all of it or none. A taken name gets the next free number; each starts with Monday's
    own choice of agent and model and WITHOUT computer access (a shared file is untrusted: the owner turns that on), as a Maus in its colour.
    The room keeps its name, its instructions and who answers (a member lead, everyone, or mentions only). -> (the team, the bots, the room)."""
    t = team_read(d)["team"]
    before, rooms_before, groups, made = db.setting(KEY), db.setting(ROOMS), {g["id"] for g in db.all("SELECT id FROM groups")}, []
    taken = {assistant.lower(), *(v.lower() for v in router.AGENT_NAMES.values()), *router.AGENT_NAMES}
    try:
        for m in t["members"]:
            base = re.sub(r"\s+", " ", m["name"]).strip()[:NAME_MAX - 3]
            base = base if re.fullmatch(r"[A-Za-z][\w' -]*", base) and base.lower() not in taken else f"Bot {re.sub(r'[^\w -]', '', base)}".strip()[:NAME_MAX - 3]
            names, name = {x["name"].lower() for x in all_(db)}, base
            if name.lower() in names:  # taken: the next free number on its stem, as Duplicate does ("Scout 2" -> "Scout 5")
                stem, n = re.sub(r"\s+\d+$", "", base) or base, 2
                while (name := f"{stem} {n}").lower() in names:
                    n += 1
            made.append(save(db, name, m["title"][:ROLE_MAX], m["description"][:TEXT_MAX], "auto", None, assistant, "", False,
                             {"kind": "maus", "body": MAUS_COLOURS[m["appearance"]["color"]], "accent": "#FFFFFF"}, False, False))
        by_key = {m["key"]: b["name"] for m, b in zip(t["members"], made)}
        who = t["room"]["defaultResponder"]
        room = room_save(db, t["room"]["name"], [b["name"] for b in made], "lead" if who["kind"] == "member" else who["kind"],
                         by_key.get(who.get("member")), t["room"]["bulletin"])
    except ValueError:
        db.set_setting(KEY, before)  # a team comes in whole or not at all
        db.set_setting(ROOMS, rooms_before)
        for g in db.all("SELECT id FROM groups"):
            if g["id"] not in groups:
                side.group_delete(db, g["id"])
        raise
    return t, made, room


# -- rooms: several bots in one conversation, after OpenMausBot's (2026-10-17). Not the open microphone's "room" (Monday.room_talk). ---------
# A room is a name, its members (bots), who answers a message that names nobody (`responder`: its lead, everyone, or only those @mentioned)
# and its instructions (`bulletin`, OpenMausBot's), which every member follows. The owner's message goes to the members it names
# (@Name, @everyone) or else as `responder` says; each member's turn is an ordinary request addressed to that bot, routed by Jev with the
# rules and approvals as for anything else (Monday.room_say), the room's messages tagged `chatroom`. A member that @mentions another brings it
# in once (ROOM_HOPS). Stored in settings.rooms.
ROOMS, ROOM_MAX, ROOM_HOPS, ROOM_CONTEXT = "rooms", 30, 1, 30  # rooms kept; @mention hops a reply may start; room messages a member reads
RESPONDERS = {"lead": "Its lead answers", "everyone": "Everyone answers", "mentions": "Only those @mentioned answer"}


def rooms(db):
    return [r for r in (db.setting(ROOMS) or []) if isinstance(r, dict) and r.get("id")]


def room_find(db, rid):
    return next((r for r in rooms(db) if r["id"] == rid), None)


def room_save(db, name, members, responder="lead", lead=None, bulletin="", rid=None, coordinator=None):
    """Add or change a room: its members must be bots the owner has, its lead one of them (the first, unless named). -> the room."""
    import time
    import uuid
    have = {b["name"].lower(): b["name"] for b in all_(db)}
    ms = []
    for m in members or []:
        n = have.get(str(m).strip().lower())
        if not n:
            raise ValueError(f"{m} isn't one of your bots.")
        if n not in ms:
            ms.append(n)
    if not ms:
        raise ValueError("A room needs at least one bot.")
    if responder not in RESPONDERS:
        raise ValueError(f"A room's answerer is one of: {', '.join(RESPONDERS)}.")
    lead = have.get(str(lead or "").strip().lower()) or ms[0]
    if lead not in ms:
        raise ValueError(f"The lead, {lead}, isn't in the room.")
    old = room_find(db, rid) if rid else None
    if rid and not old:
        raise KeyError("No such room.")
    if not old and len(rooms(db)) >= ROOM_MAX:
        raise ValueError(f"Monday keeps at most {ROOM_MAX} rooms.")
    r = {"id": rid or uuid.uuid4().hex[:10], "name": re.sub(r"\s+", " ", name or "").strip()[:60] or f"{ms[0]} & co.", "members": ms,
         "responder": responder, "lead": lead, "bulletin": (bulletin or "").strip()[:4000], "at": (old or {}).get("at") or time.time(),
         # the Chief of Staff (D5, 2026-12-18): its lead is told the whole team each turn; Jev still routes every request
         "coordinator": bool((old or {}).get("coordinator")) if coordinator is None else bool(coordinator), "seen_at": (old or {}).get("seen_at")}
    db.set_setting(ROOMS, [x for x in rooms(db) if x["id"] != r["id"]] + [r])
    return r


def room_seen(db, rid, now):
    """The owner opened this room: what was said in it up to now is read."""
    db.set_setting(ROOMS, [{**r, "seen_at": now} if r["id"] == rid else r for r in rooms(db)])


def room_unread(db, r):
    """The members' replies since the owner last had the room open."""
    return (db.one("SELECT COUNT(*) AS n FROM messages WHERE role='monday' AND kind IN ('text', 'completion', 'error') AND "
                   "json_extract(meta, '$.chatroom')=? AND created_at>?", r["id"], r.get("seen_at") or r.get("at") or 0) or {}).get("n") or 0


def room_remove(db, rid):
    left = [r for r in rooms(db) if r["id"] != rid]
    if len(left) == len(rooms(db)):
        return False
    db.set_setting(ROOMS, left)
    return True


def mentions(text, names):
    """The names @mentioned in text, in the order they come ("@everyone" as "everyone"); a longer name wins ("@Squeak 2" isn't "@Squeak")."""
    found, t = [], text or ""
    for n in sorted([*names, "everyone"], key=len, reverse=True):
        for m in re.finditer(rf"(?<![\w@])@{re.escape(n)}(?![\w])", t, re.I):
            found.append((m.start(), n))
            t = t[:m.start()] + " " * (m.end() - m.start()) + t[m.end():]  # taken: a shorter name can't match inside it
    return [n for _, n in sorted(found)]


def room_targets(room, text):
    """Who answers the owner's message in a room: those it @mentions (@everyone: every member), else as the room's `responder` says."""
    named = mentions(text, room["members"])
    if "everyone" in named:
        return list(room["members"])
    if named:
        return list(dict.fromkeys(named))
    return {"lead": [room["lead"]], "everyone": list(room["members"]), "mentions": []}[room["responder"]]


def room_brief(room, bot, team=None):
    """What a member is told about the room, beside its own persona (Monday._system_prompt). The lead of a room with a Chief of Staff
    (`coordinator`) is told the owner's whole team as well, each turn (`team`: the bots, 2026-12-18, D5)."""
    others = [m for m in room["members"] if m != bot]
    staff = [b for b in team or () if b["name"] != bot] if room.get("coordinator") and bot == room.get("lead") else []
    return (f"You are {bot} in the room “{room['name']}”" + (f" with {', '.join(others)}" if others else "") + ". Each message in it is "
            "labelled with who wrote it. To bring a teammate in, @mention them by name." +
            (f" You are this room's Chief of Staff: you coordinate the owner's team. The team: "
             + "; ".join(f"{b['name']} ({b.get('role') or 'no role'})" for b in staff)
             + ". Give each piece of work to the one who fits it by @mentioning them; don't do their work yourself." if staff else "") +
            (f" The room's instructions, which you follow: {room['bulletin']}" if room.get("bulletin") else ""))


def room_line(room, last=None):
    """A room's line in the roster: its newest message as "You: …" / "Scout: …", or that nothing was said yet."""
    if not last:
        return "No messages yet"
    who = "You" if last.get("role") == "user" else ((last.get("meta") or {}).get("bot") or "Monday")
    return f"{who}: {' '.join(str(last.get('text') or '').split())[:120]}"


NOTIFY_AFTER_S = 10.0  # an answer that took this long finds the owner doing something else


def worth_notifying(kind, asked, looking, waited):
    """Whether a bot's message deserves a notification, for a bot whose notifications are on (Monday's window asks, once a message).
    kind: "text" (an answer), "completion" (a finished task), "error" or "options" (it asks the owner to pick).
    asked: the owner asked for it here; False: a routine, a webhook, the phone or another bot did.
    looking: Monday's window or its open notch is in front of the owner now.
    waited: seconds since the owner asked, None when they didn't.
    Never while the owner is looking. What needs them (an error, a choice to make) always; what they didn't ask for here (a routine's
    news) too; an answer they did ask for only when it took NOTIFY_AFTER_S: a quick one finds them still there."""
    if looking:
        return False
    if kind in ("error", "options") or not asked:
        return True
    return (waited or 0) >= NOTIFY_AFTER_S


def remove(db, name):
    """The bot goes; its sidebar group and what it did stay (the owner deletes those themselves). It leaves its rooms; a room left with
    no one goes too."""
    if not find(db, name):
        raise KeyError(f"No bot called {name}.")
    db.set_setting(KEY, [b for b in all_(db) if b["name"].lower() != name.strip().lower()])
    left = []
    for r in rooms(db):
        ms = [m for m in r["members"] if m.lower() != name.strip().lower()]
        if ms:
            left.append({**r, "members": ms, "lead": r["lead"] if r["lead"] in ms else ms[0]})
    db.set_setting(ROOMS, left)


def address(text, bots):
    """'Scout, find the best laptop' / 'ask Scout to find …' / 'find … with Scout' -> (bot, 'find the best laptop'), else None."""
    t = (text or "").strip()
    for b in bots:
        n = re.escape(b["name"])
        m = (re.match(rf"^(?:(?:hey|ok|okay)\s+)?{n}\s*[,:]\s*(?P<r>.+)$", t, re.I)
             or re.match(rf"^@{n}\b[\s,:]*(?P<r>.+)$", t, re.I)  # "@Scout find …" (the chat's @ list, 2026-12-18)
             or re.match(rf"^(?:please\s+)?(?:ask|tell|have|get|let)\s+{n}\s+(?:to\s+)?(?P<r>.+)$", t, re.I)
             or re.match(rf"^(?P<r>.+?)\s+(?:with|using|via)\s+{n}\s*[.!?]?$", t, re.I))
        if m:  # (its own @name again, further on, isn't part of the request: "news, … tell me the news @news" opened the News app, 2026-12-22)
            return b, re.sub(rf"\s*(?<![\w@])@{n}(?!\w)", "", m["r"], flags=re.I).strip() or m["r"].strip()
    return None


def asks_other(text, others):
    """The owner sending a bot to another: "ask Forge what's 6 x 7", "tell Pixel to redraw it" -> (that bot, its part), else None. Only ask and tell:
    "get news about cricket" names no bot called news."""
    for b in others:
        m = re.match(rf"^(?:please\s+)?(?:ask|tell)\s+@?{re.escape(b['name'])}\s*[,:]?\s+(?:to\s+|that\s+)?(?P<r>.+)$", (text or "").strip(), re.I)
        if m:
            return b, m["r"].strip()
    return None


def status(db, b):
    """What a bot is doing now, from its own tasks (its sidebar group): {"state": waiting (an approval of one of its tasks waits for the
    owner) | working | idle, "tasks", "last": its newest task}. Read from the tasks each time; nothing kept."""
    rows = db.all("SELECT t.id, t.title, t.status, t.created_at, t.finished_at, t.tests FROM tasks t JOIN side s ON s.kind='task' AND s.ref=t.id "
                  "WHERE s.group_id=? AND s.deleted_at IS NULL ORDER BY t.created_at DESC LIMIT 50", b.get("group_id"))
    active = [r["id"] for r in rows if r["status"] in ACTIVE]
    waiting = active and db.one(f"SELECT 1 AS x FROM permissions WHERE status='PENDING' AND task_id IN ({','.join('?' * len(active))})", *active)
    last = rows[0] if rows else None
    return {"state": "waiting" if waiting else "working" if active else "idle", "tasks": len(rows),
            "last": {"id": last["id"], "title": last["title"], "status": last["status"], "at": last["finished_at"] or last["created_at"],
                     "tests": (last["tests"] or {}).get("line") if isinstance(last["tests"], dict) else None} if last else None}


def persona(b):
    """What the bot's agent (or the chat model) is told before the request."""
    who = f"You are {b['name']}" + (f", the owner's {b['role'].lower()}" if b.get("role") else "") + ", one of the owner's bots in Monday."
    return f"{who} {b.get('instructions') or ''}".strip()


def _threads_check(db):
    """A bot's conversations: kept apart, named by their first words, never lost to an edit of the bot."""
    import time
    say = lambda who, text, at, **meta: db.insert("messages", role=who, kind="text", text=text, created_at=at, meta=meta)  # noqa: E731
    b = save(db, "Threader", "t")
    assert [(t["id"], t["title"], t["open"]) for t in threads(db, b)] == [("", NEW_THREAD, True)] and thread_for(db, b) == ""
    assert thread_new(db, "Threader") == "", "an empty conversation is used, not another made"
    say("user", "Threader, find a laptop for college under sixty thousand rupees, please", 10.0, to_bot="Threader")
    say("monday", "The X1.", 11.0, bot="Threader")
    two = thread_new(db, "Threader")
    b = find(db, "Threader")
    assert two and b["thread"] == two == thread_for(db, b) and thread_new(db, "Threader") == two
    say("user", "Threader, plan the trip", 12.0, to_bot="Threader", thread=two)
    got = threads(db, b)
    assert [(t["id"], t["messages"], t["open"]) for t in got] == [(two, 1, True), ("", 2, False)] and got[0]["title"] == "plan the trip"
    assert got[1]["title"] == "find a laptop for college under sixty thousand …", got[1]["title"]
    b = save(db, "Threader", "another role")
    assert b["thread"] == two and len(b["threads"]) == 2, "an edit of the bot keeps its conversations"
    assert len(threads(db, duplicate(db, "Threader"))) == 1, "a copy starts with none of them"
    thread_rename(db, "Threader", "", "  The   laptop ")
    thread_open(db, "Threader", "")
    assert [t["title"] for t in threads(db, find(db, "Threader")) if t["open"]] == ["The laptop"]
    asked = thread_for(db, find(db, "Threader"), "bot:Scout 2")
    b = find(db, "Threader")
    assert asked == "with-scout-2" and b["thread"] == "" and thread_for(db, b, "bot:Scout 2") == asked and len(b["threads"]) == 3, "another bot's requests: their own, made once"
    assert thread_for(db, b, "routine") == RUNS == thread_for(db, find(db, "Threader"), "webhook") and find(db, "Threader")["thread"] == "", "a run: never in the owner's"
    thread_remove(db, "Threader", RUNS)
    thread_remove(db, "Threader", "")
    b = find(db, "Threader")
    assert b["thread"] == two and db.one("SELECT COUNT(*) AS n FROM messages WHERE json_extract(meta, '$.bot')='Threader'")["n"] == 1, "removed from the bot, still in the history"
    thread_remove(db, "Threader", asked)
    for bad in (two, "nope"):
        try:
            thread_remove(db, "Threader", bad)
            raise AssertionError(bad)
        except (KeyError, ValueError):
            pass
    news = {"name": "news"}
    assert asks_other("ask Threader what's 6 x 7", [b, news]) == (b, "what's 6 x 7") and asks_other("Please tell @threader, to rest", [b])[1] == "rest"
    assert asks_other("get news about cricket", [news]) is None and asks_other("ask around", [b, news]) is None and asks_other("ask Threader", [b]) is None
    r = room_save(db, "Desk", ["Threader"])
    say("monday", "Hello", time.time() + 5, bot="Threader", chatroom=r["id"], thread=two)
    assert room_unread(db, r) == 1 and db.one(f"SELECT {CONV_SQL} AS c FROM messages ORDER BY id DESC LIMIT 1")["c"] == f"room:{r['id']}"
    room_seen(db, r["id"], time.time() + 9)
    assert room_unread(db, room_find(db, r["id"])) == 0 and room_save(db, "Desk 2", ["Threader"], rid=r["id"])["seen_at"], "read; an edit of the room keeps that"
    room_remove(db, r["id"]), remove(db, "Threader 2"), remove(db, "Threader")


if __name__ == "__main__":  # python -m core.bots
    import tempfile
    from pathlib import Path

    from .db import DB
    with tempfile.TemporaryDirectory() as d:
        db = DB(Path(d) / "t.db")
        s = save(db, **TEMPLATES["scout"])
        assert s["group_id"] and db.one("SELECT name FROM groups WHERE id=?", s["group_id"])["name"] == "Scout", "a bot has its own group"
        f = save(db, "Forge", "Engineer", "Build things.", "codex", project="Monday Core")
        assert [b["name"] for b in all_(db)] == ["Scout", "Forge"] and find(db, "forge")["agent"] == "codex"
        assert save(db, "Scout", "Researcher", "New words.")["group_id"] == s["group_id"] and len(all_(db)) == 2, "an update keeps its group"
        for bad in (("Monday", "auto"), ("Codex", "auto"), ("hermes", "auto"), ("1bot", "auto"), ("Pixel", "nobody"), ("Pixel", "chat")):
            try:
                save(db, bad[0], agent=bad[1])
                raise AssertionError(f"{bad} must be refused")
            except ValueError:
                pass
        bs = all_(db)
        assert address("Scout, find the best laptop under 1000", bs)[1] == "find the best laptop under 1000"
        assert address("ask Forge to fix the login page", bs)[0]["name"] == "Forge" and address("hey scout: what's new", bs)[1] == "what's new"
        assert address("compare these phones with Scout", bs)[1] == "compare these phones" and address("open Notepad", bs) is None
        # (2026-12-19) which of a bot's messages notify: never while looking; what needs the owner or came unasked; a slow answer, not a quick one
        for args, want in ((("error", True, True, 99.0), False), (("error", True, False, 2.0), True), (("options", True, False, 2.0), True),
                           (("text", False, False, None), True), (("text", False, True, None), False), (("text", True, False, 2.0), False),
                           (("text", True, False, 45.0), True), (("completion", True, False, 45.0), True), (("text", True, False, None), False)):
            assert worth_notifying(*args) is want, (args, want)
        # (2026-12-19) a bot's own voice, read aloud, notifications, auto mode and face: kept when not sent, checked when sent
        _b = save(db, "Vox", "reader", voice="natural:af_bella", speak="always", notify=True, auto=True, face={"kind": "cat", "expression": "calm"})
        assert (_b["voice"], _b["speak"], _b["notify"], _b["auto"], _b["look"]["expression"]) == ("natural:af_bella", "always", True, True, "calm"), _b
        _b = save(db, "Vox", "reader")
        assert (_b["voice"], _b["speak"], _b["notify"], _b["auto"], _b["look"]["expression"]) == ("natural:af_bella", "always", True, True, "calm"), \
            "a save that doesn't send them keeps them"
        _c = duplicate(db, "Vox")
        assert _c["voice"] == "natural:af_bella" and _c["auto"] is False, "a copy has its voice, never its auto mode"
        assert save(db, "Vox", voice="", auto=False)["voice"] == "" and "expression" not in look("Vox", {"expression": "worried"})
        for bad in ({"voice": "af_bella"}, {"speak": "sometimes"}):
            try:
                save(db, "Vox", **bad)
                raise AssertionError(bad)
            except ValueError:
                pass
        remove(db, "Vox"), remove(db, _c["name"])
        _room = {"name": "Launch", "members": ["Scout", "Forge"], "lead": "Scout", "coordinator": True}
        _team = [{"name": "Scout", "role": "research"}, {"name": "Forge", "role": "build"}, {"name": "Pixel", "role": "design"}]
        assert "Chief of Staff" in room_brief(_room, "Scout", _team) and "Pixel (design)" in room_brief(_room, "Scout", _team) and \
            "Chief of Staff" not in room_brief(_room, "Forge", _team) and "Chief of Staff" not in room_brief({**_room, "coordinator": False}, "Scout", _team), \
            "only a coordinating room's lead is told the whole team (2026-12-18)"
        assert address("@Scout find a quiet laptop", bs)[1] == "find a quiet laptop" and address("@forge, fix it", bs)[0]["name"] == "Forge" \
            and address("email me@scout.dev", bs) is None, "@Name from the chat's @ list (2026-12-18)"
        assert address("Scouting is fun", bs) is None, "a word that starts with a bot's name is not the bot"
        assert address("scout, find the news @scout", bs)[1] == "find the news" and address("Scout, ask @Forge, not me@scout.dev", bs)[1] == "ask @Forge, not me@scout.dev"
        assert persona(f).startswith("You are Forge, the owner's engineer") and "Build things." in persona(f)
        # OpenMausBot's per-bot model and computer access: kept when a save doesn't send them, changed when it does
        assert (s["model"], s["computer"]) == (None, True), "a new bot: Monday's own model choice, computer access on"
        save(db, "Scout", "Researcher", "Find.", model="gpt-oss:120b-cloud", computer=False)
        b = save(db, "Scout", "Researcher", "Find things.")  # the Bots tab's own save sends neither
        assert (b["model"], b["computer"], b["instructions"]) == ("gpt-oss:120b-cloud", False, "Find things."), b
        assert save(db, "Scout", model="")["model"] is None, "an empty model is Monday's own choice again"
        # what each is doing now, from its own tasks
        assert status(db, b) == {"state": "idle", "tasks": 0, "last": None}
        for tid, st in (("TASK-1", "COMPLETED"), ("TASK-2", "RUNNING")):
            db.insert("tasks", id=tid, title=f"t {tid}", prompt="p", agent="codex", status=st, created_at=float(tid[-1]), tests={"line": "Tests passed · 3 passed"})
            side.update(db, "task", tid, {"group_id": b["group_id"]})
        assert status(db, b)["state"] == "working" and status(db, b)["last"]["id"] == "TASK-2" and status(db, b)["last"]["tests"] == "Tests passed · 3 passed"
        db.insert("permissions", task_id="TASK-2", agent="codex", kind="RUN_COMMAND", title="x", risk="LOW", status="PENDING", created_at=1.0)
        assert status(db, b)["state"] == "waiting", "an approval of its task waits on the owner"
        assert status(db, f)["state"] == "idle", "another bot's tasks aren't this one's"
        # OpenMausBot's names: free ones first, then numbered
        import random as _r
        assert pick_name(["Scout", "pixel"], _r.Random(1)) not in ("Scout", "Pixel") and pick_name(NAMES, _r.Random(1)).rsplit(" ", 1)[1] == "2"
        assert set(WELCOME_CARD) == {"title", "note", "options"} and len(WELCOME_CARD["options"]) == 4
        # OpenMausBot's roster: a face from the name unless chosen, pinned first, hidden last, duplicate, unread replies
        assert b["look"] == look("Scout") and b["look"]["kind"] in PET_KINDS and look("Scout") == look("scout"), "the same name, the same face"
        assert save(db, "Scout", face={"kind": "fox", "body": "#ff0000", "accent": "nope"})["look"] == {"kind": "fox", "body": "#FF0000",
                                                                                                         "accent": look("Scout")["accent"]}
        assert save(db, "Scout", face={"kind": "dragon"})["look"]["kind"] == look("Scout")["kind"], "a kind there is no pet for: its own"
        assert save(db, "Forge", pinned=True)["pinned"] and save(db, "Forge")["pinned"], "kept when a save doesn't send it"
        d2 = duplicate(db, "Scout")
        assert d2["name"] == "Scout 2" and d2["look"] == find(db, "Scout")["look"] and d2["group_id"] != s["group_id"] and not d2["pinned"]
        assert duplicate(db, "Scout 2")["name"] == "Scout 3", "the next free number"
        save(db, "Scout 3", hidden=True)
        assert [x["name"] for x in roster(all_(db))] == ["Forge", "Scout", "Scout 2", "Scout 3"], [x["name"] for x in roster(all_(db))]
        for i, who in enumerate(("Scout", "Scout", "Forge")):
            db.insert("messages", role="monday", kind="text", text=f"r{i}", created_at=10.0 + i, meta={"bot": who})
        assert unread(db, find(db, "Scout")) == 2 and unread(db, find(db, "Forge")) == 1
        seen(db, "scout", 11.5)
        assert unread(db, find(db, "Scout")) == 0 and unread(db, find(db, "Forge")) == 1 and find(db, "Scout")["seen_at"] == 11.5
        assert unseen(db, "Scout") and unread(db, find(db, "Scout")) == 1, "Mark as unread: its newest reply"
        # OpenMausBot's team files: what is shared, what is checked, what comes in (and what never does)
        f = team_file([find(db, "Scout"), find(db, "Forge"), find(db, "Scout 2")], "  Research   desk ")
        m0 = f["team"]["members"][0]
        assert f["format"] == "openmaus.team" and f["team"]["name"] == "Research desk" and f["team"]["room"]["defaultResponder"] == {"kind": "everyone"}
        assert [m["key"] for m in f["team"]["members"]] == ["scout", "forge", "scout-2"] and m0["appearance"]["color"] in MAUS_COLOURS
        assert set(m0) == {"key", "name", "title", "description", "appearance"}, "never its agent, model, computer access or project"
        assert team_file([{"name": "Zoë"}, {"name": "Zoe"}], "")["team"]["members"][1]["key"] == "zoe-2" and _colour_name("#E78530") == "orange"
        for bad, why in (({}, "isn't an OpenMaus"), ({**f, "version": 2}, "version 2"), ({**f, "team": {**f["team"], "members": []}}, "at least one"),
                         ({**f, "team": {**f["team"], "members": [{**m0, "key": "Bad Key"}]}}, "lowercase"),
                         ({**f, "team": {**f["team"], "members": [m0, m0]}}, "Two members"),
                         ({**f, "team": {**f["team"], "members": [{**m0, "appearance": {"color": "magenta"}}]}}, "color"),
                         ({**f, "team": {**f["team"], "room": {"name": "R", "defaultResponder": {"kind": "member", "member": "ghost"}}}}, "lead ghost"),
                         ({**f, "team": {**f["team"], "members": [m0] * 51}}, "at most 50")):
            try:
                team_read(bad)
                raise AssertionError(f"must be refused: {why}")
            except ValueError as e:
                assert why in str(e), (why, str(e))
        n0, g0 = len(all_(db)), db.one("SELECT count(*) AS n FROM groups")["n"]
        t, made, room = team_import(db, {**f, "team": {**f["team"], "members": f["team"]["members"] + [{**m0, "key": "monday", "name": "Monday"},
                                                                                                          {**m0, "key": "x", "name": "42"}],
                                                       "room": {"name": "Desk", "bulletin": "Be brief.", "defaultResponder": {"kind": "member", "member": "forge"}}}})
        assert (room["name"], room["members"], room["responder"], room["lead"], room["bulletin"]) == \
            ("Desk", [b["name"] for b in made], "lead", "Forge 2", "Be brief."), room
        assert [b["name"] for b in made] == ["Scout 4", "Forge 2", "Scout 5", "Bot Monday", "Bot 42"], [b["name"] for b in made]
        assert all(b["computer"] is False and b["agent"] == "auto" and b["model"] is None and b["look"]["kind"] == "maus" for b in made), \
            "imported bots start without computer access, on Monday's own agent and model"
        assert made[0]["look"]["body"] == MAUS_COLOURS[m0["appearance"]["color"]] and len(all_(db)) == n0 + 5
        before, real, calls = len(all_(db)), save, []

        def save(*a, **k):  # the second member can't be made (as a full disk would): none of them is
            calls.append(a[1])
            if len(calls) == 2:
                raise ValueError("disk full")
            return real(*a, **k)
        try:
            team_import(db, {**f, "team": {**f["team"], "members": [m0, {**m0, "key": "y"}]}})
            raise AssertionError("a failed import must say so")
        except ValueError as e:
            assert str(e) == "disk full"
        save = real
        assert len(all_(db)) == before and db.one("SELECT count(*) AS n FROM groups")["n"] == g0 + 5, "undone: bots and their groups"
        # rooms: members, who answers, @mentions (the longest name first), the bulletin, a bot that leaves
        r = room_save(db, "", ["scout", "Forge", "Scout 2", "scout"], "lead", None, "  Answer in one paragraph. ")
        assert (r["name"], r["members"], r["lead"], r["bulletin"]) == ("Scout & co.", ["Scout", "Forge", "Scout 2"], "Scout", "Answer in one paragraph.")
        for bad in ((["Nobody"], "lead"), ([], "lead"), (["Scout"], "loudest")):
            try:
                room_save(db, "R", *bad)
                raise AssertionError(f"{bad} must be refused")
            except ValueError:
                pass
        assert mentions("@Scout 2 and @scout, ask @Everyone; mail a@Forge.com", r["members"]) == ["Scout 2", "Scout", "everyone"], \
            mentions("@Scout 2 and @scout, ask @Everyone; mail a@Forge.com", r["members"])
        assert room_targets(r, "what do you think?") == ["Scout"] and room_targets(r, "@Forge and @Scout 2, go") == ["Forge", "Scout 2"]
        assert room_targets(r, "@everyone, vote") == ["Scout", "Forge", "Scout 2"] and room_targets({**r, "responder": "mentions"}, "hello") == []
        assert room_targets({**r, "responder": "everyone"}, "hi") == r["members"] and room_targets(r, "@Forge @Forge") == ["Forge"]
        assert room_brief(r, "Forge").startswith("You are Forge in the room “Scout & co.” with Scout, Scout 2.") and "one paragraph" in room_brief(r, "Forge")
        assert room_line(r) == "No messages yet" and room_line(r, {"role": "monday", "text": " Done.\n", "meta": {"bot": "Forge"}}) == "Forge: Done."
        r2 = room_save(db, "Desk", ["Forge"], "everyone", rid=r["id"])
        assert r2["id"] == r["id"] and r2["at"] == r["at"] and [x["id"] for x in rooms(db)].count(r["id"]) == 1, "a change keeps it"
        remove(db, "Forge")
        assert find(db, "Forge") is None and db.one("SELECT id FROM groups WHERE name='Forge'"), "the group stays"
        assert room_find(db, r["id"]) is None and room_find(db, room["id"]), "a room left with no one goes; the others stay"
        _threads_check(db)
        db.c.close()  # Windows won't remove an open database file
    print("bots self-check: OK", f"(templates: {', '.join(t['name'] for t in TEMPLATES.values())})")
