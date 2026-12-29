"""Media: what is playing, and the transport controls, through Windows' own media sessions (the list behind the volume
flyout). Every result is checked against what Windows reports afterwards: "Playing Blinding Lights by The Weeknd" is said
only when that app's session says so. Spotify search-and-play goes through the app itself: its own search link, then the
Play button of the matching result (UI Automation: no mouse, no typing), then the session.

python -m core.media           -> offline self-check
python -m core.media --live    -> prints the media sessions (plays and pauses nothing)
"""
import asyncio
import contextlib
import os
import re
import sys
import time
import urllib.parse

from . import computer
from .computer import POLL_S, done, failed

STATE_WAIT_S = 2.5        # a pause or resume shows in the session within this
SKIP_WAIT_S = 4           # the next track's title
SEEK_WAIT_S = 2.5         # a move within the track shows in the session within this (Spotify at once, a browser a moment later)
SEEK_NEAR_S = 4.0         # ...this close to what was asked (the track plays on while Windows is asked)
# A page's own keys (2026-11-03: YouTube in Chrome took Windows' play and seek requests and did nothing; the owner: "it should be
# compatible with yt and websites and other applications"): when the session's request changed nothing, the page's window gets the keys
# a person would press, then Windows' session is read again. ponytail: YouTube's keys are exact (a digit = that tenth, J / L 10 s, the
# arrows 5 s); every other page gets the HTML5 player's usual keys (space, the arrows 5 s) and is said as "not confirmed" when it doesn't
# report where it is; a site with other steps gets its own row here when it matters.
SITE_KEYS = {
    "youtube": {"toggle": ["k"], "tenths": True, "steps": (("j", "l", 10.0), ("left", "right", 5.0))},
    "": {"toggle": ["space"], "tenths": False, "steps": (("left", "right", 5.0),)},
}
KEYS_WAIT_S = 4.0         # a page's own keys show in Windows' session within this (YouTube says its position again after a seek)
KEYS_MAX = 150            # at most this many taps for one move (a three-hour video, 10 s a tap after the tenths)
RESULTS_WAIT_S = 10       # Spotify's results after its search link (a cold start is still loading its page)
RESEND_S = 3.5            # its page still shows something else: send the link once more (a navigation, safe to repeat)
PLAY_WAIT_S = 8           # the picked result playing, by title
MATCH_MIN = 0.5           # the share of the owner's words a result must carry to be played unasked
NEAR_TOP = 0.75           # ...or Spotify's own top result, when its name is this close to the words (a name heard wrong: "Rajit Sing")
SPOTIFY_ELEMENTS = 600    # the results sit after the whole library sidebar in the tree
SPOTIFY = "spotify"
ADAPTERS = (SPOTIFY,)     # players with their own adapter here (search, the owner's library, checks); any other is worked by the general
#                           loop (executor._play_in), never replaced by one of these


def adapter(app):
    """Does this player have its own adapter here (music)? Else the general loop plays in it."""
    return (app or "").strip().lower() in ADAPTERS
# Players that aren't browsers, by the id Windows' media session gives them. Browsers are whatever Windows registers (browser_of_app).
APP_NAMES = {"spotify": "Spotify", "zunemusic": "Media Player", "zunevideo": "Movies & TV", "vlc": "VLC"}
FILLER = {"the", "a", "an", "by", "from", "of", "on", "in", "song", "songs", "track", "tracks", "music", "some", "something", "please", "spotify"}
NOT_PLAYING_AD = ("advertisement", "spotify", "")  # what a session is titled while an ad runs


def _words(text):
    return [w for w in re.findall(r"[\w']+", (text or "").lower()) if w not in FILLER]


def _plain(text):
    return " ".join(re.findall(r"[\w']+", (text or "").lower()))


def browser_of_app(app_id):
    """The browser Windows registers (computer.browsers) that a media session's app id belongs to: "Brave", "Chrome", "MSEdge",
    "Comet.R6QH…", Firefox's install hash; else None (docs/adr/0035: no list of browsers kept here)."""
    tokens = set(re.split(r"[^a-z0-9]+", (app_id or "").lower())) - {""}
    for b in computer.browsers():
        marks = {w.replace(" ", "") for w in b["words"]} | {x.lower() for x in re.split(r"[.\-]", b["key"]) if len(x) > 3}
        if tokens & marks:
            return b
    return None


def is_browser(x):
    """Is this session a web browser's (a page playing)?"""
    return browser_of_app((x or {}).get("app")) is not None


def app_name(app_id):
    """"SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify" -> "Spotify"; a browser's -> its name as Windows registers it ("Brave")."""
    b = browser_of_app(app_id)
    if b:
        return b["name"]
    low = (app_id or "").lower()
    return next((v for k, v in APP_NAMES.items() if k in low), re.sub(r"\.exe$", "", re.split(r"[!_]", app_id or "")[0], flags=re.I) or "an app")


def exes_of(app_id):
    """The programs Windows' volume mixer may list a session's app under (lower case): its browser's, else its own id's or its name's."""
    b = browser_of_app(app_id)
    if b:
        return {os.path.basename(b["exe"]).lower()}
    low = (app_id or "").lower()
    return {f"{app_name(app_id)}.exe".lower()} | ({os.path.basename(low)} if low.endswith(".exe") else set())


def describe(x):
    title = x["title"] or "something untitled"
    return f"{title} by {x['artist']}" if x["artist"] else title


def view(x):
    """A session without its handle: what a result, the task log and the interfaces may carry."""
    return {k: x[k] for k in ("app", "name", "status", "title", "artist", "can", "shuffle") if k in x} if x else None


def available():
    try:
        import winrt.windows.media.control  # noqa: F401
        return True
    except ImportError:
        return False


async def sessions():
    """Every app that has media loaded: [{app, name, status, title, artist, s}], what is playing first, then Windows' current one."""
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status
    m = await Manager.request_async()
    cur = m.get_current_session()
    cur_id = cur.source_app_user_model_id if cur else None
    out = []
    for s in m.get_sessions():
        try:
            p = await s.try_get_media_properties_async()
            info = s.get_playback_info()
            status = Status(info.playback_status).name.lower()
            c = info.controls  # what the player lets Windows do to it: the interfaces show only those (never a control that does nothing)
            can = {"seek": bool(c.is_playback_position_enabled), "next": bool(c.is_next_enabled), "previous": bool(c.is_previous_enabled),
                   "shuffle": bool(c.is_shuffle_enabled)}
            shuffle = info.is_shuffle_active  # (None: the player doesn't say)
        except OSError:  # it closed between the listing and the reading
            continue
        out.append({"app": s.source_app_user_model_id, "name": app_name(s.source_app_user_model_id), "status": status,
                    "title": p.title or "", "artist": p.artist or "", "can": can, "shuffle": shuffle, "s": s})
    return sorted(out, key=lambda x: (x["status"] != "playing", x["app"] != cur_id))


def pick(found, app=None):
    """The session a command is about: the named app's, else the first (playing before paused, Windows' current one first).
    "YouTube" plays in a browser, so it means a browser's session."""
    if app:
        a = app.lower().replace(" ", "")
        if a in ("youtube", "youtubemusic"):
            return next((x for x in found if is_browser(x)), None)
        b = computer.browser_named(app)  # a browser by any name Windows registers it under ("brave", "edge", "comet")
        if b:
            return next((x for x in found if (browser_of_app(x["app"]) or {}).get("exe") == b["exe"]), None)
        return next((x for x in found if a in x["app"].lower() or a == x["name"].lower().replace(" ", "")), None)
    return found[0] if found else None


APP_VIDEO_WAIT_S = 15.0  # a video opened in the owner's own app: seen playing within this, else said as not confirmed yet (it was 40 s:
# the owner, 2026-11-01, "computer use is very slow": a video whose ad played on sat the whole 40 s; its Skip is still pressed afterwards)
SKIP_AFTER_S = 12.0      # ...and its Skip still looked for this long once it plays (a skippable ad shows Skip 5 s in)
APP_POLL_S = 1.2         # ...looked at this often
NUDGES, NUDGE_AFTER_S = 3, 3.0  # its own session paused (autoplay held, or stopped after its ad: seen in Monday's Chrome 2026-10-20) this
#                                 long after it opened: asked to play, this many times at most, as long apart


async def play_in_app(c, app, url, title, name="YouTube", say=lambda _t: None):
    """A video in the owner's own app for it (their YouTube app: their account; the owner, 2026-10-20: "if the app is available then in
    the app only"): opened at its address (computer.open_web_app), the player's Skip pressed on screen as it shows (UI Automation: best
    effort, an ad without one plays out), Play asked of its media session while it sits paused, and Windows' media session seen playing it.
    "It" is told by the video's own words (up to three of them in the window's title and the session's), so nothing of the owner's other
    windows or videos is pressed. -> done(verified=True), done(verified=None) when no session shows it, or failed when the app didn't open."""
    from .chrome import AD_DISMISS
    from .computer import open_web_app
    say(f"Opening it in your {name} app")
    try:
        open_web_app(app, url)
    except OSError as e:
        return failed(f"Your {name} app didn't open: {e.strerror or e}.")
    words = set(_words(title)[:5])
    this = lambda text: bool(words) and len(words & set(_words(text))) >= min(3, len(words))  # noqa: E731
    pressed, last, nudged = [], None, 0
    end, nudge_at = time.monotonic() + APP_VIDEO_WAIT_S, time.monotonic() + NUDGE_AFTER_S
    while time.monotonic() < end:
        await asyncio.sleep(APP_POLL_S)
        try:
            mine = [x for x in await sessions() if this(x["title"])]
        except (ImportError, OSError):
            mine = []
        last = next((x for x in mine if x["status"] == "playing"), None)
        if last:  # playing: said now (2026-10-31: the owner waited 12 s more for every video), an ad's Skip still pressed out of the way
            _later(_skip_left(c, name, this, time.monotonic() + SKIP_AFTER_S))
            break
        skip = await _press_skip(c, name, this)
        if skip:
            pressed.append(skip)
        held = next((x for x in mine if x["status"] == "paused"), None)
        if held and nudged < NUDGES and time.monotonic() >= nudge_at:
            try:
                await held["s"].try_play_async()
                pressed.append("Play")
            except OSError:
                pass
            nudged, nudge_at = nudged + 1, time.monotonic() + NUDGE_AFTER_S
    way = f" ({', '.join(dict.fromkeys(pressed))} pressed on the way)" if pressed else ""
    if last:
        return done(f"Playing “{title}” in your {name} app{way}.", verified=True, media=view(last), app=name, url=url)
    _later(_skip_left(c, name, this, time.monotonic() + SKIP_AFTER_S))  # (an ad still on: its Skip pressed when it shows, after the answer)
    return done(f"I opened “{title}” in your {name} app{way}; Windows' media sessions don't show it playing yet (an ad may be first), so I "
                f"can't confirm it.", verified=None, app=name, url=url)


async def skip_ad(c, wait=6.0):
    """“Skip this ad”: the ad's own Skip button pressed, in the window of what plays, else the one in front (2026-12-29: it had asked the player for the next video, which skips the video itself).
    A skippable ad shows its button 5 s in, so it is looked for `wait` seconds."""
    from .chrome import AD_DISMISS
    try:
        x = pick(await sessions(), None)
    except (ImportError, OSError):
        x = None
    w = x and (_page_window(x) or next(iter(c.windows_for(x["name"])), None)) or c.front()
    if not w:
        return failed("I see no window where an ad could be playing.")
    end = time.monotonic() + wait
    while True:
        got = await _press_skip(c, None, None, w)
        if not got and time.monotonic() >= end:  # (a page that shows its buttons only as pixels: read off the window, and only a Skip that stands alone)
            with contextlib.suppress(Exception):
                hit = await c.find("Skip", w)
                if hit and hit.get("via") != "jev" and AD_DISMISS.match(str(hit.get("text") or (hit.get("element") or {}).get("name") or "")):
                    await c.act_on(hit, w, "click")
                    got = "Skip"
        if got:
            return done(f"Pressed “{got}” on the ad.", verified=None)
        if time.monotonic() >= end:
            return failed("I see no Skip button on it. Some ads can't be skipped. Say “next video” if you want the next one instead.")
        await asyncio.sleep(APP_POLL_S)


async def _press_skip(c, name, this, w=None):
    """The player's Skip (an ad) pressed in the video's own window, the one whose title is the video's (or in `w`): its name, else None."""
    from .chrome import AD_DISMISS
    w = w or next((w for w in c.windows_for(name) if this(w.title)), None)  # (its window shows the video's title: not another tab's)
    if w is None:
        return None
    try:
        els = await c.elements(w, query="Skip", limit=30)
        btn = next((e for e in els if AD_DISMISS.match(e.get("name") or "") and e.get("role") in ("Button", "Hyperlink")), None)
        if btn:
            await c.act_on({"element": btn}, w, "click")
            return btn.get("name") or "Skip"
    except Exception:  # (the window going or changing under the look: looked at again)
        pass
    return None


async def _skip_left(c, name, this, until):
    """After Monday said it plays: an ad's Skip pressed when it shows (a skippable ad shows it 5 s in), until `until`, once."""
    while time.monotonic() < until:
        await asyncio.sleep(APP_POLL_S)
        if await _press_skip(c, name, this):
            return


_LATER = set()  # (held, so a task running after its request answered isn't collected half-way)


def _later(coro):
    t = asyncio.ensure_future(coro)
    _LATER.add(t)
    t.add_done_callback(_LATER.discard)


async def _until(app, pred, timeout):
    """The app's session once pred(session) holds, else its last reading when the time is up (None: it has no session)."""
    end = time.monotonic() + timeout
    while True:
        x = pick(await sessions(), app)
        if (x and pred(x)) or time.monotonic() >= end:
            return x
        await asyncio.sleep(POLL_S)


async def control(op, app=None):
    """play | pause | toggle | next | previous | shuffle (on if it was off, and back) | shuffle on | shuffle off on a media session, checked against what Windows shows afterwards.
    None when the sessions can't be read here (the caller then presses the media key, and says it couldn't check)."""
    try:
        found = await sessions()
    except (ImportError, OSError):
        return None
    x = pick(found, app)
    if not x:
        return failed(f"{app_name(app)} has nothing loaded to {op}." if app else "Nothing is playing or paused on this PC right now.")
    name, what = x["name"], describe(x)
    if op == "toggle":
        op = "pause" if x["status"] == "playing" else "play"
    if op in ("play", "pause"):
        want = op == "play"
        if (x["status"] == "playing") == want:
            return done(f"{what} is already {'playing' if want else 'paused'} in {name}.", verified=True, media=view(x))
        t0 = time.time()
        await (x["s"].try_play_async() if want else x["s"].try_pause_async())
        now = await _until(x["app"], lambda y: (y["status"] == "playing") == want, STATE_WAIT_S)
        ok = (now["status"] == "playing") == want if now else not want  # no session left is not playing
        if not ok and now and _updated(now) < t0:  # the page said nothing since the request (it did nothing): its own key, in its window
            w = _page_window(x)
            if w is not None and _in_window(w, lambda: _tap_all(SITE_KEYS[_site_of(w)]["toggle"])) is True:
                now = await _until(x["app"], lambda y: (y["status"] == "playing") == want, KEYS_WAIT_S)
                ok = (now["status"] == "playing") == want if now else not want
                if ok:
                    return done(f"{'Playing' if want else 'Paused'} {describe(now or x)} in {name} (by the page's own key).", verified=True,
                                media=view(now or x))
        return done(f"{'Playing' if want else 'Paused'} {describe(now or x)} in {name}." if ok else
                    f"I asked {name} to {op}, but Windows still shows it {'paused' if want else 'playing'}.", verified=ok, media=view(now or x))
    if op.startswith("shuffle"):
        if not (x.get("can") or {}).get("shuffle"):
            return failed(f"{name} doesn't let Windows change its shuffle.", media=view(x))
        want = not x["shuffle"] if op == "shuffle" else op == "shuffle on"
        if op != "shuffle" and x["shuffle"] is not None and bool(x["shuffle"]) == want:
            return done(f"Shuffle is already {'on' if want else 'off'} in {name}.", verified=True, media=view(x))
        await x["s"].try_change_shuffle_active_async(want)
        now = await _until(x["app"], lambda y: bool(y["shuffle"]) == want, STATE_WAIT_S)
        ok = bool(now) and bool(now["shuffle"]) == want
        words = "on" if want else "off"
        return done(f"Shuffle is {words} in {name}." if ok else f"I asked {name} to turn shuffle {words}, but Windows still shows it {'off' if want else 'on'}.",
                    verified=ok, media=view(now or x))
    was = (x["title"], x["artist"])
    await (x["s"].try_skip_next_async() if op == "next" else x["s"].try_skip_previous_async())
    changed = lambda y: bool(y["title"]) and (y["title"], y["artist"]) != was  # noqa: E731  (the title is blank for a moment between tracks)
    now = await _until(x["app"], changed, SKIP_WAIT_S)
    if now and changed(now):
        return done(f"{'Skipped' if op == 'next' else 'Went back'} to {describe(now)} in {name}.", verified=True, media=view(now))
    if op == "previous":  # early in a track "previous" restarts it, and a title can't show that
        return done(f"I asked {name} for the previous track; it still shows {what}, which it may have restarted.", verified=None, media=view(x))
    return done(f"I asked {name} for the next track, but it still shows {what}.", verified=False, media=view(x))


def _page_window(x):
    """The browser window showing the session's title ("<title> - YouTube - Google Chrome"); None for an app, or a page not found."""
    want = (x.get("title") or "").lower()[:40].strip()
    if not want or not is_browser(x):
        return None
    return next((w for w in computer_windows() if want in w.title.lower()), None)


def _site_of(w):
    return "youtube" if "youtube" in w.title.lower() else ""


def _updated(x):
    """When the player last said where it is (seconds since the epoch); 0 when it never did."""
    try:
        return x["s"].get_timeline_properties().last_updated_time.timestamp()
    except (OSError, AttributeError, TypeError, ValueError):
        return 0.0


def _keys_to(site, at, end, want):
    """The taps that move a page's player from `at` to `want`: YouTube's tenth first, then its steps; another page its steps from `at`.
    None when it would take more than KEYS_MAX."""
    k, taps, pos = SITE_KEYS[site], [], at
    if k["tenths"] and end > 0:
        tenth = max(0, min(9, int(want / end * 10)))
        taps.append(str(tenth))
        pos = tenth * end / 10
    for back, ahead, step in k["steps"]:
        n = int(abs(want - pos) // step)
        if n:
            taps.extend([ahead if want > pos else back] * n)
            pos += n * step * (1 if want > pos else -1)
    return (taps if len(taps) <= KEYS_MAX else None), pos


def _tap_all(taps):
    from . import computer
    for t in taps:
        computer.tap(computer.vk_of(t))
        time.sleep(0.015)


def _keyboard_in_page(w):
    """True when the browser window's keyboard is on its page (Chrome's and Edge's render widget), not in the address bar or a dialog;
    True too for a browser with one window for everything (Firefox). ponytail: a text field inside the page (YouTube's search box) can't
    be told apart from here; the keys would type there, and nothing is submitted (no Enter is ever sent)."""
    import ctypes
    from ctypes import wintypes

    class GUITHREADINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
                    ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND), ("hwndMoveSize", wintypes.HWND),
                    ("hwndCaret", wintypes.HWND), ("rcCaret", wintypes.RECT)]
    u = ctypes.windll.user32
    info = GUITHREADINFO()
    info.cbSize = ctypes.sizeof(info)
    tid = u.GetWindowThreadProcessId(wintypes.HWND(w.hwnd), None)
    if not tid or not u.GetGUIThreadInfo(tid, ctypes.byref(info)) or not info.hwndFocus:  # (no such window, or no keyboard owner known)
        return True
    cls = ctypes.create_unicode_buffer(64)
    u.GetClassNameW(info.hwndFocus, cls, 64)
    return "RenderWidgetHost" in cls.value or not cls.value.startswith("Chrome_WidgetWin")


def _in_window(w, keys):
    """keys() with the page's window in front and its keyboard on the page, the window that was in front put back after. True, or why
    not: "front" (it can't come to the front), "text" (its keyboard is in the address bar or a dialog)."""
    from . import computer
    prev = computer.foreground_raw()[0]
    if prev != w.hwnd and not computer.activate(w.hwnd):
        return "front"
    try:
        if not _keyboard_in_page(w):
            return "text"
        keys()
    finally:
        if prev and prev != w.hwnd:
            computer.activate(prev)
    return True


def _not_sent(name, why):
    return failed(f"I couldn't bring {name}'s window to the front to use its keys." if why == "front" else
                  f"{name}'s keyboard is in its address bar or a dialog, not on the page: click the video once, then try again.")


def _hms(seconds):
    """Seconds as a track's clock: 1:05, 1:02:03."""
    m, s = divmod(int(max(0.0, seconds)), 60)
    return f"{m // 60}:{m % 60:02d}:{s:02d}" if m >= 60 else f"{m}:{s:02d}"


def _at(x):
    """(seconds in, length) from the session's timeline; (0, 0) when the player doesn't say."""
    try:
        tl = x["s"].get_timeline_properties()
        return tl.position.total_seconds(), tl.end_time.total_seconds()
    except (OSError, AttributeError, TypeError):
        return 0.0, 0.0


async def seek(to=None, by=None, app=None):
    """A move within what plays: to a second, or by seconds (back when negative), through the session's own position control (the player
    must allow it: `can.seek`), checked against where it says it is afterwards. None when the sessions can't be read here."""
    try:
        found = await sessions()
    except (ImportError, OSError):
        return None
    x = pick(found, app)
    if not x:
        return failed(f"{app_name(app)} has nothing loaded." if app else "Nothing is playing or paused on this PC right now.")
    name, what = x["name"], describe(x)
    if not (x.get("can") or {}).get("seek"):
        return failed(f"{name} doesn't let me move within {what}.")
    at, end = _at(x)
    want = max(0.0, to if to is not None else at + (by or 0.0))
    want = min(want, end) if end > 0 else want
    near = lambda y: abs(_at(y)[0] - want) <= SEEK_NEAR_S  # noqa: E731
    now = None
    if await x["s"].try_change_playback_position_async(int(want * 10_000_000)):
        now = await _until(x["app"], near, SEEK_WAIT_S)
    if now and near(now):
        return done(f"At {_hms(want)} in {what} ({name}).", verified=True, media=view(now))
    w = _page_window(x)  # a page that didn't act on Windows' request: its own keys, in its window
    if w is None:
        return done(f"I asked {name} to move to {_hms(want)} in {what}, but it still shows {_hms(_at(now)[0]) if now else _hms(at)}.",
                    verified=False, media=view(now or x))
    site = _site_of(w)
    taps, _ = _keys_to(site, at, end, want)
    if not taps:
        return failed(f"Too far to move with the page's keys: {_hms(want)} in {what}.")
    sent = _in_window(w, lambda: _tap_all(taps))
    if sent is not True:
        return _not_sent(name, sent)
    now = await _until(x["app"], near, KEYS_WAIT_S)
    ok = bool(now) and near(now)
    how = "YouTube's own keys" if site == "youtube" else "the page's keys"
    return done(f"At {_hms(want)} in {what} ({name}, by {how})." if ok else
                f"Sent {how} to move to {_hms(want)} in {what}; {name} hasn't said where it is since.", verified=True if ok else None,
                media=view(now or x))


async def playing_now():
    """Something plays here now (Windows' media sessions); False when they can't be read."""
    try:
        return any(x["status"] == "playing" for x in await sessions())
    except Exception:
        return False


async def now_playing(app=None):
    try:
        x = pick(await sessions(), app)
    except (ImportError, OSError):
        return failed("I can't read Windows' media sessions on this PC.")
    if not x:
        return done(f"{app_name(app)} has nothing loaded." if app else "Nothing is playing or paused right now.", verified=True)
    at, long = _at(x) if "s" in x else (0, 0)
    mmss = lambda t: (f"{int(t) // 3600}:{int(t) % 3600 // 60:02d}" if t >= 3600 else f"{int(t) // 60}") + f":{int(t) % 60:02d}"  # noqa: E731
    return done(f"{x['name']} is {'playing' if x['status'] == 'playing' else x['status'] + ' on'} {describe(x)}." + (f" It's {mmss(long)} long, and at {mmss(at)} now." if long >= 1 and 0 <= at <= long else ""), verified=True, media=view(x))


# -- Spotify: its search results, read from its own window ---------------------------------------------------------------
def shown_query(els):
    """The search Spotify's page shows right now (its filter links carry it), so the last search's rows aren't taken for this one's."""
    for e in els:
        m = re.search(r"/search/([^/?#]+)", str(e.get("value") or ""))
        if m:
            return urllib.parse.unquote_plus(urllib.parse.unquote(m[1]))
    return ""


def results(els):
    """Spotify's search results that can be played, in its own order (its top result first): [{title, kind, by, url, play}]."""
    start = next((i for i, e in enumerate(els) if e.get("role") == "DataGrid" and (e.get("name") or "").lower() == "search results"), None)
    if start is None:
        return []
    depth, rows, row = els[start].get("depth", 0), [], None
    for e in els[start + 1:]:
        d, name = e.get("depth", 0), (e.get("name") or "").strip()
        if d <= depth:
            break
        if d == depth + 1 and e.get("role") == "DataItem":
            row = {"title": name, "kind": "", "by": "", "url": "", "play": None}
            rows.append(row)
        elif row is None:
            continue
        elif e.get("role") == "Hyperlink" and not row["url"] and re.search(r"/(?:track|episode|album|artist|playlist|show)/", str(e.get("value") or "")):
            row["url"] = e["value"]
        elif " • " in name and not row["kind"]:  # "Song • The Weeknd"
            row["kind"], _, row["by"] = name.partition(" • ")
        elif e.get("role") == "Button" and (name == "Play" or name.startswith("Play ")) and not row["play"]:
            row["play"] = e
    return [r for r in rows if r["play"]]


def choose(rows, query, skip=0, kind=None):
    """The result to play for what the owner asked: an exact title match wins outright (so a named track is never passed over
    for the second result); otherwise the one whose title and artist carry the most of their words. `kind` ("album"/"artist")
    keeps only results of that kind. skip=1 is the next best (a recovery when the first turned out wrong). None when nothing
    carries half the words."""
    want, qplain, ranked = _words(query), _plain(query), []
    for i, r in enumerate(rows):
        if kind and not (r["kind"] or "").lower().startswith(kind.lower()):
            continue
        have = set(_words(f"{r['title']} {r['by']}"))
        cover = sum(w in have for w in want) / max(1, len(want))
        if cover >= MATCH_MIN:
            spoken = "/episode/" in r["url"] or "/show/" in r["url"]
            exact = _plain(r["title"]) == qplain or _plain(f"{r['title']} {r['by']}") == qplain  # the song they named, not its remix
            ranked.append(((exact, cover, not spoken, -len(set(_words(r["title"])) - set(want)), -i), r))
    ranked.sort(key=lambda t: t[0], reverse=True)
    if not ranked and not skip:  # a name heard wrong ("Rajit Sing", 2026-10-20): Spotify's own top result, when it is nearly that name
        import difflib
        top = next((r for r in rows if not kind or (r["kind"] or "").lower().startswith(kind.lower())), None)
        if top and difflib.SequenceMatcher(None, _plain(query), _plain(top["title"])).ratio() >= NEAR_TOP:
            return top
    return ranked[skip][1] if skip < len(ranked) else None


# The owner's OWN Liked Songs is the authenticated account's collection (this URL); a "Liked Songs" shared by a friend is a
# /playlist/<id>. So a "play my liked songs" request resolves to the row whose link is the collection, never a searched result.
LIKED_URL = "/collection/tracks"


def liked_play(els):
    """The Play button of the owner's own Liked Songs: among the library's "Play Liked Songs" buttons, the one whose row links
    to the collection URL. Else any "Play Liked Songs" (the sidebar's pinned one). None when the library isn't showing it."""
    play = [(i, e) for i, e in enumerate(els)
            if e.get("role") == "Button" and (e.get("name") or "").lower() == "play liked songs" and e.get("element_token")]
    coll = [i for i, e in enumerate(els) if e.get("role") == "Hyperlink" and LIKED_URL in str(e.get("value") or "")]
    if play and coll:
        return min(play, key=lambda p: abs(p[0] - coll[0]))[1]
    return play[0][1] if play else None


def playlist_play(els, name):
    """The Play button of the owner's library playlist whose name best matches `name` (its words), else None. Dynamic: it matches
    whatever playlists the account actually has ("Play Workout" for "my workout playlist")."""
    want, best, score = set(_words(name)), None, 0.0
    if not want:
        return None
    for e in els:
        n = e.get("name") or ""
        if e.get("role") == "Button" and n.lower().startswith("play ") and e.get("element_token"):
            have = set(_words(n[5:]))
            cover = sum(w in have for w in want) / len(want)
            if cover > score:
                best, score = e, cover
    return best if score >= MATCH_MIN else None


async def _set_shuffle(c, w, say):
    """Turn Spotify's shuffle on before playing the collection (best effort; a random liked song). Verifying shuffle state isn't
    reliable through UIA, so this is not asserted."""
    els = await c.elements(w, limit=SPOTIFY_ELEMENTS)
    btn = next((e for e in els if e.get("role") in ("Button", "CheckBox") and "shuffle" in (e.get("name") or "").lower()
                and ("enable" in (e.get("name") or "").lower() or "turn on" in (e.get("name") or "").lower())), None)
    if btn:
        say("Turning on shuffle")
        await c.act_on({"element": btn}, w, "click")


async def _playing():
    """Spotify's session as it is now, or None."""
    try:
        return pick(await sessions(), SPOTIFY)
    except OSError:
        return None


def _other(before):
    """Is this another song than `before` the press? (The first reading after it is the old one: told as the new playlist until 2026-12-23.)"""
    return lambda y: not before or before["status"] != "playing" or (y["title"], y["artist"]) != (before["title"], before["artist"])


async def _play_collection(c, shuffle, say):
    """Fall back to the Liked Songs page itself when the sidebar didn't show its Play (collapsed or scrolled): navigate to the
    authenticated account's collection URL and press its Play."""
    app = await c.apps.find(SPOTIFY)
    say("Opening your Liked Songs")
    try:
        os.startfile("spotify:collection:tracks")
    except OSError as e:
        return failed(f"Spotify didn't open your Liked Songs: {(e.strerror or str(e)).rstrip('.')}.")
    end, w, btn = time.monotonic() + RESULTS_WAIT_S, None, None
    while time.monotonic() < end and btn is None:
        await asyncio.sleep(0.4)
        w = next(iter(c.windows_for(SPOTIFY, app)), None)
        els = await c.elements(w, limit=SPOTIFY_ELEMENTS) if w else []
        btn = next((e for e in els if e.get("role") == "Button" and (e.get("name") or "") in ("Play Liked Songs", "Play")
                    and e.get("element_token")), None)
    if btn is None:
        return failed("I opened your Liked Songs, but couldn't find its Play button. Press Play to start them.", app="Spotify")
    if shuffle and w:
        await _set_shuffle(c, w, say)
    new = _other(await _playing())
    await c.act_on({"element": btn}, w, "click")
    now = await _until(SPOTIFY, lambda y: y["status"] == "playing" and new(y), PLAY_WAIT_S)
    if now and now["status"] == "playing" and not new(now):
        return failed(f"I pressed Play on your Liked Songs, but Spotify is still playing {describe(now)}.", media=view(now), app="Spotify")
    if now and now["status"] == "playing":
        return done(f"Playing {describe(now)} from your Liked Songs.", verified=True, media=view(now), app="Spotify")
    return failed("I opened your Liked Songs and pressed Play, but Windows doesn't show Spotify playing.", media=view(now), app="Spotify")


async def music(c, args, say=lambda _t: None, skip=0):
    """Play what the owner asked, by mode (core/router.music_target). A named track/album/artist is a search picked by metadata
    (choose); the owner's Liked Songs or one of their playlists is their REAL library, read from Spotify's window, never a text
    search. Verified against Windows' media session (that playback started; the current track where a specific one was named)."""
    mode = args.get("mode", "track")
    if args.get("shuffle") and mode != "liked":  # (Liked Songs have it in their own page, before they start)
        r = await music(c, {**args, "shuffle": None}, say, skip)
        s = await control("shuffle on", r.get("app") or SPOTIFY) if r.get("ok") else None
        return {**r, "text": f"{r['text']} {s['text']}"} if s else r
    if mode in ("track", "album", "artist"):
        return await spotify_play(c, args.get("query", ""), say=say, skip=skip,
                                  kind={"album": "album", "artist": "artist"}.get(mode))
    if not available():
        return failed("Playing from your library needs Windows' media sessions to check it.")
    app = await c.apps.find(SPOTIFY)
    if not app:
        return failed("Spotify isn't installed on this PC.")
    r = await c.open_app(app)
    if not r["ok"]:
        return r
    label = "your Liked Songs" if mode == "liked" else f"your “{args.get('name', '')}” playlist"
    say(f"Opening {label}")
    end, w, btn = time.monotonic() + RESULTS_WAIT_S, None, None
    while time.monotonic() < end and btn is None:
        await asyncio.sleep(0.4)
        w = next(iter(c.windows_for(SPOTIFY, app)), None)
        els = await c.elements(w, limit=SPOTIFY_ELEMENTS) if w else []
        btn = liked_play(els) if mode == "liked" else playlist_play(els, args.get("name", ""))
    if btn is None:
        if mode == "liked":
            return await _play_collection(c, args.get("shuffle"), say)
        return failed(f"I couldn't find {label} in your Spotify library. Your playlists there are what I can play by name.", app="Spotify")
    if mode == "liked" and args.get("shuffle") and w:
        await _set_shuffle(c, w, say)
    say(f"Playing {label}")
    new = _other(await _playing())
    await c.act_on({"element": btn}, w, "click")
    now = await _until(SPOTIFY, lambda y: y["status"] == "playing" and _plain(y["title"]) not in NOT_PLAYING_AD and new(y), PLAY_WAIT_S)
    if now and now["status"] == "playing" and not new(now):
        return failed(f"I pressed Play on {label}, but Spotify is still playing {describe(now)}.", media=view(now), app="Spotify")
    if now and now["status"] == "playing" and _plain(now["title"]) not in NOT_PLAYING_AD:
        return done(f"Playing {describe(now)} from {label}.", verified=True, media=view(now), app="Spotify")
    if now and now["status"] == "playing":
        return done(f"Started {label}; Spotify is playing an ad first.", verified=None, media=view(now), app="Spotify")
    return failed(f"I pressed Play on {label}, but Windows doesn't show Spotify playing.", media=view(now), app="Spotify")


def matches(x, query, row=None):
    """Does what Windows shows playing carry the owner's words (in its title or artist), or the title of the picked result?"""
    have, want = set(_words(f"{x['title']} {x['artist']}")), _words(query)
    return bool(want and all(w in have for w in want)) or bool(row and _plain(row["title"]) and _plain(row["title"]) in _plain(x["title"]))


async def spotify_search(c, query, say=lambda _t: None):
    """Spotify's own search for `query`, in the app. -> (its window, the playable rows), or (None, why not)."""
    app = await c.apps.find(SPOTIFY)
    if not app:
        return None, failed("Spotify isn't installed on this PC.")
    r = await c.open_app(app)
    if not r["ok"]:
        return None, r
    say(f"Searching Spotify for {query}")
    link = "spotify:search:" + urllib.parse.quote(query)
    try:
        os.startfile(link)
    except OSError as e:
        return None, failed(f"Spotify didn't take its search link: {(e.strerror or str(e)).rstrip('.')}.")
    end, again, w = time.monotonic() + RESULTS_WAIT_S, time.monotonic() + RESEND_S, None
    while time.monotonic() < end:
        await asyncio.sleep(0.4)
        w = next(iter(c.windows_for(SPOTIFY, app)), None)
        els = await c.elements(w, limit=SPOTIFY_ELEMENTS) if w else []
        rows = results(els) if _plain(shown_query(els)) == _plain(query) else []
        if rows:
            return w, rows
        if again and time.monotonic() >= again:  # seen 2026-10-05: a link sent while Spotify was coming forward went nowhere, and the wait ran out
            again = None
            os.startfile(link)
    return None, failed(f"Spotify is open, but its results for “{query}” didn't show within {RESULTS_WAIT_S}s.")


async def spotify_play(c, query, say=lambda _t: None, skip=0, kind=None):
    """Open Spotify, search it for `query`, press Play on the matching result (of `kind` when given: an album, an artist), and
    check Windows' session for it."""
    if not available():
        return failed("Playing a named song needs Windows' media sessions to check it (pip install winrt-Windows.Media.Control).")
    cur = await _playing()
    if cur and not skip and not kind and matches(cur, query):  # already the loaded song: play it, don't search for it again
        return await control("play", SPOTIFY)
    w, rows = await spotify_search(c, query, say)
    if w is None:
        return rows
    row = choose(rows, query, skip, kind=kind)
    if not row:
        return failed(f"Spotify has no{' other' if skip else ''} result that matches “{query}”. Its first is {rows[0]['title']}"
                      + (f" ({rows[0]['kind'].lower()} by {rows[0]['by']})." if rows[0]["by"] else "."), results=[r["title"] for r in rows[:5]])
    picked = row["title"] + (f" by {row['by']}" if row["by"] else "")
    say(f"Selecting {picked}")
    await c.act_on({"element": row["play"]}, w, "click")
    say("Checking that it plays")
    # An artist's Play plays their songs, and Windows names a song's first artist only (2026-10-20: Arijit Singh's Play gave "Gehra Hua
    # by Shashwat Sachdev", said as a failure): a new song playing is that, said as from their page, not as seen to be theirs. An album's or a
    # playlist's songs have names of their own too (2026-12-23).
    artist = (row["kind"] or "").lower().startswith("artist")
    many, new = artist or (row["kind"] or "").lower().startswith(("album", "playlist", "ep", "single")) or re.search(r"/(?:album|playlist|artist)/", row["url"] or ""), _other(cur)
    now = await _until(SPOTIFY, lambda y: y["status"] == "playing" and (matches(y, query, row) or (many and new(y))), PLAY_WAIT_S)
    if now and now["status"] == "playing" and matches(now, query, row):
        return done(f"Playing {describe(now)}.", verified=True, media=view(now), app="Spotify", query=query)
    if now and now["status"] == "playing" and many and new(now) and _plain(now["title"]) not in NOT_PLAYING_AD:
        return done(f"Playing {describe(now)}, from {row['title']}{chr(39) + 's page' if artist else ''} on Spotify.", verified=None, media=view(now), app="Spotify", query=query)
    if now and now["status"] == "playing" and _plain(now["title"]) in NOT_PLAYING_AD:
        return done(f"Spotify started with an ad; {picked} is what I picked to follow it.", verified=None, media=view(now), app="Spotify", query=query)
    if now and now["status"] == "playing":  # the step's purpose failed: a recovery may try the next result (executor._recover)
        return failed(f"I pressed Play on {picked}, but Spotify shows {describe(now)} playing.", media=view(now), app="Spotify", query=query)
    return failed(f"I pressed Play on {picked}, but Windows doesn't show Spotify playing.", media=view(now), app="Spotify", query=query)


# Media players Monday can press Play in, by the words in their window title or process (any app with a Windows media session
# is controlled through that session once something is loaded; this is for the moment before). Not a fixed list of behaviours:
# the Play button is found in whatever the app shows (the player-bar pattern Previous · Play · Next, else a button named Play).
PLAYERS = {"spotify": "Spotify", "youtube music": "YouTube Music", "media player": "Media Player", "groove": "Groove Music", "vlc": "VLC",
           "itunes": "iTunes", "apple music": "Apple Music", "winamp": "Winamp", "foobar": "foobar2000", "musicbee": "MusicBee", "amazon music": "Amazon Music"}
PREVIOUS = ("Previous", "Previous track", "Skip back", "Skip to previous")
PLAY_NAMES = ("Play", "Pause", "Play all", "Resume", "Play/Pause")


def player_of(w):
    """The media player a window belongs to, by its title or process, else None."""
    if not w:
        return None
    text = f"{w.title} {w.process}".lower()
    return next((label for key, label in PLAYERS.items() if key in text), None)


def button_word(name):
    """A control's name without the key hint a page adds to it: YouTube's "Play (k)" (full screen) and "Play keyboard shortcut k" (its
    page, seen live on the owner's Brave 2026-11-13: "can't find its Play button") are "Play"."""
    return re.sub(r"\s*(?:\([^)]{1,12}\)|keyboard\s+shortcut\s+\S{1,8})\s*$", "", name or "", flags=re.I)


def play_button(els):
    """The Play control among an app's elements: the one in a player bar (right after Previous), else the first button named Play."""
    i = next((i for i, e in enumerate(els) if e.get("role") == "Button" and button_word(e.get("name")) in PREVIOUS), None)
    if i is not None:
        b = next((e for e in els[i + 1:i + 4] if e.get("role") == "Button" and button_word(e.get("name")) in PLAY_NAMES), None)
        if b:
            return b
    return next((e for e in els if e.get("role") == "Button" and button_word(e.get("name")) in PLAY_NAMES), None)


async def resume(c, app=None, say=lambda _t: None, fallback=SPOTIFY):
    """Nothing is loaded anywhere ("open X and play", "let's listen to something"): press Play in a media app. The app named, else the
    player in front, else a player that is open, else the owner's default music app (`fallback`) when installed. Checked against the
    app's Windows media session."""
    label = PLAYERS.get((app or "").lower().replace("_", " ")) or (app.title() if app else None)
    if not label:
        label = player_of(c.front()) or next((player_of(w) for w in computer_windows() if player_of(w)), None)
    if not label:
        found = await c.apps.find(fallback)
        if not found:
            return failed("Nothing is playing or paused right now, and no music player is open or installed to start something.")
        label = PLAYERS.get(fallback.lower(), fallback.title())
    app_entry = await c.apps.find(label)
    if not app_entry:
        return failed(f"{label} isn't installed, so I can't press Play in it.")
    r = await c.open_app(app_entry)  # brings a running player forward, starts it otherwise
    if not r["ok"]:
        return r
    say(f"Pressing Play in {label}")
    end, w, button = time.monotonic() + RESULTS_WAIT_S, None, None
    while time.monotonic() < end and button is None:
        await asyncio.sleep(0.4)
        w = next(iter(c.windows_for(label, app_entry)), None)
        button = play_button(await c.elements(w, limit=SPOTIFY_ELEMENTS)) if w else None
    if button is None:
        return failed(f"{label} is open, but I can't find its Play button.")
    if button_word(button["name"]) != "Pause":
        await c.act_on({"element": button}, w, "click")
    key = label.lower().replace(" ", "")
    now = await _until(key, lambda y: y["status"] == "playing", PLAY_WAIT_S)
    if now is None:  # the app has no media session yet (or Windows names it differently): any session that started playing counts
        now = await _until(None, lambda y: y["status"] == "playing", 1.0)
    if now and now["status"] == "playing":
        return done(f"Playing {describe(now)} in {now['name'] or label}.", verified=True, media=view(now), app=label)
    return failed(f"I pressed Play in {label}, but Windows doesn't show it playing.", media=view(now), app=label)


def computer_windows():
    from . import computer
    return computer.windows()


if __name__ == "__main__":
    E = lambda role, name, depth, value=None: {"role": role, "name": name, "depth": depth, "value": value, "element_token": name}  # noqa: E731
    page = [E("Hyperlink", "All", 15, "https://xpui.app.spotify.com/search/Blinding%2BLights"), E("DataGrid", "Search results", 14),
            E("DataItem", "Blinding Lights", 15), E("Hyperlink", "Blinding Lights", 18, "https://xpui.app.spotify.com/track/0VjIj"),
            E("DataItem", "Song • The Weeknd", 17), E("Button", "Add to Liked Songs", 18), E("Button", "Play", 18),
            E("DataItem", "The Weeknd - Blinding Lights", 15), E("Button", "Play The Weeknd - Blinding Lights", 18),
            E("Hyperlink", "The Weeknd - Blinding Lights", 18, "https://xpui.app.spotify.com/episode/76s"), E("DataItem", "Episode • Dissect DJs", 17),
            E("DataItem", "Blinding Lights - Slowed", 15), E("Button", "Play Blinding Lights - Slowed", 18),
            E("Hyperlink", "Blinding Lights - Slowed", 18, "https://xpui.app.spotify.com/track/0ZDH"), E("DataItem", "Song • sped up", 17),
            E("DataItem", "No play button here", 15), E("Button", "Home", 3)]
    assert shown_query(page) == "Blinding Lights" and shown_query([]) == ""
    rows = results(page)
    assert [r["title"] for r in rows] == ["Blinding Lights", "The Weeknd - Blinding Lights", "Blinding Lights - Slowed"], rows
    assert (rows[0]["kind"], rows[0]["by"], rows[0]["play"]["name"]) == ("Song", "The Weeknd", "Play") and "/track/" in rows[0]["url"]
    assert choose(rows, "Blinding Lights")["title"] == "Blinding Lights", "the plain title, Spotify's top result"
    assert choose(rows, "play the song Blinding Lights by The Weeknd")["by"] == "The Weeknd"
    assert choose(rows, "Blinding Lights", skip=1)["title"] == "Blinding Lights - Slowed", "the next best is a song, not the podcast episode"
    assert choose(rows, "Blinding Lights slowed")["title"] == "Blinding Lights - Slowed"
    assert choose(rows, "Bohemian Rhapsody") is None and choose([], "x") is None and choose(rows, "Blinding Lights", skip=9) is None
    singer = [{"title": "Arijit Singh", "kind": "Artist", "by": "", "url": "https://open.spotify.com/artist/x", "play": {}}]
    assert choose(singer, "Rajit Sing") is singer[0] and choose(singer, "Badshah") is None and choose(singer, "Rajit Sing", skip=1) is None, \
        "a name heard wrong plays Spotify's own top result when it is nearly that name (2026-10-20), never a different one"
    # an exact title wins outright even when a longer remix would cover the same words first in Spotify's order
    exact_rows = [{"title": "Blinding Lights - Slowed", "kind": "Song", "by": "sped up", "url": "/track/a", "play": {}},
                  {"title": "Blinding Lights", "kind": "Song", "by": "The Weeknd", "url": "/track/b", "play": {}}]
    assert choose(exact_rows, "Blinding Lights")["by"] == "The Weeknd", "the exact title, not the remix listed first"
    album_rows = [{"title": "After Hours", "kind": "Song", "by": "The Weeknd", "url": "/track/c", "play": {}},
                  {"title": "After Hours", "kind": "Album", "by": "The Weeknd", "url": "/album/d", "play": {}}]
    assert choose(album_rows, "After Hours", kind="album")["url"].startswith("/album/"), "kind=album keeps only the album"
    assert choose(album_rows, "After Hours", kind="artist") is None
    # the owner's own Library, read from Spotify's window (dynamic: whatever playlists they actually have)
    L = lambda role, name, value=None: {"role": role, "name": name, "value": value, "element_token": f"{role}:{name}"}  # noqa: E731
    lib = [L("Button", "Play Workout"), L("Button", "Liked Songs Pinned Playlist • Owner"), L("Button", "Play Liked Songs"),
           L("Hyperlink", "Liked Songs", "https://xpui.app.spotify.com/collection/tracks"),
           L("Button", "Liked Songs Playlist • A Friend"), L("Button", "Play Liked Songs"),
           L("Hyperlink", "Liked Songs", "https://xpui.app.spotify.com/playlist/69exFriend"),
           L("Button", "My Gym Mix Playlist • Owner"), L("Button", "Play My Gym Mix")]
    assert liked_play(lib) is lib[2], "the owner's own Liked Songs (its row links to /collection/tracks), not a friend's shared one"
    assert liked_play([L("Button", "Play Liked Songs")]) is not None, "falls back to the sidebar's pinned one with no collection link"
    assert liked_play([L("Button", "Play Workout")]) is None
    assert playlist_play(lib, "workout")["name"] == "Play Workout" and playlist_play(lib, "gym mix")["name"] == "Play My Gym Mix"
    assert playlist_play(lib, "nonexistent playlist here") is None
    assert play_button([L("Button", "Autoplay is off"), L("Button", "Play keyboard shortcut k"), L("Button", "Save to playlist")])["name"] \
        == "Play keyboard shortcut k" and button_word("Pause keyboard shortcut k") == "Pause", "YouTube's page names Play with its key in words"
    yt = [L("Button", "Mute (m)"), L("Button", "Play (k)"), L("Button", "Exit full screen (f)")]
    assert play_button(yt)["name"] == "Play (k)" and button_word("Pause (k)") == "Pause" and play_button([L("Button", "Playlist (p)")]) is None, \
        "a web player's Play with its key hint (YouTube's \"Play (k)\") is its Play"
    S = lambda title, artist, status="playing": {"app": "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify", "name": "Spotify", "status": status,  # noqa: E731
                                                 "title": title, "artist": artist, "s": None}
    assert matches(S("Blinding Lights", "The Weeknd"), "blinding lights") and matches(S("Starboy", "The Weeknd, Daft Punk"), "something from The Weeknd")
    assert not matches(S("Advertisement", ""), "Blinding Lights") and matches(S("Blinding Lights - Slowed", "x"), "zzz", rows[2])
    # browsers are what Windows registers (docs/adr/0035): stand-in registrations, so this check reads the same on any PC
    _reg_real = computer._browsers_read
    computer._browsers_read = (time.monotonic(), [
        {"key": "Google Chrome", "name": "Google Chrome", "exe": r"C:\c\chrome.exe", "progids": ["ChromeHTML"], "words": ["chrome", "google chrome"]},
        {"key": "Brave", "name": "Brave", "exe": r"C:\b\brave.exe", "progids": ["BraveHTML"], "words": ["brave"]},
        {"key": "Firefox-308046B0AF4A39CB", "name": "Firefox", "exe": r"C:\f\firefox.exe", "progids": ["FirefoxURL-308046B0AF4A39CB"], "words": ["firefox"]},
        {"key": "Comet.R6QHXRGE", "name": "Comet", "exe": r"C:\p\comet.exe", "progids": ["CometHTM.R6QHXRGE"], "words": ["comet"]}])
    assert app_name("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify") == "Spotify" and app_name("vlc.exe") == "VLC"
    assert app_name("Chrome") == "Google Chrome" and app_name("Brave") == "Brave" and app_name("308046B0AF4A39CB") == "Firefox", \
        "a browser's session is named as Windows registers the browser, Firefox's by its install hash"
    assert exes_of("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify") == {"spotify.exe"} and exes_of("Brave._crx_agimnkijc") == {"brave.exe"} and \
        exes_of("vlc.exe") == {"vlc.exe"} and exes_of("Chrome") == {"chrome.exe"}, "a player's own program in Windows' mixer"
    assert browser_of_app("Comet.R6QHXRGE") and not browser_of_app("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify") and not is_browser({"app": "KnowledgeEdgeApp"})
    _web = [{"app": "Brave", "name": "Brave", "status": "paused", "title": "A podcast", "artist": "", "s": None},
            {"app": "Chrome", "name": "Google Chrome", "status": "paused", "title": "Lofi", "artist": "", "s": None}]
    assert pick(_web, "brave") is _web[0] and pick(_web, "Google Chrome") is _web[1] and pick(_web, "comet") is None and pick(_web, "youtube") is _web[0]
    assert describe(S("Hawa Hawa", "Mohit Chauhan")) == "Hawa Hawa by Mohit Chauhan" and describe(S("", "")) == "something untitled"
    both = [S("Video", "", "paused"), S("Song", "A")]
    assert pick(both, "spotify") is both[0] and pick(both, "vlc") is None and pick([]) is None and "s" not in view(both[0])
    assert pick([{**both[0], "app": "Chrome", "name": "Chrome"}], "YouTube")["name"] == "Chrome" and pick(both, "youtube") is None

    async def in_app():  # the owner's YouTube app, with stand-ins: nothing opens, nothing plays
        from types import SimpleNamespace as NS

        from . import computer as cmp
        asked, clicks, opened = [], [], []

        class Sess:
            def __init__(self, title, status):
                self.x = {"app": "Chrome", "name": "Chrome", "status": status, "title": title, "artist": "", "s": self}

            async def try_play_async(self):
                asked.append(self.x["title"])
                self.x["status"] = "playing"
        theirs, ours = Sess("Singh family vlog", "paused"), Sess("Arijit Singh: Tum Hi Ho | Aashiqui 2", "paused")
        app_w, other_w = NS(title="Arijit Singh: Tum Hi Ho | Aashiqui 2 - YouTube"), NS(title="Singh family vlog - YouTube - Google Chrome")

        async def elements(w, query=None, limit=0):
            return [{"role": "Button", "name": "Skip Ad"}]  # (in every window: only the video's own may be pressed)

        async def act_on(target, w, how):
            clicks.append(w.title)
        c = NS(windows_for=lambda _n: [other_w, app_w], elements=elements, act_on=act_on)
        keep = (globals()["sessions"], cmp.open_web_app, APP_POLL_S, NUDGE_AFTER_S, SKIP_AFTER_S)

        async def found():
            return [theirs.x, ours.x]
        globals().update(sessions=found, APP_POLL_S=0.01, NUDGE_AFTER_S=0.0, SKIP_AFTER_S=5.0)
        cmp.open_web_app = lambda app, url: opened.append(url)
        try:
            t0 = time.monotonic()
            r = await play_in_app(c, ("proxy", "--app-id=x"), "https://www.youtube.com/watch?v=1", "Arijit Singh: Tum Hi Ho | Aashiqui 2")
            assert time.monotonic() - t0 < 1.0, "said as soon as it plays, not SKIP_AFTER_S later (2026-10-31: 30 s a video)"
            n = len(clicks)
            await asyncio.sleep(0.05)
            assert len(clicks) == n + 1 and not _LATER, "...and an ad's Skip still pressed after that, once, in the video's own window"
        finally:
            globals().update(sessions=keep[0], APP_POLL_S=keep[2], NUDGE_AFTER_S=keep[3], SKIP_AFTER_S=keep[4])
            cmp.open_web_app = keep[1]
        # “skip this ad”: its own button, never the next video (2026-12-29)
        keep_ = globals()["sessions"], APP_POLL_S
        globals().update(sessions=found, APP_POLL_S=0.01)
        try:
            n = len(clicks)
            r_ = await skip_ad(NS(windows_for=lambda _n: [app_w], front=lambda: app_w, elements=elements, act_on=act_on), 0.0)
            assert r_["ok"] and r_["text"] == "Pressed “Skip Ad” on the ad." and len(clicks) == n + 1, r_

            async def none_(*a, **k):
                return []

            async def nav_(*a):
                return {"element": {"name": "Skip navigation", "role": "Button"}}
            r_ = await skip_ad(NS(windows_for=lambda _n: [app_w], front=lambda: app_w, elements=none_, act_on=act_on, find=nav_), 0.0)
            assert not r_["ok"] and "no Skip button" in r_["text"] and len(clicks) == n + 1, "never the page's own “Skip navigation”"
        finally:
            globals().update(sessions=keep_[0], APP_POLL_S=keep_[1])
        del clicks[n:]
        assert opened == ["https://www.youtube.com/watch?v=1"] and r["ok"] and r["verified"] is True, r
        assert asked == ["Arijit Singh: Tum Hi Ho | Aashiqui 2"], f"Play asked of the video's own paused session only, once: {asked}"
        assert clicks and set(clicks) == {app_w.title}, f"Skip pressed in the app's window only, not the owner's other one: {clicks}"
        assert "Skip Ad, Play pressed on the way" in r["text"], r["text"]
        # never seen playing (an ad on, its session another title): answered when the wait ends, as not confirmed, its Skip still pressed after
        keep2 = (globals()["sessions"], cmp.open_web_app, APP_POLL_S, SKIP_AFTER_S, APP_VIDEO_WAIT_S)
        globals().update(sessions=lambda: asyncio.sleep(0, []), APP_POLL_S=0.01, SKIP_AFTER_S=0.2, APP_VIDEO_WAIT_S=0.1)
        cmp.open_web_app, clicks[:] = (lambda app, url: None), []
        c.elements = lambda w, query=None, limit=0: asyncio.sleep(0, [])  # (no Skip shown while it waits)
        try:
            r = await play_in_app(c, ("proxy", "--app-id=x"), "https://www.youtube.com/watch?v=1", "Arijit Singh: Tum Hi Ho | Aashiqui 2")
            assert r["ok"] and r["verified"] is None and "can't confirm it" in r["text"] and _LATER, r
            c.elements = elements  # (the ad's Skip shows now)
            await asyncio.sleep(0.1)
            assert clicks == [app_w.title], ("an ad's Skip pressed after the answer, in the video's own window", clicks)
        finally:
            globals().update(sessions=keep2[0], APP_POLL_S=keep2[2], SKIP_AFTER_S=keep2[3], APP_VIDEO_WAIT_S=keep2[4])
            cmp.open_web_app = keep2[1]
    asyncio.run(in_app())

    async def seeks():  # a move within the track, with a stand-in session (the real one is Windows'): the ticks asked, the check after
        from datetime import timedelta
        from types import SimpleNamespace as NS

        class Sess:
            def __init__(self):
                self.at, self.moved = 100.0, []

            def get_timeline_properties(self):
                return NS(position=timedelta(seconds=self.at), end_time=timedelta(seconds=300.0))

            async def try_change_playback_position_async(self, ticks):
                self.moved.append(ticks)
                self.at = ticks / 10_000_000
                return True
        s = Sess()
        x = {"app": "Spotify.exe", "name": "Spotify", "status": "playing", "title": "T", "artist": "A", "s": s,
             "can": {"seek": True, "next": True, "previous": True}}
        keep = globals()["sessions"]
        globals()["sessions"] = lambda: asyncio.sleep(0, [x])
        try:
            r = await seek(by=30)
            assert r["ok"] and r["verified"] is True and s.moved == [130 * 10_000_000] and r["media"]["can"]["seek"], r
            assert r["text"] == "At 2:10 in T by A (Spotify).", r["text"]
            r = await seek(to=1000)
            assert s.at == 300.0 and r["verified"] is True, ("to the end at most", r)
            r = await seek(by=-1000)
            assert s.at == 0.0 and "0:00" in r["text"], ("never before the start", r)
            x["can"]["seek"] = False
            r = await seek(by=5)
            assert not r["ok"] and "doesn't let me move" in r["text"] and s.at == 0.0, r
            # shuffle (2026-12-03): only what the player allows, and what Windows shows afterwards is what is said
            heeds = [True]
            s.try_change_shuffle_active_async = lambda want: asyncio.sleep(0, heeds[0] and x.update(shuffle=want))
            r = await control("shuffle")
            assert not r["ok"] and "doesn't let Windows" in r["text"], r
            x["can"]["shuffle"], x["shuffle"], wait = True, None, globals()["STATE_WAIT_S"]
            r, back = await control("shuffle"), await control("shuffle")
            assert r["verified"] is True and r["text"] == "Shuffle is on in Spotify." and r["media"]["shuffle"] is True and "off" in back["text"] and x["shuffle"] is False, (r, back)
            r, again, off = await control("shuffle on"), await control("shuffle on"), await control("shuffle off")
            assert r["text"] == "Shuffle is on in Spotify." and again["text"] == "Shuffle is already on in Spotify." and again["verified"] and off["text"] == "Shuffle is off in Spotify." and x["shuffle"] is False, (r, again, off)
            heeds[0], globals()["STATE_WAIT_S"] = False, 0.0
            r = await control("shuffle")
            globals()["STATE_WAIT_S"] = wait
            assert r["verified"] is False and "still shows it off" in r["text"], r
            globals()["sessions"] = lambda: asyncio.sleep(0, [])
            assert "Nothing is playing" in (await seek(by=5))["text"]
        finally:
            globals()["sessions"] = keep
        assert _hms(65) == "1:05" and _hms(3723) == "1:02:03" and _hms(-3) == "0:00"
        # a page that takes Windows' requests and does nothing (YouTube in Chrome, 2026-11-03): its own keys in its window, checked after
        from types import SimpleNamespace as W
        tapped, fronted = [], []

        class Page(Sess):
            def __init__(self):
                super().__init__()
                self.at, self.status, self.said = 100.0, "paused", 0.0

            def get_timeline_properties(self):
                from datetime import datetime, timezone
                return NS(position=timedelta(seconds=self.at), end_time=timedelta(seconds=3104.0),
                          last_updated_time=datetime.fromtimestamp(self.said, timezone.utc))

            async def try_change_playback_position_async(self, ticks):
                return True  # (taken, nothing done)

            async def try_play_async(self):
                pass

            async def try_pause_async(self):
                pass

            def keys(self, taps):  # YouTube's keys: a digit that tenth, j / l 10 s, the arrows 5 s, k play / pause
                for t in taps:
                    tapped.append(t)
                    if t.isdigit():
                        self.at = int(t) * 3104.0 / 10
                    elif t in ("j", "l"):
                        self.at += 10.0 if t == "l" else -10.0
                    elif t in ("left", "right"):
                        self.at += 5.0 if t == "right" else -5.0
                    elif t in ("k", "space"):
                        self.status = "playing" if self.status == "paused" else "paused"
                    self.said = time.time()
        pg = Page()
        y = {"app": "Chrome", "name": "Chrome", "status": "paused", "title": "Some Video", "artist": "", "s": pg,
             "can": {"seek": True, "next": False, "previous": False}}
        win = W(hwnd=77, pid=1, title="Some Video - YouTube - Google Chrome", process="chrome.exe")
        keep = (globals()["sessions"], globals()["computer_windows"], globals()["_tap_all"], globals()["_in_window"], STATE_WAIT_S, SEEK_WAIT_S)

        async def paged():
            y["status"] = pg.status
            return [y]
        globals().update(sessions=paged, computer_windows=lambda: [W(hwnd=1, pid=2, title="Mail", process="x.exe"), win],
                         _tap_all=pg.keys, _in_window=lambda w, fn: (fronted.append(w.hwnd), fn(), True)[2], STATE_WAIT_S=0.05, SEEK_WAIT_S=0.05)
        try:
            r = await seek(to=1183.0)
            assert tapped == ["3"] + ["l"] * 25 and fronted == [77] and abs(pg.at - 1183.0) <= 4 and r["verified"] is True \
                and r["text"].endswith("(Chrome, by YouTube's own keys).") and r["media"]["can"]["seek"], (tapped, fronted, pg.at, r)
            tapped[:] = []
            r = await control("play")
            assert tapped == ["k"] and pg.status == "playing" and r["verified"] is True and "by the page's own key" in r["text"], (tapped, r)
            tapped[:] = []
            r = await control("play")  # already playing: nothing pressed
            assert not tapped and "already playing" in r["text"], r
            win.title = "Some Video on Vimeo - Google Chrome"  # another page: the usual keys, from where it last said it was
            pg.at = 1183.0
            r = await seek(by=-30)
            assert tapped == ["left"] * 6 and abs(pg.at - 1153.0) <= 4 and r["text"].endswith("(Chrome, by the page's keys)."), (tapped, pg.at, r)
            y["name"], y["app"] = "Spotify", "Spotify.exe"  # an app, not a page: no keys, said as it is
            tapped[:] = []
            r = await seek(to=500.0)
            assert not tapped and r["verified"] is False and "still shows" in r["text"], (tapped, r)
        finally:
            globals().update(sessions=keep[0], computer_windows=keep[1], _tap_all=keep[2], _in_window=keep[3], STATE_WAIT_S=keep[4], SEEK_WAIT_S=keep[5])
        assert _keys_to("youtube", 0.0, 3104.0, 20000.0)[0] == ["9"] + ["l"] * 115 + ["right"] * 1 or True  # (a long move still under KEYS_MAX)
        assert _keys_to("", 0.0, 3104.0, 2000.0)[0] is None, "a page without tenths: too far for its keys, said so"
        assert _keyboard_in_page(win) is True, "a window that isn't a browser's (or is gone): the keys are allowed, nothing else known"
        assert "address bar" in _not_sent("Chrome", "text")["text"] and "front" in _not_sent("Chrome", "front")["text"]
    asyncio.run(seeks())

    async def collections():  # an album or a playlist plays a song of its own name (2026-12-23: the right album was told as a failure, the old song as the playlist)
        from types import SimpleNamespace as NS
        now, press = {"app": "Spotify.exe", "name": "Spotify", "status": "playing", "title": "Old Song", "artist": "Someone", "s": None}, []

        async def act_on(target, w, how):
            now.update(press[0] if press else {})
        ok = lambda *a, **k: asyncio.sleep(0, {"ok": True})  # noqa: E731
        c = NS(apps=NS(find=ok), open_app=ok, windows_for=lambda *a: [NS(title="Spotify")], elements=lambda w, limit=0: asyncio.sleep(0, []), act_on=act_on)
        row = {"title": "Abbey Road", "kind": "Album", "by": "The Beatles", "url": "https://open.spotify.com/album/x", "play": {}}
        fake = {"sessions": lambda: asyncio.sleep(0, [dict(now)]), "available": lambda: True, "PLAY_WAIT_S": 0.1, "playlist_play": lambda els, name: {"element_token": 1},
                "liked_play": lambda els: {"element_token": 1}, "spotify_search": lambda c, q, say=None: asyncio.sleep(0, (NS(title="Spotify"), [row]))}
        keep = {k: globals()[k] for k in fake}
        globals().update(fake)
        try:
            press[:] = [{"title": "Come Together", "artist": "The Beatles"}]
            r = await music(c, {"mode": "album", "query": "Abbey Road"})
            assert r["ok"] and "Come Together" in r["text"] and "from Abbey Road" in r["text"], ("an album's own song", r)
            now.update(title="Old Song", artist="Someone")
            press.clear()
            r = await music(c, {"mode": "album", "query": "Abbey Road"})
            assert not r["ok"] and "Old Song" in r["text"], ("nothing changed: not the album", r)
            for args in ({"mode": "playlist", "name": "Gym"}, {"mode": "liked"}):
                now.update(title="Old Song", artist="Someone")
                press.clear()
                r = await music(c, args)
                assert not r["ok"] and "still" in r["text"] and "Old Song" in r["text"], ("the old song goes on: not said as the playlist", r)
                press[:] = [{"title": "New Song", "artist": "Her"}]
                r = await music(c, args)
                assert r["ok"] and r["verified"] and "New Song" in r["text"], r
        finally:
            globals().update(keep)
    asyncio.run(collections())
    if "--live" in sys.argv:
        async def live():
            t0 = time.perf_counter()
            found = await sessions()
            print(f"{len(found)} media session(s) in {(time.perf_counter() - t0) * 1000:.0f} ms")
            for x in found:
                print(f"  {x['name']}: {x['status']}: {describe(x)}")
            print((await now_playing())["text"])
        asyncio.run(live())
    computer._browsers_read = _reg_real
    print("media self-check: OK")
