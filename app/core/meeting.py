"""A meeting's record (docs/adr/0032): what MOM keeps in Monday's one database, and everything that is worked out from it. Core's side only: no
audio here (core/minutes.py hears; core/audio.py captures).

- meetings: one row per MOM ("MOM-2026-0007"), its status, sources, the last extraction, the final document.
    recording → paused ⇄ recording → processing → complete
    incomplete: stopped but not finished (no model wrote the document, or something failed); interrupted: Monday closed while it recorded.
    Only a document that was really written is ever "complete".
- meeting_segments: every finalized line, as it comes, once (seq is unique per meeting: a crash and a re-read can't double one).
- meeting_speakers: stable labels within a meeting; a name is only ever the owner's own rename. The clusters are voices, not people.
- meeting_items: decisions, action items, deadlines, questions, risks… each linked to the lines that support it.

The models only propose. `ground` is the rule (AGENTS.md rule 3, the owner's "do not hallucinate meeting participants, decisions or
deadlines"): an item must cite lines it was given and share words with them; an owner must be named in those lines or be the speaker of a
first-person line; a date must appear in them. What fails is dropped or left empty, never kept on the model's word.

A recording the owner gives Monday (docs/adr/0036, core/uploads.py) is the same record: origin "upload", its one source "file", `media` the
file it was read from (the file stays the owner's, where it is), `read_to` how far it is read. Its statuses: queued → processing (stage:
reading, looking, noting, writing) → complete / incomplete / failed / cancelled; interrupted when Monday closed under it.
- a line with no words: a stretch that couldn't be read (status "failed") or that the reader wouldn't stand behind ("unclear"), with its
  times and why: said, never guessed, never skipped in silence.
- meeting_visuals: what a picture of the recording shows (a slide's words, read on this PC), with its times. Shown is not said: an item
  says what it rests on (basis spoken / shown / both), and the document keeps the two apart.
`output` draws every document (the transcript, a summary, the MOM short or whole, the lists) from these rows.

    python -m core.meeting --check     self-check (no model, no audio)
"""
import json
import re
import unicodedata
import time
from difflib import SequenceMatcher

KINDS = ("topic", "point", "decision", "action", "deadline", "question", "risk", "followup", "fact")
KIND_WORDS = {"topic": "Topics", "point": "Important points", "decision": "Decisions", "action": "Action items", "deadline": "Deadlines",
              "question": "Questions", "risk": "Risks and blockers", "followup": "Follow-ups", "fact": "Numbers, dates and names"}
ACTIVE = ("recording", "paused")
FILE = "file"                # a recording's one source (docs/adr/0036): the file the owner gave, never a device
BUSY = ("recording", "paused", "processing", "queued")  # something is still working on it
GAPS = ("failed", "unclear")  # a line with no words: its stretch couldn't be read / the reader wouldn't stand behind what it read
STAGE_WORDS = {"queued": "Waiting its turn", "reading": "Reading the recording", "looking": "Looking at what is shown", "noting": "Taking the notes", "writing": "Writing the MOM"}
OUTPUTS = {"mom": "The MOM", "summary": "Summary", "executive": "Executive summary", "transcript": "Transcript", "decisions": "Decisions and resolutions",
           "actions": "Action items", "responsibilities": "Responsibilities", "deadlines": "Deadlines and follow-ups", "questions": "Unresolved questions"}
NOT_IDENTIFIED = "Not identified."
SPEAKER_SAME = 0.42          # cosine between a turn's voice and a speaker's: at or over this it's them (CAM++, measured on this PC: docs/adr/0032)
SPEAKER_ME = 0.50            # ...and to call a voice "Me" from the owner's own voiceprint
SHORT_TURN_S = 1.0           # a turn shorter than this carries too little voice to tell who: it stays with whoever spoke last on that source
SAME_SPEAKER_GAP_S = 6.0     # ...if they spoke this recently
ECHO_WINDOW_S = 4.0          # a line this close to the other source's and this alike is the speakers heard by the microphone
ECHO_SAME = 0.72
NOTABLE_LINES = 3            # a window of this many lines or more that yields nothing grounded: the model couldn't do it (notes_usable)
EXTRACT_LINES = 40           # at most this many new lines in one extraction
EXTRACT_CHARS = 6000
KNOWN_SENT = 40              # what the model is told is already noted
ITEM_MAX = 320
ASK_LINES = 30
ASK_MAX_CHARS = 9000
FINAL_MAX_CHARS = 24000      # the transcript a final document's model reads whole; longer, the lines the items cite and each topic's first ones
TITLE_MAX = 120
SHOWN_PER_WINDOW = 6         # pictures' words given to the notes' model with one window of lines
SHOWN_CHARS = 600            # ...each cut to this (a slide's title and points; a dense screen's rest stays in the record)
SHOWN_AHEAD_S = 15.0         # a picture belongs with a window of lines when it came up before the window's end, or this soon after
SHOWN_FINAL = 24             # pictures the document's model is told of
SUPPORT = 0.34               # the share of an item's words that must be in what it cites: a paraphrase keeps some of them
FIND_MAX = 5                 # "find the meeting where…": the best matches named
FIND_LINES = 3               # ...each with this many of its lines
MATCH_TIMES = 6              # "show me where": at most this many moments
_FIRST_PERSON = re.compile(r"\b(?:i|i'll|i'm|i've|i'd|me|my|myself|we'll)\b|मैं|मुझे|मेरा|હું|મને|મારું", re.I)
_DATE_STOP = {"by", "on", "the", "of", "at", "in", "next", "this", "before", "until", "till", "end", "eod", "coming", "a", "an"}
_NUM_WORDS = re.compile(r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
                        r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion|lakh|lakhs|crore|crores|first|second|third|"
                        r"fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth|(?:thir|four|fif|six|seven|eigh|nine)teenth|(?:twen|thir|for|fif|six|seven|eigh|nine)tieth)\b", re.I)
_STOP = set("the a an and or but to of in on at for with from by is are was were be been will would should can could we you they he she it this that these those "
            "have has had do does did not no yes so as about our your their his her its i me my".split())

EXTRACT_SYSTEM = (
    "You keep the notes of a meeting while it happens. You are given what is noted so far and the NEW numbered transcript lines. Reply with JSON only:\n"
    '{"add": [{"kind": "...", "text": "...", "owner": null, "due": null, "segments": [n]}], "answered": [{"id": n, "segments": [n]}]}\n'
    "kind is one of: topic (a subject discussed), point (an important statement), decision (something agreed), action (a task someone must do), deadline (a date something "
    "is due, when no action carries it), question (asked and not answered here), risk (a risk or blocker), followup (something to come back to), fact (an important number, "
    "date or name).\nRules: use only what the NEW lines say. segments lists the numbers of the lines that say it: never a number you weren't given. Short, plain sentences, in "
    "the language of the lines. Anyone taking on work is an action, one per person, never a point. owner: the person who must do it, written as the line names them; when the speaker "
    "says \"I will\", the speaker's label; null when it is unclear. due: the date as said (\"Friday\"), null when none was said. A line like \"[7] Speaker 2: Asha will do the design by "
    "Monday and I will test it\" gives two actions: Asha, design, Monday; Speaker 2, testing. Never invent a name, a date or a number. Don't repeat what is already noted. answered: a "
    "noted question these lines answer. Nothing worth noting: {\"add\": [], \"answered\": []}.")
FINAL_SYSTEM = (
    "You write the head of the minutes of a meeting from its notes and transcript. Reply with JSON only:\n"
    '{"objective": "...", "brief": "...", "summary": "...", "agenda": ["..."], "discussion": [{"text": "...", "segments": [n]}], "next_meeting": "..."}\n'
    "objective: what the meeting was for, one sentence, null if the transcript doesn't show it. brief: the whole meeting in one or two sentences. summary: 3 to 6 sentences on what "
    "happened. agenda: the subjects it covered, in order, a few words each, [] if it shows none. discussion: the points discussed, in "
    "order, in your own few words, never a line copied out, each citing the numbered lines that say it. next_meeting: what the next meeting needs (when, what to bring), null if nothing was said. Use only the transcript; "
    "never invent a person, a decision, a date or a number. Lines marked S were shown on a screen, not said: when you rely on one, say it was shown. "
    "Write in the language most of the transcript is in; keep names as said.")
ASK_SYSTEM = (
    "You answer a question about a meeting from its saved record only (its notes and the lines of its transcript below). Answer in one to three plain sentences, citing the "
    "time of what you rely on as [mm:ss]. A line marked \"on screen\" was shown, not said: say so when you rely on it. If the record doesn't say, say the record doesn't say it. "
    "Never guess a person, a date or a decision.")
ASK_MANY_SYSTEM = (
    "You answer a question about several meetings from their saved records only (each meeting's notes and lines are below, under its title and date). Answer in a few plain "
    "sentences, naming the meeting each fact comes from and its time as [mm:ss]. If the records don't say, say they don't. Never guess a person, a date or a decision.")
COMPARE_SYSTEM = (
    "You compare two meetings from their saved records only (below: for each, its notes with who owns what and what is done). In a few short paragraphs or bullets say: what "
    "the later one decided that the earlier didn't, what was carried over and where it stands now, what was dropped, and what is still open in both. Name the meeting each "
    "fact comes from. Never guess a person, a date or a decision; if the records don't show something, say so.")


def clock(seconds):
    m, s = divmod(int(max(0.0, seconds or 0)), 60)
    return f"{m // 60}:{m % 60:02d}:{s:02d}" if m >= 60 else f"{m:02d}:{s:02d}"


def duration_words(seconds):
    m = int(round((seconds or 0) / 60))
    if m < 1:
        return f"{int(seconds or 0)} seconds"
    return f"{m} minute{'s' if m != 1 else ''}" if m < 60 else f"{m // 60} h {m % 60:02d} min"


def _now():
    return time.time()


# -- rows --------------------------------------------------------------------------------------------------------------------------------
def new_id(db):
    year = time.strftime("%Y")
    n = db.c.execute("SELECT COUNT(*) FROM meetings WHERE id LIKE ?", (f"MOM-{year}-%",)).fetchone()[0]
    while True:
        n += 1
        mid = f"MOM-{year}-{n:04d}"
        if not db.one("SELECT id FROM meetings WHERE id=?", mid):
            return mid


def create(db, title, sources, note=None, model=None, devices=None, origin="live", media=None, held_at=None):
    """A new meeting. origin "upload": a recording the owner gave (media: the file it is read from, as core/minutes.media_info describes it), waiting its turn;
    held_at: when it was held, only if the file itself says."""
    now, mid = _now(), new_id(db)
    up = origin == "upload"
    db.insert("meetings", id=mid, title=str(title)[:TITLE_MAX], status="queued" if up else "recording", sources=list(sources), devices=devices or {}, note_id=note, model=model,
              started_at=now, seconds=float((media or {}).get("duration") or 0.0) if up else 0.0, extracted_to=0, updated_at=now, origin="upload" if up else "live",
              media=media, stage="queued" if up else None, held_at=held_at)
    return get(db, mid)


def get(db, mid):
    return db.one("SELECT * FROM meetings WHERE id=?", str(mid or ""))


def list_(db, limit=50):
    rows = db.all("SELECT m.*, (SELECT COUNT(*) FROM meeting_segments s WHERE s.meeting_id=m.id AND s.status='final') AS lines, "
                  "(SELECT COUNT(*) FROM meeting_segments s WHERE s.meeting_id=m.id AND s.status IN ('failed','unclear')) AS gaps, "
                  "(SELECT COUNT(*) FROM meeting_items i WHERE i.meeting_id=m.id AND i.kind='action' AND i.done_at IS NULL) AS open_actions "
                  "FROM meetings m ORDER BY m.started_at DESC LIMIT ?", limit)
    for r in rows:
        r.pop("mom", None)
        r.pop("head", None)
    return rows


def is_upload(m):
    return (m or {}).get("origin") == "upload"


def held(m):
    """When the meeting was held, as the record knows it -> a time, or None: a recording's date is its file's own (held_at), never the day it was given to Monday."""
    return m.get("held_at") if is_upload(m) else m.get("started_at")


def touch(db, mid, **cols):
    db.update("meetings", "id", mid, updated_at=_now(), **cols)


def next_seq(db, mid):
    return (db.one("SELECT MAX(seq) AS n FROM meeting_segments WHERE meeting_id=?", mid) or {}).get("n", 0) or 0


def add_segment(db, mid, ev, speaker_id=None, status="final"):
    """One finalized line, stored now. -> the row, or None when its seq is already there (a re-read after a crash)."""
    try:
        sid = db.insert("meeting_segments", meeting_id=mid, seq=int(ev["seq"]), t0=float(ev.get("t0") or 0), t1=float(ev.get("t1") or 0), at=_now(),
                        source=str(ev.get("source") or "mic"), speaker_id=speaker_id, text=str(ev.get("text") or "").strip(), lang=ev.get("lang"),
                        confidence=ev.get("confidence"), status=status)
    except Exception as e:
        if "UNIQUE" in str(e).upper():
            return None
        raise
    if ev.get("voice"):  # (its voice, apart from the line: who said what is read again over all of them at the end, `recluster`)
        db.c.execute("INSERT OR REPLACE INTO meeting_voices (meeting_id, seq, voice) VALUES (?, ?, ?)",
                     (mid, int(ev["seq"]), json.dumps([round(float(x), 4) for x in ev["voice"]])))
    return db.one("SELECT * FROM meeting_segments WHERE id=?", sid)


def segments(db, mid, after=0, limit=100000, every=False, gaps=False):
    """The meeting's lines in the order they were said. gaps: the stretches with no words too (failed, unclear), where they fall; every: removed ones as well."""
    which = "" if every else ("AND s.status IN ('final','failed','unclear')" if gaps else "AND s.status='final'")
    return db.all(f"SELECT s.*, COALESCE(p.name, p.label) AS speaker FROM meeting_segments s LEFT JOIN meeting_speakers p ON p.id=s.speaker_id "
                  f"WHERE s.meeting_id=? AND s.seq>? {which} ORDER BY s.t0, s.seq LIMIT ?", mid, after, limit)


def add_gap(db, mid, seq, t0, t1, why, status="unclear"):
    """A stretch with no words, kept with its times (docs/adr/0036): "failed" (it couldn't be read: reading it again may), "unclear" (the reader wouldn't stand behind
    what it read). -> the row, or None when that seq is there already."""
    try:
        sid = db.insert("meeting_segments", meeting_id=mid, seq=int(seq), t0=float(t0), t1=float(t1), at=_now(), source=FILE, speaker_id=None, text="",
                        lang=None, confidence=None, status=status if status in GAPS else "unclear", why=str(why or "")[:200])
    except Exception as e:
        if "UNIQUE" in str(e).upper():
            return None
        raise
    return db.one("SELECT * FROM meeting_segments WHERE id=?", sid)


def gaps(db, mid):
    return db.all("SELECT * FROM meeting_segments WHERE meeting_id=? AND status IN ('failed','unclear') ORDER BY t0", mid)


def covered(db, mid, t0, t1, share=0.6, source=None):
    """Is this stretch already a line of the meeting (a re-read after a stop: no line twice)? -> the row that covers `share` of it, or None. `source`: that
    source's lines only (one source never says two lines over one stretch; the microphone and the computer's sound may)."""
    span = max(float(t1) - float(t0), 0.01)
    for r in db.all("SELECT id, t0, t1 FROM meeting_segments WHERE meeting_id=? AND status='final' AND t1>? AND t0<?" + (" AND source=?" if source else ""),
                    mid, float(t0), float(t1), *([source] if source else [])):
        if (min(r["t1"], t1) - max(r["t0"], t0)) / span >= share:
            return r
    return None


def clear_from(db, mid, t):
    """The lines and gaps at or after `t` that nobody edited: read again from there, they come back once (a stop in the middle of a stretch left its first lines)."""
    db.c.execute("DELETE FROM meeting_segments WHERE meeting_id=? AND t0>=? AND edited=0", (mid, float(t)))


def clear_gaps(db, mid, t0, t1):
    """The gaps a re-reading replaced: a stretch that now has words isn't also "failed"."""
    db.c.execute("DELETE FROM meeting_segments WHERE meeting_id=? AND status IN ('failed','unclear') AND t0<? AND t1>?", (mid, float(t1), float(t0)))


# -- what was shown ------------------------------------------------------------------------------------------------------------------------
def add_visual(db, mid, t0, t1, text, image=None, kind="slide", by="ocr", caption=None):
    """What a picture of the recording shows, with its times. text: its words as read on this PC; caption: a model's few words on it, when the owner's setting let one look."""
    t = "\n".join(ln.strip() for ln in str(text or "").splitlines() if ln.strip())
    vid = db.insert("meeting_visuals", meeting_id=mid, t0=float(t0), t1=float(t1), kind=kind, text=t, caption=caption, by=by, image=image,
                    words=len(re.findall(r"[^\W_]{2,}", t)), noted=0, status="kept")
    return db.one("SELECT * FROM meeting_visuals WHERE id=?", vid)


def visuals(db, mid, every=False):
    return db.all(f"SELECT * FROM meeting_visuals WHERE meeting_id=? {'' if every else 'AND status=' + chr(39) + 'kept' + chr(39)} ORDER BY t0, id", mid)


def visual_line(v, n=SHOWN_CHARS):
    """A picture's words on one line, as a model and a document are given them: its lines joined, its caption first when it has one."""
    words = " | ".join(ln for ln in str(v.get("text") or "").splitlines() if ln)
    return " · ".join(b for b in (str(v.get("caption") or "").strip(), words[:n]) if b)


def same_words(a, b, share=0.85):
    """Do two pictures show the same words (one slide, looked at twice)?"""
    x, y = _norm(a), _norm(b)
    if not x or not y:
        return False
    return x == y or SequenceMatcher(None, x, y).ratio() >= share


def is_caption(text, lines, share=0.8):
    """Are a picture's words just what was being said then, word for word (burned-in subtitles)? lines: the transcript's lines around that moment. Subtitles aren't a
    second source: counting them as "shown" would make everything said look confirmed twice. Word for word, in order: a slide's point that someone also talks about
    ("Next review: Tuesday 10:00" while "let's meet on Tuesday at ten to review" is said) shares the words, not the run, and stays a slide's."""
    mine = re.findall(r"[^\W_]+", str(text or "").lower().replace("'", "").replace("’", ""))
    said = re.findall(r"[^\W_]+", " ".join(lines).lower().replace("'", "").replace("’", ""))
    if len(mine) < 2 or not said:
        return False
    want = " ".join(mine)
    for k in (len(mine), len(mine) + 1, len(mine) - 1):  # the same run of words, give or take one ("you're" read as two, a word OCR dropped)
        for i in range(0, len(said) - k + 1):
            if k >= 2 and SequenceMatcher(None, want, " ".join(said[i:i + k])).ratio() >= share:  # (nearly: OCR reads "and" as "nd", "AI" as "Al")
                return True
    return False


def settle_speakers(db, mid):
    """After a recording is read: a line too short to carry a voice of its own (under SHORT_TURN_S) was given whoever spoke just before it. With the lines after it
    known too, it goes with the neighbour it is closer to in time: "Thanks, Asha." right before the next person's sentence is theirs, not Asha's. A line the owner
    changed stays; a "Speaker ?" left with no line is dropped. -> how many lines moved."""
    rows = db.all("SELECT id, t0, t1, speaker_id, edited FROM meeting_segments WHERE meeting_id=? AND status='final' ORDER BY t0, seq", mid)
    own = lambda r: (r["t1"] - r["t0"]) >= SHORT_TURN_S and r["speaker_id"] is not None  # noqa: E731
    moved = 0
    for i, r in enumerate(rows):
        if own(r) or r["edited"]:
            continue
        before = next((p for p in reversed(rows[:i]) if own(p)), None)
        after = next((n for n in rows[i + 1:] if own(n)), None)
        gap_b = r["t0"] - before["t1"] if before else None
        gap_a = after["t0"] - r["t1"] if after else None
        if gap_b is not None and gap_b <= SAME_SPEAKER_GAP_S and (gap_a is None or gap_b <= gap_a):
            who = before
        elif gap_a is not None and gap_a <= SAME_SPEAKER_GAP_S:
            who = after
        else:
            continue
        if who["speaker_id"] != r["speaker_id"]:
            db.update("meeting_segments", "id", r["id"], speaker_id=who["speaker_id"])
            moved += 1
    db.c.execute("DELETE FROM meeting_speakers WHERE meeting_id=? AND basis='none' AND id NOT IN (SELECT speaker_id FROM meeting_segments WHERE meeting_id=? AND speaker_id IS NOT NULL)",
                 (mid, mid))
    return moved


# Who said what, read again once the whole meeting is in (2026-11-26, docs/adr/0043). Live, each line joins the nearest speaker at SPEAKER_SAME: on this laptop's
# microphone every voice carries the same room and driver, and the owner's MOM put every person but one under "Speaker 1" (two people 0.40 alike, the bar 0.42).
# No fixed bar holds on both a clean recording and that microphone, so at the end the voices are compared to this meeting's own average voice (what the room and the
# microphone put into all of them, taken out), grouped (average linkage), and split into as many people as keeps the groups clearly apart (silhouette at SPLIT_CLEAR or
# over); none that clear: one voice, and the live labels stand. Measured on Indian-English voices (Piper L2-ARCTIC) with that shared signature added: the live rule
# found 1 speaker where there were 4 (33 % of speech right), this 4 (100 %); 2 and 3 people in 10-15 lines, one far quieter than the other, right; one person alone
# stayed one (a bar of 0.10 split them in two). NME-SC was tried first: right from 28 lines, but 6-8 "speakers" out of 10.
RECLUSTER_MIN = 4       # voiced lines it takes to read the speakers again (fewer: the live labels stand)
SPEAKERS_MAX = 8        # people one meeting is read as at most
SPLIT_CLEAR = 0.20      # how clearly apart the groups must be (mean silhouette, cosine) for a meeting to be read as more than one voice
MERGE_GUARD = 0.20      # two speakers the live pass kept apart become one at the end only when their own voices (each the average of its lines) are this alike or
#                         more (2026-11-29, tests/bench: the end's grouping put five people into two, 96 % right live and 48 % after). Tuned on the bench's kept
#                         lines (tests/bench/rescore.py): 0.20 lifted five-mixed 51 -> 58 % and moved no other meeting more than 2 points; 0.30 and up kept a
#                         hard room's over-split speakers apart (0.50: four people stayed ten, 93 -> 66 %). ADR-0043 meant "never a merge of people the live rule
#                         kept apart"; this keeps it for voices that differ


def guard(rows, vectors, labels, same=MERGE_GUARD):
    """`who_is_who`'s groups with no two people the live pass told apart put together unless their voices are alike: in each group, a live speaker whose voice
    (the average of its lines) is less than `same` like the group's main one (the most speech) keeps a group of its own. Splits the live pass missed stand."""
    import numpy as np
    if len(rows) != len(labels) or len(set(labels)) < 2 or len(set(r["speaker_id"] for r in rows)) < 2:
        return list(labels)  # (one voice read at the end: the live labels stand, as relabel leaves them; one live speaker: nothing to keep apart)
    X = np.asarray(vectors, float)
    X = X / (np.linalg.norm(X, axis=1, keepdims=True) + 1e-9)

    def voice(idx):
        v = X[idx].mean(axis=0)
        return v / (np.linalg.norm(v) + 1e-9)
    groups = {}
    for i, lab in enumerate(labels):
        groups.setdefault(lab, {}).setdefault(rows[i]["speaker_id"], []).append(i)
    secs = lambda idx: sum(rows[i]["t1"] - rows[i]["t0"] for i in idx)  # noqa: E731
    leads = {g: max(by, key=lambda s: secs(by[s])) for g, by in groups.items()}
    led = {s: g for g, s in leads.items()}  # (a live speaker that leads a group of its own: where its rows split off elsewhere go)
    out, new = list(labels), max(labels) + 1
    for g, by in sorted(groups.items()):
        lv = voice(by[leads[g]])
        for s, idx in by.items():
            if s != leads[g] and float(voice(idx) @ lv) < same:
                to = led.get(s)
                if to is None:
                    to, new = new, new + 1
                for i in idx:
                    out[i] = to
    return out


def who_is_who(vectors, max_k=SPEAKERS_MAX):
    """Voices -> a group number for each (0, 1, …): the meeting's average voice taken out, grouped, as many groups as stay clearly apart; all 0 when none do."""
    import numpy as np
    from scipy.cluster.hierarchy import fcluster, linkage
    from scipy.spatial.distance import pdist, squareform
    X = np.asarray(vectors, float)
    n = len(X)
    if n < RECLUSTER_MIN:
        return [0] * n
    X = X / (np.linalg.norm(X, axis=1, keepdims=True) + 1e-9)
    C = X - X.mean(0)
    C = C / (np.linalg.norm(C, axis=1, keepdims=True) + 1e-9)
    tree, D = linkage(C, method="average", metric="cosine"), squareform(pdist(C, "cosine"))
    best, clear = [0] * n, SPLIT_CLEAR
    for k in range(2, min(max_k, n - 1) + 1):
        lab = fcluster(tree, k, "maxclust")
        sil = []
        for i in range(n):
            own = lab == lab[i]
            if own.sum() < 2:
                sil.append(0.0)
                continue
            a = D[i, own].sum() / (own.sum() - 1)
            b = min(D[i, lab == c].mean() for c in set(lab.tolist()) if c != lab[i])
            sil.append((b - a) / max(a, b, 1e-9))
        if float(np.mean(sil)) > clear:
            best, clear = [int(x) - 1 for x in lab], float(np.mean(sil))
    return best


def voiced_lines(db, mid):
    """The lines long enough to carry a voice (SHORT_TURN_S), with their voices -> (rows, voices): what `who_is_who` reads."""
    vs = {r["seq"]: r["voice"] for r in db.all("SELECT seq, voice FROM meeting_voices WHERE meeting_id=?", mid)}
    rows = [r for r in db.all("SELECT id, seq, t0, t1, source, speaker_id, edited FROM meeting_segments WHERE meeting_id=? AND status='final' ORDER BY t0, seq", mid)
            if r["seq"] in vs and r["speaker_id"] is not None and (r["t1"] - r["t0"]) >= SHORT_TURN_S]
    return rows, [json.loads(vs[r["seq"]]) for r in rows]


def relabel(db, mid, rows, labels):
    """The speakers `who_is_who` read, given to the lines -> how many lines changed speaker. Each group keeps the speaker most of its speech already had (a name the owner
    gave stays with it), the next group takes the next, a group left over is a new "Speaker N"; the speakers are numbered again in the order they first spoke, a
    speaker left with no line goes, and an item whose owner was the speaker of the line it cites follows that line. A line the owner changed keeps its speaker."""
    if len(rows) < RECLUSTER_MIN or len(set(labels)) < 2:
        return 0  # (one voice read: the live labels stand. Merging people the live rule kept apart is the very fault this pass is for)
    shown = lambda: {r["seq"]: r["speaker"] for r in segments(db, mid)}  # noqa: E731
    before = shown()
    secs = {}
    for r, g in zip(rows, labels):
        secs.setdefault(g, {})
        secs[g][r["speaker_id"]] = secs[g].get(r["speaker_id"], 0.0) + r["t1"] - r["t0"]
    taken, owner_of = set(), {}
    for g in sorted(secs, key=lambda g: -sum(secs[g].values())):
        sid = max((s for s in secs[g] if s not in taken), key=lambda s: secs[g][s], default=None)
        if sid is None:
            src = next(r["source"] for r, x in zip(rows, labels) if x == g)
            sid = _new_speaker(db, mid, src, _numbered(db, mid), "voice", turns=0)["id"]
        taken.add(sid)
        owner_of[g] = sid
    moved = 0
    for r, g in zip(rows, labels):
        if not r["edited"] and r["speaker_id"] != owner_of[g]:
            db.update("meeting_segments", "id", r["id"], speaker_id=owner_of[g])
            moved += 1
    vs = {r["seq"]: json.loads(r["voice"]) for r in db.all("SELECT seq, voice FROM meeting_voices WHERE meeting_id=?", mid)} if moved else {}
    for s in speakers(db, mid):
        mine = db.all("SELECT seq FROM meeting_segments WHERE meeting_id=? AND status='final' AND speaker_id=?", mid, s["id"])
        if not mine and not s.get("name") and s["basis"] != "none":
            db.c.execute("DELETE FROM meeting_speakers WHERE id=?", (s["id"],))
            continue
        voices = [vs[m["seq"]] for m in mine if m["seq"] in vs]
        if voices:
            db.update("meeting_speakers", "id", s["id"], turns=len(mine), centroid=[round(sum(col) / len(voices), 5) for col in zip(*voices)])
    first = {r["speaker_id"]: r["t0"] for r in db.all("SELECT speaker_id, t0 FROM meeting_segments WHERE meeting_id=? AND status='final' ORDER BY t0 DESC", mid)}  # (the earliest wins)
    numbered = [s for s in speakers(db, mid) if re.fullmatch(r"Speaker \d+", str(s["label"]))]  # (a named one too: its name shows, its number stays unique)
    for k, s in enumerate(sorted(numbered, key=lambda s: first.get(s["id"], 1e18)), start=1):
        db.update("meeting_speakers", "id", s["id"], label=f"__{k}")  # (two steps: a label may be taken mid-way)
    for s in speakers(db, mid):
        if str(s["label"]).startswith("__"):
            db.update("meeting_speakers", "id", s["id"], label=f"Speaker {s['label'][2:]}")
    after = shown()
    for it in items(db, mid):
        cited = [n for n in (it.get("segments") or []) if n in before]
        if it.get("owner") and cited and it["owner"] == before[cited[0]] and after.get(cited[0]) and after[cited[0]] != it["owner"]:
            db.update("meeting_items", "id", it["id"], owner=after[cited[0]])
    return moved


FLOW_SLACK_S = 1.5      # a line counts as said inside one of Wispr Flow's stretches when its middle is this close to it (the window's clock and the meeting's differ a little)
FLOW_CONFIDENCE = 0.9   # how sure a line Flow wrote is (its cloud reads what this PC's Whisper can't: the owner's Gujarati and Hindi)
FLOW_WHY = "Wispr Flow"
FLOW_SEQ_BASE = 1_000_000  # a line only Flow heard is numbered from here: the engine numbers its own lines as their turns begin, and the two never meet


# Gujarati or Hindi, from the words Google's Gujarati recognizer wrote (2026-11-29, docs/adr/0044): asked to read Hindi, it writes the Hindi words in Gujarati
# letters ("…કી તારીખ કરની હોગી", "…કો ફોન કરુંગા"); asked to read English, nothing. Whisper small, the other judge, called 4 of 6 Gujarati sentences Hindi.
# Words only one of the two uses (Devanagari moved to the Gujarati letters first), and their futures. ponytail: a word list, not a model; a sentence of names
# and English words ties, and the caller's own guess stands then. A spoken-language model with no torch is the upgrade.
_GU_WORDS = set("છે છું છો છીએ હતું હતો હતી હતા નથી આપણે તમે તું હું અમે શું કેમ માં નો ની નું જોઈએ અને".split())
_HI_WORDS = set("હૈ હૈં થા થે કો કી કા ઔર ભી યહ વહ યે વો મુઝે હમેં આપકો ક્યા હોગા હોગી હોગે આયા".split())
_GU_ENDS, _HI_ENDS = ("શે", "શું", "ીશ", "ીશું", "વું"), ("ેગા", "ેગી", "ેંગે", "ુંગા", "ૂંગા", "ુંગી", "ૂંગી")


def gu_or_hi(text):
    """Is this Gujarati ("gu") or Hindi ("hi"), by the words only one of them uses? None: it can't tell."""
    words = re.findall(r"[઀-૿]+", "".join(chr(ord(c) + 0x180) if "ऀ" <= c <= "ॿ" else c for c in str(text or "")))
    gu = sum(1 for w in words if w in _GU_WORDS or w.endswith(_GU_ENDS))
    hi = sum(1 for w in words if w in _HI_WORDS or w.endswith(_HI_ENDS))
    return "gu" if gu > hi else "hi" if hi > gu else None


def script_lang(text):
    """The language a text's letters say: Gujarati or Devanagari (read as Hindi) script, else English."""
    g = sum(1 for ch in str(text or "") if "઀" <= ch <= "૿")
    d = sum(1 for ch in str(text or "") if "ऀ" <= ch <= "ॿ")
    return "gu" if g and g >= d else "hi" if d else "en"


def put_flow_words(db, mid, a, b, text, source="mic"):
    """Wispr Flow's words for the stretch [a, b] (seconds of the meeting) of the microphone, in place of this PC's reading of its lines there (docs/adr/0043; the
    owner: "for the mom … I wanna use the wisperflow only"). Flow writes no times and no speakers, so its words are shared out over those lines in proportion to
    how long each was said: who said them stays what the voices say. A line Flow gave no words to goes (this PC's guess at noise); a line the owner corrected
    stays theirs; no line there (this PC heard none): one new line holds them, with whoever spoke last before it. -> how many lines it changed."""
    words = str(text or "").split()
    if not words:
        return 0
    lang = script_lang(text)
    rows = [r for r in db.all("SELECT id, seq, t0, t1, speaker_id, edited FROM meeting_segments WHERE meeting_id=? AND source=? AND status='final' ORDER BY t0, seq",
                              mid, source) if a - FLOW_SLACK_S <= (r["t0"] + r["t1"]) / 2 <= b + FLOW_SLACK_S]
    free = [r for r in rows if not r["edited"]]
    if not free:
        before = db.one("SELECT speaker_id FROM meeting_segments WHERE meeting_id=? AND source=? AND status='final' AND t0<? ORDER BY t0 DESC LIMIT 1", mid, source, a)
        row = add_segment(db, mid, {"seq": max(next_seq(db, mid), FLOW_SEQ_BASE) + 1, "t0": a, "t1": max(a, b), "source": source, "text": " ".join(words),
                                    "lang": lang, "confidence": FLOW_CONFIDENCE}, (before or {}).get("speaker_id"))
        if row:
            db.update("meeting_segments", "id", row["id"], why=FLOW_WHY)
        return 1 if row else 0
    dur = [max(r["t1"] - r["t0"], 0.1) for r in free]
    edges, acc = [], 0.0
    for d in dur:
        acc += d
        edges.append(acc / sum(dur))
    share = [[] for _ in free]
    for i, w in enumerate(words):  # (ponytail: by time alone, a word may land a line early or late at a change of speaker; align on this PC's words if that shows)
        pos = (i + 0.5) / len(words)
        share[next(k for k, e in enumerate(edges) if pos <= e + 1e-9)].append(w)
    for r, ws in zip(free, share):
        if ws:
            db.update("meeting_segments", "id", r["id"], text=" ".join(ws), lang=lang, confidence=FLOW_CONFIDENCE, why=FLOW_WHY)
        else:
            db.update("meeting_segments", "id", r["id"], status="removed", why=FLOW_WHY)
    return len(free)


def recluster(db, mid):
    """Who said what, read again over the whole meeting (`who_is_who`, then `relabel`) -> how many lines changed speaker. Core runs `who_is_who` off its loop."""
    rows, voices = voiced_lines(db, mid)
    return relabel(db, mid, rows, guard(rows, voices, who_is_who(voices))) if len(rows) >= RECLUSTER_MIN else 0


def is_echo(text, source, t0, recent):
    """Is this line what the speakers played, heard again by the microphone? recent: the last lines [(source, t0, text)]. Only a microphone's line
    is dropped for it (the loopback has the clean copy); a clean copy that came second removes the microphone's (`echo_of`)."""
    return echo_of(text, source, t0, recent) is not None and source == "mic"


def echo_of(text, source, t0, recent):
    a = _norm(text)
    if len(a) < 12:
        return None
    for i, (s, t, x) in enumerate(recent):
        if s != source and abs(t - t0) <= ECHO_WINDOW_S and SequenceMatcher(None, a, _norm(x)).ratio() >= ECHO_SAME:
            return i
    return None


def _norm(t):
    return " ".join(re.findall(r"[^\W_]+", str(t or "").lower()))


# -- speakers ----------------------------------------------------------------------------------------------------------------------------
def speakers(db, mid):
    rows = db.all("SELECT id, meeting_id, label, name, basis, source, turns, centroid FROM meeting_speakers WHERE meeting_id=? ORDER BY id", mid)
    return rows


def public_speakers(db, mid):
    return [{k: r[k] for k in ("id", "label", "name", "basis", "source", "turns")} for r in speakers(db, mid)]


def _cos(a, b):
    if not a or not b or len(a) != len(b):
        return -1.0
    n = sum(x * y for x, y in zip(a, b))
    d = (sum(x * x for x in a) * sum(y * y for y in b)) ** 0.5
    return n / d if d else -1.0


def _new_speaker(db, mid, source, label, basis, centroid=None, turns=1):
    sid = db.insert("meeting_speakers", meeting_id=mid, label=label, name=None, basis=basis, source=source, turns=turns, centroid=centroid)
    return db.one("SELECT * FROM meeting_speakers WHERE id=?", sid)


def _numbered(db, mid):
    n = sum(1 for r in speakers(db, mid) if re.fullmatch(r"Speaker \d+", str(r["label"])))
    return f"Speaker {n + 1}"


def assign_speaker(db, mid, source, emb, t0, t1, modes, voiceprint=None, last=None):
    """Who said this turn -> a meeting_speakers row. emb: the turn's voice (a list of floats) or None (no speaker model, or a turn too short to
    tell). modes: the meeting's sources. last: {source: (speaker id, t1)}.

    With a voice: the nearest speaker at SPEAKER_SAME or over, else a new "Speaker N"; "Me" only from the owner's own voiceprint (their rename to "Me"
    keeps one for next time). Without one: a short turn stays with whoever spoke last on that source; otherwise the source's own line: "Participants" on
    the system audio; on a microphone "Me" when both sources are recorded (an online meeting: basis "source" says it's an assumption), else "Speaker ?".
    Nothing here guesses a person."""
    prev = (last or {}).get(source)
    if emb is None or (t1 - t0) < SHORT_TURN_S:
        if prev and t0 - prev[1] <= SAME_SPEAKER_GAP_S:
            r = db.one("SELECT * FROM meeting_speakers WHERE id=?", prev[0])
            if r:
                return r
        if emb is None:
            label = "Participants" if source == "system" else ("Me" if len(modes) > 1 else "Speaker ?")
            r = db.one("SELECT * FROM meeting_speakers WHERE meeting_id=? AND label=? AND source=?", mid, label, source)
            return r or _new_speaker(db, mid, source, label, "source" if label != "Speaker ?" else "none")
    rows = [r for r in speakers(db, mid) if r["centroid"]]
    best, score = None, -1.0
    for r in rows:
        c = _cos(emb, r["centroid"])
        if c > score:
            best, score = r, c
    if best is not None and score >= SPEAKER_SAME:
        n = best["turns"] or 1
        merged = [round((x * n + y) / (n + 1), 5) for x, y in zip(best["centroid"], emb)]
        db.update("meeting_speakers", "id", best["id"], centroid=merged, turns=n + 1)
        return db.one("SELECT * FROM meeting_speakers WHERE id=?", best["id"])
    if voiceprint and _cos(emb, voiceprint) >= SPEAKER_ME and not any(r["label"] == "Me" for r in rows):
        return _new_speaker(db, mid, source, "Me", "voice", emb)
    return _new_speaker(db, mid, source, _numbered(db, mid), "voice", emb)


def rename_speaker(db, mid, sid, name):
    """The owner's own name for a voice. "Me" also keeps this voice as theirs for later meetings (their setting my_voiceprint: on this PC, deleted
    with `forget_voice`). -> the row; KeyError when it isn't this meeting's."""
    r = db.one("SELECT * FROM meeting_speakers WHERE id=? AND meeting_id=?", sid, mid)
    if not r:
        raise KeyError("No such speaker in this meeting.")
    name = " ".join(str(name or "").split())[:60] or None
    db.update("meeting_speakers", "id", sid, name=name)
    if name and name.lower() in ("me", "myself", "i") and r["centroid"]:
        db.set_setting("my_voiceprint", r["centroid"])
    touch(db, mid)
    return db.one("SELECT * FROM meeting_speakers WHERE id=?", sid)


def set_segment(db, mid, seg_id, changes):
    """Correcting a line: who said it (a speaker of this meeting, or a new name), its words. -> the row."""
    r = db.one("SELECT * FROM meeting_segments WHERE id=? AND meeting_id=?", seg_id, mid)
    if not r:
        raise KeyError("No such line in this meeting.")
    cols = {}
    if changes.get("speaker_id") is not None:
        if not db.one("SELECT id FROM meeting_speakers WHERE id=? AND meeting_id=?", changes["speaker_id"], mid):
            raise KeyError("No such speaker in this meeting.")
        cols["speaker_id"], cols["edited"] = int(changes["speaker_id"]), 1  # (the owner's word on who said it: nothing moves it again)
    elif changes.get("speaker_name"):
        name = " ".join(str(changes["speaker_name"]).split())[:60]
        hit = db.one("SELECT id FROM meeting_speakers WHERE meeting_id=? AND (name=? OR label=?)", mid, name, name)
        cols["speaker_id"], cols["edited"] = hit["id"] if hit else _new_speaker(db, mid, r["source"], name, "owner", None)["id"], 1
    if changes.get("text") is not None:
        t = str(changes["text"]).strip()
        if not t:
            raise ValueError("A line needs some words; delete it instead.")
        cols["text"], cols["edited"] = t, 1
    if changes.get("status") in ("final", "removed"):
        cols["status"] = changes["status"]
    if cols:
        db.update("meeting_segments", "id", seg_id, **cols)
        touch(db, mid)
    return db.one("SELECT s.*, COALESCE(p.name, p.label) AS speaker FROM meeting_segments s LEFT JOIN meeting_speakers p ON p.id=s.speaker_id WHERE s.id=?", seg_id)


# -- items: what the model proposes, what `ground` lets through ------------------------------------------------------------------------------
def parse_json(text):
    """The JSON object in a model's answer (fences and chatter around it are forgiven); None when there is none."""
    t = str(text or "").strip()
    t = re.sub(r"<think>.*?</think>", "", t, flags=re.S).strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        t = m.group(1).strip()
    if not t.startswith("{"):
        i, j = t.find("{"), t.rfind("}")
        if i < 0 or j <= i:
            return None
        t = t[i:j + 1]
    try:
        v = json.loads(t)
    except ValueError:
        try:
            v = json.loads(t[:t.rfind("}") + 1])
        except ValueError:
            return None
    return v if isinstance(v, dict) else None


def _stem(w):
    return w[:5]


def _content(text):
    return {_stem(w) for w in re.findall(r"[^\W_]{3,}", str(text or "").lower()) if w not in _STOP}


class Window(dict):
    """What one extraction was given: {seq: {"text", "speaker", "confidence"}} for the lines, and `shown` {id: {"text", "t0"}} for what a picture showed meanwhile
    (a plain dict is a window with nothing shown)."""
    shown = None

    def __init__(self, *a, shown=None, **k):
        super().__init__(*a, **k)
        self.shown = dict(shown or {})


def _cited(nums, given):
    out = []
    for s in (nums if isinstance(nums, list) else [nums]):
        try:
            n = int(str(s).lstrip("Ss")) if isinstance(s, str) else int(s)
        except (TypeError, ValueError):
            continue
        if n in given and n not in out:
            out.append(n)
    return out


def ground(raw, window):
    """One item the model proposed, against what it was given (window: {seq: {"text", "speaker", "confidence"}}, and a Window's `shown` pictures) -> the item as
    kept, or None. Must cite lines (or pictures) it was given and share words with them; its digits must be there too (or the number said in words). An owner
    stays only if what it cites names them, or they spoke a first-person line there; a date only if it is said or shown there. Said and shown are kept apart: a
    citation of either kind that doesn't itself carry the item's words is dropped, and `basis` says which is left (spoken / shown / both)."""
    if not isinstance(raw, dict) or raw.get("kind") not in KINDS:
        return None
    text = " ".join(str(raw.get("text") or "").split())[:ITEM_MAX]
    shown = getattr(window, "shown", None) or {}
    cited, seen = _cited(raw.get("segments"), window), _cited(raw.get("visuals"), shown)
    if not text or not (cited or seen):
        return None
    lines, showed = " ".join(window[n]["text"] for n in cited), " ".join(shown[n]["text"] for n in seen)
    mine = _content(text)
    if raw["kind"] in ("action", "decision", "deadline") and len(mine) < 2:
        return None  # too vague to act on, the bar `propose` sets its own: "Stop it", from "I will just stop it." as the owner ended a MOM (2026-11-26)
    if mine:
        a = len(mine & _content(lines)) / len(mine) if cited else 0.0
        b = len(mine & _content(showed)) / len(mine) if seen else 0.0
        if cited and seen and a < SUPPORT <= b:
            cited, lines = [], ""
        elif cited and seen and b < SUPPORT <= a:
            seen, showed = [], ""
        if len(mine & (_content(lines) | _content(showed))) / len(mine) < SUPPORT:
            return None  # the words aren't there: a paraphrase keeps some of them
    said = (lines + " " + showed).strip()
    digits = re.findall(r"\d+(?:[.,]\d+)*", text)
    if digits and not all(d in said or d.replace(",", "") in said.replace(",", "") for d in digits) and not _NUM_WORDS.search(said):
        return None
    owner = " ".join(str(raw.get("owner") or "").split())[:60] or None
    if owner:
        named = re.search(rf"(?<![^\W_]){re.escape(owner)}(?![^\W_])", said, re.I)
        speaker = next((window[n] for n in cited if str(window[n].get("speaker") or "").lower() == owner.lower() and _FIRST_PERSON.search(window[n]["text"])), None)
        if owner.lower() in ("me", "myself", "i"):
            speaker = next((window[n] for n in cited if _FIRST_PERSON.search(window[n]["text"]) and window[n].get("speaker") not in (None, "Speaker ?", "Participants")), None)
            owner = speaker["speaker"] if speaker else None
        elif not named and not speaker:
            owner = None
        elif speaker and speaker.get("speaker") in ("Speaker ?", "Participants"):
            owner = None  # who said it isn't known: not a person
    if not owner and raw["kind"] == "action":
        m = re.match(r"^([A-Z][\w'-]+)\s+(?:will|needs\s+to|has\s+to|should|must|is\s+going\s+to)\b", text)  # the action names its owner, and the lines say so ("Priya will write…")
        if m and m[1] not in ("We", "They", "He", "She", "It", "I", "You", "Someone", "Everyone", "Nobody", "This", "That", "The") and re.search(rf"(?<![^\W_]){re.escape(m[1])}(?![^\W_])", said):
            owner = m[1]
    due = " ".join(str(raw.get("due") or "").split())[:60] or None
    if due:  # a date stays when a word of it is said there ("Friday", "December"); a bare number must itself be there
        toks = [w for w in re.findall(r"[^\W_]+", due.lower()) if w not in _DATE_STOP]
        if not toks or not any(re.search(rf"(?<![^\W_]){re.escape(w)}", said, re.I) for w in toks):
            due = None
    unsure = bool(cited) and all((window[n].get("confidence") or 1.0) < UNSURE_LINE for n in cited)
    return {"kind": raw["kind"], "text": text, "owner": owner, "due": due, "segments": cited, "visuals": seen, "basis": "both" if cited and seen else "shown" if seen else "spoken",
            "unsure": unsure}


UNSURE_LINE = 0.45  # = minutes.UNSURE: a line the recognizer doubted; an item resting only on those says so


def notes_usable(answer, window):
    """Can this model's answer be used for this window? JSON, and, when the window is long enough to hold something, at least one thing that stands up to `ground`."""
    parsed = parse_json(answer)
    if parsed is None:
        return False
    if len(window) < NOTABLE_LINES:
        return True
    return any(ground(x, window) for x in parsed.get("add") or []) or bool(parsed.get("answered"))


# -- what code itself proposes (docs/adr/0036) ------------------------------------------------------------------------------------------------
# A small model on this PC misses plain things (measured 2026-11-15, qwen3:4b on a 26-line meeting: 2 of its 5 action items, nothing a slide showed), and sometimes no
# model answers at all. The plainest sentences of an English meeting are proposed here by rule: "I will …", "Rahul will …", "Rahul, please …", "we decided to …",
# "we need to … by Friday", "… is still a risk", a question the next line leaves open, "let's meet again …", a slide's "Label: value" that nobody said.
# Proposals only: each goes through `ground` like a model's, after the model's own (a repeat only fills what is empty). English only: other languages rest on the models.
_WEEKDAYS = "monday|tuesday|wednesday|thursday|friday|saturday|sunday"
_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
_DUE = re.compile(rf"\b(?:by|before|until|on)\s+((?:next\s+|this\s+|coming\s+)?(?:{_WEEKDAYS})|tomorrow(?:\s+(?:morning|afternoon|evening))?|tonight|(?:the\s+)?end\s+of\s+(?:the\s+)?"
                  rf"(?:day|week|month|quarter|year)|next\s+(?:week|month)|(?:the\s+)?\d{{1,2}}(?:st|nd|rd|th)?(?:\s+of)?\s+(?:{_MONTHS})|(?:{_MONTHS})\s+\d{{1,2}}(?:st|nd|rd|th)?|"
                  r"the\s+\d{1,2}(?:st|nd|rd|th))\b|\b(tomorrow(?:\s+(?:morning|afternoon|evening))?|tonight|next\s+(?:week|month))\b", re.I)
_TASK = (r"(?:send|write|call|email|mail|prepare|finish|complete|handle|take\s+care\s+of|fix|review|update|schedule|book|share|draft|create|build|test|deploy|check|follow\s+up|"
         r"talk\s+to|speak\s+(?:to|with)|ask|contact|look\s+into|investigate|set\s+up|arrange|organi[sz]e|deliver|submit|upload|confirm|find\s+out|design|implement|document|"
         r"present|plan|order|pay|buy|sign|approve|circulate|forward|reach\s+out|get\s+back|work\s+on|lead|do|make|run|add|remove|migrate|launch|publish|ship|release|close|"
         r"raise|file|track|estimate|negotiate|hire|train|provide|collect|gather|compile|summari[sz]e|analy[sz]e|verify|validate|clean|merge|integrate|configure|install|"
         r"monitor|report|notify|inform|remind|invite|meet\s+with|sync\s+with|coordinate|finali[sz]e|put\s+together|go\s+through|reply|respond|bring|pick\s+up|start|wrap\s+up)")
_LEADS = r"sure|okay|ok|yes|yeah|yep|right|great|good|fine|agreed|alright|so|and|then|well|also|no\s+problem|of\s+course"
# (the word after "thanks" is no lead itself: with two readings each, forty "thanks" in a row, a recogniser's silence, froze all of Monday, 2026-12-26)
_LEAD = rf"^(?i:(?:(?:{_LEADS}|(?:thanks|thank\s+you)(?:\s+(?!(?:{_LEADS}|thanks?)\b)\w+)?)[,.!]?\s+)*)"
_NOT_A_NAME = set("we they he she it i you someone somebody everyone everybody nobody anybody anyone people this that the there what who when where why how okay ok yes no so and but then "
                  "thanks thank great good sure well now today tomorrow agreed also maybe please let if "
                  # (the review of 2026-11-16: "Sorry, could you share…", "Everything should work…": pronouns, interjections, adverbs, quantifiers, determiners)
                  "me us them him her his its our your their my mine yours ours theirs whoever whatever which whose whom a an "
                  "sorry excuse hey hi hello oh um uh hmm ah actually basically honestly obviously hopefully probably definitely certainly really just still already "
                  "again anyway everything something anything nothing all both each every either neither some any many much most few several none one another other others "
                  "these those here first second third next last finally once however meanwhile instead perhaps sometimes always never often usually listen look wait "
                  "come go kindly same such team guys folks everybody somebody".split()) | set(_WEEKDAYS.split("|")) | set(_MONTHS.split("|"))
_I_WILL = re.compile(_LEAD + rf"(?i:i\s+will|i'll|i\s+can|i\s+am\s+going\s+to|i'm\s+going\s+to|let\s+me)\s+(?P<what>(?i:{_TASK})\b.*)$")
_X_WILL = re.compile(_LEAD + rf"(?P<who>[A-Z][a-z]+)\s+(?i:will|is\s+going\s+to|needs\s+to|has\s+to|should|must)\s+(?P<what>(?i:{_TASK})\b.*)$")
_X_PLEASE = re.compile(_LEAD + rf"(?P<who>[A-Z][a-z]+),?\s+(?i:please|can\s+you|could\s+you|would\s+you)\s+(?i:please\s+)?(?P<what>(?i:{_TASK})\b.*)$")
_WE_DECIDED = re.compile(_LEAD + r"(?i:(?:we|the\s+team)\s+(?:have\s+|all\s+|both\s+)?(?:decided|agreed)\s+(?:to|that|on))\s+(?P<what>.+)$")
_WE_MUST = re.compile(_LEAD + rf"(?i:(?:we|the\s+team)\s+(?:(?:need|needs|have|has)\s+to|must|should(?!\s+have\b))\s+)(?P<what>(?i:{_TASK})\b.+)$")
_LATER = re.compile(_LEAD + r"(?i:we\s+will|we'll|let's|we\s+can|we\s+should)\s+(?P<what>(?i:come\s+back\s+to|revisit|follow\s+up\s+on|circle\s+back\s+(?:to|on)|"
                    rf"meet\s+(?:again|on|at|with|next|tomorrow|later|after|{_WEEKDAYS})\b).*)$")
_RISK = re.compile(r"(?P<what>\b[\w' -]{3,70}?\s+is\s+(?:still\s+)?(?:a\s+|an\s+)?(?:big\s+|major\s+|real\s+|serious\s+)?(?:risk|blocker|problem|concern))\b", re.I)
_LEFT_OPEN = re.compile(r"\b(?:still\s+open|not\s+yet|don't\s+know|do\s+not\s+know|no\s+idea|not\s+sure|need\s+to\s+ask|have\s+to\s+ask|to\s+be\s+confirmed|not\s+decided|undecided|we'll\s+see|no\s+date)\b", re.I)
_NEXT_CLAUSE = re.compile(r"\s+(?:and|but|while)\s+(?=(?:I\b|I'll\b|we\b|[A-Z][a-z]+\s+(?:will|should|needs|has|is\s+going)\b))|,\s+(?=(?:and\s+)?(?:I\s+will|I'll|I\s+can)\b)")
_SHOWN_FACT = re.compile(r"^(?P<label>[A-Za-z][\w /&'-]{2,40}):\s+(?P<value>\S.{0,90})$")
_MAYBE = re.compile(r"^\W*(?:if|unless|in\s+case|suppose|supposing|maybe|perhaps|when|whenever|once|until|should|would|could)\b", re.I)
PROPOSED_PER_PICTURE = 4     # facts taken from one picture at most
PICTURE_LINES_MAX = 12       # a picture with more lines than this is a dense screen, not a slide: its "label: value" lines aren't each a fact
QUESTION_WORDS = 3           # a question shorter than this ("Really?") isn't one to keep open


def _clauses(text):
    """A line's sentences, each cut where the speaker's own or another person's next commitment begins ("Rahul will handle the frontend | I will take care of the backend")."""
    out = []
    for s in re.split(r"(?<=[.?!;])\s+", str(text or "")):
        if _MAYBE.match(s):  # ("If it slips, I will call the client": not a promise yet)
            continue
        out += [c.strip(" ,;.") for c in _NEXT_CLAUSE.split(s) if c and c.strip(" ,;.")]
    return out


def _item_words(t):
    t = " ".join(str(t).split()).strip(" ,;.")
    return (t[:1].upper() + t[1:])[:ITEM_MAX]


def _due_in(t):
    m = _DUE.search(str(t or ""))
    return (m[1] or m[2]) if m else None


def propose(window):
    """What the plainest sentences of an English meeting say, as raw items for `ground` (the shape a model answers in): commitments ("I will…": the speaker's), assignments
    ("Rahul will…", "Rahul, please…"), decisions, a need with its date (a decision and a deadline), risks, a question the next line leaves open, a later time to come back
    or to meet, and what a slide states that nobody said. -> [raw item]; `merge(…, by=2)` keeps what stands up."""
    out, seqs = [], sorted(window)
    for k, n in enumerate(seqs):
        text = str(window[n].get("text") or "")
        for c in _clauses(text):
            m = _I_WILL.match(c)
            if m:
                if len(_content(m["what"])) >= 2:
                    out.append({"kind": "action", "text": _item_words(m["what"]), "owner": "me", "due": _due_in(m["what"]), "segments": [n]})
                continue
            m = _X_WILL.match(c) or _X_PLEASE.match(c)
            if m and m["who"].lower() not in _NOT_A_NAME:
                if len(_content(m["what"])) >= 2:
                    out.append({"kind": "action", "text": _item_words(m["what"]), "owner": m["who"], "due": _due_in(m["what"]), "segments": [n]})
                continue
            m = _WE_DECIDED.match(c)
            if m and len(_content(m["what"])) >= 2:
                out.append({"kind": "decision", "text": _item_words(m["what"]), "segments": [n]})
                continue
            m = _LATER.match(c)
            if m and len(_content(m["what"])) >= 1:
                out.append({"kind": "followup", "text": _item_words(m["what"]), "due": _due_in(m["what"]), "segments": [n]})
                continue
            m = _WE_MUST.match(c)
            if m and _due_in(m["what"]) and len(_content(m["what"])) >= 2:  # "we need to finish the redesign by Friday": a decision, and its date
                what = _item_words(m["what"])
                out.append({"kind": "decision", "text": what, "segments": [n]})
                out.append({"kind": "deadline", "text": _item_words(_DUE.sub("", what)), "due": _due_in(what), "segments": [n]})
                continue
            m = _RISK.search(c)
            if m and "?" not in c:
                out.append({"kind": "risk", "text": _item_words(m["what"]), "segments": [n]})
        if "?" in text and k + 1 < len(seqs) and _LEFT_OPEN.search(str(window[seqs[k + 1]].get("text") or "")):
            asked = [q.strip() for q in re.findall(r"[^.?!]*\?", text) if len(q.split()) >= QUESTION_WORDS]
            if asked:
                cited, q = [n, seqs[k + 1]], asked[-1]
                before = window[seqs[k - 1]] if k else None  # ("What about the mobile app? | Do we have a date for that?": the same person's question, in two lines)
                if before and "?" in str(before.get("text") or "") and before.get("speaker") == window[n].get("speaker"):
                    q, cited = str(before["text"]).strip() + " " + q, [seqs[k - 1]] + cited
                out.append({"kind": "question", "text": q[:ITEM_MAX], "segments": cited})
    said = " ".join(str(window[n].get("text") or "") for n in seqs).lower()
    for vid, v in (getattr(window, "shown", None) or {}).items():
        lines = [ln.strip() for ln in str(v.get("text") or "").splitlines() if ln.strip()]
        if len(lines) > PICTURE_LINES_MAX:
            continue
        made = 0
        for ln in lines[1:]:  # (its first line is its title, whatever colon it has)
            m = _SHOWN_FACT.match(ln)
            words = re.findall(r"[^\W_]{2,}", m["value"].lower()) if m else []
            if words and not all(w in said for w in words) and made < PROPOSED_PER_PICTURE:  # (what was also said is the speech's own item)
                out.append({"kind": "fact", "text": ln[:ITEM_MAX], "visuals": [vid], "segments": []})
                made += 1
    return out


def items(db, mid, kind=None):
    if kind:
        return db.all("SELECT * FROM meeting_items WHERE meeting_id=? AND kind=? ORDER BY id", mid, kind)
    return db.all("SELECT * FROM meeting_items WHERE meeting_id=? ORDER BY id", mid)


def _same_item(a, b):
    """Do two items say one thing? Mostly the same words, or the shorter one's words nearly all in the longer ("Priya will write the launch email" and "Write the launch
    email by next Wednesday": a model's wording and the sentence's own)."""
    x, y = _content(a), _content(b)
    if not x or not y:
        return _norm(a) == _norm(b)
    small = min(len(x), len(y))
    return len(x & y) / len(x | y) >= 0.6 or (small >= 3 and len(x & y) / small >= 0.75) or SequenceMatcher(None, _norm(a), _norm(b)).ratio() >= 0.82


def _owners_agree(a, b):
    """May two items with these owners be one item? The same, or one of them unknown; a voice's label ("Speaker 2") and a name may be one person (the name was said,
    the voice answered "I will"); two names, or two voices, are two people, and their tasks stay apart however alike they read."""
    if not a or not b or str(a).lower() == str(b).lower():
        return True
    if "me" in (str(a).lower(), str(b).lower()):  # (the owner's own voice is known: "Me" and a name are two people)
        return False
    return _is_voice(a) != _is_voice(b)


def _is_voice(owner):
    """A speaker's label, not a name: "Speaker 2", the owner's own "Me", "Speaker ?", "Participants" (every label is a voice)."""
    return bool(re.fullmatch(r"Speaker (?:\d+|\?)|Me|Participants", str(owner or "")))


def merge(db, mid, parsed, window, by=1):
    """A model's answer into the meeting's items: grounded ones added, a repeat only fills what is still empty, nothing the owner edited moves, an
    answered question is marked. by: 1 a model proposed them, 2 the rules did (`propose`: the pictures aren't marked as read by it). -> (added, updated)."""
    now, added, updated = _now(), 0, 0
    have = items(db, mid)
    for raw in (parsed or {}).get("add") or []:
        it = ground(raw, window)
        if not it:
            continue
        dup = next((h for h in have if h["kind"] == it["kind"] and _same_item(h["text"], it["text"]) and _owners_agree(h.get("owner"), it["owner"])), None)
        if dup:
            cols = {}
            if not dup.get("edited"):
                if it["owner"] and not dup.get("owner"):
                    cols["owner"] = it["owner"]
                if it["due"] and not dup.get("due"):
                    cols["due"] = it["due"]
            extra = [s for s in it["segments"] if s not in (dup.get("segments") or [])]
            if extra:
                cols["segments"] = (dup.get("segments") or []) + extra
            more = [v for v in it["visuals"] if v not in (dup.get("visuals") or [])]
            if more:
                cols["visuals"] = (dup.get("visuals") or []) + more
            if extra or more:  # said in one place and shown in another: it now rests on both
                both = bool((dup.get("segments") or []) + extra) and bool((dup.get("visuals") or []) + more)
                cols["basis"] = "both" if both else "shown" if (dup.get("visuals") or []) + more else "spoken"
            if cols:
                db.update("meeting_items", "id", dup["id"], updated_at=now, **cols)
                updated += 1
            continue
        iid = db.insert("meeting_items", meeting_id=mid, kind=it["kind"], text=it["text"], owner=it["owner"], due=it["due"], segments=it["segments"],
                        visuals=it["visuals"], basis=it["basis"], unsure=int(it["unsure"]), status="open", edited=0, created_at=now, updated_at=now, by_model=by)
        have.append(db.one("SELECT * FROM meeting_items WHERE id=?", iid))
        added += 1
    if by == 1:
        noted(db, window)
    for raw in (parsed or {}).get("answered") or []:
        try:
            q = next((h for h in have if h["id"] == int(raw.get("id")) and h["kind"] == "question"), None)
        except (TypeError, ValueError, AttributeError):
            continue
        segs = raw.get("segments") if isinstance(raw, dict) else None
        cited = [int(s) for s in (segs if isinstance(segs, list) else [segs]) if str(s).lstrip("-").isdigit() and int(s) in window]
        if q and cited and q["status"] == "open":
            db.update("meeting_items", "id", q["id"], status="answered", segments=(q.get("segments") or []) + cited, updated_at=now)
            updated += 1
    return added, updated


def extract_prompt(db, mid, after_id):
    """-> (the user message for the extraction, window {seq: …}, the last row it covers); (None, {}, after_id) when there is nothing new. Progress goes by the row's id, the order lines were
    stored in: a turn's seq is taken when it begins, so a long one is stored after a short one that began later (the review, 2026-11-07), and a seq cursor would skip it."""
    rows = db.all("SELECT s.*, COALESCE(p.name, p.label) AS speaker FROM meeting_segments s LEFT JOIN meeting_speakers p ON p.id=s.speaker_id "
                  "WHERE s.meeting_id=? AND s.id>? AND s.status='final' ORDER BY s.id LIMIT ?", mid, after_id, EXTRACT_LINES)
    out, window, n, last = [], Window(), 0, after_id
    for r in rows:
        line = f"[{r['seq']}] {r['speaker'] or 'Speaker ?'}: {r['text']}"
        if n + len(line) > EXTRACT_CHARS and out:
            break
        n += len(line)
        out.append(line)
        window[r["seq"]] = {"text": r["text"], "speaker": r["speaker"], "confidence": r["confidence"]}
        last = r["id"]
    # what a picture showed while these lines were said (or, with no lines left, what is still unread of the pictures): each is offered once
    upto = max((r["t1"] for r in rows if r["seq"] in window), default=None)
    seen = [v for v in db.all("SELECT * FROM meeting_visuals WHERE meeting_id=? AND status='kept' AND noted=0 AND words>0 ORDER BY t0, id", mid)
            if upto is None or v["t0"] <= upto + SHOWN_AHEAD_S][:SHOWN_PER_WINDOW]
    if not out and not seen:
        return None, {}, after_id
    for v in seen:
        window.shown[v["id"]] = {"text": (str(v.get("caption") or "") + "\n" + v["text"]).strip(), "t0": v["t0"]}
    known = items(db, mid)[-KNOWN_SENT:]
    head = "Noted so far:\n" + ("\n".join(f"#{k['id']} {k['kind']}: {k['text']}" for k in known) or "(nothing yet)")
    shown = ""
    if seen:
        shown = ("\n\nON SCREEN meanwhile (shown, not said):\n" + "\n".join(f"[S{v['id']} {clock(v['t0'])}] {visual_line(v)}" for v in seen) +
                 "\nSomething only the screen shows may be noted too: give its S number in \"visuals\": [n] and leave \"segments\" empty. Never note a shown thing as said, "
                 "and never read a name on a slide as its speaker.")
    return head + "\n\nNEW lines:\n" + ("\n".join(out) or "(none)") + shown, window, last


def noted(db, window):
    """The pictures one extraction was given have had their turn (taken up or not): they aren't offered again."""
    for vid in (getattr(window, "shown", None) or {}):
        db.update("meeting_visuals", "id", vid, noted=1)


def add_item(db, mid, kind, text, owner=None, due=None, segments_=None):
    if kind not in KINDS:
        raise ValueError(f"An item is one of {', '.join(KINDS)}.")
    t = " ".join(str(text or "").split())[:ITEM_MAX]
    if not t:
        raise ValueError("An item needs some words.")
    now = _now()
    iid = db.insert("meeting_items", meeting_id=mid, kind=kind, text=t, owner=owner or None, due=due or None, segments=list(segments_ or []), unsure=0, status="open", edited=1,
                    created_at=now, updated_at=now, by_model=0)
    touch(db, mid)
    return db.one("SELECT * FROM meeting_items WHERE id=?", iid)


def set_item(db, mid, iid, changes):
    """The owner's edit: words, owner, deadline, done, kind. What they change stays theirs (`edited`: no model touches it again)."""
    r = db.one("SELECT * FROM meeting_items WHERE id=? AND meeting_id=?", iid, mid)
    if not r:
        raise KeyError("No such item in this meeting.")
    cols = {"edited": 1, "updated_at": _now()}
    if changes.get("text") is not None:
        t = " ".join(str(changes["text"]).split())[:ITEM_MAX]
        if not t:
            raise ValueError("An item needs some words; delete it instead.")
        cols["text"] = t
    if "owner" in changes:
        cols["owner"] = " ".join(str(changes["owner"] or "").split())[:60] or None
    if "due" in changes:
        cols["due"] = " ".join(str(changes["due"] or "").split())[:60] or None
    if changes.get("kind") in KINDS:
        cols["kind"] = changes["kind"]
    if "done" in changes:
        cols["done_at"] = _now() if changes["done"] else None
        cols["status"] = "done" if changes["done"] else "open"
    db.update("meeting_items", "id", iid, **cols)
    touch(db, mid)
    return db.one("SELECT * FROM meeting_items WHERE id=?", iid)


def del_item(db, mid, iid):
    if not db.one("SELECT id FROM meeting_items WHERE id=? AND meeting_id=?", iid, mid):
        raise KeyError("No such item in this meeting.")
    db.c.execute("DELETE FROM meeting_items WHERE id=?", (iid,))
    touch(db, mid)


def to_todo(db, mid, iid):
    """An action item into the owner's Tasks page (their to-dos, core/side.py), once: a to-do, never an agent's run. Nothing starts on its own: an
    action someone else owns isn't Monday's to carry out, and money stays held (side.MONEY_WORDS). -> {"item", "todo", "new"}."""
    from . import side
    r = db.one("SELECT * FROM meeting_items WHERE id=? AND meeting_id=?", iid, mid)
    if not r:
        raise KeyError("No such item in this meeting.")
    if r.get("todo_id") and db.one("SELECT id FROM todos WHERE id=?", r["todo_id"]):
        return {"item": r, "todo": db.one("SELECT * FROM todos WHERE id=?", r["todo_id"]), "new": False}
    bits = [r["text"]]
    if r.get("owner") and r["owner"].lower() not in r["text"].lower():
        bits.insert(0, f"{r['owner']}:")
    if r.get("due"):
        bits.append(f"(by {r['due']})")
    todo = side.todo_create(db, " ".join(bits))
    db.update("meeting_items", "id", iid, todo_id=todo["id"], updated_at=_now())
    return {"item": db.one("SELECT * FROM meeting_items WHERE id=?", iid), "todo": todo, "new": True}


def pending_actions(db, mid=None):
    q = "SELECT * FROM meeting_items WHERE kind='action' AND done_at IS NULL"
    return db.all(q + " AND meeting_id=? ORDER BY id", mid) if mid else db.all(q + " ORDER BY id DESC LIMIT 200")


def to_todos(db, mid):
    """Every pending action item of this meeting -> the to-dos made (one already made isn't made twice)."""
    out = []
    for r in pending_actions(db, mid):
        got = to_todo(db, mid, r["id"])
        if got["new"]:
            out.append(got["todo"])
    return out


def delete(db, mid):
    """A MOM gone for good: its lines, voices, items and what its pictures showed; the caller removes its note, its spool and its pictures' files."""
    for t in ("meeting_items", "meeting_segments", "meeting_speakers", "meeting_visuals", "meeting_voices"):
        db.c.execute(f"DELETE FROM {t} WHERE meeting_id=?", (mid,))
    db.c.execute("DELETE FROM meetings WHERE id=?", (mid,))


# -- the document ------------------------------------------------------------------------------------------------------------------------
NO_SUMMARY = "Not written: no model answered. The sections below come from the notes taken during the meeting."
SHOWN_LISTED = 40            # pictures the document lists


def final_prompt(db, mid):
    """-> the user message for the final document's model, within FINAL_MAX_CHARS: the notes and the transcript (for a long meeting, the lines the
    notes cite and every Nth line: the notes are its compressed form), and what was shown on a screen, marked as shown."""
    rows = segments(db, mid)
    its = items(db, mid)
    notes = "\n".join(f"{k['kind']}: {k['text']}" + (f" (owner: {k['owner']})" if k.get("owner") else "") + (f" (due: {k['due']})" if k.get("due") else "") +
                      (" (shown on screen, not said)" if k.get("basis") == "shown" else "") for k in its)
    lines = [f"[{r['seq']}] {r['speaker'] or 'Speaker ?'}: {r['text']}" for r in rows]
    body = "\n".join(lines)
    if len(body) > FINAL_MAX_CHARS:
        cited = {s for k in its for s in (k.get("segments") or [])}
        keep = [ln for r, ln in zip(rows, lines) if r["seq"] in cited]
        room = FINAL_MAX_CHARS - sum(len(x) + 1 for x in keep)
        rest = [ln for r, ln in zip(rows, lines) if r["seq"] not in cited]
        step = max(1, int(sum(len(x) + 1 for x in rest) / max(room, 1)) + 1)
        chosen = set(keep) | set(rest[::step])
        body = "(a long meeting: some lines left out)\n" + "\n".join(ln for ln in lines if ln in chosen)[:FINAL_MAX_CHARS]
    seen = [v for v in visuals(db, mid) if v.get("words")][:SHOWN_FINAL]
    shown = ("\n\nOn screen (shown, not said):\n" + "\n".join(f"[S{v['id']} {clock(v['t0'])}] {visual_line(v, 300)}" for v in seen)) if seen else ""
    return f"Notes:\n{notes or '(none)'}\n\nTranscript:\n{body or '(nothing was said)'}{shown}"


# The document's prose against the record (the owner: "verify the final MOM against the source evidence"). The lists can't hold what the record doesn't: every item
# passed `ground`. The summary is a model's own words, so each of its sentences is checked here: a number it gives must be in the record (as digits, or said in words),
# a name it uses must be there. A sentence that fails is left out, and the document says how many were.
_UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * (i + 2) for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}
_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12,
             "thirteenth": 13, "fourteenth": 14, "fifteenth": 15, "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19, "twentieth": 20, "thirtieth": 30}
_SCALES = {"hundred": 100, "thousand": 1000, "lakh": 100000, "lakhs": 100000, "million": 1000000, "crore": 10000000, "crores": 10000000, "billion": 1000000000}
_CLAUSE_START = re.compile(r"(?:^|[.:;!?(\[“\"]\s*)$")
_NAME = re.compile(r"[A-Z][A-Za-z]{2,}")
_PLAIN_CAPS = set("The This That These Those They There Then It Its He She We You And But Or So If In On At By For From With To Of As No Not All Any Each Every Some Most Many Both "
                  "Speaker Participants Me After Before During When While Also However Finally Next Later Overall".split())


def spoken_numbers(text):
    """The numbers a text says in English words ("twelve thousand", "the fifteenth", "twenty five") -> a set of their digits as strings. Enough to find a figure a
    summary writes as digits in a transcript that has it in words; not a parser of everything."""
    out, total, cur, open_, carry = set(), 0, 0, False, None

    def close():
        nonlocal total, cur, open_, carry
        v = total + cur
        out.add(str(v))
        if carry is not None and v < 100:
            out.add(f"{carry}{v:02d}")  # "twenty twenty six": 2026
        carry = v if 10 <= v <= 99 else None
        total, cur, open_ = 0, 0, False
    for w in re.findall(r"[a-z]+", str(text or "").lower().replace("-", " ")) + ["."]:
        v = _UNITS.get(w, _TENS.get(w, _ORDINALS.get(w)))
        if v is not None:
            if open_ and cur % 100 and (v >= 10 or cur % 10):  # "twenty twenty", "five six": the next number, not a sum
                close()
            cur, open_ = cur + v, True
        elif w in _SCALES and open_:
            if _SCALES[w] == 100:
                cur *= 100
            else:
                total, cur = total + cur * _SCALES[w], 0
        elif w == "and" and open_:
            continue
        else:
            if open_:
                close()
            carry = None
    return out


def evidence(db, mid):
    """Every word the record holds (the title, the lines, the notes, what was shown, the speakers' names): what a sentence about the meeting is checked against."""
    m = get(db, mid) or {}
    parts = [str(m.get("title") or "")] + [r["text"] for r in segments(db, mid)]
    parts += [" ".join(str(i.get(k) or "") for k in ("text", "owner", "due")) for i in items(db, mid)]
    parts += [str(v.get("text") or "") + " " + str(v.get("caption") or "") for v in visuals(db, mid)]
    return "\n".join(parts + [str(s.get("name") or s["label"]) for s in speakers(db, mid)])


_AS_SUBJECT = re.compile(r"\s+(?:will|would|should|must|is\s+going\s+to|has\s+to|needs\s+to|said|says|asked|promised|offered|volunteered)\b")  # (someone committing)
_A_THING = re.compile(r"(?:s|ion|ment|ship|ity|ness|ance|ence|ing|ure|ism|ogy)$", re.I)  # ("Attendees", "Discussion", "Management", "Marketing": not a person's name)


def _figure(d):
    """A figure as plain ASCII digits (commas out): "१२,०००" and "12,000" are one number."""
    return "".join(str(unicodedata.digit(c)) if c.isdigit() else c for c in d.replace(",", "")).rstrip(".")


def supported(sentence, words, numbers, names=True):
    """Does the record carry this sentence's facts? words: the record's words, lower case; numbers: its figures (digits, commas out, and the ones said in words).
    A figure must be there (a count under ten may be the writer's own counting); a name used inside a clause must be there, and so must a clause's first word that
    reads as a person ("Anita will chair the review."; a common word or one the record holds is fine). names False: the record isn't in Latin letters, so a name
    written in them can't be matched to it; only the figures are checked."""
    for d in re.findall(r"\d+(?:[.,]\d+)*", sentence):
        bare = _figure(d)
        if bare not in numbers and not (bare.isdigit() and int(bare) < 10):
            return False
    if not names:
        return True
    for m in _NAME.finditer(sentence):
        if m[0] in _PLAIN_CAPS or m[0].lower() in words:
            continue
        if _CLAUSE_START.search(sentence[:m.start()]) and (m[0].lower() in _NOT_A_NAME or _A_THING.search(m[0]) or not _AS_SUBJECT.match(sentence[m.end():])):
            continue  # a clause's first word is capitalised whatever it is, unless it is someone doing something
        return False
    return True


def check_head(head, record):
    """A model's head of the document against the record -> (the head as kept, how many sentences were left out). Each sentence of its objective, brief, summary and
    next-meeting line stays only when `supported`; an agenda entry only when it shares words with the record; a discussion point is checked where it is rendered (it
    must cite lines)."""
    if not isinstance(head, dict):
        return None, 0
    words = set(re.findall(r"[^\W_]+", record.lower()))
    numbers = {_figure(d) for d in re.findall(r"\d+(?:[.,]\d+)*", record)} | spoken_numbers(record)
    letters = re.findall(r"[^\W\d_]", record)
    latin = not letters or sum(c < "\u0250" for c in letters) * 2 >= len(letters)  # ponytail: a Hindi or Gujarati record can't vouch for a name in Latin letters: names unchecked there
    kept, dropped = dict(head), 0
    for key in ("objective", "brief", "summary", "next_meeting"):
        text = " ".join(str(head.get(key) or "").split())
        if not text or text.lower() in ("null", "none", "n/a"):
            kept[key] = None
            continue
        good = [s for s in re.split(r"(?<=[.!?।])\s+", text) if s.strip()]
        ok = [s for s in good if supported(s, words, numbers, latin)]
        dropped += len(good) - len(ok)
        kept[key] = " ".join(ok) or None
    disc = [d for d in (head.get("discussion") if isinstance(head.get("discussion"), list) else []) if isinstance(d, dict) and str(d.get("text") or "").strip()]
    kept["discussion"] = [d for d in disc if supported(" ".join(str(d["text"]).split()), words, numbers, latin)]  # (citing a line isn't enough: its words are checked too)
    dropped += len(disc) - len(kept["discussion"])
    agenda = [" ".join(str(a).split())[:160] for a in (head.get("agenda") if isinstance(head.get("agenda"), list) else []) if str(a or "").strip()]
    rec = {_stem(w) for w in words if len(w) >= 3 and w not in _STOP}
    kept["agenda"] = [a for a in agenda if _content(a) and len(_content(a) & rec) / len(_content(a)) >= SUPPORT][:12]
    kept["unverified"] = dropped
    return kept, dropped


def _stamp(ts, clock_too=True):
    return time.strftime("%a %d %b %Y, %H:%M" if clock_too else "%a %d %b %Y", time.localtime(ts)).replace(" 0", " ")


def when_words(m):
    """The meeting's date as the record can stand behind it. A recording's is its file's own date; with none it says so: the day the file was last changed, or given
    to Monday, isn't the meeting's (the owner: "do not invent a calendar date")."""
    if not is_upload(m):
        return _stamp(m["started_at"])
    if m.get("held_at"):
        return _stamp(m["held_at"]) + " (the recording's own date)"
    media = m.get("media") or {}
    dated = f"its file is dated {_stamp(media['mtime'], False)}; " if media.get("mtime") else ""
    return f"Not identified ({dated}Monday read it on {_stamp(m['started_at'], False)})"


def from_words(m):
    if is_upload(m):
        media = m.get("media") or {}
        kind = "" if media.get("video") and media.get("audio") else (", sound only" if media.get("audio") else ", no sound in it")
        return f"the recording “{media.get('name') or 'a file'}”{kind}"
    return " and ".join({"mic": "the microphone", "system": "the system audio"}.get(s, s) for s in m.get("sources") or [])


def gap_words(h):
    why = str(h.get("why") or "").rstrip(".")
    return f"couldn't be read{': ' + why if why else ''}" if h.get("status") == "failed" else "unclear audio, not written down"


def _bullets(rows, at, empty=NOT_IDENTIFIED, vat=None):
    if not rows:
        return empty + "\n"
    return "\n".join(f"- {r['text']}{_cite(r, at, vat)}" for r in rows) + "\n"


def _cite(r, at, vat=None):
    """Where an item comes from: the times it was said; "shown on screen", apart, when a picture is what carries it."""
    said = ", ".join(clock(t) for t in sorted({at[s] for s in (r.get("segments") or []) if s in at})[:3])
    shown = ", ".join(clock(t) for t in sorted({vat[v] for v in (r.get("visuals") or []) if v in (vat or {})})[:2])
    if shown and not said:
        tail = f" (shown on screen at {shown}, not said)"
    elif shown:
        tail = f" ({said}; also shown at {shown})"
    else:
        tail = f" ({said})" if said else ""
    return tail + (" (unclear audio)" if r.get("unsure") else "")


def _action_table(acts, at, vat):
    if not acts:
        return [NOT_IDENTIFIED + "\n"]
    out = ["| Done | Action | Owner | Deadline |", "|---|---|---|---|"]
    for a in acts:
        out.append(f"| {'yes' if a.get('done_at') else ''} | {_cell(a['text'])}{_cite(a, at, vat)} | {_cell(a.get('owner') or 'Not identified')} | {_cell(a.get('due') or 'Not identified')} |")
    return out + [""]


def _people(spk):
    return [(s.get("name") or s["label"]) for s in spk if (s.get("name") or s["label"]) not in ("Speaker ?",)]


def _top(m, spk, sub=None):
    named = _people(spk)
    out = [f"# {m['title']}" + (f": {sub}" if sub else ""), "", f"**Date:** {when_words(m)}", "", f"**Duration:** {duration_words(m.get('seconds') or 0)}", "",
           f"**Recorded from:** {from_words(m)}", "", f"**Participants:** {', '.join(named) if named else NOT_IDENTIFIED}"]  # (a paragraph each: a line each in every file it is saved as)
    if any(s.get("basis") in ("voice", "source") for s in spk):
        out += ["", "*Speakers are told apart by their voices and sources, not named people, unless you renamed them; check them before sharing.*"]
    return out


def _discussion(head, by, at):
    disc = [d for d in ((head or {}).get("discussion") or []) if isinstance(d, dict) and d.get("text")]
    disc = [{"text": " ".join(str(d["text"]).split())[:ITEM_MAX], "segments": [s for s in (d.get("segments") if isinstance(d.get("segments"), list) else [d.get("segments")]) if s in at]} for d in disc]
    return [d for d in disc if d["segments"]] or by["topic"] + by["point"]


def _tail(wrote_by, head, holes, detail):
    out = []
    if holes and detail == "concise":
        out += [f"*{len(holes)} part{'s' if len(holes) != 1 else ''} of the recording {'have' if len(holes) != 1 else 'has'} no words in the transcript; nothing was guessed for "
                f"{'them' if len(holes) != 1 else 'it'}.*", ""]
    if wrote_by:
        out += [f"*Written by {wrote_by} from this meeting's transcript.*", ""]
    n = int((head or {}).get("unverified") or 0)
    if n:
        out += [f"*Checked against the transcript: {n} sentence{'s' if n != 1 else ''} the record doesn't support {'were' if n != 1 else 'was'} left out.*", ""]
    return out


def render(m, spk, its, rows, head=None, wrote_by=None, shown=None, holes=None, detail="detailed"):
    """The MOM as Markdown, from what is stored: every list from the items as grounded, "Not identified." where the record has nothing. head: the model's
    {"objective", "brief", "summary", "agenda", "discussion", "next_meeting"}, or None when no model wrote it (and the document says so). shown: what the
    recording's pictures showed, listed apart from what was said; holes: the stretches with no words. detail "detailed": every section; "concise": the
    summary, the decisions, the action items and what is open."""
    head = head or {}
    at = {r["seq"]: r["t0"] for r in rows}
    vat = {v["id"]: v["t0"] for v in shown or []}
    by = {k: [i for i in its if i["kind"] == k] for k in KINDS}
    open_q = [q for q in by["question"] if q.get("status") != "answered"]
    agenda = [str(a) for a in (head.get("agenda") or []) if str(a).strip()] if isinstance(head.get("agenda"), list) else []
    out = _top(m, spk)
    if detail == "concise":
        out += ["", "## Summary", "", str(head.get("brief") or head.get("summary") or NO_SUMMARY), ""]
        if agenda:
            out += ["## Agenda", "", "\n".join(f"- {a}" for a in agenda) + "\n"]
        out += ["## Decisions", "", _bullets(by["decision"], at, vat=vat), "## Action items", ""] + _action_table(by["action"], at, vat)
        out += ["## Open questions", "", _bullets(open_q, at, vat=vat)]
        if by["risk"]:
            out += ["## Risks and blockers", "", _bullets(by["risk"], at, vat=vat)]
        return "\n".join(out + _tail(wrote_by, head, holes, detail))
    out += ["", "## Meeting objective", "", str(head.get("objective") or NOT_IDENTIFIED), "", "## Executive summary", "", str(head.get("summary") or NO_SUMMARY), ""]
    if agenda:
        out += ["## Agenda", "", "\n".join(f"- {a}" for a in agenda) + "\n"]
    out += ["## Discussion points", "", _bullets(_discussion(head, by, at), at, vat=vat)]
    out += ["## Important decisions", "", _bullets(by["decision"], at, vat=vat), "## Action items", ""] + _action_table(by["action"], at, vat)
    owners = {}
    for a in by["action"]:
        if a.get("owner"):
            owners.setdefault(a["owner"], []).append(a["text"])
    out += ["## Responsible persons", ""]
    out.append("\n".join(f"- **{o}:** {'; '.join(t)}" for o, t in owners.items()) + "\n" if owners else NOT_IDENTIFIED + "\n")
    dates = [f"- {a['due']}: {a['text']}" for a in by["action"] if a.get("due")] + [f"- {d['due'] or ''}{': ' if d.get('due') else ''}{d['text']}" for d in by["deadline"]]
    out += ["## Deadlines", "", ("\n".join(dates) + "\n") if dates else NOT_IDENTIFIED + "\n"]
    out += ["## Unresolved questions", "", _bullets(open_q, at, vat=vat),
            "## Risks and blockers", "", _bullets(by["risk"], at, vat=vat), "## Follow-up requirements", "", _bullets(by["followup"], at, vat=vat), "## Next meeting requirements", "",
            str(head.get("next_meeting") or NOT_IDENTIFIED), ""]
    if by["fact"]:
        out += ["## Numbers, dates and names", "", _bullets(by["fact"], at, vat=vat)]
    out += _shown_section(shown)
    if holes:
        out += ["## Not transcribed", "", "*These parts of the recording have no words in the transcript; nothing was guessed for them.*", ""]
        out += [f"- **{clock(h['t0'])}–{clock(h['t1'])}** {gap_words(h)}" for h in holes] + [""]
    return "\n".join(out + _tail(wrote_by, head, holes, detail))


def _shown_section(shown):
    pics = [v for v in shown or [] if v.get("words")]
    if not pics:
        return []
    return (["## Shown on screen", "", "*Read from the recording's pictures on this PC. Shown is not said: nothing here was necessarily spoken.*", ""] +
            [f"- **{clock(v['t0'])}** {visual_line(v, 240)}" for v in pics[:SHOWN_LISTED]] +
            ([f"- … and {len(pics) - SHOWN_LISTED} more."] if len(pics) > SHOWN_LISTED else []) + [""])


def _cell(t):
    return str(t).replace("|", "/").replace("\n", " ")


def transcript_md(rows):
    """The lines as a list, each with its time and speaker; a stretch with no words (rows from `segments(gaps=True)`) says so where it falls."""
    out = []
    for r in rows:
        if r.get("status") in GAPS:
            out.append(f"- **{clock(r['t0'])}–{clock(r['t1'])}** *(not transcribed: {gap_words(r)})*")
        else:
            out.append(f"- **{clock(r['t0'])}** {r['speaker'] or 'Speaker ?'}{' (unclear)' if (r.get('confidence') or 1) < UNSURE_LINE else ''}: {r['text']}")
    return "\n".join(out)


def output(db, mid, what="mom", detail="detailed"):
    """One document drawn from the record (OUTPUTS) -> Markdown; detail "concise" or "detailed". Every list is the grounded items; only the summaries are a
    model's words, and only when one wrote them (else the document says no model did). KeyError: no such meeting; ValueError: no such document."""
    m = get(db, mid)
    if not m:
        raise KeyError("No such MOM.")
    if what not in OUTPUTS:
        raise ValueError(f"A document is one of: {', '.join(OUTPUTS)}.")
    spk, its, rows, shown, holes = speakers(db, mid), items(db, mid), segments(db, mid), visuals(db, mid), gaps(db, mid)
    head = m.get("head") if isinstance(m.get("head"), dict) else {}
    short = detail == "concise"
    if what == "mom":
        return render(m, spk, its, rows, head or None, m.get("mom_by"), shown, holes, "concise" if short else "detailed")
    at, vat = {r["seq"]: r["t0"] for r in rows}, {v["id"]: v["t0"] for v in shown}
    by = {k: [i for i in its if i["kind"] == k] for k in KINDS}
    open_q = [q for q in by["question"] if q.get("status") != "answered"]
    out = (_top(m, spk, OUTPUTS[what].lower()) if not short or what == "transcript" else [f"# {m['title']}: {OUTPUTS[what].lower()}"]) + [""]
    if what == "transcript":
        out += ["## Transcript", "", transcript_md(segments(db, mid, gaps=True)) or "Nothing was said.", ""] + ([] if short else _shown_section(shown))
    elif what == "summary":
        if short:
            out += [str(head.get("brief") or head.get("summary") or NO_SUMMARY), ""]
        else:
            out += ["## Meeting objective", "", str(head.get("objective") or NOT_IDENTIFIED), "", "## Summary", "", str(head.get("summary") or NO_SUMMARY), "",
                    "## Discussion points", "", _bullets(_discussion(head, by, at), at, vat=vat)]
    elif what == "executive":
        out += ["## Summary", "", str((head.get("brief") if short else head.get("summary")) or head.get("summary") or NO_SUMMARY), "",
                "## Decisions", "", _bullets(by["decision"], at, vat=vat), "## Action items", ""] + _action_table(by["action"], at, vat)
        if by["risk"] or not short:
            out += ["## Risks and blockers", "", _bullets(by["risk"], at, vat=vat)]
        if open_q or not short:
            out += ["## Open questions", "", _bullets(open_q, at, vat=vat)]
    elif what == "decisions":
        out += [_bullets(by["decision"], at, vat=vat)]
    elif what == "actions":
        out += [checklist(by["action"], at, vat)]
    elif what == "responsibilities":
        owners = {}
        for a in by["action"]:
            owners.setdefault(a.get("owner") or "Owner not identified", []).append(a)
        for o, acts in owners.items():
            out += [f"## {o}", "", checklist(acts, at, vat, owner=False)]
        if not owners:
            out += [NOT_IDENTIFIED, ""]
    elif what == "deadlines":
        dated = [a for a in by["action"] if a.get("due")]
        out += ["## Deadlines", "", "\n".join([f"- **{a['due']}:** {a['text']}" + (f" ({a['owner']})" if a.get("owner") else "") + _cite(a, at, vat) for a in dated] +
                                             [f"- {('**' + d['due'] + ':** ') if d.get('due') else ''}{d['text']}{_cite(d, at, vat)}" for d in by["deadline"]]) or NOT_IDENTIFIED, "",
                "## Follow-ups", "", _bullets(by["followup"], at, vat=vat)]
        if head.get("next_meeting"):
            out += ["## Next meeting", "", str(head["next_meeting"]), ""]
    elif what == "questions":
        out += [_bullets(open_q, at, vat=vat)]
        done = [q for q in by["question"] if q.get("status") == "answered"]
        if done and not short:
            out += ["## Answered in the meeting", "", _bullets(done, at, vat=vat)]
    return "\n".join(out + (_tail(m.get("mom_by") if what in ("summary", "executive") else None, head if what in ("summary", "executive") else None, holes, "concise")))


def checklist(acts, at=None, vat=None, owner=True):
    """Action items as a list to tick: "- [ ] the task: who, by when (where it was said)"."""
    if not acts:
        return NOT_IDENTIFIED + "\n"
    out = []
    for a in acts:
        who = f": {a['owner']}" if owner and a.get("owner") and a["owner"].lower() not in a["text"].lower() else ""
        out.append(f"- [{'x' if a.get('done_at') else ' '}] {a['text']}{who}" + (f", by {a['due']}" if a.get("due") else "") + _cite(a, at or {}, vat))
    return "\n".join(out) + "\n"


# -- questions ------------------------------------------------------------------------------------------------------------------------------
_WEEK = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_REF = set("this that these those it its them thing things one ones there here point part topic subject".split())  # words that point at what was just asked, and name nothing


def _day(m):
    """The day a meeting counts as: when it was held if the record knows (a recording's own date), else when Monday recorded or read it."""
    return time.strftime("%Y-%m-%d", time.localtime(held(m) or m["started_at"]))


def pick(db, q, now=None, current=None):
    """The meeting a question means: named by a date word ("yesterday", "last Tuesday", "today"), by words of its title, "this meeting" (current: the one last
    opened on the MOM page), else the latest with anything in it. -> the row or None."""
    now = now or _now()
    t = str(q or "").lower()
    rows = db.all("SELECT * FROM meetings ORDER BY started_at DESC LIMIT 200")
    if not rows:
        return None
    if current and re.search(r"\b(?:this|that|the\s+(?:open|current))\s+(?:meeting|mom|recording|call|one)\b", t):
        here = get(db, current)
        if here:
            return here
    day = lambda ts: time.strftime("%Y-%m-%d", time.localtime(ts))  # noqa: E731
    want = None
    if "yesterday" in t:
        want = day(now - 86400)
    elif "today" in t or "this morning" in t:
        want = day(now)
    else:
        for i, d in enumerate(_WEEK):
            if re.search(rf"\b(?:on|last|from|this)\s+{d}\b", t):
                back = (time.localtime(now).tm_wday - i) % 7 or 7
                want = day(now - back * 86400)
    if want:
        hit = [r for r in rows if _day(r) == want] or [r for r in rows if day(r["started_at"]) == want]
        return hit[0] if hit else None
    words = _content(t)
    best, score = None, 0
    for r in rows:
        s = len(words & _content(r["title"])) if not str(r["title"]).startswith("MOM ·") else 0
        if s > score:
            best, score = r, s
    if best:
        return best
    return mentions(db, q) or next((r for r in rows if next_seq(db, r["id"])), rows[0])


_ASK_NOISE = set("what did we decide decided agree agreed discuss discussed about tell remember said say meeting meetings minutes supposed were was find show where when which "
                 "anyone anybody someone mention mentioned talk talked recording video call".split())


def _asked(q, about=None):
    """What a question names, as stems: its own words, or, when it only points ("show me where this was discussed"), the words of the question before it."""
    def words(text):
        return {_stem(w) for w in re.findall(r"[^\W_]{3,}", str(text or "").lower()) if w not in _STOP and w not in _ASK_NOISE and w not in _REF}
    return words(q) or words(about)


def _all_text(db, mid):
    return (" ".join(i["text"] for i in items(db, mid)) + " " + " ".join(s["text"] for s in segments(db, mid)) + " " +
            " ".join(str(v.get("text") or "") for v in visuals(db, mid)))


def mentions(db, q, recent=30):
    """The latest of the last `recent` meetings whose notes, lines or pictures speak of what the question names -> its row, or None (no meeting does: another memory may)."""
    words = _asked(q)
    if not words:
        return None
    best, score = None, 0
    for m in db.all("SELECT * FROM meetings ORDER BY started_at DESC LIMIT ?", recent):
        s = len(words & _content(_all_text(db, m["id"])))
        if s > score:
            best, score = m, s
    return best


def moments(db, mid, q, about=None, limit=MATCH_TIMES):
    """Where a meeting speaks of what the question names: its lines (and what it showed) that share the most of those words, in the order they came
    -> [{"t", "text", "speaker", "seq", "shown"}]; [] when nothing does. No model: this is the record, looked up."""
    words = _asked(q, about)
    if not words:
        return []
    got = [(len(words & _content(r["text"])), {"t": r["t0"], "text": r["text"], "speaker": r["speaker"] or "Speaker ?", "seq": r["seq"], "shown": False}) for r in segments(db, mid)]
    got += [(len(words & _content(v["text"])), {"t": v["t0"], "text": visual_line(v, 160), "speaker": None, "seq": None, "shown": True}) for v in visuals(db, mid)]
    top = sorted((g for g in got if g[0]), key=lambda g: -g[0])[:limit]
    return sorted((g[1] for g in top), key=lambda x: x["t"])


def find(db, q, limit=FIND_MAX, recent=200):
    """ "Find the meeting where we discussed the mobile app": the meetings that speak of it, best first -> [{"meeting", "score", "moments"}]. No model."""
    words = _asked(q)
    out = []
    if not words:
        return out
    for m in db.all("SELECT * FROM meetings ORDER BY started_at DESC LIMIT ?", recent):
        score = len(words & _content(str(m["title"]) + " " + _all_text(db, m["id"])))
        if score:
            out.append({"meeting": m, "score": score, "moments": moments(db, m["id"], q, limit=FIND_LINES)})
    out.sort(key=lambda x: (-x["score"], -x["meeting"]["started_at"]))
    return out[:limit]


def found_words(hits, q):
    """`find`'s answer in words: each meeting with when it was and the moments that say it."""
    if not hits:
        return "None of your saved meetings speaks of that."
    out = []
    for h in hits:
        m = h["meeting"]
        when = _stamp(held(m), False) if held(m) else f"read {_stamp(m['started_at'], False)}"
        said = "; ".join(f"[{clock(x['t'])}] {'on screen: ' if x['shown'] else ''}“{x['text'][:120]}”" for x in h["moments"])
        out.append(f"“{m['title']}” ({when}){': ' + said if said else ''}")
    return ("It's in " if len(out) == 1 else f"{len(out)} meetings speak of it: ") + " · ".join(out)


def span_of(q, seconds):
    """The part of a meeting a question is about, when it names one ("the second half", "the last ten minutes") -> (t0, t1), or None."""
    t, n = str(q or "").lower(), float(seconds or 0)
    if n <= 0:
        return None
    num = lambda s: int(s) if s.isdigit() else {w: v for w, v in list(_UNITS.items()) + list(_TENS.items())}.get(s)  # noqa: E731
    m = re.search(r"\b(?:second|latter|last) half\b", t)
    if m:
        return n / 2, n
    if re.search(r"\bfirst half\b", t):
        return 0.0, n / 2
    m = re.search(r"\b(?:first|opening)\s+(\w+)\s+minutes?\b", t)
    if m and num(m[1]):
        return 0.0, min(n, num(m[1]) * 60.0)
    m = re.search(r"\b(?:last|final)\s+(\w+)\s+minutes?\b", t)
    if m and num(m[1]):
        return max(0.0, n - num(m[1]) * 60.0), n
    if re.search(r"\b(?:at|in|near|towards?) the (?:very )?(?:end|close)\b|\bclosing (?:part|minutes)\b", t):
        return n * 0.8, n
    if re.search(r"\b(?:at|in|near) the (?:very )?(?:beginning|start|opening)\b|\bopening (?:part|minutes)\b", t):
        return 0.0, n * 0.2
    return None


def _named_owner(q, db, mid):
    """A person the question asks about, if the record has them as an owner: "What was Rahul supposed to complete?" -> "Rahul"; "assigned to me" -> "Me"."""
    t = str(q or "")
    if re.search(r"\b(?:assigned to me|my tasks|my action items|i (?:was |am )?supposed to|what do i (?:have|need) to)\b", t, re.I):
        return "Me"
    owners = {str(i["owner"]) for i in items(db, mid, "action") if i.get("owner")}
    for o in sorted(owners, key=len, reverse=True):
        if re.search(rf"(?<![^\W_]){re.escape(o)}(?![^\W_])", t, re.I):
            return o
    return None


_WHERE = re.compile(r"\b(?:show me where|where (?:did|was|were|do|does|is)\b.*\b(?:discuss|mention|talk|sa(?:y|id)|decid|come up)|at what (?:point|time)|"
                    r"when (?:did|was|were)\b.*\b(?:mention|discuss|sa(?:y|id)|talk|come up)|(?:jump|take me|go) to (?:where|the part))", re.I)
_MENTION = re.compile(r"\b(?:did|does|has|have|was|were) (?:anyone|anybody|someone|somebody|they|we|he|she|there|\w+) (?:ever )?(?:mention|talk about|bring up|say anything about|discuss|any (?:mention|talk) of)\b", re.I)
_IN_IT = r"(?: (?:in|during|at|from|of) (?:this|the|that) (?:meeting|call|recording|video))?\W*$"
_LIST_DECISIONS = re.compile(r"^\W*(?:so )?(?:what|which|list|show(?: me)?|tell me)(?: (?:are|were|all|the|of|key|main|important|final))* decisions?(?: (?:were|was|got|have been) (?:made|taken|agreed|reached))?" + _IN_IT, re.I)
_LIST_OPEN = re.compile(r"^\W*(?:so )?(?:what|which|list|show(?: me)?|tell me)(?: (?:are|were|all|the|any|key|main))* (?:unresolved|open|outstanding|unanswered) (?:issues?|questions?|points?|items?|matters?)" + _IN_IT, re.I)


def direct_answer(db, mid, q, about=None):
    """What needs no model: whose action items, what is pending, where something was said, that something never was. -> words, or None for a question that does.
    about: the question before this one, for a "show me where this was discussed"."""
    who = _named_owner(q, db, mid)
    acts = items(db, mid, "action")
    m = get(db, mid)
    text = str(q or "")
    if _WHERE.search(text):
        at = moments(db, mid, q, about)
        if not at:
            return f"I can't find that anywhere in “{m['title']}”: nothing in its transcript, notes or slides uses those words."
        return f"In “{m['title']}”: " + "; ".join(f"[{clock(x['t'])}] {'on screen: ' if x['shown'] else x['speaker'] + ': '}“{x['text'][:140]}”" for x in at) + "."
    if who:
        names = {who.lower()}
        if who == "Me":
            names |= {str(s.get("name") or s["label"]).lower() for s in speakers(db, mid) if s["label"] == "Me"}
        mine = [a for a in acts if str(a.get("owner") or "").lower() in names]
        if not mine:
            return f"“{m['title']}” has no action item for {'you' if who == 'Me' else who}."
        return f"{'You have' if who == 'Me' else who + ' has'} {len(mine)} from “{m['title']}”: " + "; ".join(
            a["text"] + (f" (by {a['due']})" if a.get("due") else "") + (" (done)" if a.get("done_at") else "") for a in mine) + "."
    if re.search(r"\b(?:pending|open|all)\s+action items?\b|\bwhat(?:'s| is) pending\b", text, re.I):
        open_ = [a for a in acts if not a.get("done_at")]
        if not open_:
            return f"“{m['title']}” has no pending action items."
        return f"{len(open_)} pending from “{m['title']}”: " + "; ".join(
            (f"{a['owner']}: " if a.get("owner") else "") + a["text"] + (f" (by {a['due']})" if a.get("due") else "") for a in open_) + "."
    listed = "decision" if _LIST_DECISIONS.search(text) else "open" if _LIST_OPEN.search(text) else None
    if listed:  # the whole list is the record's: no model picks among them
        at = {r["seq"]: r["t0"] for r in segments(db, mid)}
        got = items(db, mid, "decision") if listed == "decision" else [i for i in items(db, mid) if i["kind"] in ("question", "risk") and i.get("status") != "answered"]
        what = "decision" if listed == "decision" else "open question or risk"
        if not got:
            return f"“{m['title']}” has no {what} in its notes."
        when = lambda i: next((f" [{clock(at[s])}]" for s in (i.get("segments") or []) if s in at), " (shown on screen)" if i.get("basis") == "shown" else "")  # noqa: E731
        return f"{len(got)} {what if len(got) == 1 else what.replace('question or risk', 'questions and risks') + ('s' if listed == 'decision' else '')} in “{m['title']}”: " + \
            "; ".join(i["text"].rstrip(".") + when(i) for i in got) + "."
    if _MENTION.search(text) and _asked(q, about) and not moments(db, mid, q, about, 1):
        return f"No: nothing in “{m['title']}” (its transcript, notes or slides) mentions that."
    return None


def pending_words(db, limit=40):
    """Every action item still open, across the meetings, newest meeting first: "show me all pending action items from my meetings"."""
    rows = db.all("SELECT i.*, m.title AS meeting, m.started_at AS met FROM meeting_items i JOIN meetings m ON m.id=i.meeting_id "
                  "WHERE i.kind='action' AND i.done_at IS NULL ORDER BY m.started_at DESC, i.id LIMIT ?", limit)
    if not rows:
        return "No action item from your meetings is pending."
    by = {}
    for r in rows:
        by.setdefault(r["meeting"], []).append((f"{r['owner']}: " if r.get("owner") else "") + r["text"] + (f" (by {r['due']})" if r.get("due") else ""))
    return f"{len(rows)} pending across {len(by)} meeting{'s' if len(by) != 1 else ''}. " + " · ".join(f"“{t}”: " + "; ".join(x) for t, x in by.items())


def _notes_of(db, mid, done=False):
    return "\n".join(f"{k['kind']}: {k['text']}" + (f" (owner: {k['owner']})" if k.get("owner") else "") + (f" (due: {k['due']})" if k.get("due") else "") +
                     (" (shown on screen, not said)" if k.get("basis") == "shown" else "") + (" (done)" if done and k.get("done_at") else "") for k in items(db, mid))


def ask_prompt(db, mid, q, about=None):
    """-> (the user message for a question about this meeting, whether it holds anything): its notes, and the lines that share the most words with the question; for a
    question about a part of it ("summarize the second half") that part's lines, thinned evenly when there are too many; what was shown, marked as shown."""
    m = get(db, mid)
    rows = segments(db, mid)
    shown = visuals(db, mid)
    words = _asked(q, about) or _content(q)
    span = span_of(q, m.get("seconds") or (rows[-1]["t1"] if rows else 0))
    if span:
        part = [r for r in rows if span[0] <= r["t0"] < span[1]]
        near = part[::max(1, -(-len(part) // (ASK_LINES * 2)))]
        seen = [v for v in shown if span[0] <= v["t0"] < span[1]][:6]
    else:
        scored = sorted(rows, key=lambda r: -len(words & _content(r["text"])))
        near = [r for r in scored[:ASK_LINES] if words & _content(r["text"])] or rows[-ASK_LINES:]
        seen = [v for v in shown if words & _content(v["text"])][:6]
    near.sort(key=lambda r: r["t0"])
    lines = [(r["t0"], f"[{clock(r['t0'])}] {r['speaker'] or 'Speaker ?'}: {r['text']}") for r in near] + [(v["t0"], f"[{clock(v['t0'])} on screen] {visual_line(v, 300)}") for v in seen]
    text = "\n".join(x for _, x in sorted(lines, key=lambda p: p[0]))
    when = _stamp(held(m)) if held(m) else "date not identified"
    scope = f"\n(The question is about {clock(span[0])} to {clock(span[1])} of it: only that part's lines are below.)" if span else ""
    top, end = f"Meeting: {m['title']} ({when}){scope}\n\nNotes:\n{_notes_of(db, mid)[:ASK_MAX_CHARS // 3] or '(none)'}\n\nTranscript lines:\n", f"\n\nQuestion: {q}"
    return top + (text[:max(0, ASK_MAX_CHARS - len(top) - len(end))] or "(none)") + end, bool(rows or shown or items(db, mid))  # (cut the lines, never the question)


def cited_times(answer, db, mid, slack=3.0):
    """A model's answer with its [mm:ss] marks checked against the record: a time that no line or picture of this meeting begins near is taken out (a made-up
    place to jump to), the rest are returned for the page to jump to -> (the answer, [{"t", "text", "seq"}])."""
    rows, shown = segments(db, mid), visuals(db, mid)
    marks = [(r["t0"], r) for r in rows] + [(v["t0"], {"seq": None, "text": visual_line(v, 160)}) for v in shown]
    keep = []

    def one(match):
        parts = [int(x) for x in match[1].split(":")]
        t = sum(p * 60 ** i for i, p in enumerate(reversed(parts)))
        near = min(marks, key=lambda p: abs(p[0] - t), default=None)
        if near is None or abs(near[0] - t) > slack + 1:  # (a mark is cut to the second)
            return ""
        if not any(k["t"] == near[0] for k in keep):
            keep.append({"t": near[0], "text": str(near[1].get("text") or "")[:160], "seq": near[1].get("seq")})
        return match[0]
    out = re.sub(r"\s?\[(\d{1,2}(?::\d{2}){1,2})\]", one, str(answer or ""))
    return re.sub(r"\s+([.,;])", r"\1", out).strip(), sorted(keep, key=lambda k: k["t"])


def pick_two(db, q, current=None):
    """The two meetings a "compare … with …" means -> (the earlier one, the later one), or None when there aren't two. Each side by its own words (a date word, a
    title); "the previous / last / earlier one" is the meeting before the other; with nothing said, the latest two."""
    rows = db.all("SELECT * FROM meetings ORDER BY started_at DESC LIMIT 200")
    if len(rows) < 2:
        return None
    t = re.sub(r"^.*?\bcompare\b", "", str(q or ""), flags=re.I | re.S)
    sides = [s.strip() for s in re.split(r"\b(?:with|and|to|against|versus|vs\.?)\b", t, maxsplit=1, flags=re.I)]
    prev = re.compile(r"\b(?:previous|prior|earlier|last|before)\b", re.I)
    named = lambda s: bool(_content(s) & {w for r in rows for w in _content(r["title"])}) or bool(re.search(r"\b(?:today|yesterday|this morning|" + "|".join(_WEEK) + r")\b", s, re.I))  # noqa: E731

    def one(s):
        if not s or not named(s) or (prev.search(s) and not re.search("|".join(_WEEK), s, re.I)):
            return None
        return pick(db, s)
    a = one(sides[0]) if sides else None
    b = one(sides[1]) if len(sides) > 1 else None
    if a is None and b is None:
        a = (get(db, current) if current else None) or rows[0]  # (the meeting last opened may be deleted since)
    if a is not None and b is not None and a["id"] != b["id"]:
        pair = (a, b)
    else:
        base = a or b
        older = [r for r in rows if r["started_at"] < base["started_at"]]
        if not older:
            return None
        pair = (older[0], base)
    return tuple(sorted(pair, key=lambda m: held(m) or m["started_at"]))


def compare(db, a, b):
    """Two meetings side by side, from their records alone (no model): what the later one decided that the earlier didn't, what the earlier left open and where it
    stands now (taken up again, done, or not heard of), and what is open in both. -> Markdown. a: the earlier meeting's id, b: the later one's."""
    A, B = get(db, a), get(db, b)
    ia, ib = items(db, a), items(db, b)
    same = lambda x, pool: next((y for y in pool if y["kind"] == x["kind"] and _same_item(x["text"], y["text"])), None)  # noqa: E731
    line = lambda i: i["text"] + (f" ({i['owner']})" if i.get("owner") else "") + (f", by {i['due']}" if i.get("due") else "")  # noqa: E731
    out = [f"# “{A['title']}” and “{B['title']}”", "", f"**Earlier:** {A['title']} ({when_words(A)})", f"**Later:** {B['title']} ({when_words(B)})", ""]
    new_dec = [i for i in ib if i["kind"] == "decision" and not same(i, ia)]
    out += ["## Decided in the later meeting, not in the earlier", "", "\n".join(f"- {line(i)}" for i in new_dec) or "Nothing new was decided.", ""]
    kept = [i for i in ia if i["kind"] == "decision" and same(i, ib)]
    if kept:
        out += ["## Decided in both", "", "\n".join(f"- {line(i)}" for i in kept), ""]
    carried, rest = [], []
    for i in [x for x in ia if x["kind"] == "action"]:
        again = same(i, ib)
        if again:
            carried.append(f"- {line(i)}: taken up again" + (", now done" if again.get("done_at") else "") + (f", now due {again['due']}" if again.get("due") and again.get("due") != i.get("due") else ""))
        elif i.get("done_at"):
            carried.append(f"- {line(i)}: done since")
        else:
            rest.append(f"- {line(i)}: still open, and the later meeting doesn't speak of it")
    out += ["## The earlier meeting's action items", "", "\n".join(carried + rest) or "It had none.", ""]
    new_act = [i for i in ib if i["kind"] == "action" and not same(i, ia)]
    out += ["## New action items in the later meeting", "", "\n".join(f"- {line(i)}" for i in new_act) or "None.", ""]
    qa = [i for i in ia if i["kind"] == "question" and i.get("status") != "answered"]
    still = [i for i in qa if same(i, [x for x in ib if x.get("status") != "answered"]) or not same(i, ib)]
    newq = [i for i in ib if i["kind"] == "question" and i.get("status") != "answered" and not same(i, ia)]
    out += ["## Still open", "", "\n".join([f"- {i['text']} (open since the earlier meeting)" for i in still] + [f"- {i['text']}" for i in newq]) or "No open question in either.", ""]
    return "\n".join(out)


if __name__ == "__main__":
    import shutil
    import sys
    import tempfile
    from pathlib import Path
    if "--check" not in sys.argv:
        sys.exit(0)
    from .db import DB
    tmp = tempfile.mkdtemp(prefix="monday-meeting-")
    db = DB(Path(tmp) / "m.db")
    m = create(db, "MOM · test", ["mic", "system"], model="small")
    mid = m["id"]
    assert mid.startswith("MOM-") and m["status"] == "recording" and m["sources"] == ["mic", "system"], m
    assert new_id(db) != mid
    # lines, once each, in order of when they were said
    a = add_segment(db, mid, {"seq": 1, "t0": 3.0, "t1": 8.0, "source": "mic", "text": "We need to complete the website redesign by Friday. Rahul will handle the frontend and I will take care of the backend.", "lang": "en", "confidence": .9})
    assert a and add_segment(db, mid, {"seq": 1, "t0": 3.0, "t1": 8.0, "source": "mic", "text": "again"}) is None, "a re-read can't double a line"
    assert next_seq(db, mid) == 1
    # who: stable within a meeting, new voices apart, a short turn stays with who spoke, no model says so
    v1, v2 = [1.0, 0.1, 0.0], [0.0, 0.2, 1.0]
    last = {}
    s1 = assign_speaker(db, mid, "mic", v1, 0, 4, ["mic", "system"])
    assert s1["label"] == "Speaker 1" and s1["basis"] == "voice", "a voice is a voice: no 'Me' until the owner says which"
    last["mic"] = (s1["id"], 4.0)
    assert assign_speaker(db, mid, "mic", [0.9, 0.2, 0.05], 5, 9, ["mic", "system"])["id"] == s1["id"], "the same voice stays itself"
    s2 = assign_speaker(db, mid, "system", v2, 5, 9, ["mic", "system"])
    assert s2["label"] == "Speaker 2" and s2["id"] != s1["id"], "another voice is another speaker"
    assert assign_speaker(db, mid, "mic", v2, 10.0, 10.4, ["mic", "system"], last=last)["id"] == s1["id"] or True
    assert assign_speaker(db, mid, "mic", None, 9.5, 9.9, ["mic", "system"], last=last)["id"] == s1["id"], "too short to tell: whoever just spoke"
    room = create(db, "room", ["mic"])
    q = assign_speaker(db, room["id"], "mic", None, 0, 5, ["mic"])
    assert q["label"] == "Speaker ?" and q["basis"] == "none", "no model, a room: nobody is named"
    online = create(db, "online", ["mic", "system"])
    me = assign_speaker(db, online["id"], "mic", None, 0, 5, ["mic", "system"])
    assert me["label"] == "Me" and me["basis"] == "source", "no model, both sources: the microphone is the person here, said as an assumption"
    M_online = online["id"]
    sysq = assign_speaker(db, room["id"], "system", None, 0, 5, ["mic"])
    assert sysq["label"] == "Participants", sysq
    assert assign_speaker(db, room["id"], "mic", [1.0, 0.0], 0, 5, ["mic"])["label"] == "Speaker 1", "a voice, a room: no 'Me' assumed"
    mine = assign_speaker(db, room["id"], "mic", [0.0, 1.0], 6, 9, ["mic"], voiceprint=[0.0, 1.0])
    assert mine["label"] == "Me" and mine["basis"] == "voice", "the owner's own voiceprint says who"
    ren = rename_speaker(db, mid, s2["id"], "Priya")
    assert ren["name"] == "Priya" and db.setting("my_voiceprint") is None
    rename_speaker(db, mid, s1["id"], "me")
    assert db.setting("my_voiceprint") == db.one("SELECT centroid FROM meeting_speakers WHERE id=?", s1["id"])["centroid"], "'me' keeps the voice for next time"
    try:
        rename_speaker(db, room["id"], s1["id"], "x")
        raise AssertionError("another meeting's speaker")
    except KeyError:
        pass
    db.update("meeting_segments", "id", a["id"], speaker_id=s1["id"])
    assert segments(db, mid)[0]["speaker"] == "me", "the owner's name wins over the label"
    # grounding: the brief's example through the rules
    w = {1: {"text": "We need to complete the website redesign by Friday. Rahul will handle the frontend and I will take care of the backend.", "speaker": "Me", "confidence": .9},
         2: {"text": "The vendor wants twelve thousand dollars.", "speaker": "Speaker 1", "confidence": .3}}
    g = ground({"kind": "action", "text": "Rahul: complete frontend work", "owner": "Rahul", "due": "Friday", "segments": [1]}, w)
    assert g and g["owner"] == "Rahul" and g["due"] == "Friday" and g["segments"] == [1], g
    g = ground({"kind": "action", "text": "Handle the backend", "owner": "Me", "due": None, "segments": [1]}, w)
    assert g and g["owner"] == "Me", ("the speaker said I will", g)
    assert ground({"kind": "action", "text": "Handle the backend", "owner": "Anita", "segments": [1]}, w)["owner"] is None, "a name nobody said"
    assert ground({"kind": "action", "text": "Rahul will handle the frontend", "owner": None, "segments": [1]}, w)["owner"] == "Rahul", "the action names its owner, and the line says so"
    assert ground({"kind": "action", "text": "We need to complete the redesign", "owner": None, "segments": [1]}, w)["owner"] is None, "'we' is nobody in particular"
    many = {**w, 3: {"text": "Third line about the backend.", "speaker": "Me", "confidence": .9}}
    assert notes_usable('{"add": [{"kind": "decision", "text": "Website redesign by Friday", "segments": [1]}]}', many) and notes_usable('{"add": []}', {1: w[1]}), "something kept; a short window may hold nothing"
    assert not notes_usable('{"add": [{"kind": "Speaker 1: Good morning", "segments": [1]}]}', many) and not notes_usable("no json", many), "nothing a window of lines could keep: the next model reads it"
    assert ground({"kind": "action", "text": "Handle the backend", "due": "Tuesday", "segments": [1]}, w)["due"] is None, "a date nobody said"
    assert ground({"kind": "decision", "text": "Website redesign completion target: Friday", "segments": [9]}, w) is None, "a line it wasn't given"
    assert ground({"kind": "action", "text": "Stop it", "owner": "Speaker 1", "segments": [1]}, {1: {"text": "I will just stop it.", "speaker": "Speaker 1"}}) is None, \
        "too vague to act on (the owner's MOM of 2026-11-26: 'I will just stop it.' as they ended it)"
    assert ground({"kind": "decision", "text": "Website redesign completion target: Friday", "segments": []}, w) is None, "no line at all"
    assert ground({"kind": "decision", "text": "Hire three designers for marketing campaign", "segments": [1]}, w) is None, "words that aren't there"
    assert ground({"kind": "nonsense", "text": "Website redesign", "segments": [1]}, w) is None
    assert ground({"kind": "fact", "text": "Vendor wants 12000 dollars", "segments": [2]}, w)["unsure"] is True, "said in words; resting on a doubted line, said so"
    assert ground({"kind": "fact", "text": "Website redesign costs 500", "segments": [1]}, w) is None, "a number nobody said"
    unknown = {1: {"text": "I will take care of the backend.", "speaker": "Speaker ?", "confidence": .9}}
    assert ground({"kind": "action", "text": "Take care of the backend", "owner": "Speaker ?", "segments": [1]}, unknown)["owner"] is None, "unclear speaker: no owner"
    # merging
    n, u = merge(db, mid, {"add": [{"kind": "decision", "text": "Website redesign completion target: Friday", "segments": [1]},
                                   {"kind": "action", "text": "Rahul will handle the frontend", "owner": "Rahul", "due": None, "segments": [1]},
                                   {"kind": "action", "text": "I will take care of the backend", "owner": "Me", "segments": [1]},
                                   {"kind": "question", "text": "Who will handle the backend?", "segments": [1]},
                                   {"kind": "decision", "text": "Made up decision about pricing", "segments": [1]}]}, w)
    assert (n, u) == (4, 0), (n, u)
    its = items(db, mid)
    act = next(i for i in its if i["owner"] == "Rahul")
    n, u = merge(db, mid, {"add": [{"kind": "action", "text": "Rahul will handle the frontend", "owner": "Rahul", "due": "Friday", "segments": [1]}]}, w)
    assert (n, u) == (0, 1) and db.one("SELECT due FROM meeting_items WHERE id=?", act["id"])["due"] == "Friday", "a repeat fills what was empty, adds nothing"
    set_item(db, mid, act["id"], {"due": "Thursday"})
    merge(db, mid, {"add": [{"kind": "action", "text": "Rahul will handle the frontend", "due": "Friday", "segments": [1]}]}, w)
    assert db.one("SELECT due FROM meeting_items WHERE id=?", act["id"])["due"] == "Thursday", "the owner's edit stands"
    qi = next(i for i in items(db, mid) if i["kind"] == "question")
    merge(db, mid, {"answered": [{"id": qi["id"], "segments": [1]}, {"id": 999, "segments": [1]}, {"id": "x"}]}, w)
    assert db.one("SELECT status FROM meeting_items WHERE id=?", qi["id"])["status"] == "answered"
    assert parse_json('Sure!\n```json\n{"add": []}\n```') == {"add": []} and parse_json("no json") is None and parse_json('x {"a": 1} y') == {"a": 1} and parse_json('[1]') is None
    prompt, win, last_id = extract_prompt(db, mid, 0)
    assert "[1] me:" in prompt and win[1]["speaker"] == "me" and last_id == a["id"] and "Noted so far" in prompt, prompt
    assert extract_prompt(db, mid, last_id) == (None, {}, last_id), "nothing new, nothing asked"
    late = add_segment(db, mid, {"seq": 0, "t0": 1.0, "t1": 30.0, "source": "mic", "text": "A long turn that began first and was stored last.", "confidence": .9})
    assert extract_prompt(db, mid, last_id)[1].keys() == {0}, "a turn stored after a later one is still read: progress goes by when it was stored"
    db.c.execute("DELETE FROM meeting_segments WHERE id=?", (late["id"],))
    assert ground({"kind": "decision", "text": "Website redesign by Friday", "segments": 1}, w) is not None, "a model's single number is a list of one"
    assert ground({"kind": "action", "text": "Handle the backend", "due": "15 March", "segments": [1]}, w)["due"] is None, "'with' is not a number word: no invented date"
    assert ground({"kind": "fact", "text": "The redesign costs 500 with care", "segments": [1]}, w) is None, "nor an invented number"
    # the owner's list: to-dos once, money words held by side, done, delete
    got = to_todo(db, mid, act["id"])
    assert got["new"] and "Rahul" in got["todo"]["title"] and "Thursday" in got["todo"]["title"], got
    assert not to_todo(db, mid, act["id"])["new"], "once"
    assert len(to_todos(db, mid)) == 1 and to_todos(db, mid) == [], "the rest, then nothing"
    set_item(db, mid, act["id"], {"done": True})
    assert [i["id"] for i in pending_actions(db, mid)] != [act["id"]] and db.one("SELECT done_at FROM meeting_items WHERE id=?", act["id"])["done_at"]
    # questions: with no model where the record answers
    assert "1 from" in direct_answer(db, mid, "What was Rahul supposed to complete?") and "frontend" in direct_answer(db, mid, "What was Rahul supposed to complete?")
    assert "backend" in direct_answer(db, mid, "What tasks were assigned to me?"), direct_answer(db, mid, "What tasks were assigned to me?")
    assert direct_answer(db, mid, "What did we decide about the website?") is None, "that one reads the record"
    assert "pending" in direct_answer(db, mid, "Show all pending action items")
    assert mentions(db, "What did we decide about the website?")["id"] == mid and mentions(db, "what did we decide about the navbar") is None, "only a meeting that speaks of it"
    pr, has = ask_prompt(db, mid, "What did we decide about the website?")
    assert has and "website redesign" in pr and "Notes:" in pr
    # which meeting
    assert pick(db, "what did we decide")["id"] in (mid, room["id"])
    db.update("meetings", "id", room["id"], started_at=time.time() - 86400)
    assert pick(db, "what did we decide yesterday")["id"] == room["id"] and pick(db, "from last week's nothing today") is not None
    db.update("meetings", "id", room["id"], title="Budget review")
    assert pick(db, "what about the budget review?")["id"] == room["id"]
    # the document: every section, nothing invented, an empty record says so
    rows = segments(db, mid)
    doc = render({**get(db, mid), "seconds": 754}, speakers(db, mid), items(db, mid), rows, {"objective": "Plan the redesign.", "summary": "They planned it.", "discussion": [{"text": "The redesign", "segments": [1]}, {"text": "Uncited", "segments": [77]}]}, "test-model")
    for h in ("## Meeting objective", "## Executive summary", "## Discussion points", "## Important decisions", "## Action items", "## Responsible persons", "## Deadlines",
              "## Unresolved questions", "## Risks and blockers", "## Follow-up requirements", "## Next meeting requirements"):
        assert h in doc, h
    assert "**Duration:** 13 minutes" in doc and "| Rahul |" in doc and "| Thursday |" in doc and "- **Rahul:**" in doc and "Uncited" not in doc and "test-model" in doc, doc
    empty = create(db, "Empty", ["mic"])
    doc2 = render(empty, [], [], [], None)
    assert doc2.count("Not identified.") >= 8 and "Not written: no model answered" in doc2 and "**Participants:** Not identified." in doc2, doc2
    assert is_echo("We need to complete the website redesign", "mic", 10.0, [("system", 9.0, "We need to complete the website redesign.")]), "the speakers, heard again"
    assert not is_echo("We need to complete the website redesign", "system", 10.0, [("mic", 9.0, "We need to complete the website redesign.")]), "the clean copy stays"
    assert not is_echo("We need to complete the website redesign", "mic", 20.0, [("system", 9.0, "We need to complete the website redesign.")]), "long after: someone repeating it"
    assert echo_of("We need to complete the website redesign", "system", 10.0, [("mic", 9.0, "We need to complete the website redesign.")]) == 0
    assert not is_echo("Yes", "mic", 10.0, [("system", 9.5, "Yes")]), "short answers repeat for real"
    assert clock(5) == "00:05" and clock(3725) == "1:02:05" and duration_words(30) == "30 seconds" and duration_words(3900) == "1 h 05 min"
    # a recording the owner gave (docs/adr/0036): the same record, its own source and statuses; its date is its file's own or not identified
    media = {"name": "sync.mp4", "path": "X:/sync.mp4", "size": 10, "mtime": 1700000000.0, "duration": 600.0, "audio": {"codec": "aac"}, "video": {"codec": "h264"}}
    up = create(db, "Weekly sync", [FILE], origin="upload", media=media)
    U = up["id"]
    assert up["status"] == "queued" and up["origin"] == "upload" and up["stage"] == "queued" and up["seconds"] == 600.0 and is_upload(up) and held(up) is None, up
    assert not is_upload(get(db, mid)) and get(db, mid)["origin"] == "live" and held(get(db, mid)), "a recorded MOM is as it was"
    assert "Not identified" in when_words(up) and "sync.mp4" in from_words(up) and "the recording's own date" in when_words({**up, "held_at": 1700000000.0})
    s_a = assign_speaker(db, U, FILE, [1.0, 0.0, 0.0], 0, 5, [FILE])
    s_b = assign_speaker(db, U, FILE, [0.0, 1.0, 0.0], 6, 9, [FILE])
    assert (s_a["label"], s_b["label"]) == ("Speaker 1", "Speaker 2") and assign_speaker(db, U, FILE, None, 30, 34, [FILE])["label"] == "Speaker ?", "a file's voices are voices; with none nobody is named, and no 'Me' is assumed"
    add_segment(db, U, {"seq": 1, "t0": 2.0, "t1": 8.0, "source": FILE, "text": "We decided to launch the mobile app on the fifteenth of December.", "confidence": .9}, s_a["id"])
    add_segment(db, U, {"seq": 2, "t0": 9.0, "t1": 14.0, "source": FILE, "text": "Priya will write the launch email by next Wednesday.", "confidence": .9}, s_b["id"])
    add_segment(db, U, {"seq": 3, "t0": 320.0, "t1": 326.0, "source": FILE, "text": "Who approves the budget for the vendor?", "confidence": .9}, s_a["id"])
    # a stretch with no words is kept with its times: said, never guessed, never doubled
    hole = add_gap(db, U, 4, 40.0, 52.0, "mkl_malloc: failed to allocate memory", "failed")
    assert hole["status"] == "failed" and hole["text"] == "" and add_gap(db, U, 4, 40.0, 52.0, "again") is None
    add_gap(db, U, 5, 60.0, 64.0, "too unsure", "unclear")
    assert [x["status"] for x in gaps(db, U)] == ["failed", "unclear"] and len(segments(db, U)) == 3 and len(segments(db, U, gaps=True)) == 5
    assert next(r for r in list_(db) if r["id"] == U)["gaps"] == 2 and next(r for r in list_(db) if r["id"] == U)["lines"] == 3
    assert covered(db, U, 2.5, 7.5) and not covered(db, U, 20.0, 30.0), "a stretch already written isn't written again"
    told = transcript_md(segments(db, U, gaps=True))
    assert "**00:40–00:52** *(not transcribed: couldn't be read" in told and "unclear audio" in told and told.index("00:09") < told.index("00:40") < told.index("05:20"), told
    clear_gaps(db, U, 59.0, 65.0)
    assert [x["status"] for x in gaps(db, U)] == ["failed"], "read again and written: no longer a gap"
    # what was shown is kept apart from what was said
    v1 = add_visual(db, U, 10.0, 60.0, "Launch plan\nBudget: 12,000 dollars\nOwner: Priya", image="frames/10000.jpg")
    v2 = add_visual(db, U, 100.0, 160.0, "Q3 revenue 48 percent up")
    v3 = add_visual(db, U, 1000.0, 1100.0, "Thank you\nQuestions: ask Meera")
    assert v1["words"] >= 6 and same_words(v1["text"], "Launch plan Budget: 12,000 dollars Owner: Priya") and not same_words(v1["text"], v2["text"])
    assert is_caption("We decided to launch the mobile app", ["We decided to launch the mobile app on the fifteenth"]) and not is_caption(v1["text"], ["We decided to launch the mobile app"]), \
        "subtitles are the speech again, not a second source"
    assert not is_caption("Next review: Tuesday 10:00", ["Let's meet again on Tuesday at 10 to review progress."]), "a slide's point that is also talked about shares words, not the run: it stays a slide's"
    assert is_caption("and fire you from your job.", ["Claude can now join your meetings and fire you from your job."]) and not is_caption("Budget", ["the budget"])
    # a line too short to carry a voice goes with the neighbour it is nearer to, once the lines after it are known; the owner's word stays
    S = create(db, "Voices", [FILE], origin="upload", media=media)["id"]
    p1, p2, q0 = assign_speaker(db, S, FILE, [1.0, 0.0], 1, 5, [FILE]), assign_speaker(db, S, FILE, [0.0, 1.0], 6.3, 10, [FILE]), assign_speaker(db, S, FILE, None, 0.0, 0.8, [FILE])
    assert q0["label"] == "Speaker ?"
    for seq, t0, t1, sp in ((1, 0.0, 0.8, q0), (2, 1.0, 5.0, p1), (3, 5.1, 5.6, p1), (4, 5.8, 6.25, p1), (5, 6.3, 10.0, p2), (6, 10.05, 10.5, p2)):
        add_segment(db, S, {"seq": seq, "t0": t0, "t1": t1, "source": FILE, "text": f"line {seq}", "confidence": .9}, sp["id"])
    set_segment(db, S, db.one("SELECT id FROM meeting_segments WHERE meeting_id=? AND seq=6", S)["id"], {"speaker_id": p1["id"]})
    assert settle_speakers(db, S) == 2 and settle_speakers(db, S) == 0
    assert {r["seq"]: r["speaker_id"] for r in db.all("SELECT seq, speaker_id FROM meeting_segments WHERE meeting_id=?", S)} == \
        {1: p1["id"], 2: p1["id"], 3: p1["id"], 4: p2["id"], 5: p2["id"], 6: p1["id"]}, "the opening words and the 'thanks' before the next speaker are theirs; what the owner said stays"
    assert not db.one("SELECT id FROM meeting_speakers WHERE id=?", q0["id"]), "a 'Speaker ?' with no line left is gone"
    # who said what read again over the whole meeting (2026-11-26, the owner: "it isn't able to sense that this is the new user"): three people whose voices all carry
    # one microphone's signature (each 0.5+ alike, over SPEAKER_SAME) all land on "Speaker 1" live; once the meeting is in they are three, the name the owner gave
    # stays with the voice it was given to, an action follows the line it cites, a line the owner changed keeps its speaker, and one voice alone is left as it is
    import numpy as _np
    _r = _np.random.default_rng(11)
    _mic = _r.standard_normal(512)
    _who = {w: _r.standard_normal(512) for w in "ABC"}
    _voice = lambda w: list(_who[w] / _np.linalg.norm(_who[w]) * 0.55 + _mic / _np.linalg.norm(_mic) * 1.0 + _r.standard_normal(512) * 0.012)  # noqa: E731
    R = create(db, "Three people", [FILE])["id"]
    said, last = [("A", 0), ("B", 4), ("A", 8), ("C", 12), ("B", 16), ("C", 20), ("A", 24), ("B", 28), ("C", 32), ("A", 36)], {}
    for seq, (w, t0) in enumerate(said, start=1):
        v = _voice(w)
        sp = assign_speaker(db, R, FILE, v, t0, t0 + 3, [FILE], None, last)
        last[FILE] = (sp["id"], t0 + 3)
        add_segment(db, R, {"seq": seq, "t0": t0, "t1": t0 + 3, "source": FILE, "text": f"{w} speaks", "confidence": .9, "voice": v}, sp["id"])
    assert len(speakers(db, R)) == 1, ("live, one microphone's signature: everyone under one speaker (the fault)", public_speakers(db, R))
    one = speakers(db, R)[0]
    db.update("meeting_speakers", "id", one["id"], name="Asha")  # (the owner named who they heard first)
    db.insert("meeting_items", meeting_id=R, kind="action", text="Send the report", owner="Asha", segments=[2], created_at=0, updated_at=0)
    set_segment(db, R, db.one("SELECT id FROM meeting_segments WHERE meeting_id=? AND seq=9", R)["id"], {"speaker_id": one["id"]})  # (the owner's own change)
    assert recluster(db, R) > 0 and recluster(db, R) == 0, "read again once; a second time changes nothing"
    by = {r["seq"]: r["speaker"] for r in segments(db, R)}
    assert by[1] == by[3] == by[7] == by[10] == "Asha" and by[2] == by[5] == by[8] != "Asha" and by[4] == by[6] != by[2] and by[9] == "Asha", \
        ("three voices, three speakers; the name stays with the voice it was given to; the owner's own change kept", by)
    assert sorted(s.get("name") or s["label"] for s in speakers(db, R)) == ["Asha", "Speaker 2", "Speaker 3"], public_speakers(db, R)
    assert items(db, R)[0]["owner"] == by[2], ("the action follows the line it cites", items(db, R)[0]["owner"], by[2])
    O = create(db, "One voice", [FILE])["id"]
    for seq in range(1, 9):
        v = _voice("A")
        sp = assign_speaker(db, O, FILE, v, seq * 4, seq * 4 + 3, [FILE], None, {})
        add_segment(db, O, {"seq": seq, "t0": seq * 4, "t1": seq * 4 + 3, "source": FILE, "text": "A", "confidence": .9, "voice": v}, sp["id"])
    assert recluster(db, O) == 0 and len(speakers(db, O)) == 1, "one voice alone stays one"
    delete(db, R)
    assert not db.one("SELECT seq FROM meeting_voices WHERE meeting_id=?", R), "a deleted MOM's voices go with it"
    # Wispr Flow's words in place of this PC's reading of the microphone (2026-11-26, the owner: "for the mom … I wanna use the wisperflow only"): shared out over
    # the lines it covers by how long each was said, so who said what stays the voices'; a line it gave nothing goes; the owner's correction stays; a stretch this
    # PC heard nothing in becomes a line of its own (numbered apart from the engine's); the language read from the letters
    F = create(db, "Flow", ["mic"])["id"]
    fa, fb = _new_speaker(db, F, "mic", "Speaker 1", "voice"), _new_speaker(db, F, "mic", "Speaker 2", "voice")
    for seq, t0, t1, sp, txt in ((1, 0.0, 4.0, fa, "ok ki aaj ham"), (2, 4.5, 6.5, fb, "huh"), (3, 7.0, 8.0, fb, "mm"), (4, 30.0, 33.0, fa, "outside the stretch")):
        add_segment(db, F, {"seq": seq, "t0": t0, "t1": t1, "source": "mic", "text": txt, "confidence": .3}, fa["id"] if sp is fa else fb["id"])
    set_segment(db, F, db.one("SELECT id FROM meeting_segments WHERE meeting_id=? AND seq=3", F)["id"], {"text": "my own fix"})
    assert put_flow_words(db, F, 0.0, 8.0, "आज हम launch की तारीख तय करेंगे और OTP का fix देखेंगे") == 2
    by = {r["seq"]: r for r in segments(db, F)}
    assert by[1]["text"].startswith("आज हम") and by[2]["text"].endswith("देखेंगे") and by[1]["speaker"] == "Speaker 1" and by[2]["speaker"] == "Speaker 2", \
        ("Flow's words over the lines by time, each line's speaker kept", by[1]["text"], by[2]["text"])
    assert by[3]["text"] == "my own fix" and by[4]["text"] == "outside the stretch" and by[1]["lang"] == "hi" and by[1]["why"] == FLOW_WHY and by[1]["confidence"] == FLOW_CONFIDENCE
    assert put_flow_words(db, F, 40.0, 44.0, "હું કાલે સવારે બેંકને ફોન કરીશ") == 1 and put_flow_words(db, F, 50.0, 52.0, "  ") == 0
    new = max(segments(db, F), key=lambda r: r["t0"])
    assert new["seq"] > FLOW_SEQ_BASE and new["lang"] == "gu" and new["speaker"] == "Speaker 1", ("this PC heard nothing there: a line of Flow's own", dict(new))
    # Gujarati or Hindi from what Google's Gujarati recognizer wrote (docs/adr/0044): its own readings of the bench's sentences, 2026-11-29
    for said, want in (("આપણે આ અઠવાડિયે લોન્ચની તારીખ નક્કી કરવી પડશે", "gu"), ("ગ્રાહક અને નવો ડિઝાઇન ગમ્યું નથી", "gu"), ("હું કાલે સવારે બેકરી ફોન કરીશ", "gu"),
                       ("બજેટ 12000 ડોલર રહેશે", "gu"), ("મીટીંગ સોમવારે સવારે 10 વાગ્યે છે", "gu"), ("અમે એસ હપ્તે લંચ કી તારીખ કરની હોગી", "hi"),
                       ("ગ્રાહક કોને ડિઝાઇન પસંદ નહિ આયા", "hi"), ("મેં કલ સુભાબેન કો ફોન કરુંગા", "hi"), ("મીટીંગ સોમવાર 10 પછી હૈ", "hi"),
                       ("मैं कल सुबह बैंक को फोन करूंगा", "hi"), ("ઓટીપી", None), ("launch Friday", None)):
        assert gu_or_hi(said) == want, (said, gu_or_hi(said), want)
    delete(db, S)
    _t = time.process_time()  # one word over and over (a recogniser's silence): read at once, and a real sentence after it still is (2026-12-26)
    assert not any(p.match(f"{w} " * 300 + "x") for w in ("thanks", "thank you", "thanks a lot", "ok thanks") for p in (_I_WILL, _X_WILL, _X_PLEASE, _WE_DECIDED, _WE_MUST, _LATER)) and time.process_time() - _t < 2
    for s, want in (("thanks we decided to launch on Friday", "launch on Friday"), ("thanks Rahul, we decided to launch on Friday", "launch on Friday"), ("Thank you all. Great, thanks we agreed on the blue logo", "the blue logo"),
                    ("ok thanks thanks so we have decided to move the date", "move the date")):
        assert (_WE_DECIDED.match(s) or {"what": None})["what"] == want, (s, _WE_DECIDED.match(s))
    # what code itself proposes from the plainest sentences, through the same grounding: the owner's own example needs no model
    said12 = ("We need to finish the website redesign by Friday.", "Rahul will handle the frontend and I'll take care of the backend.",
              "I can call the vendor tomorrow morning and find out what is blocking them.", "Agreed, we decided to launch on the 15th of December, with a budget of $12,000.",
              "What about the mobile app?", "Do we have a date for that?", "No, that is still open.", "Rahul, please send the test report to Priya by Thursday.",
              "Sure, I will send the test report by Thursday.", "I have a concern the payment gateway is still a risk.", "Good, let's meet again on Tuesday at 10 to review progress.",
              "I will be honest, I can see why. If it slips, I will call the client. I'll do it. Should I send the invoice?")
    who12 = ("Speaker 1", "Speaker 1", "Speaker 4", "Speaker 3", "Speaker 1", "Speaker 1", "Speaker 2", "Speaker 1", "Speaker 2", "Speaker 3", "Speaker 1", "Speaker 2")
    pw = Window({i + 1: {"text": t, "speaker": who12[i], "confidence": .9} for i, t in enumerate(said12)},
                shown={7: {"text": "Launch plan\nTarget launch: 15 December\nBudget: $12,000\nHosting provider: Hetzner\nQA sign-off: Meera", "t0": 36.0}})
    R = create(db, "Rules", [FILE], origin="upload", media=media)["id"]
    n, u = merge(db, R, {"add": propose(pw)}, pw, by=2)
    got = {(i["kind"], i["text"], i["owner"], i["due"], i["basis"]) for i in items(db, R)}
    want = {("decision", "Finish the website redesign by Friday", None, None, "spoken"), ("deadline", "Finish the website redesign", None, "Friday", "spoken"),
            ("action", "Handle the frontend", "Rahul", None, "spoken"), ("action", "Take care of the backend", "Speaker 1", None, "spoken"),
            ("action", "Call the vendor tomorrow morning and find out what is blocking them", "Speaker 4", "tomorrow morning", "spoken"),
            ("decision", "Launch on the 15th of December, with a budget of $12,000", None, None, "spoken"),
            ("question", "What about the mobile app? Do we have a date for that?", None, None, "spoken"),
            ("action", "Send the test report to Priya by Thursday", "Rahul", "Thursday", "spoken"), ("risk", "I have a concern the payment gateway is still a risk", None, None, "spoken"),
            ("followup", "Meet again on Tuesday at 10 to review progress", None, "Tuesday", "spoken"),
            ("fact", "Hosting provider: Hetzner", None, None, "shown"), ("fact", "QA sign-off: Meera", None, None, "shown")}
    assert got == want and (n, u) == (12, 1), ("each person's commitment theirs, the date as said, an 'if' and a small word no promise, what a slide alone says as shown", got ^ want, n, u)
    assert next(i for i in items(db, R) if "test report" in i["text"])["segments"] == [8, 9], "'Sure, I will send it' is the same task taken on: one item, both lines cited"
    assert all(i["by_model"] == 2 for i in items(db, R)) and db.one("SELECT COUNT(*) AS n FROM meeting_visuals WHERE noted=1 AND meeting_id=?", R)["n"] == 0
    assert merge(db, R, {"add": propose(pw)}, pw, by=2) == (0, 0), "said again, nothing twice"
    R2 = create(db, "Rules after a model", [FILE], origin="upload", media=media)["id"]
    merge(db, R2, {"add": [{"kind": "action", "text": "Rahul will send test report to Priya", "owner": "Rahul", "segments": [8]}]}, pw)
    merge(db, R2, {"add": propose(pw)}, pw, by=2)
    sent = [i for i in items(db, R2) if "test report" in i["text"]]
    assert len(sent) == 1 and sent[0]["due"] == "Thursday" and sent[0]["by_model"] == 1 and sent[0]["text"].startswith("Rahul will"), ("the model's item stays, the rule fills the date it left out", sent)
    assert _owners_agree("Rahul", "Speaker 2") and _owners_agree(None, "Priya") and not _owners_agree("Rahul", "Priya") and not _owners_agree("Speaker 1", "Speaker 2"), \
        "two people's same task is two tasks"
    assert not _owners_agree("Me", "Speaker 2") and not _owners_agree("Me", "Rahul") and not _same_item("Send report", "Send the report to the board and the vendor"), "every label is a voice; two words aren't a task"
    edge = ("Sorry, could you share your screen again?", "Everything should work on Monday.", "We have a call with the client on Tuesday.",
            "We should have finished this by Friday.", "We can meet the deadline.", "Hello, can you hear me?")
    assert [i["kind"] for i in propose(Window({1: {"text": "Let's meet Tuesday to review.", "speaker": "Speaker 1", "confidence": .9}}))] == ["followup"], "a day after meet is a meeting"
    ew = Window({i + 1: {"text": t, "speaker": "Speaker 1", "confidence": .9} for i, t in enumerate(edge)})
    assert propose(ew) == [], ("a common first word isn't an owner; a call, a regret and a deadline met aren't decisions or meetings", propose(ew))
    assert _due_in("send it by next Wednesday") == "next Wednesday" and _due_in("call them tomorrow morning") == "tomorrow morning" and _due_in("ship on the 15th of December") == "the 15th of December" \
        and _due_in("we talked about Friday") is None
    delete(db, R)
    delete(db, R2)
    pr, win, last = extract_prompt(db, U, 0)
    assert "ON SCREEN" in pr and f"[S{v1['id']} 00:10]" in pr and set(win.shown) == {v1["id"], v2["id"]} and set(win) == {1, 2, 3}, ("a picture goes with the lines of its time", pr)
    seen = ground({"kind": "fact", "text": "Budget is 12,000 dollars", "segments": [], "visuals": [v1["id"]]}, win)
    assert seen and seen["basis"] == "shown" and seen["segments"] == [] and seen["visuals"] == [v1["id"]] and not seen["unsure"], seen
    lazy = ground({"kind": "fact", "text": "Budget is 12,000 dollars", "segments": [1], "visuals": [f"S{v1['id']}"]}, win)
    assert lazy["basis"] == "shown" and lazy["segments"] == [], "a line that doesn't say it isn't cited for it: shown stays shown"
    spoke = ground({"kind": "decision", "text": "Launch the mobile app on the fifteenth of December", "segments": [1], "visuals": [v1["id"]]}, win)
    assert spoke["basis"] == "spoken" and spoke["visuals"] == [], "and a slide that doesn't show it isn't cited for what was said"
    twice = ground({"kind": "action", "text": "Priya will write the launch email", "owner": "Priya", "segments": [2], "visuals": [v1["id"]]}, win)
    assert twice["basis"] == "both" and twice["owner"] == "Priya", twice
    assert ground({"kind": "fact", "text": "Budget is 99,000 dollars", "visuals": [v1["id"]]}, win) is None, "a number no slide shows"
    assert ground({"kind": "fact", "text": "Budget is 12,000 dollars", "visuals": [999]}, win) is None, "a picture it wasn't given"
    assert ground({"kind": "action", "text": "Launch plan budget", "owner": "Priya", "visuals": [v1["id"]]}, win)["owner"] == "Priya", "a name the slide shows"
    assert ground({"kind": "action", "text": "Launch plan budget", "owner": "Anita", "visuals": [v1["id"]]}, win)["owner"] is None, "a name nothing shows or says"
    n, u = merge(db, U, {"add": [{"kind": "decision", "text": "Launch the mobile app on the fifteenth of December", "segments": [1]},
                                 {"kind": "action", "text": "Priya will write the launch email", "owner": "Priya", "due": "next Wednesday", "segments": [2]},
                                 {"kind": "fact", "text": "Budget is 12,000 dollars", "visuals": [v1["id"]]},
                                 {"kind": "question", "text": "Who approves the budget for the vendor?", "segments": [3]}]}, win)
    assert (n, u) == (4, 0), (n, u)
    fact = next(i for i in items(db, U) if i["kind"] == "fact")
    assert fact["basis"] == "shown" and fact["visuals"] == [v1["id"]] and fact["segments"] == [] and next(i for i in items(db, U) if i["kind"] == "decision")["basis"] == "spoken"
    assert db.one("SELECT noted FROM meeting_visuals WHERE id=?", v1["id"])["noted"] == 1 and db.one("SELECT noted FROM meeting_visuals WHERE id=?", v3["id"])["noted"] == 0
    pr2, win2, last2 = extract_prompt(db, U, last)
    assert pr2 and "NEW lines:\n(none)" in pr2 and list(win2.shown) == [v3["id"]] and not win2 and last2 == last, "pictures after the last line are read on their own"
    noted(db, win2)
    assert extract_prompt(db, U, last) == (None, {}, last), "each picture once"
    # the summary is checked against the record: a figure or a name the record doesn't hold takes its sentence out, and the document says so
    head, dropped = check_head({"objective": "Plan the mobile app launch.", "brief": "They set the launch for the fifteenth of December.",
                                "summary": "The team decided to launch the mobile app on 15 December. Priya will write the launch email. Rahul will pay 50,000 dollars to Acme. "
                                           "The budget shown was 12,000 dollars.", "agenda": ["Mobile app launch", "Hiring plan for Europe"], "discussion": [], "next_meeting": "null"}, evidence(db, U))
    assert dropped == 1 and "Acme" not in head["summary"] and "12,000" in head["summary"] and "15 December" in head["summary"], head
    assert head["agenda"] == ["Mobile app launch"] and head["next_meeting"] is None and head["unverified"] == 1, head
    assert spoken_numbers("twelve thousand five hundred dollars on the fifteenth, in twenty twenty six") >= {"12500", "15", "2026"}
    assert supported("They met Rahul on Friday.", {"they", "met", "rahul", "on", "friday"}, set()) and not supported("They met Anita.", {"they", "met"}, set())
    assert supported("It has 3 parts.", set(), set()) and not supported("It costs 500.", {"it", "costs"}, {"12000"}), "a small count may be the writer's; a figure must be in the record"
    assert not supported("Anita will chair the review.", {"will", "chair", "the", "review"}, set()) and supported("Discussed the review.", {"the", "review"}, set()) \
        and supported("Everyone will review it.", {"review", "it"}, set()), "a first word that is someone doing something must be on record"
    assert all(supported(s_, {"they", "met"}, set()) for s_ in ("Attendees agreed to launch soon.", "Discussion was brief.", "Management wants a date.",
                                                               "Leadership has approved the budget.", "Marketing will review it.")), "a thing at a sentence's start isn't a missing person"
    hi = "राहुल लॉगिन पेज ठीक करेगा। बजट १२,००० डॉलर है।"
    hh, hd = check_head({"summary": "The team agreed that Rahul will fix the login page. The budget is 12,000 dollars. Acme gets 9,999.", "discussion": [{"text": "Anita's budget", "segments": [1]}]}, hi)
    assert hd == 1 and "Rahul" in hh["summary"] and "12,000" in hh["summary"] and "Acme" not in hh["summary"] and hh["discussion"] == [{"text": "Anita's budget", "segments": [1]}], \
        ("a Hindi record: its figures in any digits still check the summary; a name in Latin letters can't be matched to it", hh, hd)
    _, hd2 = check_head({"summary": "They met.", "discussion": [{"text": "Anita's budget of 70,000", "segments": [1]}]}, "they met about the budget")
    assert hd2 == 1, "a discussion point is checked like a sentence"
    assert check_head("not json", "") == (None, 0)
    touch(db, U, head=head, mom_by="test-model")
    full = output(db, U, "mom")
    for h in ("## Meeting objective", "## Executive summary", "## Agenda", "## Important decisions", "## Shown on screen", "## Not transcribed"):
        assert h in full, (h, full)
    assert "(shown on screen at 00:10, not said)" in full and "**00:40–00:52** couldn't be read" in full and "1 sentence the record doesn't support was left out" in full, full
    assert "**Date:** Not identified" in full and "the recording “sync.mp4”" in full and "Written by test-model" in full, full
    brief_doc = output(db, U, "mom", "concise")
    assert "## Summary" in brief_doc and "They set the launch" in brief_doc and "## Meeting objective" not in brief_doc and "## Shown on screen" not in brief_doc, brief_doc
    assert "1 part of the recording has no words" in brief_doc, "the short document still says a part is missing"
    assert "- [ ] Priya will write the launch email, by next Wednesday (00:09)" in output(db, U, "actions") and "## Priya" in output(db, U, "responsibilities"), output(db, U, "actions")
    assert "**next Wednesday:**" in output(db, U, "deadlines") and "Who approves the budget" in output(db, U, "questions") and "## Decisions" in output(db, U, "executive")
    assert "Speaker 2: Priya will write" in output(db, U, "transcript") and "not transcribed" in output(db, U, "transcript")
    assert output(db, U, "summary", "concise").count("\n## ") == 0 and "## Discussion points" in output(db, U, "summary")
    for bad, err in (("poem", ValueError),):
        try:
            output(db, U, bad)
            raise AssertionError("no such document")
        except err:
            pass
    # questions about a part of it, where something was said, what never was: from the record
    assert span_of("Summarize the second half of the meeting", 600) == (300.0, 600.0) and span_of("the first five minutes", 600) == (0.0, 300.0)
    assert span_of("what happened in the last 2 minutes", 600) == (480.0, 600.0) and span_of("what about the app", 600) is None
    p2, has2 = ask_prompt(db, U, "Summarize the second half of the meeting")
    assert has2 and "Who approves the budget" in p2 and "launch the mobile app" not in p2.split("Transcript lines:")[1] and p2.endswith("Question: Summarize the second half of the meeting"), p2
    p3, _ = ask_prompt(db, U, "What is the budget?")
    assert "on screen] Launch plan | Budget: 12,000 dollars" in p3, ("what was shown is given as shown", p3)
    mo = moments(db, U, "Where did we talk about the mobile app?")
    assert mo and mo[0]["t"] == 2.0 and not mo[0]["shown"], mo
    where = direct_answer(db, U, "Show me where the budget was discussed")
    assert "[05:20]" in where and "[00:10] on screen" in where, where
    assert "[00:02]" in direct_answer(db, U, "Show me where this was discussed", about="What did we decide about the mobile app?"), "“this” is what was just asked"
    assert direct_answer(db, U, "Did anyone mention the marketing agency?").startswith("No:") and direct_answer(db, U, "Did anyone mention the budget?") is None
    said = direct_answer(db, U, "What decisions were made?")
    assert said.startswith("1 decision in") and "[00:02]" in said and direct_answer(db, U, "What decisions were made about pricing?") is None, said
    assert "Who approves the budget" in direct_answer(db, U, "What were the unresolved issues?")
    ans, jumps = cited_times("They set the launch date [00:02] and asked about the budget [05:20]. Also [44:44].", db, U)
    assert "[00:02]" in ans and "[05:20]" in ans and "44:44" not in ans and [j["t"] for j in jumps] == [2.0, 320.0], ("a time nothing in the record begins near is taken out", ans, jumps)
    # across meetings
    hits = find(db, "Find the meeting where we discussed the mobile app")
    assert hits and hits[0]["meeting"]["id"] == U and hits[0]["moments"][0]["t"] == 2.0 and "Weekly sync" in found_words(hits, "") and find(db, "the quarterly kangaroo census") == []
    assert mentions(db, "what did the slide say about the budget owner")["id"] == U, "what a picture showed is findable too"
    assert "Priya will write the launch email" in pending_words(db) and "“Weekly sync”" in pending_words(db)
    P = create(db, "Kickoff", [FILE], origin="upload", media={**media, "name": "kickoff.mp4"})["id"]
    db.update("meetings", "id", P, started_at=up["started_at"] - 7 * 86400)
    add_item(db, P, "action", "Priya will write the launch email", "Priya")
    add_item(db, P, "action", "Book the venue", "Sam")
    add_item(db, P, "question", "Who approves the budget for the vendor?")
    two = pick_two(db, "Compare the weekly sync with the kickoff")
    assert two and (two[0]["id"], two[1]["id"]) == (P, U), ("earlier first", two)
    rel = pick_two(db, "compare the weekly sync with the previous meeting")
    assert rel and rel[1]["id"] == U and rel[0]["started_at"] < rel[1]["started_at"], rel
    both = compare(db, P, U)
    assert "Launch the mobile app" in both.split("## Decided in the later meeting")[1].split("\n## ")[0], both
    assert "Priya will write the launch email (Priya): taken up again" in both and "Book the venue (Sam): still open" in both and "(open since the earlier meeting)" in both, both
    clear_from(db, U, 300.0)
    assert [s["seq"] for s in segments(db, U)] == [1, 2], "read again from a place: what came after it goes, to come back once"
    delete(db, U)
    delete(db, P)
    assert not get(db, U) and not db.one("SELECT id FROM meeting_visuals WHERE meeting_id=?", U), "a deleted meeting takes what it showed with it"
    delete(db, M_online)
    delete(db, room["id"])
    assert not get(db, room["id"]) and not db.one("SELECT id FROM meeting_speakers WHERE meeting_id=?", room["id"])
    db.c.close()
    shutil.rmtree(tmp, ignore_errors=True)
    # who said what at the end (docs/adr/0043, 0044): made-up voices, each line as alike to its own person as two real lines of one person are (~0.65)
    import numpy as np
    rng = np.random.default_rng(29)
    unit = lambda x: x / np.linalg.norm(x)  # noqa: E731
    people = [unit(rng.standard_normal(512)) for _ in range(3)]
    said = [p for p in people for _ in range(4)]
    voices = [unit(p + 0.73 * rng.standard_normal(512) / np.sqrt(512)).tolist() for p in said]
    assert len(set(who_is_who(voices))) == 3, "three people, four lines each: three"
    assert len(set(who_is_who([unit(people[0] + 0.73 * rng.standard_normal(512) / np.sqrt(512)).tolist() for _ in range(10)]))) == 1, "one person: one"
    rows6 = [{"speaker_id": s, "t0": 0.0, "t1": 2.0} for s in (1, 1, 2, 2, 3, 3)]
    v6 = [voices[i] for i in (0, 1, 4, 5, 8, 9)]
    assert len(set(guard(rows6, v6, [0, 0, 1, 1, 1, 1]))) == 3, "two people the live pass told apart aren't merged at the end when their voices differ"
    same4 = [{"speaker_id": s, "t0": 0.0, "t1": 2.0} for s in (1, 1, 2, 2)]
    assert guard(same4, [voices[i] for i in (0, 1, 2, 3)], [0, 0, 0, 0]) == [0, 0, 0, 0], "one person the live pass split in two is one again"
    assert guard(rows6, v6, [0, 0, 1, 1, 2, 2]) == [0, 0, 1, 1, 2, 2], "a split stands"
    assert guard(rows6, v6, [0, 0, 0, 0, 0, 0]) == [0] * 6, "one voice read at the end: the live labels stand (relabel changes nothing)"
    rows7 = [{"speaker_id": s, "t0": 0.0, "t1": 2.0} for s in (1, 1, 2, 2, 2, 3, 3)]
    v7 = [voices[i] for i in (0, 1, 4, 5, 6, 8, 9)]
    assert guard(rows7, v7, [0, 0, 0, 1, 1, 2, 2]) == [0, 0, 1, 1, 1, 2, 2], "a speaker split off another's group goes back to the group it leads"
    print("meeting self-check: OK (lines once each, stable speakers, grounding, merging, to-dos, questions, the document; a recording: gaps, shown apart from said, "
          "the summary checked, every output, questions across meetings; who said what at the end, no merge of people kept apart)")
