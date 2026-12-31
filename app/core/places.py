"""Where things are in Monday's own window, as words: the pages by name, a page or a setting asked for ("show my bots", "open your voice
settings"), and how well a name answers a search. No Qt and no Core: the router, the rail's search and the chat box all read this one file.

    python -m core.places     self-check
"""
import difflib
import re
import unicodedata

# every page of Monday's window (core/qtwindow.py SCREENS: its check holds the two together)
PAGES = {"home": "Home", "chat": "Chat", "tasks": "Tasks", "browser": "Browser", "activity": "Activity", "history": "Agents office",
         "stats": "Statistics", "settings": "Settings", "library": "Library", "bots": "Bots", "routines": "Routines", "tests": "Tests",
         "camera": "Camera", "general": "General", "pills": "Active pills", "agents": "Agents", "integrations": "Integrations",
         "shortcuts": "Shortcuts", "pets": "Mini & Pets", "mcp": "Connectors", "phone": "Phone settings", "minutes": "MOM",
         "whiteboard": "Whiteboard", "aichats": "AI chats", "mail": "Mail"}  # ("Phone settings": "open your phone" isn't Monday's page; "your pet" is the pet itself)
WORDS = {**{v.lower(): k for k, v in PAGES.items()}, "plugins": "mcp", "stats": "stats", "pills": "pills", "pets": "pets", "mini and pets": "pets", "agent history": "history", "office": "history", "agent office": "history"}
# names that are something else too (a browser, Windows' camera, a site's activity page): Monday's only with "your" / "Monday's"
SHARED = {"mail", "office", "home", "chat", "browser", "camera", "phone", "general", "activity", "tests", "whiteboard", "shortcuts"}
_GO = r"(?:open(?:\s+up)?|show|go\s+to|switch\s+to|take\s+me\s+to|bring\s+up|where(?:'s|\s+is|\s+are))"
_PAGE = re.compile(rf"^(?:{_GO}\s+(?:me\s+)?)(?:(?P<own>your|monday'?s?)\s+|(?P<my>my)\s+|(?P<the>the)\s+)?(?P<page>"
                   + "|".join(re.escape(w).replace(r"\ ", r"\s+") for w in sorted(WORDS, key=len, reverse=True))
                   + r")(?P<tab>\s+(?:page|tab|screen))?$", re.I)
_FIND = [re.compile(p, re.I) for p in (
    rf"^(?:{_GO}|find|change)\s+(?:me\s+)?(?:your|monday'?s)\s+(?P<q>[\w' &-]{{2,40}}?)\s+settings?$",
    rf"^(?:{_GO}|find|change)\s+(?:me\s+)?(?:the\s+)?(?P<q>[\w' &-]{{2,40}}?)(?:\s+settings?)?\s+in\s+(?:your|monday'?s)\s+settings$",
    r"^search\s+(?:your|monday'?s)\s+settings\s+for\s+(?P<q>[\w' &-]{2,40})$")]
_TYPED = re.compile(rf"^(?:/|(?:{_GO}|find|change|settings?\s+for)\s+(?:me\s+)?(?:(?:your|monday'?s|my|the)\s+)?)(?P<q>\S.*?)(?:\s+(?:page|tab|settings?))?$", re.I)
TYPED_MAX = 48
# what people call a thing -> a word of its name here
ALSO = {"mute": "sound", "theme": "appearance", "look": "appearance", "skin": "appearance", "dark": "appearance", "hotkeys": "shortcuts",
        "hotkey": "shortcuts", "keybinding": "shortcuts", "login": "startup", "boot": "startup", "autostart": "startup", "permission": "approvals",
        "permissions": "approvals", "password": "keys", "token": "keys", "upgrade": "updates", "accent": "speak", "language": "speak",
        "mascot": "pet", "character": "pet", "meeting": "mom", "meetings": "mom", "schedule": "routines", "mobile": "phone", "qr": "phone",
        "subtitles": "captions", "galaxy": "ai chats", "email": "mail", "inbox": "mail", "gmail": "mail", "conversations": "ai chats", "notification": "notifications", "alerts": "notifications", "plugins": "connectors", "memory": "library"}


def flat(text):
    """Words as the search compares them: no case, no accents."""
    return "".join(c for c in unicodedata.normalize("NFD", str(text or "").casefold()) if not unicodedata.combining(c))


def asked(said):
    """A whole sentence that asks for a place in Monday's window -> {"page": its key} or {"find": a setting's words}; else None."""
    t = " ".join(str(said or "").replace("’", "'").strip(" .!?").split())
    if t.lower() == "settings":
        return {"page": "settings"}
    m = _PAGE.match(t)
    if m:
        word = " ".join(m["page"].lower().split())
        key = WORDS[word]
        if m["own"] or not {key, word} & SHARED and not (key == "settings" and m["the"] and not m["tab"]):
            return {"page": key}
        return None
    m = next((m for m in (rx.match(t) for rx in _FIND) if m), None)
    return {"find": m["q"].lower()} if m else None


def wanted(typed):
    """What a short line in the chat box may name -> (its words, whether it says to go there); None for a sentence."""
    t = " ".join(flat(typed).replace("’", "'").strip(" .!?").split())
    if len(t) < 3 or len(t) > TYPED_MAX or "\n" in str(typed).strip():
        return None
    m = _TYPED.match(t)
    if m:
        return (m["q"], True) if len(m["q"]) > 1 else None
    return (t, False) if t.count(" ") < 4 else None


def rank(q, name, more=""):
    """How well a name answers what is looked for: 0 the very name, 1 it starts so, 2 its words, 3 with the words around it; None: it doesn't."""
    q, name, words = " ".join(flat(q).split()), flat(name), flat(q).split()
    if not words:
        return None
    if name == q:
        return 0
    if name.startswith(q):
        return 1
    has = lambda text: all(w in text or ALSO.get(w, "\0") in text for w in words)  # noqa: E731
    return 2 if has(name) else 3 if more and has(f"{name} {flat(more)}") else None


def near(q, names):
    """What was looked for with a slip put right ("shorcuts" -> "shortcuts") by the words of the names here; None when nothing is close."""
    vocabulary = {w for n in names for w in re.findall(r"\w{4,}", flat(n))}
    out = [w if len(w) < 4 or w in vocabulary else next(iter(difflib.get_close_matches(w, vocabulary, 1, 0.78)), w) for w in flat(q).split()]
    return " ".join(out) if out != flat(q).split() else None


# Windows' own settings pages by what people call them -> its ms-settings address (Microsoft's list "Launch Windows Settings"). The pages of Windows' security and
# privacy aren't here: Monday doesn't operate those (router._SECURITY_APPS)
WIN_PAGES = {"wifi": "network-wifi", "wi-fi": "network-wifi", "network": "network", "internet": "network", "vpn": "network-vpn", "hotspot": "network-mobilehotspot", "mobile hotspot": "network-mobilehotspot",
             "airplane mode": "network-airplanemode", "bluetooth": "bluetooth", "display": "display", "screen": "display", "brightness": "display", "night light": "nightlight", "sound": "sound", "audio": "sound",
             "volume mixer": "apps-volume", "notification": "notifications", "notifications": "notifications", "power": "powersleep", "battery": "powersleep", "sleep": "powersleep", "storage": "storagesense",
             "printer": "printers", "printers": "printers", "mouse": "mousetouchpad", "mouse pointer": "easeofaccess-mousepointer", "text size": "easeofaccess-display", "touchpad": "devices-touchpad", "typing": "typing", "keyboard": "typing", "wallpaper": "personalization-background",
             "background": "personalization-background", "theme": "themes", "themes": "themes", "colour": "personalization-colors", "color": "personalization-colors", "colours": "personalization-colors",
             "colors": "personalization-colors", "lock screen": "lockscreen", "taskbar": "taskbar", "default apps": "defaultapps", "default app": "defaultapps", "startup": "startupapps", "startup apps": "startupapps",
             "installed apps": "appsfeatures", "apps": "appsfeatures", "date and time": "dateandtime", "time": "dateandtime", "language": "regionlanguage", "windows update": "windowsupdate",
             "update": "windowsupdate", "updates": "windowsupdate", "update check": "windowsupdate-action", "about this pc": "about", "system": "about", "multitasking": "multitasking", "clipboard": "clipboard", "data usage": "datausage"}
_WIN_PAGE = re.compile(rf"^(?:the\s+|my\s+)?(?:windows'?s?\s+)?(?P<x>{'|'.join(sorted(map(re.escape, WIN_PAGES), key=len, reverse=True))})\s+settings?(?:\s+(?:page|menu|screen))?(?:\s+(?:in|of|on)\s+windows)?$", re.I)


def win_page(name):
    """"bluetooth settings" -> ("bluetooth", "bluetooth"): what the page is called and Windows' address of it, or None."""
    m = _WIN_PAGE.match(" ".join(str(name or "").replace("’", "'").split()))
    return m and (m["x"].lower(), WIN_PAGES[m["x"].lower()])


def _check():
    assert win_page("bluetooth settings") == ("bluetooth", "bluetooth") and win_page("Windows update settings")[1] == "windowsupdate" and win_page("the wi-fi settings page")[1] == "network-wifi"
    assert not any(map(win_page, ("settings", "windows settings", "windows security settings", "privacy settings", "chrome settings", "bluetooth", "voice settings", "")))
    page = lambda t: (asked(t) or {}).get("page")  # noqa: E731
    for said, want in {"open settings": "settings", "settings": "settings", "show settings": "settings", "open your settings page": "settings", "open the settings page": "settings", "open Monday settings": "settings",
                       "go to settings": "settings", "show my bots": "bots", "Show me my bots.": "bots", "open the bots page": "bots", "open bots": "bots", "where are my routines?": "routines",
                       "show my tasks": "tasks", "go to agent history": "history", "open your agent history": "history", "open your office": "history", "show the agents office": "history", "open office": None, "show my office": None, "open my library": "library", "open your chat": "chat",
                       "open your statistics page": "stats", "Monday's active pills": None, "show Monday's active pills": "pills", "show me your mini and pets": "pets",
                       "open Monday's MOM page": "minutes", "open mom": "minutes", "open your phone settings": "phone", "take me to your agents tab": "agents", "open your mail page": "mail"}.items():
        assert page(said) == want, (said, page(said), want)
    for said in ("open windows settings", "open the settings app", "open the settings", "open wifi settings", "open display settings", "open the camera", "open my browser", "go to the home page",
                 "open the browser tab", "open your phone", "open my phone", "open mail", "open the mail app", "open my mail", "open activity", "open settings and turn on bluetooth", "run the tests", "open the chat tab", "open notepad",
                 "tasks", "open the activity page", "show my notes", "open your pet", "open shortcuts", "open the voice settings", "where is the bluetooth setting", ""):
        assert asked(said) is None, (said, asked(said))
    for said, want in {"open your voice settings": "voice", "show me Monday's microphone settings": "microphone", "show me captions in your settings": "captions",
                       "search your settings for wake word": "wake word", "change your approvals settings": "approvals", "where is the volume setting in your settings": "volume"}.items():
        assert (asked(said) or {}).get("find") == want, (said, asked(said))
    assert wanted("bots") == ("bots", False) and wanted("open settings") == ("settings", True) and wanted("/set") == ("set", True) and wanted("find spoken replies") == ("spoken replies", True), "typed"
    assert wanted("open your voice settings") == ("voice", True) and wanted("hi") is None and wanted("what is the weather in Surat today") is None and wanted("a\nb c d") is None
    assert [rank("voice", "Voice"), rank("vo", "Voice"), rank("replies", "Spoken replies"), rank("spoken voice", "Spoken replies", "Settings Voice"), rank("zzz", "Voice"), rank("", "Voice")] == [0, 1, 2, 3, None, None]
    assert rank("theme", "Appearance & notch UI") == 2 and rank("ACTIVE  Pílls", "Active pills") == 0
    assert near("shorcuts", ["Shortcuts", "Sound"]) == "shortcuts" and near("zzz", ["Shortcuts"]) is None and near("notificatons", ["Notifications"]) == "notifications" and near("weather", ["Shortcuts", "Whiteboard"]) is None
    assert set(WORDS.values()) == set(PAGES) and SHARED <= {*PAGES, *WORDS}
    print("places self-check ok")


if __name__ == "__main__":
    _check()
