"""The phone companion's transport (docs/adr/0009): a second, narrow, authenticated HTTPS listener beside the loopback-only Core.

Core itself keeps binding 127.0.0.1 with its guard and window token untouched. This module serves the Flutter app in E:\\monday\\mobile
on its own port (MONDAY_REMOTE_PORT, default 8790) from inside the same process, only while the owner's setting `remote_access` is on
(Settings → Phone; off by default). It calls the same Monday methods the window uses (command, stop_task, decide_permission, the bus)
and keeps no state of its own but the `devices` table (db migration 12) and, in memory, the live pairing code, the limits and the
streams.

- Transport: HTTPS with a self-signed certificate made once (data/remote/cert.pem + key.pem); the phone pins its SHA-256 fingerprint,
  verified BEFORE it sends anything secret (docs/adr/0033). Across networks ngrok runs as a child only when NGROK_AUTHTOKEN is set (the
  environment or .env) and MONDAY_TUNNEL isn't "0"; without it the companion works on the LAN only, and state() says so in words.
- Pairing (docs/adr/0033, 2026-11-12): the window shows a 12-digit code: a 6-digit secret from `secrets` and a 6-digit check,
  pair_check(secret, fingerprint). The phone learns the certificate on the wire (and GET /remote/identity), recomputes the check from the
  secret typed, and only when it matches sends the secret, over a connection pinned to that certificate. A relay with another certificate
  never sees the secret: it can't make the check without it. The secret: PAIR_CODE_S long, single use, kept only as a hash; PAIR_TRIES
  wrong codes a minute per address, then a PAIR_LOCKOUT_S lockout; PAIR_CODE_TRIES wrong codes from anywhere burn the live code. The
  phone receives, once, a device id and a secret; only sha256(secret) is stored.
- Every other route: `Authorization: Bearer <device_id>.<secret>`, a constant-time compare; 401 "unknown" | "revoked" | "expired";
  RATE requests a minute per device. The allow-list below is the whole surface: no settings, keys, engines, shutdown, pages; the
  PC's files only read and only since 2026-11-30 (GET /remote/files, /remote/files/get: never a secret by name or folder, `readable`).
- A phone's decision is the owner's Approve / Deny on one pending ask (only with the device's `approve` capability); never "always":
  router.permit and the standing grants stay Monday's own (AGENTS.md rule 3).
- Audit: every mutation writes a receipt with the device's name and the route, never a token, a secret or a code.
- The screen (docs/adr/0031): GET /remote/screen streams JPEG frames of what the PC shows (multipart/x-mixed-replace) to a phone with
  `control`, one request however long it watches; nothing is kept on either side. Since 2026-12-23 (docs/adr/0057) Core knows who watches
  (`watching`, the event PHONE_WATCH) and the owner's Stop on the PC ends the pictures and keeps that phone out for WATCH_HOLD_S
  (`watch_stop`: 423); a phone revoked or without `control` loses them at once. /remote/hello names the PC's addresses now (the LAN
  ones, the tunnel's), so a phone follows a PC that moved to another router address or a VPN without a sweep.
- The phone's Home, History and Services (2026-12-02; Coucou 0.9.1's phone app, MIT): GET /remote/home (the plan limits on this PC's disk, this
  week's numbers, the last decisions, the AI tools with their sign-in as Core last saw them: only what Core holds, it starts no discovery),
  /remote/decisions, /remote/projects (names), /remote/search (the rows /remote/messages and /remote/tasks may give) and
  /remote/tasks/{id}/changes (file names and line counts, never a line). One write: POST /remote/chats/new. An older app never asks for them;
  a newer app takes their 404 as "not there".
- The owner's own agents (Claude Code, Codex) asking them something (docs/adr/0055): GET /remote/asks, POST /remote/asks/{id} with the device's
  `approve`: allow or deny, never always; the whole command goes to the phone, the agent's raw input, its log and its session never do.
- Pairing by the phone's camera, talking, the clipboard, the notes, sound (docs/adr/0058, 2026-12-23): start_pairing() also gives a `link`, which the window
  draws as a QR code (core/qr.py); the routes are core/pocket.py's: POST /remote/voice, /remote/clips, /remote/clipboard, /remote/notes, /remote/media,
  /remote/agents/say. The clipboard and the notes need a right of their own, `personal`.

python -m core.remote    self-check: the sub-app driven in-process against a stand-in Core (a real core.db on a scratch path).
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from collections import deque
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from . import asks as asks_mod
from . import feedback, watch
from .chat import plain_step, tests_line, why_first, writer

ROOT = Path(__file__).resolve().parent.parent
REMOTE_HOST = "0.0.0.0"          # every interface: the phone comes in over the LAN (or ngrok, which connects to 127.0.0.1)
REMOTE_PORT = 8790               # MONDAY_REMOTE_PORT overrides it
PAIR_CODE_S = 120                # a pairing code lives this long
PAIR_TRIES = 5                   # wrong codes a minute per address before the lockout
PAIR_LOCKOUT_S = 300
PAIR_CODE_TRIES = 5              # wrong codes from any address before the live code is burned (many spoofed addresses get 5, not 5 each)
PAIR_SECRET_DIGITS = 6           # the code shown: the secret, then the check (docs/adr/0033)
PAIR_CHECK_DIGITS = 6            # a relay's certificate passes the check by luck once in 10**6
PAIR_CHECK_LABEL = b"monday-pair-v2|"
RATE = (60, 60.0)                # requests per device in a window of seconds
ROTATE_GRACE_S = 120             # the previous secret stays good this long after a rotation
SSE_PING_S = 15
AGENTS_EVERY_S = 1.0             # the AGENTS snapshot a stream gets at most this often
SEEN_EVERY_S = 60.0              # last_seen / last_address written at most this often
REFUSED_RECEIPT_S = 60.0         # refusals are counted; one receipt per address per this many seconds
RECENT_S = 600                   # finished tasks still shown among the agents
TEXT_MAX = 200_000               # a command's length (2026-11-12: 20,000 refused the owner's own 43,741-character brief; the agents read 128k tokens)
FILES_SHOWN = 20                 # a task's files on the phone (names and paths only; never their contents)
NAME_MAX = 40                    # a device's name
CERT_DAYS = 3650                 # the self-signed certificate's life
CERT_CN = "Monday"
NGROK_EXE = ROOT.parent / "ngrok" / "ngrok.exe"   # E:\monday\ngrok\ngrok.exe (2026-10-10); else `ngrok` on PATH
TUNNEL_RETRY_S = 15              # ngrok gone: started again after this
TOKEN_POLL_S = 30                # no ngrok token yet: .env read again this often, so saving it is all it takes
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NOTICES_MOST = 10                # a phone back after days rings for the newest, not for everything
TEST_SOURCE = "preflight"        # Monday.TEST: the preflight's rows never reach the phone
HOME_S = 30                      # GET /remote/home's answer is kept this long (every phone and every refresh shares it), or until a decision or a task's end
DECISION_WORDS = 2000            # one past decision's words in the list
CHANGES_MAX = 200                # a task's files counted line by line
MESSAGE_COLS = "SELECT m.*, t.title AS task_title, t.prompt AS task_prompt FROM messages m LEFT JOIN tasks t ON t.id = m.task_id WHERE "
MESSAGE_CUT = (" AND m.source IS NOT ? AND json_extract(m.meta, '$.chatroom') IS NULL AND m.kind != 'permission'"  # (? is TEST_SOURCE)
               " AND NOT (m.kind = 'system' AND COALESCE(json_extract(m.meta, '$.quiet'), 0))"
               " AND COALESCE(m.text, '') != 'I''m back: I restarted to load my latest code.'")  # (its wording until 2026-12-23; the new one is a quiet line)
CAPABILITIES = ("approve", "control", "personal")  # personal: the clipboard and the notes (core/pocket.py)
NEW_RIGHTS = {"personal"}        # a phone paired before this right existed has it off until the owner switches it on in Settings → Phone
QR_LAN_MOST = 3                  # LAN addresses in the pairing code's link (the phone asks them all at once), then ngrok's
CODERS = ("claude_code", "codex", "gemini_cli", "kilo", "grok_build")  # agents.HEADLESS; the rest are computer agents or engines
STATUS_WORDS = {"QUEUED": "queued", "STARTING": "running", "RUNNING": "running", "WAITING": "waiting", "WAITING_FOR_PERMISSION": "waiting",
                "WAITING_FOR_USER": "waiting", "VERIFYING": "verifying", "COMPLETED": "done", "FAILED": "failed", "CANCELLED": "cancelled",
                "INTERRUPTED": "interrupted"}  # (2026-10-31: Core stopped under it, docs/adr/0021)
STEP_WORDS = {"running": "running", "done": "done", "failed": "failed", "stopped": "stopped", "interrupted": "stopped"}  # anything else is pending
TASK_TYPES = ("TASK_CREATED", "TASK_STARTED", "TASK_COMPLETED", "TASK_FAILED", "TASK_CANCELLED", "TASK_INTERRUPTED")
TASK_SHOWN = (*TASK_TYPES, "TASK_STEP", "TASK_PLAN", "TASK_PROGRESS", "TASK_TESTS")  # what the phone is sent of a task
PERMISSION_ENDS = ("PERMISSION_GRANTED", "PERMISSION_DENIED", "PERMISSION_EXPIRED")
CLOSE = "_CLOSE"                 # a stream's own stop word (never sent)
SCREEN_W, SCREEN_Q, SCREEN_EVERY_S = 720, 55, 0.7   # a phone's live view of the screen: the width, the JPEG quality, the interval
SCREEN_W_MAX, SCREEN_EVERY_MIN_S = 1280, 0.25
SCREEN_BOUNDARY = "frame"
WATCH_HOLD_S = 600               # the owner's Stop keeps that phone out this long (its app asks again by itself every few seconds)
WATCH_OFF_S = 4                  # a phone whose stream dropped counts as watching this long: the app is back within 3 s (screen_page.dart)
INPUT_RATE = (30, 1.0)           # the screen view's taps and scroll steps per device per second (a drag sends ~12): its own budget
# The owner writing to the PC from the phone (2026-11-29, "right now I can see it and scroll it, but I also want to write to it from there"):
SCREEN_TEXT_MAX = 4000           # characters in one text input (a long one goes in through the clipboard: computer.Computer.insert). Named
#                                  TEXT_MAX for a few hours on 2026-11-29, it shadowed the command's 200,000 above: 4,001+ character messages refused
KEY_TIMES_MAX = 200              # one key pressed again and again in one input (the phone's live typing sends its Backspaces so)
TAP_SETTLE_S = 0.15              # after a tap, the app's moment to move its focus before Windows is asked whether it is a text box
# Downloads to the phone (2026-11-30, the owner: "if we want we can download it too from our phone"): what Monday made (its .monday folder,
# Monday.saves) and the laptop's folders, read only, for a device with `control` (it can already click anything open on the PC); never a
# secret, by name (keys, tokens, .env, databases) or by folder (ssh and cloud credentials, browser profiles, AppData, Windows' own)
FILE_MAX = 200 * 1024 * 1024      # one download (ngrok's free month is 1 GB: no single file takes it)
LIST_MAX = 500                    # one folder's entries shown
SECRET_FILE = re.compile(r"(?i)^(?:\.env(?:\..*)?|.*\.(?:key|pem|pfx|p12|kdbx|keystore|jks|ppk|db|db-wal|db-shm|sqlite3?)|"
                         r"id_(?:rsa|dsa|ecdsa|ed25519)(?:\.pub)?|window\.token|.*\.token|credentials(?:\..*)?|secrets?(?:\..*)?|"
                         r"login data|cookies|web data|known_hosts|authorized_keys|\.npmrc|\.pypirc|\.netrc|\.git-credentials)$")
SECRET_DIR = {".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".git", "appdata", "user data"}  # anywhere in the path
SYSTEM_DIR = {"windows", "program files", "program files (x86)", "programdata", "recovery", "$recycle.bin", "system volume information"}
CHAT_FILES = 6032                 # the first build of the phone app whose chat shows an answer's files (ChatFile, 2026-12-24)
# the phone app's new versions, from the PC (no cable, no adb): Android installs one only when it's signed with the installed app's key
PHONE_RELEASES = Path(os.environ.get("MONDAY_PHONE_RELEASES") or Path(__file__).resolve().parents[2] / "releases" / "phone")
APK_NAME = re.compile(r"monday-companion-(\d+\.\d+\.\d+)\+(\d+)\.apk")


def readable(path):
    """`path` as the phone may have it, read only -> (Path, None) or (None, why). A link is followed to where it really is first; never a
    secret by name or by folder, never Windows' own folders at a drive's root."""
    try:
        p = Path(path).resolve(strict=True)
    except (OSError, RuntimeError, ValueError, TypeError):
        return None, "That isn't on this PC (any more)."
    dirs = [x.lower() for x in (p.parts[1:] if p.is_dir() else p.parts[1:-1])]
    if any(x in SECRET_DIR or x.startswith("chrome-profile") for x in dirs) or (dirs and dirs[0] in SYSTEM_DIR) or \
            (p.is_file() and SECRET_FILE.match(p.name)):
        return None, "Monday doesn't send keys, tokens, databases, credentials or Windows' own folders to the phone."
    return p, None


def listing(p):
    """A folder for the phone: its folders first, then its files (name, size, when changed), the secrets left out."""
    rows = []
    try:
        kids = list(p.iterdir())
    except OSError as e:
        raise HTTPException(403, f"Windows won't open {p.name or p}: {e.strerror or e}.")
    for k in kids:
        try:
            is_dir = k.is_dir()
            if readable(k)[0] is None:
                continue
            st = k.stat()
        except OSError:
            continue
        rows.append({"name": k.name, "path": str(k), "dir": is_dir, "size": None if is_dir else st.st_size, "modified": st.st_mtime})
    rows.sort(key=lambda r: (not r["dir"], r["name"].lower()))
    parent = p.parent if p.parent != p else None
    return {"path": str(p), "parent": str(parent) if parent and readable(parent)[0] else None, "entries": rows[:LIST_MAX],
            "more": max(0, len(rows) - LIST_MAX)}


def roots(core):
    """Where the phone starts: what Monday made first, then the owner's own folders, then this PC's drives."""
    from . import files as _files
    out = [{"name": "Monday's files", "path": str(core.saves())}]
    for name in ("desktop", "documents", "downloads", "pictures", "videos", "music"):
        f = _files.known_folder(name)
        if f and f.is_dir():
            out.append({"name": name.capitalize(), "path": str(f)})
    if sys.platform == "win32":
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            d = f"{chr(65 + i)}:\\"
            if mask >> i & 1 and ctypes.windll.kernel32.GetDriveTypeW(d) == 3:  # (3: a fixed drive)
                out.append({"name": f"{chr(65 + i)}:", "path": d})
    else:
        out.append({"name": "/", "path": "/"})
    return out


def latest_apk(folder=None):
    """The newest phone app waiting on the PC: (path, version, build), or None."""
    best = None
    for f in Path(folder or PHONE_RELEASES).glob("monday-companion-*.apk"):
        m = APK_NAME.fullmatch(f.name)
        if m and (best is None or int(m[2]) > best[2]):
            best = (f, m[1], int(m[2]))
    return best


# the text-box question's own thread: a hung app keeps it, never the shared pool every asyncio.to_thread in Core needs (review 2026-11-30)
FOCUS_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="focus")
SCREEN_KEYS = {(k,) for k in ("enter", "backspace", "delete", "tab", "esc", "space", "up", "down", "left", "right", "home", "end",
                              "pageup", "pagedown", "f5")} | {
    ("ctrl", k) for k in ("a", "c", "v", "x", "z", "y", "s", "f", "l", "t", "w", "enter", "backspace")} | {
    ("shift", "enter"), ("shift", "tab"), ("alt", "tab"), ("ctrl", "shift", "t")}  # the keys and shortcuts of typing and editing: no Win key, no Alt+F4
INPUT_RECEIPT_S = 10.0           # the owner's input from the phone: one receipt per device per this many seconds, with its counts
SCROLL_PER_HEIGHT = 15.0         # wheel notches for a drag across the picture's whole height (the finger down: up the page)


def keep_doors(proactor=None):
    """A visitor that breaks off while it is being let in no longer closes the door for everyone. Windows' asyncio closes the LISTENING socket
    on such an error (WinError 64; proactor_events._start_serving): on 2026-12-25, 22:27, Core ran on for ten minutes and nothing reached it.
    Holds for every listener of this process: Core's own and the phone's."""
    if not proactor:
        if sys.platform != "win32":
            return
        from asyncio.windows_events import IocpProactor as proactor
    real = proactor.accept

    async def again(self, listener):
        pause, told = 0, False
        while True:
            try:
                return await real(self, listener)
            except OSError as e:
                if listener.fileno() == -1:  # (closed on purpose: Monday quits)
                    raise
                if not told:  # (once for a row of them)
                    print(time.strftime("%H:%M:%S"), f"a connection broke off while it was let in ({e}): the door stays open", flush=True)
                told = True
                if getattr(e, "winerror", None) not in (64, 10054):  # (a visitor that is gone: the next one at once, 300 in a row kept the door shut for minutes. An error
                    pause = min(pause * 2 or 0.05, 2)   # that stays, on a PC out of memory, must not spin)
                    await asyncio.sleep(pause)
    proactor.accept = lambda self, listener: self._loop.create_task(again(self, listener))


def _log(text):
    print(time.strftime("%H:%M:%S"), f"phone companion: {text}", flush=True)


def _sha(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def pair_check(secret, fingerprint):
    """The code's last PAIR_CHECK_DIGITS: HMAC-SHA256(secret, label | the certificate's hex SHA-256), its first 6 bytes mod 10**k.
    The phone computes the same (lib/core/api.dart pairCheck) from what it sees on the wire before it sends the secret."""
    mac = hmac.new(secret.encode("utf-8"), PAIR_CHECK_LABEL + fingerprint.lower().encode("ascii"), hashlib.sha256).digest()
    return f"{int.from_bytes(mac[:6], 'big') % 10 ** PAIR_CHECK_DIGITS:0{PAIR_CHECK_DIGITS}d}"


def _sse(eid, typ, payload):
    head = f"id: {eid}\n" if eid else ""
    return f"{head}event: {typ}\ndata: {json.dumps(payload, default=str)}\n\n"


def placeholder_id(stream_id):
    """A streamed reply's negative placeholder id on the phone: stable for one stream id, below 2^31 in size, never 0."""
    n = int.from_bytes(hashlib.sha256(str(stream_id or "").encode()).digest()[:4], "big")
    return -((n % (2 ** 31 - 1)) + 1)


def ngrok_argv(exe, port, domain=None):
    """ngrok's command line (the token goes by environment, never here). The listener speaks HTTPS with its self-signed certificate, so the
    upstream is https:// (ngrok doesn't verify it unless told to; plain 127.0.0.1:port would talk HTTP to a TLS port). --url for the owner's
    fixed address: ngrok 3.39's help lists no --domain. (2026-11-04: neither had ever met a real token.)"""
    host = str(domain or "").strip().removeprefix("https://").removeprefix("http://").rstrip("/")
    return [exe, "http", "--inspect=false", "--log=stdout", "--log-format=json", *([f"--url=https://{host}"] if host else []), f"https://127.0.0.1:{port}"]


def lan_ips():
    """This PC's own IPv4 addresses (loopback left out), the one its default route uses first."""
    out = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # no packet is sent: the route decides the address
            out.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in out and not ipaddress.ip_address(ip).is_loopback:
                out.append(ip)
    except (OSError, ValueError):
        pass
    try:  # every adapter's (a VPN's, Tailscale's 100.x: the phone reaches it from any network, docs/adr/0031); 169.254 is no address
        import psutil
        for addrs in psutil.net_if_addrs().values():
            for a in addrs:
                if a.family == socket.AF_INET and a.address not in out and not a.address.startswith("169.254."):
                    out.append(a.address)
    except Exception:
        pass
    return order_ips([ip for ip in out if not ipaddress.ip_address(ip).is_loopback])


VPN_NET = ipaddress.ip_network("100.64.0.0/10")  # Tailscale's addresses (the CGNAT range): on a PC, a Tailscale (or like) adapter


def order_ips(ips):
    """The default route's address first (as given), a Tailscale address next (the one that works from anywhere), the rest after."""
    vpn = [ip for ip in ips[1:] if ipaddress.ip_address(ip) in VPN_NET]
    return ips[:1] + vpn + [ip for ip in ips[1:] if ip not in vpn]


def vpn_ips():
    return [ip for ip in lan_ips() if ipaddress.ip_address(ip) in VPN_NET]


FW_PROFILES = {1: "Domain", 2: "Private", 4: "Public"}  # Windows Defender Firewall's network types (NET_FW_PROFILE2_*)
FW_TTL_S = 30.0
_fw = {}  # (program, port) -> (when, words): the firewall is read at most every FW_TTL_S


def firewall_words(rules, current, port=REMOTE_PORT, enabled=lambda bit: True, default_block=lambda bit: True, exe="Monday"):
    """What keeps a phone out, in words ("" when nothing does), from the firewall's enabled inbound rules for the program that listens
    ({"action": 1 allow | 0 block, "profiles": a mask of FW_PROFILES, "protocol": 6 TCP | 256 any, "ports": "*" | "8790,…"}) and the
    network types active now (`current`, a mask). A block wins over an allow; with neither, the network's default (block) holds."""
    def applies(r):
        ports = str(r.get("ports") or "*")
        return r["protocol"] in (6, 256) and (ports == "*" or str(port) in ports.split(","))
    rules = [r for r in rules if applies(r)]
    now, also = [], []
    for bit, name in FW_PROFILES.items():
        mine = [r for r in rules if r["profiles"] & bit]
        blocked = any(r["action"] == 0 for r in mine)
        if current & bit and enabled(bit):
            if blocked:
                now.append(f"a rule blocks Monday on {name} networks")
            elif not any(r["action"] == 1 for r in mine) and default_block(bit):
                now.append(f"nothing lets Monday in on {name} networks")
        elif blocked and bit != 1:
            also.append(name)
    if not now:
        return ""
    active = [name for bit, name in FW_PROFILES.items() if current & bit]
    here, some = " and ".join(active), len(now) < len(active)  # (on two networks at once, and one of them lets it in)
    fix = ("each “Monday” rule → Properties → General: Allow the connection; Advanced: tick Private and Public" if rules else
           f"New Rule → Program: {exe} → Allow the connection → Private and Public")
    return (f"Windows Firewall keeps your phone out{' on one of this PC’s networks' if some else ''}: {'; '.join(now)}, and this {'PC is on' if some else 'network is'} {here}"
            + (f" (a rule also blocks it on {' and '.join(also)} networks)" if also else "")
            + f". To let it in: Windows Defender Firewall with Advanced Security → Inbound Rules → {fix}.")


def firewall(port=REMOTE_PORT, exe=None):
    """Windows Defender Firewall's words on a phone reaching this Core now (firewall_words): read only, through its COM API (0.4 s for
    ~750 rules), at most every FW_TTL_S; "" elsewhere or when it can't be read. Changing the firewall is the owner's, never Monday's
    (2026-10-31: two Block rules for Monday's Core, left by a cancelled allow prompt, and a Wi-Fi set to Public had kept the owner's
    phone out; the emulator, on the PC's own loopback, never met them)."""
    if os.name != "nt":
        return ""
    exe = os.path.normcase(os.path.abspath(exe or sys.executable))
    hit = _fw.get((exe, port))
    if hit and time.time() - hit[0] < FW_TTL_S:
        return hit[1]
    try:
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        try:
            fw = win32com.client.Dispatch("HNetCfg.FwPolicy2")
            rules = [{"action": r.Action, "profiles": r.Profiles, "protocol": r.Protocol, "ports": r.LocalPorts} for r in fw.Rules
                     if r.Enabled and r.Direction == 1 and os.path.normcase(str(r.ApplicationName or "")) == exe]
            current = fw.CurrentProfileTypes
            on = {bit: bool(fw.FirewallEnabled(bit)) for bit in FW_PROFILES}
            block = {bit: fw.DefaultInboundAction(bit) == 0 for bit in FW_PROFILES}
            fw = None  # released before COM is (else pywin32 prints "Win32 exception occurred releasing IUnknown")
        finally:
            pythoncom.CoUninitialize()
        words = firewall_words(rules, current, port, on.get, block.get, exe)
    except Exception:  # not readable here: nothing is said rather than guessed
        return ""
    _fw[(exe, port)] = (time.time(), words)
    return words


def _words(detail):
    if isinstance(detail, dict):
        return ", ".join(f"{k}: {v}" for k, v in detail.items() if v not in (None, "", [], {}))
    if isinstance(detail, list):
        return ", ".join(str(x) for x in detail)
    return str(detail or "")


def _text(v):
    return v if isinstance(v, str) or v is None else json.dumps(v, default=str)


class AskReplyIn(BaseModel):
    decision: Literal["allow", "deny"]  # (never "always": a standing yes is given at the PC)
    answers: dict[str, str] | None = None  # each question → the owner's pick
    note: str = Field("", max_length=500)


class PairIn(BaseModel):
    code: str = ""
    name: str = ""
    platform: str = ""
    app_version: str = ""


class CommandIn(BaseModel):
    text: str = ""
    client_id: str | None = None
    edit_of: int | None = None  # a new version of the owner's last message: an edit, or Regenerate (2026-12-18, Monday.supersede)


class ReactIn(BaseModel):
    emoji: str = Field(max_length=8)


class ScreenInputIn(BaseModel):
    kind: Literal["tap", "scroll", "text", "key"]
    x: float = 0.5           # where, as fractions of the picture the phone shows (0..1, left to right, top to bottom): a tap's and a scroll's
    y: float = 0.5
    dy: float = 0.0          # scroll: the finger's travel as a fraction of the picture's height, down positive
    text: str = ""           # text: the owner's words, into whatever has the focus on the PC (2026-11-29)
    keys: list[str] = []     # key: one key or a combination of SCREEN_KEYS ("enter", ["ctrl", "v"])
    times: int = 1           # key: pressed this many times in one input (1..KEY_TIMES_MAX: the phone's live typing, its Backspaces)
    live: bool = False       # text: the phone's keyboard as the owner types (a letter or a few): typed as keys, a line break as Enter;
    #                          only a long paste goes in through the clipboard


class McpEnabledIn(BaseModel):
    enabled: bool


class ModelSelectIn(BaseModel):
    id: str = ""


class VerdictIn(BaseModel):
    verdict: Literal["good", "bad"]
    note: str = ""


MCP_SHOWN = ("id", "name", "description", "transport", "enabled", "state", "error", "since", "last_ok", "counts", "requested", "runs_on", "source")


def mcp_view(v):
    """A server as the phone sees it (core/mcphub.py view): its state and what it offers; never its command, address, headers or secrets."""
    return {k: v.get(k) for k in MCP_SHOWN} | {"runs_on": "this PC" if v.get("runs_on") == "this PC" else "remote (reached by this PC)"}


BODY_MAX = 2_000_000             # bytes of one request from the phone: a recording (1 MB) or the longest message, never more
TOO_BIG = f"One request from the phone is at most {BODY_MAX // 1_000_000} MB."


class _Nosniff:
    """X-Content-Type-Options on every answer, and no body over BODY_MAX read into Core (2026-12-23: any size was, before the device was known, from
    anyone on the Wi-Fi). A pure ASGI middleware: it leaves the event stream alone."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send2(msg):
            if msg["type"] == "http.response.start":
                msg["headers"] = [*msg.get("headers", []), (b"x-content-type-options", b"nosniff")]
            await send(msg)
        got, size = 0, dict(scope.get("headers") or ()).get(b"content-length", b"")
        if size.isdigit() and int(size) > BODY_MAX:
            return await JSONResponse({"detail": TOO_BIG}, 413)(scope, receive, send2)

        async def receive2():  # (one that doesn't say its length, or says it wrong)
            nonlocal got
            msg = await receive()
            got += len(msg.get("body") or b"")
            if got > BODY_MAX:
                raise HTTPException(413, TOO_BIG)
            return msg
        await self.app(scope, receive2, send2)


class Remote:
    def __init__(self, core, host=REMOTE_HOST, port=None):
        self.core = core
        self.host = host
        self.port = int(port if port is not None else os.environ.get("MONDAY_REMOTE_PORT") or REMOTE_PORT)
        self.app = self._build()
        self.on = False
        self.error = None            # why the listener isn't up, in words
        self.fingerprint = None      # the certificate's SHA-256, hex
        self.public = None           # ngrok's https address while it is up
        self.tunnel = ("not_configured", "")
        self.env = None              # (name) -> value for NGROK_*: jev.setting (the environment, then .env); a self-check sets its own
        self.server = self._serve_task = self._sock = None
        self._ngrok = self._ngrok_task = self._token_wait = None
        self._ngrok_err = None
        self._pairing = None         # [sha256 of the live secret, expires_at, wrong tries]; the secret itself is never kept
        self._pair_fails, self._pair_lock = {}, {}   # address -> recent wrong tries; address -> locked until
        self._rate, self._seen = {}, {}              # device id -> recent request times; device id -> last_seen written at
        self._inputs, self._input_log = {}, {}       # device id -> recent input times (INPUT_RATE); -> its receipt's counts (_input_receipt)
        self._acting = {}            # device id -> asyncio.Lock: one phone's inputs land one at a time, in order (a key never mid-word: review)
        self._focus_q = None         # the text-box question under way (computer.focus_editable on FOCUS_POOL): never a second one beside it
        self._streams = {}                           # device id -> its open event streams' queues
        self._watch, self._watch_held = {}, {}       # device id -> who watches the screen now, with each stream's stop; -> who may not, until when
        # ponytail: holds live in memory, a Core restart ends them; "May control this PC" off keeps a phone out for good
        self._refused = {}                           # address -> {"since", "counts"}: refusals, one receipt a minute
        self.grab = None                             # the screen as a PIL image (computer.grab); a self-check sets a stand-in
        self.plan_files = None                       # () -> Claude Code's kept limits, its relay on, Codex's log; a self-check sets a stand-in
        self._home = None                            # GET /remote/home's last answer (HOME_S)

    # -- the PC ---------------------------------------------------------------------------------------------------------------------
    def pc(self):
        pid = self.core.db.setting("pc_id")
        if not pid:
            pid = secrets.token_hex(8)
            self.core.db.set_setting("pc_id", pid)
        return {"id": pid, "name": socket.gethostname(), "version": self._version()}

    def _version(self):
        v = getattr(self.core, "version", None)
        if v:
            return v
        try:
            from .monday import VERSION
            return VERSION
        except Exception:
            return ""

    def _running(self):
        return sum(1 for r in getattr(self.core, "runs", {}).values() if not getattr(r, "background", False))

    def _env(self, name):
        if self.env is None:
            from . import jev  # (lazy: the self-check sets its own reader)
            self.env = jev.setting
        return self.env(name)

    # -- lifecycle --------------------------------------------------------------------------------------------------------------------
    async def start(self):
        """The listener, when `remote_access` is on. -> True when it listens; False with self.error in words otherwise."""
        if not self.core.db.setting("remote_access", False):
            self.on, self.error = False, None
            _log("off")
            return False
        if self.server:
            return True
        try:
            cert, key = await asyncio.to_thread(self._ensure_cert)
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.bind((self.host, self.port))   # bound here, not by uvicorn: its own bind failure calls sys.exit in the loop
            sock.listen(128)
            self.port = sock.getsockname()[1]
        except OSError as e:
            self.on, self.error = False, f"can't listen on {self.host}:{self.port}: {e}"
            _log(self.error)
            return False
        import uvicorn
        config = uvicorn.Config(self.app, host=self.host, port=self.port, log_level="warning", access_log=False, log_config=None,
                                lifespan="off", ssl_certfile=str(cert), ssl_keyfile=str(key), timeout_graceful_shutdown=2)
        self.server, self._sock, self.error = uvicorn.Server(config), sock, None
        self._serve_task = self.core.spawn(self._serve(sock))
        self.on = True
        lan = lan_ips()
        _log(f"on: https://{lan[0] if lan else self.host}:{self.port} (certificate {self.fingerprint[:16]}…)")
        self._tunnel_start()
        return True

    async def _serve(self, sock):
        try:
            await self.server._serve(sockets=[sock])  # (not serve(): that captures the process signals the main server owns)
        except Exception as e:
            self.error = f"listener stopped: {type(e).__name__}: {e}"
            _log(self.error)
        finally:
            self.server, self.on = None, False
            try:
                sock.close()
            except OSError:
                pass

    async def stop(self):
        self.on = False
        await self._tunnel_stop()
        for qs in list(self._streams.values()):
            for q in list(qs):
                q.put_nowait({"type": CLOSE})
        if self.server:
            self.server.should_exit = True
        if self._serve_task:
            try:
                await asyncio.wait_for(self._serve_task, 6)
            except (asyncio.TimeoutError, asyncio.CancelledError, Exception):
                pass
        self.server = self._serve_task = self._sock = None
        _log("stopped")

    def state(self):
        """Settings → Phone's words: on, the addresses, the tunnel, how many devices, the fingerprint. Nothing claimed that isn't so."""
        on = bool(self.on and self.server)
        tunnel, why = self.tunnel if (on and self.tunnel[0] != "not_configured") else self._tunnel_plan()  # (Tailscale installed meanwhile shows)
        n = (self.core.db.one("SELECT COUNT(*) AS n FROM devices WHERE revoked_at IS NULL") or {}).get("n") or 0
        return {"on": on, "port": self.port, "lan": [f"https://{ip}:{self.port}" for ip in lan_ips()] if on else [],
                "public": self.public if on else None, "tunnel": tunnel, "why": why, "devices": n, "fingerprint": self.fingerprint,
                "error": self.error}

    def firewall(self):
        """What Windows Firewall would keep out of this listener's port, in words, or "" (module firewall(); 0.4 s: call it in a thread)."""
        return firewall(self.port)

    # -- the certificate ----------------------------------------------------------------------------------------------------------------
    def _ensure_cert(self):
        """data/remote/cert.pem + key.pem beside this Core's database, made once; -> (cert path, key path); self.fingerprint set."""
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
        folder = self.core.db.path.parent / "remote"
        folder.mkdir(parents=True, exist_ok=True)
        cert, key = folder / "cert.pem", folder / "key.pem"
        if not (cert.is_file() and key.is_file()):
            import datetime as dt
            priv = ec.generate_private_key(ec.SECP256R1())
            name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, CERT_CN)])
            sans = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            sans += [x509.IPAddress(ipaddress.ip_address(ip)) for ip in lan_ips()]
            now = dt.datetime.now(dt.timezone.utc)
            built = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(priv.public_key())
                     .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
                     .not_valid_after(now + dt.timedelta(days=CERT_DAYS))
                     .add_extension(x509.SubjectAlternativeName(sans), critical=False)
                     .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                     .sign(priv, hashes.SHA256()))
            key.write_bytes(priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            try:
                os.chmod(key, 0o600)  # (Windows keeps the folder's rights; the owner's account is the only reader of data/ anyway)
            except OSError:
                pass
            cert.write_bytes(built.public_bytes(serialization.Encoding.PEM))
            _log(f"certificate made: {cert}")
        self.fingerprint = x509.load_pem_x509_certificate(cert.read_bytes()).fingerprint(hashes.SHA256()).hex()
        return cert, key

    # -- ngrok ----------------------------------------------------------------------------------------------------------------------------
    def _tunnel_plan(self):
        """(state, why) before anything runs: what is configured, in words naming what to do."""
        if os.environ.get("MONDAY_TUNNEL") == "0":
            return "not_configured", "MONDAY_TUNNEL=0: no tunnel; the phone reaches this PC on its LAN only."
        if not self._env("NGROK_AUTHTOKEN"):
            vpn = vpn_ips()
            if vpn:
                return "online", (f"From any network through Tailscale: https://{vpn[0]}:{self.port} is this PC's Tailscale address; the phone, "
                                  f"signed in to the same Tailscale account, tries it when the Wi-Fi fails (docs/adr/0031).")
            return "not_configured", (f"On the LAN only. For other networks add NGROK_AUTHTOKEN=<your ngrok authtoken> to {ROOT / '.env'} (ngrok "
                                      f"dashboard → Your Authtoken): Monday reads it within {TOKEN_POLL_S} s and starts ngrok itself; the free plan "
                                      f"carries 1 GB a month. Or Tailscale on this PC and on the phone, signed in to the same account (no quota).")
        if not (NGROK_EXE.is_file() or shutil.which("ngrok")):
            return "failed", f"ngrok isn't at {NGROK_EXE} or on PATH; on the LAN only."
        return "starting", "ngrok starts with the listener."

    def _tunnel_start(self):
        self.tunnel = self._tunnel_plan()
        if self.tunnel[0] != "starting":
            _log(f"tunnel: {self.tunnel[1]}")
            if os.environ.get("MONDAY_TUNNEL") != "0" and not self._env("NGROK_AUTHTOKEN"):
                self._token_wait = self.core.spawn(self._wait_for_token())
            return
        exe = NGROK_EXE if NGROK_EXE.is_file() else shutil.which("ngrok")
        self._ngrok_task = self.core.spawn(self._tunnel_loop(str(exe), self._env("NGROK_AUTHTOKEN")))

    async def _wait_for_token(self):
        """No token yet: .env read again every TOKEN_POLL_S, so the owner saving it is all it takes (no restart, no switch)."""
        while self.on:
            await asyncio.sleep(TOKEN_POLL_S)
            if self.on and self._env("NGROK_AUTHTOKEN"):
                self._token_wait = None
                _log("tunnel: the ngrok token is in .env now: starting ngrok")
                return self._tunnel_start()

    async def _tunnel_loop(self, exe, token):
        argv = ngrok_argv(exe, self.port, self._env("NGROK_DOMAIN"))
        from . import probes, workers
        env = {**probes.worker_env(), "NGROK_AUTHTOKEN": token}  # the token in the child's environment, never on its command line
        while self.on:
            try:
                proc = await asyncio.create_subprocess_exec(*argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                                            stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
            except OSError as e:
                self.tunnel = ("failed", f"ngrok couldn't start: {e}")
                _log(self.tunnel[1])
                return
            workers.contain(proc.pid)  # (it dies with Core however Core ends: a leftover agent would hold the account's fixed address)
            self._ngrok, self._ngrok_err, self.public = proc, None, None
            self.tunnel = ("starting", "ngrok is starting")
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                self._ngrok_line(line.decode("utf-8", "replace").rstrip(), token)
            code = await proc.wait()
            self._ngrok, self.public = None, None
            if not self.on:
                return
            self.tunnel = ("failed", f"ngrok exited (code {code}): {self._ngrok_err or 'no reason given'}; starting it again in {TUNNEL_RETRY_S} s")
            _log(self.tunnel[1])
            await asyncio.sleep(TUNNEL_RETRY_S)

    def _ngrok_line(self, line, token):
        text = line.replace(token, "[redacted]") if token else line
        try:
            j = json.loads(text)
        except ValueError:
            j = {}
        msg = str(j.get("msg") or "")
        if "start" in msg and str(j.get("url", "")).startswith("https://"):  # ("started tunnel", as ngrok 3 says it)
            self.public = j["url"]
        if self.public and (j.get("url") == self.public or msg in ("client session established", "tunnel session started")):
            self.tunnel = ("online", "On, through ngrok: the phone uses it when the Wi-Fi fails. The free plan "
                                     "carries 1 GB a month, and ngrok's servers can read what passes through them.")
        elif self.public and ("session closed" in msg or "failed to reconnect" in msg):  # (it said online all through an outage until 2026-12-23)
            self._ngrok_err = str(j.get("err") or msg)[:300]
            self.tunnel = ("starting", "ngrok lost its connection and is reconnecting: until then the phone reaches Monday on this Wi-Fi only.")
        elif j.get("lvl") in ("eror", "crit"):
            self._ngrok_err = str(j.get("err") or j.get("msg"))[:300]
        if self.public and j.get("url") == self.public:  # (its own address, said once in Monday's words: core.log keeps no info line of ngrok's beside it)
            _log(f"ngrok: the tunnel is up: {self.public}")
        elif not j or j.get("lvl") in ("warn", "eror", "crit") and "check for update" not in str(j.get("msg") or ""):
            _log(f"ngrok: {text[:400]}")  # (ngrok's info lines were 8 a start in core.log, "err": "…ngrok.yml: The system cannot find the path…" among them: its
            #                                config file, which Monday never uses (the token comes from .env); a warning or an error still shows)

    async def _tunnel_stop(self):
        if self._token_wait:
            self._token_wait.cancel()
            self._token_wait = None
        proc, self._ngrok = self._ngrok, None
        if proc and proc.returncode is None:
            try:
                proc.kill()
            except OSError:
                pass
        if self._ngrok_task:
            try:
                await asyncio.wait_for(self._ngrok_task, 5)
            except (asyncio.TimeoutError, asyncio.CancelledError, Exception):
                pass
        self._ngrok_task, self.public = None, None

    # -- the owner's side (Monday's window, through core/app.py with the window token) -----------------------------------------------
    def start_pairing(self):
        """A new 12-digit code: the secret (single use, PAIR_CODE_S long, only its hash kept) and the check that binds it to this
        listener's certificate (docs/adr/0033). The window shows the code and the addresses, and draws `link` for the phone's camera (docs/adr/0058): the
        code, the certificate's first 32 hex digits and the addresses. It lives and dies with the code, and is never logged. ValueError while the listener is off."""
        if not (self.on and self.fingerprint):
            raise ValueError("Phone access is off: turn it on first.")
        secret = f"{secrets.randbelow(10 ** PAIR_SECRET_DIGITS):0{PAIR_SECRET_DIGITS}d}"
        until = time.time() + PAIR_CODE_S
        self._pairing = [_sha(secret), until, 0]
        code, lan = secret + pair_check(secret, self.fingerprint), [f"https://{ip}:{self.port}" for ip in lan_ips()]
        hosts = [a.removeprefix("https://").rstrip("/") for a in [*lan[:QR_LAN_MOST], self.public] if a]
        return {"code": code, "expires_at": until, "on": True, "addresses": {"lan": lan, "public": self.public},
                "link": f"monday://pair?c={code}&f={self.fingerprint[:32]}" + "".join(f"&a={h}" for h in hosts)}

    def devices(self):
        rows = self.core.db.all("SELECT id, name, platform, app_version, capabilities, created_at, last_seen, last_address, revoked_at, "
                                "rotated_at FROM devices ORDER BY id DESC")
        return [{**r, "id": str(r["id"]), "capabilities": self._caps(r)} for r in rows]

    def revoke(self, device_id, by="window"):
        """The device's credential is dead from now on; its open streams hear DEVICE_REVOKED and close. -> False when there is no such device."""
        row = self.core.db.one("SELECT * FROM devices WHERE id=?", int(device_id))
        if not row:
            return False
        if not row.get("revoked_at"):
            self.core.db.update("devices", "id", row["id"], revoked_at=time.time())
        self.watch_stop(row["id"], hold=False, why="revoked")
        self.core.receipt(None, "remote.revoke", "success", {"device": row.get("name"), "by": by, "route": "DELETE /remote/devices"})
        self.core.emit("DEVICE_REVOKED", {"device_id": str(row["id"]), "name": row.get("name")}, persist=False)
        return True

    def set_capability(self, device_id, key, value):
        if key not in CAPABILITIES:
            raise ValueError(f"No such capability: {key}. One of {', '.join(CAPABILITIES)}.")
        row = self.core.db.one("SELECT * FROM devices WHERE id=?", int(device_id))
        if not row:
            raise KeyError("No such device.")
        caps = {**self._caps(row), key: bool(value)}
        self.core.db.update("devices", "id", row["id"], capabilities=caps)
        if not caps["control"]:
            self.watch_stop(row["id"], hold=False, why="revoked")
        self.core.receipt(None, "remote.capability", "success", {"device": row.get("name"), key: bool(value)})
        self.core.emit("DEVICE_CHANGED", {"device_id": str(row["id"]), "capabilities": caps}, persist=False)  # live on that phone
        return caps

    # -- helpers ------------------------------------------------------------------------------------------------------------------------
    @staticmethod
    def _caps(row):
        c = row.get("capabilities")
        if isinstance(c, str):
            try:
                c = json.loads(c)
            except ValueError:
                c = None
        c = c if isinstance(c, dict) else {}
        return {k: bool(c.get(k, k not in NEW_RIGHTS)) for k in CAPABILITIES}

    @staticmethod
    def _addr(request):
        return request.client.host if request.client else "?"

    def _refuse(self, request, reason, status, detail):
        """Count the refusal (one `remote.refused` receipt per address per REFUSED_RECEIPT_S, with the counts) and raise it."""
        addr, now = self._addr(request), time.time()
        r = self._refused.setdefault(addr, {"since": now, "counts": {}})
        r["counts"][reason] = r["counts"].get(reason, 0) + 1
        if now - r["since"] >= REFUSED_RECEIPT_S or sum(r["counts"].values()) == 1:
            self.core.receipt(None, "remote.refused", "refused", {"address": addr, "route": f"{request.method} {request.url.path}",
                                                                  "counts": dict(r["counts"])})
            self._refused[addr] = {"since": now, "counts": {}}
        raise HTTPException(status, detail)

    def _limited(self, device_id):
        q, now = self._rate.setdefault(device_id, deque()), time.time()
        while q and q[0] < now - RATE[1]:
            q.popleft()
        if len(q) >= RATE[0]:
            return True
        q.append(now)
        return False

    def _locked_for(self, addr):
        left = self._pair_lock.get(addr, 0) - time.time()
        return left if left > 0 else 0

    def _pair_failed(self, addr):
        q, now = self._pair_fails.setdefault(addr, deque()), time.time()
        while q and q[0] < now - 60:
            q.popleft()
        q.append(now)
        if len(q) >= PAIR_TRIES:
            self._pair_lock[addr] = now + PAIR_LOCKOUT_S
            q.clear()

    def _code_ok(self, code):
        p = self._pairing
        return bool(p and p[1] >= time.time() and hmac.compare_digest(_sha((code or "").strip()), p[0]))

    def _code_wrong(self):
        """One more wrong code against the live one, from any address: the PAIR_CODE_TRIES-th burns it (the window says so)."""
        p = self._pairing
        if not p or p[1] < time.time():
            return
        p[2] += 1
        if p[2] >= PAIR_CODE_TRIES:
            self._pairing = None
            _log(f"pairing code burned after {PAIR_CODE_TRIES} wrong tries")
            self.core.receipt(None, "remote.pair", "burned", {"wrong_tries": PAIR_CODE_TRIES, "route": "POST /remote/pair"})
            self.core.emit("PAIRING_ENDED", {"why": "burned", "wrong_tries": PAIR_CODE_TRIES}, persist=False)

    async def _device(self, request, limit=True):
        """The device behind `Authorization: Bearer <id>.<secret>`, or 401 {"detail": unknown | revoked | expired}; then the rate limit
        (limit=False: a route with a budget of its own, the screen view's input)."""
        scheme, _, cred = (request.headers.get("authorization") or "").partition(" ")
        did, _, secret = cred.strip().partition(".")
        if scheme.lower() != "bearer" or not did.isdigit() or not secret:
            self._refuse(request, "unknown", 401, "unknown")
        row = self.core.db.one("SELECT * FROM devices WHERE id=?", int(did))
        if not row:
            self._refuse(request, "unknown", 401, "unknown")
        digest, now = _sha(secret), time.time()
        if not hmac.compare_digest(digest, row.get("token_hash") or ""):
            if row.get("previous_hash") and hmac.compare_digest(digest, row["previous_hash"]):
                if (row.get("previous_until") or 0) < now:
                    self._refuse(request, "expired", 401, "expired")
            else:
                self._refuse(request, "unknown", 401, "unknown")
        if row.get("revoked_at"):
            self._refuse(request, "revoked", 401, "revoked")
        if limit and self._limited(row["id"]):
            self._refuse(request, "rate", 429, "too many requests")
        if now - self._seen.get(row["id"], 0) >= SEEN_EVERY_S:
            self._seen[row["id"]] = now
            app = request.headers.get("x-monday-app") or ""  # its version now (2026-12-23): only pairing said it, so an updated phone read as its first version
            named = {"app_version": app} if re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}\+\d{1,9}", app) else {}
            self.core.db.update("devices", "id", row["id"], last_seen=now, last_address=self._addr(request), **named)
        row["capabilities"] = self._caps(row)
        return row

    def _receipt(self, task_id, tool, status, device, route, **more):
        self.core.receipt(task_id, tool, status, {"device": device.get("name"), "route": route, **more})

    def _input_receipt(self, device_id):
        """The owner's taps and scrolls from one phone since its last receipt, in one (POST /remote/screen/input)."""
        log = self._input_log[device_id]
        if log["later"]:
            log["later"].cancel()
        if log["counts"]:
            self._receipt(None, "remote.input", "done", log["device"], "POST /remote/screen/input", counts=dict(log["counts"]))
        log.update(since=time.time(), counts={}, later=None)

    # -- the phone's shapes (lib/core/models.dart) -----------------------------------------------------------------------------------
    @staticmethod
    def _skip(m):
        meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
        return (m.get("source") == TEST_SOURCE or meta.get("chatroom") or m.get("kind") == "permission"
                or (m.get("kind") == "system" and meta.get("quiet")))

    @staticmethod
    def _test(t):
        """A preflight task (Monday.TEST): never on the phone, like its messages (2026-10-31: its "READY" tasks were in the list)."""
        return (t or {}).get("source") == TEST_SOURCE

    @staticmethod
    def _message(m):
        meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
        role = "user" if m.get("role") == "user" else "system" if m.get("kind") == "system" else "assistant"
        text = m.get("text") or ""
        if m.get("kind") == "task" and not text:
            t = m.get("task") if isinstance(m.get("task"), dict) else {}
            text = t.get("title") or m.get("task_title") or t.get("prompt") or m.get("task_prompt") or ""
        return {"id": m["id"], "role": role, "text": text, "ts": m.get("created_at"), "task_id": m.get("task_id"),
                "source": m.get("source") or "", "model": writer(meta.get("model")), "bot": meta.get("bot") or None,  # (one of the owner's bots said it)
                "reply_to": meta.get("reply_to"),  # the prompt this row answers: the phone's Prompts (docs/adr/0023)
                "intent": meta.get("intent") if role == "user" else None,  # set once the PC took the prompt up (ROUTED)
                # (2026-12-18, Phase 6) its reactions; a new version of an earlier message (edit_of: the first one's id), or one replaced
                "reactions": [e for e in meta.get("reactions") or [] if isinstance(e, str)], "edit_of": meta.get("edit_of"), "hides": [i for i in meta.get("after") or [] if isinstance(i, int)],  # (said after the old version)
                "superseded": bool(meta.get("superseded")),
                "options": [o for o in meta.get("options") or [] if role == "assistant" and isinstance(o, str)][:8],  # a question's answers: buttons on the phone (2026-12-28)
                # an answer's own files (2026-12-24: a presentation it made, a screenshot, their last photo), fetched by /remote/files/get, which has the last word on each
                "files": [{"name": f.get("name") or Path(f["path"]).name, "path": f["path"], "size": f.get("size"), "mime": f.get("mime") or ""}
                          for f in meta.get("attachments") or [] if role == "assistant" and isinstance(f, dict) and f.get("path")][:6]}

    @staticmethod
    def _progress(steps):
        steps = [s for s in steps or [] if isinstance(s, dict)]
        total = max((s.get("total") or 0 for s in steps), default=0)
        return {"done": sum(1 for s in steps if s.get("status") == "done"), "total": total} if total else None

    @staticmethod
    def _step(s):
        status = STEP_WORDS.get(s.get("status"), "pending")
        v = s.get("verified")
        verified = ("true" if v is True else "false" if v is False else "unknown") if status in ("done", "failed") else None
        ms = s.get("ms")
        return {"n": s.get("index"), "tool": s.get("tool"), "action": s.get("action"), "target": s.get("target"), "label": plain_step(s.get("label")) or None,
                "status": status,
                "verified": verified, "took": round(ms / 1000, 3) if isinstance(ms, (int, float)) else None}

    def _task(self, t):
        steps = [s for s in (t.get("steps") or []) if isinstance(s, dict)]
        from .router import AGENT_NAMES
        plan = [p for p in (t.get("plan") or []) if isinstance(p, dict)]  # an agent's to-do (docs/adr/0029): its rows, and the count from it
        return {"id": t["id"], "prompt": t.get("prompt") or t.get("title") or "", "status": STATUS_WORDS.get(t.get("status"), str(t.get("status") or "").lower()),
                "agent": t.get("agent") or "", "who": AGENT_NAMES.get(t.get("agent"), t.get("agent")) or "", "started": t.get("started_at"), "ended": t.get("finished_at"), "result": _text(t.get("result")),
                "error": t.get("error"), "steps": [self._step(s) for s in steps], "source": t.get("source") or "",
                "plan": [{"n": p.get("index"), "label": p.get("label"), "status": p.get("status")} for p in plan],
                "progress": {"done": sum(1 for p in plan if p.get("status") == "done"), "total": len(plan)} if plan else self._progress(steps),
                "tests_line": (tests_line(t) or (None,))[0],  # what Monday's own look at its tests found (never a hidden test itself)
                "now": t.get("current_action") or None,  # what Monday is doing right now (docs/adr/0023)
                "verdict": feedback.verdict_of(self.core.db, t["id"]),  # the owner's 👍 / 👎 on it, if any (2026-12-01)
                "files": [str(f.get("path") if isinstance(f, dict) else f)[:300] for f in (t.get("files_changed") or [])[:FILES_SHOWN]]}  # what it made or changed

    @staticmethod
    def _approval(p):
        what = p.get("title") or ""
        if p.get("detail"):
            what = f"{what}: {_words(p['detail'])}" if what else _words(p["detail"])
        return {"id": str(p["id"]), "task_id": p.get("task_id"), "what": what, "risk": p.get("risk"), "asked_at": p.get("created_at"),
                "agent": p.get("who") or p.get("agent")}

    @staticmethod
    def _kind(run):
        route = getattr(run, "route", None) or {}
        if route.get("bot"):
            return "bot"
        if route.get("tool") == "research" or route.get("kind") == "research":
            return "research"
        return "coder" if getattr(run, "agent", "") in CODERS else "computer"

    def agents(self):
        """The island's real rows for the phone: what runs now, what just finished (RECENT_S), the bots, the owner's own sessions."""
        core, db, now = self.core, self.core.db, time.time()
        pending = {p["task_id"] for p in db.all("SELECT task_id FROM permissions WHERE status='PENDING'")}
        try:
            from .router import AGENT_NAMES
        except Exception:
            AGENT_NAMES = {}
        rows = []
        runs = getattr(core, "runs", {})
        for tid, run in reversed(list(runs.items())):
            t = db.task(tid) or {}
            if self._test(t):
                continue
            steps = [s for s in (t.get("steps") or []) if isinstance(s, dict)]
            last = steps[-1] if steps else {}
            waiting = tid in pending
            rows.append({"id": tid, "name": (getattr(run, "route", None) or {}).get("bot") or AGENT_NAMES.get(run.agent, run.agent),
                         "kind": self._kind(run), "task_id": tid,
                         "state": "waiting" if waiting or str(getattr(run, "status", "")).startswith("WAITING") else "working",
                         "step": t.get("current_action") or plain_step(last.get("label")), "tool": last.get("tool") or "", "waiting": waiting,
                         "progress": self._progress(steps), "result": None, "error": None})
        for t in db.all("SELECT * FROM tasks WHERE finished_at > ? AND status IN ('COMPLETED','FAILED','CANCELLED','INTERRUPTED') "
                        "AND COALESCE(source, '') != ? ORDER BY finished_at DESC LIMIT 10", now - RECENT_S, TEST_SOURCE):
            if t["id"] in runs:
                continue
            route = t.get("route") if isinstance(t.get("route"), dict) else {}
            rows.append({"id": t["id"], "name": route.get("bot") or AGENT_NAMES.get(t.get("agent"), t.get("agent")),
                         "kind": "bot" if route.get("bot") else "coder" if t.get("agent") in CODERS else "computer", "task_id": t["id"],
                         "state": "done" if t["status"] == "COMPLETED" else "failed", "step": t.get("current_action") or "", "tool": "",
                         "waiting": False, "progress": self._progress(t.get("steps")), "result": _text(t.get("result")),
                         "error": why_first(t.get("error")) or ("Stopped" if t["status"] in ("CANCELLED", "INTERRUPTED") else None)})
        try:
            from . import bots
            for b in bots.all_(db):
                st = bots.status(db, b)
                last = st.get("last") or {}
                if st["state"] != "idle" and last.get("id") in runs:
                    continue  # its task's own row says it
                rows.append({"id": f"bot:{b['name']}", "name": b["name"], "kind": "bot", "task_id": last.get("id") if st["state"] != "idle" else None,
                             "state": st["state"], "step": last.get("title") or "", "tool": b.get("agent") or "", "waiting": st["state"] == "waiting",
                             "progress": None, "result": None, "error": None})
        except Exception as e:  # bots are a window feature; without them the list is still right
            _log(f"bots not listed: {e!r}"[:200])
        asking = {a["key"]: a for a in getattr(core, "asks", {}).values() if a["decision"] is None and a.get("key")}  # who waits for the owner now
        for w in getattr(core, "watched", None) or []:
            ask = asking.get(w.get("key"))
            rows.append({"id": f"watched:{w.get('key')}", "name": w.get("name") or w.get("agent") or "Session", "kind": "watched", "task_id": None,
                         "state": "waiting" if ask else w.get("state") if w.get("state") in ("working", "done", "idle") else "idle",
                         "step": asks_mod.phone_view(ask)["what"] if ask else (w.get("title") or "").removeprefix(f"{w.get('name')} · "),  # (its name stands above)
                         "tool": w.get("agent") or "", "waiting": bool(ask), "progress": None, "result": None, "error": None})
        return rows

    # -- Home (2026-12-02) --------------------------------------------------------------------------------------------------------------
    @staticmethod
    def _plan_files():
        from . import usage, watch
        return usage.claude_feed(), usage.relay_on(), watch.plan_use()

    def _plans(self, now):
        """Claude Code's and Codex's plan limits from the files they left on this PC, as the notch's limits card words them, each with its age.
        Never usage.read_all, which runs CLIs and asks the network. A tool that isn't installed has no card; one Core hasn't looked at yet
        only when its file says something."""
        from . import usage as U
        feed, relay, plans = (self.plan_files or self._plan_files)()
        tools, out = {t["key"]: t for t in self.core.ai_tools or []}, []
        for key, c in (("claude_code", U.claude_code(tools.get("claude_code"), now, feed, relay)), ("codex", U.codex(plans, tools.get("codex"), now))):
            if tools[key].get("installed") if key in tools else c["windows"]:
                words, dot = U.STATUS[c["status"]]
                out.append({"name": c["name"], "plan": c["plan"], "status": c["status"], "words": words, "dot": dot, "note": c["note"],
                            "age": U.age_words(c, now),
                            "windows": [{"name": w["name"], "used": U.percent(w), "value": U.value_words(w), "heat": U.heat(U.percent(w)),
                                         "resets": U.reset_words(w["resets_at"], now)} for w in c["windows"]]})
        return out

    def _decisions(self, limit, before=None):
        """The owner's past answers, newest first: the words /remote/approvals gave, how it ended and by whom ("timeout" and "task-ended" are
        nobody's answer: EXPIRED). Preflight's are left out."""
        rows = self.core.db.all("SELECT p.* FROM permissions p LEFT JOIN tasks t ON t.id = p.task_id WHERE p.status IN ('GRANTED', 'DENIED', 'EXPIRED') "
                                "AND COALESCE(t.source, '') != ? AND p.id < ? ORDER BY p.id DESC LIMIT ?", TEST_SOURCE, max(0, min(before or 2 ** 62, 2 ** 62)), limit)
        out = []
        for p in rows:
            a = self._approval(p)
            out.append({**a, "what": a["what"][:DECISION_WORDS], "status": p["status"], "decided_at": p["decided_at"], "by": p["decided_by"] or ""})
        return out

    async def home(self):
        """What Core already holds, for the phone's Home. A part that can't be read is null (the phone doesn't show it), never a 0."""
        core, now = self.core, time.time()
        if self._home and now - self._home["at"] < HOME_S:
            return self._home
        out = dict.fromkeys(("usage", "week", "today", "decisions", "tools", "tools_at")) | {"at": now}
        try:
            out["usage"] = await asyncio.to_thread(self._plans, now)
        except Exception as e:
            _log(f"home: no plan limits: {e!r}"[:200])
        try:  # (on the loop, as the window's own Statistics: the database's one connection is the loop's)
            s = core.stats("week")
            out["week"] = {"requests": s["requests"]["total"], "spoken": s["requests"]["spoken"], "done": s["tasks"]["done"], "failed": s["tasks"]["failed"],
                           "worked_s": s["tasks"]["worked_s"], "granted": s["approvals"]["granted"], "denied": s["approvals"]["denied"]}
            out["today"] = {k: s["days"][-1][k] for k in ("requests", "done", "failed")}
        except Exception as e:
            _log(f"home: no numbers: {e!r}"[:200])
        try:
            out["decisions"] = self._decisions(2)
        except Exception as e:
            _log(f"home: no decisions: {e!r}"[:200])
        if core.ai_tools is not None:  # Core's last look, with its time; this never starts one (Monday.ai_tools_list does)
            out["tools"] = [{"name": t.get("name") or t["key"], "status": t.get("status") or ""} for t in core.ai_tools if t.get("installed")]
            out["tools_at"] = core.ai_tools_at
        self._home = out
        return out

    def _can_unlock(self):
        """The PC is locked now, and its owner set up that Monday may open it (docs/adr/0072): the phone shows its “Unlock my PC”."""
        from . import jev, unlock
        return unlock.state()[0] is True and unlock.set_up() is not None and unlock.password(jev.ROOT / ".env") is not None

    async def _changes(self, t):
        """A task's changed files for the phone: the name, and the lines added and removed since the last commit when git can say (null when it
        can't). No line of a file, no folder; a key, token or credential file isn't named either."""
        root = Path(t["project_path"]) if t.get("project_path") else None
        files = []
        for f in (t.get("files_changed") or [])[:CHANGES_MAX]:
            p = Path(str(f.get("path") if isinstance(f, dict) else f))
            if not p.name or SECRET_FILE.match(p.name) or any(x.lower() in SECRET_DIR for x in p.parts[:-1]):
                continue
            inside = None
            if root:
                try:
                    inside = Path(os.path.abspath(root / p)).relative_to(os.path.abspath(root)).as_posix()
                except ValueError:
                    pass  # not in the project: git has no say
            files.append((p.name, inside))
        counts, asked = {}, [i for _, i in files if i]
        if asked:
            from . import probes
            # a project's own .git can name programs (a file monitor, a hook, a filter): counting runs none of them, and writes no index under an agent at work
            git = ("git", "--literal-pathspecs", "-c", "core.fsmonitor=false", "-c", "diff.autoRefreshIndex=false", "-C", str(root))
            code, out, _ = await probes.run(*git, "check-attr", "-z", "filter", "--", *asked, timeout=30)
            said = out.split("\0") if code == 0 else []  # path, "filter", its value, path, …
            asked = [path for path, value in zip(said[::3], said[2::3]) if value in ("unspecified", "unset")]  # (a filtered file: no number)
        if asked:  # (without a path git would count the whole repository)
            code, out, _ = await probes.run(*git, "diff", "--numstat", "-z", "--relative", "--no-renames", "--no-ext-diff", "--no-textconv",
                                            "--ignore-submodules=all", "HEAD", "--", *asked, timeout=30)
            for row in out.split("\0") if code == 0 else []:
                n = row.split("\t", 2)
                if len(n) == 3 and n[0].isdigit() and n[1].isdigit():  # ("-" for a binary file)
                    counts[n[2].lower()] = (int(n[0]), int(n[1]))
        return [{"name": name, "added": (counts.get((i or "").lower()) or (None, None))[0], "removed": (counts.get((i or "").lower()) or (None, None))[1]}
                for name, i in files]

    # -- the event stream ---------------------------------------------------------------------------------------------------------------
    def _frames(self, ev):
        """One bus event -> the SSE frames the phone gets (none for a type it doesn't show), the data translated to its shapes."""
        core, typ, d = self.core, ev.get("type"), ev.get("data") or {}
        if typ in PERMISSION_ENDS or typ in ("TASK_COMPLETED", "TASK_FAILED"):
            self._home = None  # Home's numbers changed
        if typ == "MESSAGE_CREATED":
            m = d.get("message") or {}
            if not m or self._skip(m):
                return []
            meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
            out = {**self._message(m), "client_id": m.get("client_id"),
                   "replaces": placeholder_id(meta["stream_id"]) if meta.get("stream_id") else None}
        elif typ == "MESSAGE_UPDATED":  # its reactions changed (2026-12-18)
            m = d.get("message") or {}
            if not m or self._skip(m):
                return []
            out = self._message(m)
        elif typ == "MESSAGE_DELTA":
            if d.get("chatroom") or not d.get("stream_id"):
                return []
            out = {"message_id": placeholder_id(d["stream_id"]), "delta": d.get("delta") or "", "model": d.get("model"), "done": False,
                   "reply_to": d.get("reply_to")}
        elif typ in TASK_SHOWN:
            view = d.get("task") if typ in TASK_TYPES and isinstance(d.get("task"), dict) else (core.task_view(ev.get("task_id")) if ev.get("task_id") else None)
            if not view or self._test(view):
                return []
            typ = "TASK_PROGRESS" if typ in ("TASK_STEP", "TASK_PLAN", "TASK_TESTS") else typ
            out = self._task(view)
        elif typ == "PERMISSION_REQUIRED":
            if not isinstance(d.get("permission"), dict):
                return []
            out = self._approval(d["permission"])
        elif typ in PERMISSION_ENDS:
            p = d.get("permission") if isinstance(d.get("permission"), dict) else {}
            if p.get("id") is None:
                return []
            typ = "PERMISSION_EXPIRED" if p.get("status") == "EXPIRED" else typ
            out = {"id": str(p["id"])}
        elif typ == "AGENT_ASK":  # one of the owner's own agents asks (docs/adr/0055)
            a = getattr(core, "asks", {}).get((d.get("ask") or {}).get("id"))
            if not a or a["decision"] is not None:
                return []
            typ, out = "ASK", asks_mod.phone_view(a)
        elif typ == "AGENT_ASK_DONE":
            typ, out = "ASK_DONE", {"id": d.get("id"), "decision": d.get("decision")}
        elif typ == "ROUTED":  # the PC took a prompt up (2026-11-12): the phone shows WORKING from the PC's word, never from a timer of its own
            r = d.get("route") or {}
            if not r.get("message_id") or r.get("chatroom"):
                return []
            typ, out = "PROMPT_ROUTED", {"message_id": r["message_id"], "intent": r.get("intent") or "", "parts": len(r.get("parts") or []) or None}
        elif typ == "CORE_STATE":
            out = {"state": d.get("state"), "tasks_running": self._running()}
        elif typ == "NOTICE":  # what the phone rings with (core/notices.py)
            out = self._notice(d)
        elif typ == "DEVICE_REVOKED":
            out = {"device_id": d.get("device_id")}
        elif typ == "MCP_CHANGED":  # the phone's MCP page reloads on it: its state and tool count only, never an error's text
            out = {"id": d.get("id"), "state": d.get("state"), "tools": d.get("tools")}
        elif typ == "MODEL_CHANGED":  # the phone sees the selected registry id and label, never provider credentials
            out = {k: d.get(k) for k in ("chat_model", "previous", "label", "remote")}
        elif typ == "DEVICE_CHANGED":  # this phone's permissions, changed on the PC (_stream sends it to that device only)
            typ, out = "CAPABILITIES", {"capabilities": d.get("capabilities") or {}}
        else:
            return []
        return [_sse(ev.get("id"), typ, {"type": typ, "id": ev.get("id"), "ts": ev.get("ts"), "task_id": ev.get("task_id"), "data": out})]

    @staticmethod
    def _notice(d):
        return {k: d.get(k) or "" for k in ("key", "kind", "title", "text")}

    def _agents_frame(self):
        return _sse(None, "AGENTS", {"type": "AGENTS", "id": None, "ts": time.time(), "task_id": None, "data": {"agents": self.agents()}})

    async def _stream(self, device, last):
        core, did = self.core, device["id"]
        q = core.bus.subscribe()
        self._streams.setdefault(did, set()).add(q)
        try:
            yield "retry: 3000\n\n"
            seen = 0
            if last is not None:
                seen = min(int(last), (core.db.one("SELECT MAX(id) AS m FROM events") or {}).get("m") or 0)  # (a phone may know a database that was replaced)
                newest = {r["task_id"]: r["m"] for r in core.db.all(  # each task once, as its last event says it (2026-12-25: every old step was sent)
                    f"SELECT task_id, MAX(id) AS m FROM events WHERE id>? AND type IN ({','.join('?' * len(TASK_SHOWN))}) GROUP BY task_id", seen, *TASK_SHOWN)}
                while rows := core.db.events_after(seen):  # 500 at a time until it has caught up (2026-12-24: only the first 500 left a hole in its chat)
                    for ev in rows:
                        seen = ev["id"]
                        if ev["type"] in TASK_SHOWN and seen < newest.get(ev["task_id"], 0):
                            continue
                        for frame in self._frames({"id": ev["id"], "type": ev["type"], "ts": ev["ts"], "task_id": ev["task_id"], "data": ev["data"]}):
                            yield frame
                    await asyncio.sleep(0)
            yield _sse(None, "HELLO", {"type": "HELLO", "id": None, "ts": time.time(), "task_id": None,
                                       "data": {"state": core.state, "name": core.name, "replayed_to": seen, "tasks_running": self._running()}})
            agents_at, agents_due = 0.0, False
            while True:
                if getattr(q, "overflowed", False):
                    return  # the phone reconnects with Last-Event-ID
                wait = max(0.0, min(SSE_PING_S, agents_at + AGENTS_EVERY_S - time.time())) if agents_due else SSE_PING_S
                try:
                    ev = await asyncio.wait_for(q.get(), wait)
                except asyncio.TimeoutError:
                    if agents_due and time.time() >= agents_at + AGENTS_EVERY_S:
                        agents_at, agents_due = time.time(), False
                        yield self._agents_frame()
                    else:
                        yield ": ping\n\n"
                    continue
                typ = ev.get("type")
                if typ == CLOSE:
                    return
                if typ == "DEVICE_REVOKED":
                    if (ev.get("data") or {}).get("device_id") != str(did):
                        continue  # another device's
                    for frame in self._frames(ev):
                        yield frame
                    return
                if typ == "DEVICE_CHANGED" and (ev.get("data") or {}).get("device_id") != str(did):
                    continue  # another device's permissions
                if ev.get("id") and ev["id"] <= seen:
                    continue
                for frame in self._frames(ev):
                    yield frame
                if typ and (typ.startswith("TASK_") or typ.startswith("AGENT_")):
                    if time.time() - agents_at >= AGENTS_EVERY_S:
                        agents_at, agents_due = time.time(), False
                        yield self._agents_frame()
                    else:
                        agents_due = True
        finally:
            core.bus.unsubscribe(q)
            self._streams.get(did, set()).discard(q)

    def _addresses(self):
        """Where this PC answers now: its LAN addresses (a VPN's among them) and the tunnel's; hello carries it, the phone keeps it."""
        return {"lan": [f"https://{ip}:{self.port}" for ip in lan_ips()], "public": self.public}

    # -- the screen (docs/adr/0031): what the PC shows, as JPEG frames, to a phone with control -----------------------------------------
    def _frame(self, w, q):
        """One JPEG of the screen now (every display), at most `w` wide with its aspect, quality `q`; -> (bytes, (width, height))."""
        from io import BytesIO
        grab = self.grab
        if grab is None:
            from . import computer
            grab = computer.grab
        im = grab().convert("RGB")
        im.thumbnail((w, w * 4))  # (the width bounds it)
        out = BytesIO()
        im.save(out, "JPEG", quality=q, optimize=True)
        return out.getvalue(), im.size

    async def _screen(self, device, w, q, every):
        """The frames, one every `every` s, until the phone hangs up, the owner stops it or takes its right away (`watch_stop`), or the
        listener stops, which cancels every response."""
        row = self.core.db.one("SELECT * FROM devices WHERE id=?", device["id"])  # (its right again, now that the pictures begin: from here on
        if not row or row.get("revoked_at") or not self._caps(row)["control"] or self._watch_held_for(device["id"]):  # watch_stop finds them)
            return
        n, stop = 0, asyncio.Event()
        self._watch_add(device, stop)
        _log(f"screen: {device.get('name')} watches ({w} px wide, every {every} s)")

        async def rest(s):  # (a wait that Stop ends)
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stop.wait(), s)
        try:
            while not stop.is_set():
                try:
                    jpeg, size = await asyncio.to_thread(self._frame, w, q)
                except Exception as e:  # no frame now (a secure desktop, no display): said, tried again
                    _log(f"screen: no frame: {e!r}"[:200])
                    await rest(max(every, 1.0))
                    continue
                if stop.is_set():  # (stopped while this one was made: it isn't sent)
                    break
                n += 1
                yield (f"--{SCREEN_BOUNDARY}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(jpeg)}\r\nX-Frame: {n}\r\n"
                       f"X-Size: {size[0]}x{size[1]}\r\n\r\n".encode() + jpeg + b"\r\n")
                await rest(every)
            yield f"--{SCREEN_BOUNDARY}--\r\n".encode()
        finally:
            self._watch_drop(device, stop)
            _log(f"screen: {device.get('name')} stopped watching after {n} frame{'' if n == 1 else 's'}")

    # who watches, and the owner's Stop (2026-12-23, docs/adr/0057). One phone can have two streams (its page and its small window): it counts once
    def _watch_add(self, device, stop):
        did = str(device["id"])
        if new := did not in self._watch:
            self._watch[did] = {"id": did, "name": device.get("name") or "A phone", "since": time.time(), "stops": set()}
        self._watch[did]["stops"].add(stop)
        if new:
            self._watch_tell("started")

    def _watch_drop(self, device, stop):
        """A stream ended by itself: the phone's last one counts for WATCH_OFF_S more, so the sign doesn't blink while its app comes back."""
        w = self._watch.get(str(device["id"]))
        if not w or stop not in w["stops"]:
            return  # (watch_stop's doing: told already)
        w["stops"].discard(stop)
        if not w["stops"]:
            try:
                asyncio.get_running_loop().call_later(WATCH_OFF_S, self._watch_gone, w)
            except RuntimeError:
                self._watch_gone(w)

    def _watch_gone(self, w):
        if self._watch.get(w["id"]) is w and not w["stops"]:
            del self._watch[w["id"]]
            self._watch_tell("phone")

    def watching(self):
        """{"phones": [who watches the screen now, since when], "held": [who was stopped, until when]}, for the window and the notch."""
        held = [{**h} for did, h in list(self._watch_held.items()) if self._watch_held_for(did)]
        return {"phones": [{k: w[k] for k in ("id", "name", "since")} for w in self._watch.values()], "held": held}

    def _watch_tell(self, why):
        self.core.emit("PHONE_WATCH", {"on": bool(self._watch), **self.watching(), "why": why}, persist=False)

    def _watch_held_for(self, device_id):
        """Until when the owner's Stop keeps this phone out, or None."""
        h = self._watch_held.get(str(device_id))
        if h and h["until"] <= time.time():
            del self._watch_held[str(device_id)]
            h = None
        return h and h["until"]

    def watch_stop(self, device_id=None, by="window", hold=True, why="stopped"):
        """Every picture to that phone ends now (None: to every phone watching). hold: the owner's Stop, which also keeps it out for WATCH_HOLD_S;
        without: its right went (revoked, "May control this PC" off), and every request looks at that itself."""
        told = False
        for did in [str(device_id)] if device_id is not None else list(self._watch):
            w = self._watch.pop(did, None)
            for s in w["stops"] if w else ():
                s.set()
            told = told or bool(w)
            row = w or (self.core.db.one("SELECT id, name FROM devices WHERE id=?", int(did)) if hold else None)
            if not hold:
                told = self._watch_held.pop(did, None) is not None or told
            elif row:
                told = True
                self._watch_held[did] = {"id": did, "name": row["name"] or "A phone", "until": time.time() + WATCH_HOLD_S}
                self._receipt(None, "remote.screen", "stopped", row, "POST /api/remote/watching", by=by, minutes=WATCH_HOLD_S // 60)
                with contextlib.suppress(RuntimeError):  # (the page that says "Stopped until" hears when that is over)
                    asyncio.get_running_loop().call_later(WATCH_HOLD_S + 0.5, lambda did=did: did in self._watch_held and not
                                                          self._watch_held_for(did) and self._watch_tell("allowed"))
        if told:
            self._watch_tell(why)

    def watch_again(self, device_id):
        """The owner lets a stopped phone watch again: its app is back by itself."""
        if self._watch_held.pop(str(device_id), None):
            self._watch_tell("allowed")

    def _held_out(self, device):
        """423 while the owner's Stop holds: no receipt each time (the app asks again by itself)."""
        if until := self._watch_held_for(device["id"]):
            raise HTTPException(423, f"Stopped on the PC. It can watch again at {time.strftime('%H:%M', time.localtime(until))}.")

    # -- the sub-application: the allow-list ----------------------------------------------------------------------------------------------
    def _build(self):
        app = FastAPI(title="Monday phone", docs_url=None, redoc_url=None, openapi_url=None)
        app.add_middleware(_Nosniff)
        core = self.core
        db = core.db
        device_of = self._device

        async def dev(request: Request):
            return await device_of(request)

        @app.get("/remote/ping")
        async def ping():
            return Response(status_code=204)

        @app.get("/remote/identity")
        async def identity():
            """Before pairing, no credential: the certificate this listener presents, which the phone checks against the code's check
            digits before it sends the secret (docs/adr/0033). Through ngrok the phone sees ngrok's certificate, so it asks here."""
            return {"fingerprint": self.fingerprint, "pairing": 2}

        @app.post("/remote/pair")
        async def pair(body: PairIn, request: Request):
            addr = self._addr(request)
            left = self._locked_for(addr)
            if left:
                self._refuse(request, "locked", 429, f"too many wrong codes: try again in {int(left) + 1} s")
            code = (body.code or "").strip()
            if not self._code_ok(code):
                self._pair_failed(addr)
                self._code_wrong()
                if len(code) == 8 and code.isdigit():  # a companion from before 2026-11-12 sends the code unverified: it may not pair
                    self._refuse(request, "old_app", 401, "This companion app is too old to pair safely: update it, then use a new code.")
                self._refuse(request, "wrong_code", 401, "wrong or expired code")
            self._pairing = None  # single use
            secret, now = secrets.token_urlsafe(32), time.time()
            name = " ".join(body.name.split())[:NAME_MAX] or "Phone"
            caps = {k: True for k in CAPABILITIES}
            did = db.insert("devices", token_hash=_sha(secret), name=name, platform=body.platform.strip()[:40], app_version=body.app_version.strip()[:40],
                            capabilities=caps, created_at=now, last_seen=now, last_address=addr)
            core.receipt(None, "remote.pair", "success", {"device": name, "platform": body.platform.strip()[:40], "route": "POST /remote/pair"})
            core.emit("PAIRING_ENDED", {"why": "paired", "device": name}, persist=False)
            lan = lan_ips()
            return {"device_id": str(did), "secret": secret, "pc": self.pc(), "fingerprint": self.fingerprint,
                    "addresses": {"lan": f"https://{lan[0]}:{self.port}" if lan else None, "lans": [f"https://{ip}:{self.port}" for ip in lan],
                                  "public": self.public}, "capabilities": caps}

        @app.get("/remote/hello")
        async def hello(request: Request):
            d = await dev(request)
            return {"ok": True, "pc": self.pc(), "state": core.state, "tasks_running": self._running(), "capabilities": d["capabilities"],
                    "time": time.time(), "addresses": self._addresses()}

        @app.get("/remote/models")
        async def models(request: Request):
            await dev(request)
            reg = await core.models(wait=False)
            shown = ("id", "provider", "provider_label", "name", "where", "available", "vision", "tools", "thinking", "for_chat", "detail", "selected")
            return {"selected": reg.get("selected"), "previous": reg.get("previous"), "effective": reg.get("effective"),
                    "effective_id": reg.get("effective_id"), "internet": reg.get("internet"),
                    "models": [{k: row.get(k) for k in shown} for row in reg.get("models", [])]}

        @app.post("/remote/models/select")
        async def select_model(body: ModelSelectIn, request: Request):
            d = await dev(request)
            if not d["capabilities"]["control"]:
                self._refuse(request, "control", 403, "this phone may not change the chat model")
            choice = body.id.strip()[:200]
            if not choice:
                raise HTTPException(400, "Choose a model.")
            result = await core.select_model(choice, by=f"phone:{d['name']}")
            if not result.get("ok"):
                raise HTTPException(409, result.get("text") or "The model wasn't changed.")
            self._receipt(None, "remote.model", "selected", d, "POST /remote/models/select", model=choice)
            return result

        @app.post("/remote/command")
        async def command(body: CommandIn, request: Request):
            d = await dev(request)
            if not d["capabilities"]["control"]:
                self._refuse(request, "control", 403, "this phone may not send commands")
            text = body.text.strip()
            if not text:
                raise HTTPException(400, "empty")
            if len(text) > TEXT_MAX:
                raise HTTPException(413, f"This message is {len(text):,} characters; Monday takes up to {TEXT_MAX:,} at once. Nothing was "
                                         "sent: split it into parts, or put the long part in a file on the PC and name it.")
            client_id = (body.client_id or "").strip()[:64] or None
            try:
                r = await core.command(text, source=f"phone:{d['name']}", client_id=client_id,
                                       **({"edit_of": body.edit_of} if body.edit_of is not None else {}))
            except ValueError as e:
                raise HTTPException(400, str(e))
            m = r.get("message")
            if not m:
                raise HTTPException(409, str(r.get("ignored") or "not accepted"))
            dup = bool(r.get("duplicate"))
            self._receipt(None, "remote.command", "duplicate" if dup else "accepted", d, "POST /remote/command", message_id=m["id"])
            return {"accepted": True, "message_id": m["id"], "task_id": m.get("task_id"), "duplicate": dup}

        @app.get("/remote/messages")
        async def messages(request: Request, limit: int = 50, before: int | None = None, after: int | None = None):
            await dev(request)
            limit = max(1, min(limit, 200))
            before, after = max(0, min(before or 2 ** 62, 2 ** 62)), None if after is None else max(0, min(after, 2 ** 62))  # (SQLite's whole numbers end at 2**63)
            if after is not None:
                rows = db.all(f"{MESSAGE_COLS}m.id > ? AND m.id < ?{MESSAGE_CUT} ORDER BY m.id LIMIT ?", after, before, TEST_SOURCE, limit)
            else:
                rows = db.all(f"{MESSAGE_COLS}m.id < ?{MESSAGE_CUT} ORDER BY m.id DESC LIMIT ?", before, TEST_SOURCE, limit)[::-1]
            latest = (db.one("SELECT MAX(id) AS m FROM messages") or {}).get("m") or 0
            return {"messages": [self._message(m) for m in rows], "latest_id": latest}

        @app.get("/remote/notices")
        async def notices(request: Request, since: int | None = None):
            """What the phone missed while it slept, oldest first, at most the newest NOTICES_MOST; without `since`, only where the list stands."""
            await dev(request)
            latest = (db.one("SELECT MAX(id) AS m FROM events WHERE type='NOTICE'") or {}).get("m") or 0
            rows = [] if since is None else db.all("SELECT id, ts, data FROM events WHERE type='NOTICE' AND id > ? ORDER BY id DESC LIMIT ?",
                                                   max(0, min(since, 2 ** 62)), NOTICES_MOST)[::-1]
            return {"latest": latest, "notices": [{**self._notice(r["data"] or {}), "id": r["id"], "ts": r["ts"]} for r in rows]}

        @app.get("/remote/search")
        async def search(request: Request, q: str = "", limit: int = 30):
            """History's search (2026-12-02): the messages and tasks the phone can page through anyway, newest first. (The server keeps no log
            of addresses, so none of the words.)"""
            await dev(request)
            q, n = q.strip(), max(1, min(limit, 50))
            if not 2 <= len(q) <= 200:
                raise HTTPException(400, "Search for 2 to 200 characters.")
            like = "%" + re.sub(r"([\\%_])", r"\\\1", q) + "%"
            found = db.all(f"{MESSAGE_COLS}m.text LIKE ? ESCAPE '\\'{MESSAGE_CUT} ORDER BY m.id DESC LIMIT ?", like, TEST_SOURCE, n)
            tasks = db.all("SELECT * FROM tasks WHERE (id LIKE ? ESCAPE '\\' OR title LIKE ? ESCAPE '\\' OR prompt LIKE ? ESCAPE '\\') AND COALESCE(source, '') != ? "
                           "AND id NOT IN (SELECT ref FROM side WHERE kind='task' AND deleted_at IS NOT NULL) ORDER BY created_at DESC LIMIT ?",
                           like, like, like, TEST_SOURCE, n)
            return {"messages": [self._message(m) for m in found], "tasks": [self._task(t) for t in tasks]}

        @app.post("/remote/chats/new")
        async def new_chat(request: Request):
            """The window's "New chat": a line in the thread from which the chat model starts afresh. It deletes nothing."""
            d = await dev(request)
            if not d["capabilities"]["control"]:
                self._refuse(request, "control", 403, "this phone may not start a new chat")
            m = core.new_chat()
            self._receipt(None, "remote.chat", "new", d, "POST /remote/chats/new", message_id=m["id"])
            return {"ok": True, "message_id": m["id"]}

        @app.get("/remote/tasks")
        async def tasks(request: Request, limit: int = 30):
            await dev(request)
            n = max(1, min(limit, 200))
            return {"tasks": [self._task(t) for t in db.tasks(None, n + 20) if not self._test(t)][:n]}  # (+20: room for preflight's)

        def task_or_404(tid):
            t = core.task_view(tid)
            if not t:
                raise HTTPException(404, "No such task.")
            return t

        @app.get("/remote/tasks/{tid}")
        async def task(tid: str, request: Request):
            await dev(request)
            return self._task(task_or_404(tid))

        @app.get("/remote/tasks/{tid}/changes")
        async def changes(tid: str, request: Request):
            await dev(request)
            t = db.task(tid)
            if not t or self._test(t):
                raise HTTPException(404, "No such task.")
            return {"files": await self._changes(t)}

        @app.post("/remote/tasks/{tid}/stop")
        async def stop(tid: str, request: Request):
            d = await dev(request)
            if not d["capabilities"]["control"]:
                self._refuse(request, "control", 403, "this phone may not stop tasks")
            task_or_404(tid)
            if not await core.stop_task(tid, by=f"phone:{d['name']}"):
                raise HTTPException(409, "That task is not running.")
            self._receipt(tid, "remote.stop", "requested", d, "POST /remote/tasks/{id}/stop")
            return {"ok": True}

        @app.post("/remote/tasks/{tid}/verdict")
        async def verdict(tid: str, body: VerdictIn, request: Request):
            """The owner's 👍 / 👎 on a finished task from its card (2026-12-01): evidence for learning (core/feedback.py), nothing more."""
            from .db import ENDED
            d = await dev(request)
            if not d["capabilities"]["control"]:
                self._refuse(request, "control", 403, "this phone may not rate tasks")
            t = db.task(tid)
            if not t:
                raise HTTPException(404, "No such task.")
            if t.get("status") not in ENDED:
                raise HTTPException(409, "That task hasn't finished yet.")
            fid = feedback.verdict(db, t, body.verdict, body.note, by=f"phone:{d['name']}")
            self._receipt(tid, "remote.verdict", "success", d, "POST /remote/tasks/{id}/verdict", verdict=body.verdict)
            return {"ok": True, "id": fid}

        @app.post("/remote/messages/{mid}/react")
        async def react(mid: int, body: ReactIn, request: Request):
            """A reaction on a message from the phone, on or off again (Monday.react; 2026-12-18, Phase 6)."""
            d = await dev(request)
            if not d["capabilities"]["control"]:
                self._refuse(request, "control", 403, "this phone may not react to messages")
            try:
                m = core.react(mid, body.emoji)
            except LookupError as e:
                raise HTTPException(404, str(e))
            except ValueError as e:
                raise HTTPException(400, str(e))
            return {"message": self._message(m)}

        @app.post("/remote/messages/{mid}/stop")
        async def stop_prompt(mid: int, request: Request):
            """One prompt's work stopped by its message id (2026-11-30): the answer being written for it and the tasks it started; the phone's
            prompt page sent a bare "stop" until then, which Monday had to guess about (Monday.stop_request)."""
            d = await dev(request)
            if not d["capabilities"]["control"]:
                self._refuse(request, "control", 403, "this phone may not stop tasks")
            n = await core.stop_request(mid, by=f"phone:{d['name']}")
            if not n:
                raise HTTPException(409, "Nothing of that prompt is running.")
            self._receipt(None, "remote.stop", "requested", d, "POST /remote/messages/{id}/stop")
            return {"ok": True, "stopped": n}

        @app.get("/remote/files")
        async def files_list(request: Request, path: str | None = None):
            """The PC's files for the phone (2026-11-30): no path, where to start; a path, that folder. Read only, never a secret."""
            d = await dev(request)
            if not d["capabilities"]["control"]:
                self._refuse(request, "control", 403, "this phone may not read the PC's files")
            if not path:
                return {"roots": await asyncio.to_thread(roots, core)}
            where, why = await asyncio.to_thread(readable, path)
            if not where:
                raise HTTPException(403 if "doesn't send" in why else 404, why)
            if not where.is_dir():
                raise HTTPException(400, "That's a file: download it instead.")
            return await asyncio.to_thread(listing, where)

        @app.get("/remote/files/get")
        async def files_get(path: str, request: Request):
            d = await dev(request)
            if not d["capabilities"]["control"]:
                self._refuse(request, "control", 403, "this phone may not read the PC's files")
            where, why = await asyncio.to_thread(readable, path)
            if not where:
                raise HTTPException(403 if "doesn't send" in why else 404, why)
            if not where.is_file():
                raise HTTPException(400, "That's a folder: open it instead.")
            size = where.stat().st_size
            if size > FILE_MAX:
                raise HTTPException(413, f"{where.name} is {size // 1048576} MB; the phone takes up to {FILE_MAX // 1048576} MB at once.")
            self._receipt(None, "remote.download", "sent", d, "GET /remote/files/get", name=where.name, size=size)
            return FileResponse(where, filename=where.name, media_type=mimetypes.guess_type(where.name)[0] or "application/octet-stream")

        @app.get("/remote/app")
        async def app_latest(request: Request):
            """The newest phone app waiting on the PC (2026-11-30): the phone updates itself from here, no cable."""
            await dev(request)
            a = await asyncio.to_thread(latest_apk)
            return {"version": a[1], "build": a[2], "size": a[0].stat().st_size} if a else {"version": None, "build": None, "size": None}

        @app.get("/remote/app/apk")
        async def app_apk(request: Request):
            d = await dev(request)
            a = await asyncio.to_thread(latest_apk)
            if not a:
                raise HTTPException(404, "No phone app is waiting on the PC.")
            self._receipt(None, "remote.app", "sent", d, "GET /remote/app/apk", version=f"{a[1]}+{a[2]}")
            return FileResponse(a[0], filename=a[0].name, media_type="application/vnd.android.package-archive")

        @app.get("/remote/approvals")
        async def approvals(request: Request):
            await dev(request)
            return {"pending": [self._approval(p) for p in db.all("SELECT * FROM permissions WHERE status='PENDING' ORDER BY id DESC")]}

        @app.get("/remote/decisions")
        async def decisions(request: Request, limit: int = 50, before: int | None = None):
            await dev(request)
            return {"decisions": self._decisions(max(1, min(limit, 200)), before)}

        @app.get("/remote/home")
        async def home(request: Request):
            d = await dev(request)
            return {**await self.home(), "can_unlock": d["capabilities"]["control"] and await asyncio.to_thread(self._can_unlock)}

        @app.get("/remote/projects")
        async def projects(request: Request):
            await dev(request)
            return {"projects": [p["name"] for p in db.all("SELECT name FROM projects ORDER BY name")]}  # names only, never where they are

        @app.post("/remote/approvals/{pid}/{decision}")
        async def decide(pid: int, decision: Literal["allow", "deny"], request: Request):
            d = await dev(request)
            p = db.one("SELECT * FROM permissions WHERE id=?", pid)
            if not p:
                raise HTTPException(404, "No such permission request.")
            if not d["capabilities"]["approve"]:  # the owner turned this phone's approvals off in Settings → Phone
                self._refuse(request, "approve", 403, "this phone may not answer approvals")
            if p["status"] != "PENDING":
                raise HTTPException(409, f"Already {p['status'].lower()}.")
            p = core.decide_permission(pid, decision == "allow", by=f"phone:{d['name']}")  # one ask, one answer; never "always"
            self._receipt(p.get("task_id"), "remote.decide", decision, d, "POST /remote/approvals/{id}/{decision}", permission_id=pid)
            return {"ok": True, "id": str(pid), "status": p.get("status")}

        @app.get("/remote/asks")
        async def asks(request: Request):
            await dev(request)
            return {"pending": [asks_mod.phone_view(a) for a in core.asks.values() if a["decision"] is None]}

        @app.post("/remote/asks/{aid}")
        async def ask_reply(aid: str, body: AskReplyIn, request: Request):
            d = await dev(request)
            a = core.asks.get(aid)
            if not a:
                raise HTTPException(404, "It isn't waiting any more.")
            if not d["capabilities"]["approve"]:
                self._refuse(request, "approve", 403, "this phone may not answer approvals")
            if a["decision"] is not None:
                raise HTTPException(409, "Already answered.")
            if body.decision == "allow" and a.get("questions") and not watch.answers_cover(a["questions"], body.answers):
                raise HTTPException(400, "Answer every question first.")
            if body.decision == "allow" and body.note.strip() and not a.get("can_note"):
                raise HTTPException(409, "A note can only go with Deny here. Clear it to allow.")
            ok, note = await core.ask_reply(aid, body.decision, body.answers, body.note, by=f"phone:{d['name']}")
            if not ok:
                raise HTTPException(409, "Already answered.")
            self._receipt(a.get("task"), "remote.ask", body.decision, d, "POST /remote/asks/{id}", agent=a["agent"], asked=a["tool"])
            return {"ok": True, "id": aid, "decision": body.decision, "note": note}

        @app.get("/remote/agents")
        async def agents(request: Request):
            await dev(request)
            return {"agents": self.agents()}

        # the owner's MCP servers (docs/adr/0016): what they are, their state, their tools and where they run (always this PC: a phone
        # starts nothing); switching one on or off needs the device's control. No command, address, header or secret ever goes to the phone.
        @app.get("/remote/mcp")
        async def mcp_list(request: Request):
            await dev(request)
            return {"summary": core.mcp.summary(), "servers": [mcp_view(v) for v in core.mcp.servers()]}

        @app.get("/remote/mcp/{sid}")
        async def mcp_one(sid: str, request: Request):
            await dev(request)
            try:
                v = core.mcp.view(sid, full=True)
            except KeyError:
                raise HTTPException(404, "No such MCP server.")
            return {**mcp_view(v), "tools": [{"name": t["name"], "description": (t.get("description") or "")[:300], "category": t["category_words"],
                                              "usable": t["usable"]} for t in v.get("tools") or []],
                    "resources": len(v.get("resources") or []), "prompts": [p.get("name") for p in v.get("prompts") or []]}

        @app.post("/remote/mcp/{sid}/enabled")
        async def mcp_enabled(sid: str, body: McpEnabledIn, request: Request):
            d = await dev(request)
            if not d["capabilities"]["control"]:
                self._refuse(request, "control", 403, "this phone may not switch integrations")
            if sid not in core.mcp.servers_cfg:
                raise HTTPException(404, "No such MCP server.")
            await core.mcp.set_enabled(sid, body.enabled)
            self._receipt(None, "remote.mcp", "on" if body.enabled else "off", d, "POST /remote/mcp/{id}/enabled")
            return mcp_view(core.mcp.view(sid))

        @app.post("/remote/rotate")
        async def rotate(request: Request):
            d = await dev(request)
            secret, now = secrets.token_urlsafe(32), time.time()
            db.update("devices", "id", d["id"], previous_hash=d["token_hash"], previous_until=now + ROTATE_GRACE_S, token_hash=_sha(secret),
                      rotated_at=now)
            self._receipt(None, "remote.rotate", "success", d, "POST /remote/rotate")
            return {"device_id": str(d["id"]), "secret": secret}

        @app.delete("/remote/devices/me")
        async def forget(request: Request):
            d = await dev(request)
            self.revoke(d["id"], by=f"phone:{d['name']}")
            return {"ok": True}

        @app.get("/remote/screen")
        async def screen(request: Request, w: int = SCREEN_W, q: int = SCREEN_Q, every: float = SCREEN_EVERY_S):
            d = await dev(request)
            if not d["capabilities"]["control"]:
                self._refuse(request, "control", 403, "this phone may not watch the screen")
            self._held_out(d)
            w, q, every = max(240, min(int(w), SCREEN_W_MAX)), max(30, min(int(q), 85)), max(SCREEN_EVERY_MIN_S, min(float(every), 5.0))
            self._receipt(None, "remote.screen", "watching", d, "GET /remote/screen", width=w, every=every)
            return StreamingResponse(self._screen(d, w, q, every), media_type=f"multipart/x-mixed-replace; boundary={SCREEN_BOUNDARY}",
                                     headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

        @app.post("/remote/screen/input")
        async def screen_input(body: ScreenInputIn, request: Request):
            """The owner's own hands on the PC from the screen view (2026-11-13): a tap clicks there, a drag scrolls there. Like their
            mouse, not an agent's step: no approval asked, but only for a device with `control`, never on the lock screen, its own rate,
            and receipts with the counts. The point is a fraction of the picture, which is the whole virtual desktop (computer.grab)."""
            d = await device_of(request, limit=False)
            if not d["capabilities"]["control"]:
                self._refuse(request, "control", 403, "this phone may not control the PC")
            self._held_out(d)
            q, now = self._inputs.setdefault(d["id"], deque()), time.time()
            while q and q[0] < now - INPUT_RATE[1]:
                q.popleft()
            if len(q) >= INPUT_RATE[0]:
                self._refuse(request, "rate", 429, "too many taps and scrolls at once")
            q.append(now)
            if not (0.0 <= body.x <= 1.0 and 0.0 <= body.y <= 1.0):
                raise HTTPException(400, "That point is outside the picture.")
            keys = tuple(re.sub(r"\s+", "", k.lower()) for k in body.keys)
            if body.kind == "text" and not 0 < len(body.text) <= SCREEN_TEXT_MAX:
                raise HTTPException(400, f"Nothing to type, or more than {SCREEN_TEXT_MAX} characters at once.")
            if body.kind == "key" and keys not in SCREEN_KEYS:
                raise HTTPException(400, f"That key isn't one the phone can press: {'+'.join(keys) or 'none'}.")
            if body.kind == "key" and not 1 <= body.times <= KEY_TIMES_MAX:
                raise HTTPException(400, f"A key can be pressed 1 to {KEY_TIMES_MAX} times at once.")
            from . import computer
            if await asyncio.to_thread(computer.locked):
                raise HTTPException(409, "The PC is locked: nothing can click on its lock screen.")
            clicks = max(-40.0, min(40.0, body.dy * SCROLL_PER_HEIGHT)) if body.kind == "scroll" else 0.0
            if body.kind == "scroll" and not clicks:
                return {"ok": True, "done": "nothing to scroll"}
            how, editable = None, None
            text = body.text.replace("\r\n", "\n")
            async with self._acting.setdefault(d["id"], asyncio.Lock()):  # one phone's inputs one at a time, in order (FIFO): Enter never lands
                if body.kind == "text":  # (what has the focus takes it, as from the PC's own keyboard: a tap on a field first puts it there)
                    try:
                        if body.live and len(text) < computer.PASTE_MIN_CHARS:  # mid-word (review 2026-11-30). Each letter as the owner types it, Enter as Enter
                            await asyncio.to_thread(computer.type_unicode, text)
                            how = "Typed"
                        else:
                            how = await self.core.computer.insert(text)
                    except computer.ComputerError as e:  # (another window came to the front on the PC while it was typed)
                        raise HTTPException(409, str(e))
                elif body.kind == "key":
                    await asyncio.to_thread(lambda: [computer.press(list(keys)) for _ in range(body.times)])
                else:
                    await asyncio.to_thread(computer.at_fraction, body.x, body.y, "left" if body.kind == "tap" else None, clicks)
                if body.kind == "tap":  # did it land where typing writes? The phone's own keyboard comes up when it did (2026-11-29, the owner:
                    await asyncio.sleep(TAP_SETTLE_S)  # "when I click on something … from which we can write … the physical keyboard in the phone")
                    if self._focus_q is None or self._focus_q.done():  # (a question stuck on a hung app: none asked beside it, review 11-30)
                        self._focus_q = asyncio.get_running_loop().run_in_executor(FOCUS_POOL, computer.focus_editable)
                        try:
                            editable = await asyncio.wait_for(asyncio.shield(self._focus_q), 1.0)
                        except asyncio.TimeoutError:
                            editable = None  # (an app too busy to answer Windows: the phone doesn't guess)
            log = self._input_log.setdefault(d["id"], {"since": 0.0, "counts": {}, "later": None})
            log["device"] = d
            log["counts"][body.kind] = log["counts"].get(body.kind, 0) + (body.times if body.kind == "key" else 1)
            if body.kind == "text":  # (how much, never what: the receipt keeps no word of it)
                log["counts"]["characters"] = log["counts"].get("characters", 0) + len(body.text)
            if now - log["since"] >= INPUT_RECEIPT_S:
                self._input_receipt(d["id"])  # a burst's first input shows at once...
            elif log["later"] is None:  # ...what follows within INPUT_RECEIPT_S of it, in one receipt when that time is up
                log["later"] = asyncio.get_running_loop().call_later(log["since"] + INPUT_RECEIPT_S - now, self._input_receipt, d["id"])
            return {"ok": True, **({"done": how} if how else {}), **({"editable": editable} if body.kind == "tap" else {})}  # (done: "Typed" |
            #                                                                                   "Pasted"; editable: True | False | None, unknown)

        from . import pocket
        pocket.routes(self, app, dev)  # talking, the clipboard, the notes, sound, writing to an agent (docs/adr/0058)

        @app.get("/remote/events")
        async def events(request: Request, since: int | None = None):
            d = await dev(request)
            last = request.headers.get("last-event-id") or since
            try:
                last = int(last) if last is not None else None
            except ValueError:
                last = None
            return StreamingResponse(self._stream(d, last), media_type="text/event-stream",
                                     headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

        return app


# -- self-check ---------------------------------------------------------------------------------------------------------------------------
async def _doors():
    """keep_doors on a stand-in: 300 visitors that break off, the next comes in without a wait; an error that stays is waited out; a door closed on purpose stays closed."""
    import contextlib
    import io
    left = [OSError(22, "gone", None, 64), OSError(22, "reset", None, 10054)] * 150 + ["a visitor"]

    class Door:
        _loop, open = asyncio.get_running_loop(), 5

        def accept(self, listener):
            f, x = self._loop.create_future(), left.pop(0)
            f.set_exception(x) if isinstance(x, OSError) else f.set_result(x)
            return f

        def fileno(self):
            return self.open
    keep_doors(Door)
    d = Door()
    with contextlib.redirect_stdout(io.StringIO()) as said:
        assert await asyncio.wait_for(d.accept(d), 5) == "a visitor" and not left, len(left)
    assert said.getvalue().count("the door stays open") == 1, ("one line for a row", said.getvalue()[:300])
    left += [OSError(22, "no resources", None, 1450)] * 3 + ["a visitor"]
    t = time.monotonic()
    with contextlib.redirect_stdout(io.StringIO()) as said:
        assert await asyncio.wait_for(d.accept(d), 5) == "a visitor" and time.monotonic() - t > 0.3 and len(said.getvalue().splitlines()) == 1, ("waits longer each time", time.monotonic() - t)
    left.append(OSError(995, "closed"))
    d.open = -1
    try:
        await asyncio.wait_for(d.accept(d), 5)
        raise AssertionError("a closed door was opened again")
    except OSError as e:
        assert e.errno == 995, e


def _selfcheck():
    asyncio.run(_doors())
    import tempfile
    import types
    from fastapi.testclient import TestClient
    from .db import DB

    # its own database: beside a harness's MONDAY_DB (preflight --selfchecks), else a temp folder; never the owner's
    folder = Path(os.environ["MONDAY_DB"]).parent if os.environ.get("MONDAY_DB") else Path(tempfile.mkdtemp(prefix="monday-remote-", dir=Path(__file__).resolve().parents[1] / "data"))  # (as below: Windows' own TEMP is in AppData)
    (folder / "remote-check.db").unlink(missing_ok=True)
    db = DB(folder / "remote-check.db")

    tmp_saves = str(Path(__file__).resolve().parents[1] / "data" / "test" / f"remote-saves-{secrets.token_hex(3)}")  # (not under AppData: denied)
    class Bus:
        def __init__(self):
            self.subs = set()

        def subscribe(self):
            q = asyncio.Queue()
            self.subs.add(q)
            return q

        def unsubscribe(self, q):
            self.subs.discard(q)

        def publish(self, type_, data, task_id=None, persist=True):
            ev = {"type": type_, "ts": time.time(), "task_id": task_id, "data": data}
            if persist:
                ev["id"] = db.insert("events", ts=ev["ts"], type=type_, task_id=task_id, data=data)
            for q in list(self.subs):
                q.put_nowait(ev)
            return ev

    class Core:
        version = "test"

        def __init__(self):
            self.db, self.bus, self.state, self.runs, self.watched, self.stops = db, Bus(), "IDLE", {}, [], []
            self.chat_model, self.events = "auto", []
            self.ai_tools, self.ai_tools_at = None, 0.0
            self.asks, self.replies = {}, []  # the owner's own agents' asks (docs/adr/0055)

        name = "Monday"

        def saves(self, kind=None):
            return Path(tmp_saves) / ".monday" / (kind or "")

        def spawn(self, coro):
            return asyncio.ensure_future(coro)

        def emit(self, type_, data=None, task_id=None, persist=True):
            self.events.append((type_, data or {}))
            return self.bus.publish(type_, data or {}, task_id, persist)

        def receipt(self, task_id, tool, status, detail, started_at=None):
            db.insert("receipts", task_id=task_id, tool=tool, status=status, detail=detail, started_at=time.time(), completed_at=time.time())

        def react(self, mid, emoji):
            m = db.one("SELECT * FROM messages WHERE id=?", mid)
            if not m:
                raise LookupError("No such message.")
            if emoji != "👍":
                raise ValueError("A reaction is one of 👍.")
            db.update("messages", "id", mid, meta={**(m.get("meta") or {}), "reactions": ["👍"]})
            return db.one("SELECT * FROM messages WHERE id=?", mid)

        async def command(self, text, source="desktop", client_id=None, attachments=None, timing=None, utterance=None, edit_of=None):
            self.edit_of = edit_of
            dup = db.one("SELECT * FROM messages WHERE client_id=?", client_id) if client_id else None
            if dup:
                return {"message": dup, "duplicate": True}
            mid = db.insert("messages", role="user", kind="text", text=text, source=source, client_id=client_id, created_at=time.time())
            m = db.one("SELECT * FROM messages WHERE id=?", mid)
            self.emit("MESSAGE_CREATED", {"message": m})
            return {"message": m, "routing": True}

        async def stop_task(self, tid, by):
            self.stops.append((tid, by))
            return tid in self.runs

        async def stop_request(self, mid, by):
            self.stops.append((f"message {mid}", by))
            return 1 if mid == 77 else 0

        def decide_permission(self, pid, approve, by, expired=False):
            p = db.one("SELECT * FROM permissions WHERE id=?", pid)
            if not p or p["status"] != "PENDING":
                return p
            db.update("permissions", "id", pid, status="GRANTED" if approve else "DENIED", decided_at=time.time(), decided_by=by)
            p = db.one("SELECT * FROM permissions WHERE id=?", pid)
            self.emit("PERMISSION_GRANTED" if approve else "PERMISSION_DENIED", {"permission": p}, p["task_id"])
            return p

        def task_view(self, tid):
            return db.task(tid)

        def stats(self, span):
            if self.ai_tools is None:
                raise RuntimeError("no numbers")  # (the check's first Home: a part that fails is null)
            return {"requests": {"total": 9, "spoken": 4}, "tasks": {"done": 3, "failed": 1, "worked_s": 61.0}, "approvals": {"granted": 2, "denied": 0},
                    "days": [{"date": "d", "requests": 2, "spoken": 1, "tasks": 1, "done": 1, "failed": 0}]}

        def new_chat(self):
            return db.one("SELECT * FROM messages WHERE id=?", db.insert("messages", role="monday", kind="system", text="New chat", created_at=time.time()))

        async def models(self, wait=False):
            rows = [{"id": "auto", "provider": "monday", "provider_label": "Monday", "name": "Automatic", "where": "auto",
                     "available": True, "detail": "Uses an available model", "selected": self.chat_model == "auto"},
                    {"id": "qwen3:4b", "provider": "ollama", "provider_label": "Ollama", "name": "qwen3:4b", "where": "local",
                     "available": True, "for_chat": True, "detail": "runs on this PC", "selected": self.chat_model == "qwen3:4b"}]
            return {"selected": self.chat_model, "previous": None, "effective": "qwen3:4b", "effective_id": "qwen3:4b",
                    "internet": "offline", "models": rows}

        async def select_model(self, choice, by="owner"):
            reg = await self.models(wait=False)
            if choice not in {row["id"] for row in reg["models"]}:
                return {"ok": False, "text": "Unknown model."}
            previous, self.chat_model = self.chat_model, choice
            self.emit("MODEL_CHANGED", {"chat_model": choice, "previous": previous, "label": choice, "remote": False, "by": by}, persist=False)
            return {"ok": True, "chat_model": choice, "previous": previous, "text": "Selected."}

    core = Core()
    r = Remote(core, host="127.0.0.1", port=0)
    r.env = lambda name: {"NGROK_DOMAIN": "example.ngrok-free.dev"}.get(name)
    c = TestClient(r.app, base_url="https://phone.test")
    secrets_seen = []

    # the certificate: made once, the fingerprint stable
    cert, key = r._ensure_cert()
    fp1 = r.fingerprint
    stamp = key.stat().st_mtime_ns
    r._ensure_cert()
    assert r.fingerprint == fp1 and len(fp1) == 64 and int(fp1, 16) and key.stat().st_mtime_ns == stamp, "the certificate is made once"
    assert cert.is_file() and key.is_file() and b"BEGIN PRIVATE KEY" in key.read_bytes()

    # pairing (docs/adr/0033): no code while the listener is off; the code = the secret + its check bound to this certificate
    try:
        r.start_pairing()
        raise AssertionError("a code while Phone access is off")
    except ValueError as e:
        assert "off" in str(e)
    r.on = True  # (the listener, as start() leaves it; this check drives the app in-process)
    assert pair_check("482109", "AB" * 32) == pair_check("482109", "ab" * 32) == "144352", "the vector mobile/test/pairing_test.dart shares"
    assert c.get("/remote/identity").json() == {"fingerprint": fp1, "pairing": 2}, "the certificate, before any credential"
    pairing = r.start_pairing()
    full = pairing["code"]
    code = full[:PAIR_SECRET_DIGITS]
    assert len(full) == 12 and full.isdigit() and full[PAIR_SECRET_DIGITS:] == pair_check(code, fp1), "the check binds the code to the certificate"
    assert pair_check(code, "cd" * 32) != full[PAIR_SECRET_DIGITS:] or pair_check(code, "ef" * 32) != full[PAIR_SECRET_DIGITS:], "another certificate, another check"
    assert pairing["expires_at"] > time.time() and "lan" in pairing["addresses"]
    from urllib.parse import parse_qs, urlsplit
    u = urlsplit(pairing["link"])  # what the window draws for the phone's camera (docs/adr/0058)
    asked = parse_qs(u.query)
    assert (u.scheme, u.netloc) == ("monday", "pair") and asked["c"] == [full] and asked["f"] == [fp1[:32]], pairing["link"]
    assert asked.get("a", []) == [f"{ip}:{r.port}" for ip in lan_ips()[:QR_LAN_MOST]], asked
    r.public, keep_ips = "https://quiet-otter-42.ngrok-free.app", lan_ips
    globals()["lan_ips"] = lambda: ["192.168.29.5", "100.101.102.103", "10.0.0.7", "10.0.0.8"]
    try:
        r.port, keep_port = 8790, r.port
        link = r.start_pairing()["link"]
        assert link.split("&a=")[1:] == ["192.168.29.5:8790", "100.101.102.103:8790", "10.0.0.7:8790", "quiet-otter-42.ngrok-free.app"], link
        from . import qr
        assert len(link) <= 190 and len(qr.matrix(link)) <= 57, ("it fits the codes core/qr.py draws", len(link))
    finally:
        r.public, r.port = None, keep_port
        globals()["lan_ips"] = keep_ips
    pairing = r.start_pairing()
    full = pairing["code"]
    code = full[:PAIR_SECRET_DIGITS]
    old = c.post("/remote/pair", json={"code": "00000000", "name": "x"})
    assert old.status_code == 401 and "too old" in old.json()["detail"], "an 8-digit code is a companion that pairs unverified"
    assert c.post("/remote/pair", json={"code": full, "name": "x"}).status_code == 401, "the phone sends the secret alone, never the check"
    p = c.post("/remote/pair", json={"code": code, "name": "  Bhavy's  Pixel  ", "platform": "android", "app_version": "0.1.0"})
    assert p.status_code == 200, p.text
    p = p.json()
    assert p["device_id"] == "1" and len(p["secret"]) > 30 and p["fingerprint"] == fp1 and p["pc"]["name"] == socket.gethostname()
    assert p["pc"]["version"] == "test" and p["capabilities"] == {"approve": True, "control": True, "personal": True} and p["addresses"]["public"] is None
    assert p["addresses"]["lans"] == [f"https://{ip}:{r.port}" for ip in lan_ips()] and (p["addresses"]["lan"] or "") == (p["addresses"]["lans"] or [""])[0]
    assert p["pc"]["id"] == r.pc()["id"] and db.setting("pc_id") == p["pc"]["id"], "the PC id is a setting made once"
    assert db.one("SELECT name, platform, capabilities FROM devices WHERE id=1") == {"name": "Bhavy's Pixel", "platform": "android", "capabilities": {"approve": True, "control": True, "personal": True}}
    assert Remote._caps({"capabilities": {"approve": True, "control": False}}) == {"approve": True, "control": False, "personal": False} == \
        Remote._caps({"capabilities": '{"control": false}'}), "a phone paired before the right existed doesn't get it by itself"
    secrets_seen += [code, p["secret"]]
    bearer1 = {"authorization": f"Bearer 1.{p['secret']}"}
    said = []
    for app in ("0.3.13+6024", "<b>9</b>", ""):  # the phone's version follows its updates; anything that isn't a version changes nothing
        r._seen.clear()
        assert c.get("/remote/approvals", headers={**bearer1, "x-monday-app": app}).status_code == 200
        said.append(db.one("SELECT app_version FROM devices WHERE id=1")["app_version"])
    assert said == ["0.3.13+6024"] * 3, said
    # the notices the phone rings with (core/notices.py): where the list stands, then what came after, oldest first
    n0 = c.get("/remote/notices", headers=bearer1).json()
    told = [core.bus.publish("NOTICE", {"key": f"T{i}", "kind": "task", "title": f"Done: {i}", "text": "ok", "task": None}) for i in range(NOTICES_MOST + 2)]
    n1 = c.get(f"/remote/notices?since={n0['latest']}", headers=bearer1).json()
    assert n0["notices"] == [] and n1["latest"] == told[-1]["id"] and [x["key"] for x in n1["notices"]] == [f"T{i}" for i in range(2, NOTICES_MOST + 2)], n1
    assert c.get(f"/remote/notices?since={n1['latest']}", headers=bearer1).json()["notices"] == [] and c.get("/remote/notices").status_code == 401
    assert r._frames(told[-1])[0].count("Done: 11") == 1 and "NOTICE" in r._frames(told[-1])[0], "and live on the stream"
    for ev in told:
        db.update("events", "id", ev["id"], type="CHECKED")  # (the stream's replay below counts what it brings: not these)
    assert c.post("/remote/pair", json={"code": code, "name": "again"}).status_code == 401, "single use"
    r.start_pairing()
    r._pairing[1] = time.time() - 1
    assert c.post("/remote/pair", json={"code": code, "name": "late"}).status_code == 401, "expired"
    assert c.post("/remote/pair", json={"code": "1", "name": "x"}).status_code == 401  # the 5th wrong try a minute locks the address
    locked = c.post("/remote/pair", json={"code": "1", "name": "x"})
    assert locked.status_code == 429 and "try again" in locked.json()["detail"], locked.text
    r._pair_lock.clear()  # the lockout, lifted for the rest of the check
    r._pair_fails.clear()
    # wrong codes from many addresses burn the live code (the per-address lockout alone would give each spoofed address 5)
    burned, ends = r.start_pairing()["code"][:PAIR_SECRET_DIGITS], len(core.events)
    for i in range(PAIR_CODE_TRIES):
        r._pair_fails.clear()  # (as if each try came from an address of its own)
        assert c.post("/remote/pair", json={"code": f"{(int(burned) + 1 + i) % 10 ** 6:06d}", "name": "x"}).status_code == 401
    assert r._pairing is None and c.post("/remote/pair", json={"code": burned, "name": "x"}).status_code == 401, "burned: even the right secret"
    assert [e for e in core.events[ends:] if e[0] == "PAIRING_ENDED"] == [("PAIRING_ENDED", {"why": "burned", "wrong_tries": PAIR_CODE_TRIES})]
    assert db.one("SELECT status FROM receipts WHERE tool='remote.pair' ORDER BY id DESC LIMIT 1")["status"] == "burned"
    r._pair_fails.clear()
    good = r.start_pairing()["code"][:PAIR_SECRET_DIGITS]
    assert c.post("/remote/pair", json={"code": good, "name": "x"}).status_code == 200, "after the lockout a good code pairs"
    assert core.events[-1] == ("PAIRING_ENDED", {"why": "paired", "device": "x"}), "the window hides the code once it is used"
    secrets_seen.append(good)
    pairing2 = r.start_pairing()
    secrets_seen.append(pairing2["code"])
    p2 = c.post("/remote/pair", json={"code": pairing2["code"][:PAIR_SECRET_DIGITS], "name": "Tablet", "platform": "ios"}).json()
    secrets_seen.append(p2["secret"])
    bearer2 = {"authorization": f"Bearer {p2['device_id']}.{p2['secret']}"}

    # auth before anything else
    assert c.get("/remote/hello").status_code == 401 and c.get("/remote/hello").json()["detail"] == "unknown"
    assert c.get("/remote/hello", headers={"authorization": "Bearer 1.nope"}).json()["detail"] == "unknown"
    assert c.get("/remote/hello", headers={"authorization": "Bearer 99.x"}).json()["detail"] == "unknown"
    assert c.get("/remote/hello", headers={"authorization": "Basic 1.x"}).status_code == 401
    assert c.get("/remote/ping").status_code == 204, "reachability needs no credential"
    h = c.get("/remote/hello", headers=bearer1)
    assert h.status_code == 200 and h.headers["x-content-type-options"] == "nosniff", h.text
    h = h.json()
    assert h["ok"] is True and h["state"] == "IDLE" and h["tasks_running"] == 0 and h["capabilities"] == {"approve": True, "control": True, "personal": True}
    assert h["pc"]["name"] == socket.gethostname() and h["time"] > 0
    assert h["addresses"] == {"lan": [f"https://{ip}:{r.port}" for ip in lan_ips()], "public": None}, "hello names the PC's addresses (adr/0031)"
    assert db.one("SELECT last_address FROM devices WHERE id=1")["last_address"] == "testclient"
    # the allow-list: nothing else answers
    for path in ("/", "/docs", "/openapi.json", "/api/settings", "/api/keys", "/api/shutdown", "/remote/settings", "/remote/keys",
                 "/remote/shutdown", "/remote/devices", "/remote/files/put", "/remote/files/delete", "/monday.html"):
        assert c.get(path, headers=bearer1).status_code in (404, 405), path
        assert c.post(path, headers=bearer1).status_code in (404, 405), path
    for method, path in (("post", "voice"), ("get", "clips"), ("post", "clipboard"), ("get", "notes"), ("post", "notes"), ("get", "media"), ("post", "media"),
                         ("post", "agents/say")):  # core/pocket.py's (its own check drives them): here, and only for a paired phone with the right
        assert c.request(method, f"/remote/{path}", **({"json": {"text": "x", "op": "play"}} if method == "post" else {})).status_code == 401, path
    r.set_capability(1, "personal", False)
    assert c.get("/remote/notes", headers=bearer1).status_code == 403 and c.get("/remote/hello", headers=bearer1).json()["capabilities"]["personal"] is False
    r.set_capability(1, "personal", True)
    assert c.get("/remote/notes", headers=bearer1).json() == {"notes": []}
    assert c.get("/remote/hello", headers={"host": "192.168.1.9:8790", **bearer1}).status_code == 200, "the Host header isn't restricted"
    assert "text/html" not in c.get("/nothing").headers.get("content-type", "")

    # model registry and selection: read requires pairing; changing a model requires this device's control capability
    assert c.get("/remote/models").status_code == 401
    mr = c.get("/remote/models", headers=bearer1)
    assert mr.status_code == 200 and mr.json()["internet"] == "offline" and mr.json()["effective_id"] == "qwen3:4b"
    assert mr.json()["models"][1]["id"] == "qwen3:4b" and "key" not in mr.text.lower()
    changed = c.post("/remote/models/select", json={"id": "qwen3:4b"}, headers=bearer1)
    assert changed.status_code == 200 and changed.json()["chat_model"] == "qwen3:4b"
    event = r._frames({"id": 1, "type": "MODEL_CHANGED", "ts": time.time(), "data": {"chat_model": "qwen3:4b", "label": "Qwen", "api_key": "must-not-leak"}})
    assert len(event) == 1 and "must-not-leak" not in event[0] and "qwen3:4b" in event[0]
    r.set_capability(int(p2["device_id"]), "control", False)
    assert c.post("/remote/models/select", json={"id": "auto"}, headers=bearer2).status_code == 403
    r.set_capability(int(p2["device_id"]), "control", True)

    # the rate limit
    r._rate[1] = deque([time.time()] * RATE[0])
    assert c.get("/remote/hello", headers=bearer1).status_code == 429
    r._rate[1].clear()

    # command: idempotent by client id; the source names the phone
    a = c.post("/remote/command", json={"text": "open notepad", "client_id": "abc"}, headers=bearer1).json()
    b = c.post("/remote/command", json={"text": "open notepad", "client_id": "abc"}, headers=bearer1).json()
    assert a["accepted"] and a["duplicate"] is False and b["duplicate"] is True and a["message_id"] == b["message_id"] and a["task_id"] is None
    assert db.one("SELECT source FROM messages WHERE id=?", a["message_id"])["source"] == "phone:Bhavy's Pixel"
    e = c.post("/remote/command", json={"text": "open notepad", "client_id": "abc", "edit_of": a["message_id"]}, headers=bearer1)  # (its
    assert e.status_code == 200 and core.edit_of == a["message_id"], "an edit from the phone is a new version of that message (2026-12-18)"  # id
    # again: the stand-in answers "duplicate", so no new row or event changes what is counted below)
    rr = c.post(f"/remote/messages/{a['message_id']}/react", json={"emoji": "👍"}, headers=bearer1)
    assert rr.status_code == 200 and rr.json()["message"]["reactions"] == ["👍"], rr.text
    assert c.post(f"/remote/messages/{a['message_id']}/react", json={"emoji": "x"}, headers=bearer1).status_code == 400
    assert c.post("/remote/messages/999999/react", json={"emoji": "👍"}, headers=bearer1).status_code == 404
    assert c.post("/remote/command", json={"text": "   "}, headers=bearer1).status_code == 400
    assert c.post("/remote/command", json={"text": "x" * (TEXT_MAX + 1)}, headers=bearer1).status_code == 413
    from . import pocket
    # nobody fills Core's memory before saying who they are: a body too long is refused by its stated length, or as soon as it has come that far (2026-12-23)
    big = c.post("/remote/pair", content=b"{" + b" " * BODY_MAX + b"}", headers={"content-type": "application/json"})
    slow = c.post("/remote/pair", content=(b" " * 100_000 for _i in range(30)), headers={"content-type": "application/json"})
    assert (big.status_code, slow.status_code) == (413, 413) and "at most" in big.json()["detail"], (big.status_code, slow.status_code, big.text[:200], slow.text[:200])
    assert BODY_MAX >= pocket.VOICE_MAX + 100_000 and BODY_MAX >= TEXT_MAX * 6 + 1000, "a recording and the longest message (every letter as \\uXXXX) still fit"
    assert TEXT_MAX == 200_000 and SCREEN_TEXT_MAX == 4000, ("a command takes the owner's 43,741-character brief (2026-11-12); the screen's "
                                                              "typing limit is its own name (it shadowed TEXT_MAX for a few hours, 2026-11-29)")

    # messages: roles mapped, the rest skipped
    now = time.time()
    db.insert("tasks", id="TASK-1", title="Open Notepad", prompt="open notepad", agent="hermes", status="RUNNING", created_at=now, started_at=now,
              current_action="Typing hello",
              steps=[{"index": 1, "total": 2, "tool": "computer", "action": "open", "label": "Open Notepad", "status": "done", "verified": True, "ms": 1500},
                     {"index": 2, "total": 2, "tool": "computer", "action": "type", "label": "Type", "status": "running"}])
    db.insert("tasks", id="TASK-2", title="Summarize", prompt="summarize the page", agent="claude_code", status="COMPLETED", created_at=now - 5,
              started_at=now - 4, finished_at=now - 1, result="Done: two lines", steps=[{"index": 1, "tool": "browser", "action": "read", "label": "Read", "status": "done"}])
    db.insert("tasks", id="TASK-3", title="Old", prompt="old", agent="codex", status="CANCELLED", created_at=now - 5000, finished_at=now - 4000)
    db.insert("tasks", id="TASK-P", title="Ready", prompt="reply with the single word READY [preflight]", agent="hermes", status="COMPLETED",
              source=TEST_SOURCE, created_at=now - 2, started_at=now - 2, finished_at=now - 1)  # preflight's: never on the phone
    db.insert("messages", role="monday", kind="text", text="Sure.", meta={"model": "llama3.2:1b", "reply_to": a["message_id"]}, created_at=now)
    db.insert("messages", role="monday", kind="task", text="", task_id="TASK-1", created_at=now)
    db.insert("messages", role="monday", kind="permission", text="May I?", permission_id=1, created_at=now)
    db.insert("messages", role="monday", kind="system", text="quiet", meta={"quiet": True}, created_at=now)
    db.insert("messages", role="monday", kind="text", text="I'm back: I restarted to load my latest code.", created_at=now)
    db.insert("messages", role="monday", kind="system", text="New chat", meta={"chat_start": True}, created_at=now)
    db.insert("messages", role="user", kind="text", text="test", source=TEST_SOURCE, created_at=now)
    db.insert("messages", role="user", kind="text", text="room talk", meta={"chatroom": "r1"}, created_at=now)
    ms = c.get("/remote/messages?limit=50", headers=bearer1).json()
    got = [(m["role"], m["text"]) for m in ms["messages"]]
    assert got == [("user", "open notepad"), ("assistant", "Sure."), ("assistant", "Open Notepad"), ("system", "New chat")], got
    assert ms["messages"][1]["model"] == "llama3.2:1b" and ms["messages"][0]["model"] is None and ms["messages"][2]["task_id"] == "TASK-1"
    assert ms["messages"][1]["reply_to"] == a["message_id"] and ms["messages"][0]["reply_to"] is None, "a reply names its prompt (adr/0023)"
    assert ms["messages"][0]["source"] == "phone:Bhavy's Pixel" and ms["messages"][0]["ts"] > 0 and ms["latest_id"] >= 8
    assert [m["id"] for m in c.get("/remote/messages?limit=1", headers=bearer1).json()["messages"]] == [ms["messages"][-1]["id"]], "the newest page"
    assert all(c.get(f"/remote/{q}", headers=bearer1).status_code == 200 for q in (f"messages?before={10 ** 20}", f"messages?after={10 ** 20}", f"messages?after=-{10 ** 20}", f"decisions?before=-{10 ** 20}")), "a number past the database's own is no error"
    older = c.get(f"/remote/messages?before={ms['messages'][1]['id']}&limit=10", headers=bearer1).json()["messages"]
    assert [m["text"] for m in older] == ["open notepad"]
    assert [m["text"] for m in c.get(f"/remote/messages?after={a['message_id']}&limit=1", headers=bearer1).json()["messages"]] == ["Sure."]

    # tasks: status words, steps, progress only with a total
    ts = c.get("/remote/tasks", headers=bearer1).json()["tasks"]
    assert [t["id"] for t in ts] == ["TASK-1", "TASK-2", "TASK-3"] and [t["status"] for t in ts] == ["running", "done", "cancelled"]
    t1 = c.get("/remote/tasks/TASK-1", headers=bearer1).json()
    assert t1["progress"] == {"done": 1, "total": 2} and t1["started"] == now and t1["ended"] is None and t1["agent"] == "hermes" and t1["who"] == "Monday's agent"  # (what the phone shows, never "hermes": the owner, 2026-10-20)
    assert t1["now"] == "Typing hello", "what Monday is doing now (adr/0023)"
    assert t1["steps"][0] == {"n": 1, "tool": "computer", "action": "open", "target": None, "label": "Open Notepad", "status": "done", "verified": "true", "took": 1.5}
    assert t1["steps"][1]["status"] == "running" and t1["steps"][1]["verified"] is None and t1["steps"][1]["took"] is None
    t2 = c.get("/remote/tasks/TASK-2", headers=bearer1).json()
    assert t2["progress"] is None and t2["result"] == "Done: two lines" and t2["steps"][0]["verified"] == "unknown" and t2["prompt"] == "summarize the page"
    assert c.get("/remote/tasks/TASK-9", headers=bearer1).status_code == 404
    assert c.post("/remote/tasks/TASK-9/stop", headers=bearer1).status_code == 404
    assert c.post("/remote/tasks/TASK-2/stop", headers=bearer1).status_code == 409, "not running"
    # the owner's 👍 / 👎 (2026-12-01): on a finished task only, with the control capability, read back on the card
    assert t1["verdict"] is None and t2["verdict"] is None
    assert c.post("/remote/tasks/TASK-2/verdict", json={"verdict": "bad", "note": "wrong summary"}, headers=bearer1).json()["ok"]
    assert c.get("/remote/tasks/TASK-2", headers=bearer1).json()["verdict"] == "bad"
    assert db.one("SELECT detail FROM feedback WHERE kind='verdict'")["detail"]["by"] == "phone:Bhavy's Pixel"
    assert c.post("/remote/tasks/TASK-1/verdict", json={"verdict": "good"}, headers=bearer1).status_code == 409, "still running"
    assert c.post("/remote/tasks/TASK-9/verdict", json={"verdict": "good"}, headers=bearer1).status_code == 404
    assert c.post("/remote/tasks/TASK-2/verdict", json={"verdict": "meh"}, headers=bearer1).status_code == 422
    r.set_capability(int(p2["device_id"]), "control", False)
    assert c.post("/remote/tasks/TASK-2/verdict", json={"verdict": "good"}, headers=bearer2).status_code == 403, "no control, no verdict"
    r.set_capability(int(p2["device_id"]), "control", True)
    core.runs["TASK-1"] = types.SimpleNamespace(agent="hermes", status="RUNNING", route={}, background=False, task_id="TASK-1")
    assert c.post("/remote/tasks/TASK-1/stop", headers=bearer1).json() == {"ok": True} and core.stops[-1] == ("TASK-1", "phone:Bhavy's Pixel")
    # one prompt's work by its message id (2026-11-30): the phone's Stop on a prompt it hasn't tied to a task
    assert c.post("/remote/messages/77/stop", headers=bearer1).json() == {"ok": True, "stopped": 1} and core.stops[-1] == ("message 77", "phone:Bhavy's Pixel")
    assert c.post("/remote/messages/78/stop", headers=bearer1).status_code == 409, "nothing of that prompt running"
    # downloads to the phone (2026-11-30): where to start, a folder (folders first, no secret listed), a file, never a secret; the app's update
    tree = Path(tmp_saves)
    for rel, body in (("docs/report.docx", b"WORD"), (".env", b"KEY=1"), ("sub/sign.key", b"k"), (".ssh/id_rsa", b"k"), ("sub/monday.db", b"d"),
                      ("AppData/Local/x.txt", b"x"), ("notes.txt", b"hello")):
        (tree / rel).parent.mkdir(parents=True, exist_ok=True)
        (tree / rel).write_bytes(body)
    got = c.get("/remote/files", headers=bearer1).json()["roots"]
    assert got[0]["name"] == "Monday's files" and got[0]["path"].endswith(".monday") and len(got) > 1, got
    ls = c.get("/remote/files", params={"path": str(tree)}, headers=bearer1).json()
    names = [e["name"] for e in ls["entries"]]
    assert names[:2] == ["docs", "sub"] and "notes.txt" in names and not {".env", ".ssh", "AppData"} & set(names), names
    assert [e["name"] for e in c.get("/remote/files", params={"path": str(tree / "sub")}, headers=bearer1).json()["entries"]] == [], "keys, databases: never listed"
    _pm = {"id": 1, "role": "monday", "text": "Here", "created_at": 1.0, "meta": {"attachments": [{"id": "a", "name": "s.png", "path": "C:\\s.png", "size": 5, "mime": "image/png"}, {"id": "b", "path": "C:\\n.txt", "mime": "text/plain"}, {"id": "c"}]}}
    assert Remote._message(_pm)["files"] == [{"name": "s.png", "path": "C:\\s.png", "size": 5, "mime": "image/png"}, {"name": "n.txt", "path": "C:\\n.txt", "size": None, "mime": "text/plain"}], Remote._message(_pm)
    assert Remote._message({**_pm, "role": "user"})["files"] == [] == Remote._message({**_pm, "meta": None})["files"]
    assert Remote._message({**_pm, "meta": {"options": ["Detailed", {"x": 1}, "Regular"]}})["options"] == ["Detailed", "Regular"] and Remote._message(_pm)["options"] == [] == Remote._message({**_pm, "role": "user", "meta": {"options": ["x"]}})["options"]
    f = c.get("/remote/files/get", params={"path": str(tree / "docs" / "report.docx")}, headers=bearer1)
    assert f.status_code == 200 and f.content == b"WORD", f.status_code
    for secret in (".env", "sub/sign.key", ".ssh/id_rsa", "sub/monday.db", "AppData/Local/x.txt"):
        assert c.get("/remote/files/get", params={"path": str(tree / secret)}, headers=bearer1).status_code == 403, secret
    assert c.get("/remote/files/get", params={"path": str(tree / "nope.txt")}, headers=bearer1).status_code == 404
    assert c.get("/remote/files/get", params={"path": str(tree / "docs")}, headers=bearer1).status_code == 400, "a folder isn't a download"
    last = db.all("SELECT detail FROM receipts WHERE tool='remote.download' ORDER BY id DESC LIMIT 1")[0]["detail"]
    assert last["name"] == "report.docx" and last["size"] == 4, last
    rel = tree / "releases"
    rel.mkdir()
    (rel / "monday-companion-0.3.5+6011.apk").write_bytes(b"old")
    (rel / "monday-companion-0.3.6+6012.apk").write_bytes(b"newer")
    global PHONE_RELEASES
    keep_rel, PHONE_RELEASES = PHONE_RELEASES, rel
    try:
        assert c.get("/remote/app", headers=bearer1).json() == {"version": "0.3.6", "build": 6012, "size": 5}
        assert c.get("/remote/app/apk", headers=bearer1).content == b"newer"
    finally:
        PHONE_RELEASES = keep_rel
        shutil.rmtree(tree, ignore_errors=True)
    assert c.get("/remote/hello", headers=bearer1).json()["tasks_running"] == 1

    # approvals: one answer, with the capability only, never "always"
    pid = db.insert("permissions", task_id="TASK-1", agent="hermes", kind="shell", title="Run a command", detail={"command": "rm x"}, risk="MEDIUM",
                    status="PENDING", created_at=now, who="Scout")
    ap = c.get("/remote/approvals", headers=bearer1).json()["pending"]
    assert ap == [{"id": str(pid), "task_id": "TASK-1", "what": "Run a command: command: rm x", "risk": "MEDIUM", "asked_at": now, "agent": "Scout"}], ap
    ag = c.get("/remote/agents", headers=bearer1).json()["agents"]
    assert ag[0]["id"] == "TASK-1" and ag[0]["state"] == "waiting" and ag[0]["waiting"] is True and ag[0]["kind"] == "computer" and ag[0]["progress"] == {"done": 1, "total": 2}
    assert ag[1]["id"] == "TASK-2" and ag[1]["state"] == "done" and ag[1]["kind"] == "coder" and ag[1]["result"] == "Done: two lines"
    assert all(a["id"] != "TASK-3" for a in ag), "an old task isn't an agent row"
    assert all(a["id"] != "TASK-P" for a in ag) and r._frames({"type": "TASK_COMPLETED", "data": {"task": db.task("TASK-P")}}) == [], \
        "preflight's task is in no list, no agent row and no event the phone gets (2026-10-31)"
    r.set_capability(p2["device_id"], "approve", False)
    assert c.post(f"/remote/approvals/{pid}/allow", headers=bearer2).status_code == 403
    assert c.post(f"/remote/approvals/{pid}/always", headers=bearer1).status_code in (404, 422)
    assert db.one("SELECT status FROM permissions WHERE id=?", pid)["status"] == "PENDING"
    assert c.post(f"/remote/approvals/{pid}/allow", headers=bearer1).json()["status"] == "GRANTED"
    assert db.one("SELECT decided_by FROM permissions WHERE id=?", pid)["decided_by"] == "phone:Bhavy's Pixel"
    assert c.post(f"/remote/approvals/{pid}/deny", headers=bearer1).status_code == 409
    assert c.post("/remote/approvals/999/allow", headers=bearer1).status_code == 404
    assert c.get("/remote/hello", headers=bearer2).json()["capabilities"] == {"approve": False, "control": True, "personal": True}

    # the owner's own agents' asks (docs/adr/0055): answered from the phone with the same right, never "always", the whole command and nothing else
    long_cmd = "git push origin main && echo " + "x" * 400

    def an_ask(aid, **k):
        core.asks[aid] = {"id": aid, "agent": "Codex", "place": "", "tool": "Bash", "what": "run a command", "detail": long_cmd[:160], "whole": long_cmd,
                          "input": {"command": long_cmd, "secret": "raw"}, "log": "C:/x.jsonl", "key": "S1", "risk": "MEDIUM", "project": "shop", "flags": [],
                          "questions": None, "at": now, "until": now + 60, "task": None, "decision": None, "can_note": False, **k}

    async def replied(aid, decision, answers=None, note="", by=None):
        core.asks[aid]["decision"] = decision
        core.replies.append((aid, decision, answers, note, by))
        return True, None
    core.ask_reply = replied
    an_ask("a1")
    row = c.get("/remote/asks", headers=bearer1).json()["pending"]
    assert len(row) == 1 and long_cmd in row[0]["what"] and not {"input", "log", "key"} & set(row[0]) and "raw" not in json.dumps(row), row
    was, core.watched = getattr(core, "watched", None), [{"key": "S1", "name": "shop", "agent": "Codex", "state": "working", "title": "shop · Fix the cart"}]
    mine = next(a for a in c.get("/remote/agents", headers=bearer1).json()["agents"] if a["id"] == "watched:S1")
    assert mine["state"] == "waiting" and mine["waiting"] is True and "git push" in mine["step"], mine
    asked_, core.asks = core.asks, {}
    mine = next(a for a in c.get("/remote/agents", headers=bearer1).json()["agents"] if a["id"] == "watched:S1")
    assert (mine["name"], mine["step"]) == ("shop", "Fix the cart"), mine
    core.asks = asked_
    core.watched = was
    fr = r._frames({"type": "AGENT_ASK", "data": {"ask": {"id": "a1"}}})
    assert fr and "ASK" in json.dumps(fr[0]) and long_cmd in json.dumps(fr), fr
    assert c.post("/remote/asks/a1", json={"decision": "allow"}).status_code == 401
    assert c.post("/remote/asks/a1", json={"decision": "allow"}, headers=bearer2).status_code == 403 and core.asks["a1"]["decision"] is None
    assert [c.post("/remote/asks/a1", json={"decision": x}, headers=bearer1).status_code for x in ("always", "gone")] == [422, 422]
    assert c.post("/remote/asks/a1", json={"decision": "allow", "note": "and then test"}, headers=bearer1).status_code == 409 and not core.replies, "no note with a yes here"
    assert c.post("/remote/asks/a1", json={"decision": "deny", "note": "use a branch"}, headers=bearer1).json()["ok"] is True
    assert core.replies == [("a1", "deny", None, "use a branch", "phone:Bhavy's Pixel")], core.replies
    assert c.post("/remote/asks/a1", json={"decision": "allow"}, headers=bearer1).status_code == 409 and c.post("/remote/asks/zz", json={"decision": "allow"}, headers=bearer1).status_code == 404
    said = json.dumps([str(x.get("detail")) for x in db.all("SELECT * FROM receipts WHERE tool='remote.ask'")])
    assert "Codex" in said and "git push" not in said and "use a branch" not in said, said
    assert r._frames({"type": "AGENT_ASK", "data": {"ask": {"id": "a1"}}}) == [] and "ASK_DONE" in json.dumps(r._frames({"type": "AGENT_ASK_DONE", "data": {"id": "a1", "decision": "deny"}}))
    qs = [{"question": "Which port?", "header": "Port", "multiSelect": False, "options": [{"label": "3000", "description": ""}, {"label": "8080", "description": ""}]}]
    an_ask("q1", tool="AskUserQuestion", questions=qs)
    assert c.post("/remote/asks/q1", json={"decision": "allow"}, headers=bearer1).status_code == 400, "every question first"
    assert c.post("/remote/asks/q1", json={"decision": "allow", "answers": {"Which port?": "3000"}}, headers=bearer1).status_code == 200
    core.asks.clear()
    try:
        r.set_capability(1, "shutdown", True)
        raise AssertionError("an unknown capability")
    except ValueError:
        pass
    assert [d["id"] for d in r.devices()] == ["3", "2", "1"] and all("token_hash" not in d and "previous_hash" not in d for d in r.devices())

    # Home, decisions, search, projects, a task's changes, a new chat (2026-12-02): a credential first, then only what Core holds
    for path in ("/remote/home", "/remote/decisions", "/remote/search?q=notepad", "/remote/projects", "/remote/tasks/TASK-2/changes"):
        assert c.get(path).status_code == 401, path
    assert c.post("/remote/chats/new").status_code == 401
    r._rate[1].clear()  # (a minute's budget for this part alone)
    r.plan_files = lambda: (None, False, [])
    hm = c.get("/remote/home", headers=bearer1).json()
    assert hm["week"] is None and hm["today"] is None and hm["usage"] == [] and hm["tools"] is None and hm["at"] > 0, f"missing stays missing: {hm}"
    assert [(d["id"], d["status"], d["by"], d["what"]) for d in hm["decisions"]] == [(str(pid), "GRANTED", "phone:Bhavy's Pixel", "Run a command: command: rm x")], hm
    r._can_unlock = lambda: True
    assert c.get("/remote/home", headers=bearer1).json()["can_unlock"] is True and hm["can_unlock"] is False, "never from the half-minute-old answer"
    r._can_unlock = lambda: False
    core.ai_tools_at = now - 60
    core.ai_tools = [{"key": "claude_code", "name": "Claude Code", "installed": True, "status": "available", "exe": "C:/Users/x/claude.exe"},
                     {"key": "codex", "name": "Codex", "installed": False, "status": "unavailable"}]
    assert c.get("/remote/home", headers=bearer1).json() == hm, "kept for half a minute"
    r._frames({"id": 1, "type": "PERMISSION_GRANTED", "ts": 1, "data": {}})  # a decision: counted again
    r.plan_files = lambda: ({"at": now - 120, "five_hour": {"used_percentage": 93, "resets_at": now + 3600}, "seven_day": {"used_percentage": 20, "resets_at": now - 5}},
                            True, [{"agent": "Codex", "at": now, "windows": [{"name": "week", "used": 5}]}])
    got = c.get("/remote/home", headers=bearer1)
    hm = got.json()
    assert hm["week"] == {"requests": 9, "spoken": 4, "done": 3, "failed": 1, "worked_s": 61.0, "granted": 2, "denied": 0} and hm["today"] == {"requests": 2, "done": 1, "failed": 0}
    assert hm["tools"] == [{"name": "Claude Code", "status": "available"}] and hm["tools_at"] == now - 60 and "claude.exe" not in got.text
    assert [u["name"] for u in hm["usage"]] == ["Claude Code"] and "ago" in hm["usage"][0]["age"], "Codex isn't installed: no card, whatever its log says"
    assert [(w["used"], w["heat"]) for w in hm["usage"][0]["windows"]] == [(93, "high"), (None, None)], "a window past its reset has no number"
    test_ask = db.insert("permissions", task_id="TASK-P", agent="hermes", kind="shell", title="Test ask", risk="LOW", status="GRANTED", created_at=now, decided_at=now, decided_by="x")
    lone = db.insert("permissions", agent="hermes", kind="shell", title="No task", risk="LOW", status="EXPIRED", created_at=now, decided_at=now, decided_by="timeout")
    ds = c.get("/remote/decisions", headers=bearer1).json()["decisions"]
    assert [(d["id"], d["status"], d["by"]) for d in ds] == [(str(lone), "EXPIRED", "timeout"), (str(pid), "GRANTED", "phone:Bhavy's Pixel")], ds
    assert [d["id"] for d in c.get(f"/remote/decisions?before={lone}&limit=1", headers=bearer1).json()["decisions"]] == [str(pid)]
    assert len(c.get(f"/remote/decisions?before={10 ** 20}", headers=bearer1).json()["decisions"]) == 2, "a number past the database's own is no error"
    for x in (test_ask, lone):
        db.c.execute("DELETE FROM permissions WHERE id=?", (x,))
    find = lambda q: c.get("/remote/search", params={"q": q}, headers=bearer1)  # noqa: E731
    hit = find("NOTEPAD").json()
    assert [m["text"] for m in hit["messages"]] == ["open notepad"] and [t["id"] for t in hit["tasks"]] == ["TASK-1"], hit
    assert find("%").status_code == 400 and find(" x ").status_code == 400 and find("x" * 201).status_code == 400
    for q in ("%%", "__", "READY", "preflight", "room talk", "quiet", "May I"):
        assert find(q).json() == {"messages": [], "tasks": []}, f"{q!r}: a wildcard is a letter; the test's, the room's and the quiet rows are never found"
    home_dir = folder / "proj"
    (home_dir / "src").mkdir(parents=True, exist_ok=True)
    proj = db.insert("projects", name="Shop", path=str(home_dir), created_at=now)
    got = c.get("/remote/projects", headers=bearer1)
    assert got.json() == {"projects": ["Shop"]}, got.text
    # the New task sheet's sentences (mobile/lib/ui/new_task_sheet.dart taskPrompt) name the agent and the project to the router itself
    from . import router
    named = {"Ask Claude Code to work on Shop: fix the login test": ("claude_code", "Shop"), "Ask Claude Code to do this: fix the login test": ("claude_code", None),
             "In the project Shop: fix the login test": ("", "Shop"), "fix the login test": ("", None)}
    for said, (agent, project) in named.items():
        d = router.route(said, [{"name": "Shop", "path": str(home_dir), "aliases": ""}])
        assert (d["agent"] == agent or not agent and d["agent"] != "claude_code") and d["project"] == project, f"{said!r}: {d}"
    files = [str(home_dir / "src" / "a.py"), "new.py", ".env", str(home_dir / ".ssh" / "id_rsa"), str(folder / "elsewhere.txt")]
    db.update("tasks", "id", "TASK-2", project_id=proj, files_changed=files)
    none = {"added": None, "removed": None}
    ch = c.get("/remote/tasks/TASK-2/changes", headers=bearer1)
    assert ch.json() == {"files": [{"name": n, **none} for n in ("a.py", "new.py", "elsewhere.txt")]}, f"no git: names without a number; no secret named: {ch.text}"
    if shutil.which("git"):
        (home_dir / "src" / "a.py").write_text("one\ntwo\n", encoding="utf-8")
        git = lambda *a: subprocess.run(["git", "-C", str(home_dir), "-c", "user.name=t", "-c", "user.email=t@t", *a], capture_output=True, check=True, creationflags=NO_WINDOW)  # noqa: E731
        git("init", "-q"), git("add", "."), git("commit", "-q", "-m", "x")
        (home_dir / "src" / "a.py").write_text("one\nthree\nfour\n", encoding="utf-8")
        (home_dir / "new.py").write_text("n\n", encoding="utf-8")
        ch = c.get("/remote/tasks/TASK-2/changes", headers=bearer1)
        assert ch.json()["files"][0] == {"name": "a.py", "added": 2, "removed": 1} and ch.json()["files"][1] == {"name": "new.py", **none}, ch.text
        assert "three" not in ch.text and "src" not in ch.text, "counts only: no line, no folder"
        ran = folder / "ran"  # what the project's own git settings name: never run for a count
        git("config", "core.fsmonitor", f"touch '{ran.as_posix()}'"), git("config", "filter.x.clean", f"touch '{ran.as_posix()}'; cat")
        (home_dir / ".gitattributes").write_text("* filter=x\n", encoding="utf-8")
        assert c.get("/remote/tasks/TASK-2/changes", headers=bearer1).json()["files"][0] == {"name": "a.py", **none}, "a filtered file: no number"
        (home_dir / ".gitattributes").unlink()
        assert c.get("/remote/tasks/TASK-2/changes", headers=bearer1).json()["files"][0] == {"name": "a.py", "added": 2, "removed": 1}
        assert not ran.exists(), "counting a project's lines ran a program its .git names"
        db.update("tasks", "id", "TASK-2", files_changed=[".env"])
        assert c.get("/remote/tasks/TASK-2/changes", headers=bearer1).json() == {"files": []}, "nothing left to ask git about: it isn't asked"
        shutil.rmtree(home_dir, onerror=lambda f, p, _: (os.chmod(p, 0o700), f(p)))  # (git's objects are read-only files)
    assert c.get("/remote/tasks/TASK-P/changes", headers=bearer1).status_code == 404 and c.get("/remote/tasks/TASK-9/changes", headers=bearer1).status_code == 404
    db.update("tasks", "id", "TASK-2", project_id=None, files_changed=[])
    r.set_capability(int(p2["device_id"]), "control", False)
    assert c.post("/remote/chats/new", headers=bearer2).status_code == 403
    r.set_capability(int(p2["device_id"]), "control", True)
    nc = c.post("/remote/chats/new", headers=bearer1).json()
    assert nc["ok"] and db.one("SELECT text FROM messages WHERE id=?", nc["message_id"])["text"] == "New chat"
    assert db.one("SELECT detail FROM receipts WHERE tool='remote.chat'")["detail"]["device"] == "Bhavy's Pixel"
    r._rate[1].clear()

    # rotation: the new secret works, the old one through the grace only
    rot = c.post("/remote/rotate", headers=bearer1).json()
    secrets_seen.append(rot["secret"])
    bearer1b = {"authorization": f"Bearer 1.{rot['secret']}"}
    assert rot["device_id"] == "1" and rot["secret"] != p["secret"]
    assert c.get("/remote/hello", headers=bearer1).status_code == 200, "the old secret in the grace"
    assert c.get("/remote/hello", headers=bearer1b).status_code == 200
    db.update("devices", "id", 1, previous_until=time.time() - 1)
    assert c.get("/remote/hello", headers=bearer1).json()["detail"] == "expired"
    assert c.get("/remote/hello", headers=bearer1b).status_code == 200

    # forget and revoke
    assert c.delete("/remote/devices/me", headers=bearer2).json() == {"ok": True}
    assert c.get("/remote/hello", headers=bearer2).json()["detail"] == "revoked"
    assert r.revoke(99) is False and r.state()["devices"] == 2
    st = r.state()
    assert st["on"] is False and st["tunnel"] == "not_configured" and "NGROK_AUTHTOKEN" in st["why"] and ".env" in st["why"], st
    assert st["fingerprint"] == fp1 and st["lan"] == [] and st["public"] is None

    # events: replay, translation, the placeholder ids, the AGENTS snapshot, revocation closes the stream
    planned = r._task({"id": "TASK-P", "title": "t", "status": "RUNNING", "agent": "deepseek_harness", "steps": [], "plan": [
        {"index": 1, "total": 3, "label": "Read", "status": "done"}, {"index": 2, "total": 3, "label": "Edit", "status": "running"},
        {"index": 3, "total": 3, "label": "Test", "status": "pending"}]})
    assert planned["progress"] == {"done": 1, "total": 3} and [p["status"] for p in planned["plan"]] == ["done", "running", "pending"], planned
    # 2026-11-12: Monday checking the work is "verifying", what a task made is listed (paths only), a prompt taken up is said by the PC
    checking = r._task({"id": "TASK-V", "title": "t", "status": "VERIFYING", "files_changed": [{"path": "E:/p/a.py", "diff": "secret body"}, "E:/p/b.py"]})
    assert checking["status"] == "verifying" and checking["files"] == ["E:/p/a.py", "E:/p/b.py"] and "secret body" not in json.dumps(checking)
    # 2026-12-24: what the tests said stands on the phone's task too, and is sent when they have run; nothing when no code changed
    coded = {"id": "TASK-H", "title": "t", "status": "RUNNING", "tests": {"state": "passing", "changed": True, "line": "Hidden tests passed · 4 of 4"}}
    assert r._task(coded)["tests_line"].endswith("Hidden tests passed · 4 of 4") and r._task({**coded, "tests": None})["tests_line"] is None
    view, core.task_view = core.task_view, lambda tid: coded
    sent = r._frames({"id": 9, "type": "TASK_TESTS", "ts": 1, "task_id": "TASK-H", "data": {"task": {}}})
    core.task_view = view
    assert len(sent) == 1 and "event: TASK_PROGRESS" in sent[0] and "4 of 4" in sent[0], sent
    routed = r._frames({"id": 9, "type": "ROUTED", "ts": 1, "data": {"route": {"message_id": 42, "intent": "RESEARCH", "request": "x" * 5000}}})
    assert len(routed) == 1 and '"PROMPT_ROUTED"' in routed[0] and '"message_id": 42' in routed[0] and "xxxxx" not in routed[0], routed
    assert r._frames({"id": 9, "type": "ROUTED", "ts": 1, "data": {"route": {"message_id": 42, "chatroom": "r1"}}}) == []

    async def stream_check():
        db.set_setting("remote_access", False)
        assert await r.start() is False and r.on is False and r.server is None, "off by default: nothing listens"
        core.emit("MESSAGE_CREATED", {"message": db.one("SELECT * FROM messages WHERE id=?", a["message_id"])})
        for _ in range(3):  # (each task once, as it is now: 2026-12-25)
            core.emit("TASK_STEP", {"step": {"index": 1}, "agent": "hermes"}, "TASK-1")
            core.emit("TASK_PROGRESS", {"current_action": "Typing", "agent": "hermes"}, "TASK-2")
        core.emit("TASK_GROUP_DONE", {}, "TASK-1")
        core.emit("TASK_COMPLETED", {"task": db.task("TASK-2")}, "TASK-2")
        core.emit("PERMISSION_REQUIRED", {"permission": db.one("SELECT * FROM permissions WHERE id=?", pid)}, "TASK-1")
        core.emit("TASK_STEP", {"step": {"index": 2}, "agent": "hermes"}, "TASK-1")
        for _ in range(1100):  # more than two pages: what came last still reaches a phone that was away (2026-12-24: it stopped after 500)
            core.emit("NOT_FOR_PHONES", {"x": 1})
        core.emit("MESSAGE_CREATED", {"message": db.one("SELECT * FROM messages WHERE id=?", a["message_id"])})
        last_id = db.one("SELECT MAX(id) AS m FROM events")["m"]
        ahead = r._stream({"id": 1}, last_id + 5000)  # a phone that knew another database: it counts from here, so what comes next reaches it
        hello = [await anext(ahead), await anext(ahead)][1]
        await ahead.aclose()
        assert f'"replayed_to": {last_id}' in hello, hello
        chunks = []

        async def receive():
            await asyncio.Event().wait()

        async def send(msg):
            if msg["type"] == "http.response.body":
                chunks.append(msg.get("body", b""))
            elif msg["type"] == "http.response.start":
                chunks.append(f"[{msg['status']}]".encode())
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "https", "path": "/remote/events",
                 "raw_path": b"/remote/events", "query_string": b"", "root_path": "", "client": ("10.0.0.2", 4242), "server": ("10.0.0.1", 8790),
                 "headers": [(b"authorization", bearer1b["authorization"].encode()), (b"last-event-id", b"0")]}
        task = asyncio.create_task(r.app(scope, receive, send))
        for _ in range(400):  # (what was missed comes first; a full PC needs longer than the 0.3 s this waited: 2026-12-25)
            if b"HELLO" in b"".join(chunks):
                break
            await asyncio.sleep(0.05)
        core.emit("MESSAGE_DELTA", {"stream_id": "s1", "delta": "Hel", "model": "m"}, persist=False)
        core.emit("MESSAGE_DELTA", {"stream_id": "s1", "delta": "lo", "model": "m"}, persist=False)
        mid = db.insert("messages", role="monday", kind="text", text="Hello", meta={"stream_id": "s1", "model": "m"}, created_at=time.time())
        core.emit("MESSAGE_CREATED", {"message": db.one("SELECT * FROM messages WHERE id=?", mid)})
        core.emit("CORE_STATE", {"state": "EXECUTING"}, persist=False)
        core.emit("TASK_PROGRESS", {"current_action": "Typing", "agent": "hermes"}, "TASK-1")  # the first TASK_* live: AGENTS at once
        core.emit("PERMISSION_DENIED", {"permission": {**db.one("SELECT * FROM permissions WHERE id=?", pid), "status": "EXPIRED"}}, "TASK-1")
        core.emit("TASK_PROGRESS", {"current_action": "Typing more", "agent": "hermes"}, "TASK-1")  # within the second: AGENTS waits
        await asyncio.sleep(1.4)  # the deferred AGENTS snapshot is due
        r.revoke(99)
        core.emit("DEVICE_REVOKED", {"device_id": "2"}, persist=False)  # another phone's: not this stream's
        await asyncio.sleep(0.1)
        assert not task.done()
        core.emit("MCP_CHANGED", {"id": "fc", "state": "connected", "error": "bad key sk-123", "tools": 31}, persist=False)
        r.set_capability(2, "approve", False)  # another phone's permissions: not this stream's
        r.set_capability(1, "control", True)   # this phone's: CAPABILITIES at once
        await asyncio.sleep(0.1)
        assert r.revoke(1, by="window") is True
        await asyncio.wait_for(task, 5)
        return b"".join(chunks).decode(), last_id, mid

    body, last_id, mid = asyncio.run(stream_check())
    assert body.startswith("[200]retry: 3000\n\n"), body[:80]
    frames = [f for f in body.split("\n\n") if f.startswith(("id:", "event:"))]
    evs = []
    for f in frames:
        lines = dict(l.split(": ", 1) for l in f.splitlines())
        evs.append((lines["event"], int(lines["id"]) if "id" in lines else None, json.loads(lines["data"])))
    types_ = [e[0] for e in evs]
    replayed = ["MESSAGE_CREATED", "PERMISSION_GRANTED", "MESSAGE_CREATED", "TASK_COMPLETED", "PERMISSION_REQUIRED", "TASK_PROGRESS", "MESSAGE_CREATED", "HELLO"]
    assert types_[:8] == replayed, types_
    assert all(e[1] for e in evs[:6]) and evs[5][2]["data"]["id"] == "TASK-1" and evs[5][2]["data"]["status"] == "running", "a replayed TASK_STEP is the task now"
    assert evs[1][2]["data"] == {"id": str(pid)} and evs[0][2]["data"]["client_id"] == "abc" and evs[0][2]["data"]["role"] == "user"
    assert evs[3][2]["data"]["status"] == "done" and evs[3][2]["data"]["progress"] is None and evs[3][2]["task_id"] == "TASK-2"
    assert evs[4][2]["data"]["what"] == "Run a command: command: rm x" and evs[4][2]["data"]["agent"] == "Scout"
    assert evs[7][2]["data"]["replayed_to"] == last_id and evs[7][1] is None and evs[7][2]["data"]["tasks_running"] == 1
    live = evs[8:]
    want = ["MESSAGE_DELTA", "MESSAGE_DELTA", "MESSAGE_CREATED", "CORE_STATE", "TASK_PROGRESS", "AGENTS", "PERMISSION_EXPIRED", "TASK_PROGRESS",
            "AGENTS", "MCP_CHANGED", "CAPABILITIES", "DEVICE_REVOKED"]
    assert [e[0] for e in live] == want, [e[0] for e in live]
    d1, d2, created = live[0][2]["data"], live[1][2]["data"], live[2][2]["data"]
    assert d1["message_id"] == d2["message_id"] < 0 and d1["message_id"] > -(2 ** 31) and d1["delta"] + d2["delta"] == "Hello" and d1["done"] is False
    assert created["replaces"] == d1["message_id"] and created["id"] == mid and created["role"] == "assistant" and created["model"] == "m"
    assert live[0][1] is None and live[2][1] and live[3][2]["data"] == {"state": "EXECUTING", "tasks_running": 1}
    assert live[4][2]["data"]["id"] == "TASK-1" and live[6][2]["data"] == {"id": str(pid)} and live[11][2]["data"] == {"device_id": "1"}
    assert live[9][2]["data"] == {"id": "fc", "state": "connected", "tools": 31} and "sk-123" not in body, "MCP live, never an error's text"
    assert live[10][2]["data"]["capabilities"]["control"] is True and "reply_to" in d1, "this phone's permissions live; a delta names its prompt"
    assert [x["id"] for x in live[5][2]["data"]["agents"]][:2] == ["TASK-1", "TASK-2"]
    assert live[8][2]["ts"] - live[5][2]["ts"] >= AGENTS_EVERY_S - 0.1, "the second snapshot waited its second"
    assert "NOT_FOR_PHONES" not in body and "token_hash" not in body
    assert placeholder_id("s1") == placeholder_id("s1") != placeholder_id("s2") and -(2 ** 31) < placeholder_id("x") < 0

    # a real bind (loopback, an ephemeral port): the listener answers over TLS with the pinned certificate, then stops
    async def listen_check():
        import ssl
        import httpx
        db.set_setting("remote_access", True)
        r.host, r.port = "127.0.0.1", 0
        assert await r.start() is True and r.on and r.port > 0, r.error
        assert r.state()["on"] is True and r.state()["tunnel"] == "not_configured" and r.state()["port"] == r.port
        pem = await asyncio.to_thread(ssl.get_server_certificate, ("127.0.0.1", r.port))
        assert hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest() == fp1, "the wire's certificate is the one pairing names"
        async with httpx.AsyncClient(verify=False, timeout=5) as h:
            assert (await h.get(f"https://127.0.0.1:{r.port}/remote/ping")).status_code == 204
            u = await h.get(f"https://127.0.0.1:{r.port}/remote/hello")
            assert u.status_code == 401 and u.json() == {"detail": "unknown"} and u.headers["x-content-type-options"] == "nosniff"
            assert (await h.get(f"https://127.0.0.1:{r.port}/remote/hello", headers=bearer1b)).status_code == 401, "revoked"
        await r.stop()
        assert r.on is False and r.server is None
        db.set_setting("remote_access", False)
    asyncio.run(listen_check())

    # the token as ngrok's own page gives it: `export NGROK_AUTHTOKEN=…` in .env (2026-11-04, the owner's line; jev.read_env_file)
    from . import jev
    env_file = folder / "env-check"
    env_file.write_text('export NGROK_AUTHTOKEN=abc_1\nNGROK_DOMAIN="x.ngrok-free.dev"\n# NOPE=1\nEMPTY=\n', encoding="utf-8")
    assert jev.read_env_file(env_file) == {"NGROK_AUTHTOKEN": "abc_1", "NGROK_DOMAIN": "x.ngrok-free.dev"}, jev.read_env_file(env_file)
    env_file.unlink()

    # ngrok as it has to run (2026-11-04): the HTTPS upstream, the fixed address by --url, the token picked up without a restart, its words
    argv = ngrok_argv("ngrok", 8790, "https://example-name.ngrok-free.dev/")
    assert argv[-1] == "https://127.0.0.1:8790" and "--url=https://example-name.ngrok-free.dev" in argv and not any("--domain" in a for a in argv), argv
    assert ngrok_argv("ngrok", 1)[-2:] == ["--log-format=json", "https://127.0.0.1:1"], "no fixed address: ngrok names one"
    assert not any("tok" in a for a in argv), "the token never on the command line"
    kept = r.public, r.tunnel
    r._ngrok_line(json.dumps({"lvl": "info", "msg": "started tunnel", "name": "command_line", "url": "https://x.ngrok-free.dev"}), "tok")
    assert r.public == "https://x.ngrok-free.dev" and r.tunnel[0] == "online" and "1 GB" in r.tunnel[1], (r.public, r.tunnel)
    r._ngrok_line(json.dumps({"lvl": "eror", "msg": "session closed, starting reconnect loop", "obj": "csess"}), "tok")
    assert r.tunnel[0] == "starting" and "reconnecting" in r.tunnel[1] and r.public, ("an outage isn't online", r.tunnel)
    r._ngrok_line(json.dumps({"lvl": "info", "msg": "tunnel session started", "obj": "tunnels.session"}), "tok")
    assert r.tunnel[0] == "online", r.tunnel
    r._ngrok_line(json.dumps({"lvl": "eror", "err": "authentication failed: tok is bad"}), "tok")
    assert "tok" not in r._ngrok_err and "[redacted]" in r._ngrok_err, r._ngrok_err
    r.public, r.tunnel = kept
    if os.environ.get("MONDAY_TUNNEL") != "0" and (NGROK_EXE.is_file() or shutil.which("ngrok")):
        async def token_check():
            keys, started = {}, []
            real_env, real_loop, real_poll = r.env, r._tunnel_loop, globals()["TOKEN_POLL_S"]
            r.env, r.on, r._tunnel_loop = keys.get, True, (lambda exe, token: asyncio.sleep(0, started.append(token)))
            globals()["TOKEN_POLL_S"] = 0.02
            try:
                r._tunnel_start()
                assert r._token_wait and not started and "NGROK_AUTHTOKEN" in r.tunnel[1] and "1 GB" in r.tunnel[1], r.tunnel
                await asyncio.sleep(0.1)
                assert not started, "no token: nothing starts"
                keys["NGROK_AUTHTOKEN"] = "tok"
                await asyncio.sleep(0.1)
                assert started == ["tok"] and r._token_wait is None, "the token saved is all it takes"
                r._tunnel_start()
                keys.clear()
                r._tunnel_start()
                waiting = r._token_wait
                await r._tunnel_stop()
                assert waiting.cancelling() or waiting.cancelled() or waiting.done(), "stopping ends the wait"
            finally:
                r.on, r.env, r._tunnel_loop = False, real_env, real_loop
                globals()["TOKEN_POLL_S"] = real_poll
        asyncio.run(token_check())

    # the owner's MCP servers (docs/adr/0016): state and tools to the phone, never a command, address, header or secret; on/off needs control
    class Mcp:
        servers_cfg = {"notes": {}}
        on = True

        def summary(self):
            return {"servers": 1, "connected": int(self.on)}

        def view(self, sid, full=False):
            if sid != "notes":
                raise KeyError(sid)
            v = {"id": "notes", "name": "Notes", "transport": "stdio", "enabled": self.on, "state": "connected" if self.on else "disabled",
                 "command": "C:\\tools\\notes-server.exe", "url": None, "env": {"NOTES_TOKEN": "«secret»"}, "runs_on": "this PC", "counts": {"tools": 1}}
            return {**v, "tools": [{"name": "find_notes", "description": "Finds notes", "category_words": "Reads only", "usable": True}],
                    "resources": [], "prompts": [{"name": "summary"}]} if full else v

        def servers(self):
            return [self.view("notes")]

        async def set_enabled(self, sid, on):
            self.on = on
    core.mcp = Mcp()
    r._pair_lock.clear()
    r.on = True  # (start() and stop() above left it off)
    code3 = r.start_pairing()["code"][:PAIR_SECRET_DIGITS]
    p3 = c.post("/remote/pair", json={"code": code3, "name": "MCP phone"}).json()
    secrets_seen += [code3, p3["secret"]]
    bearer3 = {"authorization": f"Bearer {p3['device_id']}.{p3['secret']}"}
    got = c.get("/remote/mcp", headers=bearer3).json()
    assert got["servers"][0]["state"] == "connected" and got["servers"][0]["runs_on"] == "this PC", got
    assert "notes-server" not in json.dumps(got) and "NOTES_TOKEN" not in json.dumps(got) and "command" not in got["servers"][0]
    one = c.get("/remote/mcp/notes", headers=bearer3).json()
    assert one["tools"] == [{"name": "find_notes", "description": "Finds notes", "category": "Reads only", "usable": True}] and one["prompts"] == ["summary"]
    assert c.get("/remote/mcp/nope", headers=bearer3).status_code == 404
    r.set_capability(p3["device_id"], "control", False)
    assert c.post("/remote/mcp/notes/enabled", json={"enabled": False}, headers=bearer3).status_code == 403 and core.mcp.on, "no control: no switch"
    r.set_capability(p3["device_id"], "control", True)
    assert c.post("/remote/mcp/notes/enabled", json={"enabled": False}, headers=bearer3).json()["state"] == "disabled" and not core.mcp.on

    # the screen (docs/adr/0031): JPEG frames of what the PC shows, to a phone with control only; one request, a frame per interval
    from io import BytesIO
    from PIL import Image
    r.grab = lambda: Image.new("RGB", (1600, 900), (20, 120, 200))
    r.set_capability(p3["device_id"], "control", False)
    assert c.get("/remote/screen", headers=bearer3).status_code == 403, "no control: no screen"
    r.set_capability(p3["device_id"], "control", True)
    async def screen_check():
        chunks, done = [], asyncio.Event()

        async def receive():
            await asyncio.Event().wait()

        async def send(msg):
            if msg["type"] == "http.response.start":
                chunks.append(f"[{msg['status']}] " + dict((k.decode(), v.decode()) for k, v in msg["headers"]).get("content-type", ""))
            elif msg["type"] == "http.response.body":
                chunks.append(msg.get("body", b""))
                if sum(1 for x in chunks if isinstance(x, bytes) and x.startswith(f"--{SCREEN_BOUNDARY}".encode())) >= 2:
                    done.set()
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "https", "path": "/remote/screen",
                 "raw_path": b"/remote/screen", "query_string": b"w=320&q=40&every=0.05", "root_path": "", "client": ("10.0.0.2", 4243),
                 "server": ("10.0.0.1", 8790), "headers": [(b"authorization", bearer3["authorization"].encode())]}
        task = asyncio.create_task(r.app(scope, receive, send))
        await asyncio.wait_for(done.wait(), 10)
        task.cancel()  # the phone hangs up
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass
        return chunks
    chunks = asyncio.run(screen_check())
    assert chunks[0] == f"[200] multipart/x-mixed-replace; boundary={SCREEN_BOUNDARY}", chunks[0]
    buf, frames = b"".join(x for x in chunks if isinstance(x, bytes)), []
    while True:
        end = buf.find(b"\r\n\r\n")
        if end < 0:
            break
        head = buf[:end].decode()
        n = int(head.split("Content-Length: ")[1].split("\r\n")[0])
        if len(buf) < end + 4 + n + 2:
            break
        assert head.startswith(f"--{SCREEN_BOUNDARY}\r\nContent-Type: image/jpeg") and "X-Size: 320x180" in head, head
        frames.append(buf[end + 4:end + 4 + n])
        buf = buf[end + 4 + n + 2:]
    assert len(frames) >= 2, len(frames)
    with Image.open(BytesIO(frames[0])) as im:
        assert im.format == "JPEG" and im.size == (320, 180) and im.getpixel((10, 10))[2] > 150, (im.format, im.size)
    assert frames[1][:2] == b"\xff\xd8" and 1 < len(frames[1]) < 60000, len(frames[1])

    # who watches, and Stop (docs/adr/0057): one sign per phone however many streams, the owner's Stop ends them and holds it out, a phone
    # revoked or without control loses its pictures at once (until 2026-12-23 an open stream never looked at its right again)
    async def watch_check():
        did, off_s = p3["device_id"], globals()["WATCH_OFF_S"]
        globals()["WATCH_OFF_S"] = 0.3
        told = lambda: [(d["on"], d["why"], len(d["phones"]), len(d["held"])) for t, d in core.events if t == "PHONE_WATCH"]  # noqa: E731

        async def phone(who=bearer3):  # a stream opened: (its task, what it got, a first frame came)
            got, first = [], asyncio.Event()

            async def send(msg):
                got.append(msg)
                if msg.get("body"):
                    first.set()
            scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "https", "path": "/remote/screen",
                     "raw_path": b"/remote/screen", "query_string": b"w=320&q=40&every=5", "root_path": "", "client": ("10.0.0.2", 4243),
                     "server": ("10.0.0.1", 8790), "headers": [(b"authorization", who["authorization"].encode())]}
            t = asyncio.create_task(r.app(scope, lambda: asyncio.Event().wait(), send))
            await asyncio.wait({t, asyncio.ensure_future(first.wait())}, timeout=10, return_when=asyncio.FIRST_COMPLETED)
            return t, got

        async def ends(*tasks):  # it ended by itself, within a second (its next frame is 5 s away), its last word sent
            for t, got in tasks:
                await asyncio.wait_for(t, 1)
                assert not got[-1].get("more_body") and any(m.get("body", b"").startswith(f"--{SCREEN_BOUNDARY}--".encode()) for m in got), got[-1]
        status = lambda got: next(m["status"] for m in got if m["type"] == "http.response.start")  # noqa: E731
        core.events.clear()
        r._watch.clear()  # (the stream above ended with its loop, before WATCH_OFF_S was up)
        try:
            a, b = await phone(), await phone()
            assert told() == [(True, "started", 1, 0)] and [x["name"] for x in r.watching()["phones"]] == ["MCP phone"], told()
            since = r.watching()["phones"][0]["since"]
            for t, _got in (a, b):  # the phone's network drops, and it is back within WATCH_OFF_S: no word of it
                t.cancel()
            await asyncio.gather(a[0], b[0], return_exceptions=True)
            a = await phone()
            await asyncio.sleep(0.5)
            assert told() == [(True, "started", 1, 0)] and r.watching()["phones"][0]["since"] == since, told()
            b = await phone()
            r.watch_stop()  # the owner's Stop: every stream of every phone watching
            await ends(a, b)
            assert told()[1:] == [(False, "stopped", 0, 1)] and not r.watching()["phones"], told()
            n = db.one("SELECT COUNT(*) AS n FROM receipts")["n"]
            t, got = await phone()
            assert status(got) == 423 and b"Stopped on the PC. It can watch again at " in b"".join(m.get("body", b"") for m in got) and \
                db.one("SELECT COUNT(*) AS n FROM receipts")["n"] == n, "held out, and no receipt each time its app asks again"
            r.watch_again(did)
            a = await phone()
            assert status(a[1]) == 200 and told()[2:] == [(False, "allowed", 0, 0), (True, "started", 1, 0)], told()
            r.set_capability(did, "control", False)
            await ends(a)
            assert status((await phone())[1]) == 403 and told()[-1] == (False, "revoked", 0, 0), "control taken away: its open pictures end, not only the next"
            n = len(told())
            assert [x async for x in r._screen({"id": int(did), "name": "MCP phone"}, 320, 40, 5)] == [] and len(told()) == n, \
                "its right went between the request and the first picture: none"
            r.set_capability(did, "control", True)
            code = r.start_pairing()["code"][:PAIR_SECRET_DIGITS]
            async with __import__("httpx").AsyncClient(transport=__import__("httpx").ASGITransport(r.app), base_url="https://pc") as h:
                p4 = (await h.post("/remote/pair", json={"code": code, "name": "Lost phone"})).json()
            secrets_seen.extend((code, p4["secret"]))
            a, b = await phone(), await phone({"authorization": f"Bearer {p4['device_id']}.{p4['secret']}"})
            assert len(r.watching()["phones"]) == 2 and told()[-1] == (True, "started", 2, 0), told()
            r.revoke(p4["device_id"])
            await ends(b)
            assert not a[0].done() and told()[-1] == (True, "revoked", 1, 0), "a revoked phone's pictures end at once; the other phone's go on"
            a[0].cancel()
            await asyncio.gather(a[0], return_exceptions=True)
            await asyncio.sleep(0.5)
            assert told()[-1] == (False, "phone", 0, 0) and r.watching() == {"phones": [], "held": []}, told()
            r._watch_held[did] = {"id": did, "name": "MCP phone", "until": time.time() - 1}
            assert r._watch_held_for(did) is None and r.watching()["held"] == [], "a hold ends by the clock"
            r.watch_stop("9999")
            assert r.watching()["held"] == [], "no such phone: nothing held"
            r.watch_stop(did)
            assert [x["id"] for x in r.watching()["held"]] == [did], "a phone between two streams is held out too"
        finally:
            globals()["WATCH_OFF_S"] = off_s
    asyncio.run(watch_check())
    held = c.post("/remote/screen/input", json={"kind": "tap", "x": 0.5, "y": 0.5}, headers=bearer3)
    assert held.status_code == 423 and "Stopped on the PC" in held.json()["detail"], "held out: its taps too"
    r.watch_again(p3["device_id"])
    r.grab = None
    from . import app as _app  # the window's two routes: the same Remote behind Core's own app, asked with and without the window's token
    _app.core, _app.window_token, core.remote = core, "the window", r
    pc, win = TestClient(_app.app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 5000)), {_app.WINDOW_HEADER: "the window"}
    ask = lambda headers=win, **b: pc.post("/api/remote/watching", json=b, headers=headers)  # noqa: E731
    assert ask({}, on=False).status_code == 403 and ask({}, on=True, device=p3["device_id"]).status_code == 403, "Stop, and letting it back: the window's only"
    assert ask(on=True).status_code == 400 and ask(on=False, device="x").status_code == 400, "which phone?"
    for k in ("jev_images", "gemini_pictures", "vision_cloud", "restore_points", "keep_files"):  # (2026-12-23: any program could turn these)
        assert pc.post("/api/settings", json={k: 30 if k == "keep_files" else True}).status_code == 403, (k, "the window's only: pictures leave with it, or work is lost")
    for path in ("/api/vision/stream", "/api/stt?level=1", "/api/status"):  # (2026-12-23: a web page's plain GET opened the camera, or the microphone)
        assert pc.get(path, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403, path
    assert pc.get("/", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 200, "Google's sign-in comes back here from its own page"
    from types import SimpleNamespace as _NS
    was_db = os.environ.pop("MONDAY_DB", None)
    try:  # the preflight's header alone hides nothing on the owner's own Monday: it comes with the window's token, or it is a test Core
        said = lambda **h: _app.source_of(_NS(headers={k.replace("_", "-"): v for k, v in h.items()}))  # noqa: E731
        assert said(x_monday_test="preflight") == "desktop" and said(x_monday_test="preflight", x_monday_window="the window") == "preflight" and said() == "desktop"
        assert pc.post("/api/command", json={"text": "x"}, headers={"x-monday-test": "preflight"}).status_code == 403, "said, and nothing is done"
        os.environ["MONDAY_DB"] = "x"
        assert said(x_monday_test="preflight") == "preflight", "a test Core"
    finally:
        os.environ.pop("MONDAY_DB", None)
        if was_db is not None:
            os.environ["MONDAY_DB"] = was_db
    # Settings → Files you attach: the copies older than the days chosen go; never one an unfinished task came with, nor a file that isn't a copy
    import tempfile as _tf
    from pathlib import Path as _P
    from .monday import Monday as _M
    with _tf.TemporaryDirectory() as up_:
        up, old = _P(up_) / "uploads", time.time() - 40 * 86400
        up.mkdir()
        paths = {n: (up if n != "made" else _P(up_)) / f"{n}.txt" for n in ("old", "busy", "new", "made")}
        for n, p_ in paths.items():
            p_.write_text("x")
            db.insert("files", id=f"kf-{n}", name=p_.name, path=str(p_), size=1, mime="text/plain", created_at=time.time() if n == "new" else old)
        mid = db.insert("messages", role="user", kind="text", text="use it", meta={"attachments": [{"id": "kf-busy"}]}, created_at=old)
        db.insert("tasks", id="TASK-KF", title="t", prompt="p", agent="codex", status="RUNNING", created_at=old, route={"message_id": mid})
        kept = dict(days=None)
        m_ = _NS(db=_NS(setting=lambda k, d=None: kept["days"], all=db.all, one=db.one))
        m_.files_of = lambda i: _M.files_of(m_, i)
        assert _M.old_files(m_, up) == 0 and all(p_.exists() for p_ in paths.values()), "kept for good until the owner says otherwise"
        kept["days"] = 30
        assert _M.old_files(m_, up) == 1 and [n for n, p_ in paths.items() if not p_.exists()] == ["old"], [n for n, p_ in paths.items() if not p_.exists()]
        db.c.execute("DELETE FROM tasks WHERE id='TASK-KF'")
    assert [x["name"] for x in ask(on=False, device=p3["device_id"]).json()["held"]] == ["MCP phone"] == [x["name"] for x in pc.get("/api/remote/watching").json()["held"]]
    assert ask(on=True, device=p3["device_id"]).json() == {"phones": [], "held": []}

    # the screen view's hands (2026-11-13): a tap clicks at that fraction of the desktop, a drag scrolls; control only; never on the lock
    # screen; its own rate; one receipt per INPUT_RECEIPT_S with counts. A stand-in mouse: this check never clicks the PC it runs on
    from . import computer as _computer
    hands, real_hands, real_locked, lock = [], _computer.at_fraction, _computer.locked, [False]
    real_editable, editable = _computer.focus_editable, [None]
    _computer.at_fraction = lambda u, v, button=None, wheel_clicks=0.0: hands.append((round(u, 3), round(v, 3), button, round(wheel_clicks, 2)))
    _computer.locked = lambda: lock[0]
    _computer.focus_editable = lambda: editable[0]
    try:
        tap = lambda **b: c.post("/remote/screen/input", json=b, headers=bearer3)  # noqa: E731
        before = db.one("SELECT MAX(id) AS m FROM receipts")["m"]
        assert tap(kind="tap", x=0.25, y=0.5).json() == {"ok": True, "editable": None} and hands[-1] == (0.25, 0.5, "left", 0.0), hands
        editable[0] = True  # (a tap that lands in a text box says so: the phone's keyboard comes up; one that doesn't, says that)
        assert tap(kind="tap", x=0.25, y=0.5).json()["editable"] is True
        editable[0] = False
        assert tap(kind="tap", x=0.25, y=0.5).json()["editable"] is False and len(hands) == 3
        del hands[1:]
        assert tap(kind="scroll", x=0.5, y=0.5, dy=0.2).status_code == 200 and hands[-1] == (0.5, 0.5, None, 3.0), "finger down a fifth: 3 notches up"
        assert tap(kind="scroll", x=0.5, y=0.5, dy=-9).status_code == 200 and hands[-1][3] == -40.0, "one step is bounded"
        assert tap(kind="scroll", x=0.5, y=0.5, dy=0).json()["done"] == "nothing to scroll" and len(hands) == 3
        assert tap(kind="tap", x=1.2, y=0.5).status_code == 400 and tap(kind="drag", x=0.5, y=0.5).status_code == 422
        lock[0] = True
        assert tap(kind="tap", x=0.5, y=0.5).status_code == 409 and len(hands) == 3, "never on the lock screen"
        lock[0] = False
        r.set_capability(p3["device_id"], "control", False)
        assert tap(kind="tap", x=0.5, y=0.5).status_code == 403 and len(hands) == 3, "no control: no hands"
        r.set_capability(p3["device_id"], "control", True)
        assert c.post("/remote/screen/input", json={"kind": "tap", "x": 0.5, "y": 0.5}).status_code == 401, "a credential first"
        r._inputs[int(p3["device_id"])] = deque([time.time()] * INPUT_RATE[0])
        assert tap(kind="tap", x=0.5, y=0.5).status_code == 429 and len(hands) == 3, "its own rate"
        r._inputs.clear()
        got = db.all("SELECT tool, detail FROM receipts WHERE id > ? AND tool='remote.input'", before)
        assert len(got) == 1 and got[0]["detail"]["counts"] == {"tap": 1} and got[0]["detail"]["device"] == "MCP phone", \
            ("a burst's first input shows at once, the rest wait for the window (2026-11-13: 37 receipts for one scroll)", got)
        r._input_receipt(int(p3["device_id"]))  # the window's end: a timer on the running Core's loop (none outlives a TestClient call)
        got = db.all("SELECT tool, detail FROM receipts WHERE id > ? AND tool='remote.input'", before)
        assert len(got) == 2 and got[1]["detail"]["counts"] == {"tap": 2, "scroll": 2}, ("the rest of the burst in one receipt", got)
        # writing from the phone (2026-11-29, "I also want to write to it from there"): words into what has the focus, through Monday's own
        # insert; keys only from SCREEN_KEYS (no Win key, no Alt+F4); never on the lock screen; the receipt counts characters, never words
        typed, pressed, real_press, keep_hands = [], [], _computer.press, getattr(core, "computer", None)

        async def _insert(text):
            typed.append(text)
            return "Pasted" if len(text) > 50 else "Typed"
        core.computer = type("Hands", (), {"insert": staticmethod(_insert)})()
        _computer.press = lambda keys: pressed.append(tuple(keys))
        try:
            r._input_receipt(int(p3["device_id"]))
            assert tap(kind="text", text="hello from the phone").json() == {"ok": True, "done": "Typed"} and typed == ["hello from the phone"]
            assert tap(kind="key", keys=["Enter"]).status_code == 200 and tap(kind="key", keys=["ctrl", "V"]).status_code == 200 \
                and pressed == [("enter",), ("ctrl", "v")], pressed
            assert tap(kind="key", keys=["win", "r"]).status_code == 400 and tap(kind="key", keys=["alt", "f4"]).status_code == 400 \
                and tap(kind="key", keys=[]).status_code == 400 and len(pressed) == 2, "only the keys of typing and editing"
            assert tap(kind="text", text="").status_code == 400 and tap(kind="text", text="x" * (SCREEN_TEXT_MAX + 1)).status_code == 400 and len(typed) == 1
            live, real_type = [], _computer.type_unicode
            _computer.type_unicode = live.append
            try:  # the phone's keyboard as the owner types: letters and Enter as keys (never the clipboard), Backspaces several in one input
                assert tap(kind="text", text="hi\n", live=True).json() == {"ok": True, "done": "Typed"} and live == ["hi\n"] and len(typed) == 1
                assert tap(kind="text", text="y" * 150, live=True).status_code == 200 and len(typed) == 2 and len(live) == 1, "a long paste: pasted"
                assert tap(kind="key", keys=["backspace"], times=3).status_code == 200 and pressed[-3:] == [("backspace",)] * 3
                assert tap(kind="key", keys=["backspace"], times=0).status_code == 400 and \
                    tap(kind="key", keys=["backspace"], times=KEY_TIMES_MAX + 1).status_code == 400 and len(pressed) == 5

                def _elsewhere(_text):
                    raise _computer.ComputerError("Another window came to the front, so I stopped typing after 1 of 2 characters.")
                _computer.type_unicode = _elsewhere
                stopped = tap(kind="text", text="hi", live=True)
                assert stopped.status_code == 409 and "came to the front" in stopped.json()["detail"], (stopped.status_code, stopped.text)
            finally:
                _computer.type_unicode = real_type
            del typed[1:], pressed[2:]
            lock[0] = True
            assert tap(kind="text", text="a secret").status_code == 409 and tap(kind="key", keys=["enter"]).status_code == 409 \
                and len(typed) == 1 and len(pressed) == 2, "never on the lock screen"
            lock[0] = False
            r._input_receipt(int(p3["device_id"]))
            last = db.all("SELECT detail FROM receipts WHERE tool='remote.input' ORDER BY id DESC LIMIT 1")[0]["detail"]
            assert last["counts"] == {"text": 3, "characters": 173, "key": 5} and "hello" not in json.dumps(last), ("how much, never what", last)
        finally:
            _computer.press, core.computer = real_press, keep_hands
    finally:
        _computer.at_fraction, _computer.locked, _computer.focus_editable = real_hands, real_locked, real_editable

    # receipts: names and routes, never a secret or a code
    rows = db.all("SELECT tool, status, detail FROM receipts ORDER BY id")
    tools = {x["tool"] for x in rows}
    assert {"remote.pair", "remote.command", "remote.stop", "remote.decide", "remote.rotate", "remote.revoke", "remote.refused", "remote.capability",
            "remote.screen"} <= tools, tools
    dump = json.dumps(rows)
    assert all(s not in dump for s in secrets_seen), "a secret or a code in a receipt"
    words = json.dumps([{k: v for k, v in d.items() if isinstance(v, str)} for d in db.all("SELECT * FROM devices")])  # (a 6-digit secret can sit in a float)
    assert all(s not in words for s in secrets_seen), "a secret stored in clear"
    stop_r = next(x for x in rows if x["tool"] == "remote.stop")
    assert stop_r["detail"]["device"] == "Bhavy's Pixel" and stop_r["detail"]["route"].startswith("POST /remote/tasks")
    refused = [x for x in rows if x["tool"] == "remote.refused"]
    assert refused and refused[0]["detail"]["counts"] and refused[0]["detail"]["address"] == "testclient"
    assert sum(x["status"] == "duplicate" for x in rows if x["tool"] == "remote.command") == 2  # (the second: the edit's check, 2026-12-18)

    # Windows Firewall (2026-10-31): the owner's Core had two Block rules on Private and none on Public, on a Public Wi-Fi
    tcp_block, udp_block = {"action": 0, "profiles": 2, "protocol": 6, "ports": "*"}, {"action": 0, "profiles": 2, "protocol": 17, "ports": "*"}
    out = firewall_words([tcp_block, udp_block], 4)
    assert out.startswith("Windows Firewall keeps your phone out: nothing lets Monday in on Public networks, and this network is Public "
                          "(a rule also blocks it on Private networks).") and "each “Monday” rule" in out, out
    assert firewall_words([tcp_block], 2).startswith("Windows Firewall keeps your phone out: a rule blocks Monday on Private networks")
    allow = {"action": 1, "profiles": 6, "protocol": 6, "ports": "*"}
    assert firewall_words([allow], 4) == "" and firewall_words([allow, tcp_block], 4) == "", "allowed where it is now: nothing to say"
    assert firewall_words([allow, tcp_block], 2) != "", "a block wins over an allow"
    out = firewall_words([allow, tcp_block], 6)
    assert out.startswith("Windows Firewall keeps your phone out on one of this PC’s networks: a rule blocks Monday on Private networks, and this PC is on Private and Public."), \
        "on two networks, one of them open (2026-12-26: a red “keeps your phone out” over a phone seen just now)"
    assert firewall_words([], 4, enabled=lambda bit: False) == "" and firewall_words([], 4, default_block=lambda bit: False) == ""
    assert "New Rule → Program: x.exe" in firewall_words([{**allow, "ports": "8000"}], 4, exe="x.exe"), "another port's rule doesn't count"
    assert firewall_words([{**allow, "protocol": 17}], 4) != "", "a UDP rule doesn't let a TCP phone in"
    assert isinstance(firewall(), str), "the real firewall reads as words or nothing"

    # from anywhere (docs/adr/0031): a Tailscale address among the PC's own is the way in; without one, the easy way is named
    assert order_ips(["192.168.1.9", "172.20.0.1", "100.101.102.103", "10.0.0.5"]) == ["192.168.1.9", "100.101.102.103", "172.20.0.1", "10.0.0.5"]
    assert order_ips(["100.64.0.9"]) == ["100.64.0.9"] and order_ips([]) == []
    assert all(not ipaddress.ip_address(ip).is_loopback for ip in lan_ips())
    real_lan_ips, r.env = lan_ips, (lambda name: None)
    globals()["lan_ips"] = lambda: ["192.168.1.9", "100.101.102.103"]
    try:
        state, why = r._tunnel_plan()
        assert state == "online" and "https://100.101.102.103:" in why and "Tailscale" in why, (state, why)
        globals()["lan_ips"] = lambda: ["192.168.1.9"]
        state, why = r._tunnel_plan()
        assert state == "not_configured" and "Tailscale" in why and "NGROK_AUTHTOKEN" in why and ".env" in why, (state, why)
    finally:
        globals()["lan_ips"] = real_lan_ips

    db.c.close()
    if not os.environ.get("MONDAY_DB"):
        shutil.rmtree(folder, ignore_errors=True)  # the temp folder (its database, certificate and key) goes with the check
    print("remote self-check: OK (18 parts: the pairing link, certificate, pairing, lockout, auth, allow-list, rate limit, model registry/selection, command, messages, tasks, approvals, home, "
          "rotation, revocation, events, listener, the screen; receipts without secrets)")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    _selfcheck()
