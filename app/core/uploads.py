"""Recordings the owner gives Monday: "Upload meeting" (the owner's brief of 2026-11-15, docs/adr/0036). A file on this PC, video or sound, becomes a meeting like a
recorded one: the same engine reads it (core/minutes.py, its "file" source), the same record holds it (core/meeting.py), the same notes and document are taken from it
(minutes.take_notes, compose). Core's side only: nothing here decodes or hears anything.

One recording at a time, in the order given:
    queued → reading (its lines stored as they come, its checkpoint kept) → looking (the words its pictures show, read on this PC) → noting → writing → complete
    incomplete: read, but something is missing and said (a part that couldn't be read, no model for the summary); failed: it couldn't be read at all, and why;
    cancelled: the owner stopped it. Either way what was read is kept, and Retry goes on from where it stopped.

What the owner was promised:
- Nothing joins a meeting and nothing is recorded here: Monday only reads a file the owner chose (the route is the window's own).
- The file is read where it is and stays theirs: never copied, moved, changed or deleted. Monday keeps its words (the database) and the few pictures it read words from
  (data/meetings/<id>/frames, this Windows user only), and deletes those with the meeting.
- The whole recording is read, from the file itself, never whole in memory. A stop (Cancel, Monday closing, a MOM being recorded: one reader at a time on this PC) leaves
  the checkpoint, and the reading goes on from there with no line twice.
- A part that can't be read is a row with its times and why (failed / unclear): said, never guessed, never skipped in silence. "Read those parts again" reads only them.
- What a picture shows is kept apart from what was said. Its words are read by Windows' own OCR on this PC; a subtitle of what is being said is not a second source.
- Who reads the words is the owner's setting `minutes_model`, as for a recorded MOM: no file and no sound ever leaves this PC, a transcript only by that setting.

    python -m core.uploads --check     self-check with a stand-in engine (no PyAV, no Whisper, no OCR, no model)
"""
import asyncio
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

from . import meeting as M
from . import minutes as MIN

READ_TRIES = 3                 # an engine that dies under a reading is started again from the checkpoint this many times, then the recording says it failed
ENGINE_SILENT_S = 180          # an engine that says nothing for this long is stuck (it says where it is every second): taken as dead
TICK_S = 1.0                   # the page is told where a reading is at most this often...
CHANGED_S = 2.0                # ...and that there are new lines at most this often
MIN_FREE_GB = 1.8              # under this much memory Windows can still promise, the reader isn't started: it waits, and says so. Measured 2026-11-16 (Windows' own
                               # counters): the reader's promise peaks at 0.8 GB with Whisper small (minutes.engine_env); the rest is left for the PC's other programs
WAIT_S = 20.0                  # how often a recording that waits (for memory, for a MOM being recorded) looks again
START_AFTER_S = 45.0           # after Monday starts, recordings it was reading go on this much later (the start is busy)
SHOWN_MIN_WORDS = 4            # a picture with fewer readable words than this shows nothing worth keeping
SHOWN_MAX_CHARS = 4000         # a dense screen's words are kept up to this
SUBTITLE_STRETCH_S = 12.0      # a picture up no longer than this may be carrying subtitles (they change every few seconds); a slide left up longer isn't checked for them
SUBTITLE_SLACK_S = 3.0         # ...subtitles of what is said within this long of the picture
NOTES_TRIES = 2                # a window no model could read is tried this many times, then passed over (the document's model reads its lines again)
NOTES_GIVE_UP = 2              # this many times in a row no model answered at all: none is there, and the notes wait for Retry
STAGES = ("reading", "looking", "noting", "writing")
MODES = ("resume", "gaps", "again")


class UploadError(Exception):
    """This recording can't go on, said in plain words: its status becomes "failed" with them."""


class Stopped(Exception):
    """This recording's work was stopped on purpose: "cancel" (the owner), "yield" (a MOM is being recorded: it waits), "closing" (Monday is closing)."""


def title_of(name):
    """A recording's title until the owner gives one: its file's name, without the ending."""
    return (" ".join(re.sub(r"[_]+", " ", Path(str(name or "")).stem).split()) or "Recording")[:M.TITLE_MAX]


async def windows_ocr(path):
    """A picture's words, read on this PC by Windows' own OCR (core/computer.py), top to bottom. Nothing leaves the PC."""
    from PIL import Image
    from . import computer
    with Image.open(path) as img:
        lines = await computer.ocr(img)
    return "\n".join(t for t in (str(ln.get("text") or "").strip() for ln in lines) if t)


def _judge(text, near, brief, kept):
    """A picture's words as shown (shown_words), and which kept picture already showed them (its index, or None)."""
    text = shown_words(text, near, brief)
    return text, next((i for i, k in enumerate(kept) if M.same_words(k, text)), None)


def shown_words(text, near, brief=True):
    """What a picture shows. brief (it was up only a few seconds): without the lines that are, word for word, what is being said then (near: the transcript's lines
    around it): subtitles. A slide left up is never thinned: its points may well be talked about."""
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    return "\n".join(ln for ln in lines if not (brief and M.is_caption(ln, near)))[:SHOWN_MAX_CHARS]


class Uploads:
    """The recordings waiting and the one being read. status() and a MEETING_PROGRESS event are what every surface shows; nothing else is reported."""

    def __init__(self, core, python=None, ocr=None, probe=None):
        self.core, self.python = core, python
        self.ocr = ocr or windows_ocr
        self.probe = probe or (lambda path: MIN.probe_media(path, self.python))
        self.proc = self.task = None
        self.active, self.why_stop, self.live = None, None, {}
        self.reread = {}          # {meeting: [[t0, t1], …]}: only these stretches are read next
        self.relook = set()       # meetings whose pictures are looked at again after their parts are read again (a look that had failed)
        self.told = self.changed = 0.0

    # -- where things are ------------------------------------------------------------------------------------------------------------------
    def folder(self, mid):
        return Path(self.core.db.path).parent / "meetings" / mid

    def _setting(self, key):
        try:
            return self.core.db.setting(key, None)
        except Exception:
            return None

    def _language(self):
        v = str(self._setting("minutes_language") or os.environ.get("MONDAY_MINUTES_LANGUAGE") or "").strip().lower()
        return None if v in ("", "auto", "any", "every") else v

    def _languages(self):
        return [] if self._language() else MIN.candidates_of(self._setting("minutes_languages") or os.environ.get("MONDAY_MINUTES_LANGUAGES"), MIN.pc_languages())

    def view(self, m):
        """One recording as a surface shows it: its step in words, and how far that step is (None where no honest number exists: writing, a file with no length)."""
        live = self.live if self.active == m["id"] else {}
        stage = m.get("stage") if m.get("status") in ("queued", "processing") else None
        total = float(m.get("seconds") or (m.get("media") or {}).get("duration") or 0.0)
        part = live.get("part")
        if stage in ("queued", "reading") and total > 0 and part is None:
            part = min(1.0, float(m.get("read_to") or 0.0) / total)
        media = m.get("media") or {}
        return {"id": m["id"], "title": m["title"], "status": m["status"], "stage": stage, "words": live.get("note") or M.STAGE_WORDS.get(stage or ""), "part": part,
                "read_to": float(m.get("read_to") or 0.0), "seconds": total, "lines": live.get("lines"), "error": m.get("error"), "name": media.get("name"),
                "size": media.get("size"), "video": bool(media.get("video")), "audio": bool(media.get("audio"))}

    def status(self):
        db = self.core.db
        rows = db.all("SELECT * FROM meetings WHERE origin='upload' AND status IN ('queued','processing') ORDER BY started_at")
        return {"active": self.active, "jobs": [self.view(r) for r in rows]}

    def _say(self, mid, force=True, **extra):
        """MEETING_PROGRESS: where one recording is (live, never kept in the event log, never with a meeting's words)."""
        now = time.monotonic()
        if not force and now - self.told < TICK_S:
            return
        self.told = now
        m = M.get(self.core.db, mid)
        if m:
            self.core.emit("MEETING_PROGRESS", {**self.view(m), **extra}, persist=False)

    def _lines_changed(self, mid, force=False):
        now = time.monotonic()
        if force or now - self.changed >= CHANGED_S:
            self.changed = now
            self.core.emit("MEETING_CHANGED", {"id": mid, "reading": not force}, persist=False)  # (reading: more lines are coming; an open page needn't redraw for each)

    # -- the owner's acts -------------------------------------------------------------------------------------------------------------------
    async def add(self, path, title=None):
        """A recording given to Monday -> {"ok": True, "meeting", "title", "media"}, or {"ok": False, "why"} (and "meeting" when it is already here). The file is opened once
        to see what it holds; what is taken is what FFmpeg finds sound or a picture in, whatever its name says."""
        p = str(path or "").strip().strip('"')
        if not p:
            return {"ok": False, "why": "Choose a recording first."}
        try:
            info = await self.probe(os.path.abspath(os.path.expanduser(p)))
        except MIN.MediaError as e:
            return {"ok": False, "why": str(e)}
        db = self.core.db
        key = lambda md: (os.path.normcase(str((md or {}).get("path") or "")), (md or {}).get("size"), round(float((md or {}).get("mtime") or 0)))  # noqa: E731
        same = next((m for m in db.all("SELECT id, title, media FROM meetings WHERE origin='upload' ORDER BY started_at DESC LIMIT 500") if key(m.get("media")) == key(info)), None)
        if same:
            return {"ok": False, "again": True, "meeting": same["id"], "why": f"That recording is already here as “{same['title']}”."}
        t = " ".join(str(title or "").split())[:M.TITLE_MAX] or title_of(info.get("name"))
        m = M.create(db, t, [M.FILE], origin="upload", media=info, held_at=info.get("made_at"))
        protect = getattr(getattr(self.core, "minutes", None), "_protect", None)
        if protect:
            protect(m["id"])  # (its folder: this Windows user only, as a recorded MOM's)
        self._say(m["id"], added=True)
        self.kick()
        return {"ok": True, "meeting": m["id"], "title": t, "media": info}

    async def cancel(self, mid):
        """Stop reading a recording. What was read is kept, and its checkpoint: Retry goes on from there."""
        db = self.core.db
        m = M.get(db, mid)
        if not m or not M.is_upload(m):
            return {"ok": False, "why": "No such recording."}
        if self.active == mid:
            self.why_stop = "cancel"
            await self._stop_task()  # (the worker first: a reader killed first gives EOF, and the worker would go on to the next recording and be cancelled under it)
            await self._kill()
            self.kick()
            return {"ok": True, "meeting": mid}
        if m["status"] == "queued":
            if self.reread.pop(mid, None) is not None:  # (parts waiting to be read again: it is as it was, read to its end, its holes still there)
                self.relook.discard(mid)
                M.touch(db, mid, status="incomplete", stage=None, error="Reading those parts again was stopped: they are still to be read.")
            else:
                M.touch(db, mid, status="cancelled", error=None)
            self._say(mid, done=True)
            return {"ok": True, "meeting": mid}
        return {"ok": False, "why": "That recording isn't being read right now."}

    async def retry(self, mid, mode="resume"):
        """A recording taken up again. "resume": from where it stopped (its checkpoint; a finished one: its notes and document written again); "gaps": only the parts that
        couldn't be read; "again": from the start, what was read before thrown away."""
        db = self.core.db
        m = M.get(db, mid)
        if not m or not M.is_upload(m):
            return {"ok": False, "why": "No such recording."}
        if m["status"] in ("queued", "processing"):
            return {"ok": False, "why": "It is being read already."}
        if mode not in MODES:
            return {"ok": False, "why": f"Retry is one of: {', '.join(MODES)}."}
        done = m["status"] in ("complete", "incomplete")  # (read to its end; cancelled or failed ones stopped somewhere, and a queued one cancelled was never read)
        self.reread.pop(mid, None)  # (whatever an earlier Retry left: this one decides what is read)
        self.relook.discard(mid)
        stage = m.get("stage") if m.get("stage") in STAGES else (None if done else "reading")
        if mode == "again":
            for t in ("meeting_items", "meeting_segments", "meeting_speakers", "meeting_visuals"):
                db.c.execute(f"DELETE FROM {t} WHERE meeting_id=?", (mid,))
            shutil.rmtree(self.folder(mid) / "frames", ignore_errors=True)
            M.touch(db, mid, read_to=0.0, extracted_to=0, mom=None, mom_by=None, head=None, mom_edited=0, notes_by=None)
            stage = "reading"
        elif mode == "gaps":
            if not done:  # (only its holes would be read, and everything after where it stopped would stay unread and unsaid)
                return {"ok": False, "why": "It isn't read to its end yet: Retry goes on from where it stopped."}
            holes = M.gaps(db, mid)
            if not holes:
                return {"ok": False, "why": "No part of it is waiting to be read again."}
            self.reread[mid] = [[max(0.0, h["t0"] - 0.3), h["t1"] + 0.3] for h in holes]
            if m.get("stage") == "looking":  # (its pictures couldn't be read last time: they are looked at again after the parts)
                self.relook.add(mid)
            stage = "reading"
        elif stage is None:  # it had gone through every step: its notes and its document again (a model may answer now)
            if not m.get("notes_by"):  # (no model ever read it: the whole of it is given to one; what the rules noted stays, and a repeat adds nothing)
                M.touch(db, mid, extracted_to=0)
                db.c.execute("UPDATE meeting_visuals SET noted=0 WHERE meeting_id=?", (mid,))
            stage = "noting"
        M.touch(db, mid, status="queued", stage=stage, error=None)
        self._say(mid, added=True)
        self.kick()
        return {"ok": True, "meeting": mid, "stage": stage}

    def recover(self):
        """At Core's start: a recording that was being read when Monday closed goes on by itself from its checkpoint (reading a file the owner gave isn't recording: nothing
        is heard, nothing starts that they didn't start). -> the ids waiting."""
        db = self.core.db
        for r in db.all("SELECT id FROM meetings WHERE origin='upload' AND status='processing'"):
            M.touch(db, r["id"], status="queued", error=None)
        ids = [r["id"] for r in db.all("SELECT id FROM meetings WHERE origin='upload' AND status='queued' ORDER BY started_at")]
        if ids:
            print(time.strftime("%H:%M:%S"), f"uploads: {len(ids)} recording(s) go on being read: {', '.join(ids)}", flush=True)
        return ids

    def kick(self):
        """The worker running, if there is anything to read."""
        if self.task is None or self.task.done():
            self.task = asyncio.ensure_future(self._run())

    async def close(self):
        """Monday is closing: the reader stops where it is; the recording stays "processing" for `recover`."""
        self.why_stop = "closing"
        await self._stop_task()
        await self._kill()

    async def _stop_task(self):
        if self.task and not self.task.done():
            self.task.cancel()
            try:
                await asyncio.wait_for(self.task, 10)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass

    # -- the worker --------------------------------------------------------------------------------------------------------------------------
    def _hold(self, m):
        """Why this recording must wait before its reader starts, or None."""
        if (m.get("stage") or "queued") not in ("queued", "reading", "looking"):
            return None  # (its notes and its document need no reader)
        mins = getattr(self.core, "minutes", None)
        if mins is not None and (mins.on or mins.state == "stopping"):
            return "Waiting for the MOM being recorded: one reader at a time on this PC"
        free = MIN.free_commit_gb()
        if free is not None and free < MIN_FREE_GB:
            return f"Waiting for memory: {free:.1f} GB is free and the reader needs about {MIN_FREE_GB:g}"
        return None

    async def _run(self):
        db = self.core.db
        while True:
            m = db.one("SELECT * FROM meetings WHERE origin='upload' AND status='queued' ORDER BY started_at LIMIT 1")
            if not m:
                return
            why = self._hold(m)
            if why:
                self.active, self.live = m["id"], {"note": why}
                self._say(m["id"])
                self.active = None
                await asyncio.sleep(WAIT_S)
                continue
            await self._process(m["id"])

    def _check(self):
        """Between steps: stop if the owner said so, set this recording aside if a MOM started recording."""
        if self.why_stop:
            raise Stopped(self.why_stop)
        mins = getattr(self.core, "minutes", None)
        if mins is not None and mins.on and self.proc is not None:
            raise Stopped("yield")

    def _stage(self, mid, stage):
        M.touch(self.core.db, mid, stage=stage)
        self.live.update(part=None, note=None)
        self._say(mid)

    async def _process(self, mid):
        db = self.core.db
        self.active, self.why_stop, self.live = mid, None, {}
        m = M.get(db, mid)
        stage = m.get("stage") if m.get("stage") in STAGES else "reading"
        partial = mid in self.reread
        M.touch(db, mid, status="processing", error=None)
        try:
            if stage == "reading":
                await self._read(mid)
                stage = "noting" if partial and mid not in self.relook else "looking"  # (parts read again: its pictures are as they were, unless their look had failed)
                self.relook.discard(mid)
            if stage == "looking":
                self._stage(mid, "looking")
                await self._look(mid)
                stage = "noting"
            if stage == "noting":
                self._stage(mid, "noting")
                await self._note(mid)
            self._stage(mid, "writing")
            await self._write(mid)
        except (Stopped, asyncio.CancelledError) as e:
            why = e.args[0] if isinstance(e, Stopped) and e.args else (self.why_stop or "closing")
            if why == "cancel":  # (parts being read again: the recording is as it was, read to its end, its holes still there)
                M.touch(db, mid, **({"status": "incomplete", "stage": None, "error": "Reading those parts again was stopped: they are still to be read."} if partial and stage == "reading"
                                    else {"status": "cancelled", "error": None}))
            elif why == "yield":
                M.touch(db, mid, status="queued")
            if isinstance(e, asyncio.CancelledError):
                await self._kill()
                self.active = None
                self._say(mid, done=True)
                raise
        except UploadError as e:
            M.touch(db, mid, **({"status": "incomplete", "stage": None, "error": str(e)} if partial and stage == "reading"
                                else {"status": "failed", "error": str(e)}))
        except Exception as e:  # (Monday's own fault: said as that, the recording keeps what it has)
            print(time.strftime("%H:%M:%S"), f"uploads: {mid} stopped on {e!r}"[:300], flush=True)
            M.touch(db, mid, status="failed", error=f"Monday stopped on its own error while {M.STAGE_WORDS.get(stage, 'reading it').lower()}: {str(e)[:160] or type(e).__name__}")
        await self._kill()
        self.active = None
        self._say(mid, done=True)
        self._lines_changed(mid, force=True)
        done = M.get(db, mid)
        if done and done["status"] in ("complete", "incomplete", "failed"):
            hook = getattr(self.core, "meeting_done", None)
            if hook:
                hook(mid)

    def _send(self, cmd):
        try:
            self.proc.stdin.write((json.dumps(cmd) + "\n").encode())
        except (AttributeError, OSError, RuntimeError):
            pass

    async def _kill(self):
        proc, self.proc = self.proc, None
        if proc is None or proc.returncode is not None:
            return
        try:
            proc.kill()
            await asyncio.wait_for(proc.wait(), 5)
        except (ProcessLookupError, asyncio.TimeoutError, OSError):
            pass

    async def _events(self, mid, until, last_voice=None, frames=None, ranges=False):
        """The engine's words until its `until` event -> that event, or None when it died or went silent. Every line is stored as it comes."""
        db, proc = self.core.db, self.proc
        while proc is not None:
            try:
                line = await asyncio.wait_for(proc.stdout.readline(), ENGINE_SILENT_S)
            except asyncio.TimeoutError:
                print(time.strftime("%H:%M:%S"), f"uploads: the reader said nothing for {ENGINE_SILENT_S} s", flush=True)
                return None
            if not line:
                return None
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            t = ev.get("type")
            if t == "line":
                t0, t1 = float(ev.get("t0") or 0), float(ev.get("t1") or 0)
                if M.covered(db, mid, t0, t1):
                    continue  # (read again after a stop: not written twice)
                sp = M.assign_speaker(db, mid, M.FILE, ev.get("voice"), t0, t1, [M.FILE], db.setting("my_voiceprint", None), last_voice)
                last_voice[M.FILE] = (sp["id"], t1)
                if M.add_segment(db, mid, {**ev, "source": M.FILE}, speaker_id=sp["id"]):
                    self.live["lines"] = (self.live.get("lines") or 0) + 1
                    self._lines_changed(mid)
            elif t in ("unclear", "failed"):
                if not M.covered(db, mid, float(ev.get("t0") or 0), float(ev.get("t1") or 0)):
                    M.add_gap(db, mid, ev.get("seq") or M.next_seq(db, mid) + 1, ev.get("t0") or 0, ev.get("t1") or 0, ev.get("why"), t)
            elif t == "mark" and not ranges:
                M.touch(db, mid, read_to=float(ev.get("t") or 0))
            elif t == "state":
                total = float((M.get(db, mid) or {}).get("seconds") or 0)
                at = float(ev.get("at") if ev.get("stage") == "looking" else ev.get("read_to") or 0)
                self.live["part"] = min(1.0, at / total) if total > 0 and not ranges else None
                self._say(mid, force=False)
                self._check()
            elif t == "media":
                m = M.get(db, mid)
                M.touch(db, mid, media={**(m.get("media") or {}), **{k: ev.get(k) for k in ("duration", "audio", "video", "container")}}, seconds=float(ev.get("duration") or m.get("seconds") or 0))
            elif t == "model":
                M.touch(db, mid, model=ev.get("model"))
            elif t == "frame" and frames is not None:
                frames.append(ev)
            elif t == "error":
                if ev.get("fatal"):
                    raise UploadError(str(ev.get("message") or "The reader gave up."))
                print(time.strftime("%H:%M:%S"), f"uploads: {ev.get('message')}", flush=True)
            elif t == "log":
                print(time.strftime("%H:%M:%S"), ev.get("text"), flush=True)
            elif t == until:
                return ev
        return None

    async def _read(self, mid):
        """The recording through the engine, from its checkpoint (or only the stretches asked for). An engine that dies is started again from the checkpoint."""
        db = self.core.db
        ranges = self.reread.pop(mid, None)
        holes = [h for h in M.gaps(db, mid) if any(h["t0"] < b and h["t1"] > a for a, b in ranges)] if ranges else []
        try:
            await self._read_through(mid, ranges)
        except BaseException as e:  # (a re-read cut short: the holes it hadn't reached are rows again, and a MOM's turn leaves it to be read again after)
            for h in holes:
                still = db.one("SELECT id FROM meeting_segments WHERE meeting_id=? AND status IN ('failed','unclear') AND t0<? AND t1>?", mid, h["t1"], h["t0"])
                if not still and not M.covered(db, mid, h["t0"], h["t1"]):  # (a number of its own: a line read meanwhile may hold its old one)
                    M.add_gap(db, mid, M.next_seq(db, mid) + 1, h["t0"], h["t1"], h["why"], h["status"])
            if ranges and isinstance(e, Stopped) and e.args and e.args[0] == "yield":
                self.reread[mid] = ranges
            raise

    async def _read_through(self, mid, ranges):
        db = self.core.db
        self._stage(mid, "reading")
        last_voice, end = {}, None
        for _ in range(READ_TRIES):
            self._check()
            m = M.get(db, mid)
            path = (m.get("media") or {}).get("path") or ""
            if not os.path.isfile(path):
                raise UploadError(f"The recording isn't where it was ({path}). Put it back and press Retry, or give it to Monday again.")
            start_at = 0.0 if ranges else float(m.get("read_to") or 0.0)
            if ranges:
                for a, b in ranges:
                    M.clear_gaps(db, mid, a, b)  # (they come back if they still can't be read)
            else:
                M.clear_from(db, mid, start_at)  # (what a stop left of the stretch it was in is read again, once)
            self.proc, why = await MIN.spawn_engine(self.python)
            if why:
                raise UploadError(f"The reader didn't start: {why}")
            self._send({"op": "start", "meeting": mid, "spool": str(self.folder(mid) / "spool"), "seq": M.next_seq(db, mid), "t_base": 0, "sources": [M.FILE],
                        "wavs": {M.FILE: path}, "start_at": start_at, "ranges": ranges, "language": self._language(), "languages": self._languages()})
            end = await self._events(mid, "end", last_voice, ranges=bool(ranges))
            if end is not None:
                break
            await self._kill()
            self._check()
            print(time.strftime("%H:%M:%S"), f"uploads: the reader stopped under {mid}; it starts again from {M.clock((M.get(db, mid) or {}).get('read_to') or 0)}", flush=True)
        if end is None:
            raise UploadError("The reader kept stopping, so those parts weren't read again: “Read those parts again” tries once more." if ranges else
                              "The reader kept stopping, so the recording isn't read to its end. What was read is kept: Retry goes on from there.")
        m = M.get(db, mid)
        if not ranges:
            M.touch(db, mid, read_to=float(m.get("seconds") or end.get("seconds") or m.get("read_to") or 0), seconds=float(m.get("seconds") or end.get("seconds") or 0))
        await MIN.reread_speakers(db, mid)  # (every line known: who said what read again over all of them, docs/adr/0043; then a few words too short to
        #                                    carry a voice go with the neighbour they are nearer to)
        self._lines_changed(mid, force=True)

    async def _look(self, mid):
        """What the recording's pictures show: the engine keeps the last look of each stretch where the picture stays the same; this PC's OCR reads each; one that shows
        too little, only subtitles of what is being said, or what an earlier one showed is dropped. A recording with no picture: nothing to do."""
        db = self.core.db
        m = M.get(db, mid)
        media = m.get("media") or {}
        if not media.get("video") or not os.path.isfile(media.get("path") or ""):
            await self._kill()
            return
        out = self.folder(mid) / "frames"
        db.c.execute("DELETE FROM meeting_visuals WHERE meeting_id=?", (mid,))
        shutil.rmtree(out, ignore_errors=True)
        if self.proc is None or self.proc.returncode is not None:
            self.proc, why = await MIN.spawn_engine(self.python)
            if why:
                self.live["look"] = f"Its pictures weren't looked at: {why}"
                return
        frames = []
        self._send({"op": "frames", "path": media["path"], "out": str(out), "every": MIN.LOOK_EVERY_S})
        end = await self._events(mid, "frames_end", {}, frames)
        await self._kill()  # (the engine's memory is free before the pictures are read)
        self._check()
        if end is None or end.get("error"):
            why = re.sub(r"^\[Errno \d+\]\s*", "", str((end or {}).get("error") or "")).split(": '")[0].strip()
            self.live["look"] = "Its pictures couldn't be looked at" + (f" ({why})." if why else " (the reader stopped).")
            return
        rows, kept, unread, prev = M.segments(db, mid), [], 0, None
        for i, f in enumerate(frames):
            self._check()
            try:
                text = await self.ocr(f["image"])
            except Exception as e:
                unread += 1
                text = ""
                if unread == 1:
                    print(time.strftime("%H:%M:%S"), f"uploads: a picture wasn't read: {e!r}"[:200], flush=True)
            near = [r["text"] for r in rows if r["t1"] >= f["t0"] - SUBTITLE_SLACK_S and r["t0"] <= f["t1"] + SUBTITLE_SLACK_S]
            text, again = await asyncio.to_thread(_judge, text, near, float(f["t1"]) - float(f["t0"]) <= SUBTITLE_STRETCH_S, [k["text"] for k in kept])  # (difflib, off Core's loop)
            again = kept[again] if again is not None else None
            if len(re.findall(r"[^\W_]{2,}", text)) < SHOWN_MIN_WORDS or again:
                if again is not None and again is prev:  # (the same slide, still up: the picture just before it was this one)
                    prev["t1"] = float(f["t1"])
                    db.update("meeting_visuals", "id", again["id"], t1=float(f["t1"]))
                else:
                    prev = None  # (shown again after something else was: what it showed is kept once, and its first stretch isn't stretched over the others)
                try:
                    os.unlink(f["image"])
                except OSError:
                    pass
            else:
                prev = M.add_visual(db, mid, f["t0"], f["t1"], text, image=str(Path(f["image"]).relative_to(self.folder(mid))).replace("\\", "/"))
                kept.append(prev)
            self.live["part"] = (i + 1) / len(frames)
            self._say(mid, force=False)
        if unread and unread == len(frames):
            self.live["look"] = "Its pictures couldn't be read on this PC (Windows' OCR didn't answer)."

    async def _note(self, mid):
        """The notes, a window of lines at a time until every line is read (minutes.take_notes: the same as a MOM being recorded). -> False when no model is there."""
        db = self.core.db
        fails = silent = 0
        total = db.one("SELECT COUNT(*) AS n FROM meeting_segments WHERE meeting_id=? AND status='final'", mid)["n"] or 0
        while True:
            self._check()
            state, _a, _u, _by, window, upto = await MIN.take_notes(self.core, mid, "final")
            if state == "none":
                return True
            if state == "read":
                fails = silent = 0
            else:
                fails += 1
                silent = silent + 1 if state == "no_model" else 0
                if silent >= NOTES_GIVE_UP:  # none is there: the rest is read by the rules alone (M.propose), and Retry gives the whole of it to a model when one answers
                    self.live["notes"] = "No model answered: its notes hold only what the plainest sentences say, and its summary isn't written yet."
                    while window is not None and (window or getattr(window, "shown", None)):
                        MIN.pass_over(db, mid, window, upto)
                        prompt, window, upto = M.extract_prompt(db, mid, (M.get(db, mid) or {}).get("extracted_to") or 0)
                        if not prompt:
                            break
                        M.merge(db, mid, {"add": M.propose(window)}, window, by=2)
                    return False
                if fails >= NOTES_TRIES:
                    MIN.pass_over(db, mid, window, upto)
                    fails = 0
            if total:
                read = db.one("SELECT COUNT(*) AS n FROM meeting_segments WHERE meeting_id=? AND status='final' AND id<=?", mid, (M.get(db, mid) or {}).get("extracted_to") or 0)["n"]
                self.live["part"] = min(1.0, read / total)
            self._say(mid, force=False)

    async def _write(self, mid):
        """The document (minutes.compose) and what the recording's status says: complete only when it is read to its end, every part of it, and its summary is written."""
        db = self.core.db
        self._check()
        doc, head, by = await MIN.compose(self.core, mid)
        m = M.get(db, mid)
        rows = M.segments(db, mid)
        shown = [v for v in M.visuals(db, mid) if v.get("words")]
        failed = [h for h in M.gaps(db, mid) if h["status"] == "failed"]
        why = []
        empty = not rows and not shown
        if empty and not failed:
            media = m.get("media") or {}
            why.append("This recording has no sound in it, and nothing readable is shown in it." if not media.get("audio") else "No words were heard in this recording.")
        elif head is None and not empty:
            why.append(self.live.get("notes") or "No model answered to write the summary; the transcript and the notes are kept.")
        if failed:
            why.append(f"{len(failed)} part{'s' if len(failed) != 1 else ''} of it couldn't be read ({', '.join(M.clock(h['t0']) + '–' + M.clock(h['t1']) for h in failed[:4])}"
                       f"{'…' if len(failed) > 4 else ''}): “Read those parts again” tries them once more.")
        look = self.live.get("look")
        if look:
            why.append(look)
        status = "complete" if not failed and not look and (empty or head is not None) else "incomplete"
        doc_cols = {} if m.get("mom_edited") else {"mom": doc, "mom_by": by, "mom_edited": 0}  # (a MOM the owner rewrote stays theirs; the page offers to write it again)
        M.touch(db, mid, status=status, stage="looking" if look else None, head=head, ended_at=time.time(), error=" ".join(why) or None, **doc_cols)  # (a look that failed: Retry looks again)


if __name__ == "__main__":
    import tempfile
    import types
    if "--check" not in sys.argv:
        sys.exit(0)
    from .db import DB
    tmp = tempfile.mkdtemp(prefix="monday-uploads-")
    db = DB(Path(tmp) / "m.db")
    assert title_of("Weekly_sync 2026-11-10.final.mp4") == "Weekly sync 2026-11-10.final" and title_of("") == "Recording"
    said_now = ["We decided to launch the mobile app on the fifteenth of December."]
    assert shown_words("Launch plan\nWe decided to launch the mobile app\nBudget: 12,000 dollars", said_now) == "Launch plan\nBudget: 12,000 dollars", "a subtitle of what is being said is not what a slide shows"

    # a stand-in engine: it speaks the protocol for a "recording" of 100 s that says a line every 10 s (no PyAV, no Whisper). FAKE_MODE: slow (a line a tick, for a cancel),
    # die (once, after its third line), hole (40 to 50 s can't be read), mute (no sound in it), nomodel (nothing: the model stand-in decides)
    FAKE = r'''
import json, os, sys, time
def send(o): sys.stdout.write(json.dumps(o) + "\n"); sys.stdout.flush()
LINES = ["Good morning, let's start with the website.", "We decided to launch the mobile app on the fifteenth of December.", "Priya will write the launch email by next Wednesday.",
         "The payment gateway is still a risk.", "Who approves the budget for the vendor?", "I will call the client tomorrow.", "Let's keep the old logo for now.",
         "Rahul will fix the login page.", "The budget is twelve thousand dollars.", "Thanks everyone, see you on Tuesday."]
mode = os.environ.get("FAKE_MODE", "")
send({"type": "ready"})
for line in sys.stdin:
    cmd = json.loads(line)
    op = cmd.get("op")
    if op == "start":
        if mode == "dead":
            os._exit(9)
        log = os.path.join(os.path.dirname(cmd["spool"]), "starts.log")
        os.makedirs(os.path.dirname(log), exist_ok=True)
        open(log, "a").write(json.dumps({"start_at": cmd.get("start_at"), "ranges": cmd.get("ranges"), "seq": cmd.get("seq")}) + "\n")
        send({"type": "media", "duration": 100.0, "audio": None if mode == "mute" else {"codec": "aac"}, "video": None if mode == "allfail" else {"codec": "h264"}, "container": "mov"})
        send({"type": "model", "model": "small", "speakers": True})
        if mode == "allfail":
            send({"type": "failed", "seq": int(cmd.get("seq") or 0) + 1, "t0": 0.0, "t1": 100.0, "why": "mkl_malloc: failed to allocate memory"})
            send({"type": "mark", "t": 100.0})
            send({"type": "end", "seconds": 100.0, "lines": 0})
            continue
        if mode == "mute":
            send({"type": "source", "source": "file", "state": "none", "words": "this recording has no sound in it"})
            send({"type": "end", "seconds": 100.0, "lines": 0})
            continue
        seq, spans = int(cmd.get("seq") or 0), cmd.get("ranges") or [[float(cmd.get("start_at") or 0), 100.0]]
        flag = os.path.join(os.path.dirname(cmd["spool"]), "died")
        for a, b in spans:
            for i, text in enumerate(LINES):
                t0 = i * 10 + 1.0
                if not (a <= t0 < b):
                    if i == 6 and a <= t0 + 6.5 < b:  # (only the unclear stretch after this line was asked for: it still can't be read)
                        seq += 1
                        send({"type": "unclear", "seq": seq, "t0": t0 + 6.5, "t1": t0 + 7.5, "why": "too unsure"})
                    continue
                if mode == "hole" and i == 4 and not cmd.get("ranges"):
                    seq += 1
                    send({"type": "failed", "seq": seq, "t0": 40.0, "t1": 50.0, "why": "mkl_malloc: failed to allocate memory"})
                    send({"type": "mark", "t": 50.0})
                    continue
                if mode == "die" and i == 3 and not os.path.exists(flag):
                    open(flag, "w").close()
                    seq += 1
                    send({"type": "line", "seq": seq, "source": "file", "t0": t0, "t1": t0 + 6, "text": text, "lang": "en", "confidence": .9, "voice": [1.0, 0.0] if i % 2 else [0.0, 1.0]})
                    sys.stdout.flush(); os._exit(9)   # (its line was given out, its mark never was: the stretch is read again)
                seq += 1
                send({"type": "line", "seq": seq, "source": "file", "t0": t0, "t1": t0 + 6, "text": text, "lang": "en", "confidence": .9, "voice": [1.0, 0.0] if i % 2 else [0.0, 1.0]})
                if i == 6:
                    seq += 1
                    send({"type": "unclear", "seq": seq, "t0": t0 + 6.5, "t1": t0 + 7.5, "why": "too unsure"})
                send({"type": "mark", "t": t0 + 9})
                send({"type": "state", "seconds": t0 + 9, "read_to": t0 + 9, "queue": 0, "reading": True})
                if mode == "slow":
                    time.sleep(0.15)
        send({"type": "end", "seconds": 100.0, "lines": len(LINES)})
    elif op == "frames":
        os.makedirs(cmd["out"], exist_ok=True)
        for t0, t1, name in ((0.0, 10.0, "title"), (10.0, 30.0, "plan"), (30.0, 40.0, "plan2"), (40.0, 50.0, "subtitle"), (50.0, 60.0, "face"), (60.0, 70.0, "plan3"), (70.0, 100.0, "thanks")):
            p = os.path.join(cmd["out"], name + ".jpg")
            open(p, "wb").close()
            send({"type": "frame", "t0": t0, "t1": t1, "at": t0, "image": p, "w": 1280, "h": 720})
        send({"type": "state", "stage": "looking", "at": 100.0, "seconds": 100.0})
        send({"type": "frames_end", "looks": 50, "kept": 7, "by": "keyframes"})
    elif op == "exit":
        break
'''
    fake = os.path.join(tmp, "fake_reader.py")
    with open(fake, "w", encoding="utf-8") as f:
        f.write(FAKE)
    media_dir = Path(tmp) / "media"
    media_dir.mkdir()

    def recording(name):
        p = media_dir / name
        p.write_bytes(b"not really a video" + name.encode())
        return str(p)

    async def probe(path):
        if path.endswith(".txt"):
            raise MIN.MediaError("That file isn't a recording Monday can read: FFmpeg finds no sound or picture in it.")
        st = os.stat(path)
        return {"name": os.path.basename(path), "path": path, "size": st.st_size, "mtime": st.st_mtime, "container": "mov", "duration": 100.0, "audio": {"codec": "aac"},
                "video": {"codec": "h264", "width": 1280, "height": 720, "fps": 30.0}, "made_at": 1700000000.0 if "dated" in path else None}

    SHOWN = {"title": "Website sync\nAgenda for today and next steps", "plan": "Launch plan\nBudget: 12,000 dollars\nOwner: Priya", "plan2": "Launch plan\nBudget: 12,000 dollars\nOwner: Priya",
             "subtitle": "Who approves the budget for the vendor", "face": "MEN", "plan3": "Launch plan\nBudget: 12,000 dollars\nOwner: Priya", "thanks": "Thank you\nQuestions to Meera before Friday"}

    blind = {"on": False}

    async def ocr(path):
        if blind["on"]:
            raise OSError("no OCR")
        return SHOWN[Path(path).stem]

    events, thinks, done, models = [], [], [], {"on": True}

    async def think(stage, system, user, timeout=None, check=None):
        thinks.append((stage, user))
        if not models["on"]:
            return None, None
        if system == M.EXTRACT_SYSTEM:
            add = []
            for n, kind, text, extra in ((2, "decision", "Launch the mobile app on the fifteenth of December", {}), (3, "action", "Priya will write the launch email", {"owner": "Priya", "due": "next Wednesday"}),
                                         (4, "risk", "The payment gateway is still a risk", {}), (5, "question", "Who approves the budget for the vendor?", {}),
                                         (8, "action", "Rahul will fix the login page", {"owner": "Rahul"}), (9, "decision", "Hire a clown for morale", {})):
                m_ = re.search(rf"\[(\d+)\] [^\n]*{re.escape(text.split()[-1].rstrip('?'))}", user) if kind != "decision" or "clown" not in text else re.search(r"\[(\d+)\]", user)
                if m_:
                    add.append({"kind": kind, "text": text, "segments": [int(m_[1])], **extra})
            s = re.search(r"\[S(\d+) [^\]]*\] Launch plan", user)
            if s:
                add.append({"kind": "fact", "text": "Budget is 12,000 dollars, owner Priya", "visuals": [int(s[1])]})
            return json.dumps({"add": add, "answered": []}), "test-model"
        return json.dumps({"objective": "Plan the launch.", "brief": "They planned the launch.", "summary": "They planned the launch. Anita will pay 90,000 dollars.",
                           "agenda": ["Mobile app launch"], "discussion": [], "next_meeting": None}), "test-model"
    mins = types.SimpleNamespace(on=False, state="idle")
    core = types.SimpleNamespace(db=db, emit=lambda t, d=None, task_id=None, persist=True: events.append((t, d)), meeting_think=think, meeting_done=done.append, minutes=mins)

    async def drive():
        real = asyncio.create_subprocess_exec

        async def spawn(python, *argv, **kw):
            return await real(python, fake, **kw)
        asyncio.create_subprocess_exec = spawn
        global WAIT_S
        WAIT_S = 0.05
        real_free, free = MIN.free_commit_gb, {"gb": 16.0}
        MIN.free_commit_gb = lambda: free["gb"]  # (this check's own memory: what the PC has free at the moment decides nothing here)

        async def finished(up, mid, wait=20):
            for _ in range(int(wait / 0.02)):
                if M.get(db, mid)["status"] not in ("queued", "processing"):
                    if up.task is not None:
                        await asyncio.wait({up.task}, timeout=5)
                    return M.get(db, mid)
                await asyncio.sleep(0.02)
            raise AssertionError(("it never ended", M.get(db, mid)["status"], M.get(db, mid)["stage"]))
        try:
            up = Uploads(core, python=sys.executable, ocr=ocr, probe=probe)
            # not a recording: said, nothing made
            r = await up.add(recording("notes.txt"))
            assert not r["ok"] and "isn't a recording" in r["why"] and not db.all("SELECT id FROM meetings"), r
            assert not (await up.add(""))["ok"]
            # a recording, whole: every line once, its gaps, its pictures apart from its words, its notes grounded, its document checked
            os.environ["FAKE_MODE"] = ""
            r = await up.add(recording("Weekly_sync dated.mp4"))
            assert r["ok"] and r["title"] == "Weekly sync dated" and r["media"]["duration"] == 100.0, r
            A = r["meeting"]
            again = await up.add(str(media_dir / "Weekly_sync dated.mp4"))
            assert not again["ok"] and again["again"] and again["meeting"] == A, ("the same file isn't taken twice", again)
            m = await finished(up, A)
            assert m["status"] == "complete" and m["stage"] is None and m["error"] is None and m["read_to"] == 100.0 and m["origin"] == "upload" and m["held_at"] == 1700000000.0, m
            rows = M.segments(db, A)
            assert len(rows) == 10 and [r_["t0"] for r_ in rows] == sorted(r_["t0"] for r_ in rows) and len({r_["seq"] for r_ in rows}) == 10, "every line, once, in order"
            assert {r_["speaker"] for r_ in rows} == {"Speaker 1", "Speaker 2"}, "its voices told apart, nobody named"
            holes = M.gaps(db, A)
            assert [(h["status"], h["why"]) for h in holes] == [("unclear", "too unsure")] and holes[0]["t0"] == 67.5, holes
            vis = M.visuals(db, A)
            assert [v["text"].splitlines()[0] for v in vis] == ["Website sync", "Launch plan", "Thank you"], ("too little, a subtitle and a repeat are dropped", vis)
            assert vis[1]["t1"] == 40.0 and vis[1]["image"] == "frames/plan.jpg" and (up.folder(A) / "frames" / "plan.jpg").exists(), \
                ("a slide still up is one slide, for longer; shown again after another picture, its first stretch isn't stretched over that one", vis[1]["t1"])
            assert sorted(os.listdir(up.folder(A) / "frames")) == ["plan.jpg", "thanks.jpg", "title.jpg"], "a picture that shows nothing isn't kept"
            its = M.items(db, A)
            NOTED = ["action", "action", "action", "decision", "fact", "question", "risk"]  # (the model's six that stand up, and "I will call the client tomorrow", which it missed and the rules didn't)
            assert sorted(i["kind"] for i in its) == NOTED and not any("clown" in i["text"] for i in its), its
            assert [(i["owner"], i["due"], i["by_model"]) for i in its if "client" in i["text"]] == [("Speaker 2", "tomorrow", 2)], "what a model misses in a plain sentence, the rules propose"
            fact = next(i for i in its if i["kind"] == "fact")
            assert fact["basis"] == "shown" and fact["visuals"] == [vis[1]["id"]] and next(i for i in its if i["owner"] == "Rahul")["basis"] == "spoken"
            assert "## Shown on screen" in m["mom"] and "shown on screen at 00:10, not said" in m["mom"] and "## Not transcribed" in m["mom"] and "| Priya |" in m["mom"], m["mom"]
            assert "Anita" not in m["mom"] and "1 sentence the record doesn't support was left out" in m["mom"] and m["head"]["unverified"] == 1, "the summary is checked against the record"
            assert "the recording's own date" in m["mom"] and "the recording “Weekly_sync dated.mp4”" in m["mom"]
            assert done == [A] and any(t == "MEETING_PROGRESS" and d.get("done") for t, d in events) and any(t == "MEETING_CHANGED" for t, d in events)
            assert not any(t == "MEETING_PROGRESS" and ("text" in d or "mom" in d) for t, d in events), "progress never carries a meeting's words"
            assert all(s == "final" for s, _ in thinks) and up.status() == {"active": None, "jobs": []}
            # the owner stops it: what was read is kept, and Retry goes on from the checkpoint with no line twice
            os.environ["FAKE_MODE"] = "slow"
            B = (await up.add(recording("standup.mp4")))["meeting"]
            for _ in range(400):
                if (M.get(db, B)["read_to"] or 0) >= 20:
                    break
                await asyncio.sleep(0.02)
            assert up.active == B and up.status()["jobs"][0]["stage"] == "reading" and 0 < up.status()["jobs"][0]["part"] < 1, up.status()
            assert (await up.cancel(B))["ok"]
            mb = M.get(db, B)
            assert mb["status"] == "cancelled" and mb["stage"] == "reading" and 20 <= mb["read_to"] < 100 and up.active is None and up.proc is None, mb
            before = len(M.segments(db, B))
            assert before >= 2 and not M.get(db, B)["mom"], "cancelled: no document claimed"
            os.environ["FAKE_MODE"] = ""
            assert (await up.retry(B))["ok"]
            mb = await finished(up, B)
            starts = [json.loads(x) for x in open(up.folder(B) / "starts.log")]
            assert mb["status"] == "complete" and starts[0]["start_at"] == 0.0 and starts[1]["start_at"] >= 20, ("it went on from its checkpoint", starts)
            assert [r_["text"] for r_ in M.segments(db, B)] == [r_["text"] for r_ in rows], "the whole recording, no line twice, none lost"
            assert not (await up.cancel(B))["ok"] and not (await up.retry(B, "sideways"))["ok"], "nothing to stop in a finished one; no such way of reading it again"
            # three waiting: the one being read is cancelled, so is one still waiting; the second is read whole, the waiting one is read from the start on Retry
            os.environ["FAKE_MODE"] = "slow"
            K1, K2, K3 = [(await up.add(recording(n)))["meeting"] for n in ("first.mp4", "second.mp4", "third.mp4")]
            for _ in range(400):
                if up.active == K1 and (M.get(db, K1)["read_to"] or 0) >= 10:
                    break
                await asyncio.sleep(0.02)
            assert (await up.cancel(K3))["ok"] and M.get(db, K3)["status"] == "cancelled"
            assert (await up.cancel(K1))["ok"] and M.get(db, K1)["status"] == "cancelled"
            os.environ["FAKE_MODE"] = ""
            mk = await finished(up, K2)
            assert mk["status"] == "complete" and len(M.segments(db, K2)) == 10, ("the next one isn't cancelled under the one stopped", mk["status"], mk["error"])
            assert not (await up.retry(K1, "gaps"))["ok"], "only a recording read to its end has parts to read again"
            assert (await up.retry(K3))["ok"]
            mk = await finished(up, K3)
            assert mk["status"] == "complete" and len(M.segments(db, K3)) == 10, ("cancelled while it waited: Retry reads it", mk["status"], mk["error"])
            assert (await up.retry(K1))["ok"] and (await finished(up, K1))["status"] == "complete" and len(M.segments(db, K1)) == 10
            # the reader dies under it: started again from the checkpoint by itself
            os.environ["FAKE_MODE"] = "die"
            C = (await up.add(recording("review.mp4")))["meeting"]
            mc = await finished(up, C)
            starts = [json.loads(x) for x in open(up.folder(C) / "starts.log")]
            assert mc["status"] == "complete" and len(starts) == 2 and starts[1]["start_at"] == 30.0, starts
            assert [r_["text"] for r_ in M.segments(db, C)] == [r_["text"] for r_ in rows], "the line it gave out before dying isn't written twice"
            # a part that can't be read: said with its times, the recording isn't called complete, and that part alone is read again
            os.environ["FAKE_MODE"] = "hole"
            D = (await up.add(recording("planning.mp4")))["meeting"]
            md = await finished(up, D)
            assert md["status"] == "incomplete" and "1 part of it couldn't be read (00:40–00:50)" in md["error"] and len(M.segments(db, D)) == 9, md["error"]
            assert "**00:40–00:50** couldn't be read" in md["mom"], "the document says which part is missing"
            shown_d = [v["id"] for v in M.visuals(db, D)]
            assert len(shown_d) == 4, "the subtitle of the part that wasn't heard is all there is of it: kept as shown"
            before_d = [(h["t0"], h["t1"], h["status"]) for h in M.gaps(db, D)]
            os.environ["FAKE_MODE"] = "dead"
            assert (await up.retry(D, "gaps"))["ok"]
            md = await finished(up, D)
            assert md["status"] == "incomplete" and [(h["t0"], h["t1"], h["status"]) for h in M.gaps(db, D)] == before_d and "weren't read again" in md["error"], \
                ("a re-read cut short: its holes are still rows, and it can be tried again", md["status"], md["error"], M.gaps(db, D))
            os.environ["FAKE_MODE"] = ""
            assert (await up.retry(D, "gaps"))["ok"]
            md = await finished(up, D)
            starts = [json.loads(x) for x in open(up.folder(D) / "starts.log")]
            assert md["status"] == "complete" and starts[-1]["ranges"] == [[39.7, 50.3], [67.2, 68.8]] and len(M.segments(db, D)) == 10 and md["read_to"] == 100.0, (md["status"], starts)
            assert [h["status"] for h in M.gaps(db, D)] == ["unclear"] and [v["id"] for v in M.visuals(db, D)] == shown_d, \
                ("what was read is no longer a gap; what still can't be is; its pictures aren't looked at twice", M.gaps(db, D), len(M.visuals(db, D)))
            assert any(i["kind"] == "question" for i in M.items(db, D)), "the part read again is noted too"
            free["gb"] = MIN_FREE_GB - 0.1  # (it waits for memory: a re-read cancelled before it starts)
            assert (await up.retry(D, "gaps"))["ok"] and M.get(db, D)["status"] == "queued"
            await asyncio.sleep(0.1)
            assert (await up.cancel(D))["ok"]
            md = M.get(db, D)
            assert md["status"] == "incomplete" and D not in up.reread and [h["status"] for h in M.gaps(db, D)] == ["unclear"], \
                ("a re-read cancelled before it began leaves it as it was, nothing of it waiting to wipe a later Retry", md["status"], up.reread)
            free["gb"] = 16.0
            # no model: the transcript is whole, the summary isn't claimed; Retry writes it when one answers
            models["on"] = False
            E = (await up.add(recording("retro.mp4")))["meeting"]
            me = await finished(up, E)
            assert me["status"] == "incomplete" and "No model answered" in me["error"] and len(M.segments(db, E)) == 10 and "Not written: no model answered" in me["mom"], me
            ruled = M.items(db, E)
            assert sorted(i["kind"] for i in ruled) == ["action", "action", "action", "decision", "fact", "risk"] and all(i["by_model"] == 2 for i in ruled) and not me["notes_by"], \
                ("with no model its lists still hold what the plainest sentences say; its summary isn't claimed", ruled)
            assert "| Priya |" in me["mom"] and "| next Wednesday |" in me["mom"]
            models["on"] = True
            assert (await up.retry(E))["ok"] and (await finished(up, E))["status"] == "complete" and M.get(db, E)["notes_by"] == "test-model"
            assert sorted(i["kind"] for i in M.items(db, E)) == NOTED, ("a model reads the whole of it then: what the rules had noted isn't noted twice", M.items(db, E))
            assert len([json.loads(x) for x in open(up.folder(E) / "starts.log")]) == 1, "its notes again: the recording isn't read again"
            # no sound in it: its pictures are still read, and it says what it is
            os.environ["FAKE_MODE"] = "mute"
            F = (await up.add(recording("slides only.mp4")))["meeting"]
            mf = await finished(up, F)
            assert mf["status"] == "complete" and not M.segments(db, F) and len(M.visuals(db, F)) == 4 and mf["media"]["audio"] is None, (mf["status"], mf["error"], len(M.visuals(db, F)))
            assert "no sound in it" in mf["mom"] and "## Shown on screen" in mf["mom"] and any(i["basis"] == "shown" for i in M.items(db, F)), mf["mom"]
            os.environ["FAKE_MODE"] = ""
            os.environ["FAKE_MODE"] = "allfail"
            N = (await up.add(recording("noisy.mp3")))["meeting"]
            mn = await finished(up, N)
            assert mn["status"] == "incomplete" and "couldn't be read" in mn["error"] and "No words were heard" not in mn["error"], ("nothing read isn't nothing said", mn["status"], mn["error"])
            os.environ["FAKE_MODE"] = ""
            blind["on"] = True
            L = (await up.add(recording("blind.mp4")))["meeting"]
            ml = await finished(up, L)
            assert ml["status"] == "incomplete" and ml["stage"] == "looking" and not M.visuals(db, L) and "OCR" in ml["error"], (ml["status"], ml["stage"], ml["error"])
            blind["on"] = False
            assert (await up.retry(L))["ok"]
            ml = await finished(up, L)
            assert ml["status"] == "complete" and len(M.visuals(db, L)) == 3 and len([json.loads(x) for x in open(up.folder(L) / "starts.log")]) == 1, \
                ("a failed look: Retry looks again, without reading it again", ml["status"], ml["error"], len(M.visuals(db, L)))
            M.touch(db, L, mom="My own minutes.", mom_edited=1)
            assert (await up.retry(L))["ok"] and (await finished(up, L))["mom"] == "My own minutes.", "a MOM the owner rewrote stays theirs"
            # from the start again
            assert (await up.retry(F, "again"))["ok"] and (await finished(up, F))["status"] == "complete" and len(M.segments(db, F)) == 10
            # the file gone: said, and what there is stays
            gone = recording("gone.mp4")
            mins.on = True
            G = (await up.add(gone))["meeting"]
            await asyncio.sleep(0.2)
            assert M.get(db, G)["status"] == "queued" and up.proc is None and any(t == "MEETING_PROGRESS" and "Waiting for the MOM" in str(d.get("words")) for t, d in events), \
                "a MOM being recorded: the recording waits its turn, and says so"
            os.unlink(gone)
            mins.on = False
            mg = await finished(up, G)
            assert mg["status"] == "failed" and "isn't where it was" in mg["error"], mg
            # Monday closed while it read one: it goes on by itself, from its checkpoint
            H = (await up.add(recording("offsite.mp4")))["meeting"]
            await finished(up, H)
            db.update("meetings", "id", H, status="processing", stage="reading", read_to=50.0, mom=None)
            M.clear_from(db, H, 50.0)
            up2 = Uploads(core, python=sys.executable, ocr=ocr, probe=probe)
            assert up2.recover() == [H] and M.get(db, H)["status"] == "queued"
            up2.kick()
            mh = await finished(up2, H)
            starts = [json.loads(x) for x in open(up2.folder(H) / "starts.log")]
            assert mh["status"] == "complete" and starts[-1]["start_at"] == 50.0 and len(M.segments(db, H)) == 10, starts
            assert up2.recover() == []
            v = up.view(M.get(db, B))
            assert v["stage"] is None and v["name"] == "standup.mp4" and v["video"] and v["audio"] and v["part"] is None, v
            # too little memory for the reader: the recording waits and says so, no reader is started; it is read when there is enough
            free["gb"] = MIN_FREE_GB - 0.1
            J = (await up.add(recording("budget.mp4")))["meeting"]
            await asyncio.sleep(0.2)
            assert M.get(db, J)["status"] == "queued" and up.proc is None and not (up.folder(J) / "starts.log").exists() \
                and any(t == "MEETING_PROGRESS" and d.get("id") == J and f"Waiting for memory: {MIN_FREE_GB - 0.1:.1f} GB is free" in str(d.get("words")) for t, d in events), \
                "under the memory the reader needs, nothing is started and the page is told why"
            free["gb"] = 16.0
            assert (await finished(up, J))["status"] == "complete" and len(M.segments(db, J)) == 10
        finally:
            asyncio.create_subprocess_exec = real
            MIN.free_commit_gb = real_free
    asyncio.run(drive())
    db.c.close()
    shutil.rmtree(tmp, ignore_errors=True)
    print("uploads self-check: OK (a recording read whole: lines once, gaps, pictures apart from words, notes, the summary checked; refused, cancelled and resumed, a reader "
          "that dies, a part read again, no model, no sound, a MOM first, a file gone, Monday closed, too little memory)")
