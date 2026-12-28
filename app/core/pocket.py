"""What the paired phone may do beyond prompts, the screen and files (2026-12-23, docs/adr/0058; the owner: "talking to it from the phone … the clipboard
and notes on the phone"): the routes core/remote.py's listener adds to its allow-list with `routes(remote, app, dev)`. dev(request) has checked the
credential and the rate; each route then asks for the device's right: `control` (what a prompt needs) or `personal` (the clipboard and the notes: off for a
phone paired before the right existed, until the owner switches it on in Settings → Phone).

- POST /remote/voice (control): a finished recording, read into words by the ear Monday already runs (core/stt.py read_clip) and by the owner's own reader.
  It only reads: the phone sends the words through /remote/command like typed ones. The sound is never written to disk; the receipt has lengths, no word.
- GET /remote/clips, /remote/clips/{id}, /remote/clips/{id}/image, POST /remote/clipboard (personal): the copies the notch keeps (data/clips.json,
  core/clips.py) and a text for the PC's clipboard. What looks like a key or a password was never kept there, and is asked again before it is sent.
- GET /remote/notes, /remote/notes/{id}, POST /remote/notes, PATCH /remote/notes/{id} (personal): read, search, write a new one, change one; a change made
  from an older version than the PC's is refused, so neither side loses words. Whiteboards stay on the PC. Nothing is deleted from the phone.
- GET, POST /remote/media (control): what plays, and the media and volume keys, each ruled by router.permit first and checked as the PC's own are.
- POST /remote/agents/say (control): the owner's words for one of their own agent sessions (Monday.write_to, the notch's "Write to").

python -m core.pocket    self-check: the routes against stand-ins; never the owner's clipboard, notes, player or copies.
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Literal

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import board, clips, computer, island, media, mixer, notes, router

VOICE_MAX = 1_000_000            # a recording's bytes: a minute of the phone's AAC is about 240 KB
VOICE_WAIT_S = 90                # the words are waited for this long (the ear may have to start first)
CLIPS_MOST, CLIP_SHOWN = 100, 300  # copies in one answer; the words of each shown in the list
CLIPBOARD_MAX = 100_000          # characters put on the PC's clipboard at once
NOTE_MAX, NOTES_MOST = 200_000, 200
CLIPS_RECEIPT_S = 600            # looking at the copies: one receipt per phone per this many seconds
AGENT_TEXT_MAX = 4000            # monday.NOTE_CHARS
VOLUME_OPS = ("up", "down", "mute", "unmute", "set")
NO_PERSONAL = "this phone may not see your clipboard and notes"


class ClipboardIn(BaseModel):
    text: str = ""


class NoteIn(BaseModel):
    title: str = ""
    body: str = ""


class NoteEditIn(BaseModel):
    title: str | None = None
    body: str | None = None
    base: float                  # the version changed: the note's updated_at as the phone read it


class MediaIn(BaseModel):
    op: Literal["play", "pause", "toggle", "next", "previous", "up", "down", "mute", "unmute", "set"]
    level: int | None = Field(default=None, ge=0, le=100)


class SayIn(BaseModel):
    id: str = ""                 # an Agents row's id: "watched:<key>"
    text: str = ""


def _may(remote, request, d, key, words):
    if not d["capabilities"][key]:
        remote._refuse(request, key, 403, words)


# -- the clipboard's copies ---------------------------------------------------------------------------------------------------------------
def clips_file():
    from . import desktop
    return desktop.STATE.with_name("clips.json")


def clips_now():
    """The copies the notch keeps, newest first. It writes the file in place, so a reading in the middle of a save finds nothing: read again then."""
    import psutil
    path, boot = clips_file(), psutil.boot_time()
    for i in range(3):
        found = island.clips_load(path, boot)
        if found or not path.is_file():
            break
        time.sleep(0.05 * (i < 2))
    return [e for e in found if e.get("kind") == "files" or not clips.looks_secret(e.get("text"))]  # (kept before the rule, or before it knew this pattern)


def past_copies(a):
    """The owner's request for a copy before the one on the clipboard (router._CLIP_BEFORE and its neighbours), from the copies the notch keeps: told
    ("history"), or put back on the clipboard ("restore"). -> a step's result. Pictures and files are told by their size and name."""
    kind, skip, n = a.get("kind"), int(a.get("skip") or 0), int(a.get("n") or 1)
    found = sorted((e for e in clips_now() if not computer.looks_secret(str(e.get("text") or ""))), key=lambda e: e.get("at") or 0, reverse=True)
    if skip and found and found[0].get("kind") not in ("image", "files"):
        on = computer.clipboard_text()  # what is on the clipboard may not have been kept (a password): then the newest kept one is the one before it
        if on is not None and on.strip() != str(found[0].get("text") or "").strip():
            skip -= 1
    day = time.strftime("%Y%m%d")
    found = [e for e in found if (not kind or (e.get("kind") or "text") == kind) and (not a.get("today") or time.strftime("%Y%m%d", time.localtime(e.get("at") or 0)) == day)][skip:skip + n]
    name = {"link": "link", "image": "picture", "files": "file"}.get(kind, "copy")
    if not found:
        return computer.done(f"I don't have {'an earlier copy' if skip else f'a {name} you copied'}{' today' if a.get('today') else ''}. I keep copies from when this PC started, and never one that looks like a password or key.", verified=True)
    when = lambda e: (lambda s: "just now" if s == "now" else s if s == "yesterday" else f"{s} ago")(island.ago(e.get("at") or 0))  # noqa: E731
    e = found[0]
    if a.get("op") == "restore":
        if e.get("kind") == "files":
            return computer.failed(f"That copy was {clips.words_of(e)}, and I can only put words and pictures back. Pick it on the clipboard page of my notch instead.")
        if e.get("kind") == "image":
            p = clip_picture(e)
            if not p:
                return computer.failed("I don't have that picture any more.")
            from PIL import Image
            with Image.open(p) as img:
                computer.set_clipboard_picture(img)
            return computer.done(f"The picture you copied {when(e)} is on the clipboard again.", verified=True)
        computer.set_clipboard(str(e.get("text") or ""))
        return computer.done(f"On the clipboard again: “{clips.words_of(e)}”.", verified=computer.clipboard_text() == str(e.get("text") or ""))
    if n == 1:
        words = clips.words_of(e) if e.get("kind") in ("image", "files") else str(e.get("text") or "")
        return computer.done(f"{'Before that you copied' if a.get('skip') else f'The last {name} you copied'} ({when(e)}):\n{words[:1500]}{'…' if len(words) > 1500 else ''}", verified=True)
    many = f"The {len(found)} {name.replace('copy', 'thing')}s you copied last" if len(found) > 1 else f"The only {name} I have"
    return computer.done(f"{many}{', today' if a.get('today') else ''}:\n" + "\n".join(f"{i}. {clips.words_of(x)} · {when(x)}" for i, x in enumerate(found, 1)), verified=True)


def clip_row(e):
    text = "" if e.get("kind") in ("image", "files") else str(e.get("text") or "")
    return {"id": e.get("id"), "kind": e.get("kind") or "text", "at": e.get("at"), "pinned": bool(e.get("pinned")), "line": clips.words_of(e),
            "text": text[:CLIP_SHOWN], "more": len(text) > CLIP_SHOWN, "w": e.get("w"), "h": e.get("h"), "size": e.get("size"),
            "files": [{"name": f.get("name"), "size": f.get("size")} for f in e.get("files") or []]}


def clip_picture(e):
    """The file of a copied picture, only when it is one of the copies' own (inside clips.CLIPS_DIR), or None."""
    name = str(e.get("image") or "")
    if not name or Path(name).name != name:
        return None
    p, home = (clips.CLIPS_DIR / name).resolve(), clips.CLIPS_DIR.resolve()
    return p if p.parent == home and p.is_file() else None


# -- the notes -----------------------------------------------------------------------------------------------------------------------------
def is_board(n):
    return board.TAG in (n.get("tags") or []) or n.get("folder") == board.FOLDER


def note_view(n):
    return {k: n.get(k) for k in ("id", "title", "body", "updated_at", "pinned", "tags", "folder")} | {"board": is_board(n)}


# -- sound ---------------------------------------------------------------------------------------------------------------------------------
async def sound_state():
    """What plays and how loud, as Windows says it now; None where it can't say."""
    try:
        x = (await media.now_playing()).get("media")
    except Exception:
        x = None
    try:
        level, muted = await asyncio.to_thread(mixer.master)
    except (mixer.AudioError, OSError):
        level = muted = None
    return {"media": {k: x.get(k) for k in ("name", "status", "title", "artist")} if x else None, "volume": level, "muted": muted}


def routes(remote, app, dev):
    core, db = remote.core, remote.core.db
    reading, clips_told = set(), {}  # the phones whose recording is being read now; phone -> when its last remote.clips receipt was written

    @app.post("/remote/voice")
    async def voice(request: Request):
        d = await dev(request)
        _may(remote, request, d, "control", "this phone may not send commands")
        if getattr(getattr(core, "minutes", None), "on", False):
            raise HTTPException(409, "A meeting is being recorded: the ear is away until it ends.")
        if d["id"] in reading:
            raise HTTPException(409, "Your PC is still reading the recording before this one.")
        reading.add(d["id"])
        try:
            data = bytearray()
            async for chunk in request.stream():
                data += chunk
                if len(data) > VOICE_MAX:
                    raise HTTPException(413, "That recording is too long: say it in parts.")
            if not data:
                raise HTTPException(400, "The recording is empty.")
            try:
                r = await asyncio.wait_for(core.ear.read_clip(bytes(data)), VOICE_WAIT_S)
            except TimeoutError:
                raise HTTPException(504, "Your PC's ear is still starting. Try again in a moment.")
            except RuntimeError as e:
                raise HTTPException(503, str(e) or "The ear couldn't read that.")
        finally:
            reading.discard(d["id"])
        remote._receipt(None, "remote.voice", "read" if r["text"] else "no words", d, "POST /remote/voice", seconds=r["seconds"], characters=len(r["text"]),
                        reader=r["reader"])
        return r

    @app.get("/remote/clips")
    async def clips_list(request: Request, q: str = "", kind: Literal["text", "image", "files"] | None = None, limit: int = CLIPS_MOST):
        d = await dev(request)
        _may(remote, request, d, "personal", NO_PERSONAL)
        found = island.clips_filter(await asyncio.to_thread(clips_now), q[:200], kind)
        if time.time() - clips_told.get(d["id"], 0) >= CLIPS_RECEIPT_S:
            clips_told[d["id"]] = time.time()
            remote._receipt(None, "remote.clips", "sent", d, "GET /remote/clips", copies=len(found))
        return {"clips": [clip_row(e) for e in found[:max(1, min(limit, CLIPS_MOST))]]}

    async def clip(cid):
        e = next((x for x in await asyncio.to_thread(clips_now) if x.get("id") == cid), None)
        if e is None:
            raise HTTPException(404, "That copy isn't kept on the PC any more.")
        return e

    @app.get("/remote/clips/{cid}")
    async def clip_one(cid: str, request: Request):
        _may(remote, request, await dev(request), "personal", NO_PERSONAL)
        e = await clip(cid)
        return clip_row(e) | {"text": str(e.get("text") or "") if e.get("kind") not in ("image", "files") else "", "more": False}

    @app.get("/remote/clips/{cid}/image")
    async def clip_image(cid: str, request: Request):
        d = await dev(request)
        _may(remote, request, d, "personal", NO_PERSONAL)
        p = clip_picture(await clip(cid))
        if p is None:
            raise HTTPException(404, "That copy has no picture on the PC.")
        remote._receipt(None, "remote.clip_image", "sent", d, "GET /remote/clips/{id}/image", size=p.stat().st_size)
        return FileResponse(p, filename=f"copied-{cid}.png", media_type="image/png")

    @app.post("/remote/clipboard")
    async def clipboard(body: ClipboardIn, request: Request):
        d = await dev(request)
        _may(remote, request, d, "personal", NO_PERSONAL)
        if not body.text.strip():
            raise HTTPException(400, "There's nothing to copy.")
        if len(body.text) > CLIPBOARD_MAX:
            raise HTTPException(413, f"That is {len(body.text):,} characters; the PC's clipboard takes up to {CLIPBOARD_MAX:,} from the phone.")
        try:
            await asyncio.to_thread(computer.set_clipboard, body.text)
        except computer.ComputerError as e:  # another app holds it
            raise HTTPException(409, str(e))
        remote._receipt(None, "remote.clipboard", "success", d, "POST /remote/clipboard", characters=len(body.text))
        return {"ok": True}

    def note_or_404(nid):
        try:
            n = notes.get(db, nid)
        except KeyError:
            n = None
        if n is None or n["deleted"]:
            raise HTTPException(404, "That note isn't on the PC any more.")
        return n

    def saved(n, op, d, route):
        core.emit("NOTE_CHANGED", {"id": n["id"], "op": op, "updated_at": n["updated_at"], "by": f"phone:{d['name']}"}, persist=False)  # (the notch reads it again)
        remote._receipt(None, "remote.note", op, d, route, note=n["id"], characters=len(n["body"] or ""))
        return note_view(n)

    @app.get("/remote/notes")
    async def notes_list(request: Request, q: str = ""):
        _may(remote, request, await dev(request), "personal", NO_PERSONAL)
        rows = [n for n in notes.list_(db, q[:200]) if not is_board(n)][:NOTES_MOST]
        return {"notes": [{k: n[k] for k in ("id", "title", "snippet", "todo", "pinned", "updated_at", "tags", "folder")} for n in rows]}

    @app.get("/remote/notes/{nid}")
    async def note_one(nid: str, request: Request):
        _may(remote, request, await dev(request), "personal", NO_PERSONAL)
        return note_view(note_or_404(nid))

    @app.post("/remote/notes")
    async def note_new(body: NoteIn, request: Request):
        d = await dev(request)
        _may(remote, request, d, "personal", NO_PERSONAL)
        if not (body.title.strip() or body.body.strip()):
            raise HTTPException(400, "The note is empty.")
        if len(body.body) > NOTE_MAX:
            raise HTTPException(413, f"A note from the phone is at most {NOTE_MAX:,} characters.")
        return saved(notes.create(db, body.title, body.body, source="phone"), "create", d, "POST /remote/notes")

    @app.patch("/remote/notes/{nid}")
    async def note_edit(nid: str, body: NoteEditIn, request: Request):
        d = await dev(request)
        _may(remote, request, d, "personal", NO_PERSONAL)
        n = note_or_404(nid)
        if is_board(n):
            raise HTTPException(409, "A whiteboard is drawn on the PC.")
        if len(body.body or "") > NOTE_MAX:
            raise HTTPException(413, f"A note from the phone is at most {NOTE_MAX:,} characters.")
        if abs((n["updated_at"] or 0) - body.base) > 0.001:  # (nothing awaited from here to the write: two saves can't pass it together)
            raise HTTPException(409, "This note changed on the PC meanwhile.")
        fields = {k: v for k, v in (("title", body.title), ("body", body.body)) if v is not None}
        return saved(notes.update(db, nid, fields), "update", d, "PATCH /remote/notes/{id}") if fields else note_view(n)

    @app.get("/remote/media")
    async def media_now(request: Request):
        _may(remote, request, await dev(request), "control", "this phone may not control the PC")
        return await sound_state()

    @app.post("/remote/media")
    async def media_do(body: MediaIn, request: Request):
        d = await dev(request)
        _may(remote, request, d, "control", "this phone may not control the PC")
        loud = body.op in VOLUME_OPS
        if body.op == "set" and body.level is None:
            raise HTTPException(400, "Set the volume to what? 0 to 100.")
        ruled = router.permit({"tool": "computer", "action": "volume" if loud else "media", "args": {"op": body.op, "level": body.level}})
        if ruled["decision"] != "SAFE":
            raise HTTPException(403, ruled["reason"] or "Monday doesn't do that without asking you on the PC.")
        try:
            r = await core.computer.volume(body.op, body.level) if loud else await media.control(body.op) or await core.computer.media(body.op)
        except (computer.ComputerError, OSError) as e:
            raise HTTPException(409, str(e))
        remote._receipt(None, "remote.media", "success" if r.get("ok") else "failed", d, "POST /remote/media", op=body.op)
        return {"ok": bool(r.get("ok")), "text": r.get("text") or "", "verified": r.get("verified")} | await sound_state()

    @app.post("/remote/agents/say")
    async def agent_say(body: SayIn, request: Request):
        d = await dev(request)
        _may(remote, request, d, "control", "this phone may not write to your agents")
        text, key = body.text.strip(), body.id.removeprefix("watched:")
        if not body.id.startswith("watched:"):
            raise HTTPException(404, "That isn't one of your own agent sessions.")
        if not text or len(text) > AGENT_TEXT_MAX:
            raise HTTPException(400, f"Write 1 to {AGENT_TEXT_MAX:,} characters.")
        try:
            r = await core.write_to(key, text)
        except ValueError as e:
            raise HTTPException(404, str(e))
        remote._receipt(None, "remote.say", "queued" if r.get("queued") else "refused", d, "POST /remote/agents/say", characters=len(text))
        return {k: r.get(k) for k in ("queued", "how", "why")}


# -- self-check ---------------------------------------------------------------------------------------------------------------------------
def _selfcheck():
    import json
    import os
    import shutil
    import tempfile
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from .db import DB

    folder = Path(tempfile.mkdtemp(prefix="monday-pocket-", dir=Path(os.environ["MONDAY_DB"]).parent if os.environ.get("MONDAY_DB") else None))
    db, emitted, receipts, heard, said, did = DB(folder / "pocket.db"), [], [], [], [], []

    class Ear:
        answer = {"text": "open Notepad", "reader": "google", "note": None, "seconds": 2.5}

        async def read_clip(self, data):
            heard.append(data)
            if data == b"slow":
                await asyncio.sleep(5)
            if data == b"held":
                await gate.wait()
            if data == b"bad":
                raise RuntimeError("That recording can't be read.")
            return self.answer if data != b"hiss" else {**self.answer, "text": ""}

    class Hands:
        async def volume(self, op, level=None):
            did.append((op, level))
            return {"ok": True, "text": f"Volume {op}", "verified": True}

        async def media(self, op):
            did.append(("key", op))
            return {"ok": True, "text": "Toggled play/pause.", "verified": None}

    async def write_to(key, text):
        if key != "k1":
            raise ValueError("That isn't a session Monday is watching now.")
        said.append(text)
        return {"queued": False, "how": None, "why": "Monday's hooks aren't in your Claude Code"}

    core = SimpleNamespace(db=db, ear=Ear(), computer=Hands(), minutes=SimpleNamespace(on=False), write_to=write_to,
                           emit=lambda t, data, task_id=None, persist=True: emitted.append((t, data, persist)))

    class Remote:
        def __init__(self):
            self.core = core

        def _refuse(self, request, reason, status, detail):
            raise HTTPException(status, detail)

        def _receipt(self, task_id, tool, status, device, route, **more):
            receipts.append((tool, status, {"device": device["name"], "route": route, **more}))

    async def dev(request: Request):
        return {"id": int(request.headers["x-id"]), "name": "Pixel", "capabilities": json.loads(request.headers["x-caps"])}

    app = FastAPI()
    routes(Remote(), app, dev)
    c = TestClient(app)
    all_, none_ = ({"x-id": "1", "x-caps": json.dumps(dict.fromkeys(("approve", "control", "personal"), on))} for on in (True, False))
    old = {"x-id": "2", "x-caps": json.dumps({"approve": True, "control": True, "personal": False})}

    # the rights: a phone paired before `personal` reaches none of it, one without `control` neither speaks, plays nor writes
    for method, path in (("get", "clips"), ("get", "clips/x"), ("get", "clips/x/image"), ("post", "clipboard"), ("get", "notes"), ("get", "notes/x"),
                         ("post", "notes"), ("patch", "notes/x")):
        r = c.request(method, f"/remote/{path}", headers=old, **({} if method == "get" else {"json": {"text": "x", "title": "x", "base": 0}}))
        assert r.status_code == 403 and r.json()["detail"] == NO_PERSONAL, (path, r.text)
    for method, path, body in (("post", "voice", None), ("get", "media", None), ("post", "media", {"op": "play"}), ("post", "agents/say", {"id": "watched:k1", "text": "x"})):
        assert c.request(method, f"/remote/{path}", headers=none_, **({"json": body} if body else {})).status_code == 403, path
    assert not heard and not did and not said and not receipts

    # talking
    words = c.post("/remote/voice", content=b"sound", headers=all_)
    assert words.json() == Ear.answer and heard == [b"sound"], words.text
    assert receipts[-1] == ("remote.voice", "read", {"device": "Pixel", "route": "POST /remote/voice", "seconds": 2.5, "characters": 12, "reader": "google"}), \
        ("how much, never what", receipts[-1])
    assert c.post("/remote/voice", content=b"hiss", headers=all_).json()["text"] == "" and receipts[-1][1] == "no words"
    heard.clear()
    assert c.post("/remote/voice", content=b"x" * (VOICE_MAX + 1), headers=all_).status_code == 413 and c.post("/remote/voice", content=b"", headers=all_).status_code == 400
    core.minutes.on = True
    r = c.post("/remote/voice", content=b"sound", headers=all_)
    core.minutes.on = False
    assert r.status_code == 409 and "meeting" in r.json()["detail"] and not heard, "too long, empty, or during a MOM: the ear isn't asked"
    r = c.post("/remote/voice", content=b"bad", headers=all_)
    assert r.status_code == 503 and r.json()["detail"] == "That recording can't be read."
    global VOICE_WAIT_S
    keep, VOICE_WAIT_S = VOICE_WAIT_S, 0.05
    r = c.post("/remote/voice", content=b"slow", headers=all_)
    VOICE_WAIT_S = keep
    assert r.status_code == 504 and "still starting" in r.json()["detail"], r.text

    async def two():
        import httpx
        nonlocal gate
        gate = asyncio.Event()
        async with httpx.AsyncClient(verify=False, transport=httpx.ASGITransport(app), base_url="http://t") as a:
            first = asyncio.ensure_future(a.post("/remote/voice", content=b"held", headers=all_))
            while heard[-1:] != [b"held"]:
                await asyncio.sleep(0.01)
            second, other = await a.post("/remote/voice", content=b"sound", headers=all_), await a.post("/remote/voice", content=b"sound", headers=old)
            gate.set()
            return second.status_code, other.status_code, (await first).status_code, (await a.post("/remote/voice", content=b"sound", headers=all_)).status_code
    gate = None
    assert asyncio.run(two()) == (409, 200, 200, 200), "one recording a phone at a time; another phone's is its own; and it is free again after"

    # the copies: a file of its own, as the notch writes it
    import psutil
    global clips_file
    real = clips_file, clips.CLIPS_DIR, computer.set_clipboard, media.now_playing, media.control, mixer.master
    real_text = computer.clipboard_text
    try:
        kept, clips.CLIPS_DIR = folder / "clips.json", folder / "clips"
        clips_file = lambda: kept  # noqa: E731
        assert c.get("/remote/clips", headers=all_).json() == {"clips": []}, "no file yet: none, at once"
        clips.CLIPS_DIR.mkdir()
        (clips.CLIPS_DIR / "abc.png").write_bytes(b"\x89PNG picture")
        (folder / "secret.png").write_bytes(b"not a copy")
        now = time.time()
        entries = [{"id": "long", "kind": "text", "at": now, "text": "word " * 200, "pinned": True}, {"id": "key", "kind": "text", "at": now, "text": "sk-" + "a1B2" * 8},
                   {"id": "pic", "kind": "image", "at": now, "image": "abc.png", "w": 40, "h": 30, "size": 12}, {"id": "out", "kind": "image", "at": now, "image": "..\\secret.png"},
                   {"id": "out2", "kind": "image", "at": now, "image": str(folder / "secret.png")},
                   {"id": "docs", "kind": "files", "at": now, "text": "C:\\a\\Plan.docx", "files": [{"path": "C:\\a\\Plan.docx", "name": "Plan.docx", "kind": "document", "size": 9}]}]
        island.clips_save(kept, psutil.boot_time(), entries)
        got = c.get("/remote/clips", headers=all_)
        rows = {x["id"]: x for x in got.json()["clips"]}
        assert "key" not in rows and "sk-" not in got.text and len(rows) == 5, ("what looks like a key never leaves the PC", list(rows))
        assert len(rows["long"]["text"]) == CLIP_SHOWN and rows["long"]["more"] and rows["long"]["pinned"] and rows["docs"]["files"] == [{"name": "Plan.docx", "size": 9}]
        assert "C:\\\\a" not in got.text, "a file's name, never where it is"
        assert c.get("/remote/clips/long", headers=all_).json()["text"] == "word " * 200 and c.get("/remote/clips/key", headers=all_).status_code == 404
        assert [x["id"] for x in c.get("/remote/clips", params={"q": "plan"}, headers=all_).json()["clips"]] == ["docs"]
        assert {x["id"] for x in c.get("/remote/clips?kind=image", headers=all_).json()["clips"]} == {"pic", "out", "out2"}
        assert c.get("/remote/clips/pic/image", headers=all_).content == b"\x89PNG picture"
        for cid in ("out", "out2", "long", "nope"):
            assert c.get(f"/remote/clips/{cid}/image", headers=all_).status_code == 404, ("only a picture the copies own", cid)
        assert sum(t == "remote.clips" for t, *_ in receipts) == 1, "looking is written down once in a while, not at every look"
        whole, reads, load = kept.read_text(encoding="utf-8"), [], island.clips_load
        try:  # the notch is in the middle of a save: the file is there and empty for a moment
            island.clips_load = lambda path, boot: reads.append(1) or ([] if len(reads) == 1 else load(path, boot))
            assert len(c.get("/remote/clips", headers=all_).json()["clips"]) == 5 and len(reads) == 2, reads
        finally:
            island.clips_load = load
        assert kept.read_text(encoding="utf-8") == whole, "nothing here writes the copies"

        # a request for an earlier copy (2026-12-24), beside a clipboard of its own
        board_ = ["newest"]
        computer.clipboard_text, computer.set_clipboard = lambda: board_[0], lambda t: board_.__setitem__(0, t)
        island.clips_save(kept, psutil.boot_time(), [{"id": "1", "kind": "text", "at": now, "text": "newest"}, {"id": "k", "kind": "text", "at": now - 60, "text": "sk-" + "a1B2" * 8}, {"id": "2", "kind": "text", "at": now - 300, "text": "the one before"},
                                                     {"id": "3", "kind": "link", "at": now - 7200, "text": "https://example.com/a"}, *entries[-1:]])
        told = lambda **a: past_copies({"op": "history", **a})["text"]  # noqa: E731
        assert told(skip=1).endswith(":\nPlan.docx · Document · 9 B") or "the one before" in told(skip=1), told(skip=1)
        assert told(kind="link") == "The last link you copied (2 h ago):\nhttps://example.com/a" and "sk-" not in told(n=10) and told(n=10).count("\n") == 4, told(n=10)
        assert told(kind="image").startswith("I don't have a picture you copied.")
        board_[0] = "Kite7-Lamp3"  # a password was copied last: it isn't kept, so the newest kept one is the one before it
        assert "newest" in told(skip=1) and "Lamp3" not in told(skip=1)
        assert past_copies({"op": "restore", "kind": "link"}) == {"ok": True, "text": "On the clipboard again: “https://example.com/a”.", "verified": True} and board_[0] == "https://example.com/a"
        assert not past_copies({"op": "restore", "kind": "files"})["ok"] and board_[0] == "https://example.com/a", "files aren't put back: said so"
        computer.clipboard_text = real_text

        put = []
        computer.set_clipboard = put.append
        assert c.post("/remote/clipboard", json={"text": "from the phone"}, headers=all_).json() == {"ok": True} and put == ["from the phone"]
        assert receipts[-1][2]["characters"] == 14 and "from the phone" not in json.dumps(receipts)
        assert [c.post("/remote/clipboard", json={"text": t}, headers=all_).status_code for t in (" \n", "x" * (CLIPBOARD_MAX + 1))] == [400, 413] and len(put) == 1

        def held(text):
            raise computer.ComputerError("Another app is holding the clipboard.")
        computer.set_clipboard = held
        r = c.post("/remote/clipboard", json={"text": "x"}, headers=all_)
        assert r.status_code == 409 and "holding" in r.json()["detail"]

        # the notes
        n = notes.create(db, "Plan", "- [ ] milk\n- [x] eggs", tags=["home"])
        b = notes.create(db, "Drawn", "# A board", tags=[board.TAG], folder=board.FOLDER)
        rows = c.get("/remote/notes", headers=all_).json()["notes"]
        assert [x["id"] for x in rows] == [n["id"]] and rows[0]["todo"] == {"done": 1, "total": 2} and "body" not in rows[0], rows
        assert c.get("/remote/notes?q=eggs", headers=all_).json()["notes"] and not c.get("/remote/notes?q=zebra", headers=all_).json()["notes"]
        one = c.get(f"/remote/notes/{n['id']}", headers=all_).json()
        assert one["body"] == "- [ ] milk\n- [x] eggs" and one["updated_at"] == n["updated_at"] and one["board"] is False
        time.sleep(0.01)
        new = c.patch(f"/remote/notes/{n['id']}", json={"body": "- [x] milk", "base": one["updated_at"]}, headers=all_).json()
        assert new["body"] == "- [x] milk" and new["title"] == "Plan" and new["updated_at"] > one["updated_at"], new
        assert emitted == [("NOTE_CHANGED", {"id": n["id"], "op": "update", "updated_at": new["updated_at"], "by": "phone:Pixel"}, False)], emitted
        r = c.patch(f"/remote/notes/{n['id']}", json={"body": "from an old version", "base": one["updated_at"]}, headers=all_)
        assert r.status_code == 409 and r.json()["detail"] == "This note changed on the PC meanwhile." and notes.get(db, n["id"])["body"] == "- [x] milk" and len(emitted) == 1
        assert c.patch(f"/remote/notes/{b['id']}", json={"body": "x", "base": b["updated_at"]}, headers=all_).json()["detail"] == "A whiteboard is drawn on the PC."
        assert c.patch(f"/remote/notes/{n['id']}", json={"body": "x"}, headers=all_).status_code == 422, "a save says which version it changed"
        made = c.post("/remote/notes", json={"title": "New", "body": "words"}, headers=all_).json()
        assert notes.get(db, made["id"])["source"] == "phone" and emitted[-1][1]["op"] == "create"
        assert c.post("/remote/notes", json={"title": " "}, headers=all_).status_code == 400 and c.post("/remote/notes", json={"body": "x" * (NOTE_MAX + 1)}, headers=all_).status_code == 413
        notes.delete(db, made["id"])
        assert c.get(f"/remote/notes/{made['id']}", headers=all_).status_code == 404 and c.delete(f"/remote/notes/{n['id']}", headers=all_).status_code == 405
        assert "milk" not in json.dumps(receipts), "a note's words are in no receipt"

        # sound
        playing = {"app": "x", "name": "Spotify", "status": "playing", "title": "Song", "artist": "Band", "can": {}}

        async def now_playing(app=None):
            return {"ok": True, "media": playing}

        async def control(op, app=None):
            did.append(("session", op))
            return {"ok": True, "text": "Paused.", "verified": True}

        async def cannot(op, app=None):
            return None
        media.now_playing, media.control, mixer.master = now_playing, control, lambda: (40, False)
        assert c.get("/remote/media", headers=all_).json() == {"media": {"name": "Spotify", "status": "playing", "title": "Song", "artist": "Band"}, "volume": 40, "muted": False}
        r = c.post("/remote/media", json={"op": "pause"}, headers=all_).json()
        assert r["ok"] and r["text"] == "Paused." and r["volume"] == 40 and did == [("session", "pause")], (r, did)
        media.control = cannot
        c.post("/remote/media", json={"op": "next"}, headers=all_)
        c.post("/remote/media", json={"op": "set", "level": 30}, headers=all_)
        assert did[1:] == [("key", "next"), ("set", 30)], ("Windows' sessions can't be read: the media key; the volume to a level", did)
        assert [c.post("/remote/media", json=b_, headers=all_).status_code for b_ in ({"op": "shutdown"}, {"op": "set"}, {"op": "set", "level": 101})] == [422, 400, 422]
        real_permit = router.permit
        try:
            for ruling in ("BLOCK", "ASK"):
                router.permit = lambda s, ruling=ruling, **_: {"decision": ruling, "reason": "no"}
                assert c.post("/remote/media", json={"op": "play"}, headers=all_).status_code == 403, ruling
        finally:
            router.permit = real_permit
        assert len(did) == 3, "nothing it would ask about is done from the phone"

        def silent():
            raise mixer.AudioError("no speakers")
        mixer.master, playing = silent, None
        assert c.get("/remote/media", headers=all_).json() == {"media": None, "volume": None, "muted": None}, "what Windows can't say is null, never a 0"
    finally:
        clips_file, clips.CLIPS_DIR, computer.set_clipboard, media.now_playing, media.control, mixer.master = real
        computer.clipboard_text = real_text

    # writing to one of the owner's own agents
    r = c.post("/remote/agents/say", json={"id": "watched:k1", "text": " run the tests "}, headers=all_)
    assert r.json() == {"queued": False, "how": None, "why": "Monday's hooks aren't in your Claude Code"} and said == ["run the tests"], r.text
    assert [c.post("/remote/agents/say", json=b_, headers=all_).status_code for b_ in (
        {"id": "watched:other", "text": "x"}, {"id": "TASK-1", "text": "x"}, {"id": "watched:k1", "text": " "}, {"id": "watched:k1", "text": "x" * (AGENT_TEXT_MAX + 1)})] == [404, 404, 400, 400]
    from .monday import NOTE_CHARS
    assert AGENT_TEXT_MAX == NOTE_CHARS

    db.c.close()
    shutil.rmtree(folder, ignore_errors=True)
    print("pocket self-check: OK (voice, clipboard, notes, sound, writing to an agent; rights and receipts)")


if __name__ == "__main__":
    import sys
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    _selfcheck()
