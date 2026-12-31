"""HTTP layer for Monday Core: the REST API and one SSE event stream, for Monday's own window (core/qtwindow.py, through native.Core). No pages.

Trust model (the owner, 2026-10-15: "fully desktop app only", "its own messaging system only")
- Only this computer: the loopback, no proxy headers. Anything else is refused; there is no pairing, no other device, no tunnel.
- Host allowlist (DNS rebinding) and Origin/Sec-Fetch-Site checks (drive-by requests from websites to 127.0.0.1) guard every
  state-changing call.
- Owner-only calls (2026-10-17): answering an approval, answering an agent's permission request, installing a tool, writing a key and
  adding or removing an engine need the window token (`owner_only`): any other process on this computer, an agent's own `curl` included,
  is refused. (Reading OpenMausBot showed its API let any local process approve its own request; Monday's did too.)
"""
import asyncio
import hmac
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import sys
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from . import apps, bots, chats, chrome, google, mail, memory, notes, parts as partsmod, probes, providers, reviews, router, side, speech, teamfile, tools, webhooks
from . import files as files_mod
from .db import ACTIVE as TASK_ACTIVE
from .db import copy_db, damaged
from .voice import person_name
from . import jev as jevmod  # app.py has an endpoint named jev
from .monday import GUARD_MINUTES_MAX, GUARD_MINUTES_MIN, RESTART_LINE, ROOT, TEST, TEST_REPAIRS_MAX, VERSION, Monday

PORT = int(os.environ.get("MONDAY_PORT", "8765"))
HOST = "127.0.0.1"  # this computer only (2026-10-15: no phone, no LAN, no tunnel)
HELPERS = ("hear.py", "audio.py", "say.py", "minutes.py")  # run in processes of Core's own (the ear, the voice, MOM): their fixes need a new start too (2026-12-23)
LOADED: dict = {}  # the files of Monday's own modules this Core runs, and their mtimes when it started (stale: GET /api/hello)


def stale():
    """Has the code this Core runs changed on disk since it started? Only its own modules count: the window's (qtwindow, qtnotch…) don't."""
    for path, at in LOADED.items():
        try:
            if os.stat(path).st_mtime > at + 1:
                return True
        except OSError:
            return True
    return False
UPLOADS = ROOT / "data" / "uploads"
MAX_UPLOAD_BYTES = 100 * 1024 * 1024
SSE_PING_S = 15
COPY_LOOK_S = 3600  # how often the database's copy of the day is looked for (daily_copies)
PROXY_HEADERS = ("x-forwarded-for", "forwarded", "cf-connecting-ip", "x-real-ip")
ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"}
ACTIVITY_MAX = 200
TTS_MAX = 500  # characters /api/tts reads in one call (the window sends pieces of at most native.PIECE_MAX, 220)
HOOK_OUTPUT_MAX = 40_000  # a test run's output a hook may pass on (agent_hooks keeps its start and end: evidence.clip)
LOOP_SHOWN = 500  # the fix loop's events GET /api/agents/loop gives at most
WINDOW_HEADER = "x-monday-window"  # the window token: core/native.py's Core client sends it on every call, from window.token

core: Monday = None
window_token = None  # made at start, written beside the database (window.token); Core's workers never get it


def owner_only(request: Request, what):
    """Only Monday's own window (and its notch, the same client) may do this: it holds the token Core wrote at start. Raises 403."""
    # ponytail: the token is a file the owner's account can read, so a process that goes looking for window.token gets past this; it stops
    # an agent's own curl and anything that doesn't know Monday. Upgrade path: map the request's source port to its process
    # (GetExtendedTcpTable) and accept only the desktop app's.
    if not from_window(request):
        test = request.headers.get("x-monday-test") == "preflight"  # (preflight.py asks on purpose and expects this refusal: core.log says so, 2026-11-29)
        print(time.strftime("%H:%M:%S"), f"refused{' (the preflight checking that it is)' if test else ''}: a request to {what} without Monday's window token",
              flush=True)
        raise HTTPException(403, f"Only Monday's own window can {what}.")


def is_local(request: Request):
    """This computer itself: the loopback, with no proxy in between."""
    ip = request.client.host if request.client else ""
    return ip in ("127.0.0.1", "::1") and not any(h in request.headers for h in PROXY_HEADERS)


def source_of(request: Request):
    """The guard lets nothing but this computer in: Monday's window, or the preflight's tests (its header), which stay out of the
    owner's chat (Monday.TEST). The header alone hides nothing on the owner's own Monday (2026-12-23: any program could have a request
    carried out unseen): it comes with the window's token, or this is a test Core."""
    test = request.headers.get("x-monday-test") == "preflight" and (from_window(request) or bool(os.environ.get("MONDAY_DB")))
    return "preflight" if test else "desktop"


def from_window(request):
    return bool(window_token) and hmac.compare_digest(request.headers.get(WINDOW_HEADER) or "", window_token)


def hidden_only_with_token(request):
    """A request that calls itself a test without the right to: refused, neither done unseen nor put into the owner's chat."""
    if request.headers.get("x-monday-test") and source_of(request) != TEST:
        raise HTTPException(403, "A test on the owner's own Monday sends its window token too (preflight.py does).")


def quiet_resets(loop, ctx):
    """The event loop's error reports, less one: Windows' proactor telling of a client that hung up (WinError 10054 in
    _call_connection_lost, CPython gh-83191) with a traceback, 74 of core.log's 81 by 2026-10-26, nothing broken. Any other goes on."""
    e = ctx.get("exception")
    if isinstance(e, ConnectionResetError) and "_call_connection_lost" in repr(ctx.get("handle")) or getattr(e, "winerror", None) == 64 and "accept_coro" in repr(ctx.get("future")):
        return  # (the second: told in one line by remote.keep_doors)
    loop.default_exception_handler(ctx)


async def daily_copies():
    """The database's copy of the day (db.copy_db), looked at once an hour: this PC sleeps, and Core starts many times a day. A test Core
    (MONDAY_DB) makes none. Damage is told once a day, never repaired unasked: the file still opens, and today's rows are in it."""
    if core.db.rescued:
        r = core.db.rescued
        core.reply(f"My database was damaged and wouldn't open, so I went back to my copy of {time.strftime('%d %B, %H:%M', time.localtime(r['at']))}. "
                   f"What came after that isn't in it; the damaged file is kept in {r['kept']}.", kind="error")
    if core.routines.lost:
        core.reply(core.routines.lost, kind="error")
    told = day = None
    while not os.environ.get("MONDAY_DB"):
        if day != (day := time.strftime("%A, %d %B %Y")):  # (its lines carry only the time: yesterday's 17:12 was read as today's twice, 2026-12-26)
            print(time.strftime("%H:%M:%S"), f"today is {day}", flush=True)
        try:
            core.routines.copy_day()
            gone = core.old_files(UPLOADS)
            if gone:
                print(time.strftime("%H:%M:%S"), f"{gone} attached files older than Settings keeps them: their copies are gone", flush=True)
        except OSError as e:
            print(time.strftime("%H:%M:%S"), f"the day's housekeeping failed: {e}", flush=True)
        try:
            made = await asyncio.to_thread(copy_db, core.db.path)
            if made:
                print(time.strftime("%H:%M:%S"), f"the database is copied: {made.name}", flush=True)
        except (OSError, sqlite3.Error) as e:
            print(time.strftime("%H:%M:%S"), f"the database could not be copied: {' '.join(str(e).split())}", flush=True)
            if damaged(e) and told != time.strftime("%d"):
                told = time.strftime("%d")
                core.reply("Part of my database is damaged. I still work, but some of what I keep may not open, and I can't make today's copy of it. "
                           f"My earlier copies are safe in {core.db.path.parent / 'backups'}.", kind="error")
        await asyncio.sleep(COPY_LOOK_S)


@asynccontextmanager
async def lifespan(app):
    global core, window_token
    asyncio.get_running_loop().set_exception_handler(quiet_resets)
    from .remote import keep_doors
    keep_doors()  # (before the server opens its door)
    core = Monday()
    here = os.path.dirname(os.path.abspath(__file__))
    LOADED.update({f: os.stat(f).st_mtime for f in (getattr(m, "__file__", None) for m in list(sys.modules.values()))
                   if f and os.path.dirname(os.path.abspath(f)) == here})
    LOADED.update({f: os.stat(f).st_mtime for f in (os.path.join(here, x) for x in HELPERS)})
    window_token = secrets.token_urlsafe(24)  # new each start: the window re-reads the file when it changes
    (core.db.path.parent / "window.token").write_text(window_token, encoding="utf-8")
    await core.start()
    core.spawn(daily_copies())
    from .probes import stuck_trace
    core.spawn(stuck_trace())
    print(f"\n  {core.name} Core {VERSION} on http://127.0.0.1:{PORT} (for Monday's window, core/qtwindow.py; no pages, this computer only)")
    yield
    await core.shutdown()


app = FastAPI(title="Monday Core", version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def guard(request: Request, call_next):
    host = (request.headers.get("host") or "").lower()
    hostname = host[1:host.index("]")] if host.startswith("[") else host.rsplit(":", 1)[0]
    if hostname not in ALLOWED_HOSTS:
        return JSONResponse({"error": "host_not_allowed"}, 421)
    if not is_local(request):
        return JSONResponse({"error": "this_computer_only"}, 403)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc.lower() != host:
            return JSONResponse({"error": "cross_origin"}, 403)
    # a web page's request, a plain GET too (2026-12-23: the camera's stream and the microphone's level are GETs), but for where a sign-in comes back
    if request.url.path not in ("/", "/mcp/oauth") and request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        return JSONResponse({"error": "cross_site"}, 403)
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    return resp


# -- no pages: "/" is only where Google's consent screen sends the owner back (the OAuth loopback redirect) ---------------------
@app.get("/")
async def index(state: str | None = None, code: str | None = None, error: str | None = None):
    if state:
        return await google_back(state, code, error)
    return PlainTextResponse("Monday is a Windows app: open it from the Start menu or its tray icon. It has no web pages.")


async def google_back(state, code, error):
    def said(text, ok):
        return PlainTextResponse(f"{text}\n\nYou can close this tab and go back to Monday.", 200 if ok else 400)
    if error or not code:
        core.emit("GOOGLE_CHANGED", {"status": core.google.status(), "event": "declined"})
        return said(f"Google wasn't connected. Google said: {error or 'no code'}. Nothing was connected.", False)
    try:
        acct = await core.google.finish(state, code)
    except google.GoogleError as e:
        return said(f"Google wasn't connected. {e}", False)
    st = core.google.status()
    got = [x["label"] for x in st["services"] if x["status"] == "connected"]
    core.receipt(None, "google.connect", "success", {"email": acct.get("email"), "services": got, "scopes": acct.get("scopes")})
    core.emit("GOOGLE_CHANGED", {"status": st, "event": "connected"})
    return said(f"Google is connected. {acct.get('email') or 'Your account'}: {', '.join(got) or 'nothing yet'}.", True)


@app.get("/mcp/oauth")
async def mcp_oauth_back(state: str | None = None, code: str | None = None, error: str | None = None, iss: str | None = None,
                         error_description: str | None = None):
    """Where a connector's sign-in page sends the owner back (its OAuth loopback redirect, docs/adr/0017): handed to the sign-in waiting
    for this state; anything else is refused."""
    ok, words = core.mcp.oauth_back(state, code, error, iss, error_description)
    return PlainTextResponse(f"{words}\n\nYou can close this tab and go back to Monday.", 200 if ok else 400)


@app.get("/api/hello")
async def hello():
    """The handshake (the desktop app's, 2026-10-23): who answers, from which app folder, whether the code it runs has changed on disk
    since it started (`stale`: core/desktop.py restarts it once it is idle, when the owner launches Monday), whether it is busy (a task, a
    chat or a plan running), and how ready it is from its own checks (Monday.readiness: starting, ready or degraded; the internet apart)."""
    return {"name": core.name, "version": VERSION, "auth": "local", "pid": os.getpid(), "root": str(ROOT), "stale": stale(),
            "busy": core.busy(), "busy_with": core.busy_with(), **core.readiness()}


@app.post("/api/startup")
async def startup():
    """The start-up check (Monday.startup_check): the window asks it each time the owner opens Monday. Everything preflight looks at is
    started if it isn't and checked again now -> {"ok", "title", "words", "ready", "needs", "down", "unset", "offline"}."""
    return await core.startup_check()


def require_local(request: Request):
    if not is_local(request):
        raise HTTPException(403, "Only available on the Monday computer itself.")


# -- status -----------------------------------------------------------------------------------
@app.get("/api/status")
async def status(request: Request):
    snap = await core.snapshot()
    snap["client"] = {"local": is_local(request), "source": source_of(request)}
    return snap


@app.get("/api/jev")
async def jev():
    """Jev health, latency percentiles, distributions, recent decisions and the policy thresholds. Never the key."""
    import statistics as _statistics
    result = await core.jev_view()
    j = core.jev
    result["prepass"] = {
        "calls": j._prepass_calls,
        "complete_fires": j._prepass_complete_fires,
        "early_dispatches": j._prepass_early_dispatches,
        "avg_latency_ms": round(_statistics.mean(j._prepass_latencies), 1) if j._prepass_latencies else None,
    }
    return result


class SettingsIn(BaseModel):
    assistant_name: str | None = None
    owner_name: str | None = None  # what Monday calls the owner (2026-12-20); "" forgets it
    welcomed: bool | None = None   # the first-run window was answered
    default_coding_agent: str | None = None   # a built-in coder, "fastest", or a coding engine from data/engines.json (DeepSeek Harness, 2026-11-03)
    default_computer_agent: Literal["computer", "hermes"] | None = None
    default_browser: str | None = None
    default_editor: str | None = None
    default_terminal: str | None = None
    routing: Literal["jev", "rules"] | None = None
    # who reads what the mic hears (core/stt.py reader_for), from the next sentence: Google's free recognizer, Whisper alone on this PC, or
    # WhisperLiveKit on this PC ("wlk", 2026-11-19, docs/adr/0037). Windows' own dictation, a different ear, went 2026-11-20
    default_stt: Literal["google", "local", "flow"] | None = None  # ("groq", 2026-11-20: Whisper large v3 on Groq, the owner's own free
    # key; "flow", 2026-11-21: the window has Wispr Flow read what follows the name, core/flow.py, and Monday's own ear reads beside it)
    minutes_language: str | None = None  # the minutes' language pinned ("hi", "gu", …); "auto", the default: each turn's own (core/minutes.py)
    minutes_languages: str | None = None  # the languages a turn is read as: "auto" (this PC's, the default), "any", or "en,hi,gu"
    minutes_sources: Literal["mic", "system", "both"] | None = None  # what Start MOM records (core/minutes.py sources_of)
    minutes_model: Literal["both", "local", "cloud"] | None = None  # who reads a meeting's words (Monday.meeting_think)
    minutes_reader: Literal["flow", "google", "pc"] | None = None  # who reads what a MOM hears: Wispr Flow over Google (the default, docs/adr/0043, 0044), Google alone, or this PC's Whisper
    stt_language: str | None = None  # the language the owner speaks to Monday in, as Google's recognizer names it (en-IN, hi-IN, gu-IN…)
    gemini_pictures: bool | None = None  # Google's Decisions API may get those pictures too, when Jev can't answer
    jev_images: bool | None = None  # Jev may look at pictures of the screen (its image pack): checking work, finding icons
    can_act: bool | None = None   # "Monday can do things on my computer" (executor.switched_off; 2026-12-12): the owner's window only
    can_look: bool | None = None  # "Monday can look at my screen"
    confirm_launch: Literal["spoken", "always", "never"] | None = None  # the plan read back before coding work starts; the window only
    restore_points: bool | None = None  # Dotpals' restore points (core/restore.py): a request's files at its start and end, to rewind
    approval_mode: Literal["ask", "always", "auto"] | None = None  # router.standing; only from Monday's own window
    vision_cloud: bool | None = None  # a camera picture OpenCV can't name goes to a model that can see (Ollama's cloud): off by default
    save_folder: str | None = None  # where Monday keeps what it makes: its .monday folder goes inside (a drive or folder; the owner's E:\\)
    remote_access: bool | None = None  # the phone companion's listener (core/remote.py, docs/adr/0009): off by default; the window only
    keep_files: Literal[0, 30, 90, 365] | None = None  # days the copies of attached files are kept (0: for good); the window only
    test_repairs: int | None = None  # times a coding task's failing tests go back to its agent (0 to TEST_REPAIRS_MAX); the window only
    work_review: Literal["ask", "always", "never"] | None = None  # finished work looked at by another AI (core/orchestra.py); the window only
    recall_share: Literal["ask", "always", "never"] | None = None  # may passages of the owner's own things go to the AI that answers from them (core/recall.py)
    work_split: Literal["ask", "never"] | None = None  # a big coding job: asked whether several AIs share it
    hidden_tests: bool | None = None  # another AI writes tests before a coding agent starts, and the agent never sees them; the window only
    tests_double_check: bool | None = None  # Jev double-checks a test run that can't be read (when Jev is configured); the window only
    # the owner's own coding agents (2026-12-05, Dotpals'): the fix loop, the two-agents guard (ask / tell / off, and its window in minutes),
    # Share with your agents; each the window only
    fix_loop: bool | None = None
    guard_mode: Literal["ask", "tell", "off"] | None = None
    guard_minutes: int | None = None
    share_agents: bool | None = None
    agents_off: list[str] | None = None  # the agents Monday doesn't watch (2026-12-08); the window only


@app.get("/api/settings")
async def get_settings():
    return {"assistant_name": core.name, "owner_name": core.db.setting("owner_name") or "", "first_run": core.first_run(), **core.defaults()}


# -- the chat model: the owner's choice (the composer's picker; "use Gemini" by voice goes through Monday.cmd_model) ------------------
class ModelIn(BaseModel):
    id: str


@app.get("/api/context")
async def context_view():
    """The shared context engine's state (core/context.py, docs/adr/0026): the spec the conversation is in the middle of, what a follow-up
    may mean (the deliverables Monday wrote, by message id), the latest specs. Texts are the stored messages'; nothing is made up."""
    return core.context_manager.view()


@app.get("/api/models")
async def models():
    """Every chat model Monday can use (Ollama's, the providers'), where it runs, whether it is there, what it can do, which is chosen."""
    return await core.models(wait=False)


@app.post("/api/models/select")
async def select_model(body: ModelIn, request: Request):
    """Switch the chat model to a registry entry. Checked against the registry (never by asking a model); 409 when it isn't there."""
    r = await core.select_model(body.id.strip()[:200], by=source_of(request))
    if not r["ok"]:
        raise HTTPException(409, r["text"])
    return r


@app.post("/api/settings")
async def settings(body: SettingsIn, request: Request):
    if body.approval_mode is not None:  # what may be approved without asking: the owner's window only, never an agent's call
        owner_only(request, "change how approvals work")
    if body.confirm_launch is not None:
        owner_only(request, "change when Monday reads the plan back first")
        body.confirm_launch = {"always": True, "never": False}.get(body.confirm_launch, "spoken")
    if body.remote_access is not None:  # a way in: the owner's window only, like approvals
        owner_only(request, "turn phone access on or off")
    if any(getattr(body, k) is not None for k in ("jev_images", "gemini_pictures", "vision_cloud", "restore_points", "keep_files")):
        owner_only(request, "change where pictures go or what is kept")  # (2026-12-23: any program on this PC could send pictures to a cloud AI)
    if body.can_act is not None or body.can_look is not None:  # what Monday may do here: the owner's window only, like approvals
        owner_only(request, "change what Monday may do on this PC")
    if body.owner_name is not None or body.welcomed is not None:  # (the name goes into what the AI is told: only the owner writes it)
        owner_only(request, "change what Monday calls you")
    if body.owner_name is not None:
        core.db.set_setting("owner_name", person_name(body.owner_name))
    if body.welcomed is not None:
        core.db.set_setting("welcomed", body.welcomed)
    if body.assistant_name is not None:
        name = re.sub(r"\s+", " ", body.assistant_name).strip()[:24]
        if not name:
            raise HTTPException(400, "Name can't be empty.")
        core.db.set_setting("assistant_name", name)
        core.emit("SETTINGS_CHANGED", {"assistant_name": name})
    changed = {}
    for field, key in (("default_coding_agent", "default_coder"), ("default_computer_agent", "default_computer_agent"),
                       ("default_browser", "default_browser"), ("default_editor", "default_editor"),
                       ("default_terminal", "default_terminal"), ("routing", "routing"), ("default_stt", "default_stt"),
                       ("minutes_language", "minutes_language"), ("minutes_languages", "minutes_languages"), ("minutes_sources", "minutes_sources"), ("minutes_model", "minutes_model"), ("minutes_reader", "minutes_reader"),
                       ("stt_language", "stt_language")):
        v = getattr(body, field)
        if v is None:
            continue
        if field == "default_coding_agent" and v not in ("fastest", *router.CODING_AGENTS):
            raise HTTPException(400, f"{v} isn't a coding agent Monday can hand work to.")
        if field == "stt_language" and not re.fullmatch(r"[a-z]{2,3}-[A-Z]{2,3}", v):
            raise HTTPException(400, "The language you speak is a code like en-IN or hi-IN.")
        if field == "minutes_language" and not (v == "auto" or re.fullmatch(r"[a-z]{2,3}", v)):
            raise HTTPException(400, "The minutes' language is a code like hi, gu or en, or auto (each turn in its own).")
        if field == "minutes_languages" and not (v in ("auto", "any") or re.fullmatch(r"[a-z]{2,3}(\s*,\s*[a-z]{2,3})*", v)):
            raise HTTPException(400, "The languages expected are codes like en,hi,gu; auto (this PC's languages); or any.")
        if field in ("default_browser", "default_editor", "default_terminal"):
            app_ = await core.computer.apps.find(v)
            if not app_:
                raise HTTPException(400, f"{v} isn't installed or couldn't be located.")
            v = app_["name"].lower()
        core.db.set_setting(key, v)
        changed[field] = v
    if body.save_folder is not None:  # where what Monday makes is kept: the owner's window only, like approvals (2026-11-30)
        owner_only(request, "change where Monday saves what it makes")
        raw = body.save_folder.strip().strip('"')
        where = Path(raw + "\\") if re.fullmatch(r"[A-Za-z]:", raw) else Path(raw)
        if not raw or not where.is_dir():
            raise HTTPException(400, f"{raw or 'That'} isn't a folder on this PC.")
        try:
            files_mod.monday_folder(where)
        except OSError as e:
            raise HTTPException(400, f"Monday can't make its .monday folder in {where}: {e.strerror or e}.")
        core.db.set_setting("save_folder", str(where))
        changed["save_folder"] = str(where)
    if any(getattr(body, k) is not None for k in ("test_repairs", "tests_double_check", "hidden_tests", "work_review", "work_split", "recall_share", "fix_loop", "guard_mode", "guard_minutes", "share_agents",
                                                    "agents_off")):
        owner_only(request, "change how a coding task's tests are checked")  # how an agent's work is checked: never an agent's own call
        if body.guard_minutes is not None and not GUARD_MINUTES_MIN <= body.guard_minutes <= GUARD_MINUTES_MAX:
            raise HTTPException(400, f"The two-agents guard looks back {GUARD_MINUTES_MIN} to {GUARD_MINUTES_MAX} minutes.")
        if body.test_repairs is not None and not 0 <= body.test_repairs <= TEST_REPAIRS_MAX:
            raise HTTPException(400, f"Failing tests go back to the agent 0 to {TEST_REPAIRS_MAX} times.")
        from . import watch
        if body.agents_off is not None and not set(body.agents_off) <= set(watch.AGENTS):
            raise HTTPException(400, f"Monday watches only these agents: {', '.join(watch.AGENTS)}.")
    for key in ("confirm_launch", "can_act", "can_look", "jev_images", "gemini_pictures", "approval_mode", "restore_points", "vision_cloud", "keep_files", "test_repairs", "tests_double_check", "hidden_tests", "work_review", "work_split", "recall_share", "fix_loop", "guard_mode",
                "guard_minutes", "share_agents", "agents_off"):
        if getattr(body, key) is not None:
            core.db.set_setting(key, getattr(body, key))
            changed[key] = getattr(body, key)
    if body.can_look is False:  # (a screen it was watching: not a frame more)
        core.share.stop("you turned off Monday looking at your screen")
    if body.remote_access is not None:
        core.db.set_setting("remote_access", bool(body.remote_access))
        changed["remote_access"] = bool(body.remote_access)
        if body.remote_access:
            await core.remote.start()  # False with core.remote.error in words: GET /api/remote shows it; the setting stays theirs
        else:
            await core.remote.stop()
    if "share_agents" in changed:
        core.share_flag()
    if "agents_off" in changed:
        core.agents_off()
    if changed:
        core.receipt(None, "settings.update", "success", changed)
        core.emit("SETTINGS_CHANGED", {"defaults": core.defaults()})
        if "approval_mode" in changed:
            core.emit("APPROVALS_CHANGED", core.approvals(), persist=False)
    return {"assistant_name": core.name, "owner_name": core.db.setting("owner_name") or "", "first_run": core.first_run(), **core.defaults()}


# -- tools, AI tools, apps ----------------------------------------------------------------------------------------
@app.get("/api/tools")
async def tool_registry():
    """Monday's own tools with live status (real checks) and each capability's risk and whether it's built."""
    return {"tools": tools.listing(await core.tool_status()), "statuses": tools.STATUSES}


class ShutdownIn(BaseModel):
    restart: bool = False


@app.post("/api/shutdown")
async def shutdown(body: ShutdownIn, request: Request):
    """The desktop app's Quit and Restart (core/desktop.py): this computer only. Running tasks are stopped, as on any exit."""
    require_local(request)
    if body.restart and not core.supervised():  # (2026-11-30: a restart with no desktop app running left the owner's Core down for good)
        raise HTTPException(409, "Nothing would start Monday Core again: the desktop app isn't running. Start Monday instead.")
    core.receipt(None, "core.restart" if body.restart else "core.quit", "requested", {"by": "desktop app"})
    core.spawn(core.restart("the desktop app") if body.restart else core.quit())
    return {"ok": True, "restarting": body.restart}


@app.get("/api/learned")
async def learned():
    """What Monday learned from its own outcomes (core/learn.py): app names as heard, recipes, the browser answer. No secrets in it."""
    return core.learn.summary()


@app.get("/api/learning")
async def learning(days: int = 30):
    """The learning view (2026-11-12, the owner's brief Part 8): the evidence (core/feedback.py: outcomes per agent and how many were checked,
    the error classes that repeat, the owner's corrections, false completions, questions asked), what was learned and promoted
    (core/learn.py), and a fix of Monday's own code waiting for the owner's yes. Words masked; no transcripts, no secrets."""
    from . import feedback
    learned_ = core.learn.summary()
    return {"feedback": feedback.summary(core.db, max(1, min(days, 365))), "learned": {"apps": len(learned_["apps"]), "recipes": len(learned_["recipes"]),
            "words": len(learned_["words"]), "browser_default": (learned_["browser"] or {}).get("default")},
            "waiting_for_owner": core.db.setting("repair_proposal")}


class VerdictIn(BaseModel):
    task_id: str
    verdict: Literal["good", "bad"]
    note: str = ""


@app.post("/api/feedback")
async def verdict(body: VerdictIn, request: Request):
    """The owner's own good or bad on a task (its card's 👍 / 👎): evidence for learning, nothing more (it changes no setting or rule)."""
    owner_only(request, "give feedback")
    from . import feedback
    t = core.db.task(body.task_id)
    if not t:
        raise HTTPException(404, "No such task.")
    return {"ok": True, "id": feedback.verdict(core.db, t, body.verdict, body.note, by="window")}


@app.get("/api/agents/office")
async def agents_office():
    """Everyone at work now, for the office (core/crew.py): the owner's agents and their helpers, Monday's tasks, the bots, what waits for the owner."""
    return await core.office()


@app.get("/api/agents/watch")
async def agents_watch():
    """The coding agents the owner runs themselves, as the notch shows them (core/watch.py; read from their own logs, never stored)."""
    return {"sessions": core.watched}


class AskIn(BaseModel):
    tool_name: str = ""
    tool_input: dict = {}
    cwd: str = ""
    session_id: str = ""
    agent: str = "Claude Code"
    wait_s: float = 0.0  # how long the hook waits for the owner (its WAIT_S): the notch counts it down
    place: str = Field("", max_length=40)  # where it runs, in words: "a terminal"
    transcript_path: str = Field("", max_length=1000)  # its session's own log: only one under the agents' folders is read (core/asks.py)


@app.post("/api/agents/ask")
async def agents_ask(body: AskIn):
    """One of the owner's agents asking permission (Claude Code's or Codex's PermissionRequest hook, core/approve_hook.py) -> {"id"} to wait on.
    The notch shows it; only the owner answers it."""
    d = body.model_dump()
    return {"id": core.ask_open(d, await asyncio.to_thread(core.ask_leak, d))}


@app.get("/api/agents/ask/{aid}")
async def agents_ask_wait(aid: str, wait: float = 25.0):
    """The hook waiting for the owner's answer, at most `wait` seconds a call: {"decision": "allow" | "deny" | "gone" | null,
    "answers": the owner's picks for Claude Code's questions, or null, "note": their words with a no, or ""}."""
    wait, a = max(0.0, min(wait, 30.0)), core.asks.get(aid)
    if a:
        a["polled"] = time.time() + wait  # (its next wait is due by then, else the hook has ended: asks.over)
    d = await core.ask_wait(aid, wait)
    a = a or {}
    return {"decision": d, "answers": a.get("answers") if d == "allow" else None, "note": a.get("note") or "" if d == "deny" else ""}


class HookEventIn(BaseModel):  # what core/agent_hooks.py passes on from Claude Code's hook event
    transcript_path: str = ""
    session_id: str = ""
    stop_hook_active: bool = False
    command: str = ""
    file_path: str = ""
    # a test run that just ended (PostToolUse, 2026-12-05): its output (the hook keeps its start and end), how it exited; SessionStart's cwd
    output: str = Field("", max_length=HOOK_OUTPUT_MAX)
    ok: bool | None = None
    interrupted: bool = False
    cwd: str = ""
    hook_event_name: str = ""


@app.post("/api/agents/stop")
async def agents_stop(body: HookEventIn):
    """Claude Code's Stop hook: {"reason"} sends it back to finish (the tests failed after its change, or it claims a pass its log doesn't
    show; at most watch.FIX_TRIES a request). Advice read from its own log; nothing it says is acted on here."""
    return await core.agent_stop(body.model_dump())


@app.post("/api/agents/gate")
async def agents_gate(body: HookEventIn):
    """Its PreToolUse hook on `git commit` / `git push`: deny while its tests fail, ask the owner when none passed since its change."""
    return await core.agent_gate(body.model_dump())


@app.post("/api/agents/tested")
async def agents_tested(body: HookEventIn):
    """Its PostToolUse hook on a test run (Dotpals' fix loop): what the output says, told to it at once as context ({"note"}), or nothing."""
    return await core.agent_tested(body.model_dump())


@app.post("/api/agents/context")
async def agents_context(body: HookEventIn):
    """Its SessionStart / UserPromptSubmit hook: Share with your agents (off unless the owner turned it on): {"note"} or nothing."""
    return await core.agent_context(body.model_dump())


@app.get("/api/agents/loop")
async def agents_loop(limit: int = 100):
    """What the fix loop did lately (Monday.loop_event), newest last: told, retry, sent back, stopped a commit, gave up, asked you, fixed."""
    return {"events": core.loops[-max(1, min(limit, LOOP_SHOWN)):], "on": core.setting("fix_loop", True) is not False}


class SessionKeyIn(BaseModel):
    key: str


@app.post("/api/agents/dismiss")
async def agents_dismiss(body: SessionKeyIn, request: Request):
    """× on one of the owner's sessions in the notch: it leaves until its log moves again (nothing deleted). Monday's window only."""
    owner_only(request, "put a session away")
    try:
        return {"ok": core.dismiss_session(body.key)}
    except ValueError as e:
        raise HTTPException(404, str(e))


@app.get("/api/agents/compact")
async def agents_compact(key: str):
    """Copy /compact for a session the notch shows: a /compact command with a note on what to keep, from its own log."""
    try:
        return await core.compact_note(key)
    except ValueError as e:
        raise HTTPException(404, str(e))


@app.post("/api/agents/guard")
async def agents_guard(body: HookEventIn):
    """Its PreToolUse hook on an edit: ask the owner first when another of their sessions edited that file in the last watch.GUARD_S."""
    return await core.agent_guard(body.model_dump())


class McpIn(BaseModel):
    tool: str = Field(max_length=40)
    args: dict = {}
    cwd: str = Field("", max_length=1000)
    client: str = Field("", max_length=200)


@app.post("/api/agents/mcp")
async def agents_mcp(body: McpIn):
    """The MCP server's tools (core/agent_hooks.py mcp, 2026-12-05): read-only answers about the owner's agents from their own logs;
    check_my_work may still run a known project's tests, as before (router.permit SAFE only)."""
    return await core.mcp_answer(body.tool, body.args, body.cwd, body.client)


class AskAnswerIn(BaseModel):
    decision: Literal["allow", "deny", "always", "gone"]
    answers: dict[str, str] | None = None  # Claude Code's questions: each question → the owner's pick (a multi-select's joined)
    note: str = Field("", max_length=500)  # the owner's own words with it, for the agent


@app.post("/api/agents/ask/{aid}")
async def agents_ask_answer(aid: str, body: AskAnswerIn, request: Request):
    """The owner's answer (Allow / Deny in the notch or the window, Ctrl+Alt+Y / Ctrl+Alt+N; a pick for each of Claude Code's
    questions), or "gone": the hook stopped waiting (or the owner chose to answer in the agent's own window). "note" in the answer: how their
    words with a yes went, or null."""
    from . import watch
    if body.decision != "gone":  # the hook itself only ever says "gone"
        owner_only(request, "answer an agent's request")
    if body.decision == "always" and aid in core.asks and not core.asks[aid].get("always"):
        raise HTTPException(409, "This request can't be always allowed: allow or deny it.")
    a = core.asks.get(aid) or {}
    if a.get("questions") and body.decision == "allow" and not watch.answers_cover(a["questions"], body.answers):
        raise HTTPException(400, "Pick an answer to each of its questions (or answer in its own window).")
    if body.note.strip() and body.decision in ("allow", "always") and a and not a.get("can_note"):  # (nothing is decided, so nothing is lost)
        raise HTTPException(409, "A note can only go with Deny here. Clear it to allow.")
    ok, note = await core.ask_reply(aid, body.decision, body.answers, body.note)
    if not ok:
        raise HTTPException(404, "That request isn't waiting any more.")
    return {"ok": True, "note": note}


@app.get("/api/agents/chat")
async def agents_chat(key: str):
    """A session the notch shows, as a chat: the owner's words, the agent's own and its thinking where its log keeps the words, its last
    turns (core/watch.py chat_view; read on this ask only, never stored). The key must be one the watch is showing: matched, never opened
    as given."""
    agent = next((s["agent"] for s in core.watched if s.get("key") == key), None)
    if not agent:
        raise HTTPException(404, "That isn't a session Monday is watching now.")
    from . import watch
    got = await asyncio.to_thread(watch.chat_view, key, agent)
    return {"agent": agent, "thinking": got["thinking"],
            "turns": got["turns"] + core.notes_waiting(key, [t["text"] for t in got["turns"] if t["who"] == "you"])}


class SayIn(BaseModel):
    key: str
    text: str


@app.post("/api/agents/say")
async def agents_say(body: SayIn, request: Request):
    """The notch's "Write to": the owner's words for a session it shows: a Claude Code session's own hooks hand them over before its
    next step, or its wake hook once its turn is over (Monday.say_to_agent); a Codex session gets them through Codex's own queue
    (Monday.write_to: `codex queue`). -> {"queued", "how", "why"}; not queued: the notch copies the words for the owner to paste."""
    owner_only(request, "write to an agent")
    try:
        return await core.write_to(body.key, body.text)
    except ValueError as e:
        raise HTTPException(404, str(e))


@app.post("/api/agents/notes")
async def agents_notes(body: HookEventIn):
    """Its PreToolUse hook or its wake hook: the owner's words waiting for this session, handed over once (Monday.take_notes), or None."""
    return {"note": core.take_notes(body.transcript_path)}


class WaitIn(HookEventIn):
    since: float = 0.0  # when that wake hook began waiting (the newest one per session listens)


@app.post("/api/agents/waiting")
async def agents_waiting(body: WaitIn):
    """Its wake hook (core/agent_hooks.py wait), every agent_hooks.BEAT_S: it listens for this session's words -> {"stop"}: True when a
    newer one took over (Monday.agent_waiting)."""
    return core.agent_waiting(body.model_dump())


@app.get("/api/agents/hooks")
async def agents_hooks():
    """Which of Monday's hooks the owner's Claude Code has (core/agent_hooks.py installed: approvals from the notch, the Stop fix loop,
    the commit gate, the MCP check), read only, for the notch's Home card and Settings."""
    from . import agent_hooks, watch
    codex = await asyncio.to_thread(agent_hooks.codex_approvals)  # (asked_at: when it last really asked here, the only proof that its hook runs)
    return {**await asyncio.to_thread(agent_hooks.installed), "agents": list(watch.AGENTS), "off": sorted(watch.OFF),
            "codex": codex and {**codex, "asked_at": core.setting("codex_ask_at")},
            "places": [{"key": k, "name": agent_hooks.PLACES[k][0], "on": v} for k, v in (await asyncio.to_thread(agent_hooks.places)).items()],
            "ingest": f"http://127.0.0.1:{PORT}/api/agents/ingest",  # (where an agent Monday has no reader for reports its own activity)
            "server": {"command": agent_hooks.PYTHONW, "args": [agent_hooks.SCRIPT, "mcp"]}}  # (Settings → Agents' snippets for any agent)


@app.post("/api/agents/hooks/test")
async def agents_hooks_test(request: Request):
    """Settings → Agents' Send a test event: Monday's Stop hook run as the owner's Claude Code runs it, for a made-up session (Monday.hook_test)."""
    owner_only(request, "send a test event through your Claude Code's hook")
    return await core.hook_test()


class PlaceIn(BaseModel):
    which: str
    on: bool = True


@app.post("/api/agents/places")
async def agents_places_set(body: PlaceIn, request: Request):
    """Monday's MCP server put into Codex's, Gemini's, Cursor's or Kiro's own config, or taken out (agent_hooks.place_set, 2026-12-20): the owner's click
    each time, a dated copy first, only Monday's entry goes. This computer and Monday's window only."""
    if not is_local(request):
        raise HTTPException(403, "An agent's config is changed on this computer only.")
    owner_only(request, "change an agent's config")
    from . import agent_hooks
    if body.which not in agent_hooks.PLACES:
        raise HTTPException(400, "Name an agent Monday knows.")
    try:
        changed = await asyncio.to_thread(agent_hooks.place_set, body.which, body.on)
    except (ValueError, OSError) as e:
        raise HTTPException(409, f"Nothing was changed: {e}")
    core.receipt(None, "agent.places", "success", {"on": body.on, "which": body.which, "changed": changed})
    return await agents_hooks()


class HooksIn(BaseModel):
    which: list[str]   # keys of agent_hooks.HOOKS, "statusline" or "codex_approvals" (Codex's own hooks.json)
    on: bool = True


@app.post("/api/agents/hooks")
async def agents_hooks_set(body: HooksIn, request: Request):
    """Connect / Disconnect Monday's hooks in the owner's Claude Code (Settings → Agents, 2026-12-05, Dotpals'): their click each time, a
    dated copy of the file kept first, merged with their own entries; taken out, only Monday's go. This computer and Monday's window only."""
    if not is_local(request):
        raise HTTPException(403, "An agent's hooks are changed on this computer only.")
    owner_only(request, "change your agents' hooks")
    from . import agent_hooks
    which = [w for w in body.which if w in agent_hooks.HOOKS or w in ("statusline", "codex_approvals")]
    if not which:
        raise HTTPException(400, "Name a hook Monday knows.")
    hooks = [w for w in which if w in agent_hooks.HOOKS]
    try:
        done = await asyncio.to_thread(agent_hooks.install if body.on else agent_hooks.uninstall, hooks) if hooks else []
        if "statusline" in which:
            await asyncio.to_thread(agent_hooks.statusline_set, body.on)
            done.append("statusline")
        if "codex_approvals" in which and await asyncio.to_thread(agent_hooks.codex_approvals_set, body.on):
            done.append("codex_approvals")
            core.db.set_setting("codex_ask_at", None)  # (connected again, it has to ask once before it is called working)
    except (ValueError, OSError) as e:
        raise HTTPException(409, f"The settings weren't changed: {e}")
    core.receipt(None, "agent.hooks", "success", {"on": body.on, "which": which, "changed": done})
    return {**await agents_hooks(), "changed": done}  # (all of it, as the page draws every row from what comes back)


@app.get("/api/agents/checks")
async def agents_checks():
    """Jev's double-checks of unclear test runs lately (Settings' health line), and whether Jev is set up at all."""
    return {"checks": core.jev_checks, "configured": core.jev.configured(), "on": core.setting("tests_double_check", True) is not False}


@app.post("/api/agents/checks/test")
async def agents_checks_test(request: Request):
    """Test connection: Jev asked once about a made-up unclear test run (the owner's click: a Jev call costs a little)."""
    owner_only(request, "test Jev's double-check")
    from . import evidence
    r = await core.jev_check(evidence.for_jev({"cmd": "npm test | tail -3", "ok": True, "out": "PASS src/a.test.js\nTests: 3 passed, 3 total"}))
    return {"status": r.get("status"), "p": r.get("p"), "ms": core.jev_checks[-1]["ms"] if core.jev_checks else None,
            "error": core.jev_checks[-1]["error"] if core.jev_checks else None}


@app.get("/api/agents/brief")
async def agents_brief():
    """Dotpals' morning brief: what the owner's agents did since yesterday began, in one line ("" when nothing), read from their logs."""
    from . import watch
    projects = await asyncio.to_thread(watch.brief)
    return {"line": watch.brief_line(projects), "projects": projects, "date": time.strftime("%Y-%m-%d")}


@app.get("/api/routines")
async def routines_list(start: float | None = None, end: float | None = None):
    """OpenMausBot's routines: each with its schedule in words, the week's receipts and its times still to come (the calendar), the bots."""
    return core.routines_view(start, end)


class RoutineIn(BaseModel):
    name: str | None = None
    prompt: str | None = None
    bot: str | None = None
    enabled: bool | None = None
    schedule: dict | None = None
    minutes: int | None = None


def _routine_bot(body):
    if body.bot is not None and not bots.find(core.db, body.bot):
        raise HTTPException(400, f"{body.bot} isn't one of your bots.")


@app.post("/api/routines")
async def routine_add(body: RoutineIn, request: Request):
    """A new routine: a bot's prompt on a schedule, run unattended; so Monday's own window only, as a webhook is."""
    owner_only(request, "add a routine")
    _routine_bot(body)
    try:
        r = core.routines.create(body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    core.receipt(None, "routine.add", "success", {"name": r["name"], "bot": r["bot"]})
    core.emit("ROUTINES_CHANGED", {}, persist=False)
    return r


@app.post("/api/routines/{rid}")
async def routine_change(rid: str, body: RoutineIn, request: Request):
    owner_only(request, "change a routine")
    _routine_bot(body)
    try:
        r = core.routines.update(rid, body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not r:
        raise HTTPException(404, "No such routine.")
    core.emit("ROUTINES_CHANGED", {}, persist=False)
    return r


@app.delete("/api/routines/{rid}")
async def routine_delete(rid: str, request: Request):
    owner_only(request, "delete a routine")
    if not core.routines.remove(rid):
        raise HTTPException(404, "No such routine.")
    core.receipt(None, "routine.delete", "success", {"id": rid})
    core.emit("ROUTINES_CHANGED", {}, persist=False)
    return {"ok": True}


@app.post("/api/routines/{rid}/run")
async def routine_run(rid: str, request: Request):
    """Run now: queued like a scheduled run, started when its bot is free."""
    owner_only(request, "run a routine")
    run = core.routines.run_now(rid)
    if not run:
        raise HTTPException(404, "No such routine.")
    core.emit("ROUTINE_RUN", {"run": run}, persist=False)
    return run


@app.get("/api/routines/attention")
async def routines_attention():
    """The runs that went wrong and still need a look (Routines.attention): the sidebar's number."""
    return {"attention": core.routines.attention()[:50]}


@app.post("/api/routines/runs/{run_id}/seen")
async def routine_seen(run_id: str, request: Request):
    owner_only(request, "mark a routine's run seen")
    run = core.routines.seen(run_id)
    if not run:
        raise HTTPException(404, "That run didn't go wrong, or isn't here.")
    core.emit("ROUTINES_CHANGED", {}, persist=False)
    return run


@app.post("/api/routines/runs/{run_id}/cancel")
async def routine_cancel(run_id: str, request: Request):
    """A run cancelled: one still queued never starts; one going is marked cancelled and its task stopped (2026-12-05, after OpenMausBot's
    cancel, which interrupts the turn: before, only the receipt said cancelled while the task went on)."""
    owner_only(request, "cancel a routine's run")
    was = core.routines.find(run_id) or {}
    tid = was.get("task_id") if was.get("status") in ("running", "waiting") else None
    run = core.routines.cancel(run_id)
    if not run:
        raise HTTPException(404, "That run isn't queued or going.")
    stopped = bool(tid) and await core.stop_task(tid, source_of(request))
    if not tid and was.get("message_id"):  # (a run answered in words has no task: its reply is stopped; until 2026-12-20 it went on being written)
        stopped = core.stop_reply(was["message_id"])
    core.emit("ROUTINE_RUN", {"run": run}, persist=False)
    return {**run, "task_stopped": stopped}


@app.get("/api/rewind")
async def rewind_points(key: str):
    """The restore points of a session the notch shows (Settings → Restore points): its requests that can be rewound, newest first."""
    return {"on": core.setting("restore_points", False) is True, "points": core.rewind_points(key)}


class RewindIn(BaseModel):
    id: str
    paths: list[str] = []
    now: str = ""


@app.post("/api/rewind/preview")
async def rewind_preview(body: RewindIn):
    """What rewinding the request would do now: each file's change, the diff back to before, and the tree a rewind must still find."""
    try:
        return await core.rewind_preview(body.id)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/rewind")
async def rewind(body: RewindIn, request: Request):
    """The picked files put back as they were before the request, only if nothing changed since the preview. Monday's window only."""
    owner_only(request, "rewind a request")
    try:
        return await core.rewind(body.id, body.paths, body.now)
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/api/rewind/undo")
async def rewind_undo(body: RewindIn, request: Request):
    """The rewind undone: those files as they were just before it. Monday's window only."""
    owner_only(request, "undo a rewind")
    try:
        return await core.rewind_undo(body.id)
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.get("/api/agents/handoff")
async def agents_handoff_note(key: str):
    """Dotpals' hand-off note for a session the notch shows (Continue in ▾, Copy), and the agents it can go to here."""
    try:
        return await core.handoff(key)
    except ValueError as e:
        raise HTTPException(404, str(e))


class HandoffIn(BaseModel):
    key: str
    agent: str
    fresh: bool = False  # a new session in that folder, without the note


@app.post("/api/agents/handoff")
async def agents_handoff(body: HandoffIn, request: Request):
    """Continue in: the note saved and the agent started in the session's own folder, in a console of its own (fresh: without the note). Monday's
    window only."""
    owner_only(request, "start an agent")
    try:
        return await core.handoff(body.key, body.agent, body.fresh)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/agents/story")
async def agents_story(key: str):
    """Dotpals' Story: today's work of one session the notch shows now, in plain words (its log read whole on this ask only, never
    stored). The key must be one the watch is showing: it is matched, never opened as given."""
    agent = next((s["agent"] for s in core.watched if s.get("key") == key), None)
    if not agent:
        raise HTTPException(404, "That isn't a session Monday is watching now.")
    from . import watch
    entries, s = await asyncio.to_thread(watch.story, key, agent)
    with core.watch_lock:  # (Dotpals' crossing note: a file another of the owner's sessions changed close by; 2026-12-05)
        cross = watch.crossings(watch.scan(core.watch_cache), key, time.time())
    lines = watch.story_words(agent, entries, s, shown=watch.STORY_SHOWN) + [f"! {c}" for c in cross]
    return {"agent": agent, "project": s.get("project"), "requests": len(entries), "lines": lines,
            "text": "\n".join(watch.story_words(agent, entries, s) + [f"! {c}" for c in cross])}


class DictateIn(BaseModel):
    text: str = Field(max_length=20000)


@app.post("/api/dictate")
async def dictate(body: DictateIn, request: Request):
    """The dictate key's words typed where the owner's cursor is (2026-12-12, Phase 5; Dotpals' dictate): Monday's own window only."""
    from .computer import ComputerError
    owner_only(request, "type dictated words")
    try:
        return await core.dictate(body.text)
    except ComputerError as e:
        raise HTTPException(409, str(e))


class IngestIn(BaseModel):
    agent: str = Field(max_length=200)
    session: str = Field("", max_length=200)
    kind: str = Field(max_length=20)
    text: str = Field("", max_length=20000)
    cwd: str = Field("", max_length=1000)
    path: str = Field("", max_length=1000)
    id: str = Field("", max_length=200)
    ok: bool | None = None


@app.post("/api/agents/ingest")
async def agents_ingest(body: IngestIn):
    """Any agent (Dotpals' generic adapter, 2026-12-08): an agent Monday has no reader for reports its own activity (this computer only, as
    every route). Shown with the owner's sessions, marked untrusted: never a gate's, check_my_work's, an MCP answer's or the report card's
    evidence (watch.ingest). Off while the owner turns "Any agent" off in Settings → Agents."""
    from . import watch
    if "Any agent" in watch.OFF:
        raise HTTPException(403, "Monday doesn't take agents' own reports now: \"Any agent\" is off in Settings → Agents.")
    try:
        key = watch.ingest(body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"key": key, "untrusted": True}


HISTORY_DAYS = (1, 7)  # the agents history window: the last day or the last week


@app.get("/api/agents/history")
async def agents_history(days: int = 1, agent: str | None = None, q: str | None = None):
    """The agents history window (Dotpals' dashboard, 2026-12-08): the owner's sessions of the last day or week, read from the agents' own
    logs on this ask (never stored): each session with its requests (those `q` finds), the overview, the report card, the map and the recap."""
    if days not in HISTORY_DAYS:
        raise HTTPException(400, "days: 1 or 7.")
    from . import watch
    now = time.time()
    since = now - days * 86400

    def read():
        with core.watch_lock:
            return watch.history(core.watch_cache, since, now)
    items = [it for it in await asyncio.to_thread(read) if not agent or it["summary"].get("agent") == agent]
    core.history_keys = {it["key"]: it["summary"].get("agent") for it in items}
    rows = [r for r in (watch.session_row(it, q) for it in items) if r["requests"] or (not q and r["state"] == "working")]  # (a log that only
    #       changed: listed while it works on a request from before the period)
    card, title = watch.report_card(items), "the last 24 hours" if days == 1 else "the last 7 days"
    return {"days": days, "since": since, "agents": list(watch.AGENTS), "off": sorted(watch.OFF), "sessions": rows,
            "overview": watch.overview(items, since, now), "map": watch.map_view(items, since),
            "report": {"agents": [a["name"] for a in card], "rows": watch.report_rows(card),
                       "markdown": watch.report_markdown(f"Agent report card, {title}", card)},
            "recap": watch.brief_markdown(f"{'Morning brief' if days == 1 else 'Weekly recap'}, {title}", items)}


@app.get("/api/agents/history/session")
async def agents_history_session(key: str):
    """One session of the history, its log read whole on this ask (never stored): every request (Simple: its result; Detailed: its turns in
    the log), its files, its log's last turns (each a step to jump to; the requests' places are the replay's marks), its Markdown. The key
    must be one the history just listed: matched, never opened as given."""
    agent = core.history_keys.get(key)
    if not agent:
        raise HTTPException(404, "Open it from the history's list first.")
    from . import watch
    entries, s = await asyncio.to_thread(watch.requests_of, key, agent)
    chat = await asyncio.to_thread(watch.chat_view, key, agent, watch.LOG_TURNS) if s and not key.startswith("ingest:") else {"turns": []}
    turns, events = chat["turns"], chat.get("events") or []
    places, project = watch.chapters(entries, turns), (s or {}).get("project")
    return {"agent": agent, "project": project, "cwd": (s or {}).get("cwd"), "readable": s is not None,
            "requests": [{**watch.entry_view(e, agent, project), "turn": t} for e, t in zip(entries, places)],
            "files": watch.files_view(entries, s), "turns": turns, "marks": sorted({t for t in places if t is not None} | {x["turn"] for x in events}), "events": events,
            "markdown": watch.session_markdown(agent, project, entries)}


@app.get("/api/ai-tools")
async def ai_tools(refresh: bool = False):
    return {"tools": await core.ai_tools_list(refresh), "checked_at": core.ai_tools_at,
            "providers": providers.registry(await core.health.ollama()),  # the chat AIs, beside the coding agents
            "engine_errors": core.engine_errors, "keys": [k for k in jevmod.ENV_KEYS if jevmod.setting(k)]}  # key names set, never their values


class SetupIn(BaseModel):
    what: str = "install"  # install (the tool's own installer) | login (its own sign-in, in a console window)


@app.post("/api/ai-tools/{key}/setup")
async def ai_tool_setup(key: str, body: SetupIn, request: Request):
    """Connections' one click (this computer only): Install streams the installer's output as TOOL_SETUP events; Sign in opens the tool's own login."""
    if not is_local(request):
        raise HTTPException(403, "Installing or signing in tools is done on this computer only.")
    owner_only(request, "install or sign in a tool")
    if body.what not in ("install", "login"):
        raise HTTPException(400, "install or login")
    try:
        return await core.setup_tool(key, body.what)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/ai-tools/{key}/open")
async def ai_tool_open(key: str, request: Request):
    """The notch's dock: the tool opened in its own window in the current project (this computer only)."""
    if not is_local(request):
        raise HTTPException(403, "Tools are opened on this computer only.")
    try:
        return await core.open_tool(key)
    except ValueError as e:
        raise HTTPException(400, str(e))


class KeyIn(BaseModel):
    name: str
    value: str


@app.post("/api/keys")
async def key_save(body: KeyIn, request: Request):
    """A key pasted in Connections goes into Monday/.env (this computer only). The answer names the key, never its value."""
    if not is_local(request):
        raise HTTPException(403, "Keys are added on this computer only.")
    owner_only(request, "add a key")
    try:
        return {"checked": await core.save_key(body.name, body.value), "saved": body.name}
    except ValueError as e:
        raise HTTPException(400, str(e))


class EngineIn(BaseModel):
    key: str = ""
    name: str
    cli: str
    coding: bool = True
    mcp: bool = False


@app.post("/api/engines")
async def engine_save(body: EngineIn, request: Request):
    """A custom ACP engine into data/engines.json (core/engines.py; MausBot's customAcp shape). This computer only."""
    if not is_local(request):
        raise HTTPException(403, "Engines are added on this computer only.")
    owner_only(request, "add an engine")
    try:
        return {"key": await core.save_engine(body.key or body.name, body.name, body.cli, body.coding, body.mcp)}
    except ValueError as e:
        raise HTTPException(400, str(e))


# -- MCP servers (core/mcphub.py, the builder core/mcpbuild.py; docs/adr/0016) -----------------------------------------------------------
# Reading is this computer's; every change is the owner's (the window token). An agent reaches its granted tools only through its gateway
# (core/mcpgate.py), with its task's token: /api/mcp/gateway/*.
class McpConfigIn(BaseModel):
    config: dict


class McpEnabledIn(BaseModel):
    enabled: bool


class McpAccessIn(BaseModel):
    agents: list[str] | None = None
    grants: list[str] | None = None
    local_only: bool | None = None
    disabled_tools: list[str] | None = None
    enabled_tools: list[str] | None = None
    tool_categories: dict[str, str] | None = None


class McpSecretIn(BaseModel):
    name: str
    value: str


class McpCallIn(BaseModel):
    tool: str
    arguments: dict = {}


class McpUriIn(BaseModel):
    uri: str


class McpPromptIn(BaseModel):
    name: str
    arguments: dict[str, str] = {}
    send: bool = False   # its messages to Monday as the owner's request (marked as that server's prompt)


class McpImportIn(BaseModel):
    text: str | None = None
    path: str | None = None
    add: bool = False    # False: only what it would add (values hidden); True: added


class McpTestIn(BaseModel):
    config: dict
    tool: str | None = None
    arguments: dict | None = None


class McpGatewayCallIn(BaseModel):
    name: str
    arguments: dict = {}


class McpProjectIn(BaseModel):
    name: str
    template: str = "general"
    description: str = ""


class McpSpecIn(BaseModel):
    spec: dict


class McpToolIn(BaseModel):
    tool: dict


class McpPathIn(BaseModel):
    path: str | None = None


class McpCustomIn(BaseModel):
    name: str = ""
    url: str


class McpConnectorIn(BaseModel):
    source: str               # "github" (GitHub's MCP registry) or "official" (the MCP Registry)
    name: str                 # the entry's name there: Core adds from its own copy, never from what the window sends
    kind: str = "remote"      # its remote endpoint, or its npm / PyPI package
    index: int = 0
    values: dict[str, str] = {}
    run_code: bool = False    # the owner confirmed that a package runs its publisher's code on this PC


def _mcp_err(e):
    from . import mcphub
    if isinstance(e, KeyError):
        return HTTPException(404, f"No MCP server or project {e.args[0] if e.args else ''}.")
    if isinstance(e, (mcphub.Invalid, ValueError, FileNotFoundError, PermissionError)):
        return HTTPException(400, str(e))
    raise e


def _gateway_holder(request: Request, hand=False):
    """Whose token this is. `hand`: the screen agent's own (core/cua_proxy.py), which opens its one route and no other; nor does another open that one."""
    tok = (request.headers.get("authorization") or "").removeprefix("Bearer ").strip()
    h = core.mcp.who_holds(tok)
    if not h:
        raise HTTPException(401, "This session has no gateway token Monday knows (or its task has ended).")
    if bool(h.get("hand")) != hand:
        raise HTTPException(403, "This token isn't for that.")
    return h


class McpHandIn(BaseModel):
    op: Literal["read", "act"]  # a window it read | what it is about to do in one
    title: str = Field("", max_length=500)
    process: str = Field("", max_length=300)
    dialog: str = Field("", max_length=1500)
    seen: list[dict] = Field([], max_length=20)
    acts: list[dict] = Field([], max_length=60)


@app.post("/api/mcp/gateway/hand")
async def mcp_gateway_hand(body: McpHandIn, request: Request):
    """The screen agent before it acts (docs/adr/0056): ruled on as Monday's own steps are; the owner's yes through its task when it asks."""
    return await core.hand(_gateway_holder(request, hand=True), body.model_dump())


@app.get("/api/mcp/gateway/tools")
async def mcp_gateway_tools(request: Request):
    """The tools an agent's gateway lists: those the owner gave that agent, connected now."""
    holder = _gateway_holder(request)
    return {"tools": ([] if holder.get("lean") else core.mcp.gateway_tools(holder["agent"])) + core.team_tools(holder)}  # (a bot's: its team, 2026-12-18)


@app.post("/api/mcp/gateway/call")
async def mcp_gateway_call(body: McpGatewayCallIn, request: Request):
    """One call from an agent's gateway: checked, ruled on (the owner's yes through its task when it asks), made, recorded."""
    return await core.mcp_gateway_held(_gateway_holder(request), body.name, body.arguments)


@app.get("/api/mcp/gateway/resources")
async def mcp_gateway_resources(request: Request):
    return core.mcp_gateway_resources(_gateway_holder(request))


@app.get("/api/mcp/gateway/resource-templates")
async def mcp_gateway_resource_templates(request: Request):
    return core.mcp_gateway_resource_templates(_gateway_holder(request))


@app.post("/api/mcp/gateway/read")
async def mcp_gateway_read(body: McpUriIn, request: Request):
    try:
        return await core.mcp_gateway_read(_gateway_holder(request), body.uri)
    except Exception as e:
        raise _mcp_err(e)


@app.get("/api/mcp/builder")
async def mcp_builder():
    """The builder: its workspace, templates and projects (each with its problems, and the server it is registered as)."""
    from . import mcpbuild
    ws = mcpbuild.workspace(core.setting("mcp_workspace"))
    reg = {cfg.get("project"): sid for sid, cfg in core.mcp.servers_cfg.items() if cfg.get("project")}
    return {"workspace": str(ws), "templates": [{"key": k, "label": t["label"], "description": t["description"]} for k, t in mcpbuild.TEMPLATES.items()],
            "projects": [{**p, "registered": reg.get(p["path"])} for p in mcpbuild.projects(ws)], "new_tool": mcpbuild.NEW_TOOL,
            "kinds": list(__import__("core.mcpserver", fromlist=["KINDS"]).KINDS)}


@app.post("/api/mcp/builder")
async def mcp_builder_create(body: McpProjectIn, request: Request):
    owner_only(request, "make an MCP server project")
    from . import mcpbuild
    try:
        path = await asyncio.to_thread(mcpbuild.create, mcpbuild.workspace(core.setting("mcp_workspace")), body.name, body.template, body.description)
    except Exception as e:
        raise _mcp_err(e)
    core.receipt(None, "mcp.project.create", "success", {"project": str(path), "template": body.template})
    return {"slug": path.name, "path": str(path), "problems": mcpbuild.check(path, VERSION)}


def _project(slug):
    from . import mcpbuild
    try:
        return mcpbuild.project(mcpbuild.workspace(core.setting("mcp_workspace")), slug)
    except (ValueError, FileNotFoundError) as e:
        raise HTTPException(404, str(e))


@app.get("/api/mcp/builder/{slug}")
async def mcp_builder_get(slug: str):
    from . import mcpbuild
    path = _project(slug)
    reg = next((sid for sid, cfg in core.mcp.servers_cfg.items() if cfg.get("project") == str(path)), None)
    return {"slug": slug, "path": str(path), "spec": mcpbuild.load(path), "problems": mcpbuild.check(path, VERSION), "registered": reg,
            "runtime_current": mcpbuild._runtime_current(path), "files": sorted(x.relative_to(path).as_posix() for x in path.rglob("*") if x.is_file())[:200]}


@app.put("/api/mcp/builder/{slug}")
async def mcp_builder_save(slug: str, body: McpSpecIn, request: Request):
    owner_only(request, "change an MCP server project")
    from . import mcpbuild
    path = _project(slug)
    problems = await asyncio.to_thread(mcpbuild.save, path, body.spec)
    core.receipt(None, "mcp.project.save", "success" if not problems else "partial", {"project": str(path), "problems": len(problems)})
    return {"problems": problems}


@app.post("/api/mcp/builder/{slug}/tool")
async def mcp_builder_tool(slug: str, body: McpToolIn, request: Request):
    owner_only(request, "change an MCP server project")
    from . import mcpbuild
    return {"problems": await asyncio.to_thread(mcpbuild.put_tool, _project(slug), body.tool)}


@app.post("/api/mcp/builder/{slug}/runtime")
async def mcp_builder_runtime(slug: str, request: Request):
    owner_only(request, "change an MCP server project")
    from . import mcpbuild
    await asyncio.to_thread(mcpbuild.update_runtime, _project(slug))
    return {"ok": True}


@app.post("/api/mcp/builder/{slug}/test")
async def mcp_builder_test(slug: str, request: Request, body: McpCallIn | None = None):
    """The project run as a real MCP server (stdio, its own .env), discovered, and a tool called when one is named."""
    owner_only(request, "run an MCP server project")
    from . import mcpbuild
    path = _project(slug)
    problems = mcpbuild.check(path, VERSION)
    if problems:
        return {"ok": False, "problems": problems}
    cfg = {**mcpbuild.server_config(path), "env": {}}  # (its own .env, as when any client runs it)
    out = await core.mcp.test(cfg, tool=(body.tool if body and body.tool else None), arguments=(body.arguments if body else None))
    core.receipt(None, "mcp.project.test", "success" if out.get("ok") else "failed", {"project": str(path), "ms": out.get("ms")})
    return out


@app.post("/api/mcp/builder/{slug}/register")
async def mcp_builder_register(slug: str, request: Request):
    """The project as one of Monday's MCP servers (stdio; its variables as references: secrets go in the vault), or its entry updated."""
    owner_only(request, "add an MCP server")
    from . import mcpbuild
    path = _project(slug)
    problems = mcpbuild.check(path, VERSION)  # (an incompatible plugin is never registered: docs/adr/0021)
    if problems:
        raise HTTPException(400, "Fix the project first: " + "; ".join(problems[:5]))
    cfg = mcpbuild.server_config(path)
    sid = next((s for s, c in core.mcp.servers_cfg.items() if c.get("project") == str(path)), None)
    try:
        if sid:
            await core.mcp.edit(sid, cfg)
        else:
            sid = await core.mcp.add(cfg, "custom")
    except Exception as e:
        raise _mcp_err(e)
    return {"id": sid}


@app.post("/api/mcp/builder/{slug}/export")
async def mcp_builder_export(slug: str, body: McpPathIn, request: Request):
    owner_only(request, "export an MCP server project")
    from . import mcpbuild
    path = _project(slug)
    dest = await asyncio.to_thread(mcpbuild.export, path, body.path or None)
    core.receipt(None, "mcp.project.export", "success", {"project": str(path), "zip": str(dest)})
    return {"path": str(dest)}


@app.post("/api/mcp/builder/import")
async def mcp_builder_import(body: McpPathIn, request: Request):
    """A project from its zip: new, or an update of the project of the same slug (docs/adr/0021): checked before anything runs, an
    update tried for real (Hub.test) before it replaces the old one, the old one kept, and put back if the hub can't take the new one."""
    owner_only(request, "import an MCP server project")
    from . import mcpbuild
    if not body.path or not Path(body.path).is_file():
        raise HTTPException(400, "Choose the project's .zip.")
    ws = mcpbuild.workspace(core.setting("mcp_workspace"))
    try:
        st = await asyncio.to_thread(mcpbuild.stage, ws, body.path, VERSION)
    except Exception as e:
        raise _mcp_err(e)
    what = {"project": str(ws / st["slug"]), "zip": body.path, "version": st["version"], "replaces": st["replaces"]}
    if st["replaces"]:
        tried = await core.mcp.test({**mcpbuild.server_config(st["staged"]), "env": {}})  # (its own .env, as when any client runs it)
        if not tried.get("ok"):
            await asyncio.to_thread(mcpbuild.discard, st["staged"])
            core.receipt(None, "mcp.project.update", "failed", {**what, "error": tried.get("error")})
            raise HTTPException(409, f"Version {st['version']} didn't start, so {st['replaces']} stays: {tried.get('error')}")
    sid = next((s for s, c in core.mcp.servers_cfg.items() if c.get("project") == str(ws / st["slug"])), None)
    if sid and core.mcp.conns.get(sid):
        await core.mcp.conns[sid].stop("disabled")  # (its process holds the folder: Windows won't move it while it runs)
    try:
        path = await asyncio.to_thread(mcpbuild.place, st["staged"], ws)
    except OSError as e:
        await asyncio.to_thread(mcpbuild.discard, st["staged"])
        if sid:
            await core.mcp.restart(sid)
        core.receipt(None, "mcp.project.update" if st["replaces"] else "mcp.project.import", "failed", {**what, "error": str(e)})
        raise HTTPException(409, f"Couldn't put it in place, nothing changed: {e}")
    if sid:
        try:
            await core.mcp.edit(sid, mcpbuild.server_config(path))
        except Exception as e:  # the hub refused the new one: the old one back (DeepSeek Harness reinstalls the old version the same way)
            if not st["replaces"]:
                raise _mcp_err(e)
            path = await asyncio.to_thread(mcpbuild.roll_back, ws, st["slug"])
            await core.mcp.edit(sid, mcpbuild.server_config(path))
            core.receipt(None, "mcp.project.update", "rolled_back", {**what, "error": str(e)})
            raise HTTPException(409, f"The hub couldn't take version {st['version']}, so {st['replaces']} is back: {e}")
    core.receipt(None, "mcp.project.update" if st["replaces"] else "mcp.project.import", "success", what)
    return {"slug": path.name, "path": str(path), "problems": mcpbuild.check(path, VERSION), "version": st["version"], "updated_from": st["replaces"]}


@app.get("/api/mcp")
async def mcp_list():
    """The owner's MCP servers with their real state (no secret's value, ever), the roles and categories access is given in."""
    from . import mcphub
    return {"servers": core.mcp.servers(), "summary": core.mcp.summary(), "roles": mcphub.ROLES, "vault": core.mcp.vault.available(),
            "categories": {k: {"words": w, "level": lv} for k, (w, lv) in mcphub.CATEGORIES.items()}}


@app.post("/api/mcp")
async def mcp_add(body: McpConfigIn, request: Request):
    owner_only(request, "add an MCP server")
    try:
        sid = await core.mcp.add(body.config)
    except Exception as e:
        raise _mcp_err(e)
    return {"id": sid, "server": core.mcp.view(sid)}


@app.post("/api/mcp/test")
async def mcp_test(body: McpTestIn, request: Request):
    """A config tried once (connected, discovered, a tool called when named) without adding it."""
    owner_only(request, "test an MCP server")
    return await core.mcp.test(body.config, tool=body.tool, arguments=body.arguments)


@app.post("/api/mcp/import")
async def mcp_import(body: McpImportIn, request: Request):
    """Servers from a pasted config or a config file (Claude Desktop's, Claude Code's .mcp.json, Cursor's, VS Code's): first what would be
    added (values hidden), then, with add, added (secret-looking values into the vault)."""
    owner_only(request, "add MCP servers")
    from . import mcphub
    text = body.text
    if body.path:
        try:
            text = Path(body.path).read_text("utf-8")
        except OSError as e:
            raise HTTPException(400, f"Couldn't read it: {e}")
    try:
        found = mcphub.parse_import(text or "")
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not body.add:
        return {"servers": [{"name": n, "transport": mcphub.normal(c, "x")["transport"] if isinstance(c, dict) else None,
                             "command": c.get("command"), "args": c.get("args"), "url": c.get("url"),
                             "env": sorted((c.get("env") or {}).keys()), "headers": sorted((c.get("headers") or {}).keys())} for n, c in found]}
    added, failed = [], []
    for n, c in found:
        try:
            added.append(await core.mcp.add({**c, "name": c.get("name") or n}, "imported"))
        except Exception as e:
            failed.append({"name": n, "error": str(e)})
    return {"added": added, "failed": failed}


# -- Connectors (docs/adr/0017): Discover's directory, Add custom connector, sign-in ----------------------------------------------------
def _entry_view(e, added):
    """A directory entry as the window draws it (the registries' public data; whether it is added already)."""
    hit = added.get(e["name"]) or next((added[r["url"].rstrip("/")] for r in e["remotes"] if r["url"].rstrip("/") in added), None)
    return {**{k: e.get(k) for k in ("name", "source", "title", "description", "publisher", "check", "stars", "version", "website",
                                     "repository", "published", "updated", "remotes", "packages", "via")}, "icon": bool(e.get("icon")), "added": hit}


async def _catalog_again(read=None):
    await asyncio.shield(read or core.mcp.catalog.start())
    core.emit("MCP_CATALOG", {"read_at": core.mcp.catalog.read_at, "error": core.mcp.catalog.error}, persist=False)


@app.get("/api/mcp/catalog")
async def mcp_catalog(q: str | None = None, section: str | None = None):
    """Discover: its sections (a few cards each), one section whole (section=popular|updated|new), or what matches q (both lists, then
    the official registry by name, live). A copy that is missing, part of a list or older than 12 h is read again on the side, the copy
    there is shown meanwhile ("reading"), and MCP_CATALOG says when it's done (the first read took 107 s on 2026-10-31: never waited on)."""
    from . import mcphub
    cat, added = core.mcp.catalog, core.mcp.added()
    if cat.stale() and not cat.reading():  # (the read starts now, so this answer already says "reading")
        asyncio.get_running_loop().create_task(_catalog_again(cat.start()))
    about = {"read_at": cat.read_at, "error": cat.error, "reading": cat.reading()}
    if q:
        hits, err = await cat.search(q)
        return {**about, "entries": [_entry_view(e, added) for e in hits], "search_error": err}
    secs = cat.sections()
    if section:
        s = next((s for s in secs if s[0] == section), None)
        if s is None:
            raise HTTPException(404, "No such section.")
        return {**about, "key": s[0], "title": s[1], "note": s[2], "entries": [_entry_view(e, added) for e in s[3]]}
    return {**about, "sections": [{"key": k, "title": t, "note": n, "count": len(es), "entries": [_entry_view(e, added) for e in
                                                                                                 es[:mcphub.SECTION_SHOWN]]} for k, t, n, es in secs]}


@app.post("/api/mcp/catalog/refresh")
async def mcp_catalog_refresh(request: Request):
    owner_only(request, "read the connector directories again")
    await _catalog_again()
    return {"read_at": core.mcp.catalog.read_at, "error": core.mcp.catalog.error}


@app.post("/api/mcp/catalog/add")
async def mcp_catalog_add(body: McpConnectorIn, request: Request):
    """A connector from Discover: its remote endpoint (its sign-in started when the service wants one), or its package after the owner
    confirmed running its publisher's code here."""
    owner_only(request, "add a connector")
    try:
        sid = await core.mcp.add_connector(body.source, body.name, (body.kind, body.index), body.values, body.run_code)
    except Exception as e:
        raise _mcp_err(e)
    return {"id": sid, "server": core.mcp.view(sid)}


@app.post("/api/mcp/custom")
async def mcp_custom(body: McpCustomIn, request: Request):
    """Add custom connector: a name and the server's address, connected once for real first; added unless it can't be reached."""
    owner_only(request, "add a connector")
    try:
        out = await core.mcp.custom(body.name, body.url)
    except Exception as e:
        raise _mcp_err(e)
    return {**out, "server": core.mcp.view(out["added"]) if out["added"] else None}


@app.get("/api/mcp/apps")
async def mcp_apps(q: str = ""):
    """The apps Composio connects (its public list, core/apps.py) that match q, and the owner's Composio connector with its state."""
    await core.mcp.apps.read()
    rows, total = core.mcp.apps.search(q)
    sid, state = apps.connector(core.mcp)
    return {"apps": rows, "total": total, "all": len(core.mcp.apps.rows), "read_at": core.mcp.apps.read_at, "error": core.mcp.apps.error, "connector": sid, "state": state}


class McpAppIn(BaseModel):
    slug: str = Field(max_length=80)


@app.post("/api/mcp/apps/connect")
async def mcp_app_connect(body: McpAppIn, request: Request):
    """The page where the owner signs in to one app of Composio's list: the window opens it in their own browser."""
    owner_only(request, "connect an app")
    if body.slug not in {r["slug"] for r in core.mcp.apps.rows}:
        raise HTTPException(404, "That app isn't in Composio's list.")
    try:
        return await apps.connect(core.mcp, body.slug)
    except ValueError as e:
        raise HTTPException(502, str(e))


@app.get("/api/mcp/icon")
async def mcp_icon(source: str | None = None, name: str | None = None, id: str | None = None):
    """A connector's logo as {"media", "data" (base64)}: from the address in Core's own copy of its entry, never one a caller names.
    JSON, not the image itself, so no browser ever opens a server's SVG at Core's address."""
    import base64
    url = ((core.mcp.servers_cfg.get(id) or {}).get("catalog") or {}).get("icon") if id else core.mcp.catalog.icon_url(source, name)
    got = await core.mcp.catalog.icon(url) if url else None
    if not got:
        raise HTTPException(404, "No logo.")
    return {"media": got[1], "data": base64.b64encode(got[0]).decode("ascii")}


@app.get("/api/mcp/{sid}")
async def mcp_get(sid: str):
    try:
        return core.mcp.view(sid, full=True)
    except KeyError as e:
        raise _mcp_err(e)


@app.put("/api/mcp/{sid}")
async def mcp_edit(sid: str, body: McpConfigIn, request: Request):
    owner_only(request, "change an MCP server")
    try:
        return await core.mcp.edit(sid, body.config)
    except Exception as e:
        raise _mcp_err(e)


@app.delete("/api/mcp/{sid}")
async def mcp_remove(sid: str, request: Request):
    owner_only(request, "remove an MCP server")
    try:
        await core.mcp.remove(sid)
    except Exception as e:
        raise _mcp_err(e)
    return {"ok": True}


@app.post("/api/mcp/{sid}/enabled")
async def mcp_enabled(sid: str, body: McpEnabledIn, request: Request):
    owner_only(request, "switch an MCP server on or off")
    try:
        await core.mcp.set_enabled(sid, body.enabled)
    except Exception as e:
        raise _mcp_err(e)
    return core.mcp.view(sid)


@app.post("/api/mcp/{sid}/access")
async def mcp_access(sid: str, body: McpAccessIn, request: Request):
    """Who may use the server, what it may do, which models may plan with it, which of its tools are off."""
    owner_only(request, "change an MCP server's access")
    try:
        before = list(core.mcp.servers_cfg[sid].get("agents") or [])
        out = core.mcp.set_access(sid, **body.model_dump())
    except Exception as e:
        raise _mcp_err(e)
    if body.agents is not None and sorted(body.agents) != sorted(before):
        from . import workers
        workers.drop_spares()  # (a spare's session was opened with the gateway it had then: the next one opens with the new access)
    return out


@app.post("/api/mcp/{sid}/secret")
async def mcp_secret(sid: str, body: McpSecretIn, request: Request):
    """A secret the server's config refers to (${secret:NAME}), into the vault (Windows Credential Manager); never returned."""
    owner_only(request, "set an MCP server's secret")
    try:
        await core.mcp.set_secret(sid, body.name, body.value)
    except Exception as e:
        raise _mcp_err(e)
    return {"ok": True, "secrets": core.mcp.view(sid)["secrets"]}


@app.post("/api/mcp/{sid}/signin")
async def mcp_signin(sid: str, request: Request):
    """The owner's Sign in: the connector's next attempt may open the service's sign-in page in their own browser."""
    owner_only(request, "sign in to a connector")
    try:
        await core.mcp.signin(sid)
    except Exception as e:
        raise _mcp_err(e)
    return core.mcp.view(sid)


@app.post("/api/mcp/{sid}/oauth")
async def mcp_oauth(sid: str, request: Request):
    """The owner's Sign in instead: a connector that wanted a key moves to where its service signs in (mcphub.oauth_address) and signs in."""
    owner_only(request, "sign in to a connector")
    try:
        await core.mcp.use_oauth(sid)
    except Exception as e:
        raise _mcp_err(e)
    return core.mcp.view(sid)


@app.post("/api/mcp/{sid}/signout")
async def mcp_signout(sid: str, request: Request):
    owner_only(request, "sign out of a connector")
    try:
        await core.mcp.signout(sid)
    except Exception as e:
        raise _mcp_err(e)
    return core.mcp.view(sid)


@app.post("/api/mcp/{sid}/refresh")
async def mcp_refresh(sid: str, request: Request):
    owner_only(request, "refresh an MCP server")
    try:
        await core.mcp.refresh(sid)
    except Exception as e:
        raise _mcp_err(e)
    return {"ok": True}


@app.post("/api/mcp/{sid}/restart")
async def mcp_restart(sid: str, request: Request):
    owner_only(request, "restart an MCP server")
    try:
        await core.mcp.restart(sid)
    except Exception as e:
        raise _mcp_err(e)
    return {"ok": True}


@app.post("/api/mcp/{sid}/call")
async def mcp_call(sid: str, body: McpCallIn, request: Request):
    """The owner's own call of a tool from its details (their click is their yes): arguments still checked against its schema."""
    owner_only(request, "call an MCP tool")
    return await core.mcp.call(sid, body.tool, body.arguments, "owner")


@app.post("/api/mcp/{sid}/resource")
async def mcp_resource(sid: str, body: McpUriIn, request: Request):
    owner_only(request, "read an MCP resource")
    try:
        return {"contents": await core.mcp.read_resource(sid, body.uri, "owner")}
    except Exception as e:
        raise _mcp_err(e)


@app.post("/api/mcp/{sid}/prompt")
async def mcp_prompt(sid: str, body: McpPromptIn, request: Request):
    """A server's prompt with the owner's arguments; with send, its words go to Monday as the owner's request, marked as that prompt's
    (never as Monday's own instructions)."""
    owner_only(request, "use an MCP prompt")
    try:
        got = await core.mcp.get_prompt(sid, body.name, body.arguments, "owner")
    except Exception as e:
        raise _mcp_err(e)
    if body.send:
        text = "\n\n".join(m["text"] for m in got["messages"] if m.get("text"))
        name = core.mcp.servers_cfg[sid]["name"]
        msg = await core.command(f"[{name}'s prompt “{body.name}”]\n{text}", source="desktop")
        got["sent"] = (msg or {}).get("id") if isinstance(msg, dict) else True
    return got


class BotIn(BaseModel):
    name: str
    role: str = ""
    instructions: str = ""
    agent: str = "auto"
    project: str | None = None
    model: str | None = None      # None: keep what the bot has; "": Monday's own choice; else a registry id (GET /api/models)
    computer: bool | None = None  # None: keep; False: the bot never gets Hermes or Monday's own hands
    face: dict | None = None      # its face (bots.look): {"kind": a pet, "body": "#RRGGBB", "accent": "#RRGGBB"}; None: keep
    pinned: bool | None = None    # OpenMausBot's roster: at the top
    hidden: bool | None = None    # folded away at the bottom of the roster
    voice: str | None = Field(None, max_length=220)  # its own voice, "<provider>:<voice id>"; "": Monday's; None: keep (2026-12-19)
    speak: Literal["", "always", "never"] | None = None  # its replies read aloud: as Monday does, always, never (bots.SPEAKS)
    notify: bool | None = None    # a notification for its replies (bots.worth_notifying)
    auto: bool | None = None      # what a standing yes may cover goes ahead without asking; high risk still asks (Monday.request_permission)
    welcome: bool = False         # a new bot made in the editor: it says hello in the chat, with OpenMausBot's first card


@app.get("/api/bots/{name}/messages")
async def bot_messages(name: str, limit: int = 60):
    """The bot's conversation that is open (2026-12-18, Phase 7; one of several since 2026-12-20): what was said to it and what it answered,
    oldest first, rooms aside; and the list of its conversations."""
    b = bots.find(core.db, name)
    if not b:
        raise HTTPException(404, f"No bot called {name}.")
    rows = core.db.all(f"SELECT * FROM messages WHERE {bots.CONV_SQL} = ? AND source IS NOT ? ORDER BY id DESC LIMIT ?",
                       bots.conv(b["name"], b.get("thread")), TEST, max(1, min(limit, 200)))
    return {"bot": b["name"], "messages": [core.enrich(m) for m in rows[::-1]], "thread": b.get("thread") or "", "threads": bots.threads(core.db, b)}


class ThreadIn(BaseModel):
    id: str | None = None     # None: a new conversation; "" is the bot's first
    title: str | None = None  # a name for it; with an id and no title: opened


def _thread_call(request, what, name):
    """One change to a bot's conversations, its refusals as answers, the window told."""
    owner_only(request, "change a bot's conversations")
    try:
        what()
    except KeyError as e:
        raise HTTPException(404, e.args[0])
    except ValueError as e:
        raise HTTPException(409, str(e))
    core.emit("BOTS_CHANGED", {"bots": bots.all_(core.db)}, persist=False)
    b = bots.find(core.db, name)
    return {"thread": b.get("thread") or "", "threads": bots.threads(core.db, b)}


@app.post("/api/bots/{name}/threads")
async def bot_thread(name: str, body: ThreadIn, request: Request):
    """A bot's conversations: a new one (opened), another opened, or one renamed."""
    return _thread_call(request, lambda: bots.thread_new(core.db, name, body.title or "") if body.id is None else
                        bots.thread_rename(core.db, name, body.id, body.title) if body.title is not None else bots.thread_open(core.db, name, body.id), name)


@app.delete("/api/bots/{name}/threads")
async def bot_thread_remove(name: str, request: Request, id: str = ""):
    """One of its conversations taken from the bot (what was said stays in the chat history); not while work it asked for still runs."""
    def gone():
        c = bots.conv((bots.find(core.db, name) or {}).get("name") or name, id)
        if any(((core.db.task(tid) or {}).get("route") or {}).get("conv") == c for tid in core.runs):
            raise ValueError("Work from this conversation is still running. Stop it first.")
        bots.thread_remove(core.db, name, id)
    return _thread_call(request, gone, name)


@app.post("/api/bots/{name}/stop")
async def bot_stop(name: str, request: Request):
    """Stop what this bot is doing: its tasks stopped, what it waits for denied."""
    owner_only(request, "stop a bot")
    b = bots.find(core.db, name)
    if not b:
        raise HTTPException(404, f"No bot called {name}.")
    stopped, denied = await core.bot_stop_all(b, by="you")
    return {"stopped": stopped, "denied": denied}


@app.get("/api/bots")
async def bot_list():
    """The owner's bots (core/bots.py) in the roster's order (pinned first, hidden last), each with what it is doing now (`status`, from
    its own tasks) and its unread replies, the templates (Scout, Pixel, Forge) and the agents a bot may use."""
    def now(b):
        st = bots.status(core.db, b)
        return {**st, "state": "working"} if st["state"] == "idle" and core.bot_replying(b["name"]) else st  # (answering in words is work too)
    helping = reviews.by_bot(core.db)  # a GitHub helper's drafts ready, and one being written (its face)
    return {"bots": [{**b, "status": now(b), "unread": bots.unread(core.db, b), **helping.get(b["name"].lower(), {})} for b in bots.roster(bots.all_(core.db))],
            "templates": bots.TEMPLATES, "kinds": list(bots.PET_KINDS), "suggested": bots.pick_name([b["name"] for b in bots.all_(core.db)]),
            "agents": {"auto": f"{core.name} decides", **{k: v for k, v in router.AGENT_NAMES.items() if k != "chat"}}}


@app.post("/api/bots")
async def bot_save(body: BotIn, request: Request):
    owner_only(request, "change a bot")  # a bot's computer access and model are the owner's to set, never an agent's
    if body.model and body.model not in {m["id"] for m in (await core.models(wait=False))["models"]}:  # never a made-up model
        raise HTTPException(400, f"{body.model} isn't a model Monday has. Pick one from the models list.")
    new = bots.find(core.db, body.name) is None
    try:
        b = bots.save(core.db, body.name, body.role, body.instructions, body.agent, body.project, core.name, body.model, body.computer,
                      body.face, body.pinned, body.hidden, body.voice, body.speak, body.notify, body.auto)
    except ValueError as e:
        raise HTTPException(400, str(e))
    core.receipt(None, "bots.save", "success", {k: b[k] for k in ("name", "role", "agent", "auto")})
    core.emit("BOTS_CHANGED", {"bots": bots.all_(core.db)}, persist=False)
    core.emit("SIDE_CHANGED", side.state(core.db), persist=False)
    if new and body.welcome:  # OpenMausBot's hello: the bot's first words and its card, in the chat (a click on a choice answers it)
        core.message("monday", "text", f"Hey, I'm {b['name']}. Nice to meet you.", meta={"bot": b["name"]})
        core.message("monday", "options", bots.WELCOME_CARD["title"], meta={"bot": b["name"], "note": bots.WELCOME_CARD["note"],
                                                                           "options": bots.WELCOME_CARD["options"]})
    return {"bot": b, "bots": bots.all_(core.db)}


@app.post("/api/bots/{name}/duplicate")
async def bot_duplicate(name: str, request: Request):
    """OpenMausBot's Duplicate: the same bot under the next free name, with a sidebar group of its own."""
    owner_only(request, "change a bot")
    try:
        b = bots.duplicate(core.db, name, core.name)
    except KeyError as e:
        raise HTTPException(404, e.args[0])
    except ValueError as e:
        raise HTTPException(400, str(e))
    core.receipt(None, "bots.duplicate", "success", {"from": name, "name": b["name"]})
    core.emit("BOTS_CHANGED", {"bots": bots.all_(core.db)}, persist=False)
    core.emit("SIDE_CHANGED", side.state(core.db), persist=False)
    return {"bot": b, "bots": bots.all_(core.db)}


@app.post("/api/bots/{name}/seen")
async def bot_seen(name: str):
    """The owner opened this bot's conversation: its unread count starts again from now."""
    if not bots.find(core.db, name):
        raise HTTPException(404, f"No bot called {name}.")
    bots.seen(core.db, name, time.time())
    core.emit("BOTS_CHANGED", {"bots": bots.all_(core.db)}, persist=False)
    return {"ok": True}


@app.post("/api/bots/{name}/unread")
async def bot_unread(name: str):
    """OpenMausBot's Mark as unread: the bot's newest reply counts as unread again."""
    if not bots.find(core.db, name):
        raise HTTPException(404, f"No bot called {name}.")
    if not bots.unseen(core.db, name):
        raise HTTPException(409, f"{name} hasn't replied yet.")
    core.emit("BOTS_CHANGED", {"bots": bots.all_(core.db)}, persist=False)
    return {"ok": True}


# -- rooms: several bots in one conversation (core/bots.py rooms, after OpenMausBot's; every member's turn routed by Jev) ----------------
class RoomIn(BaseModel):
    id: str | None = None     # None: a new room
    name: str = ""
    members: list[str] = []
    responder: Literal["lead", "everyone", "mentions"] = "lead"
    lead: str | None = None
    bulletin: str = ""
    coordinator: bool | None = None  # its lead is the team's Chief of Staff (D5, 2026-12-18): told the whole team each turn


class RoomSayIn(BaseModel):
    text: str = ""


def _room_view(r):
    last = core.db.one("SELECT role, text, meta FROM messages WHERE json_extract(meta, '$.chatroom')=? AND kind IN ('text', 'error') "
                       "ORDER BY id DESC LIMIT 1", r["id"])
    return {**r, "line": bots.room_line(r, last), "unread": bots.room_unread(core.db, r), "busy": core.room_busy(r["id"])}


@app.post("/api/rooms/{rid}/seen")
async def room_seen(rid: str):
    """The owner has this room open: what was said in it is read."""
    if not bots.room_find(core.db, rid):
        raise HTTPException(404, "No such room.")
    bots.room_seen(core.db, rid, time.time())
    return {"ok": True}


@app.post("/api/rooms/{rid}/stop")
async def room_stop(rid: str, request: Request):
    """Stop the room: nobody else answers, and the work its members started stops."""
    owner_only(request, "stop a room")
    if not bots.room_find(core.db, rid):
        raise HTTPException(404, "No such room.")
    rounds, tasks = await core.room_stop(rid)
    return {"rounds": rounds, "stopped": tasks}


@app.get("/api/rooms")
async def rooms_list():
    """The owner's rooms, each with its newest line ("Scout: …"), and the ways a room's members can answer."""
    return {"rooms": [_room_view(r) for r in bots.rooms(core.db)], "responders": bots.RESPONDERS}


@app.post("/api/rooms")
async def room_save(body: RoomIn, request: Request):
    owner_only(request, "change a room")
    try:
        r = bots.room_save(core.db, body.name, body.members, body.responder, body.lead, body.bulletin, body.id, body.coordinator)
    except KeyError as e:
        raise HTTPException(404, e.args[0])
    except ValueError as e:
        raise HTTPException(400, str(e))
    core.receipt(None, "rooms.save", "success", {k: r[k] for k in ("id", "name", "members", "responder", "lead")})
    core.emit("ROOMS_CHANGED", {"rooms": bots.rooms(core.db)}, persist=False)
    return _room_view(r)


@app.delete("/api/rooms/{rid}")
async def room_remove(rid: str, request: Request):
    owner_only(request, "change a room")
    await core.room_stop(rid)  # (nobody goes on answering in a room that is gone)
    if not bots.room_remove(core.db, rid):
        raise HTTPException(404, "No such room.")
    core.receipt(None, "rooms.remove", "success", {"id": rid})
    core.emit("ROOMS_CHANGED", {"rooms": bots.rooms(core.db)}, persist=False)
    return {"ok": True}


@app.post("/api/rooms/{rid}/say")
async def room_say(rid: str, body: RoomSayIn, request: Request):
    """The owner's words in a room: the members it names (@Name, @everyone), else as the room says, answer one at a time."""
    if len(body.text) > 20000:
        raise HTTPException(413, "Message too long.")
    try:
        return await core.room_say(rid, body.text, source_of(request))
    except KeyError as e:
        raise HTTPException(404, e.args[0])
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/rooms/{rid}/messages")
async def room_messages(rid: str, after: int = 0, limit: int = 200):
    """A room's conversation, oldest first: who said what (`meta.bot` on a member's reply)."""
    if not bots.room_find(core.db, rid):
        raise HTTPException(404, "No such room.")
    return {"messages": [core.enrich(m) for m in core.db.all(
        "SELECT * FROM messages WHERE json_extract(meta, '$.chatroom')=? AND id > ? AND kind IN ('text', 'error', 'system', 'task', 'completion', "
        "'permission') ORDER BY id LIMIT ?", rid, after, min(max(limit, 1), 500))]}


@app.get("/api/teams/export")
async def team_export(name: str = "", names: str = ""):
    """OpenMausBot's team file (`openmaus.team` v1) for these bots (comma-separated names; none: every bot not hidden): name, role,
    instructions and colour only."""
    want = [n.strip().lower() for n in names.split(",") if n.strip()]
    chosen = [b for b in bots.roster(bots.all_(core.db)) if (b["name"].lower() in want if want else not b.get("hidden"))]
    if not chosen:
        raise HTTPException(404, "No bots to put in a team file.")
    return bots.team_file(chosen, name)


def _my_connectors():
    from .mcphub import BUILTIN
    return [c.get("name") or sid for sid, c in core.mcp.servers_cfg.items() if sid != BUILTIN]


class RecallIn(BaseModel):
    on: bool | None = None
    off: list[str] | None = Field(None, max_length=20)
    agents: bool | None = None


# -- the owner's mail (core/mail.py, docs/adr/0065): the window's alone, reading too; no mail and no password goes into an event, the database or a log
class MailAccount(BaseModel):
    address: str = Field(max_length=254)
    password: str = Field(max_length=200)
    server: str | None = Field(None, max_length=253)


class MailAsk(BaseModel):
    view: str = Field("inbox", max_length=20)
    account: str | None = Field(None, max_length=20)
    q: str | None = Field(None, max_length=200)
    page: int = Field(0, ge=0, le=10_000)
    go: bool = False  # the mail in the owner's browser comes on the screen only when they ask for it


class MailId(BaseModel):
    id: str = Field(max_length=1000)
    pictures: bool = False
    i: int = Field(0, ge=0, le=500)


async def _mail(request, job):
    owner_only(request, "read your mail")
    try:
        return await job
    except mail.MailError as e:
        raise HTTPException(400, str(e))


@app.get("/api/mail/accounts")
async def mail_accounts(request: Request):
    return {"accounts": await _mail(request, asyncio.to_thread(core.mail.accounts))}


@app.put("/api/mail/accounts")
async def mail_add(body: MailAccount, request: Request):
    got = await _mail(request, asyncio.to_thread(core.mail.add, body.address, body.password, body.server))
    core.receipt(None, "mail.account_added", "success", {"service": got["service"]})
    return got


@app.delete("/api/mail/accounts/{aid}")
async def mail_remove(aid: str, request: Request):
    if aid == "web":
        await _mail(request, asyncio.to_thread(core.mail.accounts))  # (the owner's own window only)
        core.db.set_setting("mail_web", False)
        return {"removed": True}
    return {"removed": await _mail(request, asyncio.to_thread(core.mail.remove, aid))}


@app.put("/api/mail/web")
async def mail_web(request: Request):
    """"I'm signed in in my browser": the mail there is read on the screen, no password (core/mail.py Web)."""
    await _mail(request, asyncio.to_thread(core.mail.accounts))
    core.db.set_setting("mail_web", True)
    return {"on": True}


@app.post("/api/mail/list")
async def mail_list(body: MailAsk, request: Request):
    return await _mail(request, core.mail.list(body.view, body.account, body.q, body.page, body.go))


@app.post("/api/mail/read")
async def mail_read(body: MailId, request: Request):
    return {"mail": await _mail(request, core.mail.read(body.id, body.pictures))}


@app.post("/api/mail/save")
async def mail_save(body: MailId, request: Request):
    return {"path": str(await _mail(request, core.mail.save(body.id, body.i)))}


class RecallUpdate(BaseModel):
    again: bool = False
    path: str | None = Field(None, max_length=1000)


def _recall(request, need=True):
    """The AI chats (core/chats.py) are the owner's window's alone, reading too: an agent's own curl must not get round “Let my coding agents search them”."""
    owner_only(request, "read or change your AI chats")
    if need and not core.aichats.on:
        raise HTTPException(409, "Turn on search on the AI chats page first.")


@app.get("/api/recall")
async def recall_state(request: Request):
    _recall(request, False)
    return await asyncio.to_thread(core.aichats.status)


@app.post("/api/recall")
async def recall_set(body: RecallIn, request: Request):
    """On or off, the AIs left out, and whether the owner's coding agents may search it."""
    _recall(request, False)
    if body.off and not set(body.off) <= set(chats.SOURCES):
        raise HTTPException(400, "That isn't one of the AIs.")
    core.receipt(None, "chats.set", "success", body.model_dump(exclude_none=True))
    return await core.aichats.set(body.on, body.off, body.agents)


@app.delete("/api/recall")
async def recall_wipe(request: Request):
    """The whole copy deleted and the switch off. The AIs' own logs stay."""
    _recall(request, False)
    await core.aichats.set(on=False)
    await asyncio.to_thread(chats.wipe, core.aichats.path)
    core.receipt(None, "chats.wipe", "success", {})
    return await asyncio.to_thread(core.aichats.status)


@app.post("/api/recall/update")
async def recall_update(body: RecallUpdate, request: Request):
    """Read what is new now; again: everything anew; path: a ChatGPT or Claude export."""
    _recall(request)
    if body.path and (Path(body.path).suffix.lower() not in (".zip", ".json") or not Path(body.path).is_file()):
        raise HTTPException(400, "Pick the .zip or .json that ChatGPT or Claude sent you.")
    if body.path and core.aichats.proc:
        raise HTTPException(409, "It is still reading. Add the export when it is done.")
    why = await core.aichats.update(body.again, body.path)
    if why:
        raise HTTPException(409, why)
    return core.aichats.status(full=False)


@app.post("/api/recall/stop")
async def recall_stop(request: Request):
    _recall(request)
    await core.aichats.stop()
    return await asyncio.to_thread(core.aichats.status)


@app.get("/api/recall/search")
async def recall_search(request: Request, q: str = "", source: str = "", project: str = "", days: int = 0, sort: str = "best", limit: int = 30, offset: int = 0):
    _recall(request)
    return await asyncio.to_thread(core.aichats.search, q[:300], source=source or None, project=project or None, after=time.time() - days * 86400 if 0 < days <= 3650 else None,
                                   sort=sort, limit=min(50, max(1, limit)), offset=min(1000, max(0, offset)))


@app.get("/api/recall/galaxy")
async def recall_galaxy(request: Request):
    _recall(request)
    got = await asyncio.to_thread(core.aichats._read, lambda c: c.execute("SELECT v FROM meta WHERE k='galaxy'").fetchone())
    return Response(got[0] if got else '{"stars": [], "clusters": [], "links": [], "sources": []}', media_type="application/json")


@app.get("/api/recall/chats/{cid}")
async def recall_chat(cid: int, request: Request, around: int = 0, before: int = 0, after: int = 0):
    _recall(request)
    got = await asyncio.to_thread(core.aichats._read, chats.chat, cid, around or None, before or None, after or None)
    if not got:
        raise HTTPException(404, "That chat isn't here any more.")
    return got


@app.delete("/api/recall/chats/{cid}")
async def recall_forget(cid: int, request: Request):
    """Out of Monday's copy, never read in again. The AI's own log stays where it is."""
    _recall(request)
    if core.aichats.proc:
        raise HTTPException(409, "It is still reading. Forget it when that is done.")
    if not await asyncio.to_thread(chats.forget, core.aichats.path, cid):
        raise HTTPException(404, "That chat isn't here any more.")
    core.receipt(None, "chats.forget", "success", {})
    return {"forgotten": True}


class ReviewsIn(BaseModel):
    on: bool | None = None
    add: str | None = Field(None, max_length=250)
    kinds: list[str] = Field(default_factory=list, max_length=4)
    consent: bool = False
    drop: str | None = Field(None, max_length=250)


class ReviewWant(BaseModel):
    kind: str = Field(max_length=10)
    repo: str = Field(max_length=250)
    number: int = Field(0, ge=0, lt=2 ** 53)


class ReviewDraft(BaseModel):
    draft: str | None = Field(None, max_length=reviews.DRAFT_MAX)
    sha: str = Field("", max_length=64)


@app.get("/api/reviews")
async def reviews_get(check: bool = False):
    """The GitHub helpers (core/reviews.py): on or off, the repositories watched, the newest drafts. check: ask the GitHub CLI if it is signed in."""
    exe, run = core.gh()
    s = reviews.settings(core.db)
    ready = await asyncio.to_thread(reviews.ready, exe, run) if check else None
    return {**s, "ready": ready, "looked_at": core.reviews_seen["at"], "why": core.reviews_seen["why"], "rows": reviews.rows(core.db),
            "helpers": [{"kind": k, "name": h["name"], "about": h["about"]} for k, h in reviews.HELPERS.items()]}


async def _reviews_do(f, *a, **k):
    try:
        return await asyncio.to_thread(f, core.db, *a, **k)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/reviews/settings")
async def reviews_set(body: ReviewsIn, request: Request):
    """On or off, a repository added (a private one: only with the owner's yes to sending its changes to the AI) or no longer watched."""
    owner_only(request, "change the GitHub helpers")
    _, run = core.gh()
    if body.drop:
        await _reviews_do(reviews.drop_repo, body.drop)
    if body.add:
        r = await _reviews_do(reviews.add_repo, run, body.add, body.kinds, body.consent)
        if r.get("ask"):
            return r
        for k in body.kinds:
            if k in reviews.HELPERS:
                core.review_bot(k)
    if body.on is not None:
        await _reviews_do(reviews.turn, run, body.on)
    core.reviews_new.set()
    return await reviews_get()


@app.post("/api/reviews/run")
async def reviews_run(body: ReviewWant, request: Request):
    owner_only(request, "ask for a draft")
    try:
        return {"id": await core.review_want(body.kind, body.repo.strip().removeprefix("https://github.com/").strip("/"), body.number)}
    except (ValueError, RuntimeError, KeyError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/reviews/{rid}/{act}")
async def reviews_act(rid: int, act: str, body: ReviewDraft, request: Request):
    """A draft edited (draft), posted as a comment under the owner's GitHub name (post), written again (again) or put away (dismiss)."""
    owner_only(request, "change or post a draft")
    row = core.db.one("SELECT * FROM pr_reviews WHERE id=?", rid)
    if not row or act not in ("draft", "post", "again", "dismiss"):
        raise HTTPException(404, "There is no such draft.")
    if act == "post":
        try:
            row = await asyncio.to_thread(reviews.post, core.gh()[1], core.db, rid, body.sha)
        except ValueError as e:
            core._review_changed(rid)
            raise HTTPException(409, str(e))
        core.receipt(None, "reviews.post", "success", {"repo": row["repo"], "number": row["number"], "url": row["posted_url"]})
        core.reply(f"Posted on {row['repo']}#{row['number']}: {row['posted_url']}")
    elif row["status"] not in ("ready", "failed", "queued"):
        raise HTTPException(409, "It is posted already." if row["status"] == "posted" else "Wait until it is written.")
    elif act == "draft":
        core.db.update("pr_reviews", "id", rid, draft=body.draft or "", **({"status": "ready"} if body.draft and row["status"] == "failed" and row["draft"] else {}))
    elif act == "dismiss":
        core.db.update("pr_reviews", "id", rid, status="dismissed")
    else:
        core.db.update("pr_reviews", "id", rid, status="queued", tries=0, error=None)
        core.reviews_new.set()
    core._review_changed(rid)
    return core.db.one("SELECT * FROM pr_reviews WHERE id=?", rid)


@app.get("/api/teams/file")
async def team_out(name: str = "", bots_: str = Query("", alias="bots"), rooms: str = "", routines: str = "", connectors: bool = False):
    """The team file (core/teamfile.py): these bots (names), rooms and routines (ids), and the names of the owner's connectors if asked."""
    want = lambda s: {x.strip().lower() for x in s.split(",") if x.strip()}  # noqa: E731
    chosen = [b for b in bots.roster(bots.all_(core.db)) if b["name"].lower() in want(bots_)]
    if not chosen:
        raise HTTPException(404, "No bots to put in a team file.")
    try:
        text = teamfile.write(name, chosen, [r for r in bots.rooms(core.db) if r["id"].lower() in want(rooms)],
                              [r for r in core.routines.routines if r["id"].lower() in want(routines)], _my_connectors() if connectors else ())
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"text": text}


class TeamIn(BaseModel):
    text: str = Field(max_length=teamfile.BYTES)
    bots: list[str] | None = None  # the parts the owner ticked, by the file's keys (none given: all of them)
    rooms: list[str] = []
    routines: list[str] = []


@app.post("/api/teams/review")
async def team_review(body: TeamIn, request: Request):
    """What a team file would make here, each instruction in full and what looks wrong with it. Makes nothing."""
    owner_only(request, "open a team file")
    try:
        return teamfile.review(core.db, teamfile.read(body.text), _my_connectors(), core.name)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/teams/import")
async def team_import(body: TeamIn, request: Request):
    """The ticked parts of a team file made, all or none: bots without computer access, routines switched off; the window's token."""
    owner_only(request, "import a team")
    try:
        made = teamfile.make(core.db, core.routines, teamfile.read(body.text), None if body.bots is None else body.model_dump(include={"bots", "rooms", "routines"}), core.name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    core.receipt(None, "bots.team_import", "success", {"team": made["team"], "bots": [b["name"] for b in made["bots"]], "rooms": [r["name"] for r in made["rooms"]],
                                                       "routines": [r["name"] for r in made["routines"]]})
    core.emit("BOTS_CHANGED", {"bots": bots.all_(core.db)}, persist=False)
    core.emit("ROOMS_CHANGED", {"rooms": bots.rooms(core.db)}, persist=False)
    core.emit("ROUTINES_CHANGED", {}, persist=False)
    core.emit("SIDE_CHANGED", side.state(core.db), persist=False)
    return made


@app.delete("/api/bots/{name}")
async def bot_remove(name: str, request: Request):
    owner_only(request, "change a bot")
    b = bots.find(core.db, name)
    stopped, denied = await core.bot_stop_all(b) if b else ([], [])  # its turn stopped, its waiting approvals denied (2026-12-18, §2.3 #3)
    try:
        bots.remove(core.db, name)
    except KeyError as e:
        raise HTTPException(404, e.args[0])
    # (2026-12-05) its routines and webhooks go off with it: left on, each fired at no one and failed at every time
    paused = [r["name"] for r in core.routines.pause_bot(b["name"])]
    hooks_off = [h["name"] for h in webhooks.for_bot(core.db, b) if h.get("enabled") and webhooks.change(core.db, h["id"], enabled=False)]
    for h in webhooks.for_bot(core.db, b):
        core.routines.cancel_queued(f"hook:{h['id']}", f"{b['name']} was deleted before this run started")
    core.receipt(None, "bots.remove", "success", {"name": name, "routines_paused": paused, "webhooks_off": hooks_off, "tasks_stopped": stopped,
                                                  "approvals_denied": denied})
    core.emit("BOTS_CHANGED", {"bots": bots.all_(core.db)}, persist=False)
    if paused:
        core.emit("ROUTINES_CHANGED", {}, persist=False)
    if hooks_off:
        core.emit("WEBHOOKS_CHANGED", {}, persist=False)
    return {"bots": bots.all_(core.db), "routines_paused": paused, "webhooks_off": hooks_off}


@app.delete("/api/engines/{key}")
async def engine_remove(key: str, request: Request):
    if not is_local(request):
        raise HTTPException(403, "Engines are changed on this computer only.")
    owner_only(request, "remove an engine")
    try:
        await core.remove_engine(key)
    except KeyError as e:
        raise HTTPException(404, e.args[0])
    return {"removed": key}


# -- voice ---------------------------------------------------------------------------------------------------------
class VoicesIn(BaseModel):
    voices: list[dict] = []
    lang: str | None = None


class VoiceSettingsIn(BaseModel):
    tts_provider: str | None = None
    voice_id: str | None = None
    speed: float | None = None
    pitch: float | None = None
    enabled: bool | None = None
    patience: str | None = None
    after_answer: bool | None = None  # it keeps listening after an answer, without its name (Monday.answer_said; off until the owner turns it on)
    polish: bool | None = None  # dictated words written with capitals, commas and stops, no word changed (Monday.punctuate, 2026-12-20)
    filming: bool | None = None
    interaction_mode: str | None = None  # pure_agent (silent, one strip) / debug (the whole HUD, silent) / assistant (spoken replies)
    wake: bool | None = None  # the open microphone acts only on what starts with Monday's name ("Monday, …", "okay Monday"; on by default)
    wake_sure: float | None = None  # 0-1: how sure Jev must be that a sentence after the bare name was said to Monday (core/voice.py DEFAULT)
    only_me: bool | None = None  # the wake phrase only in the owner's voice, once Monday has it (core/hear.py same_voice)
    names: list[str] | str | None = None  # what else Monday answers to, typed ("Buddy, Jarvis") or listed (core/voice.py clean_names; 2026-11-20)
    fixes: list[list[str]] | str | None = None  # the owner's word list: "dot pals → dotpals; mondai = Monday" (voice.clean_fixes; 2026-12-12)
    words: list[str] | str | None = None  # names the ear should spell right (Settings → Words Monday should know; Monday.ear_vocab; 2026-12-03)


@app.get("/api/voice")
async def voice_state():
    """Settings, the browser's female voices (the HUD's list), and every speech provider with its real status."""
    heard, words = core.ear.summary()
    return {"settings": core.voice_settings(), "knows_my_voice": core.db.setting("my_voiceprint") is not None, "voices": core.voice_catalog(), "providers": await core.speech_status(),
            "stt": [{"id": core.ear.id, "label": core.ear.label, "status": heard, "detail": words}, *speech.STT],
            "prices_checked": speech.PRICES_CHECKED}


@app.get("/api/voices")
async def voice_list(provider: str | None = None):
    """One provider's voices: female ones numbered ("use voice 2"), the rest with the gender the provider states."""
    if provider and provider not in speech.TTS:
        raise HTTPException(404, f"No speech provider called {provider}.")
    female, others, err = await core.voice_list(provider)
    return {"provider": provider or core.voice_settings()["tts_provider"], "voices": female, "others": others, "error": err}


@app.post("/api/voice/answered")
async def voice_answered(request: Request):
    """Monday's window finished saying the answer to something the owner said: the ear may open for one more sentence (Monday.answer_said)."""
    owner_only(request, "open the ear")
    return {"seconds": await core.answer_said()}


class SpeakIn(BaseModel):
    text: str
    provider: str | None = None   # a preview in another provider's voice; default: the one speaking now
    voice_id: str | None = None


@app.post("/api/tts")
async def tts(body: SpeakIn, request: Request):
    """Audio of `text` in a server-side voice (Gemini, Google Cloud). The browser's own voices never come here.
    Monday's window only, at most TTS_MAX characters a call (2026-12-05, after OpenMausBot's 500 cap): these voices are paid, and any
    process on this PC could otherwise make them read without end. The window's Speaker sends pieces of at most native.PIECE_MAX."""
    owner_only(request, "speak in a paid voice")
    if len(body.text) > TTS_MAX:
        raise HTTPException(413, f"At most {TTS_MAX} characters at a time.")
    s = core.voice_settings()
    pid = body.provider or s["tts_provider"]
    pick = (s.get("choices") or {}).get(pid) or {}
    voice_id = body.voice_id or pick.get("voice_id")
    if not voice_id:
        raise HTTPException(400, "No voice chosen for that provider yet.")
    t0 = time.perf_counter()
    try:
        audio, mime = await core.speech.synthesize(pid, voice_id, body.text, pick.get("language"), speed=s.get("speed"))
    except speech.SpeechError as e:
        raise HTTPException(502, str(e))
    return Response(audio, media_type=mime, headers={"Cache-Control": "no-store", "X-TTS-Ms": str(round((time.perf_counter() - t0) * 1000))})


@app.post("/api/voices")
async def voices_reported(body: VoicesIn):
    """Monday's window reports the voices installed in Windows (core/native.py Speaker): the "this computer" voices."""
    return {"settings": core.voice_settings(), "voices": core.report_voices(body.voices, body.lang), "stored": True}


# -- the owner's screen while they share it (2026-10-30, core/screenshare.py) ---------------------------------------------------------
class ShareIn(BaseModel):
    on: bool
    target: dict | None = None  # {"kind": "screen" | "window" | "display", "n"}; the window: the one in front


@app.get("/api/screen/share")
async def screen_share_state():
    return core.share.state()


@app.post("/api/screen/share")
async def screen_share(body: ShareIn, request: Request):
    """The notch's Stop (and a start from the window): Monday's own window only. Said: "I'm sharing my screen" / "stop sharing"."""
    owner_only(request, "start or stop watching your screen")
    await core.share_cmd({"op": "start" if body.on else "stop", "target": body.target})
    return core.share.state()


@app.post("/api/voice/settings")
async def voice_settings(body: VoiceSettingsIn):
    try:
        return {"settings": await core.set_voice(**body.model_dump())}
    except ValueError as e:
        raise HTTPException(400, str(e))


class SampleIn(BaseModel):
    file_id: str  # an upload (POST /api/upload): the owner's recording


@app.post("/api/voice/sample")
async def voice_sample(body: SampleIn, request: Request):
    """The owner's uploaded recording becomes Monday's voice (core/speech.py Custom; the voice panel's Replace sample). This computer only."""
    if not is_local(request):
        raise HTTPException(403, "Monday's voice is set from this computer only.")
    f = core.db.one("SELECT * FROM files WHERE id=?", body.file_id)
    if not f:
        raise HTTPException(404, "No upload with that id.")
    return {"message": await core.set_voice_sample(f["path"]), "settings": core.voice_settings()}


# -- latency -------------------------------------------------------------------------------------------------------
class LatencyIn(BaseModel):
    message_id: int
    marks: dict[str, float]


@app.post("/api/latency")
async def latency_marks(body: LatencyIn, request: Request):
    allowed = {"tts_start", "tts_first_audio", "tts_end", "stt_start", "stt_open", "stt_speech", "stt_first_partial", "stt_last_word", "stt_final",
               "sent", "prepass_fired", "rendered"}  # rendered: the page drew the first reply to a spoken command
    core.db.mark(body.message_id, source_of(request), **{k: round(v) for k, v in body.marks.items() if k in allowed})
    return {"ok": True}


@app.get("/api/latency")
async def latency():
    return core.latency_stats()


@app.get("/api/stats")
async def stats(span: Literal["day", "week", "month", "all"] = "week"):
    """The window's numbers (Home's cards, Statistics): counted from SQLite, nothing estimated (Monday.stats)."""
    return core.stats(span)


# -- brain -----------------------------------------------------------------------------------------------------------
@app.get("/api/brain")
async def brain(focus: str | None = None):
    return memory.graph(core.db, core.ai_tools or [], (focus or "").strip() or None, core.name)


# -- messages & commands ----------------------------------------------------------------------
class CommandIn(BaseModel):
    text: str = ""
    client_id: str | None = None
    attachments: list[str] = []
    timing: dict[str, float] | None = None  # the HUD's speech marks (epoch ms) for latency traces
    utterance: str | None = None            # the spoken sentence this is the end of: its first clause may have run early
    edit_of: int | None = None              # a new version of the owner's last message: an edit, or Regenerate (2026-12-18, Monday.supersede)
    answers: int | None = None              # the message whose button was pressed: two questions may have the same one ("Answer from it")


class ReactIn(BaseModel):
    emoji: str = Field(max_length=8)


@app.post("/api/messages/{mid}/react")
async def react(mid: int, body: ReactIn):
    """The owner's reaction on a message, on or off again (Monday.react, Monday.REACTIONS; MESSAGE_UPDATED tells every window)."""
    try:
        return {"message": core.react(mid, body.emoji)}
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/answers/stop")
async def stop_answers(request: Request):
    """The answer being worked out or written, stopped (Monday.stop_answers): the window's Stop and Esc, the notch's Stop. -> how many."""
    return {"stopped": await core.stop_answers(source_of(request))}


@app.post("/api/command")
async def command(body: CommandIn, request: Request):
    from .remote import TEXT_MAX  # (one limit for the window and the phone: 200,000 characters, said with what to do, 2026-11-12)
    if len(body.text) > TEXT_MAX:
        raise HTTPException(413, f"This message is {len(body.text):,} characters; Monday takes up to {TEXT_MAX:,} at once. Nothing was "
                                 "sent: split it into parts, or put the long part in a file and attach it.")
    from .monday import FROM_OWNER
    hidden_only_with_token(request)
    source = source_of(request)
    FROM_OWNER.set(from_window(request) and source != TEST)  # (Monday's own window and notch: what may start a recording)
    dry = source == TEST and request.headers.get("x-monday-dry") == "route"  # (the routing benchmark, tests/bench/route.py: Jev and every rule decide, nothing runs)
    try:
        return await core.command(body.text, source, body.client_id, body.attachments, body.timing, (body.utterance or "")[:64] or None, dry=dry,
                                  edit_of=body.edit_of, answers=body.answers)
    except ValueError as e:
        raise HTTPException(400, str(e))


class EarlyIn(BaseModel):
    text: str = ""       # the words so far, still being said
    utterance: str = ""  # one id per spoken sentence; its clauses start one after another as they become exact
    held: int = 0        # how long the words have held still (ms): an action starts early only after router.EARLY_HOLD_MS


@app.post("/api/early")
async def early(body: EarlyIn, request: Request):
    """Early execution: the first clause of a sentence still being said starts now when it is closed, exact, safe and
    what it opens exists (Monday.early). Everything else waits for the whole sentence."""
    if len(body.text) > 2000:
        raise HTTPException(413, "Sentence too long.")
    hidden_only_with_token(request)
    return await core.early(body.text, body.utterance[:64], source_of(request), max(0, min(int(body.held), 60000)))


class PrepassIn(BaseModel):
    text: str = ""
    final: bool = False            # the sentence as it was finished: kept in the log with every answer
    filming: bool | None = None    # default: the mode Monday holds; a drill can ask either way without changing it


@app.post("/api/prepass")
async def prepass(body: PrepassIn):
    """Jev's read of one sentence while it is being said (the HUD's strip): finished? aimed at Monday? high stakes?
    In filming mode also `verdict`: whether Monday answers. Outside it nothing here sends, holds or blocks a command."""
    if len(body.text) > 2000:
        raise HTTPException(413, "Sentence too long.")
    return await core.prepass(body.text, body.final, body.filming)


@app.get("/api/messages")
async def messages(request: Request, before: int | None = None, limit: int = 50, after: int | None = None, current: bool = False):
    """The thread, newest page first (`before`), or one chat's messages from its start (`after`, with `before` its end); `current`: only
    the current chat's (the notch: that day's chat, Monday.day_chat). The preflight's tests and Monday's replies to them aren't the
    owner's conversation: they're left out, except for the preflight reading its own."""
    limit = max(1, min(limit, 200))
    cut = "" if source_of(request) == TEST else f" AND source IS NOT '{TEST}'"  # TEST is a constant, never a request's words
    cut += " AND json_extract(meta, '$.chatroom') IS NULL"  # a room's conversation is its own (GET /api/rooms/{id}/messages)
    cut += f" AND NOT ({RESTART_LINE} AND id < (SELECT COALESCE(MAX(id), 0) FROM messages WHERE {RESTART_LINE}))"  # of Monday's own restarts the newest alone is shown
    if after is not None:
        rows = core.db.all(f"SELECT * FROM messages WHERE id > ? AND id < ?{cut} ORDER BY id LIMIT ?", after, before or 2**62, limit)
        return {"messages": [core.enrich(m) for m in rows], "has_more": len(rows) == limit}
    floor = core.today_since() if current else 0  # (the newest page as ever, never past the current chat's start or today's first)
    rows = core.db.all(f"SELECT * FROM messages WHERE id < ? AND id > ?{cut} ORDER BY id DESC LIMIT ?", before or 2**62, floor, limit)
    return {"messages": [core.enrich(m) for m in rows[::-1]], "has_more": len(rows) == limit}


@app.get("/api/chats")
async def chats():
    return {"chats": core.chats()}


@app.post("/api/chats/new")
async def new_chat():
    """Start a new chat: the chat model starts afresh after this line; the earlier chats stay in the thread and in /api/chats."""
    return {"message": core.new_chat(), "chats": core.chats()}


@app.get("/api/search")
async def search(q: str, limit: int = 30):
    q = q.strip()
    if not q:
        return {"messages": [], "tasks": [], "projects": []}
    like = f"%{q}%"
    return {
        "messages": core.db.all("SELECT * FROM messages WHERE text LIKE ? AND source IS NOT ? ORDER BY id DESC LIMIT ?", like, TEST, limit),
        "tasks": core.db.tasks(limit=limit, like=like),
        "projects": core.db.all("SELECT * FROM projects WHERE name LIKE ? OR path LIKE ? OR aliases LIKE ?", like, like, like),
    }


# -- tasks ------------------------------------------------------------------------------------
@app.get("/api/tasks")
async def tasks(status: str | None = None, limit: int = 100):
    statuses = [s.strip().upper() for s in status.split(",")] if status else None
    rows = core.db.tasks(statuses, max(1, min(limit, 500)))
    for t in rows:
        kept = bool((t.get("route") or {}).get("acp_session"))  # an engine's kept session (DeepSeek Harness): Pause while it runs, Resume after
        if t["status"] == "INTERRUPTED" or (kept and t["status"] in ("COMPLETED", "CANCELLED", "FAILED") and t["agent"] in core.engines):
            t["recovery"] = core.recovery_of(t)  # whether it can resume, and why (executor.recovery / Monday.recovery_of: code decides)
        t["pausable"] = kept and t["status"] in TASK_ACTIVE
    return {"tasks": rows}


def _task_or_404(tid):
    t = core.task_view(tid)
    if not t:
        raise HTTPException(404, "No such task.")
    return t


@app.get("/api/tasks/{tid}")
async def task(tid: str):
    t = _task_or_404(tid)
    t["receipts"] = core.db.all("SELECT * FROM receipts WHERE task_id=? ORDER BY id", tid)
    t["live"] = tid in core.runs
    return t


@app.get("/api/tasks/{tid}/pr")
async def task_pr_plan(tid: str):
    """What "Open a PR" will do for this task, or why it can't (core/pr.py; 2026-12-12, Phase 5). Reads only."""
    return (await core.pr_plan(tid))[1]


@app.post("/api/tasks/{tid}/pr")
async def task_pr_open(tid: str, request: Request):
    """The owner's click on "Open a PR": the branch, the task's files committed, pushed, `gh pr create`, each step said ✓ or ✗ in the chat.
    It publishes, so only Monday's own window may ask (never an agent, never the phone)."""
    from . import pr
    owner_only(request, "open a pull request")
    t, p = await core.pr_plan(tid)
    if not p["ok"]:
        raise HTTPException(409, p["why"])
    r = await asyncio.to_thread(lambda: pr.open_pr(t["project_path"], p, core.pr_body(t)))
    core.receipt(tid, "github.pr", "success" if r["ok"] else "failed", {"url": r["url"], "branch": p["branch"], "steps": r["steps"]})
    core.reply(("Opened the PR:\n" if r["ok"] else "The PR wasn't opened:\n") + pr.words(r), task_id=tid)
    return r


@app.get("/api/tasks/{tid}/trace")
async def task_trace(tid: str):
    """What happened to one request, in order, with where it failed (Monday.trace, docs/adr/0021): built from the rows Monday keeps."""
    t = core.trace(tid)
    if not t:
        raise HTTPException(404, "No such task.")
    return t


@app.post("/api/tasks/{tid}/stop")
async def stop(tid: str, request: Request):
    _task_or_404(tid)
    if not await core.stop_task(tid, source_of(request)):
        raise HTTPException(409, "That task is not running.")
    return {"ok": True}


@app.get("/api/minutes")
async def minutes_status(request: Request):
    """MOM's state (core/minutes.py): on or not, the clock, the last lines and notes. Monday's own window and notch only: a meeting's words aren't for an agent's call."""
    owner_only(request, "read a MOM")
    return core.minutes.status()


class MinutesStartIn(BaseModel):
    sources: Literal["mic", "system", "both"] | None = None  # None: the owner's setting minutes_sources
    title: str | None = None
    resume: str | None = None    # a meeting's id: record more of it


class MeetingEditIn(BaseModel):
    title: str | None = None
    mom: str | None = None       # the document as the owner rewrote it: theirs from then on (no later change to an item rewrites it)
    rewrite: bool | None = None  # ...until they ask for it to be written again from the record


class UploadIn(BaseModel):
    path: str                    # a file on this PC: read where it is, never copied or sent anywhere
    title: str | None = None


class RetryIn(BaseModel):
    mode: Literal["resume", "gaps", "again"] = "resume"


class MeetingSaveIn(BaseModel):
    path: str                    # where the owner's Save dialog said
    what: str = "mom"            # one of meeting.OUTPUTS
    detail: Literal["concise", "detailed"] = "detailed"
    format: Literal["md", "txt", "docx"] = "md"
    transcript: bool = False     # the transcript under the document (the MOM's own Save as…)


class MeetingFindIn(BaseModel):
    q: str


class SpeakerIn(BaseModel):
    name: str


class SegmentIn(BaseModel):
    speaker_id: int | None = None
    speaker_name: str | None = None
    text: str | None = None
    status: Literal["final", "removed"] | None = None


class ItemIn(BaseModel):
    kind: str | None = None
    text: str | None = None
    owner: str | None = None
    due: str | None = None
    done: bool | None = None


class ItemNoteIn(BaseModel):
    items: list[int] = []
    note: str | None = None      # a note's id; none: the meeting's own note


class MeetingAskIn(BaseModel):
    q: str
    meeting: str | None = None   # the MOM open on the page; none: the one the question means
    about: str | None = None     # the question asked before this one, for "show me where this was discussed"


def _mom_owner(request: Request):
    """A meeting's words are for Monday's own window and notch: an agent's curl doesn't read them, and doesn't start a recording."""
    owner_only(request, "read or change a MOM")


def _meeting_or_404(mid):
    from . import meeting
    m = meeting.get(core.db, mid)
    if not m:
        raise HTTPException(404, "No such MOM.")
    return m


def _meeting_changed(mid):
    """The owner changed something in a meeting: the document follows, every open page is told (never persisted: a live event)."""
    core.minutes.refresh_document(mid)
    core.emit("MEETING_CHANGED", {"id": mid}, persist=False)


@app.post("/api/minutes/start")
async def minutes_start(body: MinutesStartIn | None = None, request: Request = None):
    """Start MOM: only ever on the owner's press or words. This computer only, as every route here."""
    owner_only(request, "start recording a meeting")
    b = body or MinutesStartIn()
    r = await core.minutes.start(source_of(request), sources=b.sources, title=b.title, resume=b.resume)
    if not r.get("ok"):
        raise HTTPException(409, r.get("why") or "MOM can't start right now.")
    core.receipt(None, "minutes.start", "success", {"meeting": r.get("meeting"), "sources": r.get("sources")})
    return r


@app.post("/api/minutes/stop")
async def minutes_stop(request: Request):
    owner_only(request, "stop a MOM")
    r = await core.minutes.stop(source_of(request))
    if not r.get("ok"):
        raise HTTPException(409, r.get("why") or "MOM isn't recording.")
    core.receipt(None, "minutes.stop", "success", {"meeting": r.get("meeting"), "lines": r.get("lines")})
    return r


class MinutesFlowIn(BaseModel):
    text: str | None = None          # what Wispr Flow wrote for the stretch
    wall_from: float | None = None   # when Flow began listening, and when it was asked for its words (the window's wall clock)
    wall_to: float | None = None
    open: bool = False               # Flow listens again after these words (False: it stopped)


@app.post("/api/minutes/flow")
async def minutes_flow(body: MinutesFlowIn, request: Request):
    """Wispr Flow's words for a stretch of the MOM being recorded, in place of this PC's reading of the microphone there (core/flow.py MomReader collects
    them; core/minutes.py flow_words; docs/adr/0043). Monday's own window only: a meeting's words come from the owner's own app."""
    owner_only(request, "give MOM Wispr Flow's words")
    return core.minutes.flow_words(body.text, body.wall_from, body.wall_to, open_=body.open)


@app.post("/api/minutes/pause")
async def minutes_pause(request: Request):
    owner_only(request, "pause a MOM")
    r = await core.minutes.pause()
    if not r.get("ok"):
        raise HTTPException(409, r.get("why"))
    return core.minutes.status()


@app.post("/api/minutes/resume")
async def minutes_resume(request: Request):
    owner_only(request, "resume a MOM")
    r = await core.minutes.resume_()
    if not r.get("ok"):
        raise HTTPException(409, r.get("why"))
    return core.minutes.status()


@app.get("/api/minutes/devices")
async def minutes_devices(request: Request):
    owner_only(request, "read MOM's devices")
    """The microphones and speakers Windows has now (core/audio.py), what is chosen, and what Start MOM records."""
    from . import audio
    return {**(await asyncio.to_thread(audio.devices)), "chosen": core.db.setting("minutes_devices", {}) or {}, "sources": core.db.setting("minutes_sources") or "both",
            "model": core.db.setting("minutes_model") or "both", "language": core.db.setting("minutes_language") or "auto",
            "reader": core.db.setting("minutes_reader") or "flow"}


@app.post("/api/voice/forget")
async def voice_forget(request: Request):
    """The owner's voiceprint gone (setting my_voiceprint, kept when they named a voice "Me" in a MOM): the wake phrase is anyone's again."""
    owner_only(request, "forget your voice")
    had = core.db.setting("my_voiceprint") is not None
    core.db.c.execute("DELETE FROM settings WHERE key='my_voiceprint'")
    core.receipt(None, "voice.forget", "success", {"had": had})
    return {"ok": True, "had": had}


@app.get("/api/meetings", dependencies=[Depends(_mom_owner)])
async def meetings_list(limit: int = 50):
    from . import meeting
    from .minutes import MEDIA_KINDS
    rows = meeting.list_(core.db, min(max(limit, 1), 200))
    for r in rows:  # (a recording being read: where it is, as the progress events say it)
        if meeting.is_upload(r):
            r["upload"] = core.uploads.view(r)
    return {"meetings": rows, "kinds": list(MEDIA_KINDS)}


# -- recordings the owner gives Monday (core/uploads.py, docs/adr/0036): "Upload meeting". Monday's own window only, as every MOM route: a file is read because the owner
# chose it there. Read where it is: nothing is uploaded anywhere, nothing is recorded, no meeting is joined. (Before /api/meetings/{mid}: "upload" is not a meeting's id.)
@app.post("/api/meetings/upload")
async def meeting_upload(body: UploadIn, request: Request):
    owner_only(request, "give Monday a recording to read")
    r = await core.uploads.add(body.path, body.title)
    if not r.get("ok"):
        if r.get("again"):
            return JSONResponse({"detail": r["why"], "meeting": r["meeting"]}, status_code=409)
        raise HTTPException(400, r.get("why") or "That file can't be read as a recording.")
    core.receipt(None, "meeting.upload", "success", {"meeting": r["meeting"], "file": r["media"].get("name"), "bytes": r["media"].get("size"), "seconds": r["media"].get("duration")})
    return r


@app.post("/api/meetings/find", dependencies=[Depends(_mom_owner)])
async def meetings_find(body: MeetingFindIn):
    """ "Find the meeting where we discussed…": the meetings that speak of it, each with the moments that do. The record, looked up: no model."""
    from . import meeting
    hits = meeting.find(core.db, body.q)
    return {"answer": meeting.found_words(hits, body.q),
            "hits": [{"meeting": h["meeting"]["id"], "title": h["meeting"]["title"], "held_at": meeting.held(h["meeting"]), "started_at": h["meeting"]["started_at"],
                      "moments": h["moments"]} for h in hits]}


@app.get("/api/meetings/pending", dependencies=[Depends(_mom_owner)])
async def meetings_pending():
    """Every action item still open, across the meetings."""
    from . import meeting
    rows = core.db.all("SELECT i.*, m.title AS meeting FROM meeting_items i JOIN meetings m ON m.id=i.meeting_id WHERE i.kind='action' AND i.done_at IS NULL "
                       "ORDER BY m.started_at DESC, i.id LIMIT 200")
    return {"answer": meeting.pending_words(core.db), "items": rows}


@app.get("/api/meetings/{mid}", dependencies=[Depends(_mom_owner)])
async def meeting_get(mid: str):
    from . import meeting
    m = _meeting_or_404(mid)
    core.db.set_setting("meeting_last", mid)  # ("this meeting", in the owner's words afterwards, is the one they last opened)
    folder = core.uploads.folder(mid)
    shown = [{**v, "path": str(folder / v["image"]) if v.get("image") and (folder / v["image"]).exists() else None} for v in meeting.visuals(core.db, mid)]
    media = m.get("media") or {}
    return {**m, "speakers": meeting.public_speakers(core.db, mid), "items": meeting.items(core.db, mid), "visuals": shown, "gaps": meeting.gaps(core.db, mid),
            "upload": core.uploads.view(m) if meeting.is_upload(m) else None, "media_there": bool(media.get("path") and os.path.isfile(media["path"])),
            "when": meeting.when_words(m), "outputs": meeting.OUTPUTS,
            "spool": len(list(core.minutes._spool(mid).glob("*.pcm"))) if core.minutes._spool(mid).exists() else 0}


@app.get("/api/meetings/{mid}/segments", dependencies=[Depends(_mom_owner)])
async def meeting_segments(mid: str, after: int = 0, limit: int = 2000, gaps: int = 0):
    from . import meeting
    _meeting_or_404(mid)
    return {"segments": meeting.segments(core.db, mid, after, min(max(limit, 1), 20000), gaps=bool(gaps))}


@app.patch("/api/meetings/{mid}", dependencies=[Depends(_mom_owner)])
async def meeting_edit(mid: str, body: MeetingEditIn):
    from . import meeting
    _meeting_or_404(mid)
    if body.title is not None:
        t = " ".join(str(body.title or "").split())[:meeting.TITLE_MAX]
        if not t:
            raise HTTPException(400, "A MOM needs a title.")
        meeting.touch(core.db, mid, title=t)
    if body.mom is not None:  # the owner's own words for the document: kept as theirs
        if not body.mom.strip():
            raise HTTPException(400, "The document can't be empty; “Write it again” puts the record's own back.")
        meeting.touch(core.db, mid, mom=body.mom.replace("\r\n", "\n"), mom_edited=1)
    if body.rewrite:
        meeting.touch(core.db, mid, mom_edited=0)
    _meeting_changed(mid)
    return meeting.get(core.db, mid)


@app.delete("/api/meetings/{mid}", dependencies=[Depends(_mom_owner)])
async def meeting_delete(mid: str):
    """A meeting gone for good: its record, its note, and what Monday kept of a recording (the pictures it read). The recording itself is the owner's file: never touched."""
    from . import meeting
    m = _meeting_or_404(mid)
    if meeting.is_upload(m) and m["status"] in ("queued", "processing"):
        await core.uploads.cancel(mid)
    try:
        core.minutes.forget(mid)
    except ValueError as e:
        raise HTTPException(409, str(e))
    core.receipt(None, "minutes.delete", "success", {"meeting": mid})
    core.emit("MEETING_CHANGED", {"id": mid, "deleted": True}, persist=False)
    return {"ok": True}


@app.post("/api/meetings/{mid}/cancel", dependencies=[Depends(_mom_owner)])
async def meeting_cancel(mid: str):
    """Stop reading a recording. What was read stays, and its checkpoint."""
    _meeting_or_404(mid)
    r = await core.uploads.cancel(mid)
    if not r.get("ok"):
        raise HTTPException(409, r.get("why"))
    core.receipt(None, "meeting.cancel", "success", {"meeting": mid})
    return core.uploads.view(_meeting_or_404(mid))


@app.post("/api/meetings/{mid}/retry", dependencies=[Depends(_mom_owner)])
async def meeting_retry(mid: str, body: RetryIn | None = None):
    """A recording taken up again: from where it stopped, only the parts that couldn't be read, or from the start."""
    _meeting_or_404(mid)
    r = await core.uploads.retry(mid, (body or RetryIn()).mode)
    if not r.get("ok"):
        raise HTTPException(409, r.get("why"))
    return core.uploads.view(_meeting_or_404(mid))


@app.post("/api/meetings/{mid}/finish", dependencies=[Depends(_mom_owner)])
async def meeting_finish(mid: str):
    """An interrupted or incomplete MOM: what its spool holds read, its notes caught up, its document written. Records nothing."""
    from . import meeting
    if meeting.is_upload(_meeting_or_404(mid)):  # (a recording has no spool: Retry goes on from its checkpoint)
        r = await core.uploads.retry(mid)
        if not r.get("ok"):
            raise HTTPException(409, r.get("why"))
        return {"ok": True, "meeting": mid, "processing": True}
    r = await core.minutes.finish(mid)
    if not r.get("ok"):
        raise HTTPException(409, r.get("why"))
    return r


@app.patch("/api/meetings/{mid}/speakers/{sid}", dependencies=[Depends(_mom_owner)])
async def meeting_speaker(mid: str, sid: int, body: SpeakerIn):
    from . import meeting
    _meeting_or_404(mid)
    try:
        r = meeting.rename_speaker(core.db, mid, sid, body.name)
    except KeyError as e:
        raise HTTPException(404, str(e))
    _meeting_changed(mid)
    return {k: r[k] for k in ("id", "label", "name", "basis", "source", "turns")}


@app.patch("/api/meetings/{mid}/segments/{seg}", dependencies=[Depends(_mom_owner)])
async def meeting_segment(mid: str, seg: int, body: SegmentIn):
    from . import meeting
    _meeting_or_404(mid)
    try:
        r = meeting.set_segment(core.db, mid, seg, body.model_dump(exclude_none=True))
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    _meeting_changed(mid)
    return r


@app.post("/api/meetings/{mid}/items", dependencies=[Depends(_mom_owner)])
async def meeting_item_add(mid: str, body: ItemIn):
    from . import meeting
    _meeting_or_404(mid)
    try:
        r = meeting.add_item(core.db, mid, body.kind or "action", body.text, body.owner, body.due)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _meeting_changed(mid)
    return r


@app.patch("/api/meetings/{mid}/items/{iid}", dependencies=[Depends(_mom_owner)])
async def meeting_item_edit(mid: str, iid: int, body: ItemIn):
    from . import meeting
    _meeting_or_404(mid)
    try:
        r = meeting.set_item(core.db, mid, iid, body.model_dump(exclude_unset=True))
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    _meeting_changed(mid)
    return r


@app.delete("/api/meetings/{mid}/items/{iid}", dependencies=[Depends(_mom_owner)])
async def meeting_item_delete(mid: str, iid: int):
    from . import meeting
    _meeting_or_404(mid)
    try:
        meeting.del_item(core.db, mid, iid)
    except KeyError as e:
        raise HTTPException(404, str(e))
    _meeting_changed(mid)
    return {"ok": True}


@app.post("/api/meetings/{mid}/todos", dependencies=[Depends(_mom_owner)])
async def meeting_todos(mid: str):
    """Every pending action item of this meeting on the owner's Tasks page, once each."""
    from . import meeting
    _meeting_or_404(mid)
    made = meeting.to_todos(core.db, mid)
    core.receipt(None, "minutes.todos", "success", {"meeting": mid, "made": len(made)})
    core.emit("SIDE_CHANGED", side.state(core.db), persist=False)
    _meeting_changed(mid)
    return {"made": made}


@app.post("/api/meetings/{mid}/items/{iid}/todo", dependencies=[Depends(_mom_owner)])
async def meeting_item_todo(mid: str, iid: int):
    from . import meeting
    _meeting_or_404(mid)
    try:
        r = meeting.to_todo(core.db, mid, iid)
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    if r["new"]:
        core.receipt(None, "minutes.todo", "success", {"meeting": mid, "item": iid, "todo": r["todo"]["id"]})
        core.emit("SIDE_CHANGED", side.state(core.db), persist=False)
    _meeting_changed(mid)
    return r


@app.post("/api/meetings/{mid}/note", dependencies=[Depends(_mom_owner)])
async def meeting_items_to_note(mid: str, body: ItemNoteIn):
    """Chosen items added to a note: the one named, else the meeting's own."""
    from . import meeting
    m = _meeting_or_404(mid)
    nid = body.note or m.get("note_id")
    if not nid or not notes.get(core.db, nid):
        raise HTTPException(404, "That note isn't there any more.")
    rows = [i for i in meeting.items(core.db, mid) if i["id"] in set(body.items)]
    if not rows:
        raise HTTPException(400, "Choose at least one item.")
    n = None
    for i in rows:
        n = notes.append(core.db, nid, f"{i['text']}" + (f" ({i['owner']})" if i.get("owner") else "") + (f" (by {i['due']})" if i.get("due") else ""), source="monday")
    core.emit("NOTE_CHANGED", {"id": nid, "op": "update", "updated_at": n["updated_at"], "by": "monday"})
    return {"note": nid, "added": len(rows)}


def _meeting_text(m, what=None, detail="detailed", transcript=False):
    """One of a meeting's documents as Markdown (core/meeting.py output). The MOM itself is the stored one when the owner rewrote it, or when the whole one is asked for;
    transcript: the lines under it."""
    from . import meeting
    mid, what = m["id"], what or "mom"
    if what not in meeting.OUTPUTS:
        raise HTTPException(400, f"A document is one of: {', '.join(meeting.OUTPUTS)}.")
    if what == "mom" and detail != "concise" and m.get("mom"):
        doc = m["mom"]
    else:
        doc = meeting.output(core.db, mid, what, detail)
    if transcript and what != "transcript":
        doc = doc.rstrip("\n") + "\n\n## Transcript\n\n" + meeting.transcript_md(meeting.segments(core.db, mid, gaps=True)) + "\n"
    return doc


def _meeting_name(m, what="mom"):
    from . import meeting
    name = re.sub(r"[^\w\- ]+", "", str(m["title"]))[:80].strip() or m["id"]
    return name if what in (None, "mom") else f"{name} - {meeting.OUTPUTS[what].lower()}"


@app.get("/api/meetings/{mid}/export", dependencies=[Depends(_mom_owner)])
async def meeting_export(mid: str, what: str | None = None, detail: str = "detailed", transcript: int | None = None):
    """A meeting's document as Markdown, for Copy and for the window's own PDF: the MOM with its transcript under it when nothing else is asked for (as Save as… always
    gave), or any one of its documents (`what`: meeting.OUTPUTS), short or whole (`detail`)."""
    m = _meeting_or_404(mid)
    under = bool(transcript) if transcript is not None else what is None
    return {"name": _meeting_name(m, what), "text": _meeting_text(m, what, "concise" if detail == "concise" else "detailed", under)}


@app.post("/api/meetings/{mid}/save", dependencies=[Depends(_mom_owner)])
async def meeting_save(mid: str, body: MeetingSaveIn):
    """A meeting's document written where the owner's Save dialog said: Markdown, plain text, or a Word document (made here, without Word: core/office.py docx_bytes).
    A PDF is the window's own (Qt prints the same Markdown)."""
    from . import office
    m = _meeting_or_404(mid)
    text = _meeting_text(m, body.what, body.detail, body.transcript)
    path = Path(body.path).expanduser()
    if not path.is_absolute() or not path.parent.is_dir():
        raise HTTPException(400, "That folder isn't there.")
    blocks = office.outline(text)
    data = office.docx_bytes(blocks, title=str(m["title"])) if body.format == "docx" else (office.plain_text(blocks) if body.format == "txt" else text).encode("utf-8")
    try:
        await asyncio.to_thread(path.write_bytes, data)
    except OSError as e:
        raise HTTPException(400, f"Windows wouldn't write that file: {e.strerror or e}.")
    core.receipt(None, "minutes.export", "success", {"meeting": mid, "what": body.what, "format": body.format, "path": str(path), "bytes": len(data)})
    return {"path": str(path), "bytes": len(data)}


@app.post("/api/meetings/{mid}/keep", dependencies=[Depends(_mom_owner)])
async def meeting_keep_note(mid: str):
    """ "Save to Notes": the meeting's MOM (and its transcript) as a note of its own; the note it already has is written again, unless the owner changed it since."""
    import hashlib
    from . import meeting
    m = _meeting_or_404(mid)
    body = _meeting_text(m, "mom", "detailed", True)
    n = notes.get(core.db, m["note_id"]) if m.get("note_id") and core.db.one("SELECT id FROM notes WHERE id=? AND deleted_at IS NULL", m["note_id"]) else None
    if n and m.get("note_hash") and hashlib.sha1(str(n["body"]).encode("utf-8")).hexdigest() != m["note_hash"]:
        raise HTTPException(409, "You changed that note since Monday wrote it, so it is left as it is. Delete it, or copy the MOM into it yourself.")
    if n:
        n, op = notes.update(core.db, n["id"], {"body": body}), "update"
    else:
        n, op = notes.create(core.db, title=str(m["title"]), body=body, tags=("minutes",), source="monday"), "create"
    meeting.touch(core.db, mid, note_id=n["id"], note_hash=hashlib.sha1(body.encode("utf-8")).hexdigest())
    core.emit("NOTE_CHANGED", {"id": n["id"], "op": op, "updated_at": n["updated_at"], "by": "monday"})
    core.receipt(None, "minutes.note", "success", {"meeting": mid, "note": n["id"], "what": "mom"})
    return {"note": n["id"], "new": op == "create", "title": n["title"]}


@app.delete("/api/meetings/{mid}/visuals/{vid}", dependencies=[Depends(_mom_owner)])
async def meeting_visual_delete(mid: str, vid: int):
    """A picture's words taken out of the record (misread, or not the meeting's): what rested only on it says so no longer."""
    _meeting_or_404(mid)
    if not core.db.one("SELECT id FROM meeting_visuals WHERE id=? AND meeting_id=?", vid, mid):
        raise HTTPException(404, "No such picture in this meeting.")
    core.db.update("meeting_visuals", "id", vid, status="removed")
    _meeting_changed(mid)
    return {"ok": True}


@app.post("/api/meetings/ask", dependencies=[Depends(_mom_owner)])
async def meetings_ask(body: MeetingAskIn):
    """A question about a meeting, answered from what is saved (core/meeting.py pick, direct_answer; Monday.meeting_answer): its answer, and the places its [mm:ss]
    marks point at, each checked against the record, for the page to jump to."""
    from . import meeting
    m = meeting.get(core.db, body.meeting) if body.meeting else None
    return await core.meeting_answer(body.q, m, body.about)


@app.post("/api/tasks/{tid}/pause")
async def pause(tid: str, request: Request):
    """Pause (2026-11-03, DeepSeek Harness): its turn cancelled now and its process ended, the session kept; Resume goes on in it."""
    owner_only(request, "pause a task")
    _task_or_404(tid)
    if not await core.stop_task(tid, source_of(request), pause=True):
        raise HTTPException(409, "That task is not running.")
    return {"ok": True}


class ResumeIn(BaseModel):
    words: str | None = None   # the owner's words into the kept session (an answer, a follow-up); none: just go on


@app.post("/api/tasks/{tid}/resume")
async def resume(tid: str, request: Request, body: ResumeIn | None = None):
    """An interrupted plan's safe rest as a new task (Monday.resume_task, docs/adr/0021), or an engine's kept session going on (with the
    owner's words when given, 2026-11-03); 409 with the reason when it can't resume."""
    owner_only(request, "resume a task")
    _task_or_404(tid)
    try:
        return {"task": await core.resume_task(tid, source_of(request), body.words if body else None)}
    except ValueError as e:
        raise HTTPException(409, str(e))


# -- the recorder: record a workflow once, replay it through the executor, keep the evidence (core/recorder.py) -----------------
class RecordingIn(BaseModel):
    name: str | None = None
    workflow: dict | None = None


def _recording_or_404(rid):
    rec = core.db.one("SELECT * FROM recordings WHERE id=?", rid)
    if not rec:
        raise HTTPException(404, "No such recording.")
    return rec


@app.get("/api/recordings")
async def recordings():
    """The saved workflows with their last verdict, and whether one is being recorded right now."""
    return {"recordings": core.recordings_list(), "recording": core.recorder.state()}


@app.post("/api/recordings/start")
async def recording_start(body: RecordingIn, request: Request):
    require_local(request)
    return await core.start_recording(body.name or "Recording")


@app.post("/api/recordings/stop")
async def recording_stop(body: RecordingIn, request: Request):
    require_local(request)
    return await core.stop_recording(body.name)


@app.get("/api/recordings/{rid}")
async def recording(rid: str):
    return {**_recording_or_404(rid), "runs": core.recording_runs(rid)}


@app.post("/api/recordings/{rid}/run")
async def recording_run(rid: str, request: Request):
    """Replay on this computer through the executor (and, while its checks fail, the screen agent's repairs); the verdict arrives as
    TEST_RESULT and stays in the run's row. A recording already being replayed isn't queued again: 409 says so."""
    require_local(request)
    _recording_or_404(rid)
    busy = core.replay_busy(rid)
    if busy:
        raise HTTPException(409, busy[:1].upper() + busy[1:])
    core.spawn(core.replay_recording(rid, source_of(request)))
    return {"ok": True}


@app.patch("/api/recordings/{rid}")
async def recording_update(rid: str, body: RecordingIn, request: Request):
    """Rename, or replace the workflow (its steps, as edited in the workspace: an unticked step isn't replayed or checked)."""
    require_local(request)
    rec = _recording_or_404(rid)
    changes = {}
    if body.name and body.name.strip():
        changes["name"] = body.name.strip()[:120]
    if body.workflow is not None:
        if not isinstance(body.workflow.get("steps"), list):
            raise HTTPException(400, "A workflow is {steps: [...]}.")
        changes["workflow"] = {**(rec["workflow"] or {}), **body.workflow}
    if changes:
        core.db.update("recordings", "id", rid, updated_at=time.time(), **changes)
        core.emit("RECORDINGS_CHANGED", {"id": rid})
    return _recording_or_404(rid)


@app.delete("/api/recordings/{rid}")
async def recording_delete(rid: str, request: Request):
    require_local(request)
    _recording_or_404(rid)
    return {"recordings": core.delete_recording(rid)}


# -- the owner's own organizing: groups, to-dos, and per item pin / group / archive / delete (core/side.py) ----------------
class SideIn(BaseModel):
    title: str | None = None
    pinned: bool | None = None
    group_id: int | None = None   # null: out of its group
    archived: bool | None = None


class NameIn(BaseModel):
    name: str


class TodoIn(BaseModel):
    title: str
    money: bool = False
    group_id: int | None = None


class DoneIn(BaseModel):
    done: bool


class JudgeIn(BaseModel):
    text: str


def _side(fn, *args):
    """Run one change, then hand every page the new sidebar (SIDE_CHANGED, not persisted: a page reads GET /api/side when it opens)."""
    try:
        fn(core.db, *args)
    except KeyError as e:
        raise HTTPException(404, e.args[0])
    except ValueError as e:
        raise HTTPException(400, str(e))
    s = side.state(core.db)
    core.emit("SIDE_CHANGED", s, persist=False)
    return s


@app.get("/api/side")
async def side_state():
    return side.state(core.db)


# -- the owner's notes (core/notes.py, 2026-11-03): the notch's Notes, and the ones Monday makes or extends ----------------------------
class NoteIn(BaseModel):
    title: str | None = None
    body: str | None = None
    tags: list[str] | None = None
    folder: str | None = None
    pinned: bool | None = None
    archived: bool | None = None


def _note(op, fn, *args):
    """One change to a note, then every notch and window told (NOTE_CHANGED, not persisted: a view reads GET /api/notes when it opens)."""
    try:
        row = fn(core.db, *args)
    except KeyError as e:
        raise HTTPException(404, e.args[0])
    except ValueError as e:
        raise HTTPException(400, str(e))
    core.emit("NOTE_CHANGED", {"id": row["id"], "op": op, "updated_at": row["updated_at"], "by": "desktop"}, persist=False)
    return row


@app.get("/api/notes")
async def notes_list(q: str | None = None, archived: int = 0, folder: str | None = None, tag: str | None = None, limit: int = notes.LIST_MAX):
    """The notes without their bodies (pinned first, then the latest edited), the folders and tags in use. q: words in a title or a
    note; archived=1: the archived ones instead."""
    return {"notes": notes.list_(core.db, q, bool(archived), folder, tag, limit), **notes.meta(core.db)}


@app.post("/api/notes")
async def note_create(body: NoteIn):
    return _note("create", notes.create, body.title or "", body.body or "", body.tags or [], body.folder, "desktop", bool(body.pinned))


@app.get("/api/notes/{nid}")
async def note_get(nid: str):
    try:
        return notes.get(core.db, nid)
    except KeyError as e:
        raise HTTPException(404, e.args[0])


@app.patch("/api/notes/{nid}")
async def note_update(nid: str, body: NoteIn):
    """Only the fields sent change (the editor's autosave sends the title and the body; a pin, a folder, tags or archived come alone)."""
    return _note("update", notes.update, nid, {k: getattr(body, k) for k in body.model_fields_set})


@app.delete("/api/notes/{nid}")
async def note_delete(nid: str):
    """A soft delete: the notch's Undo (POST …/restore) puts it back."""
    return _note("delete", notes.delete, nid)


@app.post("/api/notes/{nid}/restore")
async def note_restore(nid: str):
    return _note("restore", notes.restore, nid)


@app.post("/api/notes/{nid}/duplicate")
async def note_duplicate(nid: str):
    return _note("create", notes.duplicate, nid)


class BoardDrawIn(BaseModel):
    what: str
    id: str | None = None
    depth: Literal["regular", "detailed"] | None = None  # (the page's own choice; None: what the words say)


@app.post("/api/board/draw")
async def board_draw(body: BoardDrawIn):
    """The Whiteboard page's Draw (docs/adr/0051): a new board drawn live, or the open board `id` changed as asked ("in detail"). Answers at once;
    the drawing comes as BOARD events and the note is saved when it ends (Monday.draw_board)."""
    what = (body.what or "").strip()
    if not what:
        raise HTTPException(400, "Say what to draw.")
    if body.id:
        try:
            notes.get(core.db, body.id)
        except KeyError as e:
            raise HTTPException(404, e.args[0])
    core.spawn(core.talk(core.draw_board(what[:2000], body.id, body.depth or router.depth_said(what))))  # (talk: Stop reaches it)
    return {"ok": True, "id": body.id}


@app.post("/api/side/{kind}/{ref}")
async def side_update(kind: str, ref: str, body: SideIn):
    """Rename, pin, move to a group (group_id null: out of it), archive. Only the fields sent change."""
    return _side(side.update, kind, ref, {k: getattr(body, k) for k in body.model_fields_set})


@app.delete("/api/side/{kind}/{ref}")
async def side_delete(kind: str, ref: str):
    """A task is hidden for good (what Monday did stays in Activity); a to-do is gone."""
    return _side(side.delete, kind, ref)


@app.post("/api/groups")
async def group_create(body: NameIn):
    return _side(side.group_create, body.name)


@app.post("/api/groups/{gid}")
async def group_rename(gid: int, body: NameIn):
    return _side(side.group_rename, gid, body.name)


@app.delete("/api/groups/{gid}")
async def group_delete(gid: int):
    for g in core.db.all("SELECT id FROM goals WHERE group_id=? AND status='active'", gid):  # (its goal ends with it, and the step under way too)
        await core.goals._end_step(g["id"])
    return _side(side.group_delete, gid)


@app.post("/api/todos/judge")  # before /api/todos/{tid}
async def todo_judge(body: JudgeIn):
    """Jev's read of what the owner typed in the + box: who would carry it out, and whether it involves money (then Monday waits for
    the owner's word). Starts nothing."""
    return await side.judge(core.jev, body.text)


@app.post("/api/todos")
async def todo_create(body: TodoIn):
    return _side(side.todo_create, body.title, body.money, None, body.group_id)


@app.post("/api/todos/{tid}")
async def todo_done(tid: int, body: DoneIn):
    return _side(side.todo_done, tid, body.done)


@app.delete("/api/reminders/{rid}")
async def reminder_cancel(rid: int):
    """Cancel on the Tasks page's row (core/remind.py); in words it is "cancel the reminder to …"."""
    s = _side(remind.drop, rid)
    core.remind_new.set()
    return s


# -- Monday's Chrome, shared: the workspace's browser panel ---------------------------------------------------------
class BrowserControlIn(BaseModel):
    action: Literal["take", "resume", "stop"]


class BrowserNavIn(BaseModel):
    action: Literal["go", "back", "forward", "reload", "stop", "tab", "new_tab", "close_tab", "popout", "popin"]
    url: str | None = None
    i: int | None = None


class BrowserInputIn(BaseModel):
    type: Literal["click", "wheel", "key", "text"]
    x: float | None = None
    y: float | None = None
    dx: float | None = None
    dy: float | None = None
    button: str | None = None
    count: int | None = None
    key: str | None = None
    text: str | None = None


@app.get("/api/browser")
async def browser_state():
    return await core.chrome.view()


@app.post("/api/browser/control")
async def browser_control(body: BrowserControlIn, request: Request):
    return await core.browser_control(body.action, source_of(request))


@app.post("/api/browser/nav")
async def browser_nav(body: BrowserNavIn, request: Request):
    await core.browser_owner(source_of(request))
    try:
        return await core.chrome.owner_nav(body.action, body.url, body.i)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/browser/input")
async def browser_input(body: BrowserInputIn, request: Request):
    """The owner's own click/scroll/keys through the live view. Never logged: it may be a password they type."""
    await core.browser_owner(source_of(request))
    try:
        await core.chrome.owner_input(body.model_dump(exclude_none=True))
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # the page navigated under the click: the next frame shows where it is
        raise HTTPException(409, f"The page didn't take that: {str(e).splitlines()[0][:160]}")
    return {"ok": True}


@app.get("/api/browser/stream")
async def browser_stream():
    """The live view as MJPEG (an <img> plays it): the page in front, from Chrome's own screencast. 409 when it isn't open."""
    if not core.chrome.ctx:
        raise HTTPException(409, "Monday's Chrome isn't open.")
    return StreamingResponse(chrome.mjpeg(core.chrome.frames()), media_type="multipart/x-mixed-replace; boundary=frame",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# -- sleep and wake (core/wake.py) -------------------------------------------------------------------------------------------


# -- Monday's eyes: this PC's camera through OpenCV (core/vision.py) --------------------------------------------------------
class ForgetSeenIn(BaseModel):
    label: str


@app.get("/api/vision")
async def vision_status():
    """The models, whether the camera is on, and the things the owner taught by sight (names only: no pictures, no features)."""
    return core.vision.status()


@app.get("/api/vision/stream")
async def vision_stream(request: Request):
    """The camera, live, with what it sees boxed (MJPEG for an <img>). This computer only: the camera is never watched from outside.
    The camera opens for it and closes again when the last viewer leaves."""
    require_local(request)
    ok, why = core.vision.ready()
    if not ok:
        raise HTTPException(409, why)
    return StreamingResponse(chrome.mjpeg(core.vision.frames()), media_type="multipart/x-mixed-replace; boundary=frame",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.post("/api/vision/forget")
async def vision_forget(body: ForgetSeenIn, request: Request):
    require_local(request)
    if not core.vision.forget(body.label):
        raise HTTPException(404, f"I don't know {body.label!r} by sight.")
    core.receipt(None, "vision.forget", "success", {"label": body.label})
    return core.vision.status()


# -- the desktop app's ear: Windows' own speech recognition (core/stt.py) --------------------------------------------
class SttIn(BaseModel):
    session: str
    hold: bool = False  # push-to-talk (core/native.py PushToTalk): the sentence lasts while the key is held, and its release ends it


@app.get("/api/stt")
async def stt_status(level: int = 0):
    """The ear's state and Windows' switches; `?level=1` also reads the microphone for a second (core/wake.py mic_level: peak and RMS in
    dBFS), so "it hears nothing" can be told from a quiet input."""
    st = core.ear.status()
    if level:
        from . import wake
        st["level"] = await asyncio.to_thread(wake.mic_level, 1.0)
    return st


@app.post("/api/stt/start")
async def stt_start(body: SttIn, request: Request):
    if not is_local(request):
        raise HTTPException(403, "The microphone is the computer's: only the desktop app on it can open it.")
    if body.hold:  # (the talk key: something will be said to Monday; its chat AI is woken meanwhile)
        core.warm()
    return {"ok": await core.ear.start(body.session[:64], hold=body.hold)}


@app.post("/api/stt/stop")
async def stt_stop(body: SttIn):
    return {"ok": await core.ear.stop(body.session[:64], "the page stopped it")}


@app.post("/api/stt/finish")
async def stt_finish(body: SttIn):
    """End the open sentence now, with its words: the window's early end of a one-step exact command (core/native.py Ear._early)."""
    return {"ok": await core.ear.finish(body.session[:64])}


@app.get("/api/stt/events")
async def stt_events(session: str, request: Request):
    """What the ear hears for one session, as it is heard (partial, final), until it ends. Never stored or logged."""
    if not is_local(request):
        raise HTTPException(403, "Only the desktop app on this computer hears its microphone.")
    q = core.ear.queue(session[:64])

    async def stream():
        try:
            yield "retry: 1000\n\n"
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), SSE_PING_S)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield f"data: {json.dumps(ev)}\n\n"
                if ev["type"] == "end":
                    return
        finally:  # the page left (closed, reloaded, its window gone): its session ends with it, or it would keep Windows' recognizer
            await core.ear.stop(session[:64], "its event stream closed (the page left, or the connection dropped)")
            core.ear.drop(session[:64])

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# -- Google connections, memory, activity --------------------------------------------------------------------------
class GoogleConnectIn(BaseModel):
    services: list[str]
    open: bool = False  # the desktop app: Monday opens Google's consent page in the owner's own browser (RFC 8252: never in an embedded view)


class GoogleServiceIn(BaseModel):
    service: str
    enabled: bool


@app.get("/api/google")
async def google_status(check: bool = False):
    """Connections > Google: the client, the account, each service's real state. ?check=1 asks Google (renews the token)."""
    if check:
        try:
            return await core.google.check()
        except google.GoogleError as e:
            return {**core.google.status(), "detail": str(e)}
    return core.google.status()


@app.post("/api/google/connect")
async def google_connect(body: GoogleConnectIn, request: Request):
    if not is_local(request):
        raise HTTPException(403, "Connect Google from the computer Monday runs on: Google sends you back to it.")
    try:
        url = core.google.connect_url(body.services)
    except google.GoogleError as e:
        raise HTTPException(400, str(e))
    if body.open:
        import webbrowser
        webbrowser.open(url)  # the owner's default browser (every OS), where they are signed in to Google; Monday never sees the password
    return {"url": url, "opened": body.open}


@app.post("/api/google/disconnect")
async def google_disconnect(request: Request):
    out = await core.google.disconnect()
    core.receipt(None, "google.disconnect", "success" if out["revoked"] is not False else "local_only",
                 {"by": source_of(request), **out})
    st = core.google.status()
    core.emit("GOOGLE_CHANGED", {"status": st, "event": "disconnected", "revoked": out["revoked"]})
    return {**out, "status": st}


@app.post("/api/google/service")
async def google_service(body: GoogleServiceIn, request: Request):
    try:
        core.google.set_enabled(body.service, body.enabled)
    except google.GoogleError as e:
        raise HTTPException(400, str(e))
    st = core.google.status()
    core.emit("GOOGLE_CHANGED", {"status": st, "event": f"{body.service} {'on' if body.enabled else 'off'}", "by": source_of(request)})
    return st


class MemoryCorrectIn(BaseModel):
    text: str


@app.get("/api/memory")
async def memory_items():
    """What Monday remembers (the vault's dated lines), newest first, with which are old enough to be out of date."""
    return {"items": memory.items()[:500], "vault": str(memory.VAULT), "stale_days": memory.STALE_DAYS}


@app.post("/api/memory/{iid}/forget")
async def memory_forget(iid: str, request: Request):
    try:
        out = memory.forget(iid)
    except KeyError as e:
        raise HTTPException(409, str(e.args[0]))
    core.receipt(None, "memory.forget", "success", {"note": out["note"], "by": source_of(request)})
    core.emit("MEMORY_FORGOTTEN", {"note": out["note"], "text": out["line"][2:120]})
    return {"ok": True}


@app.post("/api/memory/{iid}/correct")
async def memory_correct(iid: str, body: MemoryCorrectIn, request: Request):
    try:
        out = memory.correct(iid, body.text)
    except KeyError as e:
        raise HTTPException(409, str(e.args[0]))
    except ValueError as e:
        raise HTTPException(400, str(e))
    core.receipt(None, "memory.correct", "success", {"note": out["note"], "by": source_of(request)})
    core.emit("MEMORY_SAVED", {"kind": "correction", "text": body.text[:120], "note": out["note"]})
    return out


@app.get("/api/activity")
async def activity(before: int | None = None, limit: int = 60):
    """The activity history: real, persisted events only (tasks, steps, approvals, the browser, Google, memory), newest first."""
    return {"items": core.activity(before, min(max(limit, 1), ACTIVITY_MAX))}


@app.post("/api/permissions/{pid}/{decision}")
async def decide(pid: int, decision: Literal["approve", "deny", "always"], request: Request):
    p = core.db.one("SELECT * FROM permissions WHERE id=?", pid)
    if not p:
        raise HTTPException(404, "No such permission request.")
    owner_only(request, f"{decision} a request")  # never an agent answering its own (AGENTS.md rule 3: only the owner's click)
    if p["status"] != "PENDING":
        raise HTTPException(409, f"Already {p['status'].lower()}.")
    if decision == "always":  # Always allow: offered only in Settings → Approvals' "always" or "auto", and never for HIGH risk
        if not p.get("always") or not core.grant(p.get("who") or p["agent"], p["kind"], p["risk"], p.get("detail"), p.get("project"), source_of(request)):
            raise HTTPException(409, "This request can't be always allowed: approve or deny it.")
    return core.decide_permission(pid, decision != "deny", source_of(request))


@app.get("/api/approvals")
async def approvals():
    """Settings → Approvals: the owner's mode (ask | always | auto) and their Always allow grants, each with its words."""
    return core.approvals()


class RevokeIn(BaseModel):
    who: str
    kind: str
    key: str


@app.post("/api/approvals/revoke")
async def approvals_revoke(body: RevokeIn, request: Request):
    owner_only(request, "change what is always allowed")
    if not core.revoke(body.who, body.kind, body.key, source_of(request)):
        raise HTTPException(404, "That isn't always allowed.")
    return core.approvals()


# -- projects & Graphify ----------------------------------------------------------------------
class ProjectIn(BaseModel):
    name: str
    path: str


@app.get("/api/projects")
async def projects():
    return {"projects": core.db.all("SELECT * FROM projects ORDER BY name")}


@app.post("/api/projects")
async def add_project(body: ProjectIn):
    if not Path(body.path).expanduser().is_dir():
        raise HTTPException(400, "That folder doesn't exist on this computer.")
    core.cmd_add_project(body.name.strip()[:60], body.path)
    return core.db.one("SELECT * FROM projects WHERE name=?", body.name.strip()[:60])


@app.get("/api/projects/{pid}/graphify")
async def project_graphify(pid: int):
    p = core.db.one("SELECT * FROM projects WHERE id=?", pid)
    if not p:
        raise HTTPException(404)
    return {"project": p, "graphify": await probes.graphify_status(Path(p["path"]))}


@app.post("/api/projects/{pid}/graphify/update")
async def project_graphify_update(pid: int):
    p = core.db.one("SELECT * FROM projects WHERE id=?", pid)
    if not p:
        raise HTTPException(404)
    core.spawn(core.cmd_graphify_update(p["name"]))
    return {"ok": True}


# -- files ------------------------------------------------------------------------------------
@app.post("/api/upload")
async def upload(request: Request):
    name = re.sub(r"[^\w.\- ()]+", "_", Path(unquote(request.headers.get("x-filename") or "file")).name)[:120] or "file"
    fid = uuid.uuid4().hex[:12]
    UPLOADS.mkdir(parents=True, exist_ok=True)
    dest = UPLOADS / f"{fid}_{name}"
    size = 0
    try:
        with dest.open("wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "File is larger than 100 MB.")
                f.write(chunk)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    core.db.insert("files", id=fid, name=name, path=str(dest), size=size, mime=mime, created_at=time.time())
    rec = core.db.one("SELECT * FROM files WHERE id=?", fid)
    core.receipt(None, "file.upload", "success", {"file_id": fid, "name": name, "size": size, "source": source_of(request)})
    return rec


# -- webhooks (core/webhooks.py; the owner, 2026-10-17: "add, each off until enabled"): the window's side. A delivery never comes here: it goes
#    to their own listener, which knows none of these routes (2026-12-20) -----------------------------------------------------------------
class HookIn(BaseModel):
    name: str | None = None
    prompt: str | None = None
    bot: str | None = None            # "": Monday itself
    events: list[str] | None = None   # the event types it runs for; empty: any
    enabled: bool | None = None


def _hook_file(hid):
    """Its script, beside the database (a test Core keeps its own): the one place its secret is written."""
    return core.db.path.parent / "hooks" / f"{hid}.ps1"


def _hook(h):
    return {**webhooks.view(h), "script": str(_hook_file(h["id"])), "bot_missing": bool(h.get("bot")) and not bots.find(core.db, h["bot"])}


def _hook_script(h, secret):
    f = _hook_file(h["id"])
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(webhooks.script(h, secret, core.webhooks.port), encoding="utf-8")


def _hook_changed(tool, h, status="success", **more):
    core.receipt(None, f"webhook.{tool}", status, {"id": h["id"], "name": h["name"], **more})
    core.emit("WEBHOOKS_CHANGED", {"id": h["id"]}, persist=False)
    return _hook(h)


@app.get("/api/webhooks")
async def webhooks_list():
    return {"webhooks": [_hook(h) for h in webhooks.all_(core.db)], "max": webhooks.MAX, "rate": list(webhooks.RATE), "bots": [b["name"] for b in bots.all_(core.db)],
            "monday": core.name, **core.webhooks.state()}


@app.post("/api/webhooks")
async def webhook_add(body: HookIn, request: Request):
    """A new webhook, off: its secret goes only into its script (never into this answer or the window)."""
    owner_only(request, "add a webhook")
    try:
        h, secret = webhooks.new(core.db, body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    await core.webhooks.sync()
    _hook_script(h, secret)
    return _hook_changed("add", h)


@app.post("/api/webhooks/{hid}")
async def webhook_change(hid: str, body: HookIn, request: Request):
    owner_only(request, "change a webhook")
    try:
        h = webhooks.update(core.db, hid, body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not h:
        raise HTTPException(404, "No such webhook.")
    if not h["enabled"]:
        core.routines.cancel_queued(f"hook:{hid}", "The webhook was turned off before this run started")
    return _hook_changed("change", h, enabled=h["enabled"])


@app.post("/api/webhooks/{hid}/secret")
async def webhook_secret(hid: str, request: Request):
    """A new secret, written into its script; the old one stops working at once."""
    owner_only(request, "change a webhook's secret")
    got = webhooks.rotate(core.db, hid)
    if not got:
        raise HTTPException(404, "No such webhook.")
    _hook_script(*got)
    return _hook_changed("secret", got[0])


@app.post("/api/webhooks/{hid}/test")
async def webhook_test(hid: str, request: Request):
    """The owner's Test: a made-up delivery, taken or refused as a real one is."""
    owner_only(request, "test a webhook")
    try:
        return core.webhooks.test(hid)
    except webhooks.Refused as e:
        raise HTTPException(e.status, e.why)


@app.get("/api/webhooks/{hid}/deliveries")
async def webhook_deliveries(hid: str, limit: int = 100):
    if not webhooks.find(core.db, hid):
        raise HTTPException(404, "No such webhook.")
    return {"deliveries": core.webhooks.deliveries(hid, max(1, min(limit, 500)))}


@app.delete("/api/webhooks/{hid}")
async def webhook_delete(hid: str, request: Request):
    owner_only(request, "delete a webhook")
    if not webhooks.remove(core.db, hid):
        raise HTTPException(404, "No such webhook.")
    core.routines.cancel_queued(f"hook:{hid}", "The webhook was deleted before this run started")
    _hook_file(hid).unlink(missing_ok=True)
    await core.webhooks.sync()
    core.receipt(None, "webhook.delete", "success", {"id": hid})
    core.emit("WEBHOOKS_CHANGED", {}, persist=False)
    return {"ok": True}


# -- the phone companion (core/remote.py, docs/adr/0009): pairing and devices are the window's; the phone itself never reaches :8765 -----
class RemoteCapabilityIn(BaseModel):
    key: Literal["approve", "control", "personal"]
    value: bool


@app.get("/api/remote")
async def remote_state():
    """Settings → Phone: on/off, the addresses, the tunnel's state in words, how many phones, the certificate's fingerprint, and what
    Windows Firewall would keep out of its port, in words or "" (remote.firewall, 2026-10-31)."""
    return {**core.remote.state(), "firewall": await asyncio.to_thread(core.remote.firewall)}


# -- updates (docs/adr/0010): the signed channel's state, a check now, and the owner's Update ---------------------------------------
@app.get("/api/update")
async def update_state():
    return core.update_state or await core.check_update()


@app.post("/api/update/check")
async def update_check():
    return await core.check_update()


@app.post("/api/update/install")
async def update_install(request: Request):
    """The owner's Update: the package copied and checked against the signed manifest, or a restart on the source folder. Only the
    window may ask (an agent's call never starts an install)."""
    owner_only(request, "install an update")
    try:
        return await core.install_update()
    except ValueError as e:
        raise HTTPException(409, str(e))


class ChannelIn(BaseModel):
    folder: str = ""  # empty: back to the package's own (core/update.py channel)


@app.post("/api/update/channel")
async def update_channel(body: ChannelIn, request: Request):
    """Where updates come from (Settings -> General -> Updates): a folder this PC can read, or empty for the default."""
    owner_only(request, "change where updates come from")
    folder = body.folder.strip().strip('"')
    if folder and not os.path.isdir(folder):
        raise HTTPException(400, f"{folder} isn't a folder on this PC.")
    core.db.set_setting("update_channel", folder or None)
    return await core.check_update()


# -- the optional parts (core/parts.py): the ear, meeting notes, the natural voice, the camera ---------------------------------------------
@app.get("/api/parts")
async def parts_state():
    return {"parts": await asyncio.to_thread(core.parts.state), "also": await asyncio.to_thread(partsmod.also)}


@app.post("/api/parts/{key}/{what}")
async def parts_do(key: str, what: Literal["get", "stop"], request: Request):
    owner_only(request, "fetch a part of Monday" if what == "get" else "stop fetching a part of Monday")
    try:
        await core.parts.get(key) if what == "get" else core.parts.stop(key)
    except KeyError:
        raise HTTPException(404, "No such part.")
    except ValueError as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


@app.post("/api/remote/pairing")
async def remote_pairing(request: Request):
    """A pairing code (12 digits: the secret and its certificate check, docs/adr/0033; 120 s, once), shown in the window with its
    countdown, and as a QR code from its `link` (docs/adr/0058): never an agent's call. 409 while Phone access is off (there is no certificate to bind the code to)."""
    owner_only(request, "pair a phone")
    try:
        return core.remote.start_pairing()
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.get("/api/remote/devices")
async def remote_devices():
    return {"devices": core.remote.devices()}


@app.delete("/api/remote/devices/{did}")
async def remote_revoke(did: int, request: Request):
    owner_only(request, "revoke a phone")
    if not core.remote.revoke(did, by=source_of(request)):
        raise HTTPException(404, "No such device.")
    return {"ok": True}


class PhoneWatchIn(BaseModel):
    on: bool                   # false: stop, and keep it out for a while; true: it may watch again
    device: str | None = None  # none, with on false: every phone watching


@app.get("/api/remote/watching")
async def remote_watching():
    """Which phones see this PC's screen now, and which the owner stopped (docs/adr/0057)."""
    return core.remote.watching()


@app.post("/api/remote/watching")
async def remote_watch(body: PhoneWatchIn, request: Request):
    owner_only(request, "stop or allow a phone watching your screen")
    if body.device is not None and not body.device.isdigit() or body.on and body.device is None:
        raise HTTPException(400, "Which phone?")
    if body.on:
        core.remote.watch_again(body.device)
    else:
        core.remote.watch_stop(body.device, by=source_of(request))
    return core.remote.watching()


@app.post("/api/remote/devices/{did}/capability")
async def remote_capability(did: int, body: RemoteCapabilityIn, request: Request):
    owner_only(request, "change what a phone may do")
    try:
        return {"capabilities": core.remote.set_capability(did, body.key, body.value)}
    except KeyError:
        raise HTTPException(404, "No such device.")


class MailDraftIn(BaseModel):
    file_id: str


@app.post("/api/mail/draft")
async def mail_draft(body: MailDraftIn):
    """The notch's email card: Monday writes the draft for sending one of the owner's dropped files. It sends nothing: the owner's mail
    app does, when they press Send there."""
    f = core.db.one("SELECT * FROM files WHERE id=?", body.file_id)
    if not f:
        raise HTTPException(404, "Monday doesn't have that file.")
    text = await core.draft_email(f)
    if not text:
        raise HTTPException(503, "no model answered")
    return {"text": text}


@app.get("/api/files/{fid}")
async def download(fid: str):
    f = core.db.one("SELECT * FROM files WHERE id=?", fid)
    if not f or not Path(f["path"]).exists():
        raise HTTPException(404)
    inline = (f["mime"] or "").startswith("image/")
    return FileResponse(f["path"], media_type=f["mime"], filename=f["name"],
                        content_disposition_type="inline" if inline else "attachment")


# -- voice ------------------------------------------------------------------------------------
class VoiceIn(BaseModel):
    state: Literal["listening", "idle", "speaking"]
    page: str | None = None  # the HUD page's own id: two pages listening at once would run every sentence twice


EARS: dict[str, float] = {}  # HUD pages that said "listening", and when (refreshed by the page's heartbeat)
EAR_FRESH_S = 12             # a page that hasn't said so for this long is no longer listening


@app.post("/api/voice")
async def voice(body: VoiceIn, request: Request):
    """The HUD's voice state, broadcast to the other pages. One ear at a time: the first page to listen keeps it; a second page that
    opens its mic is told `duplicate` and stands down (2026-10-06: the owner had the old tab and the new app window both listening)."""
    duplicate = False
    if body.page:
        now = time.time()
        for k, ts in list(EARS.items()):
            if now - ts > EAR_FRESH_S:
                EARS.pop(k, None)
        if body.state == "listening":
            if any(k != body.page[:64] for k in EARS):
                duplicate = True
            else:
                EARS[body.page[:64]] = now
        else:
            EARS.pop(body.page[:64], None)
        core.mic(bool(EARS))
    core.emit("VOICE_STARTED" if body.state in ("listening", "speaking") else "VOICE_STOPPED",
              {"state": body.state, "source": source_of(request)}, persist=False)
    speaking = getattr(core.ear, "speaking", None)
    if speaking and not body.page:  # the ear is told: speech over Monday's own voice is the owner interrupting (core/hear.py barge). Only the speaker's own word counts:
        speaking(body.state == "speaking")  # the microphone's heartbeat (it names its page, every few seconds) says "listening" while Monday talks
    return {"ok": True, "duplicate": duplicate}


# -- live events --------------------------------------------------------------------------------
def _sse(ev):
    # No `event:` line: every event arrives on EventSource.onmessage; the type is inside the JSON.
    head = f"id: {ev['id']}\n" if "id" in ev else ""
    return f"{head}data: {json.dumps(ev, default=str)}\n\n"


@app.get("/api/events")
async def events(request: Request, since: int | None = None):
    last = request.headers.get("last-event-id") or since
    q = core.bus.subscribe()

    async def stream():
        try:
            yield f"retry: 3000\n\n"
            seen = 0
            if last is not None:
                for ev in core.db.events_after(int(last)):
                    ev = {"id": ev["id"], "type": ev["type"], "ts": ev["ts"], "task_id": ev["task_id"], "data": ev["data"]}
                    seen = ev["id"]
                    yield _sse(ev)
            yield _sse({"type": "HELLO", "ts": time.time(), "task_id": None,
                        "data": {"state": core.state, "name": core.name, "replayed_to": seen}})
            while True:
                if getattr(q, "overflowed", False):
                    return  # client reconnects with Last-Event-ID
                try:
                    ev = await asyncio.wait_for(q.get(), SSE_PING_S)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                if ev.get("id") and ev["id"] <= seen:
                    continue
                yield _sse(ev)
        finally:
            core.bus.unsubscribe(q)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
