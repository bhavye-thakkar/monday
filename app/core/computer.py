"""Monday's hands: deterministic computer control. A model may propose an action; only this code executes it.

- Driver: one persistent `cua-driver mcp --direct` child for UI Automation (elements, element clicks, set_value),
  the list of installed apps and launching them (desktop and Store apps alike).
- Win32 through ctypes: windows, focus, keyboard and mouse input (SendInput), media and volume keys.
- Screen: a PIL grab plus Windows' own OCR engine (winrt), local and ~150 ms for the whole screen. It is the
  fallback for text UI Automation can't see (web pages in Chrome expose no UIA tree).

Every action returns {"ok", "text", "verified", ...}. verified=True means Monday looked at the screen and saw the
result; False means it looked and didn't; None means the result can't be checked, and the text says so.
Self-check: python -m core.computer   (offline parts only; add --live to open and close Notepad)
"""
import asyncio
import contextlib
import difflib
import functools
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psutil

from . import cua_proxy, fullscreen, places, probes
from .clips import looks_secret  # noqa: E402  (one rule: what a clipboard history may keep, what is read out, pasted or recorded)

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "data" / "uploads"          # screenshots become ordinary `files` rows, served by /api/files/{id}
DRIVER_TIMEOUT_S = 20
CURSOR_TIMEOUT_S = 5  # one move of Monday's cursor (Driver._cursor)
LIST_APPS_TIMEOUT_S = 40
START_APPS_TIMEOUT_S = 20
APPS_HALF_S, APPS_HALF_TRIES = 60, 5       # ...read again this soon, so often at most, while one of its two sources gives no answer
APPS_TTL_S = 900                           # installed apps change rarely; list_apps takes ~5 s, so it is cached
WINDOW_WAIT_S = 30                         # how long a launched app may take to show a window (the wait ends when it shows: 2026-11-30, the
#                                            owner's "open vs code" from the phone failed at 10 s while VS Code restored their workspace)
LABEL_WORDS = 4                            # a control's name at most this many words: a longer one is only looked for by its UI name
VENDORS = {"google", "microsoft", "windows", "adobe", "mozilla", "apple", "jetbrains"}  # "google chrome": the app is its last word
TYPO_MIN = 0.86                            # a name this close to an app's (or a well-known one's: "notpad") is that app
NEAR_MIN = 0.7                             # an installed app's name this close to an unknown one is offered ("Did you mean Notepad?")
NEAR_WORD = 0.8                            # ...or one of its own words this close ("photo shop": Microsoft Photos)
READY_WAIT_S = 4.0                         # "open X and write …": X gets this long to be ready for typing, after its window shows
SAW_WAITS_S = (0.1, 0.2, 0.35)             # typed words: looks at the window's controls this far apart, then OCR (2026-10-10: one look at
#                                            0.15 s missed Notepad's text twice in three, and OCR added ~2 s)
READY_STABLE_S = 0.25                      # ...ready = its title unchanged this long (Notepad showed "Notepad" ~0.6 s while it restored
#                                            its tabs, measured 2026-10-10; keys sent then went nowhere: "I can't see it there")
# Editors whose Ctrl+N makes a new, empty document: when the document they open on already holds text (Notepad restores the owner's tabs),
# "open X and write …" writes into a new one, never into the owner's text. An accelerator: other apps type where their cursor is.
NEW_DOCUMENT = ("notepad", "wordpad", "word", "visual studio code", "sublime text")
WORKED_IN_S = 300  # "save it" this long after Monday wrote in a window means that window, wherever the owner has been since
# A new document's own name in its window's title ("Untitled - Notepad", "Untitled-1 - …", Word's "Document2"). Anything else is a file
# (or text Notepad named the tab after): 2026-10-15 "open notepad and write hello" typed into ".env - Notepad", its text unread by UIA
UNTITLED = re.compile(r"^\*?\s*(?:untitled|new\s+(?:document|file|tab)|document\d*)\b", re.I)
URL_WAIT_S = 8
CLOSE_WAIT_S = 5
SAVE_WAIT_S = 5                            # after Enter in a Save dialog, how long the file may take to appear
POLL_S = 0.25
MAX_ELEMENTS = 400
COPY_WAIT_S = 1.5  # what a Ctrl+C or a Copy button puts on the clipboard arrives within this (transfer)
# "copy … from X and paste it in Y" (Computer.transfer): which words, and the app's own Copy button under an answer
LAST_ANSWER = re.compile(r"\b(?:last|latest|newest|recent)\b.*\b(?:answer|reply|response|message|output)\b|^(?:the\s+|its\s+|his\s+)?"
                         r"(?:answer|reply|response|output)$", re.I)
WHOLE = re.compile(r"\b(?:everything|all\s+(?:of\s+)?(?:it|the\s+text)|the\s+whole\s+(?:thing|text|page|document))\b", re.I)
COPY_BUTTON = re.compile(r"^copy(?:\s+(?:message|response|answer|text|code|to\s+clipboard|reply))?$", re.I)
OCR_LINES = 60
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
WIN = sys.platform == "win32"


class ComputerError(Exception):
    pass


LOOK_OFF = "You turned off “Monday can look at my screen” (Settings → Approvals), so it didn't look. Turn it on there to let it."

SESSION_ENDED = re.compile(r"session has ended|call start_session", re.I)
WINDOW_GONE = re.compile(r"\bno window with window_id \d+ exists\b", re.I)


def window_gone(error):
    """Whether the driver reports that a window disappeared before it could be observed."""
    return bool(WINDOW_GONE.search(str(error)))


def done(text, verified=None, **extra):
    return {"ok": True, "text": text, "verified": verified, **extra}


def failed(text, **extra):
    return {"ok": False, "text": text, "verified": False, **extra}


# -- Win32 --------------------------------------------------------------------------------------------------
if WIN:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    dwmapi = ctypes.WinDLL("dwmapi")
    try:  # physical pixels everywhere: OCR boxes, window rects and cursor positions share one coordinate space
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except OSError:
        pass

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                    ("dwExtraInfo", ctypes.c_size_t)]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    class _WTSINFOEX(ctypes.Structure):  # WTSINFOEXW up to SessionFlags; its union holds 64-bit times, so it starts at 8
        _fields_ = [("level", wintypes.DWORD), ("_pad", wintypes.DWORD), ("session_id", wintypes.ULONG), ("state", ctypes.c_int),
                    ("flags", wintypes.LONG)]

    wtsapi32 = ctypes.WinDLL("wtsapi32")
    _ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
    for _fn in ("SetForegroundWindow", "BringWindowToTop", "IsIconic", "IsZoomed", "IsWindowVisible", "GetWindowTextLengthW"):
        getattr(user32, _fn).argtypes = (wintypes.HWND,)
    user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user32.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    user32.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
    user32.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
    user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.OpenInputDesktop.restype = wintypes.HANDLE
    user32.OpenInputDesktop.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    user32.SwitchDesktop.argtypes = (wintypes.HANDLE,)
    user32.CloseDesktop.argtypes = (wintypes.HANDLE,)
    dwmapi.DwmGetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GlobalAlloc.restype, kernel32.GlobalAlloc.argtypes = ctypes.c_void_p, (wintypes.UINT, ctypes.c_size_t)
    kernel32.GlobalLock.restype, kernel32.GlobalLock.argtypes = ctypes.c_void_p, (ctypes.c_void_p,)
    kernel32.GlobalUnlock.argtypes = kernel32.GlobalFree.argtypes = (ctypes.c_void_p,)
    kernel32.OpenProcess.restype, kernel32.OpenProcess.argtypes, kernel32.CloseHandle.argtypes = wintypes.HANDLE, (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD), (wintypes.HANDLE,)
    kernel32.GetProcessTimes.argtypes = (wintypes.HANDLE, *[ctypes.c_void_p] * 4)
    kernel32.GetProcessInformation.argtypes = kernel32.SetProcessInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    user32.OpenClipboard.argtypes = (wintypes.HWND,)
    user32.GetClipboardData.restype, user32.GetClipboardData.argtypes = ctypes.c_void_p, (wintypes.UINT,)
    user32.SetClipboardData.restype, user32.SetClipboardData.argtypes = ctypes.c_void_p, (wintypes.UINT, ctypes.c_void_p)
    user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
    user32.GetAncestor.argtypes, user32.GetAncestor.restype = (wintypes.HWND, wintypes.UINT), wintypes.HWND
    user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = (wintypes.POINT,), wintypes.HWND

KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x1, 0x2, 0x4
HANDS_OFF_S = 2.0        # typing waits this long for the owner to let go of Ctrl, Alt, Shift or the Windows key
TYPE_KEY_DELAY_S = 0.01  # between typed characters (AutoHotkey's default key delay); raise it if an app still drops keys
PASTE_MIN_CHARS = 120    # text this long, or with line breaks, goes in through the clipboard and Ctrl+V: one exact insert instead of thousands
#                          of injected keystrokes (2026-10-13: long dictations arrived garbled or short); the owner's clipboard text is put back
PASTE_SETTLE_S = 0.4     # the app takes the paste a moment after Ctrl+V; the clipboard is put back only after that
MOUSE_MOVE, LEFT_DOWN, LEFT_UP, RIGHT_DOWN, RIGHT_UP, WHEEL, HWHEEL = 0x1, 0x2, 0x4, 0x8, 0x10, 0x800, 0x1000
SW_MAXIMIZE, SW_MINIMIZE, SW_RESTORE, SW_SHOWNOACTIVATE, SW_SHOWMINNOACTIVE = 3, 6, 9, 4, 7
WM_CLOSE = 0x0010
WM_SETTEXT, WM_GETTEXT, WM_GETTEXTLENGTH, EM_REPLACESEL, BM_CLICK, EM_SETSEL = 0x000C, 0x000D, 0x000E, 0x00C2, 0x00F5, 0x00B1
SAVE_NAME_IDS = (1001, 0x47C, 0x480)  # the file name's Edit in Windows' Save boxes: today's, and the older ones'
NUDGE_PX, SIZE_STEP, MIN_SIZE = 80, 1.25, (320, 240)  # a window nudged this far; made bigger / smaller by this; never smaller (physical px)
PLACES = ("left", "right", "center", "smaller", "bigger", "up", "down", "nudge_left", "nudge_right")  # (2026-12-12, Phase 5: Blu's windowRect)
PLACE_WORDS = {"left": "on the left half", "right": "on the right half", "center": "in the middle", "smaller": "smaller", "bigger": "bigger",
               "up": "up a little", "down": "down a little", "nudge_left": "left a little", "nudge_right": "right a little"}


_LOAD_ASKED = re.compile(r"\b(?:usage|load|us(?:e|es|ing|ed)|busy|percent|doing|free|left)\b|%", re.I)
_PC_STATE = re.compile(r"\b(?:status|busy|doing|load|slow\w*|ok(?:ay)?|alright|fine|perform\w*|wrong|everything|cpu|processor|ram|memory|gpu|graphics|"
                       r"battery|charg(?:e|ed|ing)|plugged|space|storage|disk|phone)\b|\bdrive\b.*\b(?:full|free|left)\b|\b(?:full|free|left)\b.*\bdrive\b|^how(?:'s|\s+is|\s+are)\b", re.I)  # (what Core's system_text can say)
_THE_PC = r"(?=.*\b(?:pc|laptop|computer|machine|system|windows)\b)"  # (named: "what's the temperature" is the weather, "when does it start" a meeting)
_BT_THING = r"(?:mouse|keyboard|head\s?phones?|head\s?set|ear\s?phones?|ear\s?buds?|air\s?pods|speakers?|controller|gamepad)"
_NET = r"(?:(?:my|the|our|this)\s+)?(?:internet|net|wi-?\s?fi|network|connection|download)(?:\s+connection)?"
_PC_FACTS = [(k, re.compile(rx, re.I)) for k, rx in (
    ("browser", r"^(?:what(?:'s|\s+is)\s+(?:my|the)\s+default\s+(?:web\s+)?browser|(?:which|what)\s+browser\s+is\s+(?:(?:my|the|set\s+as)\s+)*default(?:\s+one)?)(?:\s+(?:here|on\s+this\s+(?:pc|laptop|computer)))?$"),
    ("update", r"^(?:(?:is|are)\s+there\s+(?:an?\s+|any\s+)?(?:new\s+)?windows\s+updates?(?:\s+(?:waiting|available|pending))?|do\s+i\s+have\s+(?:any\s+)?(?:windows\s+updates?|(?:pending|waiting)\s+updates)|is\s+(?:(?:my\s+)?windows|my\s+(?:pc|laptop|computer))\s+up\s?-?to\s?-?date|when\s+(?:did\s+(?:windows|my\s+(?:pc|laptop|computer))\s+last\s+update|was\s+(?:the|my)\s+last\s+windows\s+update))$"),
    ("me", r"^what(?:'s|\s+is)\s+(?:my|the)\s+(?:windows\s+)?user\s?name$"),
    ("printer", r"^(?:(?:which|what)\s+printers?\s+(?:do\s+i\s+have|(?:is|are)\s+(?:connected|installed|there|(?:(?:my|the)\s+)?default))|what(?:'s|\s+is)\s+my\s+(?:default\s+)?printer(?:\s+called)?)$"),
    ("plugged", r"^(?:(?:do\s+i|does\s+(?:my|this)\s+(?:pc|laptop|computer))\s+have\s+(?:an?|any)\s+(?:web\s?cam(?:era)?|camera|mic(?:rophone)?|printer)s?(?:\s+(?:connected|plugged\s+in|installed|(?:here|on\s+(?:this|my)\s+(?:pc|laptop|computer))))?|"
                r"(?:what|which)\s+(?:web\s?cam(?:era)?s?|cameras?|mic(?:rophone)?s?|usb\s+(?:devices?|things?))\s+(?:do\s+i\s+have|(?:is|are)\s+(?:connected|plugged\s+in|there))(?:\s+(?:to|on)\s+(?:this|my)\s+(?:pc|laptop|computer))?|"
                r"is\s+(?:my|the|an?y?)\s+(?:web\s?cam(?:era)?|camera|mic(?:rophone)?)\s+(?:still\s+)?(?:connected|plugged\s+in)|is\s+(?:my|the)\s+printer\s+(?:still\s+)?(?:online|offline|on|connected|ready|reachable))(?:\s+(?:right\s+)?now)?$"),
    ("keys", r"^(?:(?:which|what)\s+(?:language|layout)\s+is\s+my\s+keyboard(?:\s+(?:in|on|set\s+to))?|(?:which|what)\s+keyboard\s+(?:language|layout)\s+(?:am\s+i\s+using|do\s+i\s+have|is\s+(?:on|active|set))|what(?:'s|\s+is)\s+my\s+keyboard(?:'s)?\s+(?:language|layout))$"),
    ("night", r"^is\s+(?:(?:the|my|windows)\s+)*night\s?light\s+(?:on|off|enabled|active)(?:\s+now)?$"),
    ("new", r"^(?:(?:which|what)\s+(?:(?:new\s+)?(?:apps?|programs?|software)\s+)?(?:did|have)\s+i\s+(?:(?:recently|last|just)\s+)?install(?:ed)?(?:\s+(?:recently|lately|last))?|(?:show|list|tell)\s+(?:me\s+)?(?:the\s+|my\s+)?(?:recently|last|newly)\s+installed\s+(?:apps?|programs?|software))$"),
    ("users", r"^(?:(?:which|what)\s+(?:apps?|programs?)\s+(?:is|are)|(?:is\s+)?(?:any(?:thing|one|body)|some(?:thing|one|body)|(?:any|some)\s+(?:apps?|programs?))(?:\s+is)?|who(?:'s|\s+is)|what(?:'s|\s+is))\s+(?:currently\s+|still\s+|now\s+)?"
              r"(?:using|accessing|recording\s+(?:with|through)|listening\s+(?:to|through)|watching\s+(?:me\s+)?through)\s+(?:my\s+|the\s+)?(?:web\s?cam(?:era)?|camera|mic(?:rophone)?)(?:\s+(?:right\s+)?now)?$|"
              r"^(?:who|can\s+any\s?(?:one|body))\s+(?:can\s+)?hear\s+me(?:\s+(?:right\s+)?now)?$|^(?:is\s+(?:any|some)\s?(?:one|body)|who(?:'s|\s+is))\s+listening(?:\s+to\s+me|\s+in)?(?:\s+(?:right\s+)?now)?$|"
              r"^is\s+(?:my|the)\s+(?:web\s?cam(?:era)?|camera|mic(?:rophone)?)\s+(?:being\s+used|in\s+use)(?:\s+(?:by\s+\w+(?:\s+\w+)?|(?:right\s+)?now))?$|^(?:which|what)\s+(?:app|program)\s+(?:last\s+used|used)\s+(?:my|the)\s+(?:web\s?cam(?:era)?|camera|mic(?:rophone)?)(?:\s+last)?$"),
    ("loud", r"^(?:(?:which|what)\s+(?:app|program|window|tab)s?\s+(?:is|are)\s+(?:making|playing|causing)\s+(?:(?:the|this|that|all|any|some)\s+)*(?:sounds?|noises?|audio)|where(?:'s|\s+is)\s+(?:this|that|the)\s+(?:sound|noise|music|audio)\s+coming\s+from|"
             r"what(?:'s|\s+is)\s+(?:making|playing)\s+(?:(?:the|this|that|all)\s+)*(?:sounds?|noises?|audio))(?:\s+(?:right\s+)?now)?$"),
    ("speed", rf"^(?:(?:(?:what(?:'s|\s+is)|check|test|measure|tell\s+me|how(?:'s|\s+is))\s+)?{_NET}(?:'s)?\s+speed(?:\s+test)?|(?:(?:run|do|start|make)\s+)?(?:an?\s+|the\s+)?(?:internet\s+|wi-?\s?fi\s+)?speed\s?test|"
              rf"how\s+(?:fast|slow|good)\s+is\s+{_NET}|is\s+{_NET}\s+(?:so\s+|very\s+|really\s+)?(?:slow|fast))(?:\s+(?:right\s+)?now|\s+today)?$"),
    ("paired", rf"^(?!.*\b(?:how\s+(?:do|can|to)|phone|wi-?\s?fi|network|router|disconnect|usb)\b)(?:what(?:'s|\s+is)\s+(?:connected|paired)\s+(?:to|with|over|by)\s+(?:my\s+)?bluetooth|(?:what|which|list|show|are\s+(?:there\s+)?any)\b.*\bdevices?\b.*\b(?:connected|paired)\b|(?:list|show)\s+(?:me\s+)?(?:my\s+)?bluetooth\s+devices|"
               rf"(?:is|are)\s+(?:my|the)\s+(?:\w+\s+)?{_BT_THING}\s+(?:still\s+)?(?:connected|paired)|(?!.*\b(?:long|last|replace|change|buy|kind|type)\b)(?:what|how|is|show|check|tell)\b.*(?:\bbattery\b.*\b(?:my|the)\s+(?:\w+\s+)?{_BT_THING}\b|\b(?:my|the)\s+(?:\w+\s+)?{_BT_THING}\b.*\bbattery\b))"),
    ("startup", r"^(?!.*\b(?:stop|disable|enable|remove|turn|add|don'?t|open|make)\b.*\b(?:start-?\s?up|start(?:ing|s)?)\b)(?:.*\bstart-?\s?up\s+(?:apps?|programs?)\b|"
                r"(?:what|which|show|list)\b.*\b(?:start|run|open|launch|load)s?\b.*\b(?:with\s+(?:windows|(?:my|the|this)\s+(?:pc|laptop|computer))|at\s+(?:start-?\s?up|boot|log\s?in|sign-?\s?in)|on\s+(?:start-?\s?up|boot)|"
                r"(?:when|once)\s+(?:i\s+(?:sign|log|turn|start|switch)|windows\s+starts|(?:my|the|this)\s+(?:pc|laptop|computer)\s+(?:starts|boots|turns))))"),
    ("guard", r"^(?:is|are)\s+(?:my\s+|the\s+|this\s+)?(?:(?:pc|laptop|computer)(?:'s)?\s+)?(?:windows(?:'s?)?\s+)?(?:anti-?\s?virus|virus\s+protection|fire\s?wall|defender)(?:\s+(?:and|or)\s+(?:my\s+|the\s+)?(?:fire\s?wall|anti-?\s?virus))?\s+"
              r"(?:(?:still|turned|switched)\s+)*(?:on|off|running|active|enabled|disabled|working)(?:\s+(?:right\s+)?now)?$|^(?:is\s+(?:my|this)\s+(?:pc|laptop|computer)|am\s+i)\s+protected(?:\s+(?:from|against)\s+viruses)?$"),
    ("age", r"^how\s+old\s+is\s+(?:my|this|the)\s+(?:pc|laptop|computer|machine)$|^when\s+(?:was\s+(?:my|this|the)\s+(?:pc|laptop|computer)\s+(?:made|built|bought)|did\s+i\s+(?:buy|get)\s+(?:my|this)\s+(?:pc|laptop|computer))$"),
    ("heat", r"^(?=.*\b(?:pc|laptop|computer|machine|cpu|gpu|processor|graphics)\b).*\b(?:temperature|temp|hot|overheat(?:ing|ed)?)\b"),
    ("wear", r"^(?!.*\b(?:phone|remote|car|watch|mouse|keyboard|head\w+|ear\w+|how\s+(?:do|can|to))\b)(?:.*\bbattery\b.*\b(?:health\w*|worn|wear|condition|degraded|capacity|cycles)\b|.*\b(?:health\w*|worn|condition|capacity|wear|cycles|should\s+i\s+replace)\b.*\bbattery\b|"
             r"is\s+(?:my|the)\s+battery\s+(?:still\s+)?(?:ok(?:ay)?|good|bad)$|how\s+old\s+is\s+(?:my|the)\s+(?:(?:laptop|pc|computer)(?:'s)?\s+)?battery$)"),
    ("disk", r"^(?!.*\b(?:space|room|full|free|left|fail\w*|dying|healthy?|ok(?:ay)?|slow|fast|broken|buy|should)\b)(?:do|does|is|what|which|how\s+many)\b.*\b(?:ssd|hdd|nvme|hard\s+(?:disk|drive)s?)\b"),
    ("touch", r"^(?:do|does|is|has)\b(?!.*\b(?:working|broken|on|off)\b).*\btouch\s?-?screen\b"), ("screens", r"\bhow\s+many\s+(?:\w+\s+)?(?:monitors|screens|displays)\b(?!.*\b(?:can|could|support)\b)"),
    ("name", r"^(?!.*\b(?:rename|change|set|give)\b)(?:.*\b(?:pc|laptop|computer|machine)(?:'s)?\s+name\b|.*\bname\s+of\s+(?:my|this|the)\s+(?:pc|laptop|computer|machine)\b|.*\b(?:pc|laptop|computer)\s+called\b|.*\bhost\s?name\b)"),
    ("all", rf"^{_THE_PC}.*\bspec(?:s|ifications?)\b"),
    ("ontime", r"^(?:(?:for\s+)?how\s+(?:long|many\s+hours|much\s+time)\s+(?:(?:was|has|did|is)\s+{0}\s+(?:been\s+)?(?:turned\s+on|switched\s+on|on|running|run|up|awake|stay\s+on)|(?:was\s+i|have\s+i\s+been)\s+on\s+{0})|"
               r"(?:when|(?:at\s+)?what\s+time)\s+(?:did\s+(?:i|{0})\s+(?:first\s+)?(?:(?:turn|switch)\s+(?:on|off)|start(?:\s+up)?|shut\s+down)(?:\s+{0})?|was\s+{0}\s+(?:first\s+)?(?:(?:turned|switched)\s+(?:on|off)|started|shut\s+down)))\s+"
               r"(?:today|yesterday|this\s+morning)$|^(?:what(?:'s|\s+is|\s+was)|show(?:\s+me)?|how\s+(?:much|high)\s+(?:is|was))\s+my\s+screen\s?time(?:\s+(?:for\s+|of\s+)?(?:today|yesterday))?$".format(r"(?:my|the|this)\s+(?:pc|laptop|computer)")),
    ("slept", r"^(?:when\s+(?:did\s+{0}\s+(?:last\s+)?(?:go\s+(?:in)?to\s+sleep|fall\s+asleep|sleep|wake(?:\s+up)?)(?:\s+last)?|(?:was|has)\s+{0}\s+(?:last\s+)?(?:been\s+)?(?:asleep|sleeping|woken(?:\s+up)?))|"
              r"(?:for\s+)?how\s+long\s+(?:did\s+{0}\s+sleep|(?:was|has)\s+{0}\s+(?:been\s+)?(?:asleep|sleeping))|did\s+{0}\s+(?:go\s+to\s+)?sleep)(?:\s+(?:for|last\s+night|today|tonight|this\s+morning|yesterday))?$".format(r"(?:my|the|this)\s+(?:pc|laptop|computer|windows)")),
    ("up", r"\buptime\b|\bhow\s+long\s+(?:has|have|is)\b.*\b(?:pc|laptop|computer|windows|system|machine)\b.*\b(?:on|up|running)\b|"
           rf"^{_THE_PC}.*\b(?:when|last)\b.*\b(?:pc|laptop|computer|windows|system|machine)\s+(?:(?:last|was|get|got|been|did|has|had)\s+)*(?:re)?(?:start|boot)(?:ed)?\b|^when\s+(?:did\s+i\s+last\s+(?:restart|reboot|shut\s+down|turn\s+(?:on|off))(?:\s+(?:my|this|the)\s+(?:pc|laptop|computer))?|was\s+(?:my|the)\s+last\s+(?:restart|reboot|shut\s?down)|did\s+i\s+(?:(?:start|turn\s+on|switch\s+on|boot(?:\s+up)?)\s+(?:my|this|the)\s+(?:pc|laptop|computer)|(?:turn|switch)\s+(?:my|this|the)\s+(?:pc|laptop|computer)\s+on)(?:\s+(?:today|this\s+morning))?)$"),
    ("windows", r"\bwindows\b.*\b(?:version|edition|build)\b|\b(?:version|edition|build)\b.*\bwindows\b|\boperating\s+system\b|\b(?:which|what)\s+os\b|"
                r"\b(?:which|what)\s+windows\s+(?:do\s+i\s+have|am\s+i\s+(?:on|using)|is\s+this)$|^(?:is|do|does|am|what|which)\b.*\b(?:32|64)[\s-]*bit\b"),
    ("cpu", r"\b(?:what|which|name|model)\b.*\b(?:processor|cpu)\b|\bhow\s+many\s+(?:\w+\s+)?cores\b.*\b(?:i|my|this|the)\b"), ("gpu", r"^do(?:es)?\s+(?:i|(?:my|this)\s+\w+)\s+have\b.*\b(?:gpu|graphics\s+card|nvidia|geforce|radeon)\b|\b(?:what|which|name|model)\b.*\b(?:gpu|(?:graphics?|video)(?:\s+card)?)\b"),
    ("screen", r"\bresolution\b|\brefresh\s+rate\b"),
    ("model", r"\b(?:which|what)\s+(?:laptop|pc|computer)\s+(?:do\s+i\s+have|is\s+this|am\s+i\s+using)\b|\bmodel\b.*\b(?:laptop|pc|computer)\b|\b(?:laptop|pc|computer)(?:'s)?\s+model\b"))]


def pc_answers(asked):
    """Does Monday know this from the PC itself (pc_fact, or Core's system_text)? Else it is no question for its status: "what is my serial number" got
    the processor's load (2026-12-26)."""
    return bool(_PC_STATE.search(asked) or any(rx.search(asked.strip(" ?.!")) for _, rx in _PC_FACTS))


RADIO_GAP_S = 2  # off, this long, on again
SLOW_OPEN_S = 3  # an app that takes longer to show its window: the log says where the time went
PINGS = 10  # test packets each way (Computer.network_fault), one a second


def net_speed(client=None, clock=time.monotonic, limit=25_000_000, long=4.0):
    """(Mbit/s that come in, ms until an answer, MB used), measured now: a file of nothing from Cloudflare's own speed test, 25 MB or 4 s of it.
    The first third of the time isn't counted: a connection starts slowly. None when nothing came."""
    import httpx
    at = "https://speed.cloudflare.com/__down?bytes="
    try:
        with client or httpx.Client(verify=probes.tls(), timeout=5) as c:
            c.get(at + "0").raise_for_status()  # (the connection itself, before the clock runs)
            t0 = clock()
            c.get(at + "0")
            ms, marks, n = (clock() - t0) * 1000, [], 0
            with c.stream("GET", f"{at}{limit}") as r:
                r.raise_for_status()
                for part in r.iter_bytes():
                    n += len(part)
                    marks.append((clock(), n))
                    if marks[-1][0] - marks[0][0] > long:
                        break
    except httpx.HTTPError:
        return None
    if len(marks) < 2:
        return None
    a = next(m for m in marks if m[0] >= marks[0][0] + (marks[-1][0] - marks[0][0]) / 3)
    a = a if a[0] < marks[-1][0] else marks[0]
    return (marks[-1][1] - a[1]) * 8 / 1e6 / max(1e-3, marks[-1][0] - a[0]), ms, n / 1e6


def speed_words(got):
    if not got:
        return "I couldn't measure it: no answer came from the internet just now."
    down, ms, mb = got
    good = "That's slow: pages and videos will make you wait." if down < 5 else "That's fine for calls and HD video." if down < 25 else "That's enough for 4K video and big downloads."
    return f"About {down:.0f} Mbit/s come in right now, and an answer takes {ms:.0f} ms. {good} (Measured with {mb:.0f} MB from Cloudflare.)" if down >= 1 else \
        f"Only {down:.1f} Mbit/s come in right now, and an answer takes {ms:.0f} ms. {good} (Measured with {mb:.0f} MB from Cloudflare.)"


def paired():
    """[(name, connected, battery % or None)] of the Bluetooth devices this PC knows, as Windows says it (about 2.5 s), or None when it says nothing."""
    ps = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; $d = @(Get-PnpDevice -Class Bluetooth -PresentOnly | Where-Object { $_.InstanceId -match '^BTH(ENUM|LE)\\\\DEV_' }); if ($d) { "
          "$p = Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName '{83DA6326-97A6-4088-9453-A1923F573B29} 15','{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2'; "
          "foreach ($x in $d) { $v = @($p | Where-Object { $_.InstanceId -eq $x.InstanceId }); \"$($v[0].Data)|$($v[1].Data)|$($x.FriendlyName)\" } }")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, timeout=20, creationflags=0x08000000)
    except (OSError, subprocess.TimeoutExpired):
        return None
    got = [x.split("|", 2) for x in r.stdout.decode("utf-8", "replace").splitlines() if x.count("|") >= 2]
    return None if r.returncode else [(n.strip(), on == "True", int(b) if b.isdigit() else None) for on, b, n in got if n.strip()]


_THING = re.compile(r"\b(?:(?P<camera>web\s?cam(?:era)?|camera)|(?P<microphone>mic(?:rophone)?)|(?P<printer>printer)|(?P<usb>usb))s?\b", re.I)
_THING_ASK = {"camera": "PNPClass='Camera' OR (PNPClass='Image' AND Service='usbvideo')", "microphone": "PNPClass='AudioEndpoint' AND DeviceID LIKE '%{0.0.1.%'", "usb": r"DeviceID LIKE 'USB\\%' AND PNPClass<>'USB'"}


def plugged(kind):
    """The names of the cameras, microphones or USB devices that are there, or [(printer, is the default, Windows calls it offline)], as Windows says it (about 2 s); None when it says nothing."""
    ps = "$ErrorActionPreference='Stop'; [Console]::OutputEncoding = [Text.Encoding]::UTF8; " + (
        "Get-CimInstance Win32_Printer | ForEach-Object { \"$($_.Default)|$($_.WorkOffline)|$($_.PortName)|$($_.Name)\" }" if kind == "printer" else
        f"Get-CimInstance Win32_PnPEntity -Filter \"{_THING_ASK[kind]}\" | Where-Object Present | ForEach-Object {{ $_.Name }}")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, timeout=20, creationflags=0x08000000)
    except (OSError, subprocess.TimeoutExpired):
        return None
    rows = [x.strip() for x in r.stdout.decode("utf-8", "replace").splitlines() if x.strip()]
    if r.returncode:
        return None
    return list(dict.fromkeys(rows)) if kind != "printer" else [(n, d == "True", off == "True") for d, off, port, n in (x.split("|", 3) for x in rows if x.count("|") >= 3) if not re.match(r"(?:nul|portprompt|file|shrfax|xps\w*):", port, re.I)]


def plugged_words(asked, got=None):
    """"do I have a camera", "is my printer online": what Windows lists. That a printer isn't called offline is no proof it would print, so that is how it is said."""
    kind = next(k for k, v in _THING.search(asked).groupdict().items() if v)
    got = plugged(kind) if got is None else got
    if got is None:
        return f"Windows didn't say which {'USB devices' if kind == 'usb' else kind + 's'} are there."
    if kind == "printer":
        if not got:
            return "Windows has no printer, only the ones that save a file (a PDF, for example)."
        n, _, off = next((x for x in got if x[1]), got[0])
        rest = ", ".join(x[0] for x in got if x[0] != n)
        return (f"Windows calls {n} offline: it is switched off or not reachable right now." if off else f"Windows has {n} and doesn't call it offline. Whether it prints shows only when you print.") + (f" It also has {rest}." if rest else "")
    name = "USB device" if kind == "usb" else kind
    return f"No {name} is connected, as far as Windows sees." if not got else f"One {name} is connected: {got[0]}." if len(got) == 1 else f"{len(got)} {name}s are connected: {', '.join(got)}."


def used_words(asked, got=None):
    """Who has the microphone open, by Windows' own list of its programs. The camera has no such list: since Windows 11 24H2 its record is a file only administrators may read, and the old
    one in the registry stopped (2026-12-29: here it says October), so that is said instead of a "nobody" that can't be known."""
    from . import mixer
    if not re.search(r"\b(?:mic|hear|listen)", asked, re.I):
        return "Windows keeps who uses the camera in a file that programs like me can't read. Windows' own Settings show it: Privacy & security, Camera, “Recent activity”."
    try:
        got = mixer.recording() if got is None else got
    except Exception as e:  # (no microphone, or Windows doesn't say)
        return f"I couldn't ask Windows who uses the microphone: {e}."
    names = list(dict.fromkeys(program_name(exe, pid) for exe, pid in got.items()))
    others, me = [n for n in names if n != "Monday"], "Monday" in names
    return (f"{' and '.join(others)} {'have' if len(others) > 1 else 'has'} your microphone open right now." + (" So do I, to hear my name." if me else "") if others else
            "Only I have your microphone open right now, to hear my name." if me else "No app has your microphone open right now.") + " (Windows' own list for the default microphone.)"


def program_name(exe, pid):
    try:
        return exe_name(exe, f'"{psutil.Process(pid).exe()}"') if pid else exe.removesuffix(".exe").title()
    except psutil.Error:
        return exe.removesuffix(".exe").title()


def loud_now(sessions=None, reads=8, wait=0.1):
    """The programs that make sound now ("chrome.exe"), by Windows' own meters over most of a second."""
    from . import mixer
    out = {}
    for i in range(reads):
        for s in (sessions or mixer._sessions)():
            if s.peak() > 0.002:
                out[s.exe or "Windows"] = getattr(s, "pid", 0)
        time.sleep(wait if i < reads - 1 else 0)
    return out


def loud_words(got=None):
    got = loud_now() if got is None else got
    names = [program_name(exe, pid) for exe, pid in got.items()]
    if not names:
        return "No program is making a sound right now, by Windows' own meters."
    tab = " In a browser, the tab with a small speaker on it is the one." if any(x in got for x in ("chrome.exe", "brave.exe", "msedge.exe", "firefox.exe", "opera.exe")) else ""
    return f"{' and '.join(dict.fromkeys(names))} {'are' if len(set(names)) > 1 else 'is'} making the sound.{tab} Say “mute {names[0]}” to silence it."


_AN_APP = r"(?!(?:my|the|this|that|a|an|it|windows|monday)\b)[\w .+&'-]{2,30}?"
_APP_ASKED = re.compile(rf"^(?:(?:which|what)\s+version\s+of\s+(?P<a>{_AN_APP})\s+(?:do\s+i\s+have|am\s+i\s+(?:on|using|running)|is\s+(?:installed|this))(?:\s+installed)?|(?:which|what)\s+(?P<b>{_AN_APP})\s+version\s+(?:do\s+i\s+have|am\s+i\s+(?:on|using|running)|is\s+(?:installed|this))|"
                        rf"what(?:'s|\s+is)\s+my\s+(?P<c>{_AN_APP})\s+version|when\s+(?:did\s+i\s+install\s+(?P<d>{_AN_APP})|was\s+(?P<e>{_AN_APP})\s+installed)|"
                        rf"how\s+much\s+(?:disk\s+)?(?:space|storage|room)\s+(?:does|is)\s+(?P<f>{_AN_APP})\s+(?:take|taking|use|using)(?:\s+up)?|"
                        rf"(?:how\s+(?:big|large)\s+is|what(?:'s|\s+is)\s+the\s+size\s+of)\s+(?:the\s+)?(?P<g>{_AN_APP})\s+(?:app|program|on\s+(?:my|this)\s+(?:pc|laptop|computer))|"
                        rf"(?:where|(?:in\s+)?(?:which|what)\s+folder)\s+(?:is\s+(?:the\s+)?(?P<h>{_AN_APP})(?:\s+(?:app|program))?\s+installed(?:\s+in)?|did\s+i\s+install\s+(?:the\s+)?(?P<i>{_AN_APP})(?:\s+(?:app|program))?(?:\s+in)?))$", re.I)


def fact_kind(asked):
    """Which of the PC's facts the words ask for, or None."""
    return next((k for k, rx in _PC_FACTS if rx.search(asked.strip(" ?.!"))), None) or ("app" if program_words(asked) else None)


def guard():
    """(antivirus, firewall) as Windows' own Security Center rates them: 0 good, 1 not watched, 2 off or out of date, 3 paused; None: it doesn't say."""
    def ask(what):
        got = ctypes.c_int(-1)
        return got.value if ctypes.WinDLL("wscapi").WscGetSecurityProviderHealth(what, ctypes.byref(got)) == 0 else None
    try:
        return ask(4), ask(1)
    except (OSError, AttributeError):
        return None, None


def guard_words(asked, got):
    says = {0: "is on", 1: "isn't watched by Windows, so I can't tell whether it's on", 2: "is off or out of date", 3: "is paused", None: "is something Windows doesn't tell me about"}
    both = [("antivirus", got[0]), ("firewall", got[1])]
    named = [x for x in both if re.search({"antivirus": r"virus|defender", "firewall": r"fire\s?wall"}[x[0]], asked, re.I)]
    rows = both if not named or re.search(r"\bprotected\b", asked, re.I) else named
    own = re.search(r"\bdefender\b", asked, re.I)  # (which program it is, Windows' rating doesn't say)
    return "By Windows' own Security Center, " + " and ".join(f"your {n} {says.get(v, says[None])}" for n, v in rows) + "." + (
        " That's the one that guards this PC now, Defender or another." if own else "") + (" Open Windows Security to see why." if any(v in (2, 3) for _, v in rows) else "")


def paired_words(got):
    if got is None:
        return "Windows didn't tell me about the Bluetooth devices."
    on, off = [f"{n} ({b}% battery)" if b is not None else n for n, c, b in got if c], [*dict.fromkeys(n for n, c, _ in got if not c)]
    return (f"Connected over Bluetooth: {', '.join(on)}." if on else "Nothing is connected over Bluetooth now.") + (f" This PC also knows: {', '.join(off)}." if off else "")


def battery_wear():
    """(what the battery was made to hold, what a full charge holds now) in Wh, from Windows' own report (about 2 s; WMI took two minutes), or None."""
    if sys.platform != "win32":
        return None
    try:
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["powercfg", "/batteryreport", "/xml", "/output", f"{d}\\b.xml"], capture_output=True, timeout=20, creationflags=0x08000000)
            text = Path(d, "b.xml").read_text(encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    new, now = (int(m[1]) / 1000 if (m := re.search(rf"<{k}>\s*(\d+)", text)) else 0 for k in ("DesignCapacity", "FullChargeCapacity"))
    return (new, now) if new and now else None


def wear_words(wear):
    """“How healthy is my battery?” from battery_wear()."""
    if not wear:
        return "Windows doesn't say how healthy this PC's battery is." if psutil.sensors_battery() else "Windows reports no battery on this PC."
    new, now = wear
    share = min(100, round(now / new * 100))
    return f"A full charge holds {share}% of what the battery was made for: {now:.0f} of {new:.0f} Wh. " + (
        "That is healthy." if share >= 80 else "It is worn, so a charge lasts that much shorter" + ("." if share >= 60 else "; a new battery would bring that back."))


def _reg_values(root, key, view=0):
    import winreg
    try:
        with winreg.OpenKey(root, key, 0, winreg.KEY_READ | view) as h:
            return [winreg.EnumValue(h, i)[:2] for i in range(winreg.QueryInfoKey(h)[1])]
    except OSError:
        return []


def exe_name(entry, command):
    # the program's own name ("Realtek HD Audio Universal Service"), else the entry's
    import win32api
    exe = re.search(r'"([^"]+\.exe)"|(\S.*?\.exe)\b', os.path.expandvars(str(command)), re.I)
    try:
        exe = exe[1] or exe[2]
        lang = "%04x%04x" % win32api.GetFileVersionInfo(exe, r"\VarFileInfo\Translation")[0]
        told = (win32api.GetFileVersionInfo(exe, rf"\StringFileInfo\{lang}\FileDescription") or "").strip()
    except Exception:  # (no such file, or it says nothing of itself)
        told = ""
    return told or re.sub(r"AutoLaunch_\w+$|^electron\.app\.|\.(?:exe|lnk)$", "", entry)


def store_name(family):
    # a Store app's name as the Start menu has it ("WhatsApp"), else its package's
    import winreg
    name, _, publisher = family.partition("_")
    packages = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, packages) as h:
            full = next(k for k in (winreg.EnumKey(h, i) for i in range(winreg.QueryInfoKey(h)[0])) if k.startswith(name + "_") and k.endswith("_" + publisher))
        said = dict(_reg_values(winreg.HKEY_CURRENT_USER, rf"{packages}\{full}")).get("DisplayName") or ""
        if said.startswith("ms-resource:"):  # ("ms-resource:AppName": Windows looks it up in the package itself)
            key, out = said[12:].lstrip("/"), ctypes.create_unicode_buffer(256)
            said = next((out.value for at in (f"//{key}", f"//{name}/Resources/{key}", f"//{name}/{key}")
                         if ctypes.windll.shlwapi.SHLoadIndirectString(f"@{{{full}?ms-resource:{at}}}", out, 256, None) == 0 and out.value), "")
    except (OSError, StopIteration):
        said = ""
    return said or re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name.split(".")[-1])


def startup_list():
    """What starts when the owner signs in, as Windows' own list has it (Run keys, the Startup folders, Store apps) -> [(its name, switched on, where Windows keeps
    that switch: ("user" | "all" | "store", the key, the value))]. "all": for everyone on this PC, an administrator's to switch."""
    import winreg
    base, rows = r"Software\Microsoft\Windows\CurrentVersion", []

    for root, folder, whose in ((winreg.HKEY_CURRENT_USER, "APPDATA", "user"), (winreg.HKEY_LOCAL_MACHINE, "PROGRAMDATA", "all")):
        for key, flags, view in ((rf"{base}\Run", "Run", 0), (r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run", "Run32", 0)):
            switches = rf"{base}\Explorer\StartupApproved\{flags}"
            said = dict(_reg_values(root, switches))
            rows += [(exe_name(entry, command), not (said.get(entry) or b"\0")[0] & 1, (whose, switches, entry)) for entry, command in _reg_values(root, key)]
        switches = rf"{base}\Explorer\StartupApproved\StartupFolder"
        said = dict(_reg_values(root, switches))
        for f in sorted(Path(os.environ.get(folder, "")).glob(r"Microsoft\Windows\Start Menu\Programs\Startup\*.*")):
            if f.name.lower() != "desktop.ini":
                rows.append((f.stem, not (said.get(f.name) or b"\0")[0] & 1, (whose, switches, f.name)))
    store = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\SystemAppData"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, store) as h:
            for package in (winreg.EnumKey(h, i) for i in range(winreg.QueryInfoKey(h)[0])):
                with winreg.OpenKey(h, package) as p:
                    for task in (winreg.EnumKey(p, i) for i in range(winreg.QueryInfoKey(p)[0])):
                        state = dict(_reg_values(winreg.HKEY_CURRENT_USER, rf"{store}\{package}\{task}")).get("State")
                        if state is not None:  # (2 and 4: switched on, by the owner or by a policy)
                            rows.append((store_name(package), state in (2, 4), ("store", rf"{store}\{package}\{task}", "State")))
    except OSError:
        pass
    return rows


def startup_apps():
    """-> (the names of what starts with Windows, the names of what is switched off there)"""
    rows = startup_list()
    on = {n for n, yes, _ in rows if yes}
    return sorted(on, key=str.lower), sorted({n for n, *_ in rows} - on, key=str.lower)


def _startup_write(where, on):
    """The value Windows' own Settings writes for that switch, in the owner's part of the registry."""
    import winreg
    kind, key, value = where
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as h:
        if kind == "store":
            winreg.SetValueEx(h, value, 0, winreg.REG_DWORD, 2 if on else 1)
        else:  # (off: since when, as a Windows file time)
            winreg.SetValueEx(h, value, 0, winreg.REG_BINARY, b"\2" + bytes(11) if on else b"\3\0\0\0" + int((time.time() + 11644473600) * 10**7).to_bytes(8, "little"))


def startup_switch(name, on, rows=startup_list, write=_startup_write):
    """One app's switch in Windows' own start-up list, turned and read back (2026-12-24: "stop WhatsApp from starting with Windows" stopped Monday's own work).
    Only what is in that list: nothing new is made to start. rows, write: stand-ins in the check."""
    want = re.sub(r"^(?:the|my)\s+|\s+(?:app|application|program)$", "", name.strip(" .\"“”'"), flags=re.I).lower()
    flat = lambda x: re.sub(r"[^\w]+", "", x.lower())  # noqa: E731  ("whats app")
    found = [r for r in rows() if flat(want) and re.search(rf"(?<!\w){re.escape(want)}(?!\w)", r[0], re.I) or flat(r[0]) == flat(name)]  # ("whats app")
    found = [r for r in found if r[0].lower() == want] or [r for r in found if r[0].lower().endswith(want)] or found
    names = sorted({r[0] for r in found}, key=str.lower)
    if not names:
        return failed(f"“{name}” isn't in Windows' start-up list, so there's nothing for me to switch." + (" Its own settings may have a switch for that." if on else ""))
    if len(names) > 1:
        return failed(f"Which one: {', '.join(names)}?")
    it = names[0]
    if all(r[1] == on for r in found):
        return done(f"{it} {'already starts' if on else 'was already switched off: it doesn’t start'} with Windows.", verified=True)
    todo = [r for r in found if r[1] != on]
    if any(r[2][0] == "all" for r in todo):
        return failed(f"{it} is set to start for everyone on this PC, and Windows lets only an administrator switch that. You can do it in Windows' Settings, under Apps, Startup.")
    try:
        for r in todo:
            write(r[2], on)
    except OSError as e:
        return failed(f"Windows didn't let me switch that for {it}: {e}")
    if any(r[1] != on for r in rows() if r[0] == it):
        return failed(f"Windows still has {it} switched {'off' if on else 'on'} in its start-up list.")
    return done(f"{it} starts with Windows from now on." if on else f"{it} no longer starts with Windows. It still opens when you open it.", verified=True)


def _programs():
    """Each program in Windows' own list of what can be uninstalled, as its values {name: value}. (Apps from the Store aren't in it.)"""
    import winreg
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, ""), (winreg.HKEY_LOCAL_MACHINE, "WOW6432Node\\"), (winreg.HKEY_CURRENT_USER, "")):
        try:
            with winreg.OpenKey(root, rf"SOFTWARE\{key}Microsoft\Windows\CurrentVersion\Uninstall") as h:
                for i in range(winreg.QueryInfoKey(h)[0]):
                    with contextlib.suppress(OSError), winreg.OpenKey(h, winreg.EnumKey(h, i)) as k:
                        yield {v[0]: v[1] for v in (winreg.EnumValue(k, j) for j in range(winreg.QueryInfoKey(k)[1]))}
        except OSError:
            continue


def _store_apps():
    """(package, version) of each app from the Store, by its folder's name in Windows' own list."""
    import winreg
    with contextlib.suppress(OSError), winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages") as h:
        for i in range(winreg.QueryInfoKey(h)[0]):
            yield tuple(winreg.EnumKey(h, i).split("_")[:2])


def _real_day(raw):
    """"20261229" when that is a day there is, else "" (some installers write the day first: "20122026" ended the whole answer, 2026-12-31)."""
    with contextlib.suppress(ValueError):
        return time.strftime("%Y%m%d", time.strptime(raw, "%Y%m%d")) if re.fullmatch(r"20\d{6}", raw or "") else ""
    return ""


_HELPER = re.compile(r"\b(?:launcher|updater|helper|installer|bootstrap\w*|documentation|redistributable|plug-?in|add-?in|web\s?view\w*)\b", re.I)


def installed_app(said, programs=_programs, store=_store_apps):
    """(name, version, "20261229" or "", its size in KB or 0) of the installed program `said` names, or None: whole words of its name; the program before its launcher
    or updater, a name that starts with it before one that only has it, the shortest name first."""
    low = lambda x: " ".join(re.findall(r"[a-z0-9+]+", x.lower()))  # noqa: E731
    want = low(said)
    if not want:
        return None
    rows = [(str(x["DisplayName"]).strip(), str(x.get("DisplayVersion") or ""), _real_day(str(x.get("InstallDate") or "")), int(x.get("EstimatedSize") or 0))
            for x in programs() if x.get("DisplayName") and not x.get("SystemComponent") and f" {want} " in f" {low(str(x['DisplayName']))} "]
    if rows:
        return min(rows, key=lambda x: (bool(_HELPER.search(x[0])), not f"{low(x[0])} ".startswith(want + " "), len(x[0])))
    words = lambda n: re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", n)  # noqa: E731  ("AgileBits.1Password" is no "word")
    kept = [x for x in store() if len(want) > 3 and any("".join(w[i:j]).lower() == want.replace(" ", "") for w in [words(x[0])] for i in range(len(w)) for j in range(i + 1, len(w) + 1))]
    return (said.strip().title(), min(kept, key=lambda x: len(x[0]))[1], "", 0) if kept else None


def app_folder(name, programs=_programs):
    """The folder that program is installed in, by Windows' own list: the one it names, else the one its icon is taken from; None when it names none that is there."""
    for x in programs():
        if str(x.get("DisplayName") or "").strip() == name:
            for at in (str(x.get("InstallLocation") or "").strip(' "'), os.path.dirname(re.sub(r",-?\d+$", "", str(x.get("DisplayIcon") or "").strip()).strip('"'))):
                if len(at) > 3 and os.path.isdir(at) and not re.search(r"\\(?:Installer|Package Cache)(?:\\|$)", at, re.I):  # (a whole drive, or an installer's store of icons, is not the program's folder)
                    return os.path.normpath(at)
    return None


def program_words(asked):
    """Its version, the day it came, the room it takes or where it is, by Windows' own list; None when no such program is installed."""
    m = _APP_ASKED.match(asked.strip(" ?.!"))
    got = m and installed_app(next(x for x in m.groups() if x))
    if not got:
        return None
    name, version, day, kb = got
    if m["h"] or m["i"]:  # (2027-01-01: a chat AI named the folder such a program usually has)
        at = app_folder(name)
        return f"{name} is installed in {at}." if at else f"Windows' list doesn't say where {name} is installed. Apps from the Microsoft Store are in a folder Windows keeps closed."
    if m["a"] or m["b"] or m["c"]:
        return f"{name}: version {version}." if version else f"Windows names no version for {name}."
    if m["d"] or m["e"]:
        return f"{name} was installed or last updated on {time.strftime('%d %B %Y', time.strptime(day, '%Y%m%d')).lstrip('0')}, by Windows' own list." if day else f"Windows' list names no day for {name}."
    return f"{name} takes about {f'{kb / 2**20:.1f} GB' if kb >= 2**20 else f'{kb / 2**10:.0f} MB'}, by Windows' own list." if kb else f"Windows' list doesn't say how much room {name} takes."


def installed_last(n=6):
    """The programs that came last: [(name, "20261229")], newest first."""
    out = {}
    for has in _programs():
        name, day = str(has.get("DisplayName") or "").strip(), _real_day(str(has.get("InstallDate") or ""))
        if name and day and not has.get("SystemComponent"):
            out[name] = max(day, out.get(name, ""))
    return sorted(out.items(), key=lambda x: (x[1], x[0]), reverse=True)[:n]


def installed_words(rows):
    if not rows:
        return "Windows' list of programs names no day for any of them."
    return "Installed or updated last, by Windows' own list (Store apps aren't in it):\n" + "\n".join(f"• {n} · {time.strftime('%d %b %Y', time.strptime(d, '%Y%m%d')).lstrip('0')}" for n, d in rows)


def pc_fact(asked, gpu=None):
    """What this PC is, as Windows says it, for the words that ask for that ("what windows version do I have"), else None: until 2026-12-24
    each of these got the processor's load. gpu: the graphics card as core/probes.py read it (its name and temperature)."""
    want = fact_kind(asked)
    if want is None or sys.platform != "win32" or (want in ("cpu", "gpu") and _LOAD_ASKED.search(re.sub(r"\bam\s+i\s+using\b", "", asked, flags=re.I))):
        return None
    import winreg

    def reg(key, name):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as h:
                return str(winreg.QueryValueEx(h, name)[0]).strip()
        except OSError:
            return ""

    def up():
        import psutil
        at = psutil.boot_time()
        m = int(time.time() - at) // 60
        ago = " ".join(f"{n} {w}{'s' if n != 1 else ''}" for n, w in ((m // 1440, "day"), (m // 60 % 24, "hour"), (m % 60, "minute")) if n) or "a moment"
        return f"Windows last started on {time.strftime('%A, %d %B at %H:%M', time.localtime(at))}, {ago} ago (sleep isn't a restart)."

    def windows():
        key = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
        name, build = reg(key, "ProductName"), reg(key, "CurrentBuild")
        if build.isdigit() and int(build) >= 22000:  # (Windows 11 still calls itself 10 there)
            name = name.replace("Windows 10", "Windows 11")
        return f"{name}, {'64' if os.environ.get('PROCESSOR_ARCHITEW6432') or sys.maxsize > 2**32 else '32'}-bit, version {reg(key, 'DisplayVersion')} (build {build}.{reg(key, 'UBR')})."

    def cpu():
        import psutil
        name = re.sub(r"\((?:R|TM)\)", "", reg(r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "ProcessorNameString"))
        return f"{' '.join(name.split())}, {psutil.cpu_count(False)} cores."

    def cards():
        got = [reg(rf"SYSTEM\CurrentControlSet\Control\Class\{{4d36e968-e325-11ce-bfc1-08002be10318}}\{i:04}", "DriverDesc") for i in range(8)]
        return " and ".join(dict.fromkeys(re.sub(r"\((?:R|TM)\)", "", g) for g in got if g)) + "."

    def screen():
        dc = ctypes.windll.user32.GetDC(0)
        w, h, hz = (ctypes.windll.gdi32.GetDeviceCaps(dc, i) for i in (118, 117, 116))  # DESKTOPHORZRES, DESKTOPVERTRES, VREFRESH: the real pixels
        ctypes.windll.user32.ReleaseDC(0, dc)
        return f"{w} × {h} at {hz} Hz (the main screen)."

    def screens():
        n = ctypes.windll.user32.GetSystemMetrics(80)
        size = screen().removesuffix(" (the main screen).")
        return f"One screen is on: {size}." if n == 1 else f"{n} screens are on; the main one is {size}."

    def mine(key, name):  # (the owner's own part of the registry)
        with contextlib.suppress(OSError), winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as h:
            return winreg.QueryValueEx(h, name)[0]

    def printer():
        used, all_ = str(mine(r"Software\Microsoft\Windows NT\CurrentVersion\Windows", "Device") or "").split(",")[0], []
        with contextlib.suppress(OSError), winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows NT\CurrentVersion\Devices") as h:
            all_ = [winreg.EnumValue(h, i)[0] for i in range(winreg.QueryInfoKey(h)[1])]
        rest = ", ".join(x for x in all_ if x != used)
        return (f"Windows prints on {used}." + (f" It also has {rest}." if rest else "")) if used else f"Windows has {rest}, and none is the default." if rest else "Windows has no printer."

    def keys():
        u, said, had = ctypes.windll.user32, ctypes.create_unicode_buffer(120), (ctypes.c_void_p * 16)()
        u.GetKeyboardLayout.restype = ctypes.c_void_p

        def named(x):
            ctypes.windll.kernel32.GetLocaleInfoW((x or 0) & 0xFFFF, 0x72, said, 120)  # LOCALE_SENGLISHDISPLAYNAME
            return said.value
        now = named(u.GetKeyboardLayout(u.GetWindowThreadProcessId(u.GetForegroundWindow(), None)))
        rest = [n for n in dict.fromkeys(named(had[i]) for i in range(u.GetKeyboardLayoutList(16, had))) if n != now]
        return f"The keyboard is on {now}." + (f" Windows + Space changes it to {' or '.join(rest)}." if rest else "")

    def update():  # (what Windows itself found when it last looked: nothing is asked online here; 8 to 15 s)
        import pythoncom
        import win32com.client

        def ask():  # (its own function: every COM object is let go before CoUninitialize)
            had = win32com.client.Dispatch("Microsoft.Update.AutoUpdate").Results
            find = win32com.client.Dispatch("Microsoft.Update.Session").CreateUpdateSearcher()
            find.Online = False
            got = find.Search("IsInstalled=0 and IsHidden=0").Updates
            return *((d.timestamp() if d else 0) for d in (had.LastSearchSuccessDate, had.LastInstallationSuccessDate)), [str(got.Item(i).Title) for i in range(got.Count)]
        pythoncom.CoInitialize()
        try:
            looked, put, names = ask()
        except pythoncom.com_error:
            return "Windows doesn't say. Say “check for windows updates” and I open its page."
        finally:
            pythoncom.CoUninitialize()
        with contextlib.suppress(OSError), winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired"):
            names.append("and a restart to finish the last ones")
        day = lambda t: time.strftime("%d %B at %H:%M", time.localtime(t)).lstrip("0")  # noqa: E731
        return ((f"Waiting: {', '.join(names)}." if names else "Windows is up to date: no update is waiting.") + (f" Windows last looked on {day(looked)}" + (f" and last installed one on {day(put)}." if put else ".") if looked else ""))

    def night():  # (no documented way to ask: the byte Windows' own switch writes, 0x15 on, 0x13 off)
        key = r"Software\Microsoft\Windows\CurrentVersion\CloudStore\Store\DefaultAccount\Current\default$windows.data.bluelightreduction.bluelightreductionstate\windows.data.bluelightreduction.bluelightreductionstate"
        data = mine(key, "Data") or b""
        on = {0x15: "on", 0x13: "off"}.get(data[18]) if len(data) > 18 else None
        return f"Night light is {on}, by Windows' own record." if on else "Windows doesn't say whether night light is on. Say “turn on night light” and I open its page."

    def touch():
        n = ctypes.windll.user32.GetSystemMetrics(95)
        return f"Yes, Windows sees a touch screen, for {n} fingers at once." if n else "No, Windows sees no touch screen on this PC."

    def disk():
        got = []
        for i in range(16):
            if it := reg(r"SYSTEM\CurrentControlSet\Services\disk\Enum", str(i)):
                got.append((reg("SYSTEM\\CurrentControlSet\\Enum\\" + it, "FriendlyName") or it.split("\\")[1]) + (" (an SSD)" if re.search("nvme|ssd", it, re.I) else ""))
        return ("The disk is " if len(got) == 1 else f"{len(got)} disks are connected: ") + ", ".join(got) + "." if got else "Windows names no disk."

    def name():
        return f"In your network and in Bluetooth this PC is called {os.environ.get('COMPUTERNAME', '')}. It is a {model()}"

    def model():
        bios = r"HARDWARE\DESCRIPTION\System\BIOS"
        return re.sub(r",? (?:Co|Inc|Ltd|Corp)\b.*", "", reg(bios, 'SystemManufacturer')) + f" {reg(bios, 'SystemProductName')}."

    def startup():
        on, off = startup_apps()
        return (f"{len(on)} start with Windows: {', '.join(on)}." if on else "Nothing starts with Windows.") + (f" Switched off: {', '.join(off)}." if off else "") \
            + " You switch them in Windows' Settings, under Apps, Startup."

    def age():
        made = reg(r"HARDWARE\DESCRIPTION\System\BIOS", "BIOSReleaseDate")
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as h:
            since = time.strftime("%d %B %Y", time.localtime(winreg.QueryValueEx(h, "InstallDate")[0])).lstrip("0")
        try:
            made = f" Its firmware is from {time.strftime('%B %Y', time.strptime(made, '%m/%d/%Y'))}."
        except ValueError:
            made = ""
        return f"Windows doesn't know when this PC was made or bought.{made} This Windows was installed, or last upgraded, on {since}."

    def heat():
        return (f"The graphics card is at {round(gpu['temp'])} °C. " if (gpu or {}).get("temp") else "") + "Windows doesn't tell apps the processor's temperature."
    if want == "all":
        import psutil
        return "\n".join([f"• {n}: {f()}" for n, f in (("Model", model), ("Windows", windows), ("Processor", cpu), ("Graphics", cards), ("Screen", screen))]
                         + [f"• Memory: {psutil.virtual_memory().total / 2**30:.0f} GB."])
    return {"up": up, "ontime": lambda: on_words(_system_log("Kernel-General", "12 or EventID=13") + _system_log("Kernel-Power", 42) + _system_log("Power-Troubleshooter", 1), asked), "slept": lambda: slept_words(_system_log("Power-Troubleshooter", 1, n=1)), "windows": windows, "cpu": cpu, "gpu": cards, "screen": screen, "model": model, "heat": heat, "startup": startup, "age": age, "users": lambda: used_words(asked), "loud": loud_words,
            "speed": lambda: speed_words(net_speed()), "paired": lambda: paired_words(paired()), "guard": lambda: guard_words(asked, guard()), "wear": lambda: wear_words(battery_wear()), "disk": disk, "touch": touch, "screens": screens, "name": name,
            "browser": lambda: f"Windows opens links in {b.title()}." if (b := default_browser_name()) else "Windows doesn't say which browser is your default.", "new": lambda: installed_words(installed_last()), "printer": printer, "plugged": lambda: plugged_words(asked), "keys": keys, "night": night, "update": update, "app": lambda: program_words(asked), "me": lambda: f"You're signed in to Windows as {os.environ.get('USERNAME') or 'someone Windows gives no name for'}, on the PC called {os.environ.get('COMPUTERNAME') or 'nothing'}."}[want]()


def placed(op, rect, work):
    """Where a window goes: op, its visible rectangle and its screen's work area (the taskbar left out), each (left, top, right, bottom) ->
    its new visible rectangle, always inside the work area. Pure (the check calls it)."""
    l, t, r, b = rect
    wl, wt, wr, wb = work
    W, H, ww, wh = r - l, b - t, wr - wl, wb - wt
    if op in ("left", "right"):
        return (wl, wt, wl + ww // 2, wb) if op == "left" else (wl + ww // 2, wt, wr, wb)
    if op in ("smaller", "bigger"):
        f = SIZE_STEP if op == "bigger" else 1 / SIZE_STEP
        nw, nh = max(MIN_SIZE[0], min(ww, round(W * f))), max(MIN_SIZE[1], min(wh, round(H * f)))
        l, t, W, H = (l + r) // 2 - nw // 2, (t + b) // 2 - nh // 2, nw, nh  # (about its own middle)
    elif op == "center":
        l, t = wl + (ww - W) // 2, wt + (wh - H) // 2
    else:
        dx, dy = {"up": (0, -NUDGE_PX), "down": (0, NUDGE_PX), "nudge_left": (-NUDGE_PX, 0), "nudge_right": (NUDGE_PX, 0)}[op]
        l, t = l + dx, t + dy
    W, H = min(W, ww), min(H, wh)
    l, t = max(wl, min(l, wr - W)), max(wt, min(t, wb - H))
    return (l, t, l + W, t + H)


def _frame(hwnd):
    """(GetWindowRect, its visible part): Windows 10/11 draw an invisible resize border around a window (DWMWA_EXTENDED_FRAME_BOUNDS)."""
    r, v = wintypes.RECT(), wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    if dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(v), ctypes.sizeof(v)) != 0:
        v = r
    return (r.left, r.top, r.right, r.bottom), (v.left, v.top, v.right, v.bottom)


def _work(hwnd, whole=False):
    """The work area of the screen the window is on: that screen less its taskbar; `whole`: with it."""
    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
    near, info = user32.MonitorFromWindow, user32.GetMonitorInfoW
    near.argtypes, near.restype = (wintypes.HWND, wintypes.DWORD), ctypes.c_void_p
    info.argtypes = (ctypes.c_void_p, ctypes.POINTER(MONITORINFO))
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(mi)
    info(near(hwnd, 2), ctypes.byref(mi))  # (MONITOR_DEFAULTTONEAREST)
    w = mi.rcMonitor if whole else mi.rcWork
    return (w.left, w.top, w.right, w.bottom)


def filled(hwnd):
    """Is the window full screen: over its whole screen, without a title bar (a maximized one keeps its)?"""
    return fullscreen.covers(_frame(hwnd)[0], _work(hwnd, True), user32.GetWindowLongW(hwnd, -16))


FULL_TICK_S = 0.1  # how often full_screen looks whether the window has followed, 15 times at most a key


VOLUME_STEP = 10  # "louder" / "quieter": this many points of Windows' volume (its keys moved 2 a press, five presses)
VK = {"backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "shift": 0x10, "ctrl": 0x11, "control": 0x11, "alt": 0x12,
      "capslock": 0x14, "esc": 0x1B, "escape": 0x1B, "space": 0x20, "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24,
      "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "insert": 0x2D, "delete": 0x2E, "del": 0x2E, "win": 0x5B,
      "windows": 0x5B, "cmd": 0x5B, "volume_mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF, "next_track": 0xB0,
      "prev_track": 0xB1, "play_pause": 0xB3, "=": 0xBB, "-": 0xBD, ",": 0xBC, ".": 0xBE, **{f"f{i}": 0x6F + i for i in range(1, 25)}}
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB3}


def vk_of(key):
    k = re.sub(r"\s+", "", key.lower())
    if k in VK:
        return VK[k]
    if len(k) == 1 and k.isalnum():
        return ord(k.upper())
    raise ComputerError(f"I don't know the key “{key}”.")


def _send(inputs):
    arr = (INPUT * len(inputs))(*inputs)
    if user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)) != len(inputs):
        raise ComputerError("Windows refused the input (another program may be running as administrator).")


def _key(vk, up=False):
    flags = (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED else 0)
    return INPUT(type=1, u=_INPUTUNION(ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)))


def _mouse(flags, data=0):
    return INPUT(type=0, u=_INPUTUNION(mi=MOUSEINPUT(dx=0, dy=0, mouseData=data & 0xFFFFFFFF, dwFlags=flags, time=0, dwExtraInfo=0)))


def press(keys):
    """Press a combination (["ctrl", "shift", "t"]) or a single key, releasing in reverse order."""
    vks = [vk_of(k) for k in keys]
    _send([_key(v) for v in vks] + [_key(v, True) for v in reversed(vks)])


def tap(vk, times=1):
    for _ in range(times):
        _send([_key(vk), _key(vk, True)])


def hands_off():
    """Until the owner lets go of Ctrl, Alt, Shift and the Windows key (HANDS_OFF_S at most): typed over a held one, words become shortcuts."""
    end = time.monotonic() + HANDS_OFF_S
    while time.monotonic() < end and any(user32.GetAsyncKeyState(k) & 0x8000 for k in (0x10, 0x11, 0x12, 0x5B, 0x5C)):
        time.sleep(0.03)


def same_front(hwnd, words):
    """ComputerError with `words` when another window has come to the front since `hwnd` was: what follows would land in it."""
    if user32.GetForegroundWindow() != hwnd:
        raise ComputerError(f"Another window came to the front, so {words}.")


def type_unicode(text):
    """Types exactly `text` into the focused control (KEYEVENTF_UNICODE: no keyboard layout guessing), one character
    at a time: Windows 11's Notepad garbles keys injected as one batch (it got "Hello," then dots). Blocking: call it
    through asyncio.to_thread. ComputerError when another window comes to the front meanwhile (2026-12-23: the owner clicked into a chat, and the
    rest of the words and the Enter went there)."""
    hands_off()
    front, n = user32.GetForegroundWindow(), 0
    for line_no, line in enumerate(text.split("\n")):
        if line_no:
            tap(VK["enter"])
            time.sleep(TYPE_KEY_DELAY_S)
        units = line.encode("utf-16-le")
        for i in range(0, len(units), 2):
            same_front(front, f"I stopped typing after {n} of {len(text)} characters")
            n += 1
            code = int.from_bytes(units[i:i + 2], "little")
            _send([INPUT(type=1, u=_INPUTUNION(ki=KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE | up, time=0, dwExtraInfo=0)))
                   for up in (0, KEYEVENTF_KEYUP)])
            time.sleep(TYPE_KEY_DELAY_S)


def _notepad_box(hwnd):
    """The text box showing in a Notepad window (one per tab, one shows). 0: none shows yet: Notepad is still bringing its tabs back, 0.7-0.9 s
    after its window (it fills the box first and shows it after: 4 starts of 4, 2026-12-22). None: no such box, another app or an older Notepad."""
    boxes = []

    def look(h, _):
        cls = ctypes.create_unicode_buffer(32)
        user32.GetClassNameW(h, cls, 32)
        if cls.value == "RichEditD2DPT":
            boxes.append(h)
        return True
    user32.EnumChildWindows(wintypes.HWND(hwnd), ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(look), 0)
    showing = [h for h in boxes if user32.IsWindowVisible(h)]
    return None if not boxes else showing[0] if len(showing) == 1 else 0


def _ask(h, msg, wp=0, lp=None, ms=200):
    """A window message's answer, or None when the window didn't take it in `ms` (never waits on an app that hangs)."""
    send, n = ctypes.WinDLL("user32").SendMessageTimeoutW, ctypes.c_size_t()  # (its own prototype: text pointers)
    send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_void_p, wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
    return n.value if send(h, msg, wp, lp, 2, ms, ctypes.byref(n)) else None  # 2: SMTO_ABORTIFHUNG


def notepad_text(hwnd):
    """How many characters the document showing in a Notepad window holds, asked of its text box (0.3 ms; a UI Automation read takes 0.2-0.4 s).
    -1: not ready yet. None: not a Notepad."""
    h = _notepad_box(hwnd)
    n = _ask(h, WM_GETTEXTLENGTH) if h else None
    return None if h is None else -1 if n is None else n


def _box_text(h):
    """All the text a text box holds, its lines ended by \\n, asked of the box itself."""
    n = _ask(h, WM_GETTEXTLENGTH, ms=2000)
    held = ctypes.create_unicode_buffer((n or 0) + 2)
    _ask(h, WM_GETTEXT, len(held), ctypes.cast(held, ctypes.c_void_p), 5000)
    return held.value.replace("\r\n", "\n").replace("\r", "\n")


def notepad_says(hwnd):
    """The text of the tab showing in a Notepad window; None: not a Notepad, or its box doesn't show yet."""
    h = _notepad_box(hwnd)
    return _box_text(h) if h else None


def notepad_put(hwnd, text, whole=False, end=False):
    """`text` put where the cursor is in a Notepad window, handed to its text box in one go (Ctrl+Z takes it back): keystrokes sent to a Notepad
    that had just opened came out as "ssst" for "test" (2026-12-22), and its autocorrect changes them. -> True: read back, exactly there. False:
    it isn't. None: not a Notepad, or its box doesn't show; nothing was sent. `whole`: in place of all the text in that tab. `end`: on a line of its own after all of it."""
    h = _notepad_box(hwnd)
    if not h:
        return None

    def lines(t):
        return t.replace("\r\n", "\n").replace("\r", "\n")
    if whole and _ask(h, EM_SETSEL, 0, ctypes.c_void_p(-1), 5000) is None:
        return None
    if end:
        held = _box_text(h)
        if _ask(h, EM_SETSEL, 0x7FFFFFFF, ctypes.c_void_p(0x7FFFFFFF), 5000) is None:  # (past the end: the end)
            return None
        text = ("" if not held or held.endswith("\n") else "\n") + text
    _ask(h, EM_REPLACESEL, 1, ctypes.cast(ctypes.c_wchar_p(lines(text).replace("\n", "\r\n")), ctypes.c_void_p), 5000)
    now = _box_text(h)
    return now == held + lines(text) if end else lines(text) == now if whole else lines(text) in now


def fill_save_box(dlg, path):
    """A Save dialog's file name set and its Save button pressed, each by its handle: whichever window is in front meanwhile, nothing lands in it.
    -> False: no such field or button here, or the field doesn't hold the path (nothing pressed)."""
    fields = []

    def look(h, _):
        cls = ctypes.create_unicode_buffer(32)
        user32.GetClassNameW(h, cls, 32)
        if cls.value == "Edit" and user32.GetDlgCtrlID(h) in SAVE_NAME_IDS and user32.IsWindowVisible(h):
            fields.append(h)
        return True
    user32.EnumChildWindows(wintypes.HWND(dlg), ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(look), 0)
    button = user32.GetDlgItem(wintypes.HWND(dlg), 1)  # IDOK
    if len(fields) != 1 or not button:
        return False
    send = ctypes.WinDLL("user32").SendMessageW  # (its own prototype: text pointers)
    send.argtypes, send.restype = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_wchar_p], ctypes.c_ssize_t
    send(fields[0], WM_SETTEXT, 0, path)
    held = ctypes.create_unicode_buffer(len(path) + 2)
    send(fields[0], WM_GETTEXT, len(path) + 2, ctypes.cast(held, ctypes.c_wchar_p))
    if held.value != path:
        return False
    user32.PostMessageW(button, BM_CLICK, 0, 0)
    return True


def click_at(x, y, button="left", count=1):
    user32.SetCursorPos(int(x), int(y))
    down, up = (RIGHT_DOWN, RIGHT_UP) if button == "right" else (LEFT_DOWN, LEFT_UP)
    for _ in range(count):
        _send([_mouse(down), _mouse(up)])


def wheel(clicks, horizontal=False):
    _send([_mouse(HWHEEL if horizontal else WHEEL, int(120 * clicks))])


def _mouse_to(x, y, flags=0):
    """Real mouse input at screen pixel (x, y): absolute over the whole virtual desktop, so drag-and-drop sees it
    (SetCursorPos alone doesn't generate the input OLE drag-and-drop watches)."""
    vx, vy, vw, vh = (user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))
    nx, ny = round((x - vx) * 65535 / max(1, vw - 1)), round((y - vy) * 65535 / max(1, vh - 1))
    return INPUT(type=0, u=_INPUTUNION(mi=MOUSEINPUT(dx=nx, dy=ny, mouseData=0, dwFlags=MOUSE_MOVE | 0x8000 | 0x4000 | flags,
                                                    time=0, dwExtraInfo=0)))


def at_fraction(u, v, button=None, wheel_clicks=0.0):
    """Real mouse input at a fraction (u, v) of the whole virtual desktop: the picture `grab()` takes, every display (2026-11-13: the
    phone's screen view, where a tap clicks and a drag scrolls). Absolute 0..65535 coordinates over the virtual desktop, so no pixel or
    DPI arithmetic can put it elsewhere: move there, then click (left / right) and/or turn the wheel (+ up) there."""
    nx, ny = round(min(max(u, 0.0), 1.0) * 65535), round(min(max(v, 0.0), 1.0) * 65535)

    def at(flags=0):
        return INPUT(type=0, u=_INPUTUNION(mi=MOUSEINPUT(dx=nx, dy=ny, mouseData=0, dwFlags=MOUSE_MOVE | 0x8000 | 0x4000 | flags, time=0,
                                                        dwExtraInfo=0)))
    seq = [at()]
    if button:
        seq += [at(RIGHT_DOWN if button == "right" else LEFT_DOWN), at(RIGHT_UP if button == "right" else LEFT_UP)]
    if wheel_clicks:
        seq.append(_mouse(WHEEL, int(round(120 * wheel_clicks))))
    _send(seq)
    return nx, ny


def drag_path(a, b, steps=14):
    """Press at a, move to b in small steps (apps need intermediate moves to start a drag), release at b."""
    _send([_mouse_to(*a), _mouse_to(*a, LEFT_DOWN)])
    time.sleep(0.05)
    for i in range(1, steps + 1):
        _send([_mouse_to(a[0] + (b[0] - a[0]) * i / steps, a[1] + (b[1] - a[1]) * i / steps)])
        time.sleep(0.015)
    _send([_mouse_to(*b, LEFT_UP)])


def cursor():
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


# -- the Camera app (the brief's "take a picture of me", 2026-10-06) ------------------------------------------------------------
PHOTO_WAIT_S = 4          # the new picture lands in the Camera Roll within this
CAMERA_WARM_S = 1.5       # a just-opened Camera shows its preview before the shutter works
CAMERA_SHUTTER = ("Take photo", "Take Photo", "Capture", "Take picture")  # the shutter control's accessible name, by Camera version
CAMERA_PHOTO_MODE = "Switch to photo mode"  # the Camera remembers video mode, where the shutter is "Take video" (seen here 2026-10-06)
CAMERA_MODE_S = 0.8       # the mode switch redraws the controls


def camera_rolls():
    """Where the Camera app saves: the Camera Roll under Pictures (OneDrive's when Pictures lives there); every one that exists."""
    from . import files
    homes = {files.known_folder("pictures"), Path.home() / "Pictures", Path.home() / "OneDrive" / "Pictures"}
    return [p / "Camera Roll" for p in homes if p and (p / "Camera Roll").is_dir()]


def camera_roll_files():
    return {str(f) for d in camera_rolls() for f in d.iterdir() if f.suffix.lower() in (".jpg", ".jpeg", ".png")}


# -- clipboard (text only) ----------------------------------------------------------------------------------------------
CF_UNICODETEXT, CF_DIB, CF_HDROP, GMEM_MOVEABLE = 13, 8, 15, 0x0002
FIND_BOX_S = 0.15  # a find box gets ten of these to open after Ctrl+F
# Text that is a secret whoever copied it: card numbers, API keys and tokens, or one long password-like word.
_SECRETISH = re.compile(r"\b(?:\d[ -]?){13,19}\b|\b(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}|\bAKIA[0-9A-Z]{16}\b|\bgh[pousr]_[A-Za-z0-9]{30,}|"
                        r"\bxox[bpas]-[A-Za-z0-9-]{10,}|\bAIza[0-9A-Za-z_-]{30,}|\bAQ\.[0-9A-Za-z_-]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY-----")


def shows_secret(text):
    """A card number, an API key or token, a private key: what a picture of the whole screen must not carry off this PC (looks_secret's
    one long mixed word is many a harmless name on a page, so a look at the screen goes by these alone)."""
    return bool(_SECRETISH.search(text or ""))


def _open_clipboard():
    for _ in range(20):  # another app may hold it for a moment
        if user32.OpenClipboard(None):
            return
        time.sleep(0.05)
    raise ComputerError("Another app is holding the clipboard right now.")


def clipboard_text():
    """The clipboard's text, or None when it holds no text."""
    _open_clipboard()
    try:
        h = user32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return None
        ptr = kernel32.GlobalLock(h)
        try:
            return ctypes.wstring_at(ptr) if ptr else None
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


def set_clipboard(text):
    _put_clipboard(CF_UNICODETEXT, ctypes.create_unicode_buffer(text), "text")


def set_clipboard_picture(img):
    """A PIL picture on the clipboard, as any app pastes it (CF_DIB: a BMP file without its 14-byte header)."""
    import io
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "BMP")
    _put_clipboard(CF_DIB, ctypes.create_string_buffer(buf.getvalue()[14:], buf.tell() - 14), "picture")


def _hdrop(path):
    """A file as Explorer's Copy puts it there (CF_HDROP: a DROPFILES head, then the path, wide, with two zeros after it)."""
    return struct.pack("<IiiII", 20, 0, 0, 0, 1) + f"{path}\0\0".encode("utf-16-le")


def _put_clipboard(fmt, data, what):
    h = kernel32.GlobalAlloc(GMEM_MOVEABLE, ctypes.sizeof(data))
    ptr = kernel32.GlobalLock(h)
    ctypes.memmove(ptr, data, ctypes.sizeof(data))
    kernel32.GlobalUnlock(h)
    _open_clipboard()
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(fmt, h):
            kernel32.GlobalFree(h)
            raise ComputerError(f"Windows didn't accept the new clipboard {what}.")
    finally:
        user32.CloseClipboard()


# -- processes ---------------------------------------------------------------------------------------------------------
# Never force-closed: Windows itself, security, and the shell (mirrors router.CRITICAL_PROCESSES, which rules first).
CRITICAL_PROCESSES = {"system", "idle", "registry", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "lsass.exe",
                      "services.exe", "svchost.exe", "dwm.exe", "explorer.exe", "fontdrvhost.exe", "sihost.exe", "ctfmon.exe",
                      "msmpeng.exe", "securityhealthservice.exe", "nissrv.exe", "audiodg.exe", "spoolsv.exe", "taskhostw.exe",
                      "runtimebroker.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe", "searchhost.exe"}


def process_matches(query, procs, titles, loose=False):
    """Processes called what the owner called them: by their own name (with or without .exe), never a longer one that only holds the word
    ("edge" ended msedgewebview2, the web view inside other apps: 2026-12-23), else by a window whose title names that app
    (names_app; `loose` only to say what runs, never to end it)."""
    q = _norm(query).replace(" ", "")
    exe = PROCESS_HINTS.get(_norm(query)) or ALIASES.get(_norm(query))
    own = re.compile(rf"(?:microsoft\.?|ms-?|win)?{re.escape(q)}(?:app|desktop|launcher|client)?(?:32|64)?(?:\..*)?")
    out = []
    for pr in procs:
        name = (pr["name"] or "").lower()
        stem = name.removesuffix(".exe")
        if q and (own.fullmatch(stem.replace(" ", "")) or (exe and name == str(exe).lower()) or (loose and len(q) > 3 and q in stem.replace(" ", ""))
                  or names_app(titles.get(pr["pid"], ""), query, loose)):
            out.append(pr)
    return out


def _snapshot():
    """Every process in one question to Windows: {pid: (name, bytes in memory, CPU seconds so far, all its own bytes, its parent, when it started)}, pid 0 being the idle time. None: not Windows, or it doesn't say.
    17 ms for 617 processes (2026-12-25); psutil asks one by one, 3 s, and 41 s on a full PC."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes as w

    class Row(ctypes.Structure):  # SYSTEM_PROCESS_INFORMATION (winternl.h), as far as it is read
        _fields_ = [("next", w.ULONG), ("threads", w.ULONG), ("_a", ctypes.c_longlong * 3), ("created", ctypes.c_longlong), ("user", ctypes.c_longlong), ("kernel", ctypes.c_longlong),
                    ("name_len", w.USHORT), ("name_max", w.USHORT), ("name", ctypes.c_void_p), ("prio", w.LONG), ("pid", ctypes.c_void_p), ("parent", ctypes.c_void_p), ("handles", w.ULONG),
                    ("session", w.ULONG), ("_b", ctypes.c_void_p), ("_c", ctypes.c_size_t * 2), ("faults", w.ULONG), ("peak", ctypes.c_size_t), ("rss", ctypes.c_size_t),
                    ("_d", ctypes.c_size_t * 6), ("own", ctypes.c_size_t)]
    n, got = 1 << 20, w.ULONG()
    for _ in range(6):
        buf = ctypes.create_string_buffer(n)
        r = ctypes.WinDLL("ntdll").NtQuerySystemInformation(5, buf, n, ctypes.byref(got)) & 0xFFFFFFFF
        if r != 0xC0000004:  # (too small: it grew meanwhile)
            break
        n = got.value + (1 << 16)
    if r:
        return None
    out, at = {}, 0
    while True:
        p = Row.from_buffer(buf, at)
        out[p.pid or 0] = (ctypes.wstring_at(p.name, p.name_len // 2) if p.name else "", p.rss, (p.user + p.kernel) / 1e7, p.own, p.parent or 0, p.created)
        if not p.next:
            return out
        at += p.next


def process_table(cpu=False, memory=True, over=0.4):
    """Every process: pid, name, memory (MB), CPU % (sampled over `over` s when asked), its window title if it has one. The idle time is no process.
    Names alone, memory=False, go through psutil (~10 ms; mb None; see rss_mb), as everything does where there is no _snapshot."""
    t0, was = time.monotonic(), _snapshot() if memory else None  # (the clock first: held up between the two on a busy PC, the shares added up to more than all of it)
    if was:
        now, share = was, 0
        if cpu:
            time.sleep(over)
            now, share = _snapshot() or was, 100 / ((time.monotonic() - t0) * (psutil.cpu_count() or 1))
        return [{"pid": pid, "name": name or "?", "mb": round(rss / 2**20, 1), "own": round(own / 2**20, 1), "parent": parent if parent in now and now[parent][5] <= born else 0, **({"cpu": round(max(0.0, (s - was[pid][2] if pid in was else s) * share), 1)} if cpu else {})}
                for pid, (name, rss, s, own, parent, born) in now.items() if pid]
    procs = []
    for pr in psutil.process_iter(["pid", "name"] + (["memory_info"] if memory else [])):
        try:
            mi = pr.info.get("memory_info")
            procs.append({"pid": pr.info["pid"], "name": pr.info["name"] or "?",
                          "mb": round((mi.rss if mi else 0) / 2**20, 1) if memory else None, "_p": pr})
        except (psutil.Error, AttributeError):
            continue
    if cpu:
        for x in procs:
            try:
                x["_p"].cpu_percent(None)
            except psutil.Error:
                pass
        time.sleep(0.4)
        n = psutil.cpu_count() or 1
        for x in procs:
            try:
                x["cpu"] = round(x["_p"].cpu_percent(None) / n, 1)
            except psutil.Error:
                x["cpu"] = 0.0
    for x in procs:
        x.pop("_p", None)
    return procs


_ITS_NAME = {"crossdeviceservice": "Windows' link to your phone", "phoneexperiencehost": "Phone Link", "audiodg": "Windows' sound", "msmpeng": "Windows' virus scanner", "svchost": "Windows' own services", "dwm": "Windows' desktop", "explorer": "Windows Explorer", "node": "Node helpers", "searchindexer": "Windows' search index", "system": "Windows itself",
             "memory compression": "Windows making room in memory", "memcompression": "Windows making room in memory"}


_HELPERS = {"node.exe", "python.exe", "pythonw.exe", "cmd.exe", "conhost.exe", "powershell.exe", "bash.exe", "sh.exe", "msedgewebview2.exe"}


def by_app(procs):
    """The processes as the apps they belong to: a helper that runs scripts (Node, Python, a shell) counts for the app that started it, however far up; without one, for itself."""
    of, out = {x["pid"]: x for x in procs}, {}
    for x in procs:
        top = x
        for _ in range(20):
            up = of.get(top.get("parent"))
            if top["name"].lower() not in _HELPERS or not up or up["name"].lower() in ("explorer.exe", "services.exe", "svchost.exe"):
                break
            top = up
        g = out.setdefault(top["name"].lower(), {"name": top["name"], "own": 0.0, "cpu": 0.0, "helpers": False})
        g["own"] += x.get("own", x["mb"])
        g["cpu"] += x.get("cpu", 0.0)
        g["helpers"] |= top is not x and top["name"].lower() not in _HELPERS
    return out


def _known_as(g):
    """An app as the owner knows it: "Chrome", "Windows' virus scanner", "Claude with its helpers"."""
    bare = re.sub(r"\.exe$", "", g["name"], flags=re.I)
    return _ITS_NAME.get(bare.lower(), bare.capitalize()) + (" with its helpers" if g.get("helpers") else "")


def _system_log(who, event, more="", n=200):
    """Windows' own System log as it prints it, the newest entry first; "" when it doesn't say. Read only."""
    q = f"*[System[Provider[@Name='Microsoft-Windows-{who}'] and (EventID={event}){more}]]"
    try:
        return subprocess.run(["wevtutil", "qe", "System", f"/q:{q}", f"/c:{n}", "/rd:true", "/f:xml"], capture_output=True, timeout=10, creationflags=0x08000000).stdout.decode("utf-8", "replace")
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""


def _long(m):
    """65 minutes -> “1 hour and 5 minutes”."""
    return " and ".join(f"{n} {w}{'s' if n != 1 else ''}" for n, w in ((m // 60, "hour"), (m % 60, "minute")) if n) or "less than a minute"


def on_words(log, asked, now=None):
    """“How long was my PC on yesterday?” (2027-01-01): between the starts and wake-ups (12, 1) and the shutdowns and sleeps (13, 42) Windows wrote down, for today or yesterday."""
    now = datetime.fromtimestamp(now or time.time())
    day = "yesterday" if re.search(r"\byesterday\b", asked, re.I) else "today"
    start = datetime(now.year, now.month, now.day) - timedelta(days=day == "yesterday")
    end = min(now, start + timedelta(days=1))
    rows = sorted((datetime.fromisoformat(t + "+00:00").astimezone().replace(tzinfo=None), i in ("1", "12")) for i, t in re.findall(r"<EventID[^>]*>(1|12|13|42)</EventID>.*?SystemTime='([^']{19})", log, re.S))
    spans, up, since = [], None, start
    for t, on in rows:
        if t >= end:
            break
        if t > start and on != up:
            if on:
                since = t
            else:
                spans.append((since, t))
        up = on
    if up is None:
        return f"Windows' log doesn't say how long this PC was on {day}."
    if up:
        spans.append((since, end))
    if not spans:
        return f"This PC wasn't on at all {day}."
    at = lambda t: "midnight" if t in (start, start + timedelta(days=1)) else f"{t:%H:%M}"  # noqa: E731
    total, whole = sum((b - a).total_seconds() for a, b in spans), []
    for a, b in spans:  # (a restart is no break)
        if whole and (a - whole[-1][1]).total_seconds() < 120:
            whole[-1][1] = b
        else:
            whole.append([a, b])
    said = [f"from {at(a)} to {at(b)}" for a, b in whole]
    if up and day == "today":
        said[-1] = f"since {at(whole[-1][0])}"
    return ("Windows doesn't count screen time. " if re.search(r"\bscreen\s?time\b", asked, re.I) else "") + f"This PC {'was' if day == 'yesterday' else 'has been'} on for {_long(int(total) // 60)} {day}, " + \
        (" and ".join(filter(None, (", ".join(said[:-1]), said[-1]))) if len(said) <= 6 else f"in {len(said)} stretches between {at(whole[0][0])} and {at(whole[-1][1])}") + "."


def slept_words(log, now=None):
    """“When did my PC last sleep?”, “how long did it sleep?” (2027-01-01: a chat AI answered, which can't know): from the newest entry Windows wrote at a wake-up (Power-Troubleshooter 1)."""
    got = re.search(r"Name='SleepTime'>([^<]{19})[^<]*<.*?Name='WakeTime'>([^<]{19})", log, re.S)
    if not got:
        return "Windows' log names no sleep of this PC."
    a, b = (datetime.fromisoformat(x + "+00:00").astimezone() for x in got.groups())
    today = datetime.fromtimestamp(now or time.time()).date()
    day = lambda d: "today" if d == today else "yesterday" if (today - d).days == 1 else f"on {d:%A, %d %B}"  # noqa: E731
    long = _long(max(1, int((b - a).total_seconds()) // 60))
    return f"This PC last slept from {a:%H:%M} {day(a.date())}" + (f" to {b:%H:%M}" if a.date() == b.date() else f" to {b:%H:%M} {day(b.date())}") + f": {long}."


def power_changes(hours=24):
    """When mains power came (True) and went (False), the newest first -> [(time, came)]. [] when Windows doesn't say."""
    out = _system_log("Kernel-Power", 105, f" and TimeCreated[timediff(@SystemTime) <= {hours * 3600000}]")
    return [(datetime.fromisoformat(t[:19] + "+00:00").timestamp(), on == "true") for t, on in re.findall(r"SystemTime='([^']+)'.*?Name='AcOnline'>(true|false)<", out, re.S)]


def charging():
    """Does the battery take charge right now? None: Windows doesn't say."""
    s = (ctypes.c_ubyte * 12)()
    return bool(s[1] & 8) if WIN and ctypes.windll.kernel32.GetSystemPowerStatus(s) and s[1] != 255 else None


def charger_words(b, changes, takes=None, now=None):
    """“Is my charger working?”: what arrives, not what is plugged in (2026-12-25: the plug was in, and for three hours nothing came). b: psutil's battery; takes: charging()."""
    if not b:
        return "Windows reports no battery on this PC."
    now, on = now or time.time(), bool(b.power_plugged)
    since = ""
    if changes and changes[0][1] == on:
        t = datetime.fromtimestamp(changes[0][0])
        since = f" since {t:%H:%M}" + ("" if t.date() == datetime.fromtimestamp(now).date() else " yesterday")
    gone = sum(not came for _, came in changes)
    often = f" The power went away {gone} times in the last 24 hours: if that wasn't you pulling the plug, the socket, the plug or the cable is loose." if gone >= 3 else ""
    if on:
        return f"Power {'has been' if since else 'is'} arriving{since}. The battery is at {b.percent:.0f}%" + (" and charging." if takes else ", but it isn't charging right now: many laptops stop at a limit set in the maker's app, or while they are hot." if takes is False and b.percent < 95 else ".") + often
    left = getattr(b, "secsleft", 0) or 0
    return (f"No power {'has reached' if since else 'reaches'} this laptop{since}. The battery is at {b.percent:.0f}%" + (f", about {max(1, round(left / 60))} minutes left" if 0 < left < 5400 else "")
            + ". If the charger is plugged in, try another socket and push both ends of the cable in firmly." + often)


def loose_charger(b, changes, now=None):
    """What to say when the charger has just let go again; "" while it may well be the owner's own doing (pulled out once, or a while after it was plugged in),
    when it is back, or when that was a while ago (the laptop slept). Windows shows its battery sign and says no more. changes: power_changes(1), the newest first."""
    if not changes or changes[0][1] or (now or time.time()) - changes[0][0] > 60:
        return ""
    gone = sum(not came for _, came in changes)
    held = changes[0][0] - changes[1][0] if len(changes) > 1 and changes[1][1] else None
    if held is None or gone < 2 or held > 180 and gone < 3:
        return ""
    lasted = f"{max(1, round(held))} second{'s' if held >= 1.5 else ''}" if held < 90 else f"{round(held / 60)} minutes"
    return (f"The charger let go {'twice' if gone == 2 else f'{gone} times'} within the hour, this time after {lasted} (battery {b.percent:.0f}%). "
            "If that wasn't you, push both ends of the cable in firmly or try another socket.")  # (a notification holds 200 characters)


def charger_text():
    return charger_words(psutil.sensors_battery(), power_changes(), charging())


def battery_percent():
    b = psutil.sensors_battery()
    return round(b.percent) if b else None


def happened(of, since=0.0, folder=None):
    """Has what the owner waits for happened (remind.condition: the battery, the charger, a download) -> (True | False | None: this PC can't tell, how it stands). `since`: when they asked. Read only."""
    if of["of"] == "download":
        from . import files
        folder, busy, came = folder or files.known_folder("Downloads"), [], []
        try:
            for name in os.listdir(folder):
                with contextlib.suppress(OSError):
                    at = os.stat(os.path.join(folder, name)).st_mtime  # (of the file: the folder's own list tells the time of a file being written late)
                    if files._UNFINISHED.search(name):
                        busy += [name] if at > since - 600 and not name.startswith("~$") and name != "desktop.ini" else []  # (an old one, given up long ago, isn't waited for)
                    elif at >= since - 5:
                        came.append((at, name))
        except (OSError, TypeError):
            return None, "I can't read your Downloads folder."
        if busy:
            return False, "It is still downloading."
        return True, f"The download is done: {', '.join(n for _, n in sorted(came, reverse=True)[:3])}." if came else "Nothing is downloading any more, and no new file is in your Downloads folder: it was called off, or went to another folder."
    b = psutil.sensors_battery()
    if not b:
        return None, "This PC has no battery."
    n, plugged = round(b.percent), bool(b.power_plugged)
    if of["of"] == "mains":
        return plugged is of["is"], f"The charger is {'plugged in' if plugged else 'out'}, the battery is at {n}%."
    if of["of"] == "full":
        full = plugged and (n >= 99 or charging() is False)
        return full, f"The battery is at {n}%" + (" and doesn't charge any further." if full and n < 99 else ".")
    return n >= of["n"] if of.get("side") == "above" else n <= of["n"], f"The battery is at {n}%{'' if plugged else ', and the charger is out'}."


def state_text(is_locked=None, idle=None):
    """“Is my PC on?”, asked from the phone: on (it answers), locked or not, and how long nobody has touched it."""
    shut, idle = locked() if is_locked is None else is_locked, idle_s() if idle is None else idle
    n = round(idle / 60)
    return f"Your PC is on and {'locked' if shut else 'not locked'}. " + ("Somebody used it within the last minute." if n < 1 else f"Nobody has touched it for {n} minute{'s' * (n != 1)}." if n < 90 else f"Nobody has touched it for {round(n / 60)} hours.")


def downloads_text(folder=None, now=None):
    """“Did my download finish?”: is a half-written file in Downloads (written to in the last ten minutes), and which file came last."""
    from . import files
    now, folder = now or time.time(), folder or files.known_folder("Downloads")
    over, said = happened({"of": "download"}, now, folder)
    if over is None:
        return said
    rows = files._came(folder)
    if not rows:
        return "Something is still downloading." if not over else "Nothing is downloading, and your Downloads folder holds no file."
    at, name, _ = rows[0]
    day = "today" if (d := datetime.fromtimestamp(at)).date() == datetime.fromtimestamp(now).date() else f"on {d:%d %B}".replace(" 0", " ")
    return ("Something is still downloading. The last file that came before it: " if not over else "Nothing is downloading now. The last file that came is ") + f"{name}, {day} at {d:%H:%M}."


def uptime_text(started=None, now=None):
    started, now = started or psutil.boot_time(), now or time.time()
    t, m = datetime.fromtimestamp(started), max(1, round((now - started) / 60))
    long = [f"{n} {w}{'s' if n != 1 else ''}" for n, w in ((m // 1440, "day"), (m % 1440 // 60, "hour"), (m % 60, "minute")) if n][:2]
    return f"Windows last started fresh on {t:%A}, {t.day} {t:%B} at {t:%H:%M}: {' and '.join(long)} ago."


def battery_words(busy, groups, b, wear=None):
    """“What's draining my battery?”, “why is the fan so loud?”: who works the hardest right now. Windows tells no app's share of the battery, so none is claimed. b: psutil's battery, or None.
    wear: battery_wear(), for a question about the battery."""
    load = [g for g in sorted(groups, key=lambda g: -g["cpu"])[:4] if g["cpu"] >= 1]
    said = (f"{_known_as(load[0])} works the hardest right now" + (", then " + ", ".join(_known_as(g) for g in load[1:]) if load[1:] else "") + ". Of the whole processor: "
            + ", ".join(f"{_known_as(g)} {g['cpu']:.0f}%" for g in load) + f"; {busy:.0f}% is in use in all." if load else f"No app works hard right now: {busy:.0f}% of the processor is in use.")
    if not b:
        return said
    if wear and wear[1] < wear[0] * 0.8:  # (no app's doing: said first)
        said = f"The battery is worn: a full charge holds {wear[1] / wear[0] * 100:.0f}% of what it was made for. {said}"
    return said + (f" It is plugged in, at {b.percent:.0f}%." if b.power_plugged else f" The battery is at {b.percent:.0f}%. Closing what you don't need of that saves the most, and a darker screen does too: say “brightness down”.")


def memory_words(free, total, groups):
    """“My RAM is full”, “free up some memory”: how full it is, who holds the most (all it holds, `own`: see slow_words), and what helps."""
    held = sorted((g for g in groups if g["name"].lower() not in ("system", "registry", "memcompression", "memory compression", "secure system")), key=lambda g: -g["own"])[:3]
    return (("Memory is nearly full: " if free < max(1.5, total / 10) else "") + f"{free:.1f} of {total:.0f} GB " + ("" if free < max(1.5, total / 10) else "of memory ") + "is free. The most is held by "
            + ", ".join(f"{_known_as(g)} ({g['own'] / 1024:.1f} GB)" for g in held) + ". Closing what you don't need of that helps most.")


def slow_words(busy, free, total, groups, disk, days, on_battery):
    """“Why is my laptop so slow?” from what is measured now: the reason first (the first sentence is the one said aloud), and what to do about it. free, total and disk (drive C) in GB.
    An app's memory is all it holds (`own`), also what Windows squeezed or wrote away: 65 Node helpers held 7 GB with 0.2 of it in memory (2026-12-25)."""
    load = [g for g in sorted(groups, key=lambda g: -g["cpu"])[:3] if g["cpu"] >= 3]
    why = []
    if free < max(1.5, total / 10):
        why.append(memory_words(free, total, groups))
    if busy >= 70:
        why.append(f"The processor is {busy:.0f}% busy" + (": mostly " + ", ".join(f"{_known_as(g)} ({g['cpu']:.0f}%)" for g in load) if sum(g["cpu"] for g in load) >= busy / 2 else "") + ".")
    if disk < 8:
        why.append(f"Drive C has only {disk:.1f} GB free, and Windows needs room there to work.")
    if days >= 7:
        why.append(f"Windows hasn't been restarted for {days:.0f} days: Restart, not Shut down, often helps.")
    if on_battery and why:
        why.append("It also runs on battery, where Windows saves power.")
    return " ".join(why) or (f"Nothing stands out right now: the processor is {busy:.0f}% busy and {free:.1f} of {total:.0f} GB of memory is free." + (" It runs on battery, where Windows saves power." if on_battery else "")
                             + " If one app or page is slow, tell me which.")


def rss_mb(pid):
    """One process's memory in MB (0 when Windows won't say)."""
    try:
        return round(psutil.Process(pid).memory_info().rss / 2**20, 1)
    except psutil.Error:
        return 0.0


@dataclass
class Win:
    hwnd: int
    pid: int
    title: str
    process: str

    @property
    def rect(self):
        r = wintypes.RECT()
        user32.GetWindowRect(self.hwnd, ctypes.byref(r))
        return r.left, r.top, r.right, r.bottom

    def view(self):
        return {"hwnd": self.hwnd, "pid": self.pid, "title": self.title, "process": self.process}


_proc_names = {}


def _proc(pid, hwnd=0):
    """A process's program name, kept by (process, window): Windows hands a dead process's number to a new one, and a pid alone would
    give the new program the old one's name (focus mode would gray the wrong app). ponytail: forgotten wholesale past 4096 entries."""
    key = (pid, hwnd)
    name = _proc_names.get(key)
    if name is None:
        try:
            name = psutil.Process(pid).name()
        except (psutil.Error, ValueError):
            name = "?"
        if len(_proc_names) > 4096:
            _proc_names.clear()
        _proc_names[key] = name
    return name


_families = {}


def family(pid):
    """The Store package a process runs from ("spotifyab.spotifymusic_zpdnekdrzrea0"), "" for an ordinary program: read off its
    folder, WindowsApps/<name>_<version>_<arch>__<publisher>/. Spotify titles its window with the song that plays, so the
    package is the only thing that always says whose window it is."""
    fam = _families.get(pid)
    if fam is None:
        try:
            m = re.search(r"\\WindowsApps\\([^\\_]+)_[^\\]*__([^\\]+)\\", psutil.Process(pid).exe())
        except (psutil.Error, ValueError, OSError):
            m = None
        fam = _families[pid] = f"{m[1]}_{m[2]}".lower() if m else ""
    return fam


@functools.lru_cache(maxsize=4096)
def _program(pid, hwnd):
    """The full path of the program a window belongs to, lower case ("" when Windows won't say). By window too: see _proc."""
    try:
        return psutil.Process(pid).exe().lower()
    except (psutil.Error, ValueError, OSError):
        return ""


def app_words(name):
    return [w for w in _norm(name).split() if len(w) > 2 and w not in ("windows", "microsoft") and re.search(r"[^\W\d]", w)]


def names_app(title, name, loose=False):
    """Does a window's title say it IS `name`, not just mention it: its last part is that name and nothing more ("notes - Notepad"). `loose`:
    any part, up to two words more ("Lofi - YouTube - Google Chrome" is YouTube). 2026-12-22: a Claude window called "Fix … typing into Chrome
    and Notepad" was taken for Notepad, so typing, "close notepad" and "force close notepad" could have hit it."""
    want = app_words(name)
    parts = [app_words(p) for p in re.split(r"^administrator:\s+|\s+[-–—|·]\s+|\\", title, flags=re.I)]
    return bool(want) and any(set(want) <= set(p) and len(p) <= len(want) + (2 if loose else 0) for p in (parts if loose else parts[-1:]))


def _cloaked(hwnd):
    val = wintypes.DWORD()
    return dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(val), ctypes.sizeof(val)) == 0 and val.value != 0


def windows():
    """Visible, titled top-level windows, top of the z-order first (cloaked Store-app ghosts and tool windows skipped)."""
    if not WIN:
        return []
    out = []

    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):  # GW_OWNER: owned popups aren't apps
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if not n or user32.GetWindowLongW(hwnd, -20) & 0x80 or _cloaked(hwnd):  # GWL_EXSTYLE & WS_EX_TOOLWINDOW
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        title = buf.value
        if title in ("Program Manager", "Windows Input Experience") or title.startswith("Cua.AgentCursorOverlay"):
            return True
        out.append(Win(int(hwnd), pid.value, title, _proc(pid.value, int(hwnd))))
        return True

    user32.EnumWindows(_ENUM(cb), 0)
    return out


def _speed(h, to=None):
    """How Windows runs a program: (whose wish counts, 1 = the slow economy cores), None when it won't say; or `to` as its new wish (1 the fast cores, 0 Windows decides)."""
    s = (ctypes.c_ulong * 3)(1, to or 0, 0)  # (ProcessPowerThrottling, version 1)
    if to is not None:
        return bool(kernel32.SetProcessInformation(h, 4, s, 12))
    return (s[1], s[2]) if kernel32.GetProcessInformation(h, 4, s, 12) else None


def hurry(since, held, its=None):
    """Windows runs a program that shows no window yet on its slow economy cores, just while the owner waits for that window: 1.46 s to it, 0.61 with the fast ones asked
    for (2026-12-27, ten starts; Notepad, asked for from the phone, took over 5). So the owner's programs that began after `since` (time.time()) are asked fast, but for one with
    a wish of its own (Chrome's hidden tabs) and those `its`(pid) says no to. held: pid -> its handle, None once looked at and left as it is; calm() ends it. (All 435 looked at: 15 ms, once.)"""
    for pid in psutil.pids() if WIN else ():
        if pid in held:
            continue
        held[pid] = None
        h = kernel32.OpenProcess(0x1200, False, pid)  # (PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_SET_INFORMATION)
        if not h:
            continue
        t = (ctypes.c_ulonglong * 4)()
        began = t[0] / 1e7 - 11644473600 if kernel32.GetProcessTimes(h, *[ctypes.byref(t, 8 * i) for i in range(4)]) else 0
        if began >= since and (its is None or its(pid)) and _speed(h) == (0, 0) and _speed(h, 1):
            held[pid] = h
        else:
            kernel32.CloseHandle(h)


def calm(held):
    """Windows decides again about the programs hurry() asked fast (one that has set a wish of its own since keeps it)."""
    for h in filter(None, list(held.values())):
        if _speed(h) == (1, 0):
            _speed(h, 0)
        kernel32.CloseHandle(h)
    held.clear()


POPUP_MIN = 60  # a pop-up's least size each way, in px (Office's tooltips and transient frames are smaller)
MAIN_CLASSES = ("OpusApp", "PPTFrameClass", "XLMAIN", "MsoSplash")  # Office's own document windows and its splash: the work, not pop-ups


def top_hwnds():
    """Every visible top-level window now: the `before` of popups()."""
    if not WIN:
        return set()
    out = set()

    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            out.add(int(hwnd))
        return True

    user32.EnumWindows(_ENUM(cb), 0)
    return out


def popups(names, before):
    """The windows that came up over an app since `before` (the hwnds there were then): visible, top-level, owned dialogs included (windows()
    leaves those out as not apps), of the processes named `names` and their children, not their main or splash windows, POPUP_MIN px each
    way at least -> [Win]. A sign-in or licence prompt, a message box: the pop-up guard's (executor.watch_popups, 2026-10-26)."""
    if not WIN:
        return []
    want, pids = {n.lower() for n in names}, set()
    for p in psutil.process_iter(["name"]):
        if (p.info.get("name") or "").lower() in want:
            pids.add(p.pid)
            try:
                pids |= {c.pid for c in p.children(recursive=True)}
            except psutil.Error:
                pass
    out = []

    def cb(hwnd, _):
        if int(hwnd) in before or not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in pids:
            return True
        k, r = ctypes.create_unicode_buffer(64), wintypes.RECT()
        user32.GetClassNameW(hwnd, k, 64)
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        if k.value in MAIN_CLASSES or r.right - r.left < POPUP_MIN or r.bottom - r.top < POPUP_MIN:
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        out.append(Win(int(hwnd), pid.value, buf.value, _proc(pid.value, int(hwnd))))
        return True

    user32.EnumWindows(_ENUM(cb), 0)
    return out


def still_there(hwnd):
    return bool(WIN and user32.IsWindow(hwnd) and user32.IsWindowVisible(hwnd))


def foreground_raw():
    """(hwnd, title, class) of the real foreground window: dialogs included, which windows() leaves out."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None, "", ""
    n = user32.GetWindowTextLengthW(hwnd)
    buf, cls = ctypes.create_unicode_buffer(n + 1), ctypes.create_unicode_buffer(64)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    user32.GetClassNameW(hwnd, cls, 64)
    return hwnd, buf.value, cls.value


def in_front(hwnd):
    """Is this window the one in use: itself in front, or a dialog of its own (those windows() leaves out)?"""
    return user32.GetAncestor(user32.GetForegroundWindow(), 3) == hwnd  # GA_ROOTOWNER


def dialog_of(hwnd):
    """A dialog of this window has the keyboard: a key or words meant for "here" are for it."""
    return WIN and in_front(hwnd) and user32.GetForegroundWindow() != hwnd


def message_box(hwnd):
    """The message box this window waits for (it has the keyboard, or its owner is switched off until it is answered) -> Win, or None (2026-12-25). Windows' own kind or Office's, and never one
    with a field to fill in: a sign-in, a search or a mail being written is the owner's, not a message."""
    p = user32.GetForegroundWindow() if dialog_of(hwnd) else user32.GetLastActivePopup(hwnd) if WIN and not user32.IsWindowEnabled(hwnd) else 0
    if not p or p == hwnd or not user32.IsWindowVisible(p):
        return None
    pid, buf, kinds = wintypes.DWORD(), ctypes.create_unicode_buffer(200), []

    def kind(h, _):
        user32.GetClassNameW(h, buf, 200)
        kinds.append(buf.value.lower())
        return True
    kind(p, 0)
    user32.EnumChildWindows(p, _ENUM(kind), 0)
    if kinds[0] not in ("#32770", "nuidialog") or any(re.match(r"edit|rich|combo|chrome_|internet explorer|.*webview", k) for k in kinds[1:]):
        return None
    user32.GetWindowThreadProcessId(p, ctypes.byref(pid))
    user32.GetWindowTextW(p, buf, 200)
    return Win(int(p), pid.value, buf.value, _proc(pid.value, int(p)))


def covers(w, point):
    """Does what lies under this point belong to that window? (Monday's own chat can lie over it.)"""
    hwnd, pid = user32.WindowFromPoint(wintypes.POINT(round(point[0]), round(point[1]))), wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return w.hwnd in (user32.GetAncestor(hwnd, 2), user32.GetAncestor(hwnd, 3)) or pid.value == w.pid


def _flat(s):
    """Text as an editor holds it, for exact comparison: one newline kind, no trailing spaces on a line, none at the ends."""
    return "\n".join(line.rstrip() for line in (s or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")).strip()


def seen(want, text):
    """Did `text` (OCR or a control's value) show `want`? Exact after normalizing, else a long enough fuzzy run
    (OCR reads "Hello, I am Monday." as "Hello, l am Monday")."""
    w, t = _norm(want), _norm(text)
    if not w:
        return None
    if w in t:
        return True
    m = difflib.SequenceMatcher(None, w, t, autojunk=False).find_longest_match(0, len(w), 0, len(t))
    if m.size >= max(4, int(0.8 * len(w))):
        return True
    blocks = difflib.SequenceMatcher(None, w, t, autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks) >= 0.85 * len(w)


def foreground():
    hwnd = user32.GetForegroundWindow() if WIN else 0
    return next((w for w in windows() if w.hwnd == hwnd), None)


def idle_s():
    """Seconds since the keyboard or mouse of this PC was last used (0 when Windows can't say)."""
    if not WIN:
        return 0
    li = (ctypes.c_uint * 2)(8, 0)  # LASTINPUTINFO: its size, the tick of the last input
    return ((ctypes.windll.kernel32.GetTickCount() - li[1]) & 0xFFFFFFFF) / 1000 if user32.GetLastInputInfo(ctypes.byref(li)) else 0


def locked():
    """True while the session is locked (the lock screen shows; apps can't be seen or used) or a secure desktop such
    as a UAC prompt owns the input."""
    if not WIN:
        return False
    buf, n = ctypes.c_void_p(), wintypes.DWORD()
    if wtsapi32.WTSQuerySessionInformationW(None, wintypes.DWORD(0xFFFFFFFF), 25, ctypes.byref(buf), ctypes.byref(n)):  # WTSSessionInfoEx
        try:
            if ctypes.cast(buf, ctypes.POINTER(_WTSINFOEX)).contents.flags == 0:  # WTS_SESSIONSTATE_LOCK
                return True
        finally:
            wtsapi32.WTSFreeMemory(buf)
    h = user32.OpenInputDesktop(0, False, 0x0100)  # fails while a secure desktop (UAC, credentials) has the input
    if not h:
        return True
    user32.CloseDesktop(h)
    return False


LOCKED = "Your PC is locked, so I can't see or use its apps right now. Unlock it and ask again."


def locked_words():
    """LOCKED; once its owner set up that Monday may open it (docs/adr/0072), with the words that do."""
    from . import unlock
    return LOCKED if unlock.set_up() is None else LOCKED.replace("Unlock it and ask", "Say “unlock my PC”, then ask")


# Where typing writes (2026-11-29, the owner: "when I click on something … from which we can write … I'll have the physical keyboard in the phone"):
# a tap from the phone that lands in a text box brings the phone's keyboard up. Windows' own caret first (classic edit boxes: no cost), then UI
# Automation's focused element through pythonnet in pylib (.NET Framework's UIAutomationClient: ~0.4 s to load once, ~2 ms a question after;
# cua-driver's element tree takes seconds). Nothing is clicked or typed.
EDIT_CONTROLS = ("ControlType.Edit", "ControlType.Document")
_UIA = []  # (AutomationElement, ValuePattern), once loaded


def _focused():
    """UI Automation's focused element (its library loaded once), None when Windows names none."""
    if not _UIA:
        pylib = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "pylib")
        if os.path.isdir(pylib) and pylib not in sys.path:
            sys.path.append(pylib)
        import clr
        for asm in ("UIAutomationClient", "UIAutomationTypes"):  # (.NET Framework: the GAC's full names, as native.windows_speech)
            clr.AddReference(f"{asm}, Version=4.0.0.0, Culture=neutral, PublicKeyToken=31bf3856ad364e35")
        from System.Windows.Automation import AutomationElement, ValuePattern
        _UIA[:] = [AutomationElement, ValuePattern]
    return _UIA[0].FocusedElement


def _page(w):
    """The page a browser's window shows -> (its address, the page as UI Automation has it), (None, None): none. A page can hold others (a frame, the side panel):
    the one the window's title names, else the first."""
    try:
        _focused()
        from System import IntPtr
        from System.Windows.Automation import ControlType, PropertyCondition, TreeScope
        found = _UIA[0].FromHandle(IntPtr(w.hwnd)).FindAll(TreeScope.Descendants, PropertyCondition(_UIA[0].ControlTypeProperty, ControlType.Document))
        pages = [(found[i].Current.Name or "", found[i].GetCurrentPattern(_UIA[1].Pattern).Current.Value or "", found[i]) for i in range(found.Count)]
    except Exception:
        return None, None
    return next(((u, el) for name, u, el in pages if name and _title_starts(w.title, name)), pages[0][1:] if pages else (None, None))


def page_rows(w):
    """The rows of a page's list, as a screen reader hears them -> (the page's address, [{"name", "cells", "el"}]). Nothing is clicked or typed (2026-12-28: the owner's mail
    in their own browser, core/mail.py Web). Blocking, 0.1 to 1 s."""
    at, page = _page(w)
    if page is None:
        return None, []
    from System.Windows.Automation import CacheRequest, ControlType, PropertyCondition, TreeScope
    A, rows = _UIA[0], []
    want = CacheRequest()  # (every name in one question, not one each)
    for p in (A.NameProperty, A.IsGridItemPatternAvailableProperty):
        want.Add(p)
    want.Push()
    try:
        found = page.FindAll(TreeScope.Descendants, PropertyCondition(A.ControlTypeProperty, ControlType.DataItem))
    except Exception:  # (the page went away meanwhile)
        return at, []
    finally:
        want.Pop()
    for i in range(found.Count):
        name = " ".join(str(found[i].Cached.Name or "").split())
        if not found[i].GetCachedPropertyValue(A.IsGridItemPatternAvailableProperty):
            rows.append({"name": name, "cells": [], "el": found[i]})
        elif rows:
            rows[-1]["cells"].append(name)
    return at, rows


def page_words(w, most=60000):
    """What a page says -> (its address, the words of each of its list's items, all its words). Blocking."""
    at, page = _page(w)
    if page is None:
        return None, [], ""
    from System.Windows.Automation import ControlType, PropertyCondition, TextPattern, TreeScope
    try:
        text = page.GetCurrentPattern(TextPattern.Pattern)
        found = page.FindAll(TreeScope.Descendants, PropertyCondition(_UIA[0].ControlTypeProperty, ControlType.ListItem))
        return at, [str(text.RangeFromChild(found[i]).GetText(most)) for i in range(min(found.Count, 60))], str(text.DocumentRange.GetText(most))
    except Exception:
        return at, [], ""


def row_place(row):
    """Where a row of page_rows is on the screen now, brought into view first -> (x, y), None: it is gone. Blocking."""
    from System.Windows.Automation import ScrollItemPattern
    try:
        try:
            row["el"].GetCurrentPattern(ScrollItemPattern.Pattern).ScrollIntoView()
        except Exception:
            pass
        r = row["el"].Current.BoundingRectangle
        return (int(r.X + r.Width * 0.45), int(r.Y + r.Height / 2)) if r.Width > 0 and r.Height > 0 else None  # (its subject: a row starts with boxes to tick)
    except Exception:
        return None


def page_address(w):
    """The web address of the page a browser's window shows, as the page itself tells Windows (no keys, nothing brought to the front: 2026-12-25; 0.1 to 0.3 s). None: it tells none
    (a page of the browser's own, another program). Blocking."""
    u = _page(w)[0] or ""
    return u if re.match(r"https?://\S+$", u, re.I) else None


def focus_text():
    """The text in the edit box that has the keyboard, so what was just put there can be checked (cua_proxy.paste, 2026-12-22). None when it can't be
    told: no edit box (a page's document gives its address, not its words), a password's, or an app that doesn't answer. Blocking, a few ms."""
    if not WIN:
        return None
    try:
        el = _focused()
        if el is None or el.Current.ControlType.ProgrammaticName != "ControlType.Edit" or el.Current.IsPassword:
            return None
        return str(el.GetCurrentPattern(_UIA[1].Pattern).Current.Value)
    except Exception:
        return None


SELECTED_MAX = 12000  # characters of a selection taken; more is said to be too much
PAD_MAX = 4000  # characters of Notepad's text shown in the chat; the rest is counted


def _pattern(el, which):
    try:
        return el.GetCurrentPattern(which.Pattern)
    except Exception:  # (it has none)
        return None


_TERMINAL_CLASS = re.compile(r"ConsoleWindowClass|CASCADIA_HOSTING|TermControl|mintty|PuTTY|VirtualConsole|wezterm|alacritty|xterm", re.I)


def clip_count():
    """Windows' own count of what was put on the clipboard; 0 when it isn't told."""
    return user32.GetClipboardSequenceNumber() if WIN and user32 else 0


def in_terminal(hwnd):
    k = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, k, 64)
    return bool(_TERMINAL_CLASS.search(k.value))


def selected_text(hwnd, focused=False):
    """The text selected in a window, as the program itself tells Windows -> {"text", "edit": it can be typed over}, None: nothing is, or it tells none (2026-12-28).
    Never a password's box, nor a browser's address bar; a terminal's text is told, but never typed over (what stands there would run). `focused`: only in the box that has the keyboard. Nothing is clicked, copied or typed. Blocking, 0.1 to 0.5 s."""
    if not WIN:
        return None
    try:
        first = _focused()
        from System import IntPtr
        from System.Windows.Automation import AndCondition, ControlType, OrCondition, PropertyCondition, TextPattern, TreeScope
        A, Value = _UIA
        root = A.FromHandle(IntPtr(hwnd))
        els = [first] if first is not None and first.Current.ProcessId == root.Current.ProcessId else []
        if els and first.Current.IsPassword:
            return None
        shell = bool(_TERMINAL_CLASS.search(str(root.Current.ClassName)))
        if not focused:
            boxes = root.FindAll(TreeScope.Descendants, AndCondition(PropertyCondition(A.IsTextPatternAvailableProperty, True), OrCondition(
                PropertyCondition(A.ControlTypeProperty, ControlType.Document), PropertyCondition(A.ControlTypeProperty, ControlType.Edit))))
            els += [boxes[i] for i in range(min(boxes.Count, 20))]
    except Exception:
        return None
    found = None
    for el in els:
        try:
            now, text = el.Current, _pattern(el, TextPattern)
            if now.IsPassword or not text or str(now.ClassName) == "OmniboxViewViews" or str(now.AutomationId) == "urlbar-input":  # (Chrome's, Edge's and Brave's address bar; Firefox's)
                continue
            said = "\n".join(str(r.GetText(SELECTED_MAX + 1)) for r in text.GetSelection())
            if said.strip():
                holds = _pattern(el, Value)
                edit = bool(now.IsEnabled) and not shell and not (holds and holds.Current.IsReadOnly) and now.ControlType != ControlType.Text and not _TERMINAL_CLASS.search(str(now.ClassName))
                if edit and (not found or said.strip() == found["text"].strip()):  # (a page tells what is selected in one of its boxes too, and can't be typed over itself)
                    return {"text": said, "edit": True}
                found = found or {"text": said, "edit": False}
        except Exception:  # (it went away meanwhile)
            continue
    return found


def find_box():
    """The find or search box that has the keyboard: (what tells it from another, its name, the element), None when something else has it. Blocking."""
    try:
        el = _focused()
        c = el.Current
        if c.ControlType.ProgrammaticName in ("ControlType.Edit", "ControlType.ComboBox") and not c.IsPassword and re.search(r"\b(?:find|search)\b", str(c.Name), re.I):
            return tuple(el.GetRuntimeId()), str(c.Name), el  # ponytail: English names, as this Windows has; another language's would need its words here
    except Exception:
        pass
    return None


def find_count(el):
    """What the find bar says beside its box ("Result 1 of 3", "No results": Chrome's, read on 2026-12-23), "" when it says nothing. Blocking."""
    try:
        from System.Windows.Automation import TreeWalker
        walk = TreeWalker.ControlViewWalker
        kid = walk.GetFirstChild(walk.GetParent(el))
        while kid is not None:
            if re.search(r"\d\s*(?:of|/)\s*\d|\bno (?:results|matches)\b", str(kid.Current.Name), re.I):
                return str(kid.Current.Name)
            kid = walk.GetNextSibling(kid)
    except Exception:
        pass
    return ""


def focus_editable():
    """Does the keyboard focus sit where typing writes: an edit box, a document, a page's text field? -> True / False; None when Windows
    can't say (no UI Automation, or the app didn't answer). Blocking: call it through asyncio.to_thread."""
    if not WIN:
        return None

    class GUITHREADINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
                    ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND), ("hwndMoveSize", wintypes.HWND),
                    ("hwndCaret", wintypes.HWND), ("rcCaret", wintypes.RECT)]
    gi = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    if user32.GetGUIThreadInfo(0, ctypes.byref(gi)) and (gi.hwndCaret or gi.flags & 1):  # (1: GUI_CARETBLINKING)
        hw = gi.hwndFocus or gi.hwndCaret
        cls = ctypes.create_unicode_buffer(32)
        user32.GetClassNameW(hw, cls, 32)
        if cls.value.lower().startswith(("edit", "richedit")) and user32.GetWindowLongW(hw, -16) & 0x0800:  # GWL_STYLE & ES_READONLY
            return False  # (a licence text or a Properties field shows a caret too: nothing to type into; review 2026-11-30)
        return True
    try:
        el = _focused()
        if el is None:
            return None
        if el.Current.ControlType.ProgrammaticName not in EDIT_CONTROLS:
            return False
        try:
            return not el.GetCurrentPattern(_UIA[1].Pattern).Current.IsReadOnly
        except Exception:  # no ValuePattern: a document or a page's editable region, which its control type already said
            return True
    except Exception:
        return None


def pin(hwnd, on):
    """The window over every other one, or no longer -> done, as Windows' own style says it. A program that started while somebody was typing or clicking ignores the first "on top" and every one
    after it, though SetWindowPos says yes; let go once in between, it holds (2026-12-26: 12 of 12 such windows)."""
    def put(on):
        return bool(user32.SetWindowPos(hwnd, wintypes.HWND(-1 if on else -2), 0, 0, 0, 0, 0x0013)) and bool(user32.GetWindowLongW(hwnd, -20) & 0x8) == on  # no size, move or focus; WS_EX_TOPMOST
    ok = put(on)
    if on and not ok:
        put(False)
        ok = put(on)
    return ok


def activate(hwnd):
    """Bring a window to the front. Windows only lets the process that sent the last input move focus, so Monday
    first sends a zero-distance mouse move (no visible effect), then asks."""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    _send([_mouse(MOUSE_MOVE)])
    user32.SetForegroundWindow(hwnd)
    user32.BringWindowToTop(hwnd)
    for _ in range(10):
        if user32.GetForegroundWindow() == hwnd:
            return True
        time.sleep(0.03)
    return False


# -- cua-driver (MCP over stdio, one long-lived child) -------------------------------------------------------------
class Driver:
    def __init__(self):
        self.proc = None
        self._id = 0
        self._waiting = {}
        self._reader = None
        self._lock = asyncio.Lock()
        self.frames, self.cursor_at = {}, None  # Monday's cursor (cua_proxy): where the last snapshots' elements are; where it was last sent
        self.pointer = cua_proxy.Pointer(os.environ.get("MONDAY_POINTER", cua_proxy.POINTER_EXE))

    def available(self):
        return probes.cua_driver() is not None

    async def _cursor(self, tool, point, args=None):
        """Monday's cursor made ready for an act (`tool`) at `point` (DeepSeek's pointer, else the driver's arrow; the owner's own mouse doesn't move)."""
        drawn = await asyncio.to_thread(self.pointer.go, tool, args, point, cua_proxy.address(args)[1])
        for name, a in cua_proxy.cursor_calls(tool, point, self.cursor_at, drawn):
            await self._rpc("tools/call", {"name": name, "arguments": a}, CURSOR_TIMEOUT_S)
        self.cursor_at = point or self.cursor_at

    async def show_cursor(self, point):
        """Monday's cursor at `point` with nothing to act on there (a document being built in front of the owner: core/office.py)."""
        try:
            await self._ensure()
            await self._cursor(None, point)
            await asyncio.to_thread(self.pointer.done)
        except ComputerError:
            self.cursor_at = None

    async def _ensure(self):
        if self.proc and self.proc.returncode is None:
            return
        async with self._lock:
            if self.proc and self.proc.returncode is None:
                return
            exe = probes.cua_driver()
            if not exe:
                raise ComputerError("Screen control isn't set up: MONDAY_CUA_DRIVER is not set in Monday\\.env.")
            env = probes.cua_env(exe)  # (the driver to run is MONDAY_CUA_DRIVER: on Windows the same program as Monday.exe)
            self.proc = await asyncio.create_subprocess_exec(
                env["MONDAY_CUA_DRIVER"], "mcp", "--direct", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, env={**probes.worker_env(), **env}, limit=64 << 20, creationflags=NO_WINDOW)
            self._reader = asyncio.create_task(self._read(self.proc))
            self.cursor_at = None  # (a new driver: its cursor was nowhere yet)
            await self._rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                           "clientInfo": {"name": "monday-core", "version": "0.2"}})
            self.proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')

    async def _read(self, proc):
        async for raw in proc.stdout:
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            fut = self._waiting.pop(msg.get("id"), None) if isinstance(msg, dict) else None
            if fut and not fut.done():
                fut.set_result(msg)
        for fut in self._waiting.values():  # the driver exited: fail whatever still waits
            if not fut.done():
                fut.set_exception(ComputerError("The screen-control driver stopped."))
        self._waiting.clear()

    async def _rpc(self, method, params, timeout=DRIVER_TIMEOUT_S):
        self._id += 1
        rid = self._id
        fut = asyncio.get_running_loop().create_future()
        self._waiting[rid] = fut
        self.proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}) + "\n").encode())
        await self.proc.stdin.drain()
        try:
            msg = await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            self._waiting.pop(rid, None)
            raise ComputerError(f"The screen-control driver didn't answer {method} within {timeout}s.")
        if "error" in msg:
            raise ComputerError(f"Driver error: {msg['error'].get('message')}")
        return msg.get("result") or {}

    async def call(self, tool, args=None, timeout=DRIVER_TIMEOUT_S, _retry=True):
        await self._ensure()
        if tool in cua_proxy.ACTS:
            try:
                await self._cursor(tool, cua_proxy.cursor_point(tool, args, self.frames), args)
            except ComputerError:  # (the act matters, not its cursor)
                self.cursor_at = None
        try:
            r = await self._rpc("tools/call", {"name": tool, "arguments": cua_proxy.in_session(tool, args)}, timeout)
        finally:
            if tool in cua_proxy.ACTS:
                await asyncio.to_thread(self.pointer.done)
        text = " ".join(c.get("text", "") for c in r.get("content") or [] if c.get("type") == "text").strip()
        if r.get("isError"):
            if _retry and SESSION_ENDED.search(text):
                # The driver ends an idle session and ordinary calls never revive it (seen 2026-09-25 after a quiet spell).
                try:
                    await self._rpc("tools/call", {"name": "start_session", "arguments": {}}, timeout)
                except ComputerError:
                    await self.close()  # last resort: a fresh driver process gets a fresh session
                return await self.call(tool, args, timeout, _retry=False)
            raise ComputerError(text or f"{tool} failed")
        out = r.get("structuredContent")
        if tool == "get_window_state":
            cua_proxy.frames_of(r, self.frames)
        return out if isinstance(out, dict) else {"text": text}

    async def close(self):
        await asyncio.to_thread(self.pointer.close)
        if self.proc and self.proc.returncode is None:
            self.proc.stdin.close()
            try:
                await asyncio.wait_for(self.proc.wait(), 3)
            except asyncio.TimeoutError:
                self.proc.kill()
        self.proc = None


# -- installed apps ---------------------------------------------------------------------------------------------------
# What people call an app -> words in its Start-menu name. Anything else is matched against the real list.
ALIASES = {
    "chrome": "google chrome", "google chrome": "google chrome", "vs code": "visual studio code", "vscode": "visual studio code",
    "code": "visual studio code", "visual studio code": "visual studio code", "terminal": "windows terminal", "the terminal": "windows terminal",
    "cmd": "command prompt", "command prompt": "command prompt", "powershell": "windows powershell", "explorer": "file explorer",
    "file explorer": "file explorer", "files": "file explorer", "file manager": "file explorer", "notepad": "notepad", "calculator": "calculator",
    "gpt": "chatgpt", "vsc": "visual studio code", "task mgr": "task manager", "file mgr": "file explorer", "calc": "calculator", "settings": "settings", "windows settings": "settings", "control panel": "control panel", "task manager": "task manager",
    "edge": "microsoft edge", "firefox": "mozilla firefox", "brave": "brave", "word": "word", "excel": "excel", "powerpoint": "powerpoint",
    "outlook": "outlook", "teams": "microsoft teams", "whatsapp": "whatsapp", "spotify": "spotify", "discord": "discord", "obsidian": "obsidian",
    "claude": "claude", "claude desktop": "claude", "chatgpt": "chatgpt", "chat gpt": "chatgpt", "copilot": "copilot", "antigravity": "antigravity ide",
    "kiro": "kiro", "cursor": "cursor", "postman": "postman", "github desktop": "github desktop", "android studio": "android studio",
    "intellij": "intellij idea", "paint": "paint", "photos": "photos", "camera": "camera", "clock": "clock", "snipping tool": "snipping tool",
    "computer": "this pc", "ms word": "word", "ms excel": "excel", "ms powerpoint": "powerpoint", "ppt": "powerpoint", "ms paint": "paint", "voice recorder": "sound recorder",
    "on screen keyboard": "on-screen keyboard", "disk manager": "disk management", "recycling bin": "recycle bin", "trash": "recycle bin", "bin": "recycle bin", "the bin": "recycle bin",
    "store": "microsoft store", "microsoft store": "microsoft store", "mail": "outlook", "calendar": "calendar",
}
# Store apps whose window title doesn't carry their name: match them by process instead.
OFFICE_APPS = {"word": "winword.exe", "excel": "excel.exe", "powerpoint": "powerpnt.exe"}
PROCESS_HINTS = {"windows terminal": "windowsterminal.exe", "terminal": "windowsterminal.exe", "settings": "systemsettings.exe",
                 "windows notepad": "notepad.exe", "notepad": "notepad.exe", "file explorer": "explorer.exe", "explorer": "explorer.exe"}


def web_app(name):
    """The owner's installed web app called `name` (a Chrome or Edge app, e.g. their YouTube app: its Start-menu shortcut runs
    chrome_proxy.exe --profile-directory=… --app-id=…), as (that program, its arguments), or None. Read from the shortcut, so it opens
    in their own profile, signed in as they are (the owner, 2026-10-20: "if the app is available then in the app only")."""
    if not WIN:
        return None
    import glob
    base = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    for lnk in sorted(glob.glob(str(base / "**" / f"{glob.escape(name)}.lnk"), recursive=True)):
        try:
            import pythoncom
            from win32com.client import Dispatch
            pythoncom.CoInitialize()
            sc = Dispatch("WScript.Shell").CreateShortcut(lnk)
            target, args = sc.TargetPath or "", sc.Arguments or ""
        except Exception:  # (pywin32 missing, or a shortcut that can't be read: not this app)
            continue
        if Path(target).name.lower() in ("chrome_proxy.exe", "msedge_proxy.exe") and "--app-id=" in args and os.path.isfile(target):
            return target, args
    return None


def open_web_app(app, url):
    """That web app (web_app) opened at `url` in its own window: Chrome's own way to start one of its apps at an address in its scope."""
    import subprocess
    exe, args = app
    subprocess.Popen(f'"{exe}" {args} --app-launch-url-for-shortcuts-menu-item="{url}"', close_fds=True,
                     creationflags=0x00000008 | 0x00000200)  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP: the app outlives Monday Core


def store_alias(*names):
    """A Store app's launch alias on PATH (…\\WindowsApps\\Spotify.exe) for one of these names, or None. Only those: any other
    exe on PATH is a tool, not the app the owner named (2026-10-15: a misheard "open note where" started System32's where.exe)."""
    for n in names:
        p = n and shutil.which(f"{n}.exe")
        if p and "\\windowsapps\\" in p.lower():
            return p
    return None


def _norm(s):
    s = re.sub(r"[^\w\s.+#-]", " ", (s or "").lower())
    s = re.sub(r"^(?:the|my|a|an)\s+|\s+(?:app|application|program)$", "", s.strip())
    return re.sub(r"\s+", " ", s).strip()


# The recognizer hears app names as they sound: "ChatGPT" came in as "chatgbd", "jetgbt" and "check GPT" (the owner's log, 2026-10-06).
# A sound-alike key (Soundex-style, the first letter in its class too) catches the first two; it is tried last, and only for a name of
# five letters or more, so a short or half-heard word never opens the wrong app.
_SOUND = {**{c: "1" for c in "bfpv"}, **{c: "2" for c in "cgjkqsxz"}, **{c: "3" for c in "dt"}, "l": "4", "m": "5", "n": "5", "r": "6"}
SOUND_MIN_LETTERS = 5


def sound_key(s):
    """A Soundex-style key of a whole name: consonant classes, adjacent repeats collapsed, vowels and h/w/y dropped."""
    out, last = [], None
    for ch in (s or "").lower():
        code = _SOUND.get(ch)
        if ch in "aeiou ":
            last = None  # a vowel separates two consonants of the same class
            continue
        if code and code != last:
            out.append(code)
        if code:
            last = code
    return "".join(out)


def sounds_like(a, b):
    letters = sum(ch.isalpha() for ch in a or "")
    return letters >= SOUND_MIN_LETTERS and sound_key(a) == sound_key(b) and abs(letters - sum(ch.isalpha() for ch in b or "")) <= 2


async def start_apps():
    """Windows' own Start-menu list as {launch id: name}. The driver guesses "<package>!App" for every Store app, but the part
    after "!" is the app's own: Spotify's is "!Spotify", Claude's "!Claude" (2026-10-01: "open Spotify" failed 8 times on that guess)."""
    code, out, _ = await probes.run("powershell", "-NoProfile", "-NonInteractive", "-Command",
                                    "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress",
                                    timeout=START_APPS_TIMEOUT_S)
    try:
        rows = json.loads(out.lstrip("﻿")) if code == 0 else []
    except ValueError:
        rows = []
    return {r["AppID"]: r["Name"] for r in (rows if isinstance(rows, list) else [rows]) if r.get("AppID") and r.get("Name")}


# Windows' own tools its Start list leaves out ("open task manager" found no app, 2026-12-25), by the name of their window
WINDOWS_TOOLS = {"Task Manager": "Taskmgr.exe", "Device Manager": "devmgmt.msc", "Disk Management": "diskmgmt.msc", "Task Scheduler": "taskschd.msc", "Event Viewer": "eventvwr.msc",
                 "Resource Monitor": "resmon.exe", "Recycle Bin": "shell:RecycleBinFolder"}


def windows_tools(items):
    have = {_norm(a["name"]) for a in items}
    system = Path(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    return [{"name": n, "launch_path": f if ":" in f else str(system / f), "kind": "desktop"} for n, f in WINDOWS_TOOLS.items() if _norm(n) not in have and (":" in f or (system / f).exists())]


def merge_start(items, start):
    """The driver's app list plus the apps only Windows' Start list has, launched by their Start id as Explorer does (2026-10-16: the
    driver listed VLC once, under its reset shortcut's name, so "open VLC" would have run vlc.exe --reset-config). Store apps too, as
    `uwp` with their package family (windows_for), unless the driver listed that package: 2026-10-26, with the driver's list empty, Spotify
    wasn't in the index and "open Spotify" went to open.spotify.com. Not added: web links, and Windows' Microsoft.AutoGenerated ids
    (shortcuts that carry arguments, like that reset)."""
    have = {_norm(a["name"]) for a in items}
    families = {(a.get("bundle_id") or "").lower() for a in items if a.get("kind") == "uwp"}
    extra = [{"name": name, "launch_path": f"shell:appsFolder\\{aid}", "start_id": aid,
              **({"kind": "uwp", "bundle_id": aid.split("!")[0]} if "!" in aid else {"kind": "desktop"})} for aid, name in start.items()
             if _norm(name) not in have and aid.split("!")[0].lower() not in families
             and not aid.lower().startswith(("microsoft.autogenerated.", "http:", "https:"))]
    return items + extra


# A program's maintenance shortcuts: never what its plain name means, only what the owner names ("reset VLC", "uninstall Node.js")
MAINTENANCE = re.compile(r"\b(?:recovery\s+drive|reset|uninstall|uninstaller|repair|safe\s+mode|skinned|documentation|readme|release\s+notes|licen[cs]e|"
                         r"changelog|manual)\b", re.I)


def store_launch(app, start):
    """A Store app's launch path with its real id from the Start list, unless the driver's guess is already one of them."""
    ids = [i for i in start if i.lower().startswith((app.get("bundle_id") or "?").lower() + "!")]
    if not ids or (app.get("launch_path") or "").split("\\")[-1].lower() in (i.lower() for i in ids):
        return app.get("launch_path")
    best = max(ids, key=lambda i: difflib.SequenceMatcher(None, _norm(start[i]), _norm(app["name"])).ratio())  # a package can hold several apps
    return f"shell:appsFolder\\{best}"


CODE_LIKE = {"visual studio code", "visual studio code insiders", "cursor", "windsurf", "kiro", "antigravity ide", "vscodium"}  # started once more they show the window they have; --new-window makes one


class Apps:
    def __init__(self, driver):
        self.driver = driver
        self.items = None
        self.at = 0.0
        self.half = 0  # how often in a row one of the two sources gave no answer
        self._loading = None

    async def _load(self):
        data, start = await asyncio.gather(self.driver.call("list_apps", {}, timeout=LIST_APPS_TIMEOUT_S), start_apps(), return_exceptions=True)
        data, start = (data if isinstance(data, dict) else {}), (start if isinstance(start, dict) else {})  # (the driver down: Start's alone)
        items = [a for a in data.get("apps") or [] if a.get("name") and (a.get("launch_path") or a.get("bundle_id"))]
        self.half = 0 if items and start else self.half + 1
        if not items and not start:  # (nothing read: the last good list stays, and no app is said to be missing)
            raise ComputerError("Neither the screen driver nor Windows' Start list named the installed apps.")
        said = {k.lower(): v for k, v in start.items()}
        for a in items:
            if a.get("kind") == "uwp":
                a["launch_path"] = store_launch(a, start)
                short = said.get((a["launch_path"] or "").split("\\")[-1].lower())
                if short and _norm(a["name"]).startswith(_norm(short) + " "):  # the Store's "Spotify - Music and Podcasts" is "Spotify" in the Start menu
                    a["name"] = short
        found = merge_start(items, start)
        found += windows_tools(found)
        if self.half and self.items:  # what is known stays, as it was (2026-12-25: the Start list timed out, and ChatGPT was "not installed")
            ids = lambda a: {_norm(a["name"]), (a.get("bundle_id") or "").lower()} - {""}  # noqa: E731  (a Store app by its package too: without Start its name is the Store's)
            have = set().union(*map(ids, self.items))
            found = self.items + [a for a in found if not have & ids(a)]
        return found

    def _read(self):
        if self._loading is None or self._loading.done():
            self._loading = asyncio.ensure_future(self._load())
            self._loading.add_done_callback(self._loaded)

    async def all(self, refresh=False):
        if refresh or self.items is None or time.monotonic() - self.at > APPS_TTL_S:
            self._read()
            if self.items is not None and not refresh:  # an old list answers now; the new one arrives in the background (it takes 1-5 s,
                return self.items                        # and every "open X" after a quiet quarter hour waited for it)
            self.items = await asyncio.shield(self._loading)
            self.at = time.monotonic()
        return self.items

    def _loaded(self, f):
        if f.cancelled():
            return
        if f.exception() is None:
            self.items = f.result()
        self.at = time.monotonic()  # a failed refresh keeps the old list and is tried again after APPS_TTL_S
        if 0 < self.half <= APPS_HALF_TRIES:  # half a list: read again before the owner asks for what is missing
            asyncio.get_running_loop().call_later(APPS_HALF_S, self._read)

    async def near(self, query):
        """The installed app closest to a name that matched none, when it is NEAR_MIN close by its whole name (spaces ignored: "what sap"
        -> WhatsApp) or one of its own words ("photo shop" -> Microsoft Photos), else None. Offered as a question, never opened."""
        q = re.sub(r"[^\w+#]", "", (query or "").lower())  # as said: _norm would cut "what's app" to "what s"

        def close(n):  # 1 or more: past its bar (a word alone must be closer: "clod" isn't Visual Studio Code's "code")
            return max([difflib.SequenceMatcher(None, q, n.replace(" ", "")).ratio() / NEAR_MIN] +
                       [difflib.SequenceMatcher(None, q, w).ratio() / NEAR_WORD for w in n.split() if len(w) > 3 and w not in VENDORS])
        score, name = max(((close(_norm(a["name"])), a["name"]) for a in await self.all() if not MAINTENANCE.search(_norm(a["name"]))), default=(0, None))
        return name if score >= 1 else None

    def longer(self, query):
        """Does another name here begin with these words and go on ("Outlook" -> "Outlook Classic", "Google" -> "Google Chrome")? The owner may be about to say it."""
        q = _norm(query or "") + " "
        return any(n.startswith(q) for n in [*(_norm(a["name"]) for a in self.items or []), *ALIASES, *SITES] if not MAINTENANCE.search(n))

    async def find(self, query, scored=False):
        """Best installed app for what the owner said, or None. Exact names beat aliases beat word matches. scored: (app, its score), the
        score 100 for its whole name or an alias, 85 for its first or last word, less for a word in it, a typo or a sound-alike."""
        q = re.sub(r"\s+(?:app|application|program|software)$", "", re.sub(r"\s+(?:in|on)\s+(?:my\s+|the\s+|this\s+)?"
                                                                               r"(?:laptop|computer|pc|desktop|system|machine)$", "", _norm(query)))
        if not q or not (set(q.split()) - FILLER_WORDS):  # "open for", "open me": a half-heard word is no app (it opened Norton 360 for Gamers)
            return (None, 0) if scored else None
        want = ALIASES.get(q, q)
        best, best_score = None, 0
        upkeep = bool(MAINTENANCE.search(q))
        for a in await self.all():
            n = _norm(a["name"])
            if not upkeep and MAINTENANCE.search(n):
                continue  # "vlc" is never VLC's "reset preferences and cache files"
            if n == q or n == want:
                score = 100
            elif n.startswith(want + " ") or n.endswith(" " + want) or n.startswith(q + " "):
                score = 85
            elif all(w in n.split() for w in want.split()):
                score = 70
            else:
                ratio = difflib.SequenceMatcher(None, want, n).ratio()
                score = 60 * ratio if ratio >= TYPO_MIN else 50 if sounds_like(want, n) else 0  # last: the name as it sounds ("chatgbd")
            if score:
                score += 5 if a.get("kind") == "desktop" else 0     # a real .exe over a Store listing of the same app
                score += 3 if a.get("running") else 0
                score -= 10 if "(x86)" in a["name"] or " ise" in n else 0
            if score > best_score:
                best, best_score = a, score
        if best is None and q not in ALIASES:  # a typo of a well-known name ("notpad": Windows' is "Windows Notepad", too far for the ratio)
            typo = difflib.get_close_matches(q, list(ALIASES), n=1, cutoff=TYPO_MIN)
            if typo:
                return await self.find(typo[0], scored)
        return (best, best_score) if scored else best


FILLER_WORDS = {"a", "an", "the", "my", "me", "for", "to", "of", "and", "or", "in", "on", "at", "it", "this", "that", "up", "with",
                "please", "now", "app", "so", "is", "be", "you", "i", "uh", "um", "okay", "ok"}


def apps_near(text, items):
    """The installed apps the words come close to (Monday.jev_context, for Jev): a 1-3-word span of them is an app's name or one of its
    words, or difflib finds the two 0.8 alike. difflib's own bounds go first, as its get_close_matches does (a length check, then
    quick_ratio): a ratio for every span and app held Core's event loop 0.5-2.3 s for a spoken sentence, 38 s for a pasted brief (2026-10-24)."""
    words = _norm(text).split()
    spans = {" ".join(words[i:i + n]) for n in (1, 2, 3) for i in range(len(words) - n + 1)} - FILLER_WORDS
    near, sm = [], difflib.SequenceMatcher()
    for a in items or []:
        n = _norm(a["name"])
        own = set(n.split())
        sm.set_seq2(n)
        for s in spans:
            if s == n or len(s) > 3 and s in own:
                near.append(a["name"])
                break
            if len(s) > 3 and 3 * min(len(s), len(n)) >= 2 * max(len(s), len(n)):  # (difflib's real_quick_ratio of 0.8)
                sm.set_seq1(s)
                if sm.quick_ratio() >= 0.8 and sm.ratio() >= 0.8:
                    near.append(a["name"])
                    break
    return near


def exe_of(app):
    """C:\\...\\chrome.exe for a desktop app entry (from its launch_path), else None."""
    lp = (app or {}).get("launch_path") or ""
    m = re.match(r'^"([^"]+\.exe)"|^(\S+?\.exe)\b|^(.+?\.exe)(?:\s|$)', os.path.expandvars(lp), re.I)
    return next((g for g in m.groups() if g), None) if m else None


def launch(app, args=None):
    """Start an app the way Explorer does (ShellExecute). Measured: 0.6 s to a Calculator window, where the driver's
    launch_app took 1.9-7 s waiting for its own pid capture. Desktop apps keep their shortcut's arguments."""
    lp = os.path.expandvars(app.get("launch_path") or "")
    extra = " ".join(f'"{a}"' if " " in a and not a.startswith('"') else a for a in (args or []))
    exe = exe_of(app)
    try:
        if exe:
            rest = lp[lp.lower().index(exe.lower()) + len(exe):].lstrip('"').strip() if exe.lower() in lp.lower() else ""
            os.startfile(exe, arguments=f"{rest} {extra}".strip())
        elif lp.lower().startswith("shell:recyclebin") or lp.lower().endswith(".msc"):
            os.startfile(lp)
        elif lp.lower().startswith("shell:appsfolder"):
            os.startfile(lp, arguments=extra) if extra else os.startfile(lp)
        elif app.get("bundle_id"):
            os.startfile(f"shell:appsFolder\\{app['bundle_id']}" + ("" if "!" in app["bundle_id"] else "!App"))
        else:
            raise ComputerError(f"I don't know how to start {app.get('name')}.")
    except OSError as e:  # a failed step with a recovery (executor._recover), never a crash read out as "FileNotFoundError: [WinError 2]…"
        raise ComputerError(f"Windows couldn't start {app.get('name')}: {(e.strerror or str(e)).rstrip('.')}.") from e


# -- screen: grab + OCR ------------------------------------------------------------------------------------------------
def grab(rect=None):
    from PIL import ImageGrab
    return ImageGrab.grab(bbox=rect, all_screens=True)


_ocr_engine = None


async def ocr(img):
    """Windows' built-in OCR: [{"text", "x", "y", "w", "h"}] per line, in image pixels. Local; nothing leaves the PC."""
    global _ocr_engine
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter
    if _ocr_engine is None:
        _ocr_engine = OcrEngine.try_create_from_user_profile_languages()
        if _ocr_engine is None:
            raise ComputerError("Windows OCR has no language installed for this user.")
    img = img.convert("RGBA")
    scale = 1.0
    limit = OcrEngine.max_image_dimension
    if max(img.size) > limit:
        scale = limit / max(img.size)
        img = img.resize((int(img.width * scale), int(img.height * scale)))
    w = DataWriter()
    w.write_bytes(img.tobytes("raw", "BGRA"))
    bmp = SoftwareBitmap.create_copy_from_buffer(w.detach_buffer(), BitmapPixelFormat.BGRA8, img.width, img.height)
    res = await _ocr_engine.recognize_async(bmp)
    lines = []
    for ln in res.lines:
        words = list(ln.words)
        if not words:
            continue
        xs = [wd.bounding_rect.x for wd in words]
        ys = [wd.bounding_rect.y for wd in words]
        x2 = [wd.bounding_rect.x + wd.bounding_rect.width for wd in words]
        y2 = [wd.bounding_rect.y + wd.bounding_rect.height for wd in words]
        lines.append({"text": ln.text, "x": min(xs) / scale, "y": min(ys) / scale, "w": (max(x2) - min(xs)) / scale,
                      "h": (max(y2) - min(ys)) / scale,
                      "words": [{"text": wd.text, "x": wd.bounding_rect.x / scale, "y": wd.bounding_rect.y / scale,
                                 "w": wd.bounding_rect.width / scale, "h": wd.bounding_rect.height / scale} for wd in words]})
    return sorted(lines, key=lambda l: (round(l["y"] / 12), l["x"]))


def find_text(lines, label):
    """The OCR box that best matches a label ("login" also finds "Log in"): exact line, then word run, then fuzzy."""
    want = _norm(label).replace(" ", "")
    if not want:
        return None
    best, best_score = None, 0.0
    for ln in lines:
        words = ln["words"]
        for i in range(len(words)):
            for j in range(i, min(i + 5, len(words))):
                run = words[i:j + 1]
                got = re.sub(r"[^\w]", "", "".join(w["text"] for w in run).lower())
                if not got:
                    continue
                score = 1.0 if got == want else difflib.SequenceMatcher(None, want, got).ratio()
                if score > best_score:
                    x, y = run[0]["x"], min(w["y"] for w in run)
                    best, best_score = {"text": " ".join(w["text"] for w in run), "x": x, "y": y,
                                        "w": run[-1]["x"] + run[-1]["w"] - x, "h": max(w["y"] + w["h"] for w in run) - y}, score
    return best if best_score >= 0.84 else None


# -- the web ----------------------------------------------------------------------------------------------------------
def country():
    """The country set in Windows ("IN"), or ""."""
    name = ctypes.create_unicode_buffer(16)
    return name.value if WIN and ctypes.windll.kernel32.GetUserDefaultGeoName(name, 16) else ""


def _amazon():
    """Amazon's shop for the country set in Windows (2026-12-29: "search Amazon" went to the American one)."""
    return "https://www.amazon." + {"IN": "in", "GB": "co.uk", "DE": "de", "FR": "fr", "IT": "it", "ES": "es", "CA": "ca", "JP": "co.jp", "AU": "com.au", "AE": "ae"}.get(country(), "com")


SITES = {"youtube": "https://www.youtube.com", "google": "https://www.google.com", "gmail": "https://mail.google.com",
         "github": "https://github.com", "stackoverflow": "https://stackoverflow.com", "stack overflow": "https://stackoverflow.com",
         "wikipedia": "https://www.wikipedia.org", "amazon": _amazon(), "reddit": "https://www.reddit.com",
         "twitter": "https://x.com", "x": "https://x.com", "linkedin": "https://www.linkedin.com", "facebook": "https://www.facebook.com",
         "instagram": "https://www.instagram.com", "netflix": "https://www.netflix.com", "maps": "https://maps.google.com",
         "google maps": "https://maps.google.com", "drive": "https://drive.google.com", "google drive": "https://drive.google.com",
         "npm": "https://www.npmjs.com", "pypi": "https://pypi.org", "bing": "https://www.bing.com", "duckduckgo": "https://duckduckgo.com",
         "whatsapp web": "https://web.whatsapp.com", "chatgpt": "https://chatgpt.com", "claude": "https://claude.ai",
         "gemini": "https://gemini.google.com", "news": "https://news.google.com", "spotify": "https://open.spotify.com",
         "youtube history": "https://www.youtube.com/feed/history", "youtube subscriptions": "https://www.youtube.com/feed/subscriptions", "youtube playlists": "https://www.youtube.com/feed/playlists",
         "youtube watch later": "https://www.youtube.com/playlist?list=WL", "youtube liked videos": "https://www.youtube.com/playlist?list=LL", "youtube shorts": "https://www.youtube.com/shorts",
         # (2026-12-29: "open Flipkart" offered a web search for the word, "open Google Sheets" too; each address was looked up that day)
         **{f"google {x}": f"https://{x}.google.com" for x in ("docs", "sheets", "slides", "calendar", "keep", "meet", "photos", "translate", "classroom", "forms", "news", "play", "scholar", "trends", "contacts")},
         "docs": "https://docs.google.com", "google play store": "https://play.google.com", "play store": "https://play.google.com", "google flights": "https://www.google.com/travel/flights", "google colab": "https://colab.research.google.com",
         "google cloud": "https://console.cloud.google.com", "firebase": "https://console.firebase.google.com", "onedrive": "https://onedrive.live.com", "outlook": "https://outlook.live.com", "copilot": "https://copilot.microsoft.com",
         "canva": "https://www.canva.com", "figma": "https://www.figma.com", "notion": "https://www.notion.so", "trello": "https://trello.com", "slack": "https://slack.com", "zoom": "https://zoom.us", "discord": "https://discord.com/app",
         "telegram web": "https://web.telegram.org", "pinterest": "https://www.pinterest.com", "quora": "https://www.quora.com", "twitch": "https://www.twitch.tv", "soundcloud": "https://soundcloud.com", "imdb": "https://www.imdb.com",
         "prime video": "https://www.primevideo.com", "hotstar": "https://www.hotstar.com", "flipkart": "https://www.flipkart.com", "myntra": "https://www.myntra.com", "ajio": "https://www.ajio.com", "meesho": "https://www.meesho.com",
         "ebay": "https://www.ebay.com", "blinkit": "https://blinkit.com", "zepto": "https://www.zepto.com", "swiggy": "https://www.swiggy.com", "zomato": "https://www.zomato.com", "irctc": "https://www.irctc.co.in",
         "makemytrip": "https://www.makemytrip.com", "bookmyshow": "https://in.bookmyshow.com", "paytm": "https://paytm.com", "phonepe": "https://www.phonepe.com", "uber": "https://www.uber.com", "ola": "https://www.olacabs.com",
         "digilocker": "https://www.digilocker.gov.in", "umang": "https://web.umang.gov.in", "perplexity": "https://www.perplexity.ai", "grok": "https://grok.com", "deepseek": "https://chat.deepseek.com",
         "hacker news": "https://news.ycombinator.com", "times of india": "https://timesofindia.indiatimes.com", "ndtv": "https://www.ndtv.com", "cricbuzz": "https://www.cricbuzz.com", "espncricinfo": "https://www.espncricinfo.com",
         "vercel": "https://vercel.com", "netlify": "https://app.netlify.com", "supabase": "https://supabase.com", "render": "https://render.com", "hugging face": "https://huggingface.co", "docker hub": "https://hub.docker.com",
         "kaggle": "https://www.kaggle.com", "leetcode": "https://leetcode.com", "geeksforgeeks": "https://www.geeksforgeeks.org", "w3schools": "https://www.w3schools.com", "udemy": "https://www.udemy.com",
         # (the owner's own pages there: "open my orders on Amazon" looked for an app of that name; each leads to its sign-in and back)
         "gmail compose": "https://mail.google.com/mail/?view=cm&fs=1", "amazon orders": _amazon() + "/gp/your-account/order-history", "amazon cart": _amazon() + "/gp/cart/view.html", "amazon wishlist": _amazon() + "/hz/wishlist/ls", "flipkart orders": "https://www.flipkart.com/account/orders",
         "myntra orders": "https://www.myntra.com/my/orders", "myntra cart": "https://www.myntra.com/checkout/cart", "linkedin messages": "https://www.linkedin.com/messaging/", "linkedin jobs": "https://www.linkedin.com/jobs/",
         "instagram messages": "https://www.instagram.com/direct/inbox/", "github notifications": "https://github.com/notifications", "github pull requests": "https://github.com/pulls", "netflix list": "https://www.netflix.com/browse/my-list",
         "coursera": "https://www.coursera.org", "duolingo": "https://www.duolingo.com", "yahoo": "https://www.yahoo.com"}
SEARCH = {None: "https://www.google.com/search?q={}", "gmail": "https://mail.google.com/mail/u/0/#search/{}", **dict.fromkeys(("drive", "google drive"), "https://drive.google.com/drive/search?q={}"), "google": "https://www.google.com/search?q={}",
          "youtube": "https://www.youtube.com/results?search_query={}", "bing": "https://www.bing.com/search?q={}",
          "duckduckgo": "https://duckduckgo.com/?q={}", "github": "https://github.com/search?q={}",
          "stackoverflow": "https://stackoverflow.com/search?q={}", "stack overflow": "https://stackoverflow.com/search?q={}",
          "wikipedia": "https://en.wikipedia.org/w/index.php?search={}", "amazon": SITES["amazon"] + "/s?k={}",
          "reddit": "https://www.reddit.com/search/?q={}", "npm": "https://www.npmjs.com/search?q={}", "pypi": "https://pypi.org/search/?q={}",
          "maps": "https://www.google.com/maps/search/{}", "google maps": "https://www.google.com/maps/search/{}",
          "images": "https://www.google.com/search?tbm=isch&q={}", "google images": "https://www.google.com/search?tbm=isch&q={}",
          "bing images": "https://www.bing.com/images/search?q={}",
          "news": "https://news.google.com/search?q={}", "google news": "https://news.google.com/search?q={}",
          "twitter": "https://x.com/search?q={}", "x": "https://x.com/search?q={}", "linkedin": "https://www.linkedin.com/search/results/all/?keywords={}",
          "spotify": "https://open.spotify.com/search/{}",
          "flipkart": "https://www.flipkart.com/search?q={}", "myntra": "https://www.myntra.com/{}", "ajio": "https://www.ajio.com/search/?text={}", "meesho": "https://www.meesho.com/search?q={}", "ebay": "https://www.ebay.com/sch/i.html?_nkw={}",
          "blinkit": "https://blinkit.com/s/?q={}", "swiggy": "https://www.swiggy.com/search?query={}", "pinterest": "https://www.pinterest.com/search/pins/?q={}", "quora": "https://www.quora.com/search?q={}",
          "udemy": "https://www.udemy.com/courses/search/?q={}", "coursera": "https://www.coursera.org/search?query={}", "kaggle": "https://www.kaggle.com/search?q={}", "hugging face": "https://huggingface.co/models?search={}",
          "docker hub": "https://hub.docker.com/search?q={}", "google scholar": "https://scholar.google.com/scholar?q={}", **dict.fromkeys(("google play", "play store"), "https://play.google.com/store/search?q={}"), "imdb": "https://www.imdb.com/find/?q={}",
          "netflix": "https://www.netflix.com/search?q={}", "prime video": "https://www.primevideo.com/search?phrase={}", "twitch": "https://www.twitch.tv/search?term={}", "soundcloud": "https://soundcloud.com/search?q={}",
          "times of india": "https://timesofindia.indiatimes.com/topic/{}"}
# -- browsers: what Windows registers, never a list kept here (docs/adr/0035; the owner, 2026-11-13: "it should know automatically what
#    are the browsers … from the Windows") ------------------------------------------------------------------------------------------------
BROWSERS_TTL_S = 60.0  # the registrations are read again after this long: a browser installed while Monday runs is known within a minute
_browsers_read = (0.0, [])
_NOT_A_NAME = {"browser", "web", "internet", "stable", "beta", "dev", "canary"}


def browsers():
    """The web browsers Windows has registered: the Start Menu Internet clients (per user, then per machine) that open web addresses (an
    https or http URL association), each {"key", "name", "exe", "progids", "words"}. `words` are what it is called by: its name, its
    name's last word ("chrome", "edge"), its program's stem ("msedge", "brave"), its key's first word ("comet")."""
    global _browsers_read
    at, found = _browsers_read
    if not found or time.monotonic() - at > BROWSERS_TTL_S:
        found = _registered_browsers() if WIN else []
        _browsers_read = (time.monotonic(), found)
    return found


def _registered_browsers(winreg=None):
    if winreg is None:
        import winreg
    out = []
    for hive, path in ((winreg.HKEY_CURRENT_USER, r"Software\Clients\StartMenuInternet"),
                       (winreg.HKEY_LOCAL_MACHINE, r"Software\Clients\StartMenuInternet"),
                       (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Clients\StartMenuInternet")):
        try:
            root = winreg.OpenKey(hive, path)
        except OSError:
            continue
        with root:
            i = 0
            while True:
                try:
                    key = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                b = _browser_of(winreg, root, key)
                if b and all(x["exe"].lower() != b["exe"].lower() for x in out):
                    out.append(b)
    return out


def _browser_of(winreg, root, key):
    """One Start Menu Internet client as a browser, or None: no program on disk, or no web addresses (Internet Explorer on Windows 11)."""
    def value(sub="", name=""):
        try:
            with winreg.OpenKey(root, key + ("\\" + sub if sub else "")) as k:
                return winreg.QueryValueEx(k, name)[0]
        except OSError:
            return None
    m = re.match(r'\s*"([^"]+)"|\s*(\S+)', value(r"shell\open\command") or "")
    exe = os.path.expandvars(m.group(1) or m.group(2)) if m else ""
    progids = [x for x in (value(r"Capabilities\URLAssociations", u) for u in ("https", "http")) if x]
    if not exe or not os.path.isfile(exe) or not progids:
        return None
    name = value() or value("Capabilities", "ApplicationName") or Path(exe).stem
    said = _norm(name)
    words = {said, said.split()[-1] if said else "", Path(exe).stem.lower(), _norm(key.split(".")[0])}
    return {"key": key, "name": name, "exe": exe, "progids": progids, "words": sorted(w for w in words if len(w) > 2 and w not in _NOT_A_NAME)}


def browser_named(word):
    """The registered browser a word names ("brave", "edge", "google chrome", "comet", "my brave browser"), else None."""
    w = re.sub(r"\s+(?:browser|window)s?$", "", _norm(word))
    return next((b for b in browsers() if w and w in b["words"]), None)


def browser_of_process(exe_name):
    """The registered browser whose program this is ("brave.exe"), else None."""
    n = (exe_name or "").lower()
    return next((b for b in browsers() if Path(b["exe"]).name.lower() == n), None)


def browser_info(name):
    """{"name", "exe", "version"} of a browser as Windows registers it: exe None when it isn't registered; the version from the
    version-named folder beside its program (Chromium's layout; None for a browser that keeps none)."""
    b = browser_named(name)
    if not b:
        return {"name": _norm(name), "exe": None, "version": None}
    try:
        vers = [d.name for d in Path(b["exe"]).parent.iterdir() if d.is_dir() and re.fullmatch(r"\d+(?:\.\d+){1,3}", d.name)]
    except OSError:
        vers = []
    return {"name": _norm(b["name"]), "exe": b["exe"], "version": max(vers, key=lambda v: tuple(map(int, v.split(".")))) if vers else None}
_URLISH = re.compile(r"^(?:https?://|www\.)\S+$|^[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|io|dev|ai|app|co|in|edu|gov|me|tv|gg|uk|us)(?:/\S*)?$", re.I)


def url_for(target):
    t = target.strip().strip("\"'")
    if _URLISH.match(t):
        return t if t.lower().startswith("http") else "https://" + t
    return SITES.get(_norm(t))


def site_near(name):
    """The website a slip in its name means ("gmial", "instgram"), or None: only ever asked about, never opened by itself (2026-12-29: "isn't installed" was all that was said)."""
    n = _norm(name)
    got = difflib.get_close_matches(n, [s for s in SITES if len(s) > 4 and " " not in s], n=1, cutoff=0.8) if len(n) > 4 else []
    return SITES[got[0]] if got and got[0][0] == n[0] else None


# pages inside a site: Monday's own words for them, and never an app to be asked about
_SITE_PAGE = re.compile(r"(?:youtube|gmail|amazon|flipkart|myntra|linkedin|instagram|github|netflix)\s+\S.*|\S+\s+web")


def app_name(target):
    """The app a plain "open X" names, or None when X is an address, a folder, a path or a file, or names nothing: what Monday._installed
    looks for among the installed apps before anything runs (the owner, 2026-10-26: "first check that I have installed that application")."""
    t = (target or "").strip().strip("\"'")
    if places.win_page(t) or _norm(t) in SITES and _SITE_PAGE.fullmatch(_norm(t)):  # ("bluetooth settings", "gmail compose": the owner would have been told they aren't installed, 2026-12-30)
        return None
    if not t or _URLISH.match(t) or special_folder(t) or re.search(r"[\\/]|\.\w{2,4}$", t) or not (set(_norm(t).split()) - FILLER_WORDS):
        return None
    return t


def site_word(url):
    host = urllib.parse.urlsplit(url).hostname or ""
    parts = [p for p in host.split(".") if p not in ("www", "com", "org", "net", "io", "co", "in", "uk", "mail", "open", "news")]
    return (parts[0] if parts else host).lower()


def titled(word, title):
    """Does a window's title name this site ("researchengine" in "Research Engine · Live Intelligence"; 2026-12-20, its space was read as another name)?"""
    return bool(word) and word in re.sub(r"[\W_]+", "", title.lower())


def default_browser_name():
    """The browser Windows opens web addresses in (the user's https choice), by its registered name ("google chrome"), else None."""
    if not WIN:
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice") as k:
            prog = winreg.QueryValueEx(k, "ProgId")[0].lower()
    except OSError:
        return None
    b = next((b for b in browsers() if prog in (x.lower() for x in b["progids"])), None)
    return _norm(b["name"]) if b else None


TAB_WAIT_S = 2.0  # a tab picked: its window's title shows it within this


def _title_starts(window_title, tab_name):
    """Is this the tab a window's title names? (A browser, Notepad, Terminal and Explorer name their window after the tab in front:
    "YouTube - Brave", "notes.txt - Notepad"; a tab's own name may carry Chromium's "… - Memory usage - 53.9 MB", 2026-11-15.)"""
    a, b = " ".join((window_title or "").lower().split()), " ".join((tab_name or "").lower().split())
    if not a or not b:
        return False
    page = a.rsplit(" - ", 1)[0] if " - " in a else ""  # the window's title without its app's name
    return a.startswith(b[:30]) or (len(page) >= 3 and b.startswith(page[:30]))


def _tab_keys(which):
    """A browser's own keys for a tab by position, when its tab strip can't be read: Ctrl+1…8, Ctrl+9 the last, Ctrl+(Shift+)Tab;
    None for a tab asked for by its title."""
    if which in ("next", "previous"):
        return ["ctrl", "tab"] if which == "next" else ["ctrl", "shift", "tab"]
    if isinstance(which, int) and which:
        return ["ctrl", str(min(which, 8))] if which > 0 else ["ctrl", "9"]
    return None


# -- folders ----------------------------------------------------------------------------------------------------------
_DRIVE = re.compile(r"(?:(?:local\s+)?disk|drive)\s+(?P<a>[c-z])|(?P<b>[c-z])\s+(?:drive|disk)", re.I)
_STICK = re.compile(r"(?:usb(?:\s+(?:drive|stick|disk))?|(?:pen|thumb|flash)\s?drive|memory\s+(?:stick|card)|sd\s+card)", re.I)


def _stick():
    """The USB drive or card that is plugged in, or None."""
    return next((f"{x}:\\" for x in "DEFGHIJKLMNOPQRSTUVWXYZ" if ctypes.windll.kernel32.GetDriveTypeW(f"{x}:\\") == 2 and Path(f"{x}:\\").exists()), None)


def special_folder(target):
    t = _norm(target)
    if m := _DRIVE.fullmatch(t):  # "open my C drive" (2026-12-30: an app of that name was looked for)
        d = f"{(m['a'] or m['b']).upper()}:\\"
        return d if Path(d).exists() else None
    if _STICK.fullmatch(t):
        return _stick()
    t = "pictures" if t == "photos folder" else re.sub(r"\s+(?:folder|directory|dir)$", "", t)  # ("photos" alone is Windows' Photos app)
    home = Path.home()
    known = {"downloads": home / "Downloads", "download": home / "Downloads", "documents": home / "Documents",
             "desktop": home / "Desktop", "pictures": home / "Pictures", "music": home / "Music",
             "videos": home / "Videos", "home": home, "user folder": home}
    if t in known:
        p = known[t]
        onedrive = home / "OneDrive" / p.name  # Desktop/Documents/Pictures often live under OneDrive
        return str(onedrive if not p.exists() and onedrive.exists() else p)
    if t in ("screenshots", "camera roll"):  # (Windows knows where they are, whatever the folder is called)
        from . import files
        p = files.known_folder(t)
        return str(p) if p and p.is_dir() else None
    raw = os.path.expandvars(os.path.expanduser(target.strip().strip("\"'")))
    if re.match(r"^[a-z]:[\\/]|^\\\\", raw, re.I) and Path(raw).exists():
        return raw
    return None


# -- Computer: every action the executor or a model may ask for ------------------------------------------------------------
SAVE_DIALOG = re.compile(r"^\s*save(?:\s+(?:as|file\s+as|a\s+copy))?\s*$", re.I)


BRIGHT_STEP, BRIGHT_MIN = 20, 10     # percent: one "brighter", and as dark as "darker" goes (0 can be black)


def _screen_light():
    """(read, set) of the brightness of this laptop's own screen, from Windows' monitor classes (0.1 s); read() is None when Windows has no such screen."""
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()  # (kept by the pool's thread: the objects below live on it)
    wmi = win32com.client.GetObject(r"winmgmts:\\.\root\WMI")

    def read():
        try:
            return next((int(m.CurrentBrightness) for m in wmi.InstancesOf("WmiMonitorBrightness") if m.Active), None)
        except pythoncom.com_error:  # (only monitors on a cable: "not supported")
            return None

    def put(n):
        for m in wmi.InstancesOf("WmiMonitorBrightnessMethods"):
            if m.Active:
                got = m.Methods_("WmiSetBrightness").InParameters.SpawnInstance_()  # (its two arguments by name: their order isn't promised)
                got.Properties_("Timeout").Value, got.Properties_("Brightness").Value = 1, n
                m.ExecMethod_("WmiSetBrightness", got)
    return read, put


# (was|allowed|now; WinRT from Windows' own PowerShell: no Python package for it is installed here)
RADIO_PS = r"""$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$as = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Get-Now($op, $type) { $t = $as.MakeGenericMethod($type).Invoke($null, @($op)); if (-not $t.Wait(8000)) { throw 'Windows did not answer' }; $t.Result }
[void][Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime]
$r = Get-Now ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]]) | Where-Object { "$($_.Kind)" -eq 'KIND' } | Select-Object -First 1
if (-not $r) { 'none|none|none'; exit 0 }
$was = "$($r.State)"; $how = 'Allowed'
if ('WANT' -and $was -ne 'WANT') { $how = "$(Get-Now ($r.SetStateAsync('WANT')) ([Windows.Devices.Radios.RadioAccessStatus]))"; Start-Sleep -Milliseconds 700 }
"$was|$how|$($r.State)"
"""


class Computer:
    look = None  # Jev's look at a window for what find() can't name or read (core/jev.py locate), set by Monday
    mine = None  # Monday's own Chrome's test for a window (chrome.Chrome.mine), set by Monday: never "the owner's browser"
    may_look = staticmethod(lambda: True)  # the owner's switch "Look at my screen" (can_look), set by Monday: off, capture() takes no picture

    def __init__(self, own_name=lambda: "Monday"):
        self.driver = Driver()
        self.apps = Apps(self.driver)
        self.hands = asyncio.Lock()   # one pair of hands: two plans must not type into each other's windows
        self.own_name = own_name

    # -- windows ---------------------------------------------------------------------------------------------------
    def is_own(self, w):
        """Monday's own pages and console are never the window a command is about."""
        name = re.escape(self.own_name())
        return (bool(re.match(rf"^(?:\(\d+\)\s+)?{name}(?:\s+[·-]\s+.*)?\s+-\s+\S", w.title)) or "python -m core" in w.title
                or (w.title == self.own_name() and (getattr(w, "process", "") or "").lower() in ("pythonw.exe", "python.exe", "monday.exe")))  # the desktop app's own windows

    def front(self):
        """The window the owner is using: the one in front (or the one its dialog belongs to); with Monday's own in front, the top one that isn't
        kept always on top (2026-12-23: a video in a corner took "close this" and "press Enter")."""
        mine = [w for w in windows() if not self.is_own(w)]
        mine = [w for w in mine if user32.MonitorFromWindow(w.hwnd, 0)] or mine  # (Monday's own Chrome waits left of every screen: never the one meant, 2026-12-25)
        if not mine:
            return None
        now = user32.GetAncestor(user32.GetForegroundWindow(), 3)
        return next((w for w in mine if w.hwnd == now), None) or next((w for w in mine if not user32.GetWindowLongW(w.hwnd, -20) & 0x8), mine[0])  # WS_EX_TOPMOST

    def bring_back(self, hwnd):
        """The window a step was approved for, in front again. False when it is gone, or Windows won't let it come."""
        return any(w.hwnd == hwnd for w in windows()) and (in_front(hwnd) or activate(hwnd))

    def windows_for(self, target, app=None):
        """Top-level windows of an app: by its program (.exe or Store package), else by a title that names the app, not one that mentions it
        (names_app). A title that mentions it is enough only where the program can't tell: a Store app's window run by Windows' own host, or a
        program from the app's own folder (Discord's shortcut starts Update.exe)."""
        name = (app or {}).get("name") or target
        path = (exe_of(app) or "").lower()
        exe = Path(path).name if path else PROCESS_HINTS.get(_norm(name))
        words = [w for w in _norm(name).split() if len(w) > 2 and w not in ("windows", "microsoft")]
        fam = ((app or {}).get("bundle_id") or "").lower() if (app or {}).get("kind") == "uwp" else ""

        def its(w):
            if (exe and w.process.lower() == exe) or (fam and family(w.pid) == fam):
                return True
            if not words or not all(x in w.title.lower() for x in words):
                return False
            if not (exe or fam):  # (no program known: a web app, Control Panel, a name with no entry)
                return names_app(w.title, name, loose=True)
            if w.process.lower() == "applicationframehost.exe" or (path and _program(w.pid, w.hwnd).startswith(os.path.dirname(path) + "\\")):
                return True
            another = bool(family(w.pid)) if fam else not path  # (another Store app's window; or a program known by name: Notepad's is notepad.exe)
            return not another and names_app(w.title, name)
        return [w for w in windows() if not self.is_own(w) and its(w)]

    def windows_named(self, words, worked=()):
        """The open windows whose app the words name anywhere ("open chrome and write … to the notepad too"): one per app, one of `worked` (window
        ids, the last first) before the one used last. By the program's own name or the app's name at the end of its title, so no list of apps is needed."""
        out = {}
        for w in sorted(windows(), key=lambda w: worked.index(w.hwnd) if w.hwnd in worked else len(worked)):
            names = (Path(w.process or "").stem.lower(), re.split(r"\s[-–—]\s", w.title)[-1].strip().lower())
            name = next((n for n in names if len(n) > 2 and re.search(rf"(?<!\w){re.escape(n)}(?!\w)", words.lower())), None)
            if name and not self.is_own(w):
                out.setdefault(name, w)
        return list(out.values())

    def browser_windows(self, name=None):
        """Open browser windows, the one used last first (Windows' z-order): any registered browser's, or only the named one's; never
        Monday's own Chrome (docs/adr/0035)."""
        b = browser_named(name) if name else None
        if name and not b:
            return []
        exes = {Path(x["exe"]).name.lower() for x in ([b] if b else browsers())}
        return [w for w in windows() if (w.process or "").lower() in exes and not self.is_own(w) and not (self.mine and self.mine(w))]

    def browser_in_use(self):
        """The browser the owner uses now, by its registered name: its window in front, else the open one used last; None when none is
        open (then Windows' default is the one: default_browser_name)."""
        w = next(iter(self.browser_windows()), None)
        b = browser_of_process(w.process) if w else None
        return _norm(b["name"]) if b else None

    async def tabs(self, w):
        """The window's tabs as UI Automation lists them (a browser's tab strip, Notepad's, Terminal's, File Explorer's), in order:
        [{"name", "token", "selected"}]; [] when none show (a video in full screen hides a browser's strip) or the window can't be read."""
        try:
            st = await self.driver.call("get_window_state", {"pid": w.pid, "window_id": w.hwnd, "include_screenshot": False})
        except ComputerError:
            return []
        groups = {}  # TabItems by depth, in the tree's order: the window's own strip is one group, a bubble's or a page's tabs others
        for e in st.get("elements") or []:
            if e.get("role") == "TabItem" and e.get("element_token"):
                groups.setdefault(e.get("depth"), []).append(e)
        # the strip is the group whose tab in front is the one the window's title names (live, the owner's Brave, 2026-11-15: its "Translate
        # this page?" bubble added "Russian" and "English" TabItems; in full screen they were all there was): else no strip is read
        named = lambda e: _title_starts(w.title, e.get("name") or e.get("label") or "")  # noqa: E731
        strip = next((g for g in groups.values() if any(e.get("selected") and named(e) for e in g)), None) or \
            next((g for g in groups.values() if any(named(e) for e in g)), None) or []
        return [{"name": (e.get("name") or e.get("label") or "").strip(), "token": e["element_token"], "selected": bool(e.get("selected"))}
                for e in strip]

    async def select_tab(self, w, which, name=None):
        """Bring one of this window's tabs to the front (docs/adr/0035): `which` a position (1 the first, -1 the last), "next" or
        "previous", or words of its title. UI Automation reads the tabs and which one is in front; the window comes forward and Ctrl+Tab
        (Ctrl+Shift+Tab) steps to it, the same keys in every browser, Notepad, Terminal and File Explorer (measured 2026-11-13: an element
        click on a tab took 6-11 s); UI Automation then shows the tab selected. By the browser's own keys when no tab strip shows (said
        as such), never by a guess at a title."""
        b = browser_of_process(w.process)
        name = name or (b["name"] if b else Path(w.process or "app").stem.title())
        tabs = await self.tabs(w)
        if not tabs:
            keys = _tab_keys(which) if b else None
            if not keys:
                return failed(f"I can't see {name}'s tabs right now (a video in full screen hides them)" +
                              (f", so I can't find “{which}”." if isinstance(which, str) and which not in ("next", "previous") else "."), window=w.view())
            r = await self.keys(keys, w=w)
            return {**r, "text": f"{name} shows no tab strip (full screen?), so I pressed {'+'.join(k.title() for k in keys)} in it.", "verified": None}
        n = len(tabs)
        now = next((i for i, t in enumerate(tabs) if t["selected"]), None)
        if now is None:
            now = next((i for i, t in enumerate(tabs) if _title_starts(w.title, t["name"])), None)
        if which in ("next", "previous"):
            i = ((now if now is not None else 0) + (1 if which == "next" else -1)) % n
        elif isinstance(which, int):
            if not which or abs(which) > n:
                return failed(f"{name} has {n} tab{'' if n == 1 else 's'} open, so there's no tab {which}.", window=w.view())
            i = which - 1 if which > 0 else n + which
        else:
            want = set(_norm(which).split()) - FILLER_WORDS - {"tab"}
            score = [len(want & set(_norm(t["name"]).split())) for t in tabs]
            if not want or not max(score):
                return failed(f"No tab in {name} matches “{which}”. Its tabs: " + "; ".join(t["name"][:40] for t in tabs[:8]) + ".", window=w.view())
            i = score.index(max(score))
        t = tabs[i]
        if not activate(w.hwnd):
            return failed(f"Windows didn't let me bring {name} forward, so I didn't switch its tab.", window=w.view())
        if now is not None and i != now:
            ahead, back = (i - now) % n, (now - i) % n
            for _ in range(ahead if ahead <= back else back):
                press(["ctrl", "tab"] if ahead <= back else ["ctrl", "shift", "tab"])
        elif now is None:  # which tab is in front can't be read: the tab's own element (slower)
            try:
                await self.driver.call("click", {"pid": w.pid, "element_token": t["token"]})
            except ComputerError as e:
                return failed(f"{name} didn't let me pick its tab “{t['name']}”: {e}", window=w.view())
        end = time.monotonic() + TAB_WAIT_S
        while True:
            seen = next((x for x in windows() if x.hwnd == w.hwnd), None)
            strip = await self.tabs(w)
            shown = bool(seen) and _title_starts(seen.title, t["name"])  # (the window's title lags UI Automation's selection by a moment)
            if (len(strip) == n and strip[i]["selected"]) or shown:
                page = seen.title[:-len(f" - {b['name']}")] if shown and b and seen.title.endswith(f" - {b['name']}") else t["name"]  # (not
                # Chromium's "… - Memory usage - 18 MB" a tab's own name may carry, 2026-11-13; live: a lagging title named the tab left)
                return done(f"Switched {name} to tab {i + 1} of {n}: {page}." if i != now else f"{name} is on tab {i + 1} of {n}: {page}.",
                            verified=True, window=(seen or w).view(), tab=page)
            if time.monotonic() > end:
                return done(f"I moved {name} toward its tab “{t['name']}”, but it doesn't show that tab selected.", verified=False,
                            window=(seen or w).view(), tab=t["name"])
            await asyncio.sleep(POLL_S)

    async def _close_others(self, w, side=None):
        """Every tab but the one in front, one after the other from the end, each seen gone before the next (a tab further left keeps its place). Pinned ones stay, as in the browser's own
        "Close other tabs". It stops where a page asks something first, or where the number of tabs isn't what it left: the owner is in there too."""
        now = lambda: next((x for x in windows() if x.hwnd == w.hwnd), w)  # noqa: E731
        tabs = await self.tabs(now())
        keep = next((i for i, t in enumerate(tabs, 1) if t["selected"]), None)
        if not keep:
            return failed("I can't see which tab is in front right now (a video in full screen hides them), so I closed none.", window=w.view())
        pinned = [i for i, t in enumerate(tabs, 1) if i != keep and re.search(r"[-–] pinned\b", t["name"], re.I)]  # (more may follow it: the memory a tab uses)
        go = [i for i in range(len(tabs), 0, -1) if i != keep and i not in pinned and (not side or (i > keep) is (side == "right"))]  # ("the tabs on the right")
        if not go:
            return done((f"There is no tab to close on the {side}" if side else "There is no other tab to close") + (", only pinned ones." if pinned else "."), verified=True, window=w.view())
        for shut, i in enumerate(go):
            same = len(await self.tabs(now())) == len(tabs) - shut
            r = await self.close_tab(now(), i) if same else {"text": "Then the tabs changed, so I stopped."}
            if r.get("verified") is not True:
                return done(f"I closed {shut} of {len(go)} other tabs. {r['text']}", verified=False, window=w.view())
        await self.select_tab(now(), keep - sum(i < keep for i in go))
        return done(f"Closed the {f'{len(go)} tabs' if len(go) > 1 else 'tab'} on the {side}; “{tabs[keep - 1]['name'][:60]}” stays in front." if side else f"Closed the other {f'{len(go)} tabs' if len(go) > 1 else 'tab'}; “{tabs[keep - 1]['name'][:60]}” stays" + (f", and {len(pinned)} pinned." if pinned else ".") +
                    (" Ctrl+Shift+T brings them back, one at a time." if browser_of_process(w.process) else ""), verified=True, window=w.view())

    async def close_tab(self, w, which):
        """Close the tab the owner named, never another (2026-12-25: "close tab 2" closed the one in front): it comes to the front first, and only once Windows
        shows it there is it closed. By words of its title, one tab alone must have them all. "others": every tab but the one in front."""
        if which in ("others", "right", "left"):
            return await self._close_others(w, None if which == "others" else which)
        if isinstance(which, str) and which not in ("next", "previous"):
            tabs, want = await self.tabs(w), set(_norm(which).split()) - FILLER_WORDS - {"tab"}
            fit = [i for i, t in enumerate(tabs, 1) if want and want <= set(_norm(t["name"]).split())]
            if len(fit) != 1:
                return failed((f"{len(fit)} tabs match “{which}”, so I closed none: " + "; ".join(tabs[i - 1]["name"][:60] for i in fit[:6]) + ". Say more of its title, or its number.") if fit else
                              f"No tab matches “{which}”, so I closed none." + (" The tabs: " + "; ".join(t["name"][:40] for t in tabs[:8]) + "." if tabs else ""), window=w.view())
            which = fit[0]
        got = await self.select_tab(w, which)
        if not got["ok"] or got["verified"] is not True:
            return failed(got["text"] + " So I closed nothing.", window=w.view())
        now = lambda: next((x for x in windows() if x.hwnd == w.hwnd), None)  # noqa: E731  (its title as it is now: by an old one its tabs aren't found, and a closed tab was "still there")
        n = len(await self.tabs(now() or w))
        await self.keys(["ctrl", "shift", "w"] if "windowsterminal" in (w.process or "").lower() else ["ctrl", "w"], w=w)  # (Terminal hands Ctrl+W to the program inside it)
        end, gone = time.monotonic() + TAB_WAIT_S, False
        while not gone and time.monotonic() < end:
            await asyncio.sleep(POLL_S)
            gone = not (cur := now()) or 0 < len(await self.tabs(cur)) < n
        if not gone:
            return done(f"I asked to close the tab “{got['tab']}”, but it is still there: it may be asking you something.", verified=False, window=w.view())
        return done(f"Closed the tab “{got['tab']}”." + (" Ctrl+Shift+T brings it back." if browser_of_process(w.process) else ""), verified=True, window=w.view())

    def window_of(self, seen, max_age=WORKED_IN_S):
        """The window a step of Monday's worked in a moment ago (its result's `window`, stamped `at`), if it is still open, else None:
        what "save it" means once the owner's own app has come to the front (2026-10-16: it pressed Ctrl+Shift+S in the Claude app)."""
        if not seen or time.time() - (seen.get("at") or 0) > max_age:
            return None
        return next((w for w in windows() if w.hwnd == seen.get("hwnd") and w.pid == seen.get("pid")), None)

    async def wait_window(self, pred, timeout=WINDOW_WAIT_S):
        end, since, held = time.monotonic() + timeout, time.time() - 5, {}  # (what was started for this wait began a moment ago; on a busy PC starting it alone took over 2 s)
        try:
            while time.monotonic() < end:
                w = next((w for w in windows() if pred(w)), None)
                if w:
                    return w
                hurry(since, held)
                await asyncio.sleep(0.03)  # (one look at the windows takes 1 ms)
            return None
        finally:
            calm(held)

    # -- open --------------------------------------------------------------------------------------------------------
    async def whatsapp_ready(self, words, to="", what="", start=None):
        """WhatsApp opened by its own link with a message written in it, or for `what`, a file that is on the clipboard now. It sends nothing: whose chat (unless a number was said) and Send are the owner's. `start`: for the check."""
        import winreg
        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "whatsapp"))
        except OSError:
            return failed("WhatsApp isn't installed on this PC, so I couldn't write that message.")
        number = re.sub(r"\D", "", to) if to.strip().startswith("+") else ""
        await asyncio.to_thread(start or os.startfile, "whatsapp://send?" + urllib.parse.urlencode({**({"phone": number} if number else {}), **({"text": words[:2000]} if words else {})}, quote_via=urllib.parse.quote))
        w = await self.wait_window(lambda w: "whatsapp" in (w.process or "").lower())
        if not w:
            return failed(f"I asked WhatsApp to open with your message, but no window of it appeared within {WINDOW_WAIT_S}s. Nothing was sent.")
        activate(w.hwnd)
        if what:
            return done(f"I copied {what} and opened WhatsApp. " + ("There" if number else f"Pick {to or 'the person'} there,") + " press Ctrl+V and then Send: I haven't sent it.", verified=True, window=w.view())
        return done(f"I opened WhatsApp and gave it your message: “{words[:200]}”. " + ("Press Send there" if number else f"Pick {to or 'the person'} there and press Send") + ": I haven't sent it.", verified=True, window=w.view())

    async def open(self, target, app=None, cwd=None):
        """'Chrome', 'youtube', 'github.com', 'downloads', 'C:\\x', 'terminal': URL, folder, installed app or website."""
        t = (target or "").strip()
        if app:
            if url_for(t):
                return await self.open_url(url_for(t), browser=app)
            folder = special_folder(t)
            if folder:
                return await self.open_app(app, args=[folder])
        url = url_for(t) if _URLISH.match(t) else None
        if url:
            return await self.open_url(url)
        folder = special_folder(t)
        if folder:
            return await self.open_path(folder)
        page = places.win_page(t)
        if page:  # one of Windows' own settings pages: no app is called "bluetooth settings" (2026-12-24)
            os.startfile(f"ms-settings:{page[1]}")
            w = await self.wait_window(lambda w: (w.process or "").lower() == PROCESS_HINTS["settings"])
            if not w:
                return failed(f"I asked Windows for its {page[0]} settings, but no Settings window appeared within {WINDOW_WAIT_S}s.")
            activate(w.hwnd)
            return done("Opened Windows' update page and asked Windows to check for updates." if page[1].endswith("-action") else f"Opened Windows' {page[0]} settings.",
                        verified=True, window=w.view())
        if _norm(t) in ALIASES and ALIASES[_norm(t)] == "windows terminal" and cwd:
            return await self.open_app(t, args=["-d", cwd])
        if not (set(_norm(t).split()) - FILLER_WORDS):  # "open for": a half-heard sentence names nothing to open
            return failed(f"I only caught “open {t}”. Open what?")
        if _STICK.fullmatch(_norm(t)) or _DRIVE.fullmatch(_norm(t)):
            return failed("I see no USB drive or card plugged in." if _STICK.fullmatch(_norm(t)) else f"This PC has no {_norm(t)}.")
        found = await self.apps.find(t)
        learned, said = getattr(self, "learn", None), _norm(t)  # core/learn.py: names as the recognizer heard them, from past opens
        if not found and learned and learned.app_alias(said):
            found = await self.apps.find(learned.app_alias(said))
            if not found:
                learned.forget_app(said)
        if found:
            r = await self.open_app(found)
            if learned:
                if r["ok"]:
                    n = _norm(found["name"])
                    learned.opened(said, found["name"], exact=said == n or ALIASES.get(said) == n or n.startswith(said) or said in n.split(),
                                   sounds_like=sounds_like)
                    if learned.app_alias(said):
                        learned.used_app(said)
                elif learned.app_alias(said):
                    learned.forget_app(said)
            return r
        url = url_for(t)
        if url:
            return await self.open_url(url)
        if learned:
            learned.failed_open(said)
        near = await self.apps.near(t)  # (a misheard or mistyped name: asked, never guessed and started)
        return failed(f"{t} isn't installed or couldn't be located." + (f" Did you mean {near}?" if near else ""), near=near)

    async def open_app(self, app, args=None, again=False):
        """`again`: one more window of it, though it has one (new_window)."""
        if isinstance(app, str):
            name = app
            app = await self.apps.find(app)
            if not app:
                return failed(f"{name} isn't installed or couldn't be located.")
        existing = self.windows_for(app["name"], app)
        if existing and not args and not again:
            ok = activate(existing[0].hwnd)
            return done(f"{app['name']} was already open; {'brought it to the front' if ok else 'Windows kept another window in front'}.",
                        verified=ok, app=app["name"], window=existing[0].view())
        before = {w.hwnd for w in windows()}
        asked, t0 = time.time(), time.monotonic()
        launch(app, args)
        started = time.monotonic() - t0
        new = await self.wait_window(lambda w: w.hwnd not in before and not self.is_own(w) and w in self.windows_for(app["name"], app))
        if new and time.monotonic() - t0 > SLOW_OPEN_S:  # (2026-12-27: Notepad took 1 to 9 s; Windows' start, or Monday's wait?)
            with contextlib.suppress(psutil.Error):
                print(f"{app['name']} was slow to open: {time.monotonic() - t0:.1f} s (Windows took the order in {started:.1f} s, its program began {max(0, psutil.Process(new.pid).create_time() - asked):.1f} s after it)", flush=True)
        if not new and again and existing:
            activate(existing[0].hwnd)
            return failed(f"No second {app['name']} window came: it seems to keep to the one it has.", app=app["name"], window=existing[0].view())
        if not new and args:  # e.g. VS Code reused a window and retitled it instead of opening a new one
            new = next(iter(self.windows_for(app["name"], app)), None)
        if not new:
            return failed(f"Started {app['name']}, but no window of it appeared within {WINDOW_WAIT_S}s.", app=app["name"])
        ok = activate(new.hwnd)
        return done(f"Opened {app['name']}." + ("" if ok else " Windows kept another window in front."), verified=True,
                    app=app["name"], window=new.view(), focused=ok)

    async def open_alt(self, target):
        """Launch an app another way, when the installed-app list failed: Windows' own App Paths registry. Only an app
        registered there is started (a blind `start <name>` would pop up a "Windows cannot find" dialog)."""
        import winreg
        words = re.sub(r"\.exe$", "", _norm(target), flags=re.I).split()
        exe = None
        # the whole name; its last word only after a maker's name ("google chrome" -> chrome). Never any one word of a phrase on its own
        # (2026-10-20: "note where", misheard, started where.exe)
        tries = ["".join(words)] + ([words[-1]] if len(words) > 1 and all(x in VENDORS for x in words[:-1]) else [])
        for name in dict.fromkeys(tries):
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{name}.exe") as k:
                        exe = winreg.QueryValue(k, None).strip('"')
                        break
                except OSError:
                    continue
            if exe:
                break
        if not exe or not os.path.isfile(exe):  # Store apps aren't in App Paths; many put an alias on PATH (…\WindowsApps\Spotify.exe)
            exe = store_alias(*tries)
        if not exe:
            return failed(f"Windows has no other way registered to start {target}.")
        before = {w.hwnd for w in windows()}
        os.startfile(exe)
        stem = Path(exe).name.lower()
        w = await self.wait_window(lambda w: w.hwnd not in before and not self.is_own(w) and w.process.lower() == stem)
        if not w:
            return failed(f"Started {Path(exe).name} through Windows' app registry, but no window of it appeared within {WINDOW_WAIT_S}s.")
        activate(w.hwnd)
        return done(f"Opened {target} through Windows' app registry ({Path(exe).name}).", verified=True, window=w.view())

    async def open_url(self, url, browser=None):
        url = url_for(url) or url
        name = browser or self.browser_in_use() or default_browser_name()  # the one the owner uses now, else Windows' (docs/adr/0035)
        if not name:
            return failed("Windows has no web browser registered to open it in.")
        app = await self.apps.find(name)
        if not app:
            return failed(f"{name.title()} isn't installed or couldn't be located.")
        word = site_word(url)
        titles = {w.hwnd: w.title for w in self.windows_for(app["name"], app)}
        launch(app, [url])
        w = await self.wait_window(lambda w: not self.is_own(w) and w in self.windows_for(app["name"], app)
                                   and titled(word, w.title) and titles.get(w.hwnd) != w.title, timeout=URL_WAIT_S)
        if w:
            activate(w.hwnd)
            return done(f"Opened {url} in {app['name']}.", verified=True, url=url, window=w.view())
        w = next(iter(self.windows_for(app["name"], app)), None)
        if w:
            activate(w.hwnd)
        return done(f"Asked {app['name']} to open {url}; the page title didn't confirm it within {URL_WAIT_S}s.",
                    verified=False, url=url)

    async def search(self, query, site=None, browser=None):
        tpl = SEARCH.get((site or "").lower() or None) or SEARCH[None]
        return await self.open_url(tpl.format(urllib.parse.quote_plus(query)), browser)

    async def open_path(self, path, editor=None, select=False):
        """`select`: a file isn't opened but shown in its folder, selected."""
        p = Path(path)
        if not p.exists():
            return failed(f"{path} doesn't exist on this computer.")
        if editor:
            return await self.open_app(editor, args=[str(p)])
        before = {w.hwnd for w in windows()}
        if select:
            import subprocess
            subprocess.Popen(["explorer", f"/select,{p}"])
            p = p.parent
        else:
            os.startfile(str(p))  # Explorer for folders, the default app for files
        want = p.name.lower() or str(p).lower()
        w = await self.wait_window(lambda w: w.hwnd not in before and want in w.title.lower() and not self.is_own(w), timeout=6)
        w = w or next((w for w in windows() if want in w.title.lower() and not self.is_own(w)), None)
        if w:
            activate(w.hwnd)
        return done(f"Opened {p}.", verified=bool(w), window=w.view() if w else None)

    async def open_project(self, path, editor="visual studio code"):
        p = Path(path)
        if not p.is_dir():
            return failed(f"The project folder {path} doesn't exist.")
        app = await self.apps.find(editor or "visual studio code")
        if not app:
            return failed(f"{(editor or 'VS Code').title()} isn't installed or couldn't be located.")
        before = {w.hwnd: w.title for w in windows()}
        launch(app, (["--new-window"] if _norm(app["name"]) in CODE_LIKE else []) + [str(p)])  # (never in place of what a window holds; a folder already open is brought up)
        folder = p.name.lower()
        w = await self.wait_window(lambda w: folder in w.title.lower() and before.get(w.hwnd) != w.title and not self.is_own(w)
                                   and w in self.windows_for(app["name"], app), timeout=WINDOW_WAIT_S + 5)
        w = w or next((w for w in self.windows_for(app["name"], app) if folder in w.title.lower()), None)
        if not w:
            return failed(f"Asked {app['name']} to open {p.name}, but no window titled {p.name} appeared.", app=app["name"])
        activate(w.hwnd)
        return done(f"Opened {p.name} in {app['name']}.", verified=True, app=app["name"], window=w.view())

    # -- windows: close, focus, minimize ---------------------------------------------------------------------------------
    async def target_window(self, target):
        if not target:
            return self.front(), None
        app = await self.apps.find(target)
        wins = self.windows_for(target, app)
        return (wins[0] if wins else None), app

    async def close(self, target=None):
        """An app's windows, or with no target the window in front."""
        app = await self.apps.find(target) if target else None
        wins = self.windows_for(target, app) if target else [w for w in (self.front(),) if w]
        name = (app or {}).get("name") or target or (wins[0].title if wins else "a window")
        if not wins:
            near = await self.apps.near(target) if target and not app else None  # (a mistyped name is asked about, as `open` does: "close ypurself fully", 2026-12-08)
            return failed(f"{name} isn't open.") if app else failed((f"I can't find an open window for {target}." + (f" Did you mean {near}?" if near else ""))
                                                                    if target else "No app window is open.")
        for w in wins:
            user32.PostMessageW(w.hwnd, WM_CLOSE, 0, 0)  # the app's own close: it can still ask to save
        end = time.monotonic() + CLOSE_WAIT_S
        left = wins
        while left and time.monotonic() < end:
            await asyncio.sleep(POLL_S)
            alive = {w.hwnd for w in windows()}
            left = [w for w in wins if w.hwnd in alive]
        if left:
            return done(f"{name} is still open: it may be asking you to save something. I left it for you.", verified=False, app=name)
        return done(f"Closed {name}.", verified=True, app=name)

    async def this_page(self):
        """The address of the page in front -> (address, None) or (None, a failed result)."""
        w = self.front()
        b = w and browser_of_process(w.process)
        if not b:
            return None, failed("The window in front isn't a browser, so I don't know which page you mean. Bring the page to the front and say it again.")
        u = await asyncio.to_thread(page_address, w)
        return (u, None) if u else (None, failed(f"{b['name']} doesn't tell me this page's address. Click the address bar and press Ctrl+C to copy it yourself."))

    def window_before(self):
        """The window the owner had in front before this one, as Alt+Tab orders them; None: no other is open (a minimized one doesn't count)."""
        f = self.front()
        rest = [w for w in windows() if not self.is_own(w) and not (self.mine and self.mine(w)) and not user32.IsIconic(w.hwnd) and user32.MonitorFromWindow(w.hwnd, 0)]
        at = next((i for i, w in enumerate(rest) if f and w.hwnd == f.hwnd), -1)
        return next((w for w in rest[at + 1:] if not user32.GetWindowLongW(w.hwnd, -20) & 0x8), None)  # WS_EX_TOPMOST

    async def focus(self, target):
        if target == "previous":
            w = self.window_before()
            if not w:
                return failed("No other window is open to switch to.")
            ok = activate(w.hwnd)
            return done(f"Switched to {w.title}." if ok else f"Windows didn't let me bring {w.title} to the front.", verified=ok, window=w.view())
        w, app = await self.target_window(target)
        if not w:
            return failed(f"{(app or {}).get('name') or target} isn't open.")
        ok = activate(w.hwnd)
        return done(f"Switched to {w.title}." if ok else f"Windows didn't let me bring {w.title} to the front.", verified=ok, window=w.view())

    async def window(self, op, target=None):
        w, app = await self.target_window(target)
        if not w:
            return failed(f"{target or 'That window'} isn't open.")
        if op in ("top", "not_top"):  # over every other window until it is let go or closed
            ok = await asyncio.to_thread(pin, w.hwnd, op == "top")  # (a program that hangs would hold this up)
            if not ok:
                return failed(f"Windows didn't let me change that for {w.title}. It may be running as administrator.")
            return done(f"{w.title} stays on top now. Say “unpin this window” to end that." if op == "top" else f"{w.title} no longer stays on top.", verified=True, window=w.view())
        if op in PLACES:  # (2026-12-12) a half of the screen, the middle, smaller or bigger, a nudge: read back from Windows
            if user32.IsZoomed(w.hwnd) or user32.IsIconic(w.hwnd):
                user32.ShowWindow(w.hwnd, SW_RESTORE)
                await asyncio.sleep(0.2)
            outer, vis = _frame(w.hwnd)
            want = placed(op, vis, _work(w.hwnd))
            il, it, ir, ib = vis[0] - outer[0], vis[1] - outer[1], outer[2] - vis[2], outer[3] - vis[3]
            user32.SetWindowPos(w.hwnd, None, want[0] - il, want[1] - it, want[2] - want[0] + il + ir, want[3] - want[1] + it + ib, 0x0014)
            await asyncio.sleep(0.15)  # (SWP_NOZORDER | SWP_NOACTIVATE: where it is in front stays as it was)
            got = _frame(w.hwnd)[1]
            ok = all(abs(a - b) <= 8 for a, b in zip(got, want))
            verb = "Made" if op in ("smaller", "bigger") else "Put" if op in ("left", "right", "center") else "Moved"
            return done(f"{verb} {w.title} {PLACE_WORDS[op]}." + ("" if ok else " (It didn't take that size or place all the way.)"),
                        verified=ok, window=w.view())
        user32.ShowWindow(w.hwnd, {"minimize": SW_MINIMIZE, "maximize": SW_MAXIMIZE, "restore": SW_RESTORE}[op])
        await asyncio.sleep(0.2)
        ok = {"minimize": bool(user32.IsIconic(w.hwnd)), "maximize": bool(user32.IsZoomed(w.hwnd)),
              "restore": not user32.IsIconic(w.hwnd)}[op]
        return done(f"{op.capitalize()}d {w.title}.", verified=ok, window=w.view())

    async def all_windows(self, op, keep=None, other=False):
        """Every open window at once, Monday's own aside: "close all the apps", "show desktop", "minimise everything but Chrome" (2026-12-23). `keep`
        names one app left alone (`other`: the window in front); when no window of it is found nothing is touched, or a misheard name would close the one that was to stay.
        Closing is each app's own close, so it can still ask to save. What Windows shows afterwards is what is told."""
        wins = [w for w in windows() if not self.is_own(w)]
        if keep:
            kept = {w.hwnd for w in self.windows_for(keep, await self.apps.find(keep))}
            if not kept:
                return failed(f"I can't find {keep} among the open windows, so I left everything as it is.")
            wins = [w for w in wins if w.hwnd not in kept]
        elif other:
            here = self.front()
            wins = [w for w in wins if not here or w.hwnd != here.hwnd]
        if op != "close":
            wins = [w for w in wins if bool(user32.IsIconic(w.hwnd)) == (op == "restore")]
        if not wins:
            return done({"close": "No other app window is open.", "restore": "No window is minimized."}.get(op, "Every window is minimized already."), verified=True)
        for w in reversed(wins):  # the back one first: the one in front comes back in front
            if op == "close":
                user32.PostMessageW(w.hwnd, WM_CLOSE, 0, 0)
            else:
                user32.ShowWindowAsync(w.hwnd, SW_RESTORE if op == "restore" else SW_MINIMIZE)  # (async: a window that hangs doesn't hold up the rest)
        left, end = wins, time.monotonic() + CLOSE_WAIT_S
        while left and time.monotonic() < end:
            await asyncio.sleep(POLL_S)
            here = {w.hwnd for w in windows()}
            left = [w for w in left if w.hwnd in here and (op == "close" or bool(user32.IsIconic(w.hwnd)) == (op == "restore"))]
        n = len(wins) - len(left)
        text = f"{ {'close': 'Closed', 'restore': 'Brought back'}.get(op, 'Minimized') } {n} window{'s' if n != 1 else ''}."
        if left:
            text += f" Still {'open' if op == 'close' else 'as before'}: {', '.join(w.title[:50] for w in left[:5])}{' and more' if len(left) > 5 else ''}." + (
                " It may be asking you to save something, so I left it for you." if op == "close" else "")
        return done(text, verified=not left)

    def list_windows(self):
        wins = [w for w in windows() if not self.is_own(w)]
        if not wins:
            return done("No app windows are open.", verified=True, windows=[])
        lines = [f"{w.title} ({w.process})" for w in wins[:15]]
        return done(f"{len(wins)} window{'s' if len(wins) != 1 else ''} open, front first:\n" + "\n".join(f"• {l}" for l in lines),
                    verified=True, windows=[w.view() for w in wins[:30]])

    def front_window(self):
        """Which window the owner is using (`front`: never one of Monday's own), told with its app's name."""
        w = self.front()
        if not w or user32.IsIconic(w.hwnd):
            return done("No app window is in front.", verified=True)
        name = (browser_of_process(w.process) or {}).get("name") or re.sub(r"\.exe$", "", w.process or "", flags=re.I)
        return done(f"{name[:1].upper() + name[1:] or 'A window'} is in front: “{w.title[:120]}”.", verified=True, window=w.view())

    async def list_tabs(self, app=None):
        """The tabs open in `app` ("chrome", "notepad"), or in every browser when none is named. Only read: no window comes forward."""
        if app:
            w, found = await self.target_window(app)
            if not w:
                return failed(f"{(found or {}).get('name') or app} isn't open.")
            wins = [w]
        else:
            wins = [w for w in windows() if not self.is_own(w) and browser_of_process(w.process)]
        if not wins:
            return done("No browser is open.", verified=True)
        read = [(w, await self.tabs(w)) for w in wins[:4]]
        say = lambda w: (browser_of_process(w.process) or {}).get("name") or Path(w.process or "app").stem.title()  # noqa: E731
        lines = [f"{say(w)}, {len(t)} tab{'s' if len(t) != 1 else ''}:\n" + "\n".join(f"• {x['name']}" + (" (in front)" if x["selected"] else "") for x in t[:20])
                 + (f"\n…and {len(t) - 20} more" if len(t) > 20 else "") if t else f"{say(w)} shows no tabs I can read." for w, t in read]
        return done("\n".join(lines), verified=any(t for _, t in read) or None, window=wins[0].view())

    # -- look -------------------------------------------------------------------------------------------------------
    async def capture(self, w):
        """Pixels of one window and a function mapping image pixels to screen pixels. Straight from the screen when the
        window is in front, else through the driver, which can capture a window behind others. A minimized window has
        no pixels, so it is shown without taking focus for the capture and minimized again (only read() gets here with
        one: clicks act on the front window). With "Look at my screen" off there is none, whoever asks."""
        if not self.may_look():
            raise ComputerError(LOOK_OFF)
        front = self.front()  # (first of the others isn't enough: Monday's own chat may lie over it, and was read as if it were the app's, 2026-12-23)
        if in_front(w.hwnd) or user32.GetForegroundWindow() == w.hwnd or (front and front.hwnd == w.hwnd and not self.driver.available()):
            l, t, r, b = w.rect
            return grab((l, t, r, b)), lambda x, y: (l + x, t + y)
        tmp = ROOT / "data" / "tmp"
        tmp.mkdir(parents=True, exist_ok=True)
        out = tmp / f"win-{w.hwnd}.png"
        out.unlink(missing_ok=True)
        iconic = bool(user32.IsIconic(w.hwnd))
        if iconic:
            user32.ShowWindow(w.hwnd, SW_SHOWNOACTIVATE)
            await asyncio.sleep(0.4)  # Store apps paint a beat after they're restored
        try:
            l, t, r, b = w.rect
            st = await self.driver.call("get_window_state", {"pid": w.pid, "window_id": w.hwnd, "include_accessibility_tree": False,
                                                             "screenshot_out_file": str(out)})
        finally:
            if iconic:
                user32.ShowWindow(w.hwnd, SW_SHOWMINNOACTIVE)
        if not out.exists():
            raise ComputerError(st.get("screenshot_error") or st.get("text") or f"I couldn't capture {w.title}.")
        from PIL import Image
        with Image.open(out) as im:
            img = im.convert("RGB")
        out.unlink(missing_ok=True)  # a capture is read once; nothing of it stays in data/tmp (2026-10-20: one png per window lingered for weeks)
        if (r - l, b - t) != img.size and r - l > 0 and b - t > 0:
            # the driver downscales to logical pixels; at 1x Windows OCR misses small text, so back to real pixels
            img = img.resize((r - l, b - t), Image.LANCZOS)
        return img, lambda x, y: (l + x, t + y)

    async def read(self, what="screen", app=None):
        """Text on screen, OCR'd locally. what: screen | window | error."""
        if app:
            w, a = await self.target_window(app)
            if not w:
                return failed(f"{(a or {}).get('name') or app} isn't open, so there's nothing of it to read.")
        else:
            w = self.front()
        if not w:
            return failed("No app window is open to read.")
        pad = await asyncio.to_thread(notepad_says, w.hwnd) if app and what == "window" else None
        if pad is not None:  # (its own words, not read off the picture of the part that shows, 2026-12-29)
            from . import clips
            said = pad.strip()
            if clips.tells_secret(said):  # (what is told stays in the chat's history)
                return failed("What is in Notepad seems to hold a password, a key or a card number, so I don't read it out or write it into our chat.", window=w.view())
            return done(f"In {w.title}:\n{said[:PAD_MAX]}" + (f"\n… and {len(said) - PAD_MAX:,} more characters." if len(said) > PAD_MAX else "") if said else f"Nothing is written in {w.title}.", verified=True, window=w.view())
        box = message_box(w.hwnd) if what == "error" else None
        if box:  # what the app says itself, whatever its words ("Word found unreadable content in …"); a long one ("Save as") is no message
            try:
                said = [l["text"].strip() for l in await ocr((await self.capture(box))[0]) if len(l["text"].strip()) > 1]
            except ComputerError:
                said = []
            if 0 < len(said) <= 12:
                return done(f"In {box.title or w.title}:\n" + "\n".join(said), verified=True, window=w.view(), lines=said)
        img, _ = await self.capture(w)
        lines = [l for l in await ocr(img) if len(l["text"].strip()) > 1]
        texts = [l["text"].strip() for l in lines]
        others = [x.title for x in windows() if x.hwnd != w.hwnd and not self.is_own(x)][:5]
        if what == "error":
            hits = [i for i, t in enumerate(texts) if re.search(r"error|exception|failed|failure|traceback|denied|not found|invalid|"
                                                                r"cannot|can't|couldn't|unable|refused|fatal|warning|unexpected|went\s+wrong|ran\s+into\s+a|stopped\s+working|not\s+responding", t, re.I)]
            keep = sorted({j for i in hits for j in range(i, min(i + 3, len(texts)))})
            if not keep:
                return done(f"I read {w.title} and found no error message on it.", verified=True, window=w.view(), lines=texts[:OCR_LINES], no_error=True)
            return done(f"In {w.title}:\n" + "\n".join(texts[j] for j in keep[:20]), verified=True, window=w.view(),
                        lines=[texts[j] for j in keep])
        body = "\n".join(texts[:OCR_LINES])
        head = ((f"{w.title}{' (minimized)' if user32.IsIconic(w.hwnd) else ''}:" if app else f"In front: {w.title}.")
                + (f" Also open: {', '.join(others)}." if others and what == "screen" else ""))
        return done(f"{head}\n{body}" if body else f"{head} I couldn't read any text in it.", verified=True, window=w.view(),
                    lines=texts[:OCR_LINES], others=others)

    async def screenshot(self, folder=None, name=None, copy=False, window=None):
        """The whole screen as a PNG in Monday's screenshots, or in the owner's Desktop, Documents … (`folder`) and under a name when they said one. `window`: only the one in front (True) or
        an app's by its name."""
        from .files import known_folder
        if window:
            w, _ = await self.target_window(None if window is True else window)
            if not w:
                return failed("There's no window to take a picture of." if window is True else f"No {window} window is open.")
            img, _ = await self.capture(w)
        else:
            img = grab()
        mine = known_folder(folder) if folder else None
        shots = mine or (self.saves("screenshots") if getattr(self, "saves", None) else SHOTS)  # (the owner's .monday folder: Monday.saves, 2026-11-30)
        said = re.sub(r'[\\/:*?"<>|]+|\.png$', " ", name or "", flags=re.I).strip(" .")
        shots.mkdir(parents=True, exist_ok=True)
        name = f"{said}.png" if said and not (shots / f"{said}.png").exists() else f"{said or 'screenshot'}-{time.strftime('%Y%m%d-%H%M%S')}.png"  # (never over another)
        path = shots / name
        img.save(path, optimize=False)
        ok = path.exists() and path.stat().st_size > 0
        note = " The PC is locked, so it shows the lock screen." if locked() else ""
        if copy:  # (2026-12-23: "and copy it" had been Ctrl+C on whatever was selected in the app in front)
            try:
                await asyncio.to_thread(set_clipboard_picture, img)
                note = " It's on the clipboard too, ready to paste." + note
            except ComputerError as e:
                ok, note = False, f" It isn't on the clipboard: {e}{note}"
        return done(f"Screenshot saved{f' to your {folder.lower()} as {name}' if mine else ''} ({img.width}×{img.height}).{note}", verified=ok, path=str(path), name=name, size=path.stat().st_size)

    async def whole_screen(self):
        """The whole screen for a look (executor._explain_screen): the lines Windows' OCR reads on it, in the screen's pixels, and its
        picture for a model's eyes (base64 PNG, at most overlay.SHOT_MAX px across). Every screen; nothing is clicked or kept. (Not
        `look`: Monday sets `computer.look` to Jev's locate, which would hide a method of that name.)"""
        import base64
        import io

        from .overlay import fit_size
        img = grab()
        x0, y0 = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)  # where the picture of every screen starts (SM_X/YVIRTUALSCREEN)
        lines = [{"text": ln["text"].strip(), "x": ln["x"] + x0, "y": ln["y"] + y0, "w": ln["w"], "h": ln["h"]}
                 for ln in await ocr(img) if len(ln["text"].strip()) > 1]
        small, buf = img.convert("RGB").resize(fit_size(*img.size)), io.BytesIO()
        small.save(buf, "PNG")
        w = self.front()  # (the marks belong to it: they fade once the owner moves to another app's window, qtoverlay.Marks)
        return done(f"Read {len(lines)} lines off the screen.", verified=True, lines=lines, size=img.size, origin=(x0, y0),
                    front=w.hwnd if w else None, picture=base64.b64encode(buf.getvalue()).decode())

    async def elements(self, w, query=None, limit=MAX_ELEMENTS):
        """UI Automation elements of a window (name, role, value, token), or [] when it exposes none. The driver calls an
        element's name its `label`; until 2026-10-05 nothing here read that, so every click by name fell back to OCR and
        the goal loop saw only the controls that held a value."""
        try:
            st = await self.driver.call("get_window_state", {"pid": w.pid, "window_id": w.hwnd, "include_screenshot": False,
                                                             "max_elements": limit, **({"query": query} if query else {})})
        except ComputerError:
            return []
        return [{**e, "name": e.get("name") or e.get("label")} for e in st.get("elements") or [] if e.get("element_token")]

    async def lines(self, w):
        """The window's words and controls line by line, as the screen agent reads them (cua_proxy.rows_of): with the words that are no control."""
        st = await self.driver.call("get_window_state", {"pid": w.pid, "window_id": w.hwnd, "include_screenshot": False})
        return [t for t, _ in cua_proxy.rows_of(st.get("tree_markdown") or st.get("text"), st.get("elements"))]

    async def find(self, label, w, roles=None):
        """An element by what the owner calls it: UIA names first, then OCR text on the window's pixels."""
        want = _norm(label)
        els = await self.elements(w, query=label.split()[0] if label.split() else None) or await self.elements(w)
        scored = []
        for e in els:
            name = _norm(e.get("name") or "")
            if not name:
                continue
            score = 3 if name == want else 2 if name.startswith(want) or want in name.split() else 1 if want in name else 0
            if score and roles and (e.get("role") or "") in roles:
                score += 1
            if score:
                scored.append((score, e))
        if scored:
            return {"element": max(scored, key=lambda s: s[0])[1]}
        if len(want.split()) > LABEL_WORDS:  # a sentence isn't a control's name: read off the pixels it's most likely the owner's own words in a
            return None                      # chat (2026-10-20: "click Statistics in Monday's own window" clicked that text in the Claude app)
        if not self.may_look():  # (not found by its name: a caller's failure says why, unseen())
            return None
        img, to_screen = await self.capture(w)
        lines = await ocr(img)
        box = find_text(lines, label)
        if box:
            (l, t), (r, b) = to_screen(box["x"], box["y"]), to_screen(box["x"] + box["w"], box["y"] + box["h"])
            return {"point": to_screen(box["x"] + box["w"] / 2, box["y"] + box["h"] / 2), "text": box["text"], "box": (l, t, r - l, b - t)}
        if self.look and not any(looks_secret(l["text"]) for l in lines):  # an icon or a control with no name or text: Jev's look at the
            spot = await self.look(label, img)                               # window (never a window showing a password or key)
            if spot and spot.get("point"):
                rr = spot.get("rect")
                (l, t), (r, b) = (to_screen(rr[0], rr[1]), to_screen(rr[2], rr[3])) if rr else ((0, 0), (0, 0))
                return {"point": to_screen(*spot["point"]), "text": label, "via": "jev", "box": (l, t, r - l, b - t) if rr else None}
        return None

    def unseen(self):
        """What a failure to find something adds while the owner keeps Monday from looking at the screen."""
        return "" if self.may_look() else " I went by its controls' names alone: “Look at my screen” is off (Settings → Approvals)."

    async def point(self, target, w=None, kind="circle"):
        """Dotpals' marks: where `target` is in the window in front, as a rectangle on the screen to circle (UI Automation's bounds, else the
        words read off the window, else Jev's look: find). Nothing is clicked or typed. -> its words and `marks` for SCREEN_MARKS."""
        w = w or self.front()
        if not w:
            return failed("No app window is open to look in.")
        hit = await self.find(target, w)
        if not hit:
            return failed(f"I couldn't find “{target}” in {w.title}.", window=w.view())
        e, box = hit.get("element") or {}, hit.get("box")
        b = e.get("frame") or e.get("bounds") or e.get("rect")
        if isinstance(b, dict) and {"x", "y", "width", "height"} <= set(b):
            box = (b["x"], b["y"], b["width"], b["height"])
        if not box and hit.get("point"):  # a point only: a small square round it
            box = (hit["point"][0] - 24, hit["point"][1] - 24, 48, 48)
        if not box:  # an element with no bounds: its words on the window
            img, to_screen = await self.capture(w)
            t = find_text(await ocr(img), target)
            if not t:
                return failed(f"I found “{target}” in {w.title}, but not where it is on the screen.", window=w.view())
            (l, tp), (r, bt) = to_screen(t["x"], t["y"]), to_screen(t["x"] + t["w"], t["y"] + t["h"])
            box = (l, tp, r - l, bt - tp)
        x, y, bw, bh = (int(round(v)) for v in box)
        name = str(e.get("name") or hit.get("text") or target).strip()
        how = "" if e else " (found by Jev's look at the window)" if hit.get("via") == "jev" else " (found by reading the screen)"
        return done(f"Found “{name}” in {w.title}{how}.", verified=True, window=w.view(),
                    marks=[{"kind": kind, "rect": [x, y, max(bw, 8), max(bh, 8)], "label": "" if kind == "highlight" else name}])

    # -- act --------------------------------------------------------------------------------------------------------
    async def click(self, target, button="left", count=1, w=None):
        w = w or self.front()
        if not w:
            return failed("No app window is open to click in.")
        hit = await self.find(target, w, roles=("Button", "Hyperlink", "MenuItem", "TabItem", "ListItem", "CheckBox", "RadioButton"))
        if not hit:
            return failed(f"I couldn't find “{target}” in {w.title}.{self.unseen()}", window=w.view())
        if "element" in hit:
            e = hit["element"]
            args = {"pid": w.pid, "element_token": e["element_token"], "button": button, "count": count}
            try:
                await self.driver.call("click", args)
            except ComputerError as err:
                if "background" not in str(err).lower():
                    raise
                await self.driver.call("click", {**args, "delivery_mode": "foreground"})
            return done(f"Clicked “{e.get('name')}” in {w.title}.", verified=None, window=w.view(), via="ui-automation")
        activate(w.hwnd)
        if not covers(w, hit["point"]):
            return failed(f"Another window lies over “{hit['text']}” in {w.title}, so I didn't click.", window=w.view())
        click_at(*hit["point"], button=button, count=count)
        how = "by Jev's look at the window" if hit.get("via") == "jev" else "by reading the screen"
        return done(f"Clicked “{hit['text']}” in {w.title} (found {how}).", verified=None, window=w.view(), via=hit.get("via", "ocr"))

    async def click_here(self, button="left", count=1):
        """A bare "click": where the mouse already is, as a person means the word. The effect can't be seen from here (verified None)."""
        x, y = cursor()
        w = self.front()
        if w:
            activate(w.hwnd)
        click_at(x, y, button=button, count=count)
        return done(f"Clicked at ({x}, {y})" + (f" in {w.title}" if w else "") + ".", verified=None, window=w.view() if w else None)

    async def photo(self, say=None):
        """Take a photo with Windows' Camera app: bring it forward (open it if it isn't running), press its shutter control, and look for
        the new picture in the Camera Roll. verified is True only when a new file landed there."""
        before = camera_roll_files()
        w = next(iter(self.windows_for("Camera")), None)
        if not w:
            r = await self.open("Camera")
            if not r["ok"]:
                return r
            w = next(iter(self.windows_for("Camera")), None) or self.front()
            if not w:
                return failed("The Camera started, but I can't see its window.")
            await asyncio.sleep(CAMERA_WARM_S)
        else:
            activate(w.hwnd)
        if say:
            say("Pressing the Camera's shutter")
        if await self.find(CAMERA_PHOTO_MODE, w, roles=("Button",)):  # in video mode the shutter records: switch first
            r = await self.click(CAMERA_PHOTO_MODE, w=w)
            if not r["ok"]:
                return r
            await asyncio.sleep(CAMERA_MODE_S)
        label = None
        for name in CAMERA_SHUTTER:
            if await self.find(name, w, roles=("Button",)):
                label = name
                break
        if not label:
            buttons = [e.get("name") for e in await self.elements(w) if e.get("role") == "Button" and e.get("name")]
            return failed(f"I couldn't find the Camera's shutter button in {w.title} (its buttons: {', '.join(buttons[:8]) or 'none read'}).", window=w.view())
        r = await self.click(label, w=w)
        if not r["ok"]:
            return r
        end = time.monotonic() + PHOTO_WAIT_S
        while time.monotonic() < end:
            new = camera_roll_files() - before
            if new:
                name = max(new, key=lambda f: os.path.getmtime(f) if os.path.exists(f) else 0)
                return done(f"Took a photo: {Path(name).name}, in the Camera Roll.", verified=True, window=w.view(), file=name)
            await asyncio.sleep(POLL_S)
        return done(f"Pressed the Camera's shutter, but no new picture appeared in the Camera Roll within {PHOTO_WAIT_S}s.", verified=False, window=w.view())

    async def typing_target(self, target, fresh=True):
        """The window "open X and write …" types into: X's, once it is ready (Notepad: its text box shows; others: the title settled after
        loading), and in an editor (NEW_DOCUMENT) whose open document already holds text, a new document first. -> (window, None), or
        (None, a failed result) when X isn't open: the words are never typed anywhere else."""
        app = await self.apps.find(target)
        name = (app or {}).get("name") or target
        end, w, title, since = time.monotonic() + READY_WAIT_S, None, None, time.monotonic()
        while time.monotonic() < end:
            w = next(iter(self.windows_for(target, app)), None)
            n = notepad_text(w.hwnd) if w else None
            if n is not None:  # Notepad: a settled title isn't enough (it says just "Notepad" until the tabs are back)
                if n >= 0:
                    break
            elif w and w.title != title:
                title, since = w.title, time.monotonic()
            elif w and time.monotonic() - since >= READY_STABLE_S:
                break
            await asyncio.sleep(0.02)
        if not w:
            return None, failed(f"{name} isn't open, so I didn't type anything.")
        async def holds_text(w):
            n = notepad_text(w.hwnd)
            if n is not None and n >= 0:
                return n > 0
            return any((e.get("value") or "").strip() for e in await self.elements(w, limit=150) if e.get("role") == "Document")
        if fresh and any(k in _norm(name).split() or k == _norm(name) for k in NEW_DOCUMENT) and \
                (not UNTITLED.match(w.title or "") or await holds_text(w)):
            if not activate(w.hwnd):
                return None, failed(f"Windows didn't let me focus {w.title}, so I didn't type anything.")
            press(["ctrl", "n"])
            end = time.monotonic() + READY_WAIT_S
            while time.monotonic() < end:  # the new document: an empty, untitled one in front
                await asyncio.sleep(0.05)
                w = next(iter(self.windows_for(target, app)), w)
                if UNTITLED.match(w.title or "") and not await holds_text(w):
                    return w, None
            return None, failed(f"{name}'s open document already holds text and no new one appeared, so I didn't type into it.")
        return w, None

    async def new_browser_window(self, name, private=False, url=None):
        """A new window of the owner's browser with the cursor in its address bar -> (window, None) or (None, a failed result): where "open Chrome and write …" writes. Never
        the page they have open; in the profile they used last, so Chrome's "Who's using Chrome?" page doesn't come (cua_proxy.new_window, 2026-12-22)."""
        from .cua_proxy import last_profile, web_address
        b = browser_named(name) or browser_named(self.browser_in_use() or default_browser_name() or "")
        app = await self.apps.find(b["name"]) if b else None
        if not app:
            return None, failed(f"{name} isn't installed or couldn't be located.")
        exe, before = Path(b["exe"]).name, {w.hwnd for w in windows()}
        last = last_profile(exe)
        how = [{"msedge.exe": "--inprivate", "firefox.exe": "-private-window", "opera.exe": "--private"}.get(exe.lower(), "--incognito")] if private else []
        launch(app, ([f"--profile-directory={last}"] if last else []) + how + ([] if how == ["-private-window"] else ["--new-window"]) + ([web_address(url_for(url) or url)] if url else []))
        w = await self.wait_window(lambda w: w.hwnd not in before and (w.process or "").lower() == exe.lower() and not self.is_own(w) and not (self.mine and self.mine(w)), timeout=URL_WAIT_S)
        title, since = w and w.title, time.monotonic()
        while w and time.monotonic() - since < READY_STABLE_S:  # (its title settled: the page is there, and keys arrive)
            await asyncio.sleep(0.05)
            now = next((x for x in windows() if x.hwnd == w.hwnd), None)
            if not now or now.title != title:
                w, title, since = now, now and now.title, time.monotonic()
        if not w:
            return None, failed(f"No new {b['name']} window came, so I didn't type anything.")
        if not activate(w.hwnd):
            return None, failed(f"Windows didn't let me focus the new {b['name']} window, so I didn't type anything.")
        if not url:
            press(["ctrl", "l"])
        return w, None

    async def new_document(self, kind, if_none=False):
        """An empty document in Word, Excel or PowerPoint, by Office itself (office.blank). `if_none`: only when none is open there; else the one they have, brought forward ("paste it in Word")."""
        from . import office
        app = office.KINDS[kind][1]
        have = next((w for w in windows() if if_none and (w.process or "").lower() == OFFICE_APPS[kind] and _norm(w.title) not in ("", kind)), None)  # ("Word" alone is its start page)
        if have:
            ok = activate(have.hwnd)
            return done(f"Switched to {have.title}.", verified=True, window=have.view()) if ok else failed(f"Windows didn't let me bring {have.title} to the front.", window=have.view())
        try:
            name, hwnd = await asyncio.to_thread(office.blank, kind, activate)
        except office.OfficeError as e:
            return failed(f"{app} opened no new document. {e}")
        w = next((w for w in windows() if hwnd and w.hwnd == hwnd), None)
        return done(f"Opened a new, empty document in {app}: {name}.", verified=bool(w), window=w.view() if w else None)

    async def new_window(self, name, if_none=False):
        """One more window of an app that is no browser ("open a new window of VS Code"). VS Code and its like are told to; most others open one when they are started once more. One
        that keeps to a single window is said, never called a new one."""
        app = await self.apps.find(name)
        if not app:
            return failed(f"{name} isn't installed or couldn't be located.")
        if _norm(app["name"]) in OFFICE_APPS and WIN:
            return await self.new_document(_norm(app["name"]), if_none)
        r = await self.open_app(app, ["--new-window"] if _norm(app["name"]) in CODE_LIKE else None, again=True)
        return {**r, "text": r["text"].replace(f"Opened {app['name']}.", f"Opened a new {app['name']} window.")}

    @staticmethod
    def fills(e):
        """May what this control holds be replaced (set_value replaces all of it)? When it is empty, a list's box, or one for searching or an address; never a
        draft or a document (2026-12-23: "type … in Message" wiped what the owner had half written there)."""
        return not str(e.get("value") or "").strip() or e.get("role") == "ComboBox" or bool(re.search(r"\b(?:search|find|filter|address|url)\b", e.get("name") or "", re.I))

    async def speed(self, to):
        """The YouTube video in front, or in the browser window that shows one, at that speed (a number, "faster", "slower"), by the page's own keys: Shift+< and Shift+> go a quarter at a time and stop
        at 0.25 and 2 (tried on YouTube, 2026-12-29). Never while the keyboard is in a text box: there they would be typed."""
        here = self.front()
        w = next((w for w in [here, *self.browser_windows()] if w and re.search(r"\S - YouTube(?! Music)\b", w.title)), None)
        if not w:
            return failed(f"I can {'switch the captions' if to == 'captions' else 'use the small player' if to == 'mini' else 'change the speed'} of a YouTube video only, and I see none in front in your browser.")
        if not activate(w.hwnd):
            return failed(f"Windows didn't let me focus {w.title}, so I didn't press anything.", window=w.view())
        if await asyncio.to_thread(focus_editable) is not False:
            return failed("The keyboard isn't on the video but in a text box on that page, so I pressed nothing. Click the video once, then say it again.", window=w.view())
        slower, faster = ["shift", ","], ["shift", "."]
        if to == "captions":
            press(["c"])
            return done("Pressed C, YouTube's key for captions: they are on now if they were off, and off if they were on.", verified=None, window=w.view())
        if to == "mini":
            press(["i"])
            return done("Pressed I, YouTube's key for its small player: the video is in the corner of the page now if it was large, and large if it was in the corner.", verified=None, window=w.view())
        for keys in [{"faster": faster, "slower": slower}[to]] if isinstance(to, str) else [slower] * 8 + [faster] * round((to - 0.25) / 0.25):
            press(keys)
            await asyncio.sleep(0.03)
        return done("A step faster." if to == "faster" else "A step slower." if to == "slower" else "Back to normal speed." if to == 1 else f"The video plays at {to:g}x now.", window=w.view())

    async def type(self, text, field=None, enter=False, w=None, line=False):
        dialog, w = w is None, w or self.front()
        if not w:
            return failed("No app window is open to type into.")
        dialog = dialog and not field and dialog_of(w.hwnd)
        if field:
            hit = await self.find(field, w, roles=("Edit", "ComboBox", "Document"))
            if not hit:
                return failed(f"I couldn't find a “{field}” field in {w.title}.{self.unseen()}", window=w.view())
            after = "element" in hit and not self.fills(hit["element"])  # it holds text: the new words go after it
            if "element" in hit and not after:
                e = hit["element"]
                try:
                    await self.driver.call("set_value", {"pid": w.pid, "element_token": e["element_token"], "value": text})
                    back = [x for x in await self.elements(w, query=text[:20]) if text[:20].lower() in (x.get("value") or "").lower()]
                    if enter:
                        if not activate(w.hwnd):
                            return failed(f"I filled in “{e.get('name')}”, but Windows didn't let me focus {w.title}, so I didn't press Enter.", window=w.view())
                        tap(VK["enter"])
                    return done(f"Typed into “{e.get('name')}”" + (" and pressed Enter." if enter else "."), verified=bool(back) or None,
                                window=w.view())
                except ComputerError:
                    pass  # not a ValuePattern control: fall through to clicking it and typing
            if not activate(w.hwnd):
                return failed(f"Windows didn't let me focus {w.title}, so I didn't type anything.", window=w.view())
            if "point" in hit:
                click_at(*hit["point"])
            else:
                await self.driver.call("click", {"pid": w.pid, "element_token": hit["element"]["element_token"], "delivery_mode": "foreground"})
            if after:
                press(["ctrl", "end"])
        elif not dialog and not activate(w.hwnd):
            return failed(f"Windows didn't let me focus {w.title}, so I didn't type anything.")
        there = None if field or dialog else await asyncio.to_thread(notepad_put, w.hwnd, text, *((False, True) if line else ()))  # (None: not a Notepad)
        front = user32.GetForegroundWindow() if user32 else None
        if line:  # (never typed into another program: "at the end" is only known of Notepad's own box)
            return done(f"Added it on a new line at the end of {w.title}. Ctrl+Z takes it back." if there else f"I added it to {w.title}, but I can't see it there; Ctrl+Z takes it back.", verified=there, window=w.view()) \
                if there is not None else failed(f"I couldn't reach the text box of {w.title}, so I added nothing.", window=w.view())
        try:
            how = "Typed" if there is not None else await self.insert(text)
            if enter:
                same_front(front, "I didn't press Enter")
        except ComputerError as e:
            return failed(f"{e} It was meant for {w.title}.", window=w.view())
        if enter:  # after Enter the text may rightly be gone (sent, searched): nothing to read back
            tap(VK["enter"])
            return done(f"{how} {len(text)} characters into {w.title} and pressed Enter.", verified=None, window=w.view())
        if how == "Pasted":  # long text: read the document back and compare it with the exact payload
            ok, why = await self.saw_exact(w, text)
            said = {True: " I read it back: it matches exactly.", False: f" I read it back and it doesn't match: {why}.", None: f" {why}."}[ok]
            return done(f"{how} {len(text)} characters into {w.title}." + said, verified=ok, window=w.view())
        ok = there if there is not None else None if dialog else await self.saw_text(w, text)
        said = {True: " I can see it there.", False: " but I can't see it there, so it may have gone elsewhere.", None: ""}[ok]
        return done(f"Typed {len(text)} characters into {w.title}." + said if ok is not False
                    else f"Typed {len(text)} characters into {w.title}," + said, verified=ok, window=w.view())

    async def type_over(self, was, text, hwnd):
        """`text` in place of the text `was`, which the owner selected in this window: only while exactly that is still selected there, in a box that takes typing."""
        w = next((w for w in windows() if w.hwnd == hwnd), None)
        if not w:
            return failed("The window you selected it in is closed, so I changed nothing.")
        if not activate(w.hwnd):
            return failed(f"Windows didn't let me focus {w.title}, so I changed nothing.", window=w.view())
        now, until = None, time.monotonic() + 1.5
        while not now and time.monotonic() < until:  # (its box takes the keyboard back a moment after its window comes to the front)
            await asyncio.sleep(0.15)
            now = await asyncio.to_thread(selected_text, w.hwnd, True)
        if not now or now["text"] != was or not now["edit"]:
            return failed("That text isn't selected any more, so I changed nothing. Select it again and ask me again.", window=w.view())
        try:
            await self.insert(text)
        except ComputerError as e:
            return failed(f"{e} It was meant for {w.title}.", window=w.view())
        left = await asyncio.to_thread(selected_text, w.hwnd, True)
        ok = False if left and left["text"] == was and text != was else None if (there := await asyncio.to_thread(focus_text)) is None else " ".join(text.split()) in " ".join(there.split())
        return done("Put it in place of what you selected. Ctrl+Z brings the old text back." if ok is not False else "I typed it, but I can't see it there; Ctrl+Z brings the old text back.", verified=ok, window=w.view())

    async def insert(self, text):
        """Puts `text` into the focused control: short text as keystrokes (KEYEVENTF_UNICODE), long or multi-line text through the clipboard
        and Ctrl+V, one exact insert (the owner's clipboard text is put back after PASTE_SETTLE_S; other clipboard content, an image, is not
        kept: Windows gives no way to read it back whole). -> "Typed" or "Pasted"."""
        if len(text) < PASTE_MIN_CHARS and "\n" not in text:
            await asyncio.to_thread(type_unicode, text)
            return "Typed"
        front = user32.GetForegroundWindow()
        before = await asyncio.to_thread(clipboard_text)
        await asyncio.to_thread(set_clipboard, text.replace("\r\n", "\n").replace("\n", "\r\n"))
        try:
            await asyncio.to_thread(hands_off)
            same_front(front, "I pasted nothing")
            press(["ctrl", "v"])
            await asyncio.sleep(PASTE_SETTLE_S)
        finally:
            if before is not None:
                try:
                    await asyncio.to_thread(set_clipboard, before)
                except ComputerError:
                    pass
        return "Pasted"

    async def document_text(self, w):
        """The text the window's document or edit control holds (UI Automation value), or None when it has none (then only the pixels tell)."""
        els = await self.elements(w, limit=150)
        texts = [e.get("value") or "" for e in els if e.get("role") in ("Document", "Edit")]
        return max(texts, key=len) if texts else None

    async def saw_exact(self, w, text):
        """After a long insert: the document read back against the exact payload. -> (True, None): it matches (a new document holds exactly it;
        a document that already held text ends with it); (False, why): what differs, where; (None, why): the window exposes no document text
        to read, so only its first words were looked for (saw_text) and the limit is said."""
        want = _flat(text)
        got = None
        for wait in SAW_WAITS_S + (0.6,):  # the app takes a long paste a moment to show in its control
            await asyncio.sleep(wait)
            got = await self.document_text(w)
            if got is None:
                break
            g = _flat(got)
            if g == want or g.endswith("\n" + want) or g.endswith(want) and len(g) > len(want):
                return True, None
            if want.startswith(g) and len(g) < len(want):
                continue  # still arriving
        if got is None:
            seen_first = await self.saw_text(w, text)
            return None, ("its first words are there, but the window exposes no document text to read back whole" if seen_first
                          else "the window exposes no document text to read back, and I can't see its first words either")
        g = _flat(got)
        if g.count(want) > 1:
            return False, "the text is there twice"
        tail = g[-len(want):] if len(g) >= len(want) else g
        at = next((i for i, (a, b) in enumerate(zip(tail, want)) if a != b), min(len(tail), len(want)))
        return False, (f"{len(g)} of {len(want)} characters are there; they differ from character {at + 1}: expected “{want[at:at + 24]}”, "
                       f"found “{tail[at:at + 24]}”")

    async def keys(self, keys, w=None, times=1):
        here, w = w is None, w or self.front()
        if w and not (here and dialog_of(w.hwnd)) and not activate(w.hwnd):
            return failed(f"Windows didn't let me focus {w.title}, so I didn't press anything.")
        if w and keys in (["ctrl", "="], ["ctrl", "-"]) and (w.process or "").lower() in ("winword.exe", "powerpnt.exe", "excel.exe", "outlook.exe"):
            return await self.zoom(times if keys[1] == "=" else -times, w)  # (there these two write a subscript and a hyphen)
        if w and keys in (["ctrl", "b"], ["ctrl", "i"], ["ctrl", "u"]) and browser_of_process(w.process) and await asyncio.to_thread(focus_editable) is False:  # (Ctrl+U on a page shows its source)
            return failed(f"Nothing is being written on the page in {w.title}, so I pressed nothing. Click into the text and select what you mean first.", window=w.view())
        n = clip_count() if keys in (["ctrl", "c"], ["ctrl", "x"]) and w and not in_terminal(w.hwnd) else 0  # (in a terminal it stops what runs)
        press(keys)
        for _ in range(times - 1):  # "press tab three times"
            await asyncio.sleep(0.06)
            press(keys)
        if n:  # ("copy this and paste it in Notepad" with nothing selected pasted what was copied long ago, 2026-12-29)
            end = time.monotonic() + COPY_WAIT_S
            while clip_count() == n:
                if time.monotonic() > end:
                    return failed(f"Nothing was copied: I saw nothing selected in {w.title}. Select it, then say it again.", window=w.view())
                await asyncio.sleep(0.03)
            return done(f"{'Copied' if keys[1] == 'c' else 'Cut'} what was selected in {w.title}.", verified=True, window=w.view())
        if keys == ["win", "shift", "r"]:
            return done("Asked Windows for its screen recorder: drag over the part to record, then press Start there.", verified=None, window=w.view() if w else None)
        return done(f"Pressed {'+'.join(keys)}" + (f" {times} times" if times > 1 else "") + (f" in {w.title}." if w else "."), verified=None, window=w.view() if w else None)

    async def rewrite(self, text, w):
        """All the text in the Notepad tab in front of `w` replaced by `text` ("" clears it), once the owner allowed it (router.permit). No tab is closed."""
        had = await asyncio.to_thread(notepad_text, w.hwnd)
        activate(w.hwnd)
        ok = await asyncio.to_thread(notepad_put, w.hwnd, text, True) if (had or 0) >= 0 else None
        if ok is None:
            return failed(f"I couldn't reach the text box of {w.title}, so I changed nothing.", window=w.view())
        back = f" The {had} character{'' if had == 1 else 's'} that were there come back with Ctrl+Z." if had else ""
        return done((f"Notepad now holds “{text[:80]}”." if text else "Cleared Notepad.") + back if ok else f"{w.title} doesn't show what I put there; Ctrl+Z takes it back.",
                    verified=ok, window=w.view())

    async def find_word(self, text):
        """The words found on the page or in the document in front, with that app's own Ctrl+F (2026-12-23). They are typed only once a find box has the
        keyboard, so they never land in what the owner writes; Enter isn't pressed: Chrome marks the first match while it is typed."""
        w = self.front()
        if not w:
            return failed("No app window is open to search in.")
        if (w.process or "").lower() in ("outlook.exe", "olk.exe"):
            return failed("In Outlook Ctrl+F forwards the mail, so I didn't press it.", window=w.view())
        if not activate(w.hwnd):
            return failed(f"Windows didn't let me focus {w.title}, so I searched nothing.", window=w.view())
        was = await asyncio.to_thread(find_box)
        press(["ctrl", "f"])
        for _ in range(10):
            await asyncio.sleep(FIND_BOX_S)
            box = await asyncio.to_thread(find_box)
            if box and (not was or box[0] != was[0] or box[1].lower().startswith("find")):  # (a page's own search box that had the keyboard before isn't it)
                break
        else:
            return failed(f"{w.title} opened no find box I could see, so I typed nothing.", window=w.view())
        try:
            await asyncio.to_thread(type_unicode, text)
        except ComputerError as e:
            return failed(f"{e} It was meant for the find box of {w.title}.", window=w.view())
        await asyncio.sleep(4 * FIND_BOX_S)
        got, told = await asyncio.to_thread(focus_text), await asyncio.to_thread(find_count, box[2])
        if got is not None and got != text:
            return failed(f"The find box of {w.title} holds “{got[:60]}”, not “{text}”.", window=w.view())
        n = re.search(r"\d\s*(?:of|/)\s*([\d.,]+)", told)
        if n and n[1].strip("0.,"):
            return done(f"“{text}” is there {'once' if n[1] == '1' else n[1] + ' times'}, in {w.title}." + ("" if n[1] == "1" else " The first one is marked; Enter goes to the next."),
                        verified=True, window=w.view())
        if told:
            return done(f"“{text}” isn't there, in {w.title}.", verified=True, window=w.view())
        return done(f"“{text}” is in the find box of {w.title}; it doesn't tell me how many there are.", verified=None, window=w.view())

    async def scroll(self, direction, amount=4, w=None):
        w = w or self.front()
        if not w:
            return failed("No app window is open to scroll.")
        l, t, r, b = w.rect
        activate(w.hwnd)
        user32.SetCursorPos((l + r) // 2, (t + b) // 2)
        sign = 1 if direction in ("up", "left") else -1
        wheel(sign * amount, horizontal=direction in ("left", "right"))
        return done(f"Scrolled {direction} in {w.title}.", verified=None, window=w.view())

    async def full_screen(self, w, on):
        """`w` full screen, or no longer, read back (2026-12-27). F11 is a browser's own and only takes its bars away: a YouTube video in front goes full screen by the page's own key, never while
        the keyboard is in a text box (there it would be typed). Off: Esc, which ends a video's and a slide show's, then F11."""
        if not activate(w.hwnd):
            return failed(f"Windows didn't let me focus {w.title}, so I didn't press anything.")
        if filled(w.hwnd) == on:
            return done(f"{w.title} is {'full screen already' if on else 'not full screen'}.", verified=True, window=w.view())
        video = on and re.search(r"\S - YouTube(?! Music)\b", w.title) and await asyncio.to_thread(focus_editable) is False
        for key in (["f"] if video else [] if on else ["esc"]) + ["f11"]:
            press([key])
            for _ in range(15):
                await asyncio.sleep(FULL_TICK_S)
                if filled(w.hwnd) == on:
                    return done(("The video is full screen. “Exit full screen” or Esc ends it." if key == "f" else f"{w.title} is full screen." if on else "Left full screen."), verified=True, window=w.view())
        return done(f"I pressed F11 in {w.title}, but it is {'not' if on else 'still'} full screen.", verified=False, window=w.view())

    async def zoom(self, clicks, w):
        """Ctrl and the wheel over the middle of `w`: a bit nearer (1) or further (-1)."""
        l, t, r, b = w.rect
        user32.SetCursorPos((l + r) // 2, (t + b) // 2)
        _send([_key(0x11)])
        try:
            wheel(clicks)
        finally:
            _send([_key(0x11, True)])
        return done(f"Zoomed {'in' if clicks > 0 else 'out'} in {w.title}.", verified=None, window=w.view())

    async def radio(self, kind, on=None, run=None):
        """Bluetooth or Wi-Fi, by the switches Windows' own Settings use (2026-12-23: the screen agent clicked through Settings for it), read back. `on` None: only
        told. `run`: a stand-in for the self-check."""
        name, want = {"bluetooth": "Bluetooth", "wifi": "Wi-Fi"}[kind], "" if on is None else "On" if on else "Off"
        if on == "again":  # off, and on again
            r = await self.radio(kind, False, run)
            if not r["ok"]:
                return r
            was = r["text"].endswith("already.")  # (off before: said as that)
            await asyncio.sleep(0 if was else RADIO_GAP_S)
            r = await self.radio(kind, True, run)
            return done((f"{name} was off; it's on now." if was else f"{name} was switched off and is on again.") + (" Give it a few seconds to connect." if kind == "wifi" else ""), verified=True) if r["ok"] else \
                failed(f"I switched {name} off, and it didn't come on again: {r['text']} The switch is in Windows' quick settings (Windows key + A).")
        code, said, err = await (run or probes.run)("powershell", "-NoProfile", "-NonInteractive", "-Command",
                                                    RADIO_PS.replace("KIND", {"bluetooth": "Bluetooth", "wifi": "WiFi"}[kind]).replace("WANT", want), timeout=25)
        was, how, now = (said.strip().split("|") + ["", "", ""])[:3]
        if code != 0 or not now:
            return failed(f"I couldn't reach Windows' {name} switch" + (f": {err.strip().splitlines()[0][:160]}" if err.strip() else "."))
        if was == "none":
            return failed(f"Windows shows no {name} on this PC.")
        if on is None:
            return done(f"{name} is {'on' if now == 'On' else 'off'}.", verified=True)
        if was == want:
            return done(f"{name} was {want.lower()} already.", verified=True)
        return done(f"{name} is {want.lower()}.", verified=True) if now == want else \
            failed(f"Windows left {name} {now.lower()}" + (" and didn't allow me to switch it." if how != "Allowed" else "."))

    async def wifi_strength(self, run=None):
        """How strong the Wi-Fi is, as the bars Windows draws (2026-12-27). Not from netsh: that needs Windows' location permission, which these bars don't."""
        code, said, _ = await (run or probes.run)("powershell", "-NoProfile", "-NonInteractive", "-Command",
                                                  "$p = [Windows.Networking.Connectivity.NetworkInformation,Windows.Networking.Connectivity,ContentType=WindowsRuntime]::GetInternetConnectionProfile(); "
                                                  "if ($p -and $p.IsWlanConnectionProfile) { 'wifi|' + $p.GetSignalBars() } elseif ($p) { 'cable|' } else { 'none|' }", timeout=25)
        via, _, n = said.strip().partition("|")
        if code != 0 or via not in ("wifi", "cable", "none") or via == "wifi" and not n.isdigit():
            return failed("Windows didn't tell me how strong the Wi-Fi is.")
        if via != "wifi":
            return done("This PC isn't on Wi-Fi now: " + ("it's online another way, like a cable." if via == "cable" else "it isn't on any network."), verified=True)
        n = min(int(n), 5)
        how = "strong" if n >= 4 else "all right" if n == 3 else "weak" if n == 2 else "very weak"
        return done(f"Your Wi-Fi signal is {how}: {n} of 5 bars." + ("" if n > 2 else " Nearer to the router it should get better."), verified=True, bars=n)

    async def network_fault(self, run=None, online=None):
        """Which part of a slow or dropping connection is at fault (2026-12-27): PINGS test packets to the router and as many to the internet at once, and the Wi-Fi's
        bars. Read from Windows' own `ping`: only answers have a "TTL=", in every language. online: Monday's own look (HTTPS) just now: some networks answer no ping."""
        run = run or probes.run
        said = (await run("route", "print", "-4", "0.0.0.0", timeout=10))[1]
        gate = re.search(r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+(?:\.\d+){3})\s", said, re.M)
        ping = lambda at: run("ping", "-n", str(PINGS), "-w", "2000", at, timeout=PINGS * 3 + 5)  # noqa: E731
        near, far, wifi = await asyncio.gather(ping(gate[1]) if gate else asyncio.sleep(0, (1, "", "")), ping("1.1.1.1"), self.wifi_strength(run=run))
        tally = lambda r: (lambda ms: (len(ms), sum(ms) / max(1, len(ms))))([int(x) for x in re.findall(r"[=<](\d+)\s?ms\s+TTL=", r[1])])  # noqa: E731
        (n1, ms1), (n2, ms2) = tally(near), tally(far)
        bad = lambda n, ms, most: n <= PINGS * 0.8 or ms > most  # noqa: E731
        words = lambda n, ms: f"{PINGS - n} of {PINGS} test packets got lost" + (f" and an answer took {ms:,.0f} ms on average" if n else "")  # noqa: E731
        bars = wifi.get("bars")
        if not n1 and not n2 and not online:
            return done("Nothing gets through: " + ("neither your router nor the internet answers this PC. Look whether the router is on, then turn this PC's Wi-Fi off and on." if gate else
                        "this PC isn't connected to a router, by Wi-Fi or cable."), verified=True)
        if n1 and bad(n1, ms1, 100):
            why = "" if bars is None else (f" The signal itself is strong ({bars} of 5 bars), so something disturbs it: a router with too much to do, or other networks and devices nearby. Restart the router, or use its 5 GHz "
                                           "network or a cable." if bars >= 4 else f" The signal is only {bars} of 5 bars: nearer to the router, or with a cable, it gets better.")
            return done(f"The weak spot is between this PC and your router: {words(n1, ms1)} (a few ms is normal).{why}", verified=True)
        if not n2 and online:
            return done(("The way to your router is fine" if n1 else "The internet answers") + ", but the network you're on lets no test packets out to the internet, so I can't measure where it is slow. “how fast is my internet” measures what comes in.", verified=True)
        if bad(n2, ms2, 250):
            return done(("Your own network is fine; the trouble is beyond your router" if n1 else "The connection to the internet is bad") + f": on the way to the internet {words(n2, ms2)}. That is the router's line or your internet "
                        "provider: restart the router, and if it stays, ask them.", verified=True)
        return done(f"The connection looks fine right now: {'nothing' if n2 == PINGS else f'only {PINGS - n2} of {PINGS} test packets'} got lost on the way to the internet, and an answer took {ms2:,.0f} ms. If pages are still slow, it's the "
                    "site, or something here is loading a lot: “how fast is my internet” measures what comes in.", verified=True)

    async def network(self, run=None, online=None):
        """The network this PC is on, by Windows' own name for it, whether it reaches the internet (online: Monday's own look just now; None: as Windows last
        saw it), and this PC's address there (chat couldn't know: 2026-12-23)."""
        code, said, _ = await (run or probes.run)("powershell", "-NoProfile", "-NonInteractive", "-Command",
                                                  "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway } | ForEach-Object { "
                                                  "$_.InterfaceAlias + '|' + $_.NetProfile.IPv4Connectivity + '|' + @($_.IPv4Address)[0].IPAddress + '|' + $_.NetProfile.Name }", timeout=25)
        nets = [x for x in (ln.strip().split("|", 3) for ln in said.splitlines()) if len(x) == 4]
        if code != 0:
            return failed("Windows didn't tell me about the network.")
        return done("\n".join(f"You're on “{name}” over {via}, {'with' if (net == 'Internet' if online is None or online and len(nets) > 1 else online) else 'without'} internet. This PC's address there is {ip}." for via, net, ip, name in nets)
                    or "This PC isn't on any network now.", verified=True)

    async def theme(self, mode, winreg=None):
        """Windows in light or dark mode, its apps and its own bars (2026-12-23): the two values Settings writes, every window told, read back.
        `winreg`: a stand-in for the self-check, which tells nobody."""
        real, names = winreg is None, ("AppsUseLightTheme", "SystemUsesLightTheme")
        try:
            if real:
                import winreg
            at = (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", 0)

            def now():
                got = []
                with winreg.OpenKey(*at, winreg.KEY_READ) as k:
                    for n in names:
                        try:
                            got.append(bool(winreg.QueryValueEx(k, n)[0]))
                        except FileNotFoundError:
                            got.append(True)  # (never set: light, as Windows ships)
                return got
            if mode == "get":
                apps, bars = now()
                return done(f"{'Light' if apps else 'Dark'} mode is on in Windows." if apps == bars else f"Half and half: apps are {'light' if apps else 'dark'}, the taskbar and Start are {'light' if bars else 'dark'}.", verified=True)
            was, want = now(), mode == "light"
            if was == [want, want]:
                return done(f"It was already in {mode} mode.", verified=True)
            with winreg.OpenKey(*at, winreg.KEY_SET_VALUE) as k:
                for n in names:
                    winreg.SetValueEx(k, n, 0, winreg.REG_DWORD, int(want))
            if real:  # WM_SETTINGCHANGE to every window (HWND_BROADCAST): the taskbar and the apps redraw now, not at the next sign-in
                await asyncio.to_thread(_ask, 0xFFFF, 0x1A, 0, ctypes.cast(ctypes.c_wchar_p("ImmersiveColorSet"), ctypes.c_void_p))
            if now() != [want, want]:
                return failed(f"Windows didn't switch to {mode} mode.")
            before = "part light, part dark" if was[0] != was[1] else "light" if was[0] else "dark"
            return done(f"Windows is in {mode} mode now (it was {before}).", verified=True)
        except (ImportError, OSError) as e:
            return failed(f"Windows' light and dark mode can't be changed here: {e}")

    async def brightness(self, op, level=None, screen=None):
        """This laptop's own screen brighter or darker (2026-12-23: "lower the brightness to 30" went to the screen agent), read back: up or down (by `level`, else
        BRIGHT_STEP), set, max, min. A monitor on a cable isn't Windows' to change: said. `screen`: the self-check's stand-in, (read, set)."""
        def go():
            read, put = screen or _screen_light()
            was = read()
            if was is None:
                return failed("Windows can't change this screen's brightness: a monitor on a cable has its own buttons.")
            if op == "get":
                return done(f"The brightness is at {was}%.", verified=True)
            want = {"up": was + (level or BRIGHT_STEP), "down": max(BRIGHT_MIN, was - (level or BRIGHT_STEP)), "max": 100, "min": BRIGHT_MIN}.get(op, level)
            want = max(0, min(100, want))
            if want == was:
                return done(f"The brightness is already {was}%.", verified=True)
            put(want)
            end = time.monotonic() + 1.5
            while (now := read()) != want and time.monotonic() < end:
                time.sleep(0.05)
            return done(f"Brightness {was}% → {now}%.", verified=True) if now == want else failed(f"Windows left the brightness at {now}%.")
        try:
            return await asyncio.to_thread(go)
        except Exception as e:  # (no Windows, or its monitor service doesn't answer)
            return failed(f"The brightness can't be changed here: {type(e).__name__}.")

    async def app_volume(self, op, level, app):
        """One program's own volume in Windows' mixer (2026-12-24), read back; the PC's own stays as it is."""
        from . import media, mixer
        if re.search(r"\b(?:youtube|video|tab)$", app, re.I):  # ("mute this video": what plays in a browser; Windows only knows the whole browser's sound, and the answer names it)
            try:
                x = media.pick(await media.sessions(), "youtube")
            except (ImportError, OSError):
                x = None
            if not x:
                return failed(f"I see no video in a browser to {op}.")
            app = x["name"]
        name = next((v for v in media.APP_NAMES.values() if v.lower() == app.lower()), app[:1].upper() + app[1:])

        def work():
            word = re.sub(r"\W", "", app.lower())
            exes = media.exes_of(app) | {x for x in mixer.programs() if word in re.sub(r"\W", "", x) and ("webview" not in x or "webview" in word)}  # ("teams" is ms-teams.exe, "edge" msedge.exe, never msedgewebview2.exe inside other apps)
            was = mixer.app_volume(exes)
            if was is None:
                return None
            was = round(was * 100)
            if op in ("mute", "unmute"):
                return was, was, mixer.app_muted(exes, op == "mute")
            want = max(0, min(100, level if op == "set" else was + (level or VOLUME_STEP) * (1 if op == "up" else -1)))
            return was, round(mixer.app_volume(exes, want / 100) * 100), want
        try:
            got = await asyncio.to_thread(work)
        except (mixer.AudioError, OSError):
            return failed("Windows' volume mixer didn't answer.")
        if got is None:
            return failed(f"{name} isn't in Windows' volume mixer: it hasn't played any sound since it was opened, or it isn't open.")
        was, now, end = got
        if op in ("mute", "unmute"):
            ok = end == (op == "mute")
            return done(f"{name} is {'muted' if op == 'mute' else f'heard again, at {now}%'}." if ok else f"Windows didn't {op} {name}.", verified=ok)
        return done(f"{name}'{'' if name.endswith('s') else 's'} volume {was}% → {now}%. The PC's own volume stays as it is.", verified=now == end)

    async def volume(self, op, level=None):
        """Windows' own volume, exactly (2026-12-12, Phase 5; Blu's hands.js): set to a level, up or down VOLUME_STEP, mute and unmute as
        said (not a toggle), each read back and said with where it was ("Volume 40% → 30%"). Windows' volume keys when its speakers can't
        be read (no audio device, not Windows)."""
        from . import mixer
        try:
            was, muted = await asyncio.to_thread(mixer.master)
            if op == "get":
                return done(f"The volume is at {was}%" + (", and muted." if muted else "."), verified=True)
            if op == "mute":
                now, m = await asyncio.to_thread(mixer.master, None, True)
                return done("Muted." if m else "Windows didn't mute.", verified=m)
            if op == "unmute":
                now, m = await asyncio.to_thread(mixer.master, None, False)
                return done(f"Unmuted (volume {now}%)." if not m else "Windows didn't unmute.", verified=not m)
            want = level if op == "set" else was + (level or VOLUME_STEP) * (1 if op == "up" else -1)
            now, m = await asyncio.to_thread(mixer.master, want, False if muted and op != "down" else None)  # (louder from mute: heard)
            return done(f"Volume {was}% → {now}%" + (" (it's muted)." if m else "."), verified=now == max(0, min(100, round(want))))
        except (mixer.AudioError, OSError):
            pass  # (no speakers Windows can read: its volume keys, as before)
        if op == "get":
            return failed("Windows doesn't say how loud it is: I found no speakers it can read.")
        if op == "set":
            tap(VK["volume_down"], 50)  # Windows' volume keys move 2 points each: to 0, then up
            tap(VK["volume_up"], round((level or 0) / 2))
            return done(f"Volume set to about {level}% (Windows' volume keys move in steps of 2).", verified=None)
        vk = {"up": "volume_up", "down": "volume_down", "mute": "volume_mute", "unmute": "volume_mute"}[op]
        tap(VK[vk], max(1, round((level or VOLUME_STEP) / 2)) if op in ("up", "down") else 1)
        return done({"up": "Volume up.", "down": "Volume down.", "mute": "Toggled mute.", "unmute": "Toggled mute."}[op], verified=None)

    async def sound_to(self, to=None, mixer=None):
        """Every app's sound comes out of `to` from now on ("headphones", "speakers", "screen", a part of a name; None: the other one), read back
        (2027-01-01: "play sound through my headphones" played a track of that name). mixer: a stand-in for the self-check."""
        if mixer is None:
            from . import mixer
        try:
            rows = await asyncio.to_thread(mixer.outputs)
            now = next((r["name"] for r in rows if r["default"]), None)
            if not now:
                return failed("Windows has nothing to play sound through right now.")
            fit = [r for r in rows if re.search(mixer.OUTPUTS.get(to) or re.escape(to), r["name"], re.I)] if to else [r for r in rows if not r["default"]]
            others = [r["name"] for r in rows if not r["default"]]
            if not fit:
                return failed((f"Windows sees no {to} right now" if to else "There is nothing else to switch to") + f", so the sound stays on {now}."
                              + (f" It could also go to {' or '.join(others)}." if others else " Plug them in or connect them by Bluetooth, then say it again." if to != "screen" else ""))
            if any(r["default"] for r in fit):
                return done(f"The sound already comes out of {now}.", verified=True)
            if len(fit) > 1:
                return failed(f"Which one: {' or '.join(r['name'] for r in fit)}? Say it like “switch the sound to {fit[0]['name'].split(' (')[0].lower()}”, or pick it in Windows' sound settings.")
            await asyncio.to_thread(mixer.use_output, fit[0]["id"])
            now = next((r for r in await asyncio.to_thread(mixer.outputs) if r["default"]), None)
        except (mixer.AudioError, OSError) as e:
            return failed(f"Windows didn't let me switch the sound: {short(e)}")
        if not now or now["id"] != fit[0]["id"]:
            return failed(f"I asked Windows for {fit[0]['name']}, and the sound stayed on {now['name'] if now else 'nothing'}.")
        return done(f"The sound comes out of {now['name']} now.", verified=True)

    async def mic(self, op, mixer=None):
        """The microphone muted or on again in Windows, for every app, read back (2026-12-27). mixer: a stand-in for the self-check."""
        if mixer is None:
            from . import mixer
        want = op == "mute"
        try:
            was = await asyncio.to_thread(mixer.mic_muted)
            if was is None:
                return failed("Windows shows no microphone on this PC.")
            now = was if was == want else await asyncio.to_thread(mixer.mic_mute, want)
        except (mixer.AudioError, OSError) as e:
            return failed(f"Windows didn't let me {op} the microphone: {short(e)}")
        if now != want:
            return failed(f"I asked Windows to {op} the microphone, and it left it {'muted' if now else 'on'}.")
        already = " already" if was == want else ""
        return done(f"The microphone is muted in Windows{already}: no app hears you, and I don't either. Type “unmute my microphone” to turn it on again." if want else f"The microphone is on in Windows{already}.", verified=True)

    async def media(self, op):
        tap(VK[{"next": "next_track", "previous": "prev_track"}.get(op, "play_pause")])
        return done({"next": "Skipped to the next track.", "previous": "Went back a track."}.get(op, "Toggled play/pause."), verified=None)

    async def lock(self):
        user32.LockWorkStation()
        return done("Locked the computer.", verified=None)

    async def move_mouse(self, x=None, y=None, target=None, w=None):
        """To screen pixel (x, y), or onto something by its label. Verified by reading the cursor back."""
        if target:
            w = w or self.front()
            pt = await self.point_of(target, w) if w else None
            if not pt:
                return failed(f"I couldn't find “{target}” on the screen.{self.unseen()}")
            x, y = pt
        user32.SetCursorPos(int(x), int(y))
        at = cursor()
        return done(f"Moved the mouse to {target or f'{int(x)}, {int(y)}'}.", verified=abs(at[0] - x) <= 2 and abs(at[1] - y) <= 2)

    async def point_of(self, ref, w):
        """Screen point of "x, y" or of something by its label (UI Automation bounds when given, else OCR)."""
        m = re.fullmatch(r"\s*(\d{1,5})\s*[, ]\s*(\d{1,5})\s*", str(ref))
        if m:
            return int(m[1]), int(m[2])
        hit = await self.find(ref, w)
        if not hit:
            return None
        if "point" in hit:
            return hit["point"]
        e = hit["element"]
        box = e.get("frame") or e.get("bounds") or e.get("rect")
        if isinstance(box, dict) and {"x", "y", "width", "height"} <= set(box):
            return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        img, to_screen = await self.capture(w)  # the element has no coordinates: find its text on the window instead
        t = find_text(await ocr(img), ref)
        return to_screen(t["x"] + t["w"] / 2, t["y"] + t["h"] / 2) if t else None

    async def drag(self, source, target, w=None):
        w = w or self.front()
        if not w:
            return failed("No app window is open to drag in.")
        a, b = await self.point_of(source, w), await self.point_of(target, w)
        if not a or not b:
            return failed(f"I couldn't find “{source if not a else target}” in {w.title}.{self.unseen()}", window=w.view())
        if not activate(w.hwnd):
            return failed(f"Windows didn't let me focus {w.title}, so I didn't drag anything.")
        drag_path(a, b)
        return done(f"Dragged “{source}” to “{target}” in {w.title}. (I can't tell from here whether the app accepted the drop.)",
                    verified=None, window=w.view())

    async def copy_file(self, path):
        """The file itself on the clipboard: a picture as a picture (it pastes into a chat, a document or Paint), any other as Explorer copies one."""
        from . import files
        if files.secret(str(path)):
            return failed(f"{os.path.basename(path)} is where I don't look: keys and passwords.")

        def put():
            try:
                from PIL import Image, ImageOps
                with Image.open(path) as im:
                    set_clipboard_picture(ImageOps.exif_transpose(im).convert("RGB"))
                return CF_DIB
            except (ImportError, OSError):  # (no picture, or one PIL can't read)
                raw = _hdrop(path)
                _put_clipboard(CF_HDROP, ctypes.create_string_buffer(raw, len(raw)), "file")
                return CF_HDROP
        fmt = await asyncio.to_thread(put)
        return done(f"Copied {os.path.basename(path)}: press Ctrl+V where you want it.", verified=bool(user32.IsClipboardFormatAvailable(fmt)))

    async def clipboard(self, op, text=None):
        """get: what the clipboard holds (never read out if it looks like a password or key); set: put text on it; link: the address of the page in front; clear: nothing left to paste."""
        if op == "set":
            if looks_secret(text):
                return failed("That looks like a password, card number or key, and Monday never puts those on the clipboard.")
            set_clipboard(text)
            return done(f"Copied “{text[:80]}” to the clipboard.", verified=clipboard_text() == text)
        if op == "link":  # the address of the page in front: an address asked for by name is copied as it is
            u, bad = await self.this_page()
            if bad:
                return bad
            set_clipboard(u)
            from urllib.parse import urlsplit
            return done(f"Copied the link of this page on {urlsplit(u).hostname}.", verified=clipboard_text() == u)  # (the address only on the clipboard: one can hold a sign-in, and an answer is said and kept)
        if op == "clear":
            _open_clipboard()
            try:
                user32.EmptyClipboard()
            finally:
                user32.CloseClipboard()
            return done("The clipboard is empty now. What was copied earlier can still be in the clipboard history.", verified=clipboard_text() is None)
        t = clipboard_text()
        if t is None:
            return done("The clipboard holds no text.", verified=True, clipboard=None)
        if looks_secret(t):
            return done("The clipboard holds something that looks like a password, card number or key, so I won't read it out.",
                        verified=True, clipboard="(hidden)")
        return done(f"On the clipboard ({len(t)} characters):\n{t[:1500]}", verified=True, clipboard=t[:1500])

    async def transfer(self, source, target, what=""):
        """Copy from one app into another (the owner, 2026-10-24: "copy this from ChatGPT and paste it on other application"): what is
        selected in `source` (Ctrl+C there; "everything": Ctrl+A first), else its own Copy button under its newest answer (ChatGPT's,
        Claude's: "the last answer" goes straight there), pasted into `target` (opened if it isn't; in an editor whose document holds
        text, a new document: typing_target) and read back there. What was meant is never guessed: with nothing selected and no Copy
        button, it says so and nothing is pasted."""
        w, app = await self.target_window(source)
        name = (app or {}).get("name") or source
        if not w:
            return failed(f"{name} isn't open, so there was nothing to copy from it.")
        if not activate(w.hwnd):
            return failed(f"Windows didn't let me bring {w.title} forward, so nothing was copied.")
        mark = f"(monday {time.time_ns()})"  # the clipboard before Ctrl+C: still this after it, nothing was selected there
        before = await asyncio.to_thread(clipboard_text)
        await asyncio.to_thread(set_clipboard, mark)
        text, how = None, "the selected words"
        if not LAST_ANSWER.search(what or ""):
            if WHOLE.search(what or ""):
                press(["ctrl", "a"])
                await asyncio.sleep(0.1)
                how = "everything"
            press(["ctrl", "c"])
            text = await self._copied(mark)
        if text is None:  # nothing selected, or its last answer asked for: the app's own Copy button under its newest answer
            text, how = await self._copy_button(w, mark), "its last answer (its own Copy button)"
        if text is None:
            await asyncio.to_thread(set_clipboard, before or "")  # (the owner's own text back on the clipboard)
            return failed(f"Nothing is selected in {name}, and I found no Copy button there for its last answer, so nothing was pasted. "
                          f"Select the words in {name} and ask again.")
        if looks_secret(text):
            return failed(f"What I copied from {name} looks like a password, card number or key, and Monday never pastes those.")
        r = await self.open(target)  # (brought forward when it is already open)
        if not r.get("ok"):
            return r
        tw, bad = await self.typing_target(target)
        if bad:
            return bad
        put = await self.type(text, w=tw)
        return {**put, "text": f"Copied {how} from {name} ({len(text)} characters). {put['text']}"}

    async def _copied(self, mark):
        """The clipboard's text once it is something other than `mark` (what a Ctrl+C or a Copy button put there), or None."""
        end = time.monotonic() + COPY_WAIT_S
        while time.monotonic() < end:
            await asyncio.sleep(0.05)
            t = await asyncio.to_thread(clipboard_text)
            if t and t != mark and t.strip():
                return t
        return None

    async def _copy_button(self, w, mark):
        """The window's own Copy button under its newest answer (the bottom-most one: ChatGPT and Claude show one per answer), pressed.
        -> what it put on the clipboard, or None."""
        els = [e for e in await self.elements(w, query="copy") if COPY_BUTTON.match((e.get("name") or "").strip())
               and (e.get("role") or "Button") in ("Button", "MenuItem", "Hyperlink")]
        if not els:
            return None
        e = max(els, key=lambda e: ((e.get("frame") or {}).get("y") or 0))
        try:
            await self.driver.call("click", {"pid": w.pid, "element_token": e["element_token"]})
        except ComputerError:
            return None
        return await self._copied(mark)

    async def processes(self, query=None, sort="memory", limit=10, close=False):
        """What's running: the top processes by memory or CPU, or whether a given app is running. close: they asked to close the heaviest one: it is named, never picked."""
        titles = {x.pid: x.title for x in windows()}
        if query:  # names first (~10 ms), then memory for the matches alone
            hits = process_matches(query, process_table(memory=False), titles, loose=True)
            if not hits:
                return done(f"No, {query} isn't running.", verified=True, running=False, processes=[])
            for x in hits:
                x["mb"] = rss_mb(x["pid"])
            mb = sum(x["mb"] for x in hits)
            wins = [titles[x["pid"]] for x in hits if x["pid"] in titles][:3]
            # window titles in a sentence of their own: the spoken line (its first sentence) never reads out "Inbox - me@…"
            return done(f"Yes, {query} is running: {len(hits)} process{'es' if len(hits) != 1 else ''} using {mb:.0f} MB."
                        + (f" Windows: {', '.join(wins)}." if wins else ""), verified=True, running=True, processes=hits[:20])
        if sort in ("slow", "battery", "heat"):  # (the processor and who keeps it busy over the same second; three for the battery: one alone is chance)
            over = 1.0 if sort == "slow" else 3.0
            busy, procs = await asyncio.gather(asyncio.to_thread(psutil.cpu_percent, over), asyncio.to_thread(process_table, True, True, over))
        else:
            procs = await asyncio.to_thread(process_table, sort == "cpu")  # every process's memory: off the event loop
        key = "cpu" if sort == "cpu" else "mb"
        # group by name: Chrome's 30 helper processes are one app to the owner
        groups = {}
        for x in procs:
            g = groups.setdefault(x["name"].lower(), {"name": x["name"], "count": 0, "mb": 0.0, "cpu": 0.0})
            g["count"] += 1
            g["mb"] += x["mb"]
            g["cpu"] += x.get("cpu", 0.0)
        if sort in ("battery", "heat"):
            wear = await asyncio.to_thread(battery_wear) if sort == "battery" else None
            return done(battery_words(busy, by_app(procs).values(), psutil.sensors_battery(), wear), verified=True)
        if sort == "full":
            m = psutil.virtual_memory()
            return done(("I closed nothing yet: say which one, like “close Spotify”. " if close else "") + memory_words(m.available / 2**30, m.total / 2**30, by_app(procs).values()), verified=True)
        if sort == "slow":
            groups = by_app(procs)
            m, d, b = psutil.virtual_memory(), shutil.disk_usage(os.environ.get("SystemDrive", "C:") + os.sep if sys.platform == "win32" else "/"), psutil.sensors_battery()
            return done(slow_words(busy, m.available / 2**30, m.total / 2**30, groups.values(), d.free / 2**30, (time.time() - psutil.boot_time()) / 86400, bool(b and not b.power_plugged)), verified=True)
        top = sorted(groups.values(), key=lambda g: g[key], reverse=True)[:limit]
        rows = [f"{g['name']}" + (f" ×{g['count']}" if g["count"] > 1 else "") + f" · {g['mb']:.0f} MB" + (f" · {g['cpu']:.0f}% CPU" if key == "cpu" else "")
                for g in top]
        return done(f"{len(procs)} processes running. Top by {'CPU' if key == 'cpu' else 'memory'}:\n" + "\n".join(f"• {r}" for r in rows),
                    verified=True, processes=top)

    def to_kill(self, target):
        return [x for x in process_matches(target, process_table(memory=False), {x.pid: x.title for x in windows()}) if x["pid"] != os.getpid()]

    def kill_brief(self, target):
        """What a force close would end, for its card; None when nothing by that name runs."""
        hits = self.to_kill(target)
        return f"Ends {', '.join(dict.fromkeys(x['name'] for x in hits))} ({len(hits)} process{'es' if len(hits) != 1 else ''}). What isn't saved there is lost." if hits else None

    async def kill(self, target):
        """Force-close an app's processes (the permission engine asks first). Windows' own processes never."""
        hits = self.to_kill(target)
        if not hits:
            return failed(f"{target} isn't running.")
        from .router import CRITICAL_UNIX  # macOS' and Linux's own (router rules first; this checks again at the moment of acting)
        crit = [x["name"] for x in hits if x["name"].lower() in CRITICAL_PROCESSES or x["name"].lower() in CRITICAL_UNIX]
        if crit:
            return failed(f"{crit[0]} is part of {'Windows' if sys.platform == 'win32' else 'the system'}, and Monday never force-closes it.")
        gone = []
        for x in hits:
            try:
                psutil.Process(x["pid"]).kill()
                gone.append(x["pid"])
            except psutil.NoSuchProcess:
                gone.append(x["pid"])
            except psutil.Error:
                pass
        end = time.monotonic() + 3
        alive = gone
        while alive and time.monotonic() < end:
            await asyncio.sleep(POLL_S)
            alive = [pid for pid in gone if psutil.pid_exists(pid)]
        if alive or len(gone) < len(hits):
            left = len(hits) - len(gone) + len(alive)
            return failed(f"I couldn't end {target}: {left} of its {len(hits)} process{'es' if len(hits) != 1 else ''} still run{'s' if left == 1 else ''} "
                          "(Windows refuses when an app runs as administrator).")
        return done(f"Force-closed {target} ({len(gone)} process{'es' if len(gone) != 1 else ''}).", verified=True)

    async def inspect(self, target=None):
        """The controls a window exposes through UI Automation: its buttons, fields, menus, links, tabs."""
        w, app = await self.target_window(target)
        if not w:
            return failed(f"{(app or {}).get('name') or target or 'That window'} isn't open.")
        els = await self.elements(w)
        if not els:
            return failed(f"{w.title} exposes no UI Automation controls (web pages in Chrome don't; I can still read it through the screen).",
                          window=w.view())
        by = {}
        for e in els:
            name = (e.get("name") or "").strip()
            if name and e.get("role") in ("Button", "Edit", "MenuItem", "Hyperlink", "CheckBox", "ComboBox", "TabItem", "ListItem",
                                          "RadioButton", "Document", "TreeItem", "Text"):
                by.setdefault(e["role"], [])
                if name not in by[e["role"]]:
                    by[e["role"]].append(name)
        lines = [f"{role} ({len(names)}): " + ", ".join(names[:12]) + ("…" if len(names) > 12 else "") for role, names in by.items()]
        return done(f"{w.title} has {len(els)} controls:\n" + "\n".join(f"• {l}" for l in lines), verified=True, window=w.view(),
                    controls={r: n[:40] for r, n in by.items()})

    async def saw_text(self, w, text):
        """True when the window now shows `text` (a control's value first, else OCR), False when it doesn't, None when
        there's nothing to compare (very short text) or the window can't be read."""
        if len(_norm(text)) < 3:
            return None
        for wait in SAW_WAITS_S:  # the app takes the keys a moment after they are sent: a few quick looks at its controls before OCR (~2 s)
            await asyncio.sleep(wait)
            els = await self.elements(w, limit=150)
            if any(seen(text[:60], e.get("value") or "") for e in els):
                return True
            if not any(e.get("role") in ("Document", "Edit") for e in els):
                break  # no control that holds text: only the pixels can tell
        try:
            img, _ = await self.capture(w)
            lines = await ocr(img)
        except (ComputerError, OSError):
            return None
        return bool(seen(text[:60], " ".join(ln["text"] for ln in lines)))

    async def save(self, path=None, overwrite=False, w=None):
        """Ctrl+S in the front app. When it asks where (a Save dialog), type the full path, press Enter, and verify the
        file is on disk. A file that already exists is only replaced when the owner approved it (overwrite)."""
        w = w or self.front()
        if not w:
            return failed("No app window is open to save.")
        if not activate(w.hwnd):
            return failed(f"Windows didn't let me focus {w.title}, so I didn't save anything.")
        t0 = time.time()
        press(["ctrl", "shift", "s"] if path else ["ctrl", "s"])  # "save as <name>" must ask where, even for a named file
        dlg = await self.wait_dialog(SAVE_DIALOG)
        if not dlg and path:  # some apps have no Ctrl+Shift+S: plain Ctrl+S asks for untitled documents
            press(["ctrl", "s"])
            dlg = await self.wait_dialog(SAVE_DIALOG)
        if not dlg:
            if path:
                return failed(f"{w.title} didn't open a Save dialog, so I couldn't save it as {Path(path).name}.", window=w.view(), since=t0)
            if not dialog_of(w.hwnd):
                return done(f"Pressed Ctrl+S in {w.title}. It didn't ask for a name; I can't see from here whether it saved.", verified=None, window=w.view())
        if not path:  # (a dialog, or a box of the app's own kind, as Office's: said as saved until 2026-12-23)
            return {"ok": False, "verified": False, "needs": "file name", "window": w.view(),
                    "text": f"{w.title} is asking where to save. Say “save it as notes.txt” (or type a name in the dialog)."}
        # by the box's own handles, no keys: typed blind, half a path and its Enter went into the chat the owner had clicked on (2026-12-22)
        if not fill_save_box(dlg, str(path)):
            return failed(f"I couldn't fill in {w.title}'s Save box, so nothing was saved. It is still open.", window=w.view(), since=t0)
        final = Path(path) if Path(path).suffix else Path(str(path) + ".txt")  # Notepad-style apps add their extension
        end = time.monotonic() + SAVE_WAIT_S
        while time.monotonic() < end:
            await asyncio.sleep(POLL_S)
            hwnd, title, cls = foreground_raw()
            if cls == "#32770" and hwnd != dlg and re.search(r"confirm|replace|already exists", title, re.I):
                if not overwrite:  # a surprise overwrite prompt: never answer yes on the owner's behalf
                    tap(VK["esc"])
                    await asyncio.sleep(0.2)
                    tap(VK["esc"])
                    return failed(f"{Path(path).name} already exists, so I cancelled instead of replacing it.", window=w.view())
                press(["alt", "y"])
            for f in (Path(path), final):
                if f.exists() and f.stat().st_mtime >= t0 - 1:
                    return done(f"Saved {f}.", verified=True, path=str(f), window=w.view())
        return done(f"Put {path} into the Save dialog, but no file appeared within {SAVE_WAIT_S:g}s.", verified=False, window=w.view(), since=t0)

    async def wait_dialog(self, rx, timeout=3.0):
        """The hwnd of a dialog (#32770) whose title matches rx, once it's in front, else None."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            hwnd, title, cls = foreground_raw()
            if cls == "#32770" and rx.search(title or ""):
                return hwnd
            await asyncio.sleep(0.1)
        return None

    # -- observe (for a model choosing the next step) ------------------------------------------------------------------
    async def observe(self, max_elements=80, max_lines=50, w=None):
        """A compact, numbered view of a window (the front one unless told): UIA elements (E#) and, when those are few, OCR lines (T#)."""
        w = w or self.front()
        if not w:
            return {"window": None, "text": "No app window is open.", "targets": {}}
        els = [e for e in await self.elements(w, limit=MAX_ELEMENTS) if (e.get("name") or e.get("value"))]
        interesting = ("Button", "Hyperlink", "MenuItem", "TabItem", "ListItem", "Edit", "ComboBox", "CheckBox", "RadioButton", "Document", "TreeItem")
        els = sorted(els, key=lambda e: (e.get("role") not in interesting))[:max_elements]
        targets, rows = {}, []
        for i, e in enumerate(els, 1):
            targets[f"E{i}"] = {"element": e}
            val = f" = {str(e.get('value'))[:60]!r}" if e.get("value") else ""
            rows.append(f"E{i} {e.get('role')} {str(e.get('name') or '')[:70]!r}{val}")
        if len(els) < 8 and self.may_look():
            try:
                img, to_screen = await self.capture(w)
            except ComputerError as e:
                if not window_gone(e):
                    raise
                return {"window": None, "text": "The window closed before I could read it.", "targets": {}}
            for j, ln in enumerate([l for l in await ocr(img) if len(l["text"].strip()) > 1][:max_lines], 1):
                targets[f"T{j}"] = {"point": to_screen(ln["x"] + ln["w"] / 2, ln["y"] + ln["h"] / 2), "text": ln["text"]}
                rows.append(f"T{j} text {ln['text'][:90]!r}")
        others = [x.title for x in windows() if x.hwnd != w.hwnd and not self.is_own(x)][:8]
        text = (f"Front window: {w.title!r} ({w.process})\nOther windows: {others}\nTargets:\n" + "\n".join(rows))
        return {"window": w, "text": text, "targets": targets, "others": others}

    async def act_on(self, target, w, kind, **kw):
        """Click/type on an observed target id (E#/T#)."""
        if "element" in target:
            e = target["element"]
            if kind == "type":
                if self.fills(e):
                    try:
                        await self.driver.call("set_value", {"pid": w.pid, "element_token": e["element_token"], "value": kw["text"]})
                        return done(f"Typed into “{e.get('name')}”.", verified=None)
                    except ComputerError:
                        pass  # (no value of its own to set: clicked and typed)
                await self.driver.call("click", {"pid": w.pid, "element_token": e["element_token"], "delivery_mode": "foreground"})
                if not self.fills(e):
                    press(["ctrl", "end"])
                await asyncio.to_thread(type_unicode, kw["text"])
                return done(f"Typed into “{e.get('name')}”.", verified=None)
            args = {"pid": w.pid, "element_token": e["element_token"], "button": kw.get("button", "left"), "count": kw.get("count", 1)}
            try:
                await self.driver.call("click", args)
            except ComputerError as err:
                if "background" not in str(err).lower():
                    raise
                await self.driver.call("click", {**args, "delivery_mode": "foreground"})
            return done(f"Clicked “{e.get('name')}”.", verified=None)
        if not activate(w.hwnd):
            return failed(f"Windows didn't let me focus {w.title}, so I didn't click anything.", window=w.view())
        click_at(*target["point"], button=kw.get("button", "left"), count=kw.get("count", 1))
        if kind == "type":
            await asyncio.to_thread(type_unicode, kw["text"])
            return done(f"Typed into the field at “{target['text']}”.", verified=None)
        return done(f"Clicked “{target['text']}”.", verified=None)

    async def close_driver(self):
        await self.driver.close()


if __name__ == "__main__":  # python -m core.computer [--live]
    assert window_gone(ComputerError("No window with window_id 199546 exists. Call list_windows({\"pid\": 29132}) for candidates."))
    _apps = [["WhatsApp", True, ("store", "k", "State")], ["Notion", False, ("user", "k", "n")], ["Microsoft OneDrive", True, ("user", "k", "o")], ["Microsoft OneDrive Sync Service", True, ("user", "k", "s")],
             ["Norton Security", True, ("all", "k", "x")], ["Mail Pro", True, ("user", "k", "m")], ["Mail Lite", True, ("user", "k", "l")]]  # (stand-ins: never the owner's own list)
    _sw = lambda n, on, write=lambda w, on: next(r for r in _apps if r[2] == w).__setitem__(1, on): startup_switch(n, on, lambda: _apps, write)  # noqa: E731
    for _n, _on, _ok, _want in (("whats app", False, True, "WhatsApp no longer starts with Windows"), ("whatsapp", False, True, "was already switched off"), ("Notion", True, True, "Notion starts with Windows from now on."),
                                ("onedrive", False, True, "Microsoft OneDrive no longer starts"), ("norton", False, False, "only an administrator"), ("mail", False, False, "Which one: Mail Lite, Mail Pro?"),
                                ("zoom", False, False, "isn't in Windows' start-up list"), ("", False, False, "isn't in")):
        _got = _sw(_n, _on)
        assert _got["ok"] is _ok and _want in _got["text"], (_n, _got)
    assert _apps[3][1] and _apps[4][1] and "still has Mail Pro switched on" in _sw("mail pro", False, lambda w, on: None)["text"], "only the one named; what Windows didn't take is not said as done"
    for _said, _rx in (("what windows version do i have?", r"^Windows \d+ .*build \d+"), ("what processor do I have", r"\d+ cores\.$"), ("what's my graphics card", r"\w+\.$"),
                       ("what's my screen resolution", r"^\d{3,} × \d{3,} at"), ("how long has my laptop been on", r"^Windows last started on "), ("which laptop do I have", r"\w+\.$"),
                       ("when did I last restart my pc", r"^Windows last started on "), ("when did I last restart?", r"^Windows last started on "), ("what are my laptop's specs", r"(?s)^• Model: .*Memory: \d+ GB\.$"),
                       ("is my windows 64 bit", r"^Windows \d+ .*(?:64|32)-bit"), ("how many cores do I have", r"\d+ cores\.$"), ("how many monitors do i have", r"^(?:One screen is on:|\d screens are on; the main one is) \d+ × \d+ at \d+ Hz\.$"),
                       ("do i have a touch screen", r"^(?:Yes|No), Windows sees"), ("do i have an ssd", r"^(?:The disk is |\d+ disks are connected: |Windows names)"), ("what is my computer name", r"^In your network .* is called .+\. It is a .+\.$"),
                       ("when was my last restart", r"^Windows last started on "), ("when did i last shut down my laptop", r"^Windows last started on "), ("do i have a graphics card", r"\w+\.$"), ("what apps start with my pc", r"^(?:\d+ start|Nothing s)"), ("which apps start with windows", r"^(?:\d+ start|Nothing starts) with Windows"), ("what are my startup apps?", r"^(?:\d+ start|Nothing starts) with Windows"),
                       ("show me the programs that run when I turn my laptop on", r"^(?:\d+ start|Nothing starts) with Windows"), ("how old is this laptop", r"^Windows doesn't know when .* on \d+ \w+ \d{4}\.$")):
        assert sys.platform != "win32" or re.search(_rx, pc_fact(_said) or ""), (_said, pc_fact(_said))
    assert sys.platform != "win32" or all(pc_fact(x, {"temp": 47.0}).startswith("The graphics card is at 47 °C.") for x in ("how hot is my laptop", "what is my cpu temperature"))
    for _said in ("stop whatsapp from starting with windows", "add chrome to my startup apps", "turn off startup apps", "how old is the universe", "how much ram do I have", "system status", "cpu usage", "what's my cpu usage", "what is using my cpu", "which windows are open", "how much battery is left", "what gpu load do I have", "",
                  "what's the temperature", "how hot is it outside", "when does the meeting start", "amount specification"):
        assert pc_fact(_said) is None, (_said, pc_fact(_said))
    # who uses the camera and the microphone, and what makes the sound (2026-12-29)
    assert all(fact_kind(x) == "users" and "microphone" in used_words(x, {}) for x in ("who can hear me", "is anyone listening to me", "can anyone hear me right now?", "who is listening"))
    assert not any(fact_kind(x) for x in ("can you hear me", "who can hear me in the next room", "is anyone listening to music", "who is listening to this song"))
    assert used_words("which app is using my camera").startswith("Windows keeps who uses the camera in a file") and used_words("who is using my mic", {}).startswith("No app has your microphone open")
    assert used_words("who is using my mic", {"monday.exe": 0}).startswith("Only I have your microphone open") and used_words("who is using my mic", {"zoom.exe": 0, "monday.exe": 0}).startswith("Zoom has your microphone open right now. So do I, to hear my name.")
    _s = lambda exe, p: type("S", (), {"exe": exe, "pid": 0, "peak": lambda self: p})()  # noqa: E731
    assert loud_now(lambda: [_s("spotify.exe", 0.4), _s("chrome.exe", 0.0)], 2, 0) == {"spotify.exe": 0} and loud_words({}).startswith("No program") and loud_words({"chrome.exe": 0}).startswith("Chrome is making the sound. In a browser")
    assert [fact_kind(x) for x in ("is there a windows update", "are there any windows updates", "is my pc up to date", "when did windows last update")] == ["update"] * 4 and not fact_kind("is my report up to date") and not fact_kind("update windows")
    assert [fact_kind(x) for x in ("do i have a camera", "what microphones do i have", "is my webcam connected", "is my printer online", "do i have a printer", "what usb devices are connected", "does this laptop have a camera")] == ["plugged"] * 7
    assert not any(fact_kind(x) == "plugged" for x in ("do i have a camera app", "is my camera working", "is my printer out of ink", "which camera should i buy", "do i have a printer cable somewhere", "is my camera in use", "which printer do i have", "how do i connect a camera", "is the camera on"))
    assert plugged_words("is my printer online", [("Lamp 200", True, True), ("Kite 7", False, False)]) == "Windows calls Lamp 200 offline: it is switched off or not reachable right now. It also has Kite 7."
    assert "doesn't call it offline" in plugged_words("is my printer online", [("Lamp 200", True, False)]) and plugged_words("do i have a printer", []).startswith("Windows has no printer,")
    assert plugged_words("do i have a camera", ["Kite Cam"]) == "One camera is connected: Kite Cam." and plugged_words("what usb devices are connected", ["A", "B"]) == "2 USB devices are connected: A, B." and plugged_words("do i have a mic", []).startswith("No microphone")
    assert pc_fact("what's my username").startswith("You're signed in to Windows as ") and not fact_kind("what's my name")
    assert pc_fact("which printer do I have").startswith("Windows ") and pc_fact("what's my keyboard layout").startswith("The keyboard is on ") and "ight light" in pc_fact("is night light on")
    _list = lambda: iter([{"DisplayName": "Kite Lamp Helper", "DisplayVersion": "9"}, {"DisplayName": "Kite Lamp", "DisplayVersion": "2.1", "InstallDate": "20261229", "EstimatedSize": 2048}, {"DisplayName": "Hidden Kite", "SystemComponent": 1}])  # noqa: E731
    assert installed_app("kite lamp", _list, lambda: []) == ("Kite Lamp", "2.1", "20261229", 2048) and installed_app("hidden kite", _list, lambda: []) is None and installed_app("kit", _list, lambda: []) is None
    assert _real_day("20261229") == "20261229" and _real_day("20122026") == "" == _real_day("") == _real_day("20261340")
    two_ = lambda: [{"DisplayName": "Lamp Launcher", "DisplayVersion": "3"}, {"DisplayName": "Lamp 4.1 (64-bit)", "DisplayVersion": "4.1"}, {"DisplayName": "My Lamp", "DisplayVersion": "1"}]  # noqa: E731
    assert installed_app("lamp", two_, lambda: [])[1] == "4.1" and installed_app("lamp launcher", two_, lambda: [])[1] == "3", "the program, not its launcher"
    assert installed_app("lamp", lambda: [], lambda: [("Kite.1Clamps", "8.1")]) is None and installed_app("kitebird", lambda: [], lambda: [("99.KiteBirdDesktop", "2.0")])[1] == "2.0", "whole words of its name"
    assert installed_app("moss tern", lambda: [], lambda: [("12.MossTernDesktop", "3.0")]) == ("Moss Tern", "3.0", "", 0) and installed_app("", _list) is None
    _at = lambda **k: app_folder("Kite Lamp", lambda: [{"DisplayName": "Kite Lamp Helper", "InstallLocation": os.sep}, {"DisplayName": "Kite Lamp ", **k}])  # noqa: E731
    _here = os.path.dirname(os.path.abspath(__file__)) if os.path.isdir(os.path.dirname(os.path.abspath(__file__))) else os.getcwd()
    assert _at(InstallLocation=f'"{_here}"') == _at(DisplayIcon=f'"{os.path.join(_here, "kite.exe")}",0') == os.path.normpath(_here) and _at() is None and _at(InstallLocation="Q:\\no\\such") is None and _at(InstallLocation=os.path.splitdrive(_here)[0] + os.sep) is None
    _was, globals()["installed_app"] = installed_app, lambda x: ("Kite Lamp", "2.1", "20261229", 2048) if x == "kite lamp" else None
    try:
        assert [program_words(x) for x in ("which version of kite lamp do I have?", "when did I install kite lamp", "how much space does kite lamp take up", "when was kite lamp installed")] == \
            ["Kite Lamp: version 2.1.", _day := "Kite Lamp was installed or last updated on 29 December 2026, by Windows' own list.", "Kite Lamp takes about 2 MB, by Windows' own list.", _day]
        assert [program_words(x) for x in ("how big is the kite lamp app", "how big is kite lamp on my laptop")] == ["Kite Lamp takes about 2 MB, by Windows' own list."] * 2 and program_words("where is kite lamp installed").startswith("Windows' list doesn't say where Kite Lamp is")
        assert all(fact_kind(x) == "app" for x in ("where is the kite lamp app installed", "where did i install kite lamp", "which folder is kite lamp installed in")) and not any(fact_kind(x) for x in ("how big is kite lamp", "where is kite lamp", "how big is the sun", "how big is the moss app", "where is the heater installed"))
        assert fact_kind("what's my kite lamp version") == "app" and not any(fact_kind(x) for x in ("which version of the bible do I have", "how much space does a piano take", "when did I install the shelf", "how much space does kite take"))
    finally:
        globals()["installed_app"] = _was
    assert fact_kind("what's connected to my bluetooth") == "paired" and fact_kind("what's connected to my phone") is None
    assert installed_words([("Lamp", "20261229")]).endswith("• Lamp · 29 Dec 2026") and all(len(x) == 2 for x in installed_last()) and pc_fact("what is my default browser").startswith("Windows ")
    assert [fact_kind(x) for x in ("which app is using my camera", "who is using my microphone", "is anything using my webcam?", "is my camera in use", "which app is making noise", "where is this sound coming from", "what's making that noise", "which app is making this sound right now")] == ["users"] * 4 + ["loud"] * 4
    assert not any(fact_kind(x) for x in ("which app should I use for my camera", "who is using my car", "what is on my mic stand", "what is making sound waves", "which song is playing", "how do I use my camera", "what is using the internet"))
    assert guard_words("is my antivirus on", (0, 2)) == "By Windows' own Security Center, your antivirus is on." and "off or out of date. Open" in guard_words("is my firewall on", (0, 2))
    assert guard_words("is my pc protected", (0, 0)).endswith("your antivirus is on and your firewall is on.") and "can't tell" in guard_words("is my firewall on", (0, 1)) and "doesn't tell" in guard_words("is my antivirus on", (None, None))
    for _k, _xs in (("guard", ("is my antivirus on", "is the firewall on", "is Windows Defender running", "is my antivirus and firewall on", "am i protected", "is my laptop protected against viruses", "is my firewall still on?")),
                    (None, ("turn off my firewall", "which antivirus should i buy", "is an antivirus needed", "is the firewall in chapter 3 on fire", "am i protected by the lease")),
                    ("speed", ("how fast is my internet", "run a speed test", "speed test", "check my internet speed", "is my wifi slow", "what's the internet speed", "is my internet slow?")),
                    ("paired", ("which devices are connected", "what bluetooth devices are connected", "are my headphones connected", "is my bluetooth mouse connected?", "what's my mouse battery", "how much battery is left in my headphones", "how much battery does my mouse have", "is my mouse's battery low")),
                    (None, ("why is my laptop slow", "why is my wifi so slow", "how do i do a speed test", "is this page slow", "which devices are connected to my wifi", "is my phone connected", "how do i connect my headphones", "how long does a mouse battery last", "how much battery is left", "what battery does my keyboard need to buy", "what battery does a mouse use", "what is a good internet speed", "test the speed of my code",
                            "is my internet working"))):
        assert all(fact_kind(x) == _k for x in _xs), [(x, fact_kind(x)) for x in _xs if fact_kind(x) != _k]

    class _Net:  # 25 MB in 25 parts, 0.1 s each: 80 Mbit/s
        t = 0.0
        __enter__ = lambda s: s  # noqa: E731
        __exit__ = lambda s, *a: False  # noqa: E731
        raise_for_status = lambda s: None  # noqa: E731

        def get(self, u):
            _Net.t += 0.02
            return self

        def stream(self, how, u):
            return self

        def iter_bytes(self):
            for _ in range(25):
                _Net.t += 0.1
                yield b"x" * 1_000_000
    _sp = net_speed(_Net(), lambda: _Net.t)
    assert abs(_sp[0] - 80) < 0.5 and round(_sp[1]) == 20 and speed_words(_sp) == "About 80 Mbit/s come in right now, and an answer takes 20 ms. That's enough for 4K video and big downloads. (Measured with 25 MB from Cloudflare.)", (_sp, speed_words(_sp))
    assert speed_words((0.4, 300, 1)).startswith("Only 0.4 Mbit/s") and "slow" in speed_words((3, 90, 2)) and "couldn't" in speed_words(None)
    assert paired_words([("Ear one", True, 80), ("Mouse two", False, 94), ("Mouse two", False, None)]) == "Connected over Bluetooth: Ear one (80% battery). This PC also knows: Mouse two." and "Nothing" in paired_words([]) and "didn't" in paired_words(None)
    if sys.platform == "win32":  # the phone's screen view (2026-11-13): absolute over the virtual desktop; captured, never sent here
        _sent, _real_send = [], _send
        _send = lambda seq: _sent.append([(i.u.mi.dx, i.u.mi.dy, i.u.mi.dwFlags, i.u.mi.mouseData) for i in seq])  # noqa: E731
        try:
            assert at_fraction(0.5, 0.25, "left") == (32768, 16384) and _sent[-1] == [
                (32768, 16384, 0xC001, 0), (32768, 16384, 0xC003, 0), (32768, 16384, 0xC005, 0)], _sent[-1]
            at_fraction(1.4, -1, None, -1.5)  # (outside: held to the edge; the wheel down a notch and a half, at the point)
            assert _sent[-1][0][:2] == (65535, 0) and _sent[-1][1][2:] == (WHEEL, (-180) & 0xFFFFFFFF), _sent[-1]
        finally:
            _send = _real_send
    # browsers as Windows registers them (docs/adr/0035): a stand-in registry; Internet Explorer (no web addresses) is no browser
    import tempfile as _tf
    import types as _types
    _exe_dir = Path(_tf.mkdtemp(prefix="monday-browsers-"))
    for _n in ("brave.exe", "comet.exe", "iexplore.exe"):
        (_exe_dir / _n).write_bytes(b"")
    _reg = {"HKCU": {"Comet.R6QH": {"": "Comet", r"shell\open\command": {"": f'"{_exe_dir / "comet.exe"}"'},
                                    r"Capabilities\URLAssociations": {"https": "CometHTM.R6QH"}}},
            "HKLM": {"Brave": {"": "Brave", r"shell\open\command": {"": f'"{_exe_dir / "brave.exe"}"'},
                               r"Capabilities\URLAssociations": {"https": "BraveHTML", "http": "BraveHTML"}},
                     "IEXPLORE.EXE": {"": "Internet Explorer", r"shell\open\command": {"": str(_exe_dir / "iexplore.exe")}}}}

    class _Key:
        def __init__(self, node):
            self.node = node

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def _open(root, path):
        if isinstance(root, str):  # a hive
            if path.endswith("WOW6432Node\\Clients\\StartMenuInternet") or root not in _reg:
                raise OSError("no such key")
            return _Key(_reg[root])
        node = root.node
        for part in [path.split("\\", 1)[0]] + ([path.split("\\", 1)[1]] if "\\" in path else []):
            if part not in node:
                raise OSError("no such key")
            node = node[part]
        return _Key(node if isinstance(node, dict) else {"": node})

    def _query(k, name):
        v = k.node.get(name)
        if v is None or isinstance(v, dict):
            raise OSError("no such value")
        return v, 1

    def _enum(k, i):
        keys = [x for x, v in k.node.items() if isinstance(v, dict) and x]
        if i >= len(keys):
            raise OSError("no more")
        return keys[i]
    # Windows' own tools, by the names people have for them; each started the way Explorer does
    _wt = Apps(None)
    _wt.items, _wt.at = [{"name": n, "launch_path": "x", "kind": "desktop"} for n in ("Word", "Paint", "This PC", "Sound Recorder", "On-Screen Keyboard")], time.monotonic()
    _wt.items += windows_tools(_wt.items)
    for _q, _n in (("task manager", "Task Manager"), ("the task manager", "Task Manager"), ("device manager", "Device Manager"), ("recycle bin", "Recycle Bin"), ("my computer", "This PC"), ("ms word", "Word"), ("ms paint", "Paint"), ("voice recorder", "Sound Recorder"), ("on screen keyboard", "On-Screen Keyboard")):
        assert (asyncio.run(_wt.find(_q)) or {}).get("name") == _n, (_q, asyncio.run(_wt.find(_q)))
    # (2026-12-27) a program started for a wait gets the fast cores until the wait ends; one with a wish of its own, and one that ran before, are left alone
    _eco = [subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"], creationflags=0x08000000) for _ in range(2)]
    try:
        _hs = [kernel32.OpenProcess(0x1200, False, p.pid) for p in _eco]
        assert kernel32.SetProcessInformation(_hs[1], 4, (ctypes.c_ulong * 3)(1, 1, 1), 12) and [_speed(h) for h in _hs] == [(0, 0), (1, 1)]
        _seen, _held = [], {}
        hurry(time.time() + 5, _held)
        assert _eco[0].pid in _held and not any(_held.values()), "it ran before the wait"
        assert asyncio.run(Computer.wait_window(None, lambda w: _seen.append([_speed(h) for h in _hs]), timeout=0.3)) is None and _seen[-1] == [(1, 0), (1, 1)], _seen
        assert [_speed(h) for h in _hs] == [(0, 0), (1, 1)], "Windows decides again"
        for h in _hs:
            kernel32.CloseHandle(h)
    finally:
        for p in _eco:
            p.kill()
    _started, _os_start = [], os.startfile
    try:
        os.startfile = lambda p, *a, **k: _started.append(os.path.basename(p).lower())
        for _a in windows_tools([]):
            launch(_a)
    finally:
        os.startfile = _os_start
    assert _started == ["taskmgr.exe", "devmgmt.msc", "diskmgmt.msc", "taskschd.msc", "eventvwr.msc", "resmon.exe", "shell:recyclebinfolder"], _started
    _fake = _types.SimpleNamespace(HKEY_CURRENT_USER="HKCU", HKEY_LOCAL_MACHINE="HKLM", OpenKey=_open, QueryValueEx=_query, EnumKey=_enum)
    _bs = _registered_browsers(_fake)
    assert [b["name"] for b in _bs] == ["Comet", "Brave"], _bs
    assert _bs[0]["words"] == ["comet"] and _bs[0]["progids"] == ["CometHTM.R6QH"] and _bs[1]["progids"] == ["BraveHTML", "BraveHTML"], _bs
    _real_browsers_read, _browsers_read = _browsers_read, (time.monotonic(), _bs)
    try:
        assert browser_named("Brave")["name"] == "Brave" and browser_named("my comet browser")["name"] == "Comet"
        assert browser_named("internet explorer") is None and browser_named("first tab in brave") is None
        import subprocess  # a file shown in its folder: Explorer is told to select it, and the file itself is never opened
        import types
        ran_, popen_, start_ = [], subprocess.Popen, os.startfile
        async def no_window(*a, **k):
            return None
        subprocess.Popen, os.startfile = lambda a, **k: ran_.append(a), lambda *a: ran_.append("opened")
        try:
            r_ = asyncio.run(Computer.open_path(types.SimpleNamespace(wait_window=no_window, is_own=lambda w: True), __file__, select=True))
        finally:
            subprocess.Popen, os.startfile = popen_, start_
        assert ran_ == [["explorer", f"/select,{Path(__file__)}"]] and r_["ok"], (ran_, r_)
        assert browser_of_process("BRAVE.EXE")["name"] == "Brave" and browser_info("comet")["exe"].endswith("comet.exe")
        assert _title_starts("Sam Altman On AI - YouTube - Brave", "Sam Altman On AI - YouTube") and not _title_starts("New Tab - Brave", "")
        assert _title_starts("New Tab - Brave", "New Tab - Memory usage - 53.9 MB") and not _title_starts("Sam Altman On AI - YouTube - Brave", "Russian")
        assert _tab_keys(1) == ["ctrl", "1"] and _tab_keys(12) == ["ctrl", "8"] and _tab_keys(-1) == ["ctrl", "9"] and _tab_keys("gmail") is None

        # a tab picked through its own element, checked by the window's title; a position past the end, a title not there
        _titles, _clicks, _real_tab = {"t": "Inbox - Gmail - Brave"}, [], (windows, activate, press)
        _bw = _types.SimpleNamespace(hwnd=7, pid=70, process="brave.exe", title="Inbox - Gmail - Brave", view=lambda: {"hwnd": 7})
        _strip = [{"name": "Inbox - Gmail", "token": "t1"}, {"name": "Sam Altman On AI - YouTube", "token": "t2"}, {"name": "New Tab", "token": "t3"}]

        _sel, _pressed = {"i": 0}, []

        async def _tcall(tool, args=None, timeout=None):
            if tool == "get_window_state":
                return {"elements": [{"role": "TabItem", "name": t["name"], "element_token": t["token"], "selected": k == _sel["i"], "depth": 8}
                                     for k, t in enumerate(_strip)] + [{"role": "Button", "name": "New tab", "element_token": "b1"},
                                                                       {"role": "TabItem", "name": "Russian", "element_token": "x1", "selected": True, "depth": 11},
                                                                       {"role": "TabItem", "name": "English", "element_token": "x2", "depth": 11}]}
            _clicks.append(args["element_token"])
            _sel["i"] = next(k for k, t in enumerate(_strip) if t["token"] == args["element_token"])
            return {}

        def press(keys):  # noqa: F811  (Ctrl+Tab steps the stand-in strip, as a browser's does)
            _pressed.append("+".join(keys))
            _sel["i"] = (_sel["i"] + (-1 if "shift" in keys else 1)) % len(_strip)
        _lag = {"title": _strip[0]["name"] + " - Brave"}

        def windows():  # noqa: F811  (the title one look behind the strip: Windows updates it a moment after UI Automation)
            shown, _lag["title"] = _lag["title"], _strip[_sel["i"]]["name"] + " - Brave"
            return [_types.SimpleNamespace(hwnd=7, pid=70, process="brave.exe", title=shown, view=lambda: {"hwnd": 7})]
        activate = lambda h: True  # noqa: E731
        _tc = Computer()
        _tc.driver.call = _tcall
        # a real window, never shown, of another program, as in real use
        _wp = subprocess.Popen([sys.executable, "-c", "import ctypes, ctypes.wintypes as w\nu = ctypes.WinDLL('user32'); u.CreateWindowExW.restype = w.HWND; m = w.MSG()\n"
                                "print(u.CreateWindowExW(0, 'STATIC', 't', 0x80000000, 0, 0, 10, 10, None, None, None, None), flush=True)\nwhile u.GetMessageW(ctypes.byref(m), None, 0, 0) > 0: u.DispatchMessageW(ctypes.byref(m))"],
                               stdout=subprocess.PIPE, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
        _h = int(_wp.stdout.readline())
        _tc.target_window = lambda t: asyncio.sleep(0, (_types.SimpleNamespace(hwnd=_h, title="Notes", view=dict), None))
        _up, _off = asyncio.run(_tc.window("top")), (bool(user32.GetWindowLongW(_h, -20) & 0x8), asyncio.run(_tc.window("not_top")), bool(user32.GetWindowLongW(_h, -20) & 0x8))
        _wp.kill(), _wp.wait(10)
        assert _up["verified"] and _up["text"].startswith("Notes stays on top now.") and _off[0] and _off[1]["text"] == "Notes no longer stays on top." and not _off[2], (_up, _off)
        assert not asyncio.run(_tc.window("top"))["ok"] and not asyncio.run(_tc.window("not_top"))["ok"], "a window that is gone is not called pinned, nor let go"
        del _tc.target_window
        # (2026-12-12, Phase 5) a window moved by voice: halves meet in the middle, nothing leaves the work area, smaller keeps its middle
        _wk = (0, 0, 1920, 1040)
        assert placed("left", (100, 100, 900, 700), _wk) == (0, 0, 960, 1040) and placed("right", (100, 100, 900, 700), _wk) == (960, 0, 1920, 1040)
        assert placed("center", (0, 0, 800, 600), _wk) == (560, 220, 1360, 820) and placed("up", (100, 30, 900, 630), _wk)[1] == 0, "never off the top"
        assert placed("smaller", (100, 100, 1100, 900), _wk) == (200, 180, 1000, 820) and placed("bigger", (0, 0, 1900, 1030), _wk) == (0, 0, 1920, 1040)
        assert placed("nudge_right", (1500, 100, 1900, 500), _wk) == (1520, 100, 1920, 500) and placed("smaller", (0, 0, 300, 200), _wk)[2:] == (320, 240)
        # the screen's brightness on a stand-in screen, never the owner's: each move read back; never dimmed to black by "down"; a screen Windows can't change is said
        _lit = [50]
        _bright = lambda op, n=None, scr=(lambda: _lit[0], lambda v: _lit.__setitem__(0, v)): asyncio.run(_tc.brightness(op, n, scr))  # noqa: E731
        assert [_bright(*a)["text"] for a in (("up",), ("set", 30), ("down",), ("down",), ("down",), ("up", 5), ("max",))] == [
            "Brightness 50% → 70%.", "Brightness 70% → 30%.", "Brightness 30% → 10%.", "The brightness is already 10%.", "The brightness is already 10%.",
            "Brightness 10% → 15%.", "Brightness 15% → 100%."]
        assert not _bright("up", None, (lambda: None, None))["ok"] and "its own buttons" in _bright("up", None, (lambda: None, None))["text"]
        # light and dark mode (2026-12-23) on a stand-in registry, never the owner's own theme: both values, read back, and what it was
        class _Themes(dict):
            HKEY_CURRENT_USER, KEY_READ, KEY_SET_VALUE, REG_DWORD, deaf = 1, 2, 3, 4, False
            __enter__, __exit__ = lambda self: self, lambda self, *a: False
            OpenKey = lambda self, *a: self  # noqa: E731

            def QueryValueEx(self, k, n):
                if n not in self:
                    raise FileNotFoundError(n)
                return self[n], 4

            def SetValueEx(self, k, n, _, kind, v):
                if not self.deaf:
                    self[n] = v
        _th = _Themes(AppsUseLightTheme=0, SystemUsesLightTheme=0)
        assert asyncio.run(_tc.theme("light", _th))["text"] == "Windows is in light mode now (it was dark)." and dict(_th) == {"AppsUseLightTheme": 1, "SystemUsesLightTheme": 1}
        assert asyncio.run(_tc.theme("light", _Themes()))["text"] == "It was already in light mode.", "never set: light"
        _nt = lambda said, code=0: asyncio.run(_tc.network(run=lambda *a, **k: asyncio.sleep(0, (code, said, ""))))  # noqa: E731
        assert _nt("Wi-Fi|Internet|192.168.1.7|Home | 5G\r\n")["text"] == "You're on “Home | 5G” over Wi-Fi, with internet. This PC's address there is 192.168.1.7." and \
            "isn't on any network" in _nt("")["text"] and not _nt("", 1)["ok"], _nt("Wi-Fi|Internet|192.168.1.7|Home | 5G\r\n")
        _ws = lambda said, code=0: (lambda r: (r["ok"], r["text"]))(asyncio.run(_tc.wifi_strength(run=lambda *a, **k: asyncio.sleep(0, (code, said, "")))))  # noqa: E731
        assert [_ws(x)[1][21:].split(".")[0] for x in ("wifi|5\r\n", "wifi|3", "wifi|2", "wifi|0")] == ["strong: 5 of 5 bars", "all right: 3 of 5 bars", "weak: 2 of 5 bars", "very weak: 0 of 5 bars"] and _ws("cable|")[1].endswith("like a cable.") and "isn't on any network" in _ws("none|")[1], [_ws(x) for x in ("wifi|5\r\n", "wifi|3")]
        _pg = lambda *ms: "".join(f"Reply from 192.0.2.1: bytes=32 time{'<1' if not x else f'={x}'}ms TTL=64\r\n" for x in ms) + "Request timed out.\r\nReply from 192.0.2.9: Destination host unreachable.\r\n"  # noqa: E731
        def _nf(near, far, bars=4, gate="192.0.2.1", online=None):
            async def go(exe, *a, **k):
                return 0, {"route": f"          0.0.0.0          0.0.0.0      {gate}    192.0.2.7     55\r\n" if gate else "none\r\n", "ping": _pg(*(far if a[-1] == "1.1.1.1" else near)), "powershell": f"wifi|{bars}" if bars is not None else "cable|"}[exe], ""
            return asyncio.run(_tc.network_fault(run=go, online=online))["text"]
        assert _nf([900] * 6, [950] * 6).startswith("The weak spot is between this PC and your router: 4 of 10 test packets got lost and an answer took 900 ms") and "strong (4 of 5 bars)" in _nf([900] * 6, []) and "only 2 of 5 bars" in _nf([5] * 7, [20] * 7, 2)
        assert "bars" not in _nf([300] * 10, [20] * 10, None) and _nf([300] * 10, [310] * 10).startswith("The weak spot"), "slow alone is a fault too; by cable no word on bars"
        assert _nf([4] * 10, [30] * 5).startswith("Your own network is fine; the trouble is beyond your router: on the way to the internet 5 of 10") and _nf([4] * 10, []).startswith("Your own network is fine") and "10 of 10 test packets got lost. That" in _nf([0] * 10, [])
        assert _nf([0] * 10, [20] * 10).startswith("The connection looks fine right now: nothing got lost on the way to the internet, and an answer took 20 ms.") and "only 1 of 10 test packets got lost" in _nf([4] * 10, [30] * 9)
        assert _nf([], [20] * 10).startswith("The connection looks fine") and _nf([], [20] * 5).startswith("The connection to the internet is bad"), "a router that answers no ping is no fault"
        class _Mic:
            AudioError = OSError

            def __init__(self, muted, stuck=False):
                self.muted, self.stuck, self.set = muted, stuck, []

            def mic_muted(self):
                return self.muted

            def mic_mute(self, on):
                self.set.append(on)
                self.muted = self.muted if self.stuck else on
                return self.muted
        for _op, _m, _ok, _says, _set in (("unmute", _Mic(True), True, "The microphone is on in Windows.", [False]), ("unmute", _Mic(False), True, "on in Windows already", []), ("mute", _Mic(False), True, "unmute my microphone", [True]),
                                          ("unmute", _Mic(True, stuck=True), False, "left it muted", [False]), ("mute", _Mic(None), False, "no microphone", [])):
            _r = asyncio.run(_tc.mic(_op, _m))
            assert _r["ok"] is _ok and _says in _r["text"] and _m.set == _set, (_op, _r, _m.set)
        class _Out:
            AudioError = OSError
            from .mixer import OUTPUTS

            def __init__(self, *names, on=0, stuck=False):
                self.rows, self.stuck = [{"id": n, "name": n, "default": i == on} for i, n in enumerate(names)], stuck

            def outputs(self):
                return [dict(r) for r in self.rows]

            def use_output(self, dev_id):
                for r in self.rows:
                    r["default"] = r["default"] if self.stuck else r["id"] == dev_id
        _S, _H, _B, _T = "Speakers (Made Audio)", "Headphones (Made Audio)", "Headset (Blue Buds)", "Big TV (Made Display)"
        for _to, _m, _ok, _says, _now in (("headphones", _Out(_S, _H), True, f"comes out of {_H} now", _H), ("headphones", _Out(_S), False, f"no headphones right now, so the sound stays on {_S}", _S),
                                          ("headphones", _Out(_S, _H, on=1), True, "already comes out", _H), ("headphones", _Out(_S, _H, _B), False, f"Which one: {_H} or {_B}?", _S),
                                          ("screen", _Out(_S, _T), True, f"out of {_T} now", _T), ("blue buds", _Out(_S, _H, _B), True, f"out of {_B} now", _B), ("headphones", _Out(_S, _T), False, f"could also go to {_T}", _S),
                                          (None, _Out(_S, _H), True, f"out of {_H} now", _H), (None, _Out(_S), False, "nothing else to switch to", _S), ("speakers", _Out(), False, "nothing to play sound through", None),
                                          ("headphones", _Out(_S, _H, stuck=True), False, f"stayed on {_S}", _S)):
            _r = asyncio.run(_tc.sound_to(_to, _m))
            assert _r["ok"] is _ok and _says in _r["text"] and next((r["name"] for r in _m.rows if r["default"]), None) == _now, (_to, _r, _m.rows)
        assert _nf([4] * 10, [], online=True).startswith("The way to your router is fine, but") and _nf([], [], online=True).startswith("The internet answers, but"), "pages load: no ping gets out here, nobody's fault"
        assert _nf([4] * 10, [], online=False).startswith("Your own network is fine; the trouble is beyond") and _nf([900] * 6, [], online=True).startswith("The weak spot")
        assert "neither your router nor the internet" in _nf([], []) and "isn't connected to a router" in _nf([], [], gate=None)
        assert not any(_ws(*x)[0] for x in (("",), ("wifi|",), ("wifi|4", 1), ("Unable to find type",))), "nothing told: said so, never a number"
        _on = lambda online: asyncio.run(_tc.network(run=lambda *a, **k: asyncio.sleep(0, (0, "Wi-Fi|Internet|192.168.1.7|Home", "")), online=online))["text"]  # noqa: E731
        assert "without internet" in _on(False) and "with internet" in _on(True) and "with internet" in _on(None), "Monday's own look goes before Windows' last verdict"
        _two = asyncio.run(_tc.network(run=lambda *a, **k: asyncio.sleep(0, (0, "Wi-Fi|Internet|192.168.1.7|Home\nEthernet|LocalNetwork|10.0.0.2|Lab", "")), online=True))["text"].splitlines()
        assert "with internet" in _two[0] and "without internet" in _two[1], ("two networks: which one works is Windows' to say", _two)
        _rd = lambda said, on=True: (lambda r: (r["ok"], r["text"]))(asyncio.run(_tc.radio("bluetooth", on, run=lambda *a, **k: asyncio.sleep(0, (0 if said else 1, said, "")))))  # noqa: E731
        assert [_rd(x) for x in ("Off|Allowed|On", "On|Allowed|On", "Off|DeniedByUser|Off", "none|none|none", "")] == [
            (True, "Bluetooth is on."), (True, "Bluetooth was on already."), (False, "Windows left Bluetooth off and didn't allow me to switch it."), (False, "Windows shows no Bluetooth on this PC."),
            (False, "I couldn't reach Windows' Bluetooth switch.")] and _rd("Off|Allowed|Off", None) == (True, "Bluetooth is off."), "what Windows says it did is what is told"
        def _again(*said):
            global RADIO_GAP_S
            left, RADIO_GAP_S = list(said), 0

            async def go(*a, **k):
                return 0, left.pop(0), ""
            r = asyncio.run(_tc.radio("wifi", "again", run=go))
            return r["ok"], r["text"], len(left)
        assert _again("On|Allowed|Off", "Off|Allowed|On") == (True, "Wi-Fi was switched off and is on again. Give it a few seconds to connect.", 0) and _again("On|DeniedByUser|On", "x")[::2] == (False, 1), "refused off: left alone"
        assert _again("Off|Allowed|Off", "Off|Allowed|On")[1].startswith("Wi-Fi was off; it's on now."), "never said to have been switched off"
        _r = _again("On|Allowed|Off", "Off|DeniedByUser|Off")
        assert not _r[0] and "didn't come on again" in _r[1] and "Windows key + A" in _r[1], _r
        assert "part light" in asyncio.run(_tc.theme("dark", _Themes(AppsUseLightTheme=1, SystemUsesLightTheme=0)))["text"]
        _tq = _Themes(AppsUseLightTheme=0, SystemUsesLightTheme=0)
        assert asyncio.run(_tc.theme("get", _tq))["text"] == "Dark mode is on in Windows." and dict(_tq) == {"AppsUseLightTheme": 0, "SystemUsesLightTheme": 0}, "a question changes nothing"
        assert asyncio.run(_tc.theme("get", _Themes(AppsUseLightTheme=1, SystemUsesLightTheme=0)))["text"].startswith("Half and half: apps are light")
        _th.deaf = True
        assert not asyncio.run(_tc.theme("dark", _th))["ok"], "what Windows didn't take is not said as done"
        # (2026-12-12, Phase 5) the volume as Windows has it, exactly: set, louder / quieter, mute and unmute as said, read back
        from . import mixer as _mx
        _spk, _real_master = {"level": 40, "muted": False}, _mx.master

        def _fake_master(level=None, mute=None):
            if level is not None:
                _spk["level"] = max(0, min(100, round(level)))
            if mute is not None:
                _spk["muted"] = bool(mute)
            return _spk["level"], _spk["muted"]
        _mx.master = _fake_master
        try:
            _v = [asyncio.run(_tc.volume(op, lvl)) for op, lvl in (("set", 30), ("up", None), ("mute", None), ("down", None), ("unmute", None))]
        finally:
            _mx.master = _real_master
        assert [r["text"] for r in _v] == ["Volume 40% → 30%.", "Volume 30% → 40%.", "Muted.", "Volume 40% → 30% (it's muted).", "Unmuted (volume 30%)."] \
            and all(r["verified"] for r in _v), [(r["text"], r["verified"]) for r in _v]

        async def _tab_checks():
            r = await _tc.select_tab(_bw, 2)
            assert r["ok"] and r["verified"] is True and _sel["i"] == 1 and _pressed == ["ctrl+tab"] and "tab 2 of 3: Sam Altman" in r["text"], \
                ("the tab switched to by name, not the window's lagging title", r)
            r = await _tc.select_tab(_bw, "the youtube tab")
            assert r["verified"] is True and _sel["i"] == 1 and _pressed == ["ctrl+tab"] and "is on tab 2 of 3" in r["text"], ("already there", r)
            r = await _tc.select_tab(_bw, -1)
            assert r["verified"] is True and _sel["i"] == 2 and _pressed[-1] == "ctrl+tab", r
            r = await _tc.select_tab(_bw, 1)
            assert r["verified"] is True and _sel["i"] == 0 and _pressed[-1] == "ctrl+tab", ("the last to the first: one step on, round", r)
            r = await _tc.select_tab(_bw, "previous")
            assert r["verified"] is True and _sel["i"] == 2 and _pressed[-1] == "ctrl+shift+tab", ("previous from the first: the last", r)
            assert not _clicks, "the front tab was known every time: keys, never the slow element click"
            r = await _tc.select_tab(_bw, 5)
            assert not r["ok"] and "has 3 tabs open, so there's no tab 5" in r["text"], ("a Translate bubble's language tabs aren't the browser's", r)
            r = await _tc.select_tab(_bw, "spotify")
            assert not r["ok"] and "No tab in Brave matches “spotify”" in r["text"] and "Inbox - Gmail" in r["text"], r
            was, before = _sel["i"], list(_pressed)
            r = await _tc.list_tabs()
            assert r["ok"] and r["verified"] is True and r["text"].startswith("Brave, 3 tabs:\n• ") and r["text"].count("(in front)") == 1 and \
                "Inbox - Gmail" in r["text"] and "Russian" not in r["text"] and (_sel["i"], _pressed) == (was, before), ("the tabs said, nothing pressed", r)

            _open = [dict(t) for t in _strip]

            async def _kclose(keys, w=None):
                assert keys == ["ctrl", "w"], keys
                _strip.pop(_sel["i"])
                _sel["i"] = min(_sel["i"], len(_strip) - 1)
                _lag["title"] = _strip[_sel["i"]]["name"] + " - Brave"
                return done("pressed", window=None)
            _tc.keys, _sel["i"], _lag["title"] = _kclose, 0, "Inbox - Gmail - Brave"
            r = await _tc.close_tab(_bw, 2)
            assert r["verified"] is True and [t["token"] for t in _strip] == ["t1", "t3"] and "Closed the tab “Sam Altman" in r["text"], ("the tab named, not the one in front", r)
            _strip[:] = [dict(t) for t in _open] + [{"name": "Lofi - YouTube", "token": "t4"}]
            _sel["i"], _lag["title"] = 0, "Inbox - Gmail - Brave"
            for _n, _why in (("youtube", "2 tabs match"), ("spotify", "No tab matches"), ("altman budget", "No tab matches"), (9, "So I closed nothing")):
                r = await _tc.close_tab(_bw, _n)
                assert not r["ok"] and _why in r["text"] and len(_strip) == 4, (_n, r)
            r = await _tc.close_tab(_bw, "the lofi tab")
            assert r["verified"] is True and [t["token"] for t in _strip] == ["t1", "t2", "t3"], r

            _sel["i"], _lag["title"] = 0, "Inbox - Gmail - Brave"
            r = await _tc.close_tab(_bw, 1)
            assert r["verified"] is True and [t["token"] for t in _strip] == ["t2", "t3"] and "Closed the tab “Inbox - Gmail" in r["text"], ("the tab in front: closed, and told so", r)
            _strip[:] = [dict(t) for t in _open] + [{"name": "Lofi - YouTube", "token": "t4"}, {"name": "Mail - Pinned - Memory usage - 120 MB", "token": "t5"}]
            _sel["i"], _lag["title"] = 1, _open[1]["name"] + " - Brave"
            r = await _tc.close_tab(_bw, "others")
            assert r["verified"] is True and [t["token"] for t in _strip] == ["t2", "t5"] and _sel["i"] == 0 and "Closed the other 3 tabs" in r["text"] and "1 pinned" in r["text"], ("the one in front and the pinned stay", r, _strip)
            r = await _tc.close_tab(_bw, "others")
            assert r["verified"] is True and len(_strip) == 2 and "no other tab" in r["text"], r
            for _n, _left, _word in (("right", ["t1", "t2"], "Closed the tab on the right"), ("right", ["t1", "t2"], "no tab to close on the right"), ("left", ["t2"], "Closed the tab on the left")):
                if _word.endswith("the tab on the right"):
                    _strip[:] = [dict(t) for t in _open]
                    _sel["i"], _lag["title"] = 1, _open[1]["name"] + " - Brave"
                r = await _tc.close_tab(_bw, _n)
                assert r["verified"] is True and [t["token"] for t in _strip] == _left and _word in r["text"], (_n, r, _strip)
            _strip[:], _sel["i"], _lag["title"] = [dict(t) for t in _open], 0, "Inbox - Gmail - Brave"

            async def _kmore(keys, w=None):  # the owner opens one meanwhile
                await _kclose(keys)
                _strip.append({"name": "New", "token": "t9"})
                _strip.append({"name": "New", "token": "t8"})
            _tc.keys = _kmore
            r = await _tc.close_tab(_bw, "others")
            assert r["verified"] is False and "t2" in [t["token"] for t in _strip] and "I closed" in r["text"], ("tabs that change under it: it stops", r, _strip)
            _strip[:], _sel["i"], _lag["title"] = [dict(t) for t in _open], 0, "Inbox - Gmail - Brave"

            async def _kstays(keys, w=None):
                return done("pressed", window=None)
            _tc.keys = _kstays
            r = await _tc.close_tab(_bw, 1)
            assert r["verified"] is False and "still there" in r["text"] and len(_strip) == 3, ("a page that asks first is not told as closed", r)
            r = await _tc.close_tab(_bw, "others")
            assert r["verified"] is False and "I closed 0 of 2" in r["text"] and "still there" in r["text"], ("...and it goes no further", r)
            del _tc.keys

            async def _no_strip(w):
                return []
            _tc.tabs = _no_strip
            r = await _tc.list_tabs()
            assert r["text"] == "Brave shows no tabs I can read." and r["verified"] is None, r
            del _tc.tabs
            _strip.clear()  # full screen: no tab strip; a position by the browser's keys, a title refused
            _keys = []

            async def _kpress(keys, w=None):
                _keys.append(keys)
                return done("pressed", window=None)
            _tc.keys = _kpress
            r = await _tc.select_tab(_bw, 1)
            assert _keys == [["ctrl", "1"]] and r["verified"] is None and "no tab strip" in r["text"], r
            r = await _tc.select_tab(_bw, "gmail")
            assert not r["ok"] and "can't see Brave's tabs" in r["text"] and len(_keys) == 1, r
        asyncio.run(_tab_checks())
        windows, activate, press = _real_tab
    finally:
        _browsers_read = _real_browsers_read
        shutil.rmtree(_exe_dir, ignore_errors=True)
    # a named box that already holds text (2026-12-23): written after it, never over it; an empty one, a list's and a search box are filled as a whole
    _real_type = activate, press, type_unicode

    async def _typed(el, by):
        calls, c = [], Computer.__new__(Computer)

        async def call(tool, args=None, **_k):
            calls.append(tool)
            return {}
        c.driver = _types.SimpleNamespace(call=call)
        w = _types.SimpleNamespace(pid=1, hwnd=2, title="Mail", view=lambda: {})

        async def find(*_a, **_k):
            return {"element": el}

        async def elements(*_a, **_k):
            return []

        async def saw(*_a, **_k):
            return True
        c.find, c.elements, c.saw_text = find, elements, saw
        await (c.type("see you", field=el["name"], w=w) if by == "type" else c.act_on({"element": el}, w, "type", text="see you"))
        return calls
    try:
        activate, press, type_unicode = (lambda h: True), (lambda k: _pressed.append("+".join(k))), (lambda t: None)
        for _by in ("type", "act_on"):
            for _el, _want, _end in (({"name": "Message", "role": "Edit", "value": "Hello Sam, about"}, ["click"], ["ctrl+end"]),
                                     ({"name": "Text editor", "role": "Document", "value": "my notes"}, ["click"], ["ctrl+end"]),
                                     ({"name": "Message", "role": "Edit", "value": ""}, ["set_value"], []),
                                     ({"name": "Search Google", "role": "Edit", "value": "cats"}, ["set_value"], []),
                                     ({"name": "Country", "role": "ComboBox", "value": "India"}, ["set_value"], [])):
                _pressed = []
                _got = asyncio.run(_typed({**_el, "element_token": "t"}, _by))
                assert _got == _want and _pressed == _end, ("typing into a box that holds text", _by, _el, _got, _pressed)
    finally:
        activate, press, type_unicode = _real_type
    assert shows_secret("the key is " + "AQ." + "Kite7Lamp3-Moss9_" * 3), "Google's new kind of key on the screen: the picture stays on this PC"
    assert not looks_secret("https://www.youtube.com/watch?v=dQw4w9WgXcQ") and looks_secret("Xy9#kLm2pQ7vR4tW"), "one rule for what a password looks like (core/clips.py)"
    # another window comes to the front while Monday types (2026-12-23): it stops there, and no Enter lands in it; a held Ctrl is waited for
    if sys.platform == "win32":
        _real_t = user32, _send, activate, notepad_put
        _keys, _fronts, _held = [], [], []

        def _front_now():
            return _fronts.pop(0) if len(_fronts) > 1 else _fronts[0]
        user32 = _types.SimpleNamespace(GetForegroundWindow=_front_now, GetAncestor=lambda h, how: h, GetAsyncKeyState=lambda k: -32768 if _held and _held.pop() else 0)
        _send = lambda seq: _keys.append(seq[0].u.ki.wScan or seq[0].u.ki.wVk)  # noqa: E731
        activate, notepad_put = (lambda h: True), (lambda h, t: None)
        _w = _types.SimpleNamespace(pid=1, hwnd=5, title="Mail", view=lambda: {})

        async def _none(*_a, **_k):
            return None
        _tc2 = Computer.__new__(Computer)
        _tc2.saw_text = _none
        _word = [ord(c) for c in "hello"]
        try:
            _fronts[:] = [5]
            r = asyncio.run(_tc2.type("hello", enter=True, w=_w))
            assert r["ok"] and _keys == [*_word, VK["enter"]], (r, _keys)
            _keys[:], _fronts[:] = [], [5, 5, 5, 5, 9]
            r = asyncio.run(_tc2.type("hello", enter=True, w=_w))
            assert not r["ok"] and "came to the front" in r["text"] and 0 < len(_keys) < 5 and VK["enter"] not in _keys, (r, _keys)
            _keys[:], _fronts[:], _held[:] = [], [5], [1, 1, 1]
            asyncio.run(_tc2.type("hello", w=_w))
            assert _keys == _word and not _held, "a held Ctrl, Alt or Shift is let go first"
            _keys[:], activate = [], lambda h: False  # noqa: E731

            async def _box(*_a, **_k):
                return {"point": (1, 1)}
            _tc2.find = _box
            r = asyncio.run(_tc2.type("hello", field="To", enter=True, w=_w))
            assert not r["ok"] and not _keys, ("Windows kept the window back: nothing is clicked or typed", r, _keys)
        finally:
            user32, _send, activate, notepad_put = _real_t
    assert url_for("github.com") == "https://github.com" and url_for("YouTube") == "https://www.youtube.com"
    assert url_for("https://x.com/a") == "https://x.com/a" and url_for("notepad") is None and url_for("the settings") is None
    assert site_word("https://www.youtube.com/results?search_query=x") == "youtube" and site_word("https://mail.google.com") == "google"
    assert _norm("the Terminal app") == "terminal" and ALIASES[_norm("VS Code")] == "visual studio code"
    assert store_alias("notewhere", "where") is None, "System32's where.exe is a tool, never the app a misheard name meant"
    assert all(UNTITLED.match(t) for t in ("Untitled - Notepad", "*Untitled - Notepad", "Untitled-1 - Visual Studio Code", "Document2 - Word"))
    assert not any(UNTITLED.match(t) for t in (".env - Notepad", "*hii - Notepad", "notes.txt - Notepad", "Welcome - Visual Studio Code")), \
        "an open file, or a tab Notepad named after its text, is never typed into by “open … and write”: a new document is"
    # "open Notepad and write …" (2026-12-22, a stand-in Notepad: (title, what notepad_text says) one look after the other): nothing is
    # pressed while its tabs come back, an empty document is typed into as it is, and one that holds text never is: a new one, once
    _real_ready = activate, press, notepad_text

    def _ready(before, after=(), app="Windows Notepad", value=""):
        """-> (the title typed into, the keys pressed, the UI Automation reads)."""
        global notepad_text, press, activate
        looks, keys, reads = list(before), [], []

        def step():
            return looks.pop(0) if len(looks) > 1 else looks[0]
        now = [step()]

        def pressed(k):
            keys.append("+".join(k))
            looks[:] = after

        def seen_now(t, a=None):
            now[0] = step()
            return [Win(5, 6, now[0][0], "x.exe")]
        c = Computer()
        c.apps.find, c.windows_for = (lambda q: asyncio.sleep(0, {"name": app})), seen_now
        c.elements = lambda w, query=None, limit=None: (reads.append(1), asyncio.sleep(0, [{"role": "Document", "value": value}]))[1]
        activate, press, notepad_text = (lambda h: True), pressed, (lambda h: now[0][1])
        w, bad = asyncio.run(c.typing_target(app))
        assert not bad, bad
        return w.title, keys, len(reads)
    try:
        _slow = [("Notepad", None)] * 2 + [("Notepad", -1)] * 25  # (bare for longer than READY_STABLE_S, as on screen)
        assert _ready(_slow + [("Untitled - Notepad", 0)]) == ("Untitled - Notepad", [], 0)
        assert _ready(_slow + [("*the owner's words - Notepad", 28)], [("*the owner's words - Notepad", 28), ("Untitled - Notepad", 28),
                                                                       ("Untitled - Notepad", 0)]) == ("Untitled - Notepad", ["ctrl+n"], 0)
        assert _ready([("Untitled - Notepad", 28)], [("Untitled - Notepad", 28), ("Untitled - Notepad", 0)])[1] == ["ctrl+n"], "text under an Untitled title"
        assert _ready([("Untitled-1 - Visual Studio Code", None)], app="Visual Studio Code") == ("Untitled-1 - Visual Studio Code", [], 1)
        # into a Notepad the words are handed over, read back, and never typed as well, there or not; any other app gets the keystrokes
        _real_put, _sent = notepad_put, []
        activate = lambda h: True  # noqa: E731
        try:
            for _there, _want in ((True, (True, [])), (False, (False, [])), (None, (None, ["hi there"]))):
                _c, _sent[:] = Computer(), []
                _c.insert = lambda t: (_sent.append(t), asyncio.sleep(0, "Typed"))[1]
                _c.saw_text = lambda w, t: asyncio.sleep(0, None)
                notepad_put = lambda h, t: _there  # noqa: E731
                r = asyncio.run(_c.type("hi there", w=Win(5, 6, "Untitled - Notepad", "x.exe")))
                assert (r["verified"], _sent) == _want, (r, _sent)
        finally:
            notepad_put = _real_put
    finally:
        activate, press, notepad_text = _real_ready
    # "open Chrome and write …" (2026-12-25, stand-ins): a new window in the owner's profile, the cursor in its address bar; none came, or Windows kept it back: nothing pressed
    from . import cua_proxy as _cp
    _real_new, _real_last = (windows, activate, press, launch, browser_named), _cp.last_profile
    _cp.last_profile = lambda exe: "Profile 1"
    try:
        for _comes, _front, _want in ((True, True, (7, ["ctrl+l"])), (False, True, (None, [])), (True, False, (None, []))):
            _desk, _ran, _keys = [Win(5, 6, "Claude - Google Chrome", "chrome.exe")], [], []
            launch = lambda app, args=None: (_ran.append(args), _comes and _desk.append(Win(7, 6, "New Tab - Google Chrome", "chrome.exe")))  # noqa: E731
            windows, activate, press, browser_named = (lambda: list(_desk)), (lambda h: _front), (lambda k: _keys.append("+".join(k))), (lambda n: {"name": "Google Chrome", "exe": "C:\\x\\chrome.exe"})
            _c = Computer()
            _c.apps.find = lambda q: asyncio.sleep(0, {"name": q})
            _c.wait_window = (lambda f: lambda pred, timeout=0: f(pred, 0.1))(_c.wait_window)
            _w, _bad = asyncio.run(_c.new_browser_window("chrome"))
            assert (_w and _w.hwnd, _keys) == _want and bool(_bad) == (not _w) and _ran == [["--profile-directory=Profile 1", "--new-window"]], (_w, _bad, _keys, _ran)
        for _exe, _how in (("chrome.exe", ["--incognito", "--new-window"]), ("msedge.exe", ["--inprivate", "--new-window"]), ("firefox.exe", ["-private-window"])):  # a private window is asked for as one, with its page
            _ran, _keys = [], []
            launch = lambda app, args=None: _ran.append(args)  # noqa: E731
            browser_named = lambda n, _exe=_exe: {"name": "X", "exe": "C:\\x\\" + _exe}  # noqa: E731
            _w, _bad = asyncio.run(_c.new_browser_window("x", True, "youtube"))
            assert _bad and not _keys and _ran == [["--profile-directory=Profile 1", *_how, "https://www.youtube.com"]], (_w, _bad, _ran)
    finally:
        (windows, activate, press, launch, browser_named), _cp.last_profile = _real_new, _real_last
    # the window before, as Alt+Tab orders them (2026-12-26): never a minimized one, Monday's own, or one kept on top
    _real_two = user32, windows, activate
    try:
        import types as _t2
        _z = [Win(1, 1, "Report - Word", "winword.exe"), Win(2, 2, "Corner video", "vlc.exe"), Win(3, 3, "Hidden", "notepad.exe"), Win(4, 4, "Inbox", "chrome.exe")]
        user32 = _t2.SimpleNamespace(IsIconic=lambda h: h == 3, MonitorFromWindow=lambda h, f: 1, GetWindowLongW=lambda h, i: 8 if h == 2 else 0, GetAncestor=lambda h, f: h, GetForegroundWindow=lambda: 1)
        windows, _went = (lambda: list(_z)), []
        activate = lambda h: _went.append(h) or True  # noqa: E731
        _c = Computer()
        _c.is_own = lambda w: False
        assert asyncio.run(_c.focus("previous"))["ok"] and _went == [4], _went
        _z[1:] = _z[1:3]
        assert not asyncio.run(_c.focus("previous"))["ok"] and _went == [4], "nothing else is open: said so"
        assert "isn't a browser" in asyncio.run(_c.this_page())[1]["text"]
    finally:
        user32, windows, activate = _real_two
    assert sound_key("chatgpt") == sound_key("chatgbd") == sound_key("jetgbt") == "23213", sound_key("chatgpt")
    # copy from one app into another (2026-10-24, stand-ins for the screen and the clipboard): the selection, else the app's own Copy
    # button under its newest answer (the bottom-most), pasted where asked; nothing guessed, the owner's clipboard back when nothing came
    import types as _ty
    _real_ui = activate, press, set_clipboard, clipboard_text, COPY_WAIT_S
    _clip, _sel, _pressed, _typed, _buttons, _clicked = {"t": "the owner's words"}, [None], [], [], [], []

    def press(keys):  # noqa: F811
        _pressed.append("+".join(keys))
        if keys == ["ctrl", "c"] and _sel[0] is not None:
            _clip["t"] = _sel[0]

    async def _xcall(tool, args=None, timeout=None):
        _clicked.append((args or {}).get("element_token"))
        _clip["t"] = "the last answer's words"
        return {}
    activate, set_clipboard, clipboard_text, COPY_WAIT_S = (lambda h: True), (lambda t: _clip.__setitem__("t", t)), (lambda: _clip["t"]), 0.2
    try:
        _xc = Computer()
        _src = _ty.SimpleNamespace(hwnd=1, pid=2, title="ChatGPT")
        _xc.target_window = lambda t: asyncio.sleep(0, (_src, {"name": "ChatGPT"}) if t == "chatgpt" else (None, None))
        import tempfile
        from PIL import Image
        with tempfile.TemporaryDirectory() as _td:  # one window's picture (2026-12-24): that window's pixels, never the screen's, and nothing saved when it isn't open
            # "what is this error": the app's own message box is the message, whatever its words; a long dialog is none, and one that gives no picture leaves the window's
            async def _shot(w):
                if w.title == "Locked":
                    raise ComputerError("no picture")
                return w.title, None
            async def _words(img):
                return [{"text": x} for x in {"Word": ["Word found unreadable content.", "Yes", "No"], "Save as": ["Name", *map(str, range(10, 30))], "Report": ["Dear Ann", "the meeting is on Friday"]}[img]]
            _was = {k: globals()[k] for k in ("ocr", "message_box", "windows")}
            _ec, _rep = _types.SimpleNamespace(front=lambda: Win(1, 1, "Report", "w.exe"), capture=_shot, is_own=lambda w: False), []
            try:
                globals().update(ocr=_words, windows=lambda: [])
                for _b in ("Word", "Save as", "Locked", None):
                    globals()["message_box"] = lambda h, _b=_b: _b and Win(2, 1, _b, "w.exe")
                    _rep.append(asyncio.run(Computer.read(_ec, "error")))
            finally:
                globals().update(_was)
            assert _rep[0]["lines"] == ["Word found unreadable content.", "Yes", "No"] and not _rep[0].get("no_error") and all(r["no_error"] for r in _rep[1:]), _rep
            _xc.saves, _xc.capture = (lambda kind: Path(_td)), (lambda w: asyncio.sleep(0, (Image.new("RGB", (64, 48)), None)))
            r = asyncio.run(_xc.screenshot(window="chatgpt"))
            assert r["ok"] and "(64×48)" in r["text"] and Path(r["path"]).parent == Path(_td), r
            r = asyncio.run(_xc.screenshot(window="paint"))
            assert not r["ok"] and r["text"] == "No paint window is open." and not r.get("path") and len(list(Path(_td).iterdir())) == 1, r
        from . import mixer as _mx
        _real, _lv, _mu = (_mx.programs, _mx.app_volume, _mx.app_muted), {"ms-teams.exe": 0.5}, {}
        _mx.programs, _mx.app_muted = (lambda: set(_lv)), (lambda exes, to: _mu.setdefault("x", to) if exes & set(_lv) else None)
        _mx.app_volume = lambda exes, level=None: next((_lv.__setitem__(k, level) or level if level is not None else v for k, v in list(_lv.items()) if k in exes), None)
        try:  # one program's volume (2026-12-24): by its name in Windows' mixer, read back, and nothing said to be done when it isn't there
            say_ = lambda *a: (lambda r: (r["ok"], r["text"]))(asyncio.run(_xc.app_volume(*a)))  # noqa: E731
            assert say_("set", 30, "teams") == (True, "Teams' volume 50% → 30%. The PC's own volume stays as it is.") and _lv == {"ms-teams.exe": 0.3}, _lv
            assert "30% → 100%" in say_("up", 90, "teams")[1] and say_("mute", None, "teams") == (True, "Teams is muted.") and not say_("down", None, "spotify")[0]
            _lv.update({"msedge.exe": 0.5, "msedgewebview2.exe": 0.9})
            from . import media as _md
            _ses = _md.sessions
            try:  # "mute this video": the browser that plays it, by its name; none playing, said so
                _md.sessions = lambda: asyncio.sleep(0, [{"app": "MSEdge", "name": "Microsoft Edge", "status": "playing"}])
                _mu.clear()
                assert say_("mute", None, "this video")[0] and _md.is_browser({"app": "MSEdge", "name": "Microsoft Edge"}), _mu
                _md.sessions = lambda: asyncio.sleep(0, [])
                assert say_("mute", None, "the tab") == (False, "I see no video in a browser to mute.")
            finally:
                _md.sessions = _ses
            assert say_("set", 20, "edge")[0] and _lv["msedge.exe"] == 0.2 and _lv["msedgewebview2.exe"] == 0.9, _lv  # (the web view plays inside other apps)
        finally:
            _mx.programs, _mx.app_volume, _mx.app_muted = _real
        _g, _w, _cl = globals(), _ty.SimpleNamespace(hwnd=5, pid=6, title="Lake house - Brave", process="brave.exe"), []  # the page's link (2026-12-25)
        _was = {k: _g[k] for k in ("page_address", "browser_of_process", "set_clipboard", "clipboard_text")}
        _g.update(page_address=lambda w: _ad[0], browser_of_process=lambda n: {"name": "Brave"} if n == "brave.exe" else None, set_clipboard=_cl.append, clipboard_text=lambda: _cl[-1])
        try:
            _ad, _xc.front = ["https://example.com/lake?id=7"], lambda: _w
            _r = asyncio.run(_xc.clipboard("link"))
            assert _r["ok"] and _r["verified"] and _cl == ["https://example.com/lake?id=7"] and "example.com." in _r["text"] and "lake" not in str(_r), _r
            _ad[0] = None
            assert not asyncio.run(_xc.clipboard("link"))["ok"] and len(_cl) == 1, "no address told: said so, the clipboard untouched"
            _w.process = "winword.exe"
            assert "isn't a browser" in asyncio.run(_xc.clipboard("link"))["text"] and len(_cl) == 1
        finally:
            _g.update(_was)
            del _xc.front
        _was = {k: _g[k] for k in ("press", "activate", "filled", "focus_editable", "FULL_TICK_S")}  # full screen (2026-12-27): the video's own key, never typed into a box, and never the wrong way round
        try:
            _pressed, _fs = [], {"on": False, "box": False, "does": {"f": True, "f11": True, "esc": False}}
            _g.update(press=lambda k: (_pressed.append(k[0]), _fs.update(on=_fs["does"].get(k[0], _fs["on"]))), activate=lambda h: True, filled=lambda h: _fs["on"], focus_editable=lambda: _fs["box"], FULL_TICK_S=0)
            _yt, _n = (_ty.SimpleNamespace(hwnd=5, title=t, process="brave.exe", view=lambda: {}) for t in ("(3) Lake tour - YouTube - Brave", "News - Brave"))
            for w_, on_, was_, box_, does_, keys_, ok_, says_ in (
                    (_yt, True, False, False, {"f": True}, ["f"], True, "The video is full screen"), (_yt, True, False, True, {"f11": True}, ["f11"], True, "is full screen"), (_yt, True, False, None, {"f11": True}, ["f11"], True, "is full screen"),
                    (_yt, True, False, False, {"f11": True}, ["f", "f11"], True, "is full screen"), (_n, True, False, False, {"f11": True}, ["f11"], True, "is full screen"), (_n, True, True, False, {}, [], True, "already"),
                    (_yt, False, True, False, {"esc": False}, ["esc"], True, "Left full screen"), (_n, False, True, False, {"f11": False}, ["esc", "f11"], True, "Left full screen"), (_n, False, False, False, {"f11": True}, [], True, "not full screen"),
                    (_n, True, False, False, {}, ["f11"], False, "but it is not full screen")):
                _pressed.clear(), _fs.update(on=was_, box=box_, does=does_)
                _r = asyncio.run(_xc.full_screen(w_, on_))
                assert _pressed == keys_ and _r["verified"] is ok_ and says_ in _r["text"], (w_.title, on_, was_, box_, _pressed, _r)
            assert [site_near(x) for x in ("gmial", "instgram", "facbook", "spotfy")] == [SITES[x] for x in ("gmail", "instagram", "facebook", "spotify")] and not any(site_near(x) for x in ("opex", "capcut", "gamma", "x", "wix site"))
            assert url_for("Canva") == site_near("canva") == "https://www.canva.com" and url_for("google docs") == "https://docs.google.com" and SEARCH["amazon"] == url_for("amazon") + "/s?k={}"
            assert all(u.startswith("https://") for u in SITES.values()) and all(u.count("{}") == 1 for u in SEARCH.values()) and {k for k in SEARCH if k} - set(SITES) <= {"images", "google images", "bing images"}, {k for k in SEARCH if k} - set(SITES)
            _was2, _ran2, _open2 = {k: _g[k] for k in ("launch", "windows", "activate")}, [], [_ty.SimpleNamespace(hwnd=1, title="notes - Cursor", view=lambda: {"hwnd": 1})]
            _xc2 = _ty.SimpleNamespace(apps=_ty.SimpleNamespace(find=lambda n: asyncio.sleep(0, {"name": n} if n != "Opex" else None)), is_own=lambda w: False, windows_for=lambda n, a=None: _open2)
            async def _first(ok, **k):
                return next((w for w in _open2 if ok(w)), None)
            _xc2.wait_window, _xc2.open_app = _first, lambda *a, **k: Computer.open_app(_xc2, *a, **k)
            try:  # one more window: made, told to be made (VS Code's kind), or said that none came
                _g.update(windows=lambda: list(_open2), activate=lambda h: True)
                _g["launch"] = lambda app, args=None: (_ran2.append(args), _open2.append(_ty.SimpleNamespace(hwnd=3, title="core - Cursor", view=lambda: {"hwnd": 3})))
                _here = str(Path(__file__).parent)
                assert asyncio.run(Computer.open_project(_xc2, _here, "Cursor"))["ok"] and _ran2 == [["--new-window", _here]], ("a project never takes the place of what a window holds", _ran2)
                for name_, makes_, ok_, args_ in (("Notepad", True, True, None), ("Cursor", True, True, ["--new-window"]), ("Spotify", False, False, None), ("Opex", False, False, 0)):
                    _ran2.clear(), _open2.__setitem__(slice(None), _open2[:1])
                    _g["launch"] = lambda app, args=None: (_ran2.append(args), makes_ and _open2.append(_ty.SimpleNamespace(hwnd=2, view=lambda: {"hwnd": 2})))
                    _r = asyncio.run(Computer.new_window(_xc2, name_))
                    assert _r["ok"] is ok_ and _ran2 == ([] if args_ == 0 else [args_]) and ("Opened a new" if ok_ else "isn't installed" if args_ == 0 else "No second") in _r["text"] and _r.get("focused", True), (name_, _r, _ran2)
            finally:
                _g.update(_was2)
            from . import office as _of2  # a new Word document (2026-12-30): by Office itself; "paste it in Word" takes the one that is open, never its start page
            _was4, _blank_o, _made_o = {k: _g[k] for k in ("windows", "activate")}, _of2.blank, []
            _start_o, _doc_o = (_ty.SimpleNamespace(hwnd=h, title=t, process="WINWORD.EXE", view=lambda: {}) for h, t in ((1, "Word"), (2, "Rent letter - Word")))
            _new_o = _ty.SimpleNamespace(hwnd=3, title="Document1 - Word", process="WINWORD.EXE", view=lambda: {})
            _xc4 = _ty.SimpleNamespace(apps=_ty.SimpleNamespace(find=lambda n: asyncio.sleep(0, {"name": "Word"})))
            _xc4.new_document = lambda *a: Computer.new_document(_xc4, *a)
            try:
                _of2.blank = lambda kind, front: (_made_o.append(kind), _open2.append(_new_o), ("Document1", 3))[-1]
                _g.update(windows=lambda: list(_open2), activate=lambda h: True)
                for _has_o, _if_o, _n_o, _says_o in (([], False, 1, "Opened a new, empty document in Word: Document1."), ([_doc_o], False, 1, "Opened a new"), ([_doc_o], True, 0, "Switched to Rent letter - Word."), ([_start_o], True, 1, "Opened a new"), ([], True, 1, "Opened a new")):
                    _made_o.clear(), _open2.__setitem__(slice(None), _has_o)
                    _r = asyncio.run(Computer.new_window(_xc4, "word", _if_o))
                    assert _r["ok"] and _r["verified"] and len(_made_o) == _n_o and _r["text"].startswith(_says_o), (_has_o, _if_o, _r)
                def _no_o(kind, front):
                    raise _of2.OfficeError("Word refused: it is busy.")
                _of2.blank = _no_o
                assert not asyncio.run(Computer.new_window(_xc4, "word"))["ok"], "Office's no is said"
            finally:
                _of2.blank = _blank_o
                _g.update(_was4)
            _was3, _n3 = {k: _g[k] for k in ("press", "clip_count", "activate", "in_terminal", "COPY_WAIT_S")}, [5]  # Ctrl+C with nothing selected is said (2026-12-29)
            _c3 = _ty.SimpleNamespace(front=lambda: _ty.SimpleNamespace(hwnd=1, title="Notes", process="notepad.exe", view=lambda: {}))
            try:
                _g.update(activate=lambda h: True, in_terminal=lambda h: False, clip_count=lambda: _n3[0], COPY_WAIT_S=0.1, press=lambda k: _n3.__setitem__(0, 6))
                assert asyncio.run(Computer.keys(_c3, ["ctrl", "c"]))["text"] == "Copied what was selected in Notes."
                _g["press"] = lambda k: None
                assert "Nothing was copied" in asyncio.run(Computer.keys(_c3, ["ctrl", "c"]))["text"] and asyncio.run(Computer.keys(_c3, ["ctrl", "v"]))["ok"]
                _g["in_terminal"] = lambda h: True
                assert asyncio.run(Computer.keys(_c3, ["ctrl", "c"]))["ok"], "in a terminal Ctrl+C stops what runs"
            finally:
                _g.update(_was3)
            # a video's speed (2026-12-29): the page's own keys, a quarter at a time from the slowest; nothing pressed in a text box or without a video
            _g.update(press=lambda k: _pressed.append("".join(k).replace("shift", "")))
            _xc.browser_windows = lambda *a: [_n, _yt]
            for front_, box_, to_, keys_, ok_ in ((_yt, False, 1.5, "," * 8 + "." * 5, True), (_n, False, 0.25, "," * 8, True), (_yt, False, "faster", ".", True), (_yt, False, "slower", ",", True), (_yt, False, "captions", "c", True), (_yt, False, "mini", "i", True), (_yt, True, "captions", "", False), (_yt, True, 2, "", False), (_yt, None, 2, "", False)):
                _pressed.clear(), _fs.update(box=box_)
                _xc.front = lambda: front_
                _r = asyncio.run(_xc.speed(to_))
                assert "".join(_pressed) == keys_ and _r["ok"] is ok_, (to_, box_, _pressed, _r)
            _xc.browser_windows, _xc.front = (lambda *a: [_n]), (lambda: _n)
            assert not asyncio.run(_xc.speed(2))["ok"], "no video: said so"
            _says, _tw = _g["notepad_says"], _xc.target_window
            _xc.target_window = lambda app=None: asyncio.sleep(0, (_ty.SimpleNamespace(hwnd=6, title="list - Notepad", view=lambda: {}), None))
            try:  # Notepad's own words, a long one cut and counted, none with a password in it
                for held_, ok_, says_ in (("buy chalk\ncall the bank\n", True, "In list - Notepad:\nbuy chalk\ncall the bank"), ("", True, "Nothing is written in list - Notepad."), ("a " * 3000, True, "1,999 more characters."), ("my wifi password is Kite7Lamp3Moss9!", False, "a password")):
                    _g["notepad_says"] = lambda h: held_
                    _r = asyncio.run(_xc.read("window", "Notepad"))
                    assert _r["ok"] is ok_ and says_ in _r["text"] and "Kite7" not in str(_r), _r
            finally:
                _g["notepad_says"] = _says
                _xc.target_window = _tw
            del _xc.browser_windows, _xc.front
        finally:
            _g.update(_was)
        _xc.open = lambda t: asyncio.sleep(0, done("Opened Notepad.", verified=True))
        _xc.typing_target = lambda t: asyncio.sleep(0, (_ty.SimpleNamespace(hwnd=3, pid=4, title="Untitled - Notepad"), None))
        _xc.type = lambda text, w=None: (_typed.append(text), asyncio.sleep(0, done(f"Pasted {len(text)} characters into Untitled - Notepad.",
                                                                                     verified=True)))[1]
        _xc.elements = lambda w, query=None, limit=None: asyncio.sleep(0, list(_buttons))
        _xc.driver.call = _xcall
        _sel[0] = "the selected words"
        r = asyncio.run(_xc.transfer("chatgpt", "notepad", "this"))
        assert r["ok"] and _typed == ["the selected words"] and r["text"].startswith("Copied the selected words from ChatGPT (18 characters)."), r
        _sel[0], _buttons[:] = None, [{"name": "Copy", "role": "Button", "frame": {"y": 120}, "element_token": "old"},
                                      {"name": "Copy message", "role": "Button", "frame": {"y": 880}, "element_token": "newest"},
                                      {"name": "Copy link", "role": "Button", "frame": {"y": 990}, "element_token": "not-a-copy-of-an-answer"}]
        r = asyncio.run(_xc.transfer("chatgpt", "notepad", "this"))
        assert r["ok"] and _clicked == ["newest"] and _typed[-1] == "the last answer's words" and "its own Copy button" in r["text"], (r, _clicked)
        _pressed.clear()
        r = asyncio.run(_xc.transfer("chatgpt", "notepad", "the last answer"))
        assert r["ok"] and "ctrl+c" not in _pressed and _clicked[-1] == "newest", "the last answer: its Copy button, no Ctrl+C on the owner's selection"
        _buttons.clear()
        _clip["t"], n_typed = "the owner's words", len(_typed)
        r = asyncio.run(_xc.transfer("chatgpt", "notepad", "this"))
        assert not r["ok"] and "Nothing is selected in ChatGPT" in r["text"] and len(_typed) == n_typed and _clip["t"] == "the owner's words", r
        _sel[0] = "sk-abcdefghijklmnopqrstuvwxyz0123456789"
        r = asyncio.run(_xc.transfer("chatgpt", "notepad", "this"))
        assert not r["ok"] and "password" in r["text"] and len(_typed) == n_typed, "a key is never pasted"
        assert "isn't open" in asyncio.run(_xc.transfer("signal", "notepad", "this"))["text"]
    finally:
        activate, press, set_clipboard, clipboard_text, COPY_WAIT_S = _real_ui
    # "find the word X on this page" (2026-12-23, stand-ins for the window): typed only into a find box that opened, and the bar's own count is told
    _real_ui = activate, press, type_unicode, focus_text, find_box, find_count, FIND_BOX_S
    _typed, _boxes, _told, _held = [], [], [""], [None]
    activate, press, type_unicode, FIND_BOX_S = (lambda h: True), (lambda k: _typed.append("+".join(k))), _typed.append, 0
    find_box, find_count, focus_text = (lambda: _boxes.pop(0) if len(_boxes) > 1 else _boxes[0]), (lambda el: _told[0]), (lambda: _held[0])
    try:
        _fw = Computer()
        _fw.front = lambda: _ty.SimpleNamespace(hwnd=1, title="Bills - Google Chrome", process="chrome.exe", view=lambda: {})
        for boxes, told, held, ok, ver, words in (
                ([None, None, ((1,), "Find", 0)], "Result 1 of 3", "due", True, True, "is there 3 times"), ([None, ((1,), "Find", 0)], "1/1", "due", True, True, "is there once"),
                ([None, ((1,), "Find", 0)], "No results", "due", True, True, "isn't there"), ([None, ((1,), "Find", 0)], "0/0", "due", True, True, "isn't there"),
                ([((1,), "Find", 0)], "", "due", True, None, "doesn't tell me"), ([None, ((1,), "Find", 0)], "", "overdue", False, None, "holds “overdue”"),
                ([None], "", None, False, None, "typed nothing"), ([((7,), "Search the shop", 0)], "", None, False, None, "typed nothing")):
            _typed.clear()
            _boxes[:], _told[0], _held[0] = boxes, told, held
            r = asyncio.run(_fw.find_word("due"))
            assert r["ok"] == ok and (not ok or r["verified"] == ver) and words in r["text"] and _typed == ["ctrl+f"] + ([] if "typed nothing" in words else ["due"]), (boxes, r, _typed)
        _fw.front = lambda: _ty.SimpleNamespace(hwnd=1, title="Inbox", process="OUTLOOK.EXE", view=lambda: {})
        _typed.clear()
        assert not asyncio.run(_fw.find_word("due"))["ok"] and not _typed, "Ctrl+F forwards a mail in Outlook"
    finally:
        activate, press, type_unicode, focus_text, find_box, find_count, FIND_BOX_S = _real_ui
    # the apps a request comes close to: what the plain pairwise check (before 2026-10-24) found, faster
    _items = [{"name": n} for n in ("Spotify", "Visual Studio Code", "WhatsApp", "Microsoft Word", "Calculator", "Notepad++", "Steam")]

    def _plain(text):
        w = _norm(text).split()
        sp = {" ".join(w[i:i + n]) for n in (1, 2, 3) for i in range(len(w) - n + 1)} - FILLER_WORDS
        return [a["name"] for a in _items if any(s == _norm(a["name"]) or (len(s) > 3 and (s in _norm(a["name"]).split() or
                                                difflib.SequenceMatcher(None, s, _norm(a["name"])).ratio() >= 0.8)) for s in sp)]
    for _t in ("open spotfy and code", "type it in microsoft wrd please", "calculater", "what's app", "steam", "notepad++ now",
               "the weather today in Mumbai", "open the steam app and whats app", "word"):
        assert apps_near(_t, _items) == _plain(_t), (_t, apps_near(_t, _items), _plain(_t))
    assert apps_near("open spotfy and code", _items) == ["Spotify", "Visual Studio Code"] and apps_near("", _items) == []
    _apps = Apps(None)
    _apps.items, _apps.at = [{"name": "Norton 360 for Gamers", "launch_path": "n.exe"}, {"name": "Spotify", "launch_path": "s.exe"}], time.monotonic()
    import asyncio as _a
    assert _a.run(_apps.find("for")) is None and _a.run(_apps.find("me")) is None and _a.run(_apps.find("the app")) is None, "filler words open nothing"
    assert _a.run(_apps.find("spotify"))["name"] == "Spotify" and _a.run(_apps.find("norton"))["name"] == "Norton 360 for Gamers"
    assert _a.run(_apps.near("spotfy")) == "Spotify" and _a.run(_apps.near("note where")) is None, "a near name is asked about; nonsense isn't"
    # one of the two sources gives no answer: what is known stays, and the list is read again soon; both back: whole again
    async def _half():
        global start_apps, APPS_HALF_S
        keep, starts, reads = (start_apps, APPS_HALF_S), {}, []

        async def list_apps(*a, **k):
            reads.append(1)
            if not drives:
                raise ComputerError("no answer")
            return {"apps": drives}

        async def start_apps():
            return starts
        app = lambda n, **k: {"name": n, "launch_path": f"{n}.exe", "kind": "desktop", **k}  # noqa: E731
        h, APPS_HALF_S = Apps(types.SimpleNamespace(call=list_apps)), 0.05
        drives, whole = [app("Paint"), app("VLC")], {"OpenAI.ChatGPT_x!ChatGPT": "ChatGPT", "Spot.Music_x!Spotify": "Spotify", "x.lnk": "Paint"}
        names = lambda: sorted(a["name"] for a in h.items if a["name"] not in WINDOWS_TOOLS)  # noqa: E731

        async def until(ok):
            for _ in range(200):
                if ok():
                    return
                await asyncio.sleep(0.05)
            raise AssertionError((names(), h.half, len(reads)))
        try:
            await h.all()
            assert names() == ["Paint", "VLC"] and h.half == 1, ("the first list after a start, without Windows' Start list", h.items)
            starts = whole
            await until(lambda: h.half == 0)
            assert names() == ["ChatGPT", "Paint", "Spotify", "VLC"], ("whole by itself, nobody asked in between", h.items)
            before, starts, drives = h.items, {}, [app("Paint"), app("VLC"), app("Blender"), app("Spotify - Music and Podcasts", kind="uwp", bundle_id="Spot.Music_x")]
            await h.all(refresh=True)
            assert names() == ["Blender", "ChatGPT", "Paint", "Spotify", "VLC"] and h.items[:len(before)] == before, ("the known stays, each app once", h.items)
            starts, drives = {**whole, "y.lnk": "Krita"}, []
            await until(lambda: "Krita" in names())
            assert "VLC" in names() and h.half, ("the driver silent", h.items)
            await until(lambda: h.half == APPS_HALF_TRIES + 1)
            n = len(reads)
            await asyncio.sleep(0.3)
            assert len(reads) == n, "a source that is gone for good isn't asked for ever"
            drives = [app("Paint")]
            await h.all(refresh=True)
            assert names() == ["ChatGPT", "Krita", "Paint", "Spotify"] and h.half == 0, ("both back: an app taken off is gone", h.items)
        finally:
            start_apps, APPS_HALF_S = keep
    asyncio.run(_half())
    _apps.items = [{"name": "Windows Notepad", "launch_path": "n.exe"}, {"name": "Microsoft Photos", "launch_path": "p.exe"}]  # (the driver's names)
    assert _a.run(_apps.find("notpad"))["name"] == "Windows Notepad", "a typo of a well-known name opens it (2026-10-20: it failed)"
    assert _a.run(_apps.near("photo shop")) == "Microsoft Photos" and _a.run(_apps.find("photo shop")) is None, "asked about by its own word, not opened"
    _apps.items += [{"name": "WhatsApp", "launch_path": "w.exe"}, {"name": "What is new in the latest version", "launch_path": "x.exe"}]
    assert _a.run(_apps.near("what's app")) == "WhatsApp", "the name as said, “app” and all"
    assert sounds_like("chatgbd", "chatgpt") and sounds_like("jetgbt", "chatgpt") and sounds_like("spotifi", "spotify"), "heard as it sounds"
    reset = {"name": "VLC media player - reset preferences and cache files", "kind": "desktop",
             "launch_path": '"C:\\Program Files\\VideoLAN\\VLC\\vlc.exe" --reset-config --reset-plugins-cache vlc://quit'}
    _apps.items = merge_start([reset], {"{6D809377-6AF0-444B-8957-A3773F02200E}\\VideoLAN\\VLC\\vlc.exe": "VLC media player",
                                        "Microsoft.AutoGenerated.{51325390}": "VLC media player skinned", "SpotifyAB.Spotify_x!Spotify": "Spotify",
                                        "https://help.example": "Help site"})
    assert [(a["name"], a["kind"]) for a in _apps.items] == [(reset["name"], "desktop"), ("VLC media player", "desktop"), ("Spotify", "uwp")], \
        "the apps only the Start list had, a Store app among them (2026-10-26: with the driver's list empty, Spotify wasn't there)"
    assert _apps.items[2]["bundle_id"] == "SpotifyAB.Spotify_x" and _apps.items[2]["launch_path"] == "shell:appsFolder\\SpotifyAB.Spotify_x!Spotify"
    assert [a["name"] for a in merge_start([{"name": "Spotify - Music", "kind": "uwp", "bundle_id": "SpotifyAB.Spotify_x", "launch_path": "x"}],
                                           {"SpotifyAB.Spotify_x!Spotify": "Spotify"})] == ["Spotify - Music"], "a package the driver listed: once"
    assert _a.run(_apps.find("spotify", scored=True))[1] >= 100 and _a.run(_apps.find("nothing like it", scored=True)) == (None, 0)
    assert not any(map(app_name, ("bluetooth settings", "wifi settings", "update check settings", "gmail compose", "youtube watch later", "amazon orders", "whatsapp web"))) and all(map(app_name, ("google drive", "instagram", "youtube music", "settings", "netflix")))
    assert [app_name(t) for t in ("Spotify", "github.com", "downloads", "C:\\x\\y.exe", "my report.docx", "the", " vs code ")] == \
        ["Spotify", None, None, None, None, None, "vs code"], "only a name is looked for among the apps"
    vlc = _a.run(_apps.find("vlc"))
    assert vlc["name"] == "VLC media player" and Path(exe_of(vlc)).name == "vlc.exe", ("never the reset shortcut for “vlc” (2026-10-16)", vlc)
    assert _a.run(_apps.find("reset vlc")) is reset and _a.run(_apps.find("vlc media player")) is vlc
    assert not sounds_like("word", "wired") and not sounds_like("chatgpt", "shotcut") and not sounds_like("cam", "camera"), "short or different names stay apart"
    assert exe_of({"launch_path": "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"}).endswith("chrome.exe")
    assert exe_of({"launch_path": '"C:\\Users\\x\\AppData\\Local\\Discord\\Update.exe" --processStart Discord.exe'}).endswith("Update.exe")
    assert special_folder("downloads folder") and special_folder("nonsense folder") is None
    assert special_folder("my C drive") == special_folder("drive C") == special_folder("local disk c") == "C:\\" and special_folder("a drive") is None and special_folder("google drive") is None
    lines = [{"text": "Log in", "x": 10, "y": 20, "w": 40, "h": 10, "words": [{"text": "Log", "x": 10, "y": 20, "w": 18, "h": 10},
                                                                              {"text": "in", "x": 32, "y": 20, "w": 18, "h": 10}]}]
    assert find_text(lines, "login")["x"] == 10 and find_text(lines, "sign up") is None
    assert vk_of("ctrl") == 0x11 and vk_of("F5") == 0x74 and vk_of("a") == ord("A")

    assert titled(site_word("https://researchengine.netlify.app"), "Research Engine · Live Intelligence - Google Chrome") and titled("github", "GitHub · Home") \
        and not titled("netlify", "Research Engine") and not titled("", "New Tab")

    class _W:  # Dotpals' marks: where a thing is, as a rectangle to circle, by each way find() finds it; nothing clicked
        title, hwnd = "Notepad", 1

        def view(self):
            return {"title": self.title}

    async def _found(label, w, roles=None):
        return {"save": {"element": {"name": "Save", "frame": {"x": 100, "y": 50, "width": 60, "height": 24}}},
                "open": {"point": (300, 200), "text": "Open", "box": (280.4, 190, 40, 20)},
                "gear": {"point": (500, 400), "text": "gear", "via": "jev", "box": None}}.get(label)
    # 2026-12-23: "Look at my screen" off is off for a click, a check and the goal loop too (until then only the four looking actions asked): no picture
    # of a window is taken, by anyone; a control is still found by its name, and what only a picture could find says why it wasn't
    _shots, _real = [], (grab, ocr)

    async def _no_words(img):
        return []

    async def _jev_look(label, img):
        _shots.append(label)
    try:
        grab, ocr = (lambda rect=None: _shots.append(rect)), _no_words
        _lc = Computer()
        _lw = _ty.SimpleNamespace(hwnd=1, pid=2, title="Paint", process="mspaint.exe", rect=(0, 0, 9, 9), view=lambda: {})
        _lc.front, _lc.look = (lambda: _lw), _jev_look
        _lc.driver = _ty.SimpleNamespace(available=lambda: False)  # (the real one would be asked about this made-up window)
        _lc.elements = lambda w, query=None, limit=None: asyncio.sleep(0, [{"name": "Save", "role": "Button", "element_token": "s", "frame": {"x": 1, "y": 1, "width": 2, "height": 2}}])
        assert asyncio.run(_lc.find("the gear", _lw)) is None and _shots == [(0, 0, 9, 9), "the gear"], ("on: a picture, then Jev's look at it", _shots)
        _shots.clear()
        _lc.may_look = lambda: False
        assert asyncio.run(_lc.find("save", _lw))["element"]["element_token"] == "s", "off: its name still finds it"
        for _step in (_lc.click("the gear"), _lc.type("hi", field="the gear"), _lc.drag("the gear", "save"), _lc.move_mouse(target="the gear")):
            _r = asyncio.run(_step)
            assert not _r["ok"] and "couldn't find" in _r["text"] and "“Look at my screen” is off" in _r["text"], _r
        assert "E1 Button 'Save'" in asyncio.run(_lc.observe(w=_lw))["text"], "the goal loop goes by the controls"
        for _step in (_lc.capture(_lw), _lc.read("window")):
            try:
                asyncio.run(_step)
                raise AssertionError("a picture was taken")
            except ComputerError as _e:
                assert str(_e) == LOOK_OFF
        assert _shots == [], ("off: not one picture", _shots)
    finally:
        grab, ocr = _real
    _pc = Computer.__new__(Computer)
    _pc.front, _pc.find = (lambda: _W()), _found
    _r = _a.run(_pc.point("save"))
    assert _r["ok"] and _r["marks"] == [{"kind": "circle", "rect": [100, 50, 60, 24], "label": "Save"}] and _r["text"] == "Found “Save” in Notepad.", _r
    assert _a.run(_pc.point("open"))["marks"][0]["rect"] == [280, 190, 40, 20] and "reading the screen" in _a.run(_pc.point("open"))["text"]
    assert _a.run(_pc.point("gear"))["marks"][0]["rect"] == [476, 376, 48, 48], "a point only (Jev): a square round it"
    assert _a.run(_pc.point("save", kind="highlight"))["marks"] == [{"kind": "highlight", "rect": [100, 50, 60, 24], "label": ""}]
    assert not _a.run(_pc.point("nothing"))["ok"] and _a.run(Computer.point(type("C", (), {"front": lambda self: None})(), "x"))["ok"] is False
    _pc.own_name = lambda: "Monday"
    _real_windows, windows = windows, lambda: [Win(1, 1, "Monday", "Monday.exe"), Win(2, 2, "New Tab - Google Chrome", "chrome.exe"),  # noqa: E731
                                               Win(3, 3, "GitHub - Google Chrome", "chrome.exe"), Win(4, 4, "Claude", "claude.exe"),
                                               Win(5, 5, "hello I'm monday - Notepad", "Notepad.exe"), Win(6, 6, "Book1 - Excel", "EXCEL.EXE")]
    assert [w.hwnd for w in _pc.windows_named("open chrome and write hello I'm monday and same thing to the notepad too")] == [2, 5], \
        "every app the words name, its window used last; never Monday's own (2026-12-22)"
    assert [w.hwnd for w in _pc.windows_named("open chrome and write hi", [9, 3])] == [3], "the window worked in, not the owner's on top of it"
    assert [w.hwnd for w in _pc.windows_named("put it in Excel.")] == [6] and not _pc.windows_named("excellent notes on chromecast")
    # an app's windows by its program, never by a title that only mentions it (2026-12-22: a Claude window named after Notepad)
    _real_fam, _real_prog = family, _program
    _open = [Win(1, 1, "Fix Monday's agent typing into Chrome and Notepad", "claude.exe"), Win(2, 2, "How to use Notepad - Google Chrome", "chrome.exe"),
             Win(3, 3, "notes - Notepad", "Notepad.exe"), Win(4, 4, "#general | Friends - Discord", "Discord.exe"), Win(5, 5, "Calculator", "ApplicationFrameHost.exe"),
             Win(6, 6, "Lofi - YouTube - Google Chrome", "chrome.exe"), Win(7, 7, "Administrator: Command Prompt", "WindowsTerminal.exe"),
             Win(8, 8, "Sign in to Steam", "steamwebhelper.exe"), Win(9, 9, "word list - Excel", "EXCEL.EXE"), Win(10, 10, "Notepad", "claude.exe")]
    windows, family = (lambda: _open), (lambda pid: {1: "claude_x", 10: "claude_x", 3: "microsoft.windowsnotepad_y"}.get(pid, ""))
    _program = lambda pid, hwnd: {8: r"c:\steam\bin\cef\steamwebhelper.exe", 4: r"c:\u\discord\app-1\discord.exe"}.get(pid, "")  # noqa: E731
    try:
        def _of(name, path=None, **k):
            return [w.hwnd for w in _pc.windows_for(name, {"name": name, "launch_path": path, **k} if path or k else None)]
        assert _of("Windows Notepad", kind="uwp", bundle_id="Microsoft.WindowsNotepad_y") == _of("notepad") == [3], \
            "neither a chat nor a web page about it, however named"
        assert _of("Discord", r"C:\u\Discord\Update.exe --processStart Discord.exe") == [4] and _of("Steam", r"C:\Steam\steam.exe") == [8]
        assert _of("Calculator", kind="uwp", bundle_id="Microsoft.WindowsCalculator_y") == [5] and _of("Command Prompt", r"C:\w\cmd.exe") == [7]
        assert _of("Google Chrome", r"C:\g\chrome.exe") == _of("chrome") == [2, 6] and _of("YouTube") == [6] and _of("Word", r"C:\o\WINWORD.EXE") == []
        _pr = [{"pid": w.pid, "name": w.process} for w in _open]
        assert [p["pid"] for p in process_matches("notepad", _pr[:9], {w.pid: w.title for w in _open})] == [3], "force close: never the chat or the browser"
        assert process_matches("youtube", _pr, {6: "Lofi - YouTube - Google Chrome"}) == [], "the browser isn't ended for a tab"

        class _Hands:  # what Windows is asked to do with every window, and nothing done (2026-12-23)
            def __init__(self, stays=()):
                self.got, self.down, self.stays = [], set(), set(stays)

            def PostMessageW(self, h, msg, *_):
                self.got.append(h)
                _open[:] = [w for w in _open if w.hwnd != h or h in self.stays]

            def ShowWindowAsync(self, h, how):
                self.got.append(h)
                (self.down.add if how == SW_MINIMIZE else self.down.discard)(h)

            def IsIconic(self, h):
                return h in self.down
        _real_user32, _was = user32, list(_open)

        class _NoApps:
            async def find(self, t):
                return None
        user32, _pc.apps, CLOSE_WAIT_S = _Hands(stays={9}), _NoApps(), 0.3
        try:
            _r = asyncio.run(_pc.all_windows("minimize", keep="chrome"))
            assert _r["verified"] and user32.down == {w.hwnd for w in _was} - {2, 6}, (_r, user32.down)
            assert asyncio.run(_pc.all_windows("restore"))["text"] == "Brought back 8 windows." and not user32.down and user32.got[-1] == 1, "the one in front, last"
            _r = asyncio.run(_pc.all_windows("close", keep="crome browser"))
            assert not _r["ok"] and _open == _was, "a name that isn't there closes nothing"
            _r = asyncio.run(_pc.all_windows("close"))
            assert _r["verified"] is False and _r["text"].startswith("Closed 9 windows. Still open: word list - Excel."), _r
        finally:
            user32, CLOSE_WAIT_S, _open[:] = _real_user32, 5, _was
            del _pc.apps
        assert [p["pid"] for p in process_matches("youtube", _pr, {6: "Lofi - YouTube - Google Chrome"}, loose=True)] == [6]
        assert [p["pid"] for p in process_matches("minecraft", [{"pid": 1, "name": "javaw.exe"}], {1: "Minecraft 1.20.1"})] == [1]
        # a program is ended by its own name, never by a longer one that holds the word (2026-12-23: "edge" took every app's msedgewebview2)
        _pn = lambda q, *names: [p["name"] for p in process_matches(q, [{"pid": i, "name": n} for i, n in enumerate(names)], {})]  # noqa: E731
        assert _pn("edge", "msedge.exe", "msedgewebview2.exe") == ["msedge.exe"] and _pn("word", "WINWORD.EXE", "1Password.exe", "wordpad.exe") == ["WINWORD.EXE"]
        assert _pn("note", "ONENOTE.EXE", "Notepad.exe") == [] and _pn("notepad", "Notepad.exe", "notepad++.exe") == ["Notepad.exe"]
        assert _pn("teams", "ms-teams.exe") and _pn("whatsapp", "WhatsApp.Root.exe") and _pn("epic games", "EpicGamesLauncher.exe") and _pn("obs", "obs64.exe")
    finally:
        windows, family, _program = _real_windows, _real_fam, _real_prog
    # which window "this" is (2026-12-23): the one in use, not a video kept on top; a dialog's own window when the dialog is in front
    _fc = Computer.__new__(Computer)
    _fc.own_name = lambda: "Monday"
    _real_u, _fg, _root = user32, [0], {}
    user32 = _types.SimpleNamespace(GetForegroundWindow=lambda: _fg[0], GetAncestor=lambda h, how: _root.get(h, h), GetWindowLongW=lambda h, i: 0x8 if h == 1 else 0,
                             WindowFromPoint=lambda p: 8, GetWindowThreadProcessId=lambda h, r: 0, MonitorFromWindow=lambda h, f: h != 4)
    windows = lambda: [Win(1, 1, "Picture in picture", "chrome.exe"), Win(4, 4, "Monday's own Chrome, left of the screen", "chrome.exe"), Win(2, 2, "Behind - Notepad", "Notepad.exe"), Win(3, 3, "Report - Word", "WINWORD.EXE")]  # noqa: E731
    try:
        _fg[0] = 3
        assert _fc.front().hwnd == 3, "the window in use"
        _fg[0], _root[8] = 8, 3
        assert _fc.front().hwnd == 3 and in_front(3) and not in_front(2), "its own dialog in front: still that window"
        assert covers(windows()[3], (5, 5)) and not covers(windows()[2], (5, 5)), "what lies under a point"
        _fg[0] = 99
        assert _fc.front().hwnd == 2, "Monday's own window in front: the next one that isn't kept on top, and that a screen shows"
    finally:
        user32, windows = _real_u, _real_windows
    # a force close says what it couldn't end, and what it will end
    _P = [{"pid": 1, "name": "explorer.exe", "mb": 5.0, "parent": 0}, {"pid": 2, "name": "Claude.exe", "mb": 100.0, "parent": 1}, {"pid": 3, "name": "cmd.exe", "mb": 1.0, "parent": 2}, {"pid": 4, "name": "node.exe", "mb": 200.0, "parent": 3},
          {"pid": 5, "name": "node.exe", "mb": 30.0, "parent": 0}, {"pid": 7, "name": "node.exe", "mb": 20.0, "parent": 5}, {"pid": 6, "name": "powershell.exe", "mb": 9.0, "parent": 1}]
    assert {k: (g["own"], g["helpers"]) for k, g in by_app(_P).items()} == {"explorer.exe": (5.0, False), "claude.exe": (301.0, True), "node.exe": (50.0, False), "powershell.exe": (9.0, False)}, by_app(_P)
    _G = [{"name": "chrome.exe", "count": 30, "mb": 1000.0, "own": 3072.0, "cpu": 31.0}, {"name": "MsMpEng.exe", "count": 1, "mb": 1300.0, "own": 300.0, "cpu": 40.0}, {"name": "MemCompression", "count": 1, "mb": 9000.0, "own": 9000.0, "cpu": 0.0}]
    assert slow_words(85, 0.8, 15.7, _G, 100, 1, False) == ("Memory is nearly full: 0.8 of 16 GB is free. The most is held by Chrome (3.0 GB), Windows' virus scanner (0.3 GB). Closing what you don't need of that helps most. "
                                                             "The processor is 85% busy: mostly Windows' virus scanner (40%), Chrome (31%).")
    _bat = lambda pct, plugged: types.SimpleNamespace(percent=pct, power_plugged=plugged)  # noqa: E731
    # the charger: what arrives and since when; one that comes and goes is told
    _day = datetime(2026, 12, 25, 21, 43).timestamp()
    _went = [(_day - 3 * 3600, False), (_day - 4 * 3600, True), (_day - 5 * 3600, False), (_day - 6 * 3600, True), (_day - 24 * 3600, False)]
    _b70, _at = types.SimpleNamespace(percent=70, power_plugged=False), 1_000_000.0
    _lets = [(_at, False), (_at - 60, True), (_at - 280, False)]  # gone, back for a minute, gone again
    assert loose_charger(_b70, _lets, _at) == ("The charger let go twice within the hour, this time after 60 seconds (battery 70%). If that wasn't you, "
                                               "push both ends of the cable in firmly or try another socket."), loose_charger(_b70, _lets, _at)
    assert len(loose_charger(_b70, _lets, _at)) < 200, "a notification holds it whole"
    assert "after 1 second (" in loose_charger(_b70, [(_at, False), (_at - 1, True), (_at - 280, False)], _at)
    assert "3 times" in loose_charger(_b70, [(_at, False), (_at - 900, True), (_at - 960, False), (_at - 1000, True), (_at - 1100, False)], _at) and "after 15 minutes" in \
        loose_charger(_b70, [(_at, False), (_at - 900, True), (_at - 960, False), (_at - 1000, True), (_at - 1100, False)], _at)
    for _own in ([], [(_at, False)], [(_at, False), (_at - 100, True)], [(_at, False), (_at - 1500, True), (_at - 1800, False)],  # Windows says nothing; pulled out; moved to another room
                 _lets[1:], [(_at - 2, True), (_at - 5, False)], [(t - 2400, came) for t, came in _lets]):  # back again; out and right back in; 40 minutes ago, the laptop slept since
        assert loose_charger(_b70, _own, _at) == "", _own
    _cw = charger_words(types.SimpleNamespace(percent=38, power_plugged=False, secsleft=600), _went, False, _day)
    assert _cw.startswith("No power has reached this laptop since 18:43. The battery is at 38%, about 10 minutes left. If the charger is plugged in,") and "went away 3 times" in _cw, _cw
    assert charger_words(_bat(54, True), [(_day - 600, True), (_day - 900, False)], True, _day) == "Power has been arriving since 21:33. The battery is at 54% and charging."
    assert "isn't charging right now" in charger_words(_bat(60, True), [], False, _day) and charger_words(_bat(100, True), [], False, _day) == "Power is arriving. The battery is at 100%."
    assert charger_words(_bat(60, True), [(_day - 23 * 3600, True)], True, _day).startswith("Power has been arriving since 22:43 yesterday.") and "since" not in charger_words(_bat(60, False), [(_day, True)], None, _day)
    assert charger_words(None, []) == "Windows reports no battery on this PC."
    assert uptime_text(_day - 2 * 86400 - 3 * 3600 - 300, _day) == "Windows last started fresh on Wednesday, 23 December at 18:38: 2 days and 3 hours ago.", uptime_text(_day - 2 * 86400 - 3 * 3600 - 300, _day)
    _slog = lambda a, b: f"<Data Name='SleepTime'>{datetime.fromtimestamp(a).astimezone(timezone.utc):%Y-%m-%dT%H:%M:%S}.376Z</Data><Data Name='SleepDuration'>9</Data><Data Name='WakeTime'>{datetime.fromtimestamp(b).astimezone(timezone.utc):%Y-%m-%dT%H:%M:%S}.1Z</Data>"  # noqa: E731
    _noon = datetime(2026, 12, 25, 12).timestamp()
    assert slept_words(_slog(_noon - 13 * 3600, _noon - 3600), _noon) == "This PC last slept from 23:00 yesterday to 11:00 today: 12 hours.", slept_words(_slog(_noon - 13 * 3600, _noon - 3600), _noon)
    assert slept_words(_slog(_noon - 7260, _noon - 3600), _noon) == "This PC last slept from 09:59 today to 11:00: 1 hour and 1 minute." and "on Tuesday, 22 December" in slept_words(_slog(_noon - 3 * 86400, _noon - 3 * 86400 + 60), _noon)
    assert slept_words("") == "Windows' log names no sleep of this PC."
    _olog = lambda *rows: "".join(f"<Event><System><EventID>{i}</EventID><TimeCreated SystemTime='{datetime.fromtimestamp(_noon + h * 3600).astimezone(timezone.utc):%Y-%m-%dT%H:%M:%S}.1Z'/></System></Event>" for i, h in rows)  # noqa: E731
    _two = _olog((1, -2), (42, -13), (12, -14.99), (13, -15), (1, -25), (42, -40))  # asleep till 11:00 yesterday, a restart at 21:00, asleep from 23:00 till 10:00 today
    assert on_words(_two, "how long was my pc on yesterday", _noon) == "This PC was on for 11 hours and 59 minutes yesterday, from 11:00 to 23:00.", on_words(_two, "how long was my pc on yesterday", _noon)
    assert on_words(_two, "how long has my pc been on today", _noon) == "This PC has been on for 2 hours today, since 10:00." and on_words("", "today", _noon).startswith("Windows' log doesn't say")
    _late = _olog((1, -14), (42, -10), (1, -9), (42, -40))  # past midnight, one hour asleep in the night
    assert on_words(_late, "today", _noon) == "This PC has been on for 11 hours today, from midnight to 02:00 and since 03:00." and on_words(_late, "yesterday", _noon) == "This PC was on for 2 hours yesterday, from 22:00 to midnight."
    assert on_words(_olog((1, -1), (42, -50)), "yesterday", _noon) == "This PC wasn't on at all yesterday." and on_words(_olog((1, -1)), "yesterday", _noon).startswith("Windows' log doesn't say")
    assert on_words(_two, "what's my screen time today", _noon).startswith("Windows doesn't count screen time. This PC has been on for 2 hours today")
    assert all(fact_kind(x) == "ontime" for x in ("what's my screen time today", "show my screen time","how long was my pc on yesterday", "how many hours was my laptop on today", "how long have i been on my laptop today", "when did i turn on my pc this morning", "what time did i shut down my pc yesterday", "when was my computer turned off yesterday"))
    assert fact_kind("how long has my pc been on") == "up" and all(fact_kind(x) != "ontime" for x in ("when did i start the research today", "turn off my pc today", "how long was i on the phone today"))
    assert all(fact_kind(x) == "slept" for x in ("when did my pc last sleep", "when did my laptop wake up", "how long did my pc sleep last night", "when was my computer last asleep")) and fact_kind("how long should i sleep") != "slept" != fact_kind("put my pc to sleep")
    if WIN:
        _pchg = power_changes()
        assert isinstance(_pchg, list) and _pchg == sorted(_pchg, reverse=True) and charging() in (True, False, None), _pchg
    _busy = [{"name": "chrome.exe", "own": 1.0, "cpu": 5.2}, {"name": "CrossDeviceService.exe", "own": 1.0, "cpu": 3.6}, {"name": "Monday.exe", "own": 1.0, "cpu": 4.0}, {"name": "idle.exe", "own": 1.0, "cpu": 0.4}]
    assert battery_words(17, _busy, _bat(46.4, False)).startswith("Chrome works the hardest right now, then Monday, Windows' link to your phone. Of the whole processor: Chrome 5%, Monday 4%, Windows' link to your phone 4%; 17% is in use in all. The battery is at 46%.")
    assert battery_words(2, _busy[3:], _bat(80, True), (50, 45)) == battery_words(2, _busy[3:], _bat(80, True)) and battery_words(2, [], _bat(80, True), (51.3, 29.7)).startswith("The battery is worn: a full charge holds 58% of")
    assert wear_words((50, 45)) == "A full charge holds 90% of what the battery was made for: 45 of 50 Wh. That is healthy." and wear_words((50, 35)).endswith("lasts that much shorter.") and "a new battery" in wear_words((51.3, 29.7))
    for _said, _want in (("how healthy is my battery", True), ("should i replace my battery", True), ("how much ram do i have", True), ("how busy is my pc", True), ("is my laptop ok", True), ("is my disk full", True), ("is the battery charging", True),
                         ("is my phone connected", True), ("what is my serial number", False), ("is my windows activated", False), ("who made this app", False), ("what is using my internet", False), ("is my webcam working", False),
                         ("how much is left on my d drive", True), ("is my hard drive full", True), ("what's wrong with my laptop", True), ("is my hard drive failing", False)):
        assert pc_answers(_said) is _want, _said
    assert not any(rx.search(x) for k, rx in _PC_FACTS for x in ("how full is my ssd", "is my battery charging", "how much battery is left", "which screen is chrome on", "eject my hard drive", "how fast is my ssd", "how many monitors can my laptop support",
                                                                 "change my computer name", "which touch screen laptop should i buy", "is my phone battery healthy", "replace the battery in my remote", "is my touch screen working", "how many cores does an i7 have", "which hard drive should i buy")
                   if k in ("disk", "wear", "screens", "touch", "name", "cpu"))
    assert battery_words(2, _busy[3:], _bat(80, True)) == "No app works hard right now: 2% of the processor is in use. It is plugged in, at 80%." and "battery" not in battery_words(9, _busy, None)
    assert slow_words(90, 8, 15.7, _G[:1] + [{"name": "System", "own": 1.0, "cpu": 5.0}], 100, 1, False) == "The processor is 90% busy.", "mostly only when it is most of it"
    assert memory_words(0.8, 15.7, _G) == "Memory is nearly full: 0.8 of 16 GB is free. The most is held by Chrome (3.0 GB), Windows' virus scanner (0.3 GB). Closing what you don't need of that helps most."
    assert memory_words(8, 15.7, _G).startswith("8.0 of 16 GB of memory is free. The most is held by Chrome (3.0 GB)"), memory_words(8, 15.7, _G)
    assert slow_words(12, 8, 15.7, _G, 100, 1, False).startswith("Nothing stands out right now") and "Drive C has only 3.0 GB" in slow_words(12, 8, 15.7, _G, 3, 9, True) and "9 days" in slow_words(12, 8, 15.7, _G, 3, 9, True)
    _dl = Path(tempfile.mkdtemp(prefix="monday-dl-"))  # waited for by the owner: a download, the battery, the charger (stand-ins)
    _was, _bat = (psutil.sensors_battery, charging), {"percent": 50, "power_plugged": True}
    psutil.sensors_battery, charging = lambda: types.SimpleNamespace(**_bat) if _bat else None, lambda: _bat.get("on")
    try:
        (_dl / "old.crdownload").write_text("x")
        os.utime(_dl / "old.crdownload", (1, 1))
        _t0 = time.time()
        assert happened({"of": "download"}, _t0, _dl)[0] and "no new file" in happened({"of": "download"}, _t0, _dl)[1]
        (_dl / "film.mp4.crdownload").write_text("x")
        assert happened({"of": "download"}, _t0, _dl)[0] is False
        (_dl / "film.mp4.crdownload").rename(_dl / "film.mp4")
        assert happened({"of": "download"}, _t0, _dl) == (True, "The download is done: film.mp4."), happened({"of": "download"}, _t0, _dl)
        assert downloads_text(_dl).startswith("Nothing is downloading now. The last file that came is film.mp4, today at "), downloads_text(_dl)
        (_dl / "b.zip.crdownload").write_text("x")
        assert downloads_text(_dl).startswith("Something is still downloading. The last file that came before it: film.mp4") and downloads_text(_dl, time.time() + 90000).startswith("Nothing is downloading now. The last file that came is film.mp4, on ")
        (_dl / "b.zip.crdownload").unlink()
        assert state_text(True, 30) == "Your PC is on and locked. Somebody used it within the last minute." and state_text(False, 61).endswith("not locked. Nobody has touched it for 1 minute.") and state_text(True, 7300).endswith("for 2 hours.")
        assert happened({"of": "battery", "n": 40, "side": ""})[0] is False and happened({"of": "battery", "n": 50, "side": ""})[0] and happened({"of": "battery", "n": 40, "side": "above"})[0] and happened({"of": "mains", "is": False})[0] is False
        assert happened({"of": "full", "is": True})[0] is False
        _bat.update(percent=97, on=False)
        assert happened({"of": "full", "is": True}) == (True, "The battery is at 97% and doesn't charge any further.")
        _bat.clear()
        assert happened({"of": "mains", "is": True})[0] is None, "a PC without a battery"
    finally:
        psutil.sensors_battery, charging = _was
        shutil.rmtree(_dl, ignore_errors=True)
    import types as _tns  # what the owner selected, typed over only while exactly that is still selected in a box that takes typing (stand-ins: nothing is typed)
    _was, _put, _box = (selected_text, windows, activate, focus_text), [], {"sel": {"text": "we shud go", "edit": True}, "there": "Asha, we should go."}

    async def _ins(text):
        _put.append(text)
        _box["sel"] = None
        return "Typed"
    selected_text, windows, activate, focus_text = lambda h, focused=False: _box["sel"], lambda: [_tns.SimpleNamespace(hwnd=7, title="Notes", view=lambda: {})], lambda h: True, lambda: _box["there"]
    _over = lambda hwnd=7: asyncio.run(Computer.type_over(_tns.SimpleNamespace(insert=_ins), "we shud go", "we should go", hwnd))  # noqa: E731
    try:
        assert not _over(8)["ok"] and not _put and (_r := _over())["ok"] and _r["verified"] and _put == ["we should go"], (_put, _r)
        for _s in (None, {"text": "another", "edit": True}, {"text": "we shud go", "edit": False}):
            _box["sel"] = _s
            assert not (_r := _over())["ok"] and "changed nothing" in _r["text"] and len(_put) == 1, (_s, _r)
        _box.update(sel={"text": "we shud go", "edit": True}, there="Asha,")
        assert _over()["verified"] is False, "typed, and not there: said so"
    finally:
        selected_text, windows, activate, focus_text = _was
    assert selected_text(0) is None, "no such window: nothing"
    assert all(_TERMINAL_CLASS.search(x) for x in ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "TermControl", "mintty")) and not any(_TERMINAL_CLASS.search(x) for x in ("Notepad", "Chrome_WidgetWin_1", "RichEditD2DPT", "_WwG"))
    if sys.platform == "win32":  # the idle time is no process, and Windows' one answer says what psutil says of this one
        _t = {x["pid"]: x for x in process_table(cpu=True)}
        assert 0 not in _t and len(_t) > 20 and abs(_t[os.getpid()]["mb"] - rss_mb(os.getpid())) < 40 and sum(x["cpu"] for x in _t.values()) < 130, (len(_t), _t.get(os.getpid()), rss_mb(os.getpid()), sum(x["cpu"] for x in _t.values()))
    _real_table, _real_proc = process_table, psutil.Process

    class _Stuck:
        def __init__(self, pid):
            self.pid = pid

        def kill(self):
            raise psutil.AccessDenied(self.pid)
    process_table, windows, psutil.Process = (lambda **k: [{"pid": 999991, "name": "zed.exe"}, {"pid": 999992, "name": "zed.exe"}]), (lambda: []), _Stuck
    try:
        _k = asyncio.run(_pc.kill("zed"))
        assert not _k["ok"] and "zed" in _k["text"] and "Force-closed" not in _k["text"], ("nothing ended: not said as done", _k)
        assert _pc.kill_brief("zed") == "Ends zed.exe (2 processes). What isn't saved there is lost." and _pc.kill_brief("nothere") is None
    finally:
        process_table, windows, psutil.Process = _real_table, _real_windows, _real_proc
    assert all(_pc.is_own(Win(1, 2, "Monday", p)) for p in ("pythonw.exe", "Monday.exe")) and not _pc.is_own(Win(1, 2, "Monday", "notepad.exe")), \
        "the desktop app's own window, as Python's pythonw or as Monday.exe (2026-10-21), is never the one a command is about"
    if WIN:
        assert ctypes.sizeof(INPUT) == (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)
        assert windows() is not None
        _c = Computer.__new__(Computer)  # window_of needs no driver: "save it" means the window Monday just wrote in, while it's open
        some = next(iter(windows()), None)
        assert _c.window_of(None) is None and (some is None or _c.window_of({**some.view(), "at": time.time() - WORKED_IN_S - 1}) is None)
        _open = windows()  # (any of them: the front one may close between two looks, 2026-12-23)
        assert not _open or any(getattr(_c.window_of({**w.view(), "at": time.time()}), "hwnd", None) == w.hwnd for w in _open)
    if "--live" in sys.argv:  # opens Calculator; closes it only if it wasn't already open (never touches the owner's windows)
        async def live():
            c = Computer()
            t0 = time.perf_counter()
            await c.apps.all()
            print(f"installed apps: {len(c.apps.items)} ({time.perf_counter() - t0:.1f}s, cached afterwards)")
            was_open = bool(c.windows_for("calculator", await c.apps.find("calculator")))
            t0 = time.perf_counter()
            r = await c.open("calculator")
            print("open calculator:", r["text"], "verified:", r["verified"], f"{time.perf_counter() - t0:.2f}s")
            t0 = time.perf_counter()
            r2 = await c.read("window", "calculator")
            print("read:", r2["text"][:100].replace("\n", " | "), f"{time.perf_counter() - t0:.2f}s")
            if not was_open:
                r3 = await c.close("calculator")
                print("close:", r3["text"], "verified:", r3["verified"])
            await c.close_driver()
        asyncio.run(live())
    if "--live-notepad" in sys.argv:  # the owner's Demo 1 + save + clipboard, on the real desktop, only when nobody's using it
        idle = idle_s()
        if locked() or (idle < 120 and "--force" not in sys.argv):
            sys.exit(f"skipped: the PC is {'locked' if locked() else f'in use (last input {idle:.0f}s ago)'}; nothing was touched")

        async def notepad():
            import tempfile
            c = Computer()
            if c.windows_for("notepad", await c.apps.find("notepad")):
                return print("skipped: Notepad is already open, and Monday never types into the owner's documents")
            clip = clipboard_text()
            path = Path(tempfile.gettempdir()) / f"monday-live-{int(time.time())}.txt"
            t = time.perf_counter
            try:
                t0 = t(); r = await c.open("notepad"); print(f"open: {r['text']} verified={r['verified']} {t() - t0:.2f}s")
                press(["ctrl", "n"]); await asyncio.sleep(0.6)  # a fresh tab: Notepad may have restored earlier ones
                t0 = t(); r = await c.type("Hello, I am Monday."); print(f"type: {r['text']} verified={r['verified']} {t() - t0:.2f}s")
                w = c.front()
                user32.GetKeyboardLayout.restype = ctypes.c_void_p
                hkl = user32.GetKeyboardLayout(user32.GetWindowThreadProcessId(w.hwnd, None)) or 0
                print("  the document holds:", [repr(e["value"][:60]) for e in await c.elements(w, limit=150) if e.get("value")][:3],
                      f"(front: {w.title}; keyboard layout {hkl & 0xFFFFFFFF:08x})")
                t0 = t(); r = await c.save(str(path)); print(f"save: {r['text']} verified={r['verified']} {t() - t0:.2f}s")
                print("  on disk:", repr(path.read_bytes()[:80]) if path.exists() else "missing")
                t0 = t(); r = await c.clipboard("set", "Monday clipboard check"); print(f"clipboard set: verified={r['verified']} {t() - t0:.2f}s")
                r = await c.clipboard("get"); print("clipboard get:", r["text"][:60].replace("\n", " | "))
                r = await c.inspect("notepad"); print("inspect:", r["text"][:160].replace("\n", " | "))
            finally:
                if clip is not None:
                    set_clipboard(clip)  # the owner's clipboard, as it was
                press(["ctrl", "w"])  # the test tab only (saved, so no prompt)
                await asyncio.sleep(0.5)
                r = await c.close("notepad"); print("close:", r["text"])
                path.unlink(missing_ok=True)
                await c.close_driver()
        asyncio.run(notepad())
    kept_ = {k: globals()[k] for k in ("_put_clipboard", "set_clipboard_picture")}  # a file itself on the clipboard: a picture as a picture, any other as Explorer copies it (never the owner's clipboard here)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as at_:
        from PIL import Image
        Image.new("RGB", (4, 3), "red").save(Path(at_) / "shot.png")
        (Path(at_) / "ગીતા lease.pdf").write_bytes(b"%PDF-1.4")
        put_ = []
        try:
            globals().update(_put_clipboard=lambda fmt, data, what: put_.append((fmt, bytes(data))), set_clipboard_picture=lambda im: put_.append((CF_DIB, im.size)))
            said_ = [asyncio.run(Computer().copy_file(str(Path(at_) / n)))["text"] for n in ("shot.png", "ગીતા lease.pdf")]
            no_ = asyncio.run(Computer().copy_file(str(Path(at_) / ".env")))
        finally:
            globals().update(kept_)
        assert put_[0] == (CF_DIB, (4, 3)) and put_[1][0] == CF_HDROP and put_[1][1][20:].decode("utf-16-le") == str(Path(at_) / "ગીતા lease.pdf") + "\0\0" and len(put_) == 2, put_
        assert said_[0] == "Copied shot.png: press Ctrl+V where you want it." and not no_["ok"], (said_, no_)
    # "Send hi to Asha on WhatsApp": its own link, the words written, nothing sent
    _wa, _waw = [], types.SimpleNamespace(hwnd=7, process="WhatsApp.Root.exe", view=lambda: {"title": "WhatsApp"})
    async def _wa_win(pred, timeout=0):  # noqa: E306
        return _waw if pred(_waw) else None
    async def _wa_none(pred, timeout=0):  # noqa: E306
        return None
    activate, _act0 = lambda h: True, activate  # noqa: E731
    import winreg as _wr
    _key0, _wr.OpenKey = _wr.OpenKey, lambda *a: _key0(_wr.HKEY_CLASSES_ROOT, ".txt")  # (WhatsApp is not on every PC this check runs on)
    try:
        _r1 = asyncio.run(Computer.whatsapp_ready(types.SimpleNamespace(wait_window=_wa_win), "hi & bye?", "Asha", start=_wa.append))
        _r2 = asyncio.run(Computer.whatsapp_ready(types.SimpleNamespace(wait_window=_wa_win), "नमस्ते", "+91 98765 43210", start=_wa.append))
        _r3 = asyncio.run(Computer.whatsapp_ready(types.SimpleNamespace(wait_window=_wa_none), "hi", "Asha", start=_wa.append))
        _r5 = asyncio.run(Computer.whatsapp_ready(types.SimpleNamespace(wait_window=_wa_win), "", "Asha", "beach.jpg", start=[].append))
        assert _r5["ok"] and "I copied beach.jpg" in _r5["text"] and "Pick Asha there, press Ctrl+V and then Send: I haven't sent it" in _r5["text"], _r5
        assert _wa == ["whatsapp://send?text=hi%20%26%20bye%3F", "whatsapp://send?phone=919876543210&text=%E0%A4%A8%E0%A4%AE%E0%A4%B8%E0%A5%8D%E0%A4%A4%E0%A5%87", "whatsapp://send?text=hi"], _wa
        assert _r1["ok"] and "Pick Asha there and press Send: I haven't sent it" in _r1["text"] and _r2["ok"] and "Press Send there" in _r2["text"] and not _r3["ok"] and "Nothing was sent" in _r3["text"], (_r1, _r2, _r3)
        _wr.OpenKey = lambda *a: (_ for _ in ()).throw(FileNotFoundError())
        _r4 = asyncio.run(Computer.whatsapp_ready(types.SimpleNamespace(wait_window=_wa_win), "hi", "Asha", start=_wa.append))
        assert not _r4["ok"] and "isn't installed" in _r4["text"] and len(_wa) == 3, _r4
    finally:
        activate, _wr.OpenKey = _act0, _key0
    print("computer self-check: OK")
