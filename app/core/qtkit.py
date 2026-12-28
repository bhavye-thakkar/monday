"""Monday's look in Qt (2026-10-19): the tokens and shared widgets of Monday's window (core/qtwindow.py) and notch (core/qtnotch.py).

The owner's screen recording of Coucou set the look ("the same application shown in the recording, adapted to Monday"): a black
rail, a near-black panel, charcoal cards on hairline borders, orange for the one primary action, green switches, monospace key
chips, and every page opening on a banner of stars in its own tint with Monday's pals on its floor. Qt (PySide6, in the pylib
folder beside the app: E:/monday/pylib here) so the same code runs on Windows, macOS and Linux (docs/adr/0002-qt-all-platforms.md).

Sizes are logical pixels (Qt scales them per screen); colours and sizes were measured from the recording at 125 %
(E:/monday/design-ref/PLAN.md). Widgets are painted here (QPainter); the few standard inputs Qt draws itself (fields, dropdowns,
scroll bars, menus, sliders) take one small Qt style sheet built from the same constants (`STYLE`). Every control carries an
accessible name; `named()` finds one that doesn't.

Check: `python -m core.qtkit --check` (and `--shot <png>` writes a sheet of every widget for a look).
"""
from __future__ import annotations

import glob
import html
import math
import os
import random
import re
import subprocess
import sys
import time

PYLIB = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "pylib")
if os.path.isdir(PYLIB) and PYLIB not in sys.path:  # E:\monday\pylib here, <install>\pylib for an installed Monday
    sys.path.append(PYLIB)

from PySide6.QtCore import (QByteArray, QEasingCurve, QEvent, QObject, QPointF, QRectF, QSize, Qt, QTimer,  # noqa: E402
                            QVariantAnimation, Signal)
from PySide6.QtGui import (QBrush, QColor, QCursor, QFont, QFontDatabase, QFontMetricsF, QGuiApplication, QIcon, QImage,  # noqa: E402
                           QLinearGradient, QPainter, QPainterPath, QPalette, QPen, QPixmap, QPolygonF, QRadialGradient, QTransform)
from PySide6.QtSvg import QSvgRenderer  # noqa: E402
from PySide6.QtWidgets import QTextBrowser  # noqa: E402
from PySide6.QtWidgets import (QAbstractButton, QApplication, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel,  # noqa: E402
                               QLineEdit, QPlainTextEdit, QSlider, QStyle, QStyleOptionComboBox, QStylePainter, QVBoxLayout, QWidget)

from .notch import (BAD as BAD_PET, DIZZY_S, DP_K, DP_PRESETS, DP_SHAPES, DP_Y, EAT_S, HATS, POKE_WINDOW_S, POKES,  # noqa: E402
                    REACT_S, TAPS, WARN as WARN_PET, prefs as pet_prefs, wear_now)
from . import pets as PX  # noqa: E402  (the pixel pets of the owner's 2026-11-02 "Mini & Pets" recording)
from . import qtoutfits as QO  # noqa: E402  (Monday's own newer outfits and faces, 2026-12-23)
from . import cursorface  # noqa: E402  (the face on a bot's arrow)

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# -- colours (the recording's, brought to Coucou 0.9.1's on 2026-12-02: MIT; text contrast checked in --check) ------------
RAIL = "#000000"          # the sidebar
PANEL = "#0e0f11"         # the main panel behind the pages
PANEL_EDGE = "#1f2022"    # (.07 white on it, as every hairline here)
CARD = CARD_UP = "#18191c"  # (a stat card was a shade lighter until 0.9.1's one card)
EDGE = DIVIDER = "#28292c"  # a card's hairline, and the lines between its rows
FIELD = INPUT = "#1f2024"   # a dropdown, a multi-line box, a one-line field; a card's hover
SEG, SEG_ON = "#242428", "#444444"  # a segmented choice and its lit one
PILL, PILL_HOVER = "#46474b", "#505156"  # a dropdown (Coucou's picture), under the pointer
FIELD_EDGE = "#313236"
BUTTON = "#24282c"
BUTTON_HOVER = "#2e3338"
TEXT = "#f5f5f6"
TEXT_NAV = "#c8cacd"     # a rail row not on show (the recording's grey; the lit one is white)
TEXT_2 = "#a8acb1"        # descriptions
TEXT_3 = "#84888e"        # section labels, hints
TEXT_HINT = "#8e939c"     # a setting row's hint and a number's words (Coucou's secondary grey, in the window)
TEXT_OFF = "#5d6166"
ICON = "#b9bcc2"
ORANGE = "#fb923c"
ORANGE_HOVER = "#fdab63"
ON_ORANGE = "#170c04"
GREEN = "#22c55e"         # a switch that is on
GREEN_TEXT = "#34d399"
RED = "#ff453a"           # a dot that says not set / failed
RED_TEXT = "#ff6b7a"
RED_BG = "#341418"
AMBER = "#f0a040"
AMBER_BG = "#3a2a14"
BLUE = "#5aa9ff"          # a link
OFF = "#3a3a3c"           # a switch that is off
KNOB = "#ffffff"
FOCUS = ORANGE

# a page banner's colour, which glows in its top right corner (Backdrop: a tenth and a third of it on near-black, never a slab)
TINTS = {"warm": "#fb923c", "indigo": "#6366f1", "violet": "#7c5cff", "ember": "#e07950", "steel": "#3b9eff",
         "amber": "#f7b32b", "grey": "#8e939c", "cool": "#8e939c", "magenta": "#f472b6", "gold": "#f5a524",
         "lilac": "#a78bfa", "green": "#34d399", "teal": "#3ddc84"}
# Monday's pals (the banners' and the notch's little ones): body colours
PALS = {"white": "#f6f7f9", "orange": "#f0954a", "pink": "#e865c0", "green": "#3ddc84", "purple": "#8b6cf0", "red": "#f2556a",
        "blue": "#4aa3f0", "cyan": "#3cd6e0", "yellow": "#f5c542", "grey": "#9aa0a6"}

# -- sizes (logical px) ---------------------------------------------------------------------------------------------
RADIUS_CARD = 14
RADIUS_PANEL = 22
RADIUS_HERO = 18           # a page's banner
RAIL_W = 228
NAV_H = 32
ROW_H = 30                 # a card's setting row at least (with the card's 12 on each side of its hairline: Coucou's 55 apart, 62 with a hint)
DROPDOWN_W = (120, 320)   # a dropdown sized to its choices: at least, at most
HERO_H, HERO_SMALL_H = 170, 88  # Home's banner; every other page's
TOGGLE = (36, 20)
KEY_PX = 9.5              # a button's shortcut in its little box ("Deny [Ctrl+Alt+N]")
GLIDE_MS = 180            # a switch's knob
PAL_FPS = 30              # the banners' pals while they move (none while the window is hidden or motion is off)

# -- type ------------------------------------------------------------------------------------------------------------
_FAMILY = None
_MONO = None
MONO_PREFER = ("Consolas", "Cascadia Mono", "SF Mono", "Menlo", "JetBrains Mono", "DejaVu Sans Mono", "Liberation Mono")


def _families():
    global _FAMILY, _MONO
    if _FAMILY is None:  # the platform's own UI face: Segoe UI on Windows (the recording's), SF on macOS, the desktop's on Linux
        _FAMILY = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont).family()
        if os.name == "nt" and QGuiApplication.platformName() == "offscreen":  # (a check: Qt has none of Windows' fonts there, every word measured wrong)
            for pat in ("segoeui*", "seguisym", "SegUIVar", "consola*"):
                for f in glob.glob(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Fonts", pat + ".ttf")):
                    QFontDatabase.addApplicationFont(f)
            _FAMILY = "Segoe UI" if "Segoe UI" in QFontDatabase.families() else _FAMILY
        have = set(QFontDatabase.families())
        _MONO = next((f for f in MONO_PREFER if f in have), QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont).family())
    return _FAMILY, _MONO


def font(px: float, weight: int = 400, mono: bool = False, spacing: float = 0.0) -> QFont:
    """A font at px logical pixels (fractions kept: 13.5 is the recording's nav), weight 400 / 600 / 700."""
    family, fixed = _families()
    f = QFont(fixed if mono else family)
    screen = QGuiApplication.primaryScreen()
    dpi = screen.logicalDotsPerInch() if screen else 96.0
    f.setPointSizeF(px * 72.0 / dpi)
    f.setWeight(QFont.Weight(weight))
    if spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return f


def mix(a, b, t: float) -> QColor:
    a, b = QColor(a), QColor(b)
    return QColor.fromRgbF(a.redF() + (b.redF() - a.redF()) * t, a.greenF() + (b.greenF() - a.greenF()) * t,
                           a.blueF() + (b.blueF() - a.blueF()) * t, a.alphaF() + (b.alphaF() - a.alphaF()) * t)


def alpha(c, a: float) -> QColor:
    c = QColor(c)
    c.setAlphaF(a)
    return c


def contrast(fg, bg) -> float:
    """WCAG contrast ratio of two opaque colours."""
    def lum(c):
        c = QColor(c)
        ch = [v / 255 for v in (c.red(), c.green(), c.blue())]
        ch = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in ch]
        return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]
    hi, lo = sorted((lum(fg), lum(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


# -- motion ------------------------------------------------------------------------------------------------------------
_REDUCED = None
PAL_MOTION = True         # the owner's pet choice, for what only decorates ("Still" turns it off); the window sets it (Window.keep)


BEHIND_MS = 250           # a frame timer's look at whether its window is in sight again


def behind(w) -> bool:
    """Is w's window wholly behind another app's (core/fullscreen.py), where nobody sees it move? Asked of Windows once for all that moves in it. Qt can't
    say: a window that came up behind another app's (a restart) is its active one until it is clicked, and a banner cost 10-15 % of a core there (2026-12-24)."""
    from . import fullscreen
    top, now = w.window(), time.monotonic()
    was = getattr(top, "_behind", None)
    if was is None or now - was[0] >= BEHIND_MS / 1000 * 0.8:
        top._behind = was = (now, fullscreen.behind(int(top.winId())))
    return was[1]


def rests(t: QTimer, w, ms: int) -> bool:
    """A frame timer's step, first thing: is there nothing to draw because w is out of sight? The timer goes on at BEHIND_MS then, else at its own ms."""
    out = behind(w)
    if t.interval() != (want := BEHIND_MS if out else ms):
        t.setInterval(want)
    return out


def reduced_motion() -> bool:
    """The OS's animations-off / reduce-motion setting (read once), or MONDAY_REDUCED_MOTION=1: then things jump, never glide."""
    global _REDUCED
    if os.environ.get("MONDAY_REDUCED_MOTION") == "1":
        return True
    if _REDUCED is None:
        _REDUCED = False
        try:
            if sys.platform == "win32":
                import ctypes
                on = ctypes.c_int(1)
                ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)  # SPI_GETCLIENTAREAANIMATION
                _REDUCED = not on.value
            elif sys.platform == "darwin":
                out = subprocess.run(["defaults", "read", "com.apple.universalaccess", "reduceMotion"],
                                     capture_output=True, text=True, timeout=2).stdout.strip()
                _REDUCED = out == "1"
            else:  # GNOME and its kin; another desktop without gsettings keeps motion on
                out = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "enable-animations"],
                                     capture_output=True, text=True, timeout=2).stdout.strip()
                _REDUCED = out == "false"
        except (OSError, subprocess.SubprocessError, AttributeError, ValueError):
            pass
    return _REDUCED


# -- icons (Lucide's outlines, ISC licence: THIRD_PARTY_NOTICES.md) --------------------------------------------------------
ICONS = {  # Lucide 1.67's outlines (ISC: THIRD_PARTY_NOTICES.md), as unpkg's lucide-static ships them; `github` and `music` as it
          # shipped them before (2026-11-03: every notch icon from one table, one stroke)
    "home": '<path d="M15 21v-8a1 1 0 0 0-1-1h-4a1 1 0 0 0-1 1v8"/><path d="M3 10a2 2 0 0 1 .709-1.528l7-6a2 2 0 0 1 2.582 0l7 6A2 '
              '2 0 0 1 21 10v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "chat": '<path d="M22 17a2 2 0 0 1-2 2H6.828a2 2 0 0 0-1.414.586l-2.202 2.202A.71.71 0 0 1 2 21.286V5a2 2 0 0 1 2-2h16a2 2 0 0 '
              '1 2 2z"/>',
    "github": '<path d="M15 22v-4a4.8 4.8 0 0 0-1-3.5c3 0 6-2 6-5.5.08-1.25-.27-2.48-1-3.5.28-1.15.28-2.35 0-3.5 0 0-1 0-3 1.5-2.64-.5-5.36-.5-8 '
              '0C6 2 5 2 5 2c-.3 1.15-.3 2.35 0 3.5A5.403 5.403 0 0 0 4 9c0 3.5 3 5.5 6 5.5-.39.49-.68 1.05-.85 1.65-.17.6-.22 1.23-.15 1.85v4"/>'
              '<path d="M9 18c-4.51 2-5-2-7-2"/>',
    "plus": '<path d="M5 12h14"/><path d="M12 5v14"/>',
    "copy": '<rect width="14" height="14" x="8" y="8" rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2'
              ' 2"/>',
    "gear": '<path d="M9.671 4.136a2.34 2.34 0 0 1 4.659 0 2.34 2.34 0 0 0 3.319 1.915 2.34 2.34 0 0 1 2.33 4.033 2.34 2.34 0 0 0 0'
              ' 3.831 2.34 2.34 0 0 1-2.33 4.033 2.34 2.34 0 0 0-3.319 1.915 2.34 2.34 0 0 1-4.659 0 2.34 2.34 0 0 0-3.32-1.915 2.34 '
              '2.34 0 0 1-2.33-4.033 2.34 2.34 0 0 0 0-3.831A2.34 2.34 0 0 1 6.35 6.051a2.34 2.34 0 0 0 3.319-1.915"/><circle cx="12"'
              ' cy="12" r="3"/>',
    "volume": '<path d="M11 4.702a.705.705 0 0 0-1.203-.498L6.413 7.587A1.4 1.4 0 0 1 5.416 8H3a1 1 0 0 0-1 1v6a1 1 0 0 0 1 1h2.416a1'
              '.4 1.4 0 0 1 .997.413l3.383 3.384A.705.705 0 0 0 11 19.298z"/><path d="M16 9a5 5 0 0 1 0 6"/><path d="M19.364 18.364a9'
              ' 9 0 0 0 0-12.728"/>',
    "mute": '<path d="M11 4.702a.7.7 0 0 0-1.203-.498L6.413 7.587A1.4 1.4 0 0 1 5.416 8H3a1 1 0 0 0-1 1v6a1 1 0 0 0 1 1h2.416a1.4 1'
              '.4 0 0 1 .997.413l3.383 3.384A.7.7 0 0 0 11 19.298z"/><path d="m16.5 14.5 5-5"/><path d="m16.5 9.5 5 5"/>',
    "mic": '<path d="M12 19v3"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><rect x="9" y="2" width="6" height="13" rx="3"/>',
    "stats": '<path d="M5 21v-6"/><path d="M12 21V9"/><path d="M19 21V3"/>',
    "book": '<path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H19a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1H6.5a1 1 0 0 1 0-5H20"/>',
    "zap": '<path d="M15.914 4a1.5 1.5 0 00-2.474-1.561l-9 9A1.5 1.5 0 005.5 14h4.002a.5.5 0 01.471.666L8.086 20a1.5 1.5 0 002.475'
              ' 1.56l9-9A1.5 1.5 0 0018.5 10h-3.997a.5.5 0 01-.472-.667z"/>',
    "sliders": '<path d="M10 5H3"/><path d="M12 19H3"/><path d="M14 3v4"/><path d="M16 17v4"/><path d="M21 12h-9"/><path d="M21 19h-5"'
              '/><path d="M21 5h-7"/><path d="M8 10v4"/><path d="M8 12H3"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 '
              '17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.'
              '41"/>',
    "grid": '<rect width="7" height="7" x="3" y="3" rx="1"/><rect width="7" height="7" x="14" y="3" rx="1"/><rect width="7" height='
              '"7" x="14" y="14" rx="1"/><rect width="7" height="7" x="3" y="14" rx="1"/>',
    "terminal": '<path d="m7 11 2-2-2-2"/><path d="M11 13h4"/><rect width="18" height="18" x="3" y="3" rx="2" ry="2"/>',
    "wave": '<path d="M2 10v3"/><path d="M6 6v11"/><path d="M10 3v18"/><path d="M14 8v7"/><path d="M18 5v13"/><path d="M22 10v3"/>',
    "puzzle": '<path d="M15.39 4.39a1 1 0 0 0 1.68-.474 2.5 2.5 0 1 1 3.014 3.015 1 1 0 0 0-.474 1.68l1.683 1.682a2.414 2.414 0 0 1 0'
              ' 3.414L19.61 15.39a1 1 0 0 1-1.68-.474 2.5 2.5 0 1 0-3.014 3.015 1 1 0 0 1 .474 1.68l-1.683 1.682a2.414 2.414 0 0 1-3.'
              '414 0L8.61 19.61a1 1 0 0 0-1.68.474 2.5 2.5 0 1 1-3.014-3.015 1 1 0 0 0 .474-1.68l-1.683-1.682a2.414 2.414 0 0 1 0-3.4'
              '14L4.39 8.61a1 1 0 0 1 1.68.474 2.5 2.5 0 1 0 3.014-3.015 1 1 0 0 1-.474-1.68l1.683-1.682a2.414 2.414 0 0 1 3.414 0z"/'
              '>',
    "keyboard": '<path d="M10 8h.01"/><path d="M12 12h.01"/><path d="M14 8h.01"/><path d="M16 12h.01"/><path d="M18 8h.01"/><path d="M6'
              ' 8h.01"/><path d="M7 16h10"/><path d="M8 12h.01"/><rect width="20" height="16" x="2" y="4" rx="2"/>',
    "bell": '<path d="M10.268 21a2 2 0 0 0 3.464 0"/><path d="M3.262 15.326A1 1 0 0 0 4 17h16a1 1 0 0 0 .74-1.673C19.41 13.956 18 1'
              '2.499 18 8A6 6 0 0 0 6 8c0 4.499-1.411 5.956-2.738 7.326"/>',
    "dot": '<circle cx="12" cy="12" r="1"/><circle cx="12" cy="12" r="10"/>',
    "tasks": '<path d="M13 5h8"/><path d="M13 12h8"/><path d="M13 19h8"/><path d="m3 17 2 2 4-4"/><path d="m3 7 2 2 4-4"/>',
    "activity": '<path d="M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 '
              '0 1 4.49 12H2"/>',
    "globe": '<circle cx="12" cy="12" r="10"/><path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20"/><path d="M2 12h20"/>',
    "shield": '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 '
              '1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/>',
    "bot": '<path d="M12 8V4H8"/><rect width="16" height="12" x="4" y="8" rx="2"/><path d="M2 14h2"/><path d="M20 14h2"/><path d="'
              'M15 13v2"/><path d="M9 13v2"/>',
    "clock": '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
    "camera": '<path d="M13.997 4a2 2 0 0 1 1.76 1.05l.486.9A2 2 0 0 0 18.003 7H20a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V9a2 '
              '2 0 0 1 2-2h1.997a2 2 0 0 0 1.759-1.048l.489-.904A2 2 0 0 1 10.004 4z"/><circle cx="12" cy="13" r="3"/>',
    "flask": '<path d="M14 2v6a2 2 0 0 0 .245.96l5.51 10.08A2 2 0 0 1 18 22H6a2 2 0 0 1-1.755-2.96l5.51-10.08A2 2 0 0 0 10 8V2"/><pa'
              'th d="M6.453 15h11.094"/><path d="M8.5 2h7"/>',
    "folder": '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0'
              ' 0 0 2 2Z"/>',
    "up": '<path d="m5 12 7-7 7 7"/><path d="M12 19V5"/>',
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "thumbs-up": '<path d="M7 10v12"/><path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 '
                 '2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z"/>',
    "thumbs-down": '<path d="M17 14V2"/><path d="M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 '
                   '2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z"/>',
    "x": '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    "down": '<path d="m6 9 6 6 6-6"/>',
    "stop": '<rect width="18" height="18" x="3" y="3" rx="2"/>',
    "pause": '<rect x="14" y="3" width="5" height="18" rx="1"/><rect x="5" y="3" width="5" height="18" rx="1"/>',
    "play": '<path d="M5 5a2 2 0 0 1 3.008-1.728l11.997 6.998a2 2 0 0 1 .003 3.458l-12 7A2 2 0 0 1 5 19z"/>',
    "hand": '<path d="M18 11V6a2 2 0 0 0-2-2a2 2 0 0 0-2 2"/><path d="M14 10V4a2 2 0 0 0-2-2a2 2 0 0 0-2 2v2"/><path d="M10 10.5V6a'
              '2 2 0 0 0-2-2a2 2 0 0 0-2 2v8"/><path d="M18 8a2 2 0 1 1 4 0v6a8 8 0 0 1-8 8h-2c-2.8 0-4.5-.86-5.99-2.34l-3.6-3.6a2 2 '
              '0 0 1 2.83-2.82L7 15"/>',
    "open": '<path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
    "upload": '<path d="M12 3v12"/><path d="m17 8-5-5-5 5"/><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>',
    "shuffle": '<path d="m18 14 4 4-4 4"/><path d="m18 2 4 4-4 4"/><path d="M2 18h1.973a4 4 0 0 0 3.3-1.7l5.454-8.6a4 4 0 0 1 3.3-1.7H22"/><path '
               'd="M2 6h1.972a4 4 0 0 1 3.6 2.2"/><path d="M22 18h-6.041a4 4 0 0 1-3.3-1.8l-.359-.45"/>',
    "search": '<path d="m21 21-4.34-4.34"/><circle cx="11" cy="11" r="8"/>',
    "trash": '<path d="M10 11v6"/><path d="M14 11v6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M3 6h18"/><path d'
              '="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>',
    "refresh": '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75'
              ' 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>',
    "brain": '<path d="M12 18V5"/><path d="M15 13a4.17 4.17 0 01-3-4 4.17 4.17 0 01-3 4"/><path d="M17.707 6.294A3 3 0 1012 5a3 3 0 '
              '10-5.707 1.294"/><path d="M17.996 5.125a4 4 0 012.526 5.77"/><path d="M18 18a4 4 0 002-7.465"/><path d="M19.967 17.482'
              'a4 4 0 11-7.967.517 4 4 0 11-7.967-.517"/><path d="M6 18a4 4 0 01-2-7.465"/><path d="M6.004 5.125a4 4 0 00-2.526 5.77"'
              '/>',
    "file": '<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2'
              'z"/><path d="M14 2v5a1 1 0 0 0 1 1h5"/>',
    "link": '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0'
              ' 0 7.07 7.07l1.71-1.71"/>',
    "wrench": '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.106-3.105c.32-.322.863-.22.983.218a6 6 0 0 1-8.259 7.057l'
              '-7.91 7.91a1 1 0 0 1-2.999-3l7.91-7.91a6 6 0 0 1 7.057-8.259c.438.12.54.662.219.984z"/>',
    "left": '<path d="m12 19-7-7 7-7"/><path d="M19 12H5"/>',
    "chevron_left": '<path d="m15 18-6-6 6-6"/>',
    "right": '<path d="M5 12h14"/><path d="m12 5 7 7-7 7"/>',
    "more": '<circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/>',
    "pin": '<path d="M12 17v5"/><path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v'
              '-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/>',
    "minus": '<path d="M5 12h14"/>',
    "resize": '<path d="M15 3h6v6"/><path d="m21 3-7 7"/><path d="m3 21 7-7"/><path d="M9 21H3v-6"/>',
    "collapse": '<circle cx="12" cy="12" r="10"/><path d="m8 14 4-4 4 4"/>',
    "power": '<path d="M12 2v10"/><path d="M18.4 6.6a9 9 0 1 1-12.77.04"/>',
    "back": '<path d="M17.971 4.285A2 2 0 0 1 21 6v12a2 2 0 0 1-3.029 1.715l-9.997-5.998a2 2 0 0 1-.003-3.432z"/><path d="M3 20V4"/'
              '>',
    "forward": '<path d="M21 4v16"/><path d="M6.029 4.285A2 2 0 0 0 3 6v12a2 2 0 0 0 3.029 1.715l9.997-5.998a2 2 0 0 0 .003-3.432z"/>',
    "rewind": '<path d="M12 6a2 2 0 0 0-3.414-1.414l-6 6a2 2 0 0 0 0 2.828l6 6A2 2 0 0 0 12 18z"/><path d="M22 6a2 2 0 0 0-3.414-1.414l-6 6a2 2 0 0 0 0 '
              '2.828l6 6A2 2 0 0 0 22 18z"/>',
    "fast_forward": '<path d="M12 6a2 2 0 0 1 3.414-1.414l6 6a2 2 0 0 1 0 2.828l-6 6A2 2 0 0 1 12 18z"/><path d="M2 6a2 2 0 0 1 3.414-1.414l6 6a2 2 0 0 1 0 '
                    '2.828l-6 6A2 2 0 0 1 2 18z"/>',
    "timer": '<line x1="10" x2="14" y1="2" y2="2"/><line x1="12" x2="15" y1="14" y2="11"/><circle cx="12" cy="14" r="8"/>',
    "clipboard": '<rect width="8" height="4" x="8" y="2" rx="1" ry="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V'
              '6a2 2 0 0 1 2-2h2"/>',
    "note": '<path d="M21 9a2.4 2.4 0 0 0-.706-1.706l-3.588-3.588A2.4 2.4 0 0 0 15 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 '
              '2-2z"/><path d="M15 3v5a1 1 0 0 0 1 1h5"/>',
    "music": '<path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>',
    "inbox": '<polyline points="22 12 16 12 14 15 10 15 8 12 2 12"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.'
              '45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>',
    "undo": '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/>',
    "sparkles": '<path d="M11.017 2.814a1 1 0 0 1 1.966 0l1.051 5.558a2 2 0 0 0 1.594 1.594l5.558 1.051a1 1 0 0 1 0 1.966l-5.558 1.051a'
              '2 2 0 0 0-1.594 1.594l-1.051 5.558a1 1 0 0 1-1.966 0l-1.051-5.558a2 2 0 0 0-1.594-1.594l-5.558-1.051a1 1 0 0 1 0-1.966'
              'l5.558-1.051a2 2 0 0 0 1.594-1.594z"/><path d="M20 2v4"/><path d="M22 4h-4"/><circle cx="4" cy="20" r="2"/>',
    "star": '<path d="M11.525 2.295a.53.53 0 0 1 .95 0l2.31 4.679a2.123 2.123 0 0 0 1.595 1.16l5.166.756a.53.53 0 0 1 .294.904l-3.7'
              '36 3.638a2.123 2.123 0 0 0-.611 1.878l.882 5.14a.53.53 0 0 1-.771.56l-4.618-2.428a2.122 2.122 0 0 0-1.973 0L6.396 21.0'
              '1a.53.53 0 0 1-.77-.56l.881-5.139a2.122 2.122 0 0 0-.611-1.879L2.16 9.795a.53.53 0 0 1 .294-.906l5.165-.755a2.122 2.12'
              '2 0 0 0 1.597-1.16z"/>',
    "pin_off": '<path d="M12 17v5"/><path d="M15 9.34V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H7.89"/><path d="m2 2 20 20"/><path d="M9 9v1.76a2 '
              '2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h11"/>',
    "archive": '<rect width="20" height="5" x="2" y="3" rx="1"/><path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8"/><path d="M10 12h4"'
              '/>',
    "archive_restore": '<rect width="20" height="5" x="2" y="3" rx="1"/><path d="M4 8v11a2 2 0 0 0 2 2h2"/><path d="M20 8v11a2 2 0 0 1-2 2h-2"'
              '/><path d="m9 15 3-3 3 3"/><path d="M12 12v9"/>',
    "duplicate": '<line x1="15" x2="15" y1="12" y2="18"/><line x1="12" x2="18" y1="15" y2="15"/><rect width="14" height="14" x="8" y="8"'
              ' rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>',
    "tag": '<path d="M12.586 2.586A2 2 0 0 0 11.172 2H4a2 2 0 0 0-2 2v7.172a2 2 0 0 0 .586 1.414l8.704 8.704a2.426 2.426 0 0 0 3.4'
              '2 0l6.58-6.58a2.426 2.426 0 0 0 0-3.42z"/><circle cx="7.5" cy="7.5" r=".5" fill="currentColor"/>',
    "eye": '<path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0"/><circ'
              'le cx="12" cy="12" r="3"/>',
    "eye_off": '<path d="M10.58 10.58a2 2 0 0 0 2.83 2.83"/><path d="M16.68 16.68A10.87 10.87 0 0 1 12 18c-4.5 0-8.27-2.94-9.54-7a1 1 0 0 1 0-.69 10.91 10.91 0 0 1 5.06-5.97"/><path d="m2 2 20 20"/><path d="M6.61 6.61A10.87 10.87 0 0 1 12 6c4.5 0 8.27 2.94 9.54 7a1 1 0 0 1 0 .69 10.91 10.91 0 0 1-4.12 5.03"/>',
    "image": '<rect width="18" height="18" x="3" y="3" rx="2" ry="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.086-3.086a2 2 0'
              ' 0 0-2.828 0L6 21"/>',
    "film": '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M7 3v18"/><path d="M3 7.5h4"/><path d="M3 12h18"/><path d="M'
              '3 16.5h4"/><path d="M17 3v18"/><path d="M17 7.5h4"/><path d="M17 16.5h4"/>',
    "video": '<path d="m16 13 5.223 3.482a.5.5 0 0 0 .777-.416V7.87a.5.5 0 0 0-.752-.432L16 10.5"/><rect x="2" y="6" width="14" heig'
              'ht="12" rx="2"/>',
    "file_text": '<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2'
              'z"/><path d="M14 2v5a1 1 0 0 0 1 1h5"/><path d="M10 9H8"/><path d="M16 13H8"/><path d="M16 17H8"/>',
    "bold": '<path d="M6 12h9a4 4 0 0 1 0 8H7a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h7a4 4 0 0 1 0 8"/>',
    "italic": '<line x1="19" x2="10" y1="4" y2="4"/><line x1="14" x2="5" y1="20" y2="20"/><line x1="15" x2="9" y1="4" y2="20"/>',
    "underline": '<path d="M6 4v6a6 6 0 0 0 12 0V4"/><line x1="4" x2="20" y1="20" y2="20"/>',
    "strike": '<path d="M16 4H9a3 3 0 0 0-2.83 4"/><path d="M14 12a4 4 0 0 1 0 8H6"/><line x1="4" x2="20" y1="12" y2="12"/>',
    "highlighter": '<path d="m9 11-6 6v3h9l3-3"/><path d="m22 12-4.6 4.6a2 2 0 0 1-2.8 0l-5.2-5.2a2 2 0 0 1 0-2.8L14 4"/>',
    "heading_1": '<path d="M4 12h8"/><path d="M4 18V6"/><path d="M12 18V6"/><path d="m17 12 3-2v8"/>',
    "heading_2": '<path d="M4 12h8"/><path d="M4 18V6"/><path d="M12 18V6"/><path d="M21 18h-4c0-4 4-3 4-6 0-1.5-2-2.5-4-1"/>',
    "heading_3": '<path d="M4 12h8"/><path d="M4 18V6"/><path d="M12 18V6"/><path d="M17.5 10.5c1.7-1 3.5 0 3.5 1.5a2 2 0 0 1-2 2"/><pat'
              'h d="M17 17.5c2 1.5 4 .3 4-1.5a2 2 0 0 0-2-2"/>',
    "list": '<path d="M3 5h.01"/><path d="M3 12h.01"/><path d="M3 19h.01"/><path d="M8 5h13"/><path d="M8 12h13"/><path d="M8 19h13'
              '"/>',
    "list_ordered": '<path d="M11 5h10"/><path d="M11 12h10"/><path d="M11 19h10"/><path d="M4 4h1v5"/><path d="M4 9h2"/><path d="M6.5 20H3'
              '.4c0-1 2.6-1.925 2.6-3.5a1.5 1.5 0 0 0-2.6-1.02"/>',
    "list_todo": '<path d="M13 5h8"/><path d="M13 12h8"/><path d="M13 19h8"/><path d="m3 17 2 2 4-4"/><rect x="3" y="4" width="6" height'
              '="6" rx="1"/>',
    "indent_more": '<path d="M21 5H11"/><path d="M21 12H11"/><path d="M21 19H11"/><path d="m3 8 4 4-4 4"/>',
    "indent_less": '<path d="M21 5H11"/><path d="M21 12H11"/><path d="M21 19H11"/><path d="m7 8-4 4 4 4"/>',
    "code": '<path d="m16 18 6-6-6-6"/><path d="m8 6-6 6 6 6"/>',
    "code_block": '<path d="m10 9-3 3 3 3"/><path d="m14 15 3-3-3-3"/><rect x="3" y="3" width="18" height="18" rx="2"/>',
    "undo_2": '<path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 5.5 5.5a5.5 5.5 0 0 1-5.5 5.5H11"/>',
    "redo_2": '<path d="m15 14 5-5-5-5"/><path d="M20 9H9.5A5.5 5.5 0 0 0 4 14.5A5.5 5.5 0 0 0 9.5 20H13"/>',
    "paste": '<path d="M11 14h10"/><path d="M16 4h2a2 2 0 0 1 2 2v1.344"/><path d="m17 18 4-4-4-4"/><path d="M8 4H6a2 2 0 0 0-2 2v14'
              'a2 2 0 0 0 2 2h12a2 2 0 0 0 1.793-1.113"/><rect x="8" y="2" width="8" height="4" rx="1"/>',
    "text": '<path d="M12 4v16"/><path d="M4 7V5a1 1 0 0 1 1-1h14a1 1 0 0 1 1 1v2"/><path d="M9 20h6"/>',
    "shrink": '<path d="m14 10 7-7"/><path d="M20 10h-6V4"/><path d="m3 21 7-7"/><path d="M4 14h6v6"/>',
    "pencil": '<path d="M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 .623.622l4.353-1.32a'
              '2 2 0 0 0 .83-.497z"/><path d="m15 5 4 4"/>',
    "history": '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l4 2"/>',
    "chevron_right": '<path d="m9 18 6-6-6-6"/>',
    "chevron_up": '<path d="m18 15-6-6-6 6"/>',
    "notebook": '<path d="M2 6h4"/><path d="M2 10h4"/><path d="M2 14h4"/><path d="M2 18h4"/><rect width="16" height="20" x="4" y="2" rx'
              '="2"/><path d="M9.5 8h5"/><path d="M9.5 12H16"/><path d="M9.5 16H14"/>',
    "folder_open": '<path d="m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 '
              '2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2"/>',
    "circle_x": '<circle cx="12" cy="12" r="10"/><path d="m15 9-6 6"/><path d="m9 9 6 6"/>',
    "square_check": '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="m16 9-5.5 5.5L8 12"/>',
    "arrow_down": '<path d="M12 5v14"/><path d="m19 12-7 7-7-7"/>',
    "loader": '<path d="M21 12a9 9 0 1 1-6.219-8.56"/>',
    "pause_circle": '<circle cx="12" cy="12" r="10"/><line x1="10" x2="10" y1="15" y2="9"/><line x1="14" x2="14" y1="15" y2="9"/>',
    "play_circle": '<path d="M9 9.003a1 1 0 0 1 1.517-.859l4.997 2.997a1 1 0 0 1 0 1.718l-4.997 2.997A1 1 0 0 1 9 14.996z"/><circle cx="12'
              '" cy="12" r="10"/>',
    "stop_circle": '<circle cx="12" cy="12" r="10"/><rect x="9" y="9" width="6" height="6" rx="1"/>',
    "filter": '<path d="M10 20a1 1 0 0 0 .553.895l2 1A1 1 0 0 0 14 21v-7a2 2 0 0 1 .517-1.341L21.74 4.67A1 1 0 0 0 21 3H3a1 1 0 0 0-.'
              '742 1.67l7.225 7.989A2 2 0 0 1 10 14z"/>',
    "paperclip": '<path d="m16 6-8.414 8.586a2 2 0 0 0 2.829 2.829l8.414-8.586a4 4 0 1 0-5.657-5.657l-8.379 8.551a6 6 0 1 0 8.485 8.485l'
              '8.379-8.551"/>',
    "maximize": '<path d="M8 3H5a2 2 0 0 0-2 2v3"/><path d="M21 8V5a2 2 0 0 0-2-2h-3"/><path d="M3 16v3a2 2 0 0 0 2 2h3"/><path d="M16 '
              '21h3a2 2 0 0 0 2-2v-3"/>',
    "minimize": '<path d="M8 3v3a2 2 0 0 1-2 2H3"/><path d="M21 8h-3a2 2 0 0 1-2-2V3"/><path d="M3 16h3a2 2 0 0 1 2 2v3"/><path d="M16 '
              '21v-3a2 2 0 0 1 2-2h3"/>',
    "grip": '<circle cx="9" cy="12" r="1"/><circle cx="9" cy="5" r="1"/><circle cx="9" cy="19" r="1"/><circle cx="15" cy="12" r="1"'
              '/><circle cx="15" cy="5" r="1"/><circle cx="15" cy="19" r="1"/>',
    "check_check": '<path d="M18 6 7 17l-5-5"/><path d="m22 10-7.5 7.5L13 16"/>',
    "phone": '<rect width="14" height="20" x="5" y="2" rx="2" ry="2"/><path d="M12 18h.01"/>',  # (Lucide's smartphone)
    "paw": '<circle cx="11" cy="4" r="2"/><circle cx="18" cy="8" r="2"/><circle cx="20" cy="16" r="2"/><path d="M9 10a5 5 0 0 1 5 5v3.5a3.5 '
           '3.5 0 0 1-6.84 1.045Q6.52 17.48 4.46 16.84A3.5 3.5 0 0 1 5.5 10Z"/>',  # (paw-print)
    "plug": '<path d="M12 22v-5"/><path d="M15 8V2"/><path d="M17 8a1 1 0 0 1 1 1v4a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V9a1 1 0 0 1 1-1z"/><path '
            'd="M9 8V2"/>',
}
_ICON_CACHE: dict = {}
ICON_PX = 17       # an icon in a row of buttons or tabs (the notch's tabs, its gear, sound and fold): one size for all of them
ICON_STROKE = 1.7  # Lucide's stroke, in its 24-unit grid: the same weight at every size (2026-11-03, one weight everywhere; 2.0 until
#                    2026-12-02: Coucou 0.9.1's header icons are lighter and a touch larger)


def icon_renderer(name: str, color: str = ICON, width: float = ICON_STROKE) -> QSvgRenderer:
    key = (name, QColor(color).name(QColor.NameFormat.HexArgb), width)
    if key not in _ICON_CACHE:
        c = QColor(color)
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{c.name()}" '
               f'stroke-opacity="{c.alphaF():.3f}" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round">'
               f'{ICONS[name]}</svg>')
        _ICON_CACHE[key] = QSvgRenderer(QByteArray(svg.encode()))
    return _ICON_CACHE[key]


def paint_icon(p: QPainter, name: str, rect: QRectF, color: str = ICON, width: float = ICON_STROKE):
    icon_renderer(name, color, width).render(p, QRectF(rect))


def icon(name: str, color: str = ICON, size: int = 16) -> QIcon:
    """A QIcon (for menus and the tray) from the same outlines."""
    ratio = QGuiApplication.primaryScreen().devicePixelRatio() if QGuiApplication.primaryScreen() else 1.0
    pix = QPixmap(int(size * ratio), int(size * ratio))
    pix.fill(Qt.GlobalColor.transparent)
    pix.setDevicePixelRatio(ratio)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    paint_icon(p, name, QRectF(0, 0, size, size), color)
    p.end()
    return QIcon(pix)


# -- Monday's pet: notch.py's Pet (its 100 x 100 box, curves, faces and motion), drawn with QPainter instead of GDI+ -------------
def _tone(c, k: float) -> QColor:
    """A colour lighter (k > 0, towards white) or darker (k < 0): notch.Pet._tone."""
    c = QColor(c)
    return QColor(*(int(v + (255 - v) * k) if k > 0 else int(v * (1 + k)) for v in (c.red(), c.green(), c.blue())))


def _arc(p: QPainter, x, y, w, h, start, sweep):
    """GDI+'s DrawArc (degrees, clockwise from 3 o'clock) on a QPainter (sixteenths, anticlockwise)."""
    p.drawArc(QRectF(x, y, w, h), int(-start * 16), int(-sweep * 16))


def _star_points(x, y, r):
    return QPolygonF([QPointF(x + math.cos(i * math.pi / 4) * (r if i % 2 == 0 else r * 0.35),
                              y + math.sin(i * math.pi / 4) * (r if i % 2 == 0 else r * 0.35)) for i in range(8)])


PUMPKIN = "#F28C28"        # the wardrobe's pumpkin: the pet's body in its orange
ROUND_BODY = {"scarf", "colours", "bowtie", "cape"}   # what goes round the body, not on the face or the head


# -- pixel pets (core/pets.py; the owner's 2026-11-02 "Mini & Pets" recording): a frame's pixels once, each scale once ----------------
_PX_IMG: dict = {}   # (pet id, frame) -> QImage at 1:1
_PX_PIX: dict = {}   # (pet id, frame, k) -> QPixmap at k device pixels a sprite pixel


def pixel_forget():
    """The caches emptied: the pet files were read again (Create pet, the page's refresh)."""
    _PX_IMG.clear()
    _PX_PIX.clear()


def pixel_image(pet, frame) -> QImage:
    """One frame at 1:1, see-through where the file says "."."""
    key = (pet.id, frame)
    img = _PX_IMG.get(key)
    if img is None:
        img = QImage(pet.w, pet.h, QImage.Format.Format_ARGB32)
        img.fill(0)
        for y, row in enumerate(pet.rgba(frame)):
            for x, c in enumerate(row):
                if c is not None:
                    img.setPixelColor(x, y, QColor(*c))
        _PX_IMG[key] = img
    return img


def pixel_frame(pet, frame, k: int, dpr: float) -> QPixmap:
    """The frame at k device pixels a sprite pixel (nearest neighbour: crisp), as a pixmap of the device's ratio, so drawn at a point
    on the device grid it lands pixel for pixel."""
    key = (pet.id, frame, k)
    pm = _PX_PIX.get(key)
    if pm is None:
        pm = QPixmap.fromImage(pixel_image(pet, frame).scaled(pet.w * k, pet.h * k, Qt.AspectRatioMode.IgnoreAspectRatio,
                                                               Qt.TransformationMode.FastTransformation))
        _PX_PIX[key] = pm
    pm.setDevicePixelRatio(dpr)
    return pm


# One-shot moves (2026-12-20, Phase 9; after Dotpals' src/actions.js, MIT): how long, what it throws, and its keyframes: how far along, how far
# right and down (% of the pet), its turn, how wide and how tall (from its feet), and its slant.
MOVES = {
    "squish": (0.5, None, ((0, 0, 0, 0, 1, 1, 0), (.3, 0, 0, 0, 1.12, .86, 0), (.6, 0, 0, 0, .95, 1.05, 0), (.8, 0, 0, 0, 1.02, .98, 0), (1, 0, 0, 0, 1, 1, 0))),
    "wiggle": (0.7, None, ((0, 0, 0, 0, 1, 1, 0), (.15, 0, 0, 0, 1, 1, -9), (.35, 0, 0, 0, 1, 1, 8), (.55, 0, 0, 0, 1, 1, -5), (.75, 0, 0, 0, 1, 1, 3),
                           (1, 0, 0, 0, 1, 1, 0))),
    "shake": (0.55, None, ((0, 0, 0, 0, 1, 1, 0), (.2, 0, 0, -8, 1, 1, 0), (.4, 0, 0, 7, 1, 1, 0), (.6, 0, 0, -5, 1, 1, 0), (.8, 0, 0, 3, 1, 1, 0), (1, 0, 0, 0, 1, 1, 0))),
    "nod": (0.6, None, ((0, 0, 0, 0, 1, 1, 0), (.25, 0, 0, 0, 1.04, .92, 0), (.5, 0, 0, 0, 1, 1, 0), (.75, 0, 0, 0, 1.04, .92, 0), (1, 0, 0, 0, 1, 1, 0))),
    "love": (0.6, "heart", ((0, 0, 0, 0, 1, 1, 0), (.2, 0, 0, 0, 1.1, 1.1, 0), (.45, 0, 0, 0, .97, .97, 0), (.65, 0, 0, 0, 1.05, 1.05, 0), (1, 0, 0, 0, 1, 1, 0))),
    "hop": (0.56, None, ((0, 0, 0, 0, 1, 1, 0), (.14, 0, 0, 0, 1.08, .92, 0), (.42, 0, -13, 0, .95, 1.06, 0), (.66, 0, 2.5, 0, 1.09, .9, 0),
                         (.84, 0, -1.5, 0, .98, 1.02, 0), (1, 0, 0, 0, 1, 1, 0))),
    "jitter": (0.52, None, ((0, 0, 0, 0, 1, 1, 0), (.08, -6, 0, 0, 1, 1, 0), (.2, 6, 0, 0, 1, 1, 0), (.32, -5, 0, 0, 1, 1, 0), (.44, 4, 0, 0, 1, 1, 0),
                            (.58, -2.5, 0, 0, 1, 1, 0), (.72, 1.5, 0, 0, 1, 1, 0), (1, 0, 0, 0, 1, 1, 0))),
    "hello": (1.5, None, ((0, 0, 80, 0, .9, 1.08, 0), (.3, 0, -6, 0, .96, 1.05, 0), (.42, 0, 0, 0, 1.09, .9, 0), (.54, 0, 0, 0, 1, 1, 0), (.62, 0, 0, 0, 1.06, .94, 0),
                          (.75, 0, -11, 0, .96, 1.05, 0), (.87, 0, 0, 0, 1.07, .93, 0), (1, 0, 0, 0, 1, 1, 0))),
    "drop": (1.3, None, ((0, 0, 0, 0, 1, 1, 0), (.16, 0, -70, 0, .94, 1.08, 0), (.3, 0, -70, 0, 1, 1, 0), (.55, 0, 4, 0, 1.06, .92, 0), (.7, 0, -12, 0, .97, 1.04, 0),
                         (.84, 0, 2, 0, 1.02, .98, 0), (1, 0, 0, 0, 1, 1, 0))),
}
BEATS = {"happy": "hop", "proud": "hop", "waiting": "hop", "sad": "jitter"}  # what it does once as its state changes; a pal on a thread drops instead
THROWN = {"heart": ("#FF4D7E", "M0 8.5 C-2.5 6.5 -10 2.5 -10 -3 C-10 -7.8 -4.8 -10 0 -5.5 C4.8 -10 10 -7.8 10 -3 C10 2.5 2.5 6.5 0 8.5 Z"),
          "sweat": ("#7CC7FF", "M0 -10 C3 -5 7 -1 7 3 C7 7 4 10 0 10 C-4 10 -7 7 -7 3 C-7 -1 -3 -5 0 -10 Z")}  # Dotpals' shapes ("star": _star_points)
THROW_S, LOVE_S, LOVE_AGAIN_S, LONG_RUN_S, SWEAT_S = 1.1, 2.0, 20.0, 90.0, 6.0  # a thrown one's life; the pointer resting on it this long: hearts,
#                                                not again for this long; at work this long: it sweats, a drop this often


def move_at(name, r):
    """A move's (right, down, turn, width, height, slant) at r (0..1), eased between its keyframes."""
    keys = MOVES[name][2]
    i = next((i for i in range(1, len(keys)) if r <= keys[i][0]), len(keys) - 1)
    a, b = keys[i - 1], keys[i]
    k = max(0.0, min(1.0, (r - a[0]) / (b[0] - a[0])))
    k = k * k * (3 - 2 * k)
    return tuple(x + (y - x) * k for x, y in zip(a[1:], b[1:]))


class PetArt:
    """One pet's look and motion, as notch.py's Pet draws it (the owner's witch by default): draw(p, rect, now, mood) paints a frame
    into a square; poke() and eat() start motions; look_at() turns its eyes towards the pointer. The kinds, colours and the owner's
    choices are notch.py's (PETS, prefs), so both notches and the window show the same pet."""

    sprout = False  # a banner's pal in a colour has one (pal)
    rest = None     # the face it rests with in place of its usual one (a bot's expression, bots.EXPRESSIONS): the face alone, never the sparkles,
    #                 z's or sound waves of the state it is drawn for (2026-12-19)

    def __init__(self, p=None):
        self.hover = False  # the pointer on it (the desk pet, a gallery card): a pixel pet shows its hover frames
        self.set(p or {})
        self.reaction, self.react_at, self.pokes, self.dizzy_at, self.eat_at = None, -99.0, [], -99.0, -99.0
        self.blink_at, self.motion, self.look = time.monotonic() + 2.0, not reduced_motion(), (0.0, 0.0)
        self.was, self.since, self.over, self.over_at, self.loved_at, self.drops = None, 0.0, False, 0.0, -99.0, 0  # (_life)
        self.thrown, self.eyes_, self.eyes_until = [], None, -99.0  # what it threw: (kind, when, which); an emote's eyes, until when

    def set(self, p):
        was = getattr(self, "p", None)
        self.p = pet_prefs(p)
        if was and was["kind"] != self.p["kind"] and getattr(self, "motion", False) and self.p["intensity"]:
            self.play("hello")  # (another pet took its place: it comes in with a hello; OpenMausBot's "switch")
        self.body, self.accent, self.ink = QColor(self.p["body"]), QColor(self.p["accent"]), QColor("#16181B")
        self.px = PX.load().get(self.p["kind"])  # a pixel pet (core/pets.py) of this kind, or None: one of Monday's drawn pets

    def look_at(self, dx, dy):
        """Its eyes towards the pointer (dx, dy: the pointer's px from its middle): a little way, all the way once it is ~160 px off."""
        if self.px is not None:  # (a pixel pet's eyes are in its frames)
            self.look = (0.0, 0.0)
            return
        d = math.hypot(dx, dy)
        k = min(1.0, d / 160.0) / (d or 1.0)
        self.look = (dx * k * 2.6, dy * k * 1.8) if self.motion else (0.0, 0.0)

    def poke(self, now=None):
        """A click on the pet: its reaction; a second one soon annoys it; POKES of them within POKE_WINDOW_S: dizzy. -> True when it got dizzy now."""
        now = now if now is not None else time.monotonic()
        self.pokes = [t for t in self.pokes if now - t < POKE_WINDOW_S] + [now]
        self.emote(*("squint", 0.65) if len(self.pokes) < 2 else ("annoyed", 0.8), now)  # (Dotpals' "hey"; a move that brings eyes of its own has them instead)
        self.play(TAPS.get(self.p["kind"], "wave") if self.p["interact"] == "own" else self.p["interact"], now)
        if len(self.pokes) >= POKES:
            self.pokes, self.dizzy_at = [], now
            return True
        return False

    def play(self, name, now=None):
        """A one-shot move now (MOVES, or wave, bounce, spin), with the eyes and what it throws when the move has them."""
        now = now if now is not None else time.monotonic()
        self.reaction, self.react_at = name, now
        if MOVES.get(name, (0, None))[1]:
            self.throw(MOVES[name][1], 3, now)
            self.emote("heart", 1.6, now)

    def emote(self, eyes, secs, now=None):
        """Its eyes for a while: "heart", "star", "wide" or "squint"; or one of qtoutfits' faces whole ("annoyed", "yawn")."""
        self.eyes_, self.eyes_until = eyes, (now if now is not None else time.monotonic()) + secs

    def throw(self, kind, n=1, now=None):
        now = now if now is not None else time.monotonic()
        if self.motion and self.p["intensity"]:
            self.thrown = [t for t in self.thrown if 0 <= now - t[1] < THROW_S][-8:] + [(kind, now, i) for i in range(n)]

    def reacting(self, now):
        """(the one-shot move being played, how far along: 0..1), or (None, 0.0)."""
        r = (now - self.react_at) / (MOVES[self.reaction][0] if self.reaction in MOVES else REACT_S)
        return (self.reaction, r) if self.reaction not in (None, "none") and 0 <= r < 1 else (None, 0.0)

    def lively(self, now):
        """It moves beyond its rest now: a move, dizzy, eating, something thrown, an emote."""
        return bool(self.reacting(now)[0] or self.dizzy(now) or now - self.eat_at < EAT_S or now < self.eyes_until or
                    any(0 <= now - t[1] < THROW_S for t in self.thrown))

    def _life(self, now, mood):
        """What it does by itself (Dotpals' element.js): a hop when its work is done or waits for the owner, a shiver when it failed (a pal on a
        thread drops), hearts for a pointer that stays with it, sweat over long work. Nothing while the owner keeps it still."""
        if mood != self.was:
            beat = BEATS.get(mood) if self.was is not None and now - self.since >= 0.5 else None  # (one face drawn in two states at once has no beat)
            self.was, self.since, self.drops = mood, now, 0
            if beat and self.motion and self.p["intensity"] and not self.reacting(now)[0]:
                self.play("drop" if self.p["kind"] == "webby" and beat == "hop" else beat, now)
                if mood == "happy":
                    self.throw("star", 3, now)
                    self.emote("star", 1.0, now)
        if self.hover != self.over:
            self.over, self.over_at = self.hover, now
        if not self.motion or not self.p["intensity"]:
            return
        if self.hover and now - self.over_at >= LOVE_S and now - self.loved_at >= LOVE_AGAIN_S and mood in ("idle", "listening", "happy", "flat"):
            self.loved_at = now
            self.play("squish", now)
            self.emote("heart", 1.8, now)
            self.throw("heart", 3, now)
        n = int((now - self.since - LONG_RUN_S) // SWEAT_S) + 1 if mood == "working" and now - self.since >= LONG_RUN_S else 0
        if n > self.drops:
            self.drops = n
            self.throw("sweat", 1, now)

    def _thrown(self, p, now):
        """What it threw, on its way: hearts up, stars out, sweat down."""
        for kind, at, i in self.thrown:
            k = (now - at) / THROW_S
            if not 0 <= k < 1:
                continue
            side, out = (-1, 1, 0.25)[i % 3], 1 - (1 - k) ** 2
            p.save()
            p.setPen(Qt.PenStyle.NoPen)
            p.setOpacity(p.opacity() * (1 - k) ** 0.6)
            if kind == "sweat":
                p.translate(76.0 + 6 * k, 30.0 + 26 * k * k)
                p.scale(0.42, 0.42)
            elif kind == "star":
                p.translate(50.0 + side * (24 + 18 * out), 34.0 - 22 * out - 6 * (i % 3))
                p.rotate(140 * k)
            else:
                p.translate(50.0 + side * (16 + 12 * out), 36.0 - 20 * out - 4 * (i % 3))
                p.rotate(math.sin(k * math.pi * 3) * 16)
                p.scale(0.55, 0.55)
            if kind == "star":
                p.setBrush(QColor("#FFC933"))
                p.drawPolygon(_star_points(0.0, 0.0, 6.0))
            else:
                p.fillPath(self._svg(THROWN[kind][1]), QColor(THROWN[kind][0]))
            p.restore()

    def eat(self, now=None):
        self.eat_at = now if now is not None else time.monotonic()

    def dizzy(self, now):
        return now - self.dizzy_at < DIZZY_S

    def draw(self, p: QPainter, rect: QRectF, now: float, mood: str, scale=None):
        """scale: the pet in its square (the owner's Size unless given)."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        amp = self.p["intensity"] if self.motion else 0.0
        if self.dizzy(now):
            mood = "dizzy"
        elif now - self.eat_at < EAT_S:
            mood = "eating"
        self._life(now, mood)
        if now < self.eyes_until and self.eyes_ in QO.MOODS and mood not in ("offline", "dizzy", "eating"):
            mood = self.eyes_
        if self.px is not None:  # a pixel pet: its frames, whole pixels (core/pets.py), none of the curves below
            self._pixel(p, rect, now, mood, self.p["size"] if scale is None else scale, amp)
            if self.thrown:
                p.restore()
                p.save()
                p.translate(rect.topLeft())
                p.scale(rect.width() / 100.0, rect.width() / 100.0)
                self._thrown(p, now)
            p.restore()
            return
        dy, rot, scale, wave = 0.0, 0.0, self.p["size"] if scale is None else scale, 0.0
        if self.p["idle"] == "bob":
            dy += math.sin(now * 2.1) * 2.2 * amp
        elif self.p["idle"] == "breathe":
            scale *= 1 + math.sin(now * 1.7) * 0.03 * amp
        if mood in cursorface.AT_WORK:
            dy += math.sin(now * 6.0) * 1.2 * amp
        elif mood == "hearing":
            dy -= abs(math.sin(now * 5.0)) * 2.0 * amp
        (doing, r), sway = self.reacting(now), None
        rot += self.look[0] / 2.6 * 3.0 * min(1.0, amp / 0.7)  # (it leans a little towards what it looks at)
        if doing and amp:
            if doing in MOVES:
                sway = move_at(doing, r)
            elif self.reaction == "bounce":
                dy -= math.sin(r * math.pi) * 10 * amp
            elif self.reaction == "spin":
                rot += 360 * (1 - (1 - r) ** 3)
            elif self.reaction == "wave":
                wave = math.sin(r * math.pi * 3)
        if mood == "dizzy" and amp:
            rot += math.sin(now * 9) * 9
        p.translate(rect.topLeft())
        k = rect.width() / 100.0  # everything is drawn on a 100 x 100 box
        p.scale(k, k)
        p.save()
        if self.p["kind"] == "webby" and amp:  # it hangs: a slow swing from the top of its thread
            p.translate(50.0, 0.0)
            p.rotate(math.sin(now * 1.3) * 4.0 * amp)
            p.translate(-50.0, 0.0)
        p.translate(50.0, 56.0 + dy)
        p.rotate(rot)
        p.scale(scale, scale)
        if sway:  # a move: from its feet, as strong as the owner's Motion says
            a, (dx_, dy_, turn, wide, tall, slant) = min(1.0, amp / 0.7), sway
            p.translate(dx_ * 0.55 * a, dy_ * 0.55 * a + 28.0)
            p.rotate(turn * a)
            p.shear(math.tan(math.radians(slant * a)), 0.0)
            p.scale(1 + (wide - 1) * a, 1 + (tall - 1) * a)
            p.translate(0.0, -28.0)
        p.setPen(Qt.PenStyle.NoPen)
        body = self.body if mood != "offline" else QColor(128, 133, 138)
        pumpkin = self.wearing() == "pumpkin"
        if pumpkin and mood != "offline":  # the wardrobe's pumpkin: the pet is one, ridges and all (the 2026-10-26 recording)
            body = QColor(PUMPKIN)
        (self._pal if self._parts() else getattr(self, "_" + self.p["kind"], self._blob))(p, body)
        if pumpkin:
            self._ridges(p)
        self._face(p, now, self.rest if self.rest and mood == "idle" else mood)
        self._wear(p, now)
        if self.p["kind"] == "blob" and self.sprout:
            p.save()
            p.translate(0.0, -28.0)
            p.scale(0.5, 0.5)
            p.translate(-100.0, 0.0)
            self._top(p, "sprout", 0, (0, 0), (0, 0))
            p.restore()
        if wave:
            self._paw(p, body, wave)
        p.restore()
        self._extras(p, now, mood, dy)
        if self.thrown:
            self._thrown(p, now)
        p.restore()

    def pixel_state(self, now, mood):
        """The frames a pixel pet shows for a mood: its click reaction while it lasts, hover with the pointer on it at rest, a sleepy
        temper at rest, else the mood itself (core/pets.py falls back to a state the pet has)."""
        if mood == "dizzy":
            return "dizzy"
        if self.reacting(now)[0]:
            return "click"
        if mood in ("idle", "listening", "flat") and self.hover:
            return "hover"
        if mood == "idle" and self.p["temper"] == "sleepy":
            return "sleepy"
        return mood

    def frame_key(self, now, mood):
        """What a pixel pet's next paint would show (its frame and its bob), or None for a drawn pet, whose bob and blink move every
        frame. Two equal keys need no repaint: a pixel pet at rest changes its picture a few times a cycle, not 10 or 30 times a second."""
        if self.px is None:
            return None
        self._life(now, mood)
        state, moving = self.pixel_state(now, mood), self.lively(now)
        bob = 1 if (self.motion and self.p["idle"] == "bob" and math.sin(now * 2.1) > 0) else 0
        return (self.px.frame_at(state, now if self.motion else 0.0), bob, moving and round(now * 30))

    def _pixel(self, p, rect, now, mood, scale, amp):
        """A pixel pet's frame, crisp: each sprite pixel a whole number of device pixels (as many as the box allows), the picture
        snapped to the device grid; a box smaller than the sprite (the rail's 30 px logo) gets a smooth reduction. Its motion is in
        its frames; the owner's Gentle bob is one sprite pixel, a Bounce a few, a Spin its mirror image half-way."""
        pet, state = self.px, self.pixel_state(now, mood)
        frame = pet.frame_at(state, now if self.motion else 0.0)
        dev = p.device()
        dpr = float(dev.devicePixelRatioF()) if dev is not None else 1.0
        k = int(min(rect.width() * dpr / pet.w, rect.height() * dpr / pet.h) * scale)
        doing, r = self.reacting(now)
        dy = 1 if (amp and self.p["idle"] == "bob" and state in ("idle", "hover") and math.sin(now * 2.1) > 0) else 0
        if doing in ("bounce", "hop") and amp:  # (the other moves bend it: its click frames stand for them)
            dy -= round(math.sin(r * math.pi) * 3)
        mirror = bool(doing == "spin" and amp and 0.25 < r < 0.75)
        if k >= 1:
            pm = pixel_frame(pet, frame, k, dpr)
            lw, lh = pet.w * k / dpr, pet.h * k / dpr
            x = round((rect.x() + (rect.width() - lw) / 2) * dpr) / dpr
            y = round((rect.y() + (rect.height() - lh) / 2 + dy * k / dpr) * dpr) / dpr
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            if mirror:
                p.translate(x + lw, y)
                p.scale(-1.0, 1.0)
                p.drawPixmap(QPointF(0.0, 0.0), pm)
            else:
                p.drawPixmap(QPointF(x, y), pm)
        else:
            s = min(rect.width() / pet.w, rect.height() / pet.h) * scale
            lw, lh = pet.w * s, pet.h * s
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            p.drawImage(QRectF(rect.x() + (rect.width() - lw) / 2, rect.y() + (rect.height() - lh) / 2 + dy * s, lw, lh),
                        pixel_image(pet, frame))

    # bodies, centred on (0, 0), about 70 px across
    @staticmethod
    def _round(x, y, w, h, r) -> QPainterPath:
        path = QPainterPath()
        path.addRoundedRect(QRectF(x, y, w, h), r, r)
        return path

    def _blob(self, p, body):
        p.fillPath(self._round(-34.0, -28.0, 68.0, 56.0, 24.0), body)
        p.fillPath(self._round(-26.0, -24.0, 30.0, 12.0, 6.0), QColor(255, 255, 255, 40))  # a soft highlight

    def _witch(self, p, body):
        """The owner's reference mascot (2026-10-17), in Monday's own drawing: a soft white marshmallow under a big purple witch's hat
        seen a little from above (a wide brim with its darker underside showing, a broad cone whose tip curls over, an orange band with
        a gold buckle low on the brim). The hat is the accent. Its face sits right of centre: it looks along the notch."""
        hat = self.accent
        path = self._round(-32.5, -22.0, 65.0, 48.0, 19.5)
        shade = QLinearGradient(QPointF(-32.0, -10.0), QPointF(20.0, 30.0))
        shade.setColorAt(0.0, _tone(body, 0.5))
        shade.setColorAt(1.0, _tone(body, -0.06))
        p.fillPath(path, shade)
        under = QLinearGradient(QPointF(0.0, -4.0), QPointF(0.0, 7.0))
        under.setColorAt(0.0, QColor(40, 30, 70, 46))
        under.setColorAt(1.0, QColor(40, 30, 70, 0))
        p.save()
        p.setClipPath(path)
        p.fillRect(QRectF(-32.5, -3.9, 65.0, 10.8), under)  # the brim's shadow on it
        p.restore()
        p.setBrush(_tone(hat, -0.45))
        p.drawEllipse(QRectF(-48.0, -27.0, 96.0, 25.0))  # the brim's underside, showing in front
        lit = QRadialGradient(QPointF(-2.0, -13.0), 48.0)  # lit in front, darker towards its rim (GDI+'s path gradient)
        lit.setColorAt(0.0, _tone(hat, 0.2))
        lit.setColorAt(1.0, _tone(hat, -0.1))
        brush = QBrush(lit)
        brush.setTransform(QTransform().translate(-2.0, -13.0).scale(1.0, 0.5).translate(2.0, 13.0))
        p.setBrush(brush)
        p.drawEllipse(QRectF(-48.0, -30.0, 96.0, 24.0))
        p.save()  # the cone leans a little to the right, as the reference's does
        p.translate(0.0, -16.0)
        p.rotate(5.0)
        p.translate(0.0, 16.0)
        cone = QPainterPath(QPointF(-17.0, -18.0))  # up its concave left side, over the curl, back under it, down its right side, along the base
        cone.cubicTo(QPointF(-12.0, -26.0), QPointF(-6.0, -40.0), QPointF(2.0, -48.0))
        cone.cubicTo(QPointF(8.0, -53.5), QPointF(17.0, -53.5), QPointF(21.5, -47.5))
        cone.cubicTo(QPointF(15.5, -49.0), QPointF(11.0, -46.0), QPointF(9.0, -41.0))
        cone.cubicTo(QPointF(11.0, -32.0), QPointF(14.0, -24.0), QPointF(18.0, -18.0))
        cone.cubicTo(QPointF(8.0, -12.0), QPointF(-7.0, -12.0), QPointF(-17.0, -18.0))
        cone.closeSubpath()
        side = QLinearGradient(QPointF(-17.0, 0.0), QPointF(19.0, 0.0))
        side.setColorAt(0.0, _tone(hat, 0.14))
        side.setColorAt(1.0, _tone(hat, -0.3))
        p.fillPath(cone, side)
        band = QPainterPath(QPointF(-15.4, -23.5))  # the band, along the cone's base
        band.cubicTo(QPointF(-7.0, -17.5), QPointF(8.0, -17.5), QPointF(16.4, -23.5))
        band.lineTo(QPointF(18.0, -18.0))
        band.cubicTo(QPointF(8.0, -12.0), QPointF(-7.0, -12.0), QPointF(-17.0, -18.0))
        band.closeSubpath()
        p.fillPath(band, QColor("#F97114"))
        p.fillRect(QRectF(9.2, -19.6, 3.6, 3.6), QColor("#7A3A12"))
        p.setPen(QPen(QColor("#FFC954"), 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(8.5, -20.3, 5.0, 5.0))  # the buckle
        p.setPen(Qt.PenStyle.NoPen)
        p.restore()
        p.translate(16.5, 13.5)

    def _bot(self, p, body):
        p.setPen(QPen(body, 3.0))
        p.drawLine(QPointF(0.0, -30.0), QPointF(0.0, -41.0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.accent)
        p.drawEllipse(QRectF(-5.0, -48.0, 10.0, 10.0))
        p.fillPath(self._round(-34.0, -30.0, 68.0, 58.0, 12.0), body)
        p.fillPath(self._round(-27.0, -22.0, 54.0, 40.0, 9.0), QColor(30, 38, 46))  # its screen

    def _ears(self, p, body, inner, outer, tip_h):
        for s in (-1, 1):
            p.setBrush(body)
            p.drawPolygon(QPolygonF([QPointF(s * outer, -8.0), QPointF(s * (outer - 2), -tip_h), QPointF(s * 7.0, -24.0)]))
            p.setBrush(inner)
            p.drawPolygon(QPolygonF([QPointF(s * (outer - 6), -15.0), QPointF(s * (outer - 3), -(tip_h - 8)), QPointF(s * 13.0, -24.0)]))

    def _cat(self, p, body):
        self._ears(p, body, self.accent, 31.0, 40.0)
        p.setBrush(body)
        p.drawEllipse(QRectF(-34.0, -28.0, 68.0, 56.0))
        p.setPen(QPen(QColor(40, 40, 40, 150), 1.2))
        for s in (-1, 1):
            for dy in (-1.0, 3.0):
                p.drawLine(QPointF(s * 20.0, 10.0 + dy), QPointF(s * 36.0, 7.0 + dy * 1.8))
        p.setPen(Qt.PenStyle.NoPen)

    def _fox(self, p, body):
        self._ears(p, body, QColor(40, 30, 28), 33.0, 46.0)
        p.setBrush(body)
        p.drawEllipse(QRectF(-34.0, -28.0, 68.0, 56.0))
        p.setBrush(self.accent)
        p.drawEllipse(QRectF(-24.0, 2.0, 48.0, 26.0))  # the muzzle

    def _gem(self, p, body):
        p.setBrush(body)
        p.drawPolygon(QPolygonF([QPointF(0.0, -36.0), QPointF(34.0, -6.0), QPointF(22.0, 28.0), QPointF(-22.0, 28.0), QPointF(-34.0, -6.0)]))
        p.setBrush(QColor(255, 255, 255, 70))
        p.drawPolygon(QPolygonF([QPointF(0.0, -36.0), QPointF(34.0, -6.0), QPointF(0.0, -10.0)]))

    def _parts(self):
        """(shape, eyes, top) of a pet drawn from Dotpals' builder parts, or None for Monday's own pets."""
        k = self.p["kind"]
        return DP_PRESETS.get(k) or ((self.p["shape"], self.p["eyes"], self.p["top"]) if k == "pal" else None)

    @staticmethod
    def _svg(d) -> QPainterPath:
        """An SVG path's absolute M L C Q Z commands (what Dotpals' shapes and tops use)."""
        path, cur, start = QPainterPath(), (0.0, 0.0), (0.0, 0.0)
        toks = re.findall(r"[MLCQZ]|-?\d+(?:\.\d+)?", d)
        i, cmd = 0, None
        while i < len(toks):
            if toks[i] in "MLCQZ":
                cmd, i = toks[i], i + 1
                if cmd == "Z":
                    path.closeSubpath()
                    cur = start
                    continue
            n = {"M": 2, "L": 2, "C": 6, "Q": 4}[cmd]
            v = [float(x) for x in toks[i:i + n]]
            i += n
            if cmd == "M":
                path.moveTo(v[0], v[1])
                cur = start = (v[0], v[1])
                cmd = "L"  # more pairs after an M are lines
            elif cmd == "L":
                path.lineTo(v[0], v[1])
                cur = (v[0], v[1])
            elif cmd == "C":
                path.cubicTo(v[0], v[1], v[2], v[3], v[4], v[5])
                cur = (v[4], v[5])
            else:
                path.quadTo(v[0], v[1], v[2], v[3])
                cur = (v[2], v[3])
        return path

    def _pal(self, p, body):
        """A body from Dotpals' builder (or one of its characters), in Dotpals' own 200x200 coordinates."""
        shape, _, top = self._parts()
        _words, outline, t, ((lx, ly), (rx, ry)), _, _, _ = DP_SHAPES[shape]
        p.save()
        p.scale(DP_K, DP_K)
        p.translate(-100.0, -DP_Y)
        fill = QLinearGradient(QPointF(0.0, float(t)), QPointF(0.0, 262.0))
        fill.setColorAt(0.0, _tone(body, 0.22))
        fill.setColorAt(1.0, _tone(body, -0.12))
        figs = [outline]
        if top == "ears":  # part of the body: its colour, its fur
            figs.append(f"M{lx - 16} {ly + 16} L{lx - 10} {ly - 30} L{lx + 20} {ly - 2} Z M{rx + 16} {ry + 16} L{rx + 10} {ry - 30} L{rx - 20} {ry - 2} Z")
        if self.p["kind"] == "webby":  # its eight legs, behind it, and the silk it hangs from
            leg = QPen(QColor(42, 35, 64), 7.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(leg)
            p.setBrush(Qt.BrushStyle.NoBrush)
            for i in range(4):
                for sgn in (-1, 1):
                    x0 = 100 + sgn * 70
                    lp = QPainterPath(QPointF(x0, 150.0 + i * 16))
                    lp.cubicTo(100 + sgn * 112, 120.0 + i * 18, 100 + sgn * 124, 170.0 + i * 20, 100 + sgn * 128, 205.0 + i * 16)
                    p.drawPath(lp)
            p.setPen(QPen(QColor(220, 220, 230, 160), 2.5))
            p.drawLine(QPointF(100.0, float(t)), QPointF(100.0, -80.0))
            p.setPen(Qt.PenStyle.NoPen)
        rim = _tone(body, 0.45)
        rim.setAlpha(110)
        for f in figs:
            path = self._svg(f)
            p.fillPath(path, fill)
            if self.p.get("fur", True) or self.p["kind"] != "pal":  # Dotpals' fur: a soft, lighter rim
                pen = QPen(rim, 7.0)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                p.strokePath(path, pen)
        if shape == "bean":  # the frog's two eye bumps
            p.setBrush(fill)
            for cx in (64.0, 136.0):
                p.drawEllipse(QRectF(cx - 36.0, 64.0, 72.0, 72.0))
        self._top(p, "none" if self.wearing() in HATS | {"pumpkin"} else top, t, (lx, ly), (rx, ry))  # (a hat from the wardrobe, or the
        # pumpkin's own stem, in place of its own top)
        p.restore()

    def _top(self, p, top, t, left, right):
        """What a builder pal has on top, from Dotpals' own drawing (custom.js TOPS), in its coordinates."""
        (lx, ly), (rx, ry) = left, right

        def shape(d, fill=None, line=None, width=2.0, alpha=255):
            path = self._svg(d)
            if fill:
                c = QColor(fill)
                c.setAlpha(alpha)
                p.fillPath(path, c)
            if line:
                p.strokePath(path, QPen(QColor(line), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if top == "horns":
            shape(f"M{lx + 2} {ly + 6} C{lx - 12} {ly - 6} {lx - 14} {ly - 22} {lx - 6} {ly - 34} C{lx - 2} {ly - 20} {lx + 8} {ly - 10} {lx + 16} {ly - 2} Z "
                  f"M{rx - 2} {ry + 6} C{rx + 12} {ry - 6} {rx + 14} {ry - 22} {rx + 6} {ry - 34} C{rx + 2} {ry - 20} {rx - 8} {ry - 10} {rx - 16} {ry - 2} Z",
                  "#F3E6C8", "#C9B58C")
        elif top == "antenna":
            shape(f"M100 {t + 4} C100 {t - 12} 104 {t - 24} 100 {t - 34}", line="#2A2A33", width=5.0)
            p.setBrush(QColor("#FFE066"))
            p.setPen(QPen(QColor("#FFB000"), 2.0))
            p.drawEllipse(QRectF(90.0, float(t - 50), 20.0, 20.0))
            p.setPen(Qt.PenStyle.NoPen)
        elif top == "sprout":
            shape(f"M100 {t + 4} C100 {t - 8} 100 {t - 16} 100 {t - 22}", line="#3E8E2E", width=4.5)
            shape(f"M100 {t - 20} C88 {t - 38} 70 {t - 36} 66 {t - 26} C78 {t - 18} 92 {t - 16} 100 {t - 20} Z "
                  f"M100 {t - 20} C112 {t - 40} 132 {t - 40} 136 {t - 30} C124 {t - 20} 110 {t - 16} 100 {t - 20} Z", "#6FCF4A")
        elif top == "sparkle":
            shape(f"M146 {t - 38} Q149 {t - 24} 162 {t - 21} Q149 {t - 18} 146 {t - 4} Q143 {t - 18} 130 {t - 21} Q143 {t - 24} 146 {t - 38} Z", "#FFF3A6")
            shape(f"M52 {t - 12} Q53.5 {t - 6} 60 {t - 4.5} Q53.5 {t - 3} 52 {t + 3} Q50.5 {t - 3} 44 {t - 4.5} Q50.5 {t - 6} 52 {t - 12} Z", "#FFF3A6",
                  alpha=204)
        elif top == "bow":
            p.save()
            p.translate(float(rx - 18), float(ry - 4))
            p.rotate(18.0)
            shape("M0 0 L-24 -14 C-30 -4 -30 6 -24 14 Z M0 0 L24 -14 C30 -4 30 6 24 14 Z", "#FF4D8D")
            p.setBrush(QColor("#E0306F"))
            p.drawEllipse(QRectF(-7.0, -7.0, 14.0, 14.0))
            p.restore()
        elif top == "crown":
            shape(f"M72 {t + 6} L68 {t - 26} L86 {t - 10} L100 {t - 34} L114 {t - 10} L132 {t - 26} L128 {t + 6} Z", "#FFC933", "#D99A00", 2.5)
            p.setBrush(QColor("#FF4D7E"))
            p.drawEllipse(QRectF(95.5, float(t - 10.5), 9.0, 9.0))
        elif top == "beret":
            felt = QColor("#1A1A1A")
            for cx, cy, w, h in ((100, t + 8, 74, 20), (96, t - 6, 60, 28)):
                p.save()
                p.translate(float(cx), float(cy))
                p.rotate(-6.0)
                p.setBrush(felt)
                p.drawEllipse(QRectF(-float(w), -float(h), 2.0 * w, 2.0 * h))
                p.restore()
            p.setBrush(felt)
            p.drawEllipse(QRectF(80.0, float(t - 42), 16.0, 16.0))

    def _pal_eyes(self, p, ink, ex, ey):
        """A builder pal's own eyes at rest (Dotpals' EYES), in Monday's units around the face's origin."""
        style, k = self._parts()[1], DP_K
        white, shine = QColor(255, 255, 255), QColor(255, 255, 255, 230)
        for sgn in (-1, 1):
            x = sgn * ex
            if style == "dots":
                p.setBrush(ink)
                p.drawEllipse(QRectF(x - 7.5 * k, ey - 11.5 * k, 15 * k, 23 * k))
                p.setBrush(shine)
                p.drawEllipse(QRectF(x - 2 * k - 2.2 * k, ey - 5 * k - 2.2 * k, 4.4 * k, 4.4 * k))
            elif style == "round":
                p.setBrush(ink)
                p.drawEllipse(QRectF(x - 10.5 * k, ey - 10.5 * k, 21 * k, 21 * k))
                p.setBrush(shine)
                p.drawEllipse(QRectF(x - 3 * k - 3 * k, ey - 4 * k - 3 * k, 6 * k, 6 * k))
            elif style == "googly":
                big = (22 if ex / k > 30 else 17) * k
                p.setBrush(white)
                p.drawEllipse(QRectF(x - big, ey - big, 2 * big, 2 * big))
                pupil = (11.5 if ex / k > 30 else 9) * k
                p.setBrush(ink)
                p.drawEllipse(QRectF(x - pupil, ey - pupil, 2 * pupil, 2 * pupil))
                p.setBrush(shine)
                p.drawEllipse(QRectF(x - 4 * k - 3 * k, ey - 4 * k - 3 * k, 6 * k, 6 * k))
            elif style == "pixel":
                p.fillRect(QRectF(x - 9 * k, ey - 9 * k, 18 * k, 18 * k), ink)
                p.fillRect(QRectF(x - 6 * k, ey - 6 * k, 5 * k, 5 * k), white)
            elif style == "visor":
                p.fillRect(QRectF(x - 8.5 * k, ey - 14 * k, 17 * k, 28 * k), QColor("#DFF4FF"))
            elif style == "shades":
                p.setBrush(shine)
                p.drawEllipse(QRectF(x - 7 * k - 3 * k, ey - 7 * k - 3 * k, 6 * k, 6 * k))
        if self.p["kind"] == "webby":  # its two small eyes above the big ones
            p.setBrush(ink)
            for sgn in (-1, 1):
                p.drawEllipse(QRectF(sgn * 7.0 - 1.8, ey - 9.5, 3.6, 3.6))

    def _pal_mask(self, p, ex, ey):
        """What a builder pal wears over its eyes in every mood: Grok's dark visor, Lovi's sunglasses (Dotpals' visor and shades)."""
        style, k = self._parts()[1], DP_K
        if style == "visor":
            w = (2 * ex / k + 68) * k
            p.fillRect(QRectF(-w / 2, ey - 27 * k, w, 54 * k), QColor("#0D1117"))
        elif style == "shades":
            p.setPen(QPen(QColor("#0B0B12"), 4.5 * k))
            p.setBrush(Qt.BrushStyle.NoBrush)
            _arc(p, -6 * k, ey - 10 * k, 12 * k, 12 * k, 200.0, 140.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#101014"))
            for sgn in (-1, 1):
                p.drawEllipse(QRectF(sgn * ex - 19 * k, ey - 19 * k, 38 * k, 38 * k))

    def _maus(self, p, body):
        """OpenMausBot's Maus: a mouse pointer's arrow with rounded corners, in a 3-stop diagonal gradient of its colour; its face sits
        in the arrow's wide part; its eyes are the accent."""
        path = QPainterPath()
        path.addPolygon(QPolygonF([QPointF(-24.0, -38.0), QPointF(28.0, 10.0), QPointF(6.0, 12.0), QPointF(18.0, 36.0), QPointF(8.0, 41.0),
                                   QPointF(-3.0, 17.0), QPointF(-24.0, 33.0)]))
        path.closeSubpath()
        g = QLinearGradient(QPointF(-24.0, -38.0), QPointF(18.0, 40.0))
        g.setColorAt(0.0, _tone(body, 0.35))
        g.setColorAt(0.5, QColor(body))
        g.setColorAt(1.0, _tone(body, -0.28))
        p.fillPath(path, g)
        pen = QPen(QBrush(g), 6.0)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.strokePath(path, pen)
        p.translate(-6.0, 2.0)

    def _paw(self, p, body, wave):
        p.save()
        p.translate(36.0, 4.0)
        p.rotate(-40.0 + wave * 35.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(body)
        p.drawEllipse(QRectF(-5.0, -16.0, 10.0, 16.0))
        p.restore()

    def _face(self, p, now, mood):
        """Eyes, mouth, cheeks: the state, as a face (notch.Pet._face)."""
        bot = self.p["kind"] in ("bot", "maus")  # a robot's screen and a Maus show their face in the accent
        ink = QColor(self.accent if bot else self.ink)
        dark = QColor(40, 20, 24)
        witch = self.p["kind"] == "witch"  # its eyes closer, upright ovals; at rest no mouth (the owner's reference)
        ey, ex = (-6.0 if self.p["kind"] == "gem" else -4.0), (10.0 if witch else 13.0)
        parts = self._parts()
        my_pal = 0.0
        if parts:  # Dotpals' builder: the eyes, mouth and cheeks where its shape puts them
            (eye_y, spread), mouth_y, cheek = DP_SHAPES[parts[0]][4], DP_SHAPES[parts[0]][5], DP_SHAPES[parts[0]][6]
            ey, ex, my_pal = (eye_y - DP_Y) * DP_K, spread * DP_K, (mouth_y - DP_Y) * DP_K
            self._pal_mask(p, ex, ey)
            if parts[1] in ("visor", "shades"):
                ink = QColor("#DFF4FF" if parts[1] == "visor" else "#FFFFFF")
        pen = QPen(ink, 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        temper = self.p["temper"]
        if mood == "idle" and temper == "sleepy":
            mood = "sleepy"

        def line(x1, y1, x2, y2):
            p.setPen(pen)
            p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
            p.setPen(Qt.PenStyle.NoPen)

        def arc(x, y, w, h, a, s):
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            _arc(p, x, y, w, h, a, s)
            p.setPen(Qt.PenStyle.NoPen)

        def dots(r=4.6, dx=0.0, dy=0.0):
            dx, dy = dx + self.look[0], dy + self.look[1]  # on the pointer
            if parts:
                p.save()
                p.translate(dx, dy)
                self._pal_eyes(p, ink, ex, ey)
                p.restore()
                return
            p.setBrush(ink)
            for s in (-1, 1):
                if witch:  # upright ovals, the far one narrower: its face turned towards what the notch shows
                    wd = r * (1.36 if s < 0 else 1.1)
                    p.drawEllipse(QRectF(s * ex - wd / 2 + dx, ey - r + dy, wd, r * 2))
                else:
                    p.drawEllipse(QRectF(s * ex - r + dx, ey - r + dy, r * 2, r * 2))

        eyes = self.eyes_ if now < self.eyes_until and mood not in ("offline", "dizzy", "eating") else None
        if self.p["kind"] == "maus" and eyes is None and cursorface.draw(p, mood, ink, now, self.look, self._blinking(now)):
            return
        mood = cursorface.ELSEWHERE.get(mood, mood)
        if eyes in (None, mood) and QO.face(p, mood, ink, ey, ex, now if mood != "yawn" else QO.YAWN_S - (self.eyes_until - now) if eyes else QO.YAWN_S / 2,
                                            my_pal if parts else 5.0 if witch else 10.0):
            return
        if eyes in ("heart", "star"):
            for s in (-1, 1):
                p.save()
                p.translate(s * ex, ey)
                if eyes == "heart":
                    p.scale(0.62, 0.62)
                    p.fillPath(self._svg(THROWN["heart"][1]), QColor(THROWN["heart"][0]))
                else:
                    p.setBrush(QColor("#FFC933"))
                    p.drawPolygon(_star_points(0.0, 0.0, 7.0))
                p.restore()
        elif eyes == "squint":
            for s in (-1, 1):  # > <
                line(s * ex + s * 4.0, ey - 3.5, s * ex - s * 3.0, ey)
                line(s * ex - s * 3.0, ey, s * ex + s * 4.0, ey + 3.5)
        elif eyes == "wide" or mood == "surprised":
            dots(r=6.2)
        elif mood == "thinking":
            dots(dx=2.5, dy=-3.0)  # up, where thoughts are
        elif mood == "shy":
            dots(r=4.2, dx=-2.5, dy=2.0)  # away, and down
        elif mood == "offline":
            for s in (-1, 1):
                line(s * ex - 3.5, ey - 3.5, s * ex + 3.5, ey + 3.5)
                line(s * ex - 3.5, ey + 3.5, s * ex + 3.5, ey - 3.5)
        elif mood == "dizzy":
            for s in (-1, 1):
                for i, rr in enumerate((6.0, 3.5)):
                    arc(s * ex - rr, ey - rr, rr * 2, rr * 2, (now * 400 + i * 120) % 360, 270.0)
        elif mood in ("happy", "eating"):
            for s in (-1, 1):
                arc(s * ex - 5.0, ey - 4.0, 10.0, 8.0, 180.0, 180.0)   # ^ ^
        elif mood == "sleepy":
            for s in (-1, 1):
                arc(s * ex - 5.0, ey - 4.0, 10.0, 8.0, 0.0, 180.0)     # closed, content
        elif mood in ("idle", "listening", "working", "speaking") and self._blinking(now):
            for s in (-1, 1):
                line(s * ex - 4.0, ey, s * ex + 4.0, ey)
        elif mood == "flat":
            for s in (-1, 1):
                line(s * ex - 4.5, ey, s * ex + 4.5, ey)
        elif mood == "sad":
            for s in (-1, 1):
                line(s * ex + s * 4.0, ey + 1.0, s * ex - s * 4.0, ey - 2.0)   # worried
        elif mood == "working":
            dots(dx=math.sin(now * 2.4) * 3.0)                               # looking along the work
        elif mood == "hearing":
            dots(r=4.8, dx=2.0, dy=-2.0)
        elif mood in ("listening", "waiting"):
            dots(r=5.6)
        elif mood == "calm" or mood == "idle" and temper == "calm":
            p.setBrush(ink)
            for s in (-1, 1):
                p.drawPie(QRectF(s * ex - 4.6, ey - 4.6, 9.2, 9.2), 0, -180 * 16)   # half-lidded
        elif parts:
            self._pal_eyes(p, ink, ex, ey)  # Dotpals' own eyes at rest
        else:
            dots()
        my = my_pal if parts else 5.0 if witch else 10.0  # (the witch's face is lower: its hat)
        mood = {"heart": "happy", "star": "happy", "wide": "surprised", "squint": "surprised"}.get(eyes, mood)
        if mood == "surprised":
            p.setBrush(dark)
            p.drawEllipse(QRectF(-3.5, my - 1.0, 7.0, 8.0))
        elif mood == "thinking":
            line(-4.0, my + 2.0, 3.0, my + 1.0)
        elif mood == "shy":
            arc(-3.5, my - 3.0, 7.0, 5.0, 20.0, 140.0)
        elif mood == "eating":
            t = (now - self.eat_at) / EAT_S
            opened = max(0.0, math.sin(t * math.pi * 4)) * 9.0 if 0 <= t < 1 else 0.0
            p.setBrush(dark)
            p.drawEllipse(QRectF(-7.0, my - 2.0, 14.0, 4.0 + opened))
        elif mood == "speaking":
            h = 3.0 + abs(math.sin(now * 11)) * 5.0
            p.setBrush(dark)
            p.drawEllipse(QRectF(-5.0, my - 1.0, 10.0, h))
        elif mood in ("hearing", "waiting"):
            p.setBrush(dark)
            p.drawEllipse(QRectF(-3.0, my, 6.0, 6.0))
        elif mood == "sad":
            arc(-6.0, my + 2.0, 12.0, 8.0, 200.0, 140.0)
        elif mood == "happy" or (mood == "idle" and temper == "cheerful" and not witch):
            arc(-5.0, my - 4.0, 10.0, 7.0, 20.0, 140.0)
        elif mood == "dizzy":
            arc(-6.0, my, 6.0, 5.0, 180.0, 180.0)
            arc(0.0, my, 6.0, 5.0, 0.0, 180.0)
        if not bot and (mood in ("happy", "eating", "shy") or (mood == "idle" and temper == "cheerful" and not witch)):
            cx = (parts and DP_SHAPES[parts[0]][6] * DP_K) or (15.0 if witch else 22.0)
            p.setBrush(QColor(255, 120, 150, 110))
            for s in (-1, 1):
                p.drawEllipse(QRectF(s * cx - 5.0, (my - 4.0) if parts else ey + 6.0, 10.0, 6.0))

    def wearing(self):
        """What it has on now: the owner's pick ("auto": the season's, notch.wear_now); a hat never on the witch's own hat."""
        w = wear_now(self.p["wear"])
        return "none" if self.p["kind"] == "witch" and w in HATS else w

    def _head_top(self):
        """Where its head ends (the pet's 100 x 100 box, its middle at 0, 0): a hat sits there."""
        parts = self._parts()
        if parts:
            return (DP_SHAPES[parts[0]][2] - DP_Y) * DP_K
        return -36.0 if self.p["kind"] == "gem" else -28.0

    def _eyes_at(self):
        """(y, half the distance between them) of its eyes: glasses go there."""
        if self._parts():
            (eye_y, spread) = DP_SHAPES[self._parts()[0]][4]
            return (eye_y - DP_Y) * DP_K, spread * DP_K
        return (-6.0 if self.p["kind"] == "gem" else -4.0), (10.0 if self.p["kind"] == "witch" else 13.0)

    def _face_at(self):
        """How far its face's middle, where the painter is after its body, is from the body's: the witch looks along the notch (2026-12-23: her scarf hung
        in the air beside her)."""
        return (16.5, 15.5) if self.p["kind"] == "witch" else (0.0, 0.0)

    def _ridges(self, p):
        """The pumpkin's ridges, on its body under its face."""
        p.save()
        p.translate(-self._face_at()[0], -self._face_at()[1])
        p.setPen(QPen(QColor(150, 64, 10, 120), 2.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for dx in (-17.0, 0.0, 17.0):
            p.drawArc(QRectF(dx - 9.0, -26.0, 18.0, 56.0), 90 * 16, 180 * 16 if dx <= 0 else -180 * 16)
        p.restore()

    def _wear(self, p, now=1.0):
        """What it wears: Dotpals' black beret and round glasses, and the 2026-10-26 recording's wardrobe (a party hat, a beanie, a crown,
        sunglasses, a scarf, a witch hat, a pumpkin's stem, a Santa hat, bunny ears), and Monday's own newer ones (qtoutfits.py), drawn: never a
        picture or a glyph."""
        wear, top = self.wearing(), self._head_top()
        ey, ex = self._eyes_at()
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        at = self._face_at() if wear in ROUND_BODY else (0.0, 0.0)
        p.translate(-at[0], -at[1])
        if wear == "beret" and not (self._parts() and self._parts()[2] == "beret"):  # (Blu's own beret is its top)
            p.rotate(-8.0)
            p.setBrush(QColor(24, 24, 27))
            p.drawEllipse(QRectF(-31.0, top - 8.0, 60.0, 22.0))
            p.drawEllipse(QRectF(-3.5, top - 14.0, 7.0, 8.0))
            p.setBrush(QColor(255, 255, 255, 40))
            p.drawEllipse(QRectF(-20.0, top - 5.0, 22.0, 6.0))  # a sheen
        elif wear == "party":
            p.translate(4.0, top + 4.0)
            p.rotate(10.0)
            p.setBrush(QColor("#FF6FA8"))
            p.drawPolygon(QPolygonF([QPointF(-14.0, 0.0), QPointF(14.0, 0.0), QPointF(0.0, -32.0)]))
            p.setBrush(QColor(255, 255, 255, 200))
            for y0 in (-9.0, -19.0):  # its stripes, inside the cone
                w0, w1 = 14.0 * (1 + y0 / 32.0), 14.0 * (1 + (y0 - 4.0) / 32.0)
                p.drawPolygon(QPolygonF([QPointF(-w0, y0), QPointF(w0, y0), QPointF(w1, y0 - 4.0), QPointF(-w1, y0 - 4.0)]))
            p.setBrush(QColor("#FFD54A"))
            p.drawEllipse(QPointF(0.0, -32.0), 4.5, 4.5)
        elif wear == "beanie":
            p.setBrush(QColor("#2F6FDB"))
            dome = QPainterPath()
            dome.moveTo(-31.0, top + 9.0)
            dome.cubicTo(-31.0, top - 22.0, 31.0, top - 22.0, 31.0, top + 9.0)
            dome.closeSubpath()
            p.drawPath(dome)
            p.setBrush(QColor("#1F52AE"))
            p.drawRoundedRect(QRectF(-33.0, top + 2.0, 66.0, 10.0), 5.0, 5.0)  # its folded band
            p.setBrush(QColor(255, 255, 255, 235))
            p.drawEllipse(QPointF(0.0, top - 16.0), 6.5, 6.5)
        elif wear == "crown":
            p.setBrush(QColor("#F5C542"))
            p.drawPolygon(QPolygonF([QPointF(-21.0, top + 4.0), QPointF(21.0, top + 4.0), QPointF(23.0, top - 16.0), QPointF(11.0, top - 6.0),
                                     QPointF(0.0, top - 20.0), QPointF(-11.0, top - 6.0), QPointF(-23.0, top - 16.0)]))
            p.setBrush(QColor("#D9542B"))
            p.drawEllipse(QPointF(0.0, top - 2.0), 3.2, 3.2)
            p.setBrush(QColor("#3FA9F5"))
            for x in (-12.0, 12.0):
                p.drawEllipse(QPointF(x, top - 1.0), 2.2, 2.2)
        elif wear == "sunglasses":
            p.setBrush(QColor(18, 18, 22))
            for sgn in (-1, 1):
                p.drawRoundedRect(QRectF(sgn * ex - 9.5, ey - 6.5, 19.0, 13.0), 5.0, 5.0)
            p.setPen(QPen(QColor(18, 18, 22), 2.6))
            p.drawLine(QPointF(-ex + 9.0, ey - 2.0), QPointF(ex - 9.0, ey - 2.0))  # the bridge
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 60))
            for sgn in (-1, 1):
                p.drawRoundedRect(QRectF(sgn * ex - 6.5, ey - 4.5, 6.0, 3.0), 1.5, 1.5)  # a glint
        elif wear == "glasses" or self.p["kind"] == "sunny":  # Sunny always wears hers (Dotpals')
            p.setPen(QPen(QColor(30, 30, 34), 2.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            for s in (-1, 1):
                p.drawEllipse(QRectF(s * ex - 8.5, ey - 8.5, 17.0, 17.0))
            p.drawLine(QPointF(-ex + 8.5, ey - 1.5), QPointF(ex - 8.5, ey - 1.5))   # the bridge
        elif wear == "scarf":
            p.setBrush(QColor("#E5484D"))
            p.drawRoundedRect(QRectF(-33.0, 14.0, 66.0, 10.0), 5.0, 5.0)
            p.drawRoundedRect(QRectF(14.0, 18.0, 10.0, 20.0), 4.0, 4.0)  # its end, hanging
            p.setBrush(QColor(255, 255, 255, 220))
            for x in (-22.0, -6.0, 10.0):
                p.drawRect(QRectF(x, 14.0, 4.0, 10.0))
            p.drawRect(QRectF(14.0, 29.0, 10.0, 3.0))
        elif wear == "witch":
            p.setBrush(QColor("#6A35C9"))
            p.drawEllipse(QRectF(-36.0, top - 6.0, 72.0, 14.0))  # its brim
            cone = QPainterPath()
            cone.moveTo(-17.0, top)
            cone.cubicTo(-12.0, top - 18.0, -2.0, top - 32.0, 10.0, top - 38.0)
            cone.cubicTo(6.0, top - 28.0, 12.0, top - 14.0, 17.0, top)
            cone.closeSubpath()
            p.drawPath(cone)
            p.setBrush(QColor("#F28C28"))
            p.drawRect(QRectF(-16.0, top - 6.0, 32.0, 5.0))  # its band
            p.setBrush(QColor("#FFC93C"))
            p.drawRect(QRectF(-3.0, top - 7.0, 6.0, 7.0))
        elif wear == "pumpkin":  # its stem (the body is the pumpkin)
            p.setBrush(QColor("#3B7D2B"))
            p.drawRoundedRect(QRectF(-3.0, top - 9.0, 6.0, 11.0), 2.5, 2.5)
            p.setBrush(QColor("#5DAA3C"))
            p.drawEllipse(QRectF(2.0, top - 9.0, 11.0, 6.0))
        elif wear == "santa":
            p.setBrush(QColor("#D9363E"))
            hat = QPainterPath()
            hat.moveTo(-26.0, top + 6.0)
            hat.cubicTo(-22.0, top - 24.0, 12.0, top - 30.0, 34.0, top - 6.0)
            hat.lineTo(26.0, top + 6.0)
            hat.closeSubpath()
            p.drawPath(hat)
            p.setBrush(QColor(250, 250, 250))
            p.drawRoundedRect(QRectF(-30.0, top + 1.0, 60.0, 10.0), 5.0, 5.0)  # its white trim
            p.drawEllipse(QPointF(35.0, top - 5.0), 5.5, 5.5)
        elif wear == "bunny":
            for sgn in (-1, 1):
                p.save()
                p.translate(sgn * 11.0, top + 2.0)
                p.rotate(sgn * 12.0)
                p.setBrush(QColor(250, 250, 252))
                p.drawEllipse(QRectF(-6.5, -34.0, 13.0, 36.0))
                p.setBrush(QColor(255, 160, 185))
                p.drawEllipse(QRectF(-3.5, -29.0, 7.0, 25.0))
                p.restore()
        QO.wear(p, wear, top, ey, ex, now if self.motion else 1.0, at)
        p.restore()

    def _blinking(self, now):
        if now > self.blink_at + 0.14:
            self.blink_at = now + 2.5 + (int(now * 7) % 30) / 10.0
        return self.blink_at <= now <= self.blink_at + 0.14

    def _extras(self, p, now, mood, dy):
        """Around the pet: sparkles when done, z's when asleep, a ? when waiting, a file going in, the sound it hears."""
        if QO.extras(p, mood, now):
            return
        if mood == "happy":
            for i, (x, y) in enumerate(((14.0, 22.0), (84.0, 18.0), (88.0, 60.0))):
                p.setBrush(QColor(255, 230, 140, int(255 * max(0.0, math.sin(now * 3 + i * 2.1)))))
                p.drawPolygon(_star_points(x, y, 5.0))
        elif mood == "sleepy":
            f = QFont(_families()[0])
            f.setPixelSize(12)
            f.setBold(True)
            p.setFont(f)
            for i in range(2):
                t = (now * 0.6 + i * 0.5) % 1.0
                p.setPen(QColor(180, 190, 200, int(200 * (1 - t))))
                p.drawText(QRectF(70.0 + t * 12, 26.0 - t * 22, 30, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, "z")
            p.setPen(Qt.PenStyle.NoPen)
        elif mood == "thinking":  # three dots over its head, one after another
            for i in range(3):
                p.setBrush(QColor(200, 206, 214, int(60 + 190 * max(0.0, math.sin(now * 4 - i * 0.9)))))
                p.drawEllipse(QRectF(72.0 + i * 8.0, 18.0 - i * 2.0, 5.0, 5.0))
        elif mood == "waiting":
            f = QFont(_families()[0])
            f.setPixelSize(17)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor(WARN_PET))
            p.drawText(QRectF(72.0, 4.0 + math.sin(now * 4) * 2, 30, 30), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, "?")
            p.setPen(Qt.PenStyle.NoPen)
        elif mood == "eating" and (now - self.eat_at) < 0.6:  # a page with a red label, falling into the mouth
            y = 4.0 + (now - self.eat_at) / 0.6 * 52.0
            p.fillRect(QRectF(44.0, y, 12.0, 15.0), QColor(250, 250, 250))
            p.fillRect(QRectF(46.0, y + 9.0, 8.0, 3.0), QColor(BAD_PET))
        elif mood in ("listening", "hearing"):
            p.setPen(QPen(QColor(85, 224, 240, 170 if mood == "hearing" else 70), 2.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            for i in range(3 if mood == "hearing" else 2):
                r = 8.0 + i * 6.0 + (math.sin(now * 6) * 1.5 if mood == "hearing" else 0.0)
                _arc(p, 86.0 - r, 50.0 + dy - r, r * 2, r * 2, -40.0, 80.0)
            p.setPen(Qt.PenStyle.NoPen)


def pal(color: str, **more) -> PetArt:
    """One of the banners' little pals, as the phone's (mobile/lib/ui/pet.dart): the white one is Monday itself under its witch's hat, the
    others its blob in a colour with a green sprout. A bare white blob with cheeks would be another app's reserved character."""
    body = QColor(PALS.get(color, color))
    art = PetArt({"kind": "witch" if body.lightness() > 230 else "blob", "body": body.name().upper(), **more})
    art.sprout = True
    return art


# Claude Code's own mascot, as its start screen draws it in block characters (" ▐▛███▜▌" / "▝▜█████▛▘" / "  ▘▘ ▝▝"): each character two
# of these cells wide and two tall, a cell twice as tall as it is wide. "#" is its body, "." its eyes (holes), " " nothing.
CLAWD = ("   ############   ",
         "   ##.######.##   ",
         " ################ ",
         "   ############   ",
         "    # #    # #    ")
CLAWD_COLOR = "#D77757"   # Claude's orange, as Claude Code draws it


class Clawd:
    """Claude Code's mascot in the pet's place while Claude Code asks (the owner, 2026-10-20: "the mascot should be of the Claude when
    the question is from Claude"). Drawn as PetArt is (draw(p, rect, now, mood)), with the pets' gentle bob unless motion is off."""

    def draw(self, p: QPainter, rect: QRectF, now: float, mood: str, scale=None):
        cols, rows = len(CLAWD[0]), len(CLAWD)
        cw = rect.width() * 0.86 / cols
        ch = cw * 2
        bob = math.sin(now * 2.1) * rect.height() * 0.025 if PAL_MOTION and not reduced_motion() else 0.0
        x0, y0 = rect.center().x() - cw * cols / 2, rect.center().y() - ch * rows / 2 + bob
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(CLAWD_COLOR))
        for r, line in enumerate(CLAWD):
            for c, cell in enumerate(line):
                if cell == "#":
                    p.drawRect(QRectF(x0 + c * cw, y0 + r * ch, cw + 0.4, ch + 0.4))  # (+0.4: no seams between cells)
        p.restore()


class LogoPal:
    """Another tool's own logo (its program's icon, from the OS) in the pet's place while it asks: "that IDE's logo type of mascot"."""

    def __init__(self, icon: QIcon):
        self.icon = icon

    def draw(self, p: QPainter, rect: QRectF, now: float, mood: str, scale=None):
        s = min(rect.width(), rect.height()) * 0.64
        bob = math.sin(now * 2.1) * rect.height() * 0.025 if PAL_MOTION and not reduced_motion() else 0.0
        self.icon.paint(p, int(rect.center().x() - s / 2), int(rect.center().y() - s / 2 + bob), int(s), int(s))


# -- genuine icons (2026-10-30, the owner: "the notch uses AI-generated-looking icons instead of genuine application and service icons") -----
# One registry for every look (classic, island, limits) and every place (the dock's pills, a session's mascot, the island's tiles, the limits
# cards): an app's mark is its own program's icon, read from Windows once (an exe's own icon, a Store app's package logo), and only when that
# program is on this PC and its file carries an icon of its own (Windows' generic program icon is never shown as a brand); Claude Code's is
# its own mascot (Clawd: the owner, 2026-10-21); anything else a Lucide outline (ISC, as ICONS) on its colour. Never a drawn copy of a brand,
# never Monday's pal standing in for another app.
APP_MARKS = {  # key -> (its name, its Lucide outline, its colour): what shows when its own program's icon isn't on this PC
    "github": ("GitHub", "github", "#E35D5B"), "codex": ("Codex", "terminal", "#3FB38A"), "claude_code": ("Claude Code", "terminal", "#D77757"),
    "ollama": ("Ollama", "bot", "#F2C94C"), "openrouter": ("OpenRouter", "globe", "#7C83F2"), "jev": ("Jev", "zap", "#9E83F2"),
    "copilot": ("GitHub Copilot", "bot", "#C8CCD2"), "kiro": ("Kiro", "terminal", "#8B6CF0"), "kilo": ("Kilo Code", "terminal", "#F2C94C"),
    "gemini": ("Gemini CLI", "terminal", "#4A8DF6"), "cursor": ("Cursor", "terminal", "#C8CCD2"), "antigravity": ("Antigravity", "terminal", "#4A8DF6"),
    "windsurf": ("Windsurf", "terminal", "#3FC1A4"), "vscode": ("VS Code", "terminal", "#3B8EEA"), "chrome": ("Chrome", "globe", "#4A8DF6"),
}
APP_PROGRAMS = {  # key -> where its own program is on this PC, the first that exists: a path (with %VARS%), or "probes:<finder>"
    "github": (r"%LOCALAPPDATA%\GitHubDesktop\GitHubDesktop.exe",), "codex": ("probes:codex_exe",), "claude_code": ("probes:claude_exe",),
    "ollama": (r"%LOCALAPPDATA%\Programs\Ollama\app.ico", r"%LOCALAPPDATA%\Programs\Ollama\ollama app.exe", "probes:ollama_exe"),  # (its exes
    #   carry no icon of their own: the llama is the app.ico it installs beside them)
    "vscode": (r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe", r"%ProgramFiles%\Microsoft VS Code\Code.exe"),
    "kiro": (r"%LOCALAPPDATA%\Programs\Kiro\Kiro.exe",), "cursor": (r"%LOCALAPPDATA%\Programs\cursor\Cursor.exe",),
    "windsurf": (r"%LOCALAPPDATA%\Programs\Windsurf\Windsurf.exe",), "antigravity": (r"%LOCALAPPDATA%\Programs\Antigravity\Antigravity.exe",),
    "chrome": (r"%ProgramFiles%\Google\Chrome\Application\chrome.exe", r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
}
_PROGRAM_ICONS, _APP_PATHS = {}, {}


def store_logo(exe):
    """A Store app's own logo for a dark ground (the notch is black): its package (the folder holding AppxManifest.xml above its program,
    under WindowsApps) names its Square44x44Logo, and the "altform-unplated" size of it is the one Windows puts on a dark taskbar. The
    program's icon read from there came back grey with a padlock (the Codex app's, 2026-10-21: "the codex mascot still not showing"). None:
    not a Store app, or no such file."""
    if "windowsapps" not in str(exe or "").lower():
        return None
    d = os.path.dirname(str(exe))
    while os.path.dirname(d) != d and not os.path.isfile(os.path.join(d, "AppxManifest.xml")):
        d = os.path.dirname(d)
    try:
        with open(os.path.join(d, "AppxManifest.xml"), encoding="utf-8", errors="replace") as f:
            m = re.search(r'Square44x44Logo="([^"]+)"', f.read())
    except OSError:
        return None
    stem, ext = os.path.splitext(m.group(1).replace("\\", "/")) if m else ("", "")
    found = glob.glob(os.path.join(d, stem + "*" + ext)) if stem else []
    return max(found, key=lambda f: ("altform-unplated" in f.lower(), os.path.getsize(f)), default=None)


def own_icon(path):
    """Does this file carry an icon of its own? (A program without one gets Windows' generic icon, which is no brand.) True off Windows."""
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        return ctypes.windll.shell32.ExtractIconExW(str(path), -1, None, None, 0) > 0
    except Exception:  # (can't tell: the OS's icon as before)
        return True


def program_icon(exe):
    """A program's own icon (a Store app's package logo first; an icon file the app installs is its own too), read from the OS once; None
    without a file or an icon of its own."""
    exe = str(exe or "")
    if not exe or not os.path.isfile(exe):
        return None
    if exe not in _PROGRAM_ICONS:
        from PySide6.QtCore import QFileInfo
        from PySide6.QtWidgets import QFileIconProvider
        png = store_logo(exe) or (exe if exe.lower().endswith((".ico", ".png", ".svg")) else None)
        ic = QIcon(png) if png else QFileIconProvider().icon(QFileInfo(exe)) if own_icon(exe) else QIcon()
        _PROGRAM_ICONS[exe] = None if ic.isNull() else ic
    return _PROGRAM_ICONS[exe]


def app_program(key):
    """Where an app's own program is on this PC (APP_PROGRAMS, looked for once), or None."""
    if key not in _APP_PATHS:
        found = None
        for where in APP_PROGRAMS.get(key, ()):
            try:
                if where.startswith("probes:"):
                    from . import probes
                    where = getattr(probes, where.split(":", 1)[1])() or ""
                path = os.path.expandvars(str(where))
            except Exception:  # (a finder that can't run here)
                continue
            if path and "%" not in path and os.path.isfile(path):
                found = path
                break
        _APP_PATHS[key] = found
    return _APP_PATHS[key]


class GlyphMark:
    """An app with no icon of its own on this PC: its Lucide outline (ISC) on its colour, where a mascot or a logo goes (`draw` as PetArt's)."""

    def __init__(self, glyph: str, color: str):
        self.glyph, self.color = glyph if glyph in ICONS else "puzzle", color

    def draw(self, p: QPainter, rect: QRectF, now: float = 0.0, mood: str = "idle", scale=None):
        s = min(rect.width(), rect.height()) * 0.76
        r = QRectF(rect.center().x() - s / 2, rect.center().y() - s / 2, s, s)
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self.color))
        p.drawRoundedRect(r, s * 0.28, s * 0.28)
        paint_icon(p, self.glyph, r.adjusted(s * 0.2, s * 0.2, -s * 0.2, -s * 0.2), "#FFFFFF" if QColor(self.color).lightness() < 170 else "#111214")
        p.restore()


_MARKS = {}


def app_mark(key, exe=None, color=None, glyph=None):
    """What stands for an app or a service in the notch: its own program's icon (`exe`, else APP_PROGRAMS') as a LogoPal; Claude Code's own
    mascot for Claude Code; else its Lucide outline on its colour (APP_MARKS; `glyph` / `color` for one not listed). Cached per key and file."""
    k = (str(key or "").lower().replace(" ", "_"), str(exe or ""), color, glyph)
    k = ("claude_code",) + k[1:] if k[0] == "claude" else k  # (an agent named just "claude" is Claude Code: its own mascot)
    if k not in _MARKS:
        name, g, c = APP_MARKS.get(k[0], (key, glyph or "terminal", color or "#8B6CF0"))
        ic = None if k[0] == "claude_code" else program_icon(exe) or program_icon(app_program(k[0]))
        _MARKS[k] = Clawd() if k[0] == "claude_code" else LogoPal(ic) if ic is not None else GlyphMark(glyph or g, color or c)
    return _MARKS[k]


ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def pet_image(prefs=None, size: int = 256):
    """The owner's pet, still, on Monday's black rounded tile: the app's icon at one size (the logo the rail shows, 2026-10-20: "the
    logo of Monday should change the app logo"). Drawn at 4x and reduced, so 16 px stays clean."""
    from PySide6.QtGui import QImage
    big = size * 4
    img = QImage(big, big, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(RAIL))
    p.drawRoundedRect(QRectF(0, 0, big, big), big * 0.22, big * 0.22)
    art = PetArt(prefs)
    art.motion = False  # (a still: no bob, no blink caught mid-way)
    art.draw(p, QRectF(big * 0.08, big * 0.08, big * 0.84, big * 0.84), time.monotonic(), "idle", scale=1.0)
    p.end()
    return img.scaled(size, size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)


def pet_icon(prefs=None) -> QIcon:
    """The app's icon (window, taskbar, tray) at every size Windows asks for."""
    ic = QIcon()
    for n in ICON_SIZES:
        ic.addPixmap(QPixmap.fromImage(pet_image(prefs, n)))
    return ic


class Pet(QWidget):
    """A pet as a widget (the rail's logo, empty states, the notch): art is a PetArt (the owner's pet unless given). mood() sets its
    face from a real state; live=True keeps it moving (blinks, the bob) while it shows and motion is allowed, else it is drawn once.
    watch=True (the rail's logo): its eyes follow the pointer while that is over its window. One that only decorates (that logo, an empty
    state's) is drawn once, like a picture, while the owner's pet is set to Still (PAL_MOTION)."""

    def __init__(self, size: int = 40, art: PetArt | None = None, mood: str = "idle", live: bool = False, name: str = "Monday",
                 parent=None, ms: int = 33, watch: bool = False):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.art, self.watch, self.decor = art or PetArt(), watch, watch
        self._mood, self.live, self.still_at = mood, live, 1.0  # still_at: the moment a still pet is drawn at (no blink, no bob)
        self.setAccessibleName(name)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._t = QTimer(self)
        self._ms = ms  # (a gallery of many pets: 200, enough for their blinks)
        self._t.setInterval(ms)
        self._t.timeout.connect(self._tick)
        self._key = None

    def mood(self, mood: str):
        if mood != self._mood:
            self._mood = mood
            self.update()

    def _moves(self) -> bool:
        return self.live and self.art.motion and (PAL_MOTION or not self.decor)

    def _tick(self):
        """A frame: a drawn pet every time (its bob and blink), a pixel pet only when its frame changes (PetArt.frame_key)."""
        if not self._moves():  # (set to Still while it shows: drawn once more, as the picture)
            self._t.stop()
            return self.update()
        if rests(self._t, self, self._ms):
            return
        if self.watch:  # (asked for, not tracked: the widgets over the window keep the mouse's moves to themselves)
            at, over = QCursor.pos(), self.window().frameGeometry()
            d = at - self.mapToGlobal(self.rect().center())
            self.art.look_at(*((d.x(), d.y()) if over.contains(at) else (0, 0)))
        key = self.art.frame_key(time.monotonic(), self._mood)
        if key is None or key != self._key:
            self._key = key
            self.update()

    def _go(self):
        if self._moves() and self.isVisible():
            self._t.start()

    def showEvent(self, e):
        self._go()
        super().showEvent(e)

    def hideEvent(self, e):
        self._t.stop()
        super().hideEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        self.art.draw(p, QRectF(self.rect()), time.monotonic() if self._moves() else self.still_at, self._mood)
        p.end()


# -- focus: a ring only when the keyboard put it there ---------------------------------------------------------------------
class _Keyed:
    _kb = False

    def focusInEvent(self, e):
        self._kb = e.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason, Qt.FocusReason.ShortcutFocusReason,
                                  Qt.FocusReason.OtherFocusReason)
        super().focusInEvent(e)
        self.update()

    def focusOutEvent(self, e):
        self._kb = False
        super().focusOutEvent(e)
        self.update()

    def _ring(self, p: QPainter, rect: QRectF, radius: float):
        if self._kb and self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(FOCUS), 2))
            p.drawRoundedRect(rect.adjusted(-1, -1, 1, 1), radius + 1, radius + 1)


class Hover:
    """A 0..1 hover light that fades over 180 ms (Coucou's .18 s), from wherever it is."""

    def __init__(self, widget: QWidget, ms: int = 180):
        self.value = 0.0
        self._a = QVariantAnimation(widget)
        self._a.setDuration(ms)
        self._a.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._a.valueChanged.connect(lambda v: (setattr(self, "value", float(v)), widget.update()))

    def go(self, on: bool):
        target = 1.0 if on else 0.0
        if reduced_motion():
            self.value = target
            self._a.valueChanged.emit(target)
            return
        self._a.stop()
        self._a.setStartValue(self.value)
        self._a.setEndValue(target)
        self._a.start()


class SmoothScroll(QObject):
    """A scroll area's mouse wheel, eased: each notch glides WHEEL_PX over SCROLL_MS (OutCubic) instead of jumping three lines (the owner,
    2026-10-20: "fix scroll"); notches while it glides add up. A touchpad's pixel deltas are smooth already and go through untouched, so
    does a wheel at the end of its travel (the page around it scrolls then); reduced motion jumps, as everywhere in the kit."""
    WHEEL_PX, SCROLL_MS = 96, 150  # one notch (~Chrome's 100 px), its glide

    def __init__(self, area):
        super().__init__(area)
        self.bar, self.target = area.verticalScrollBar(), None
        self._a = QVariantAnimation(self)
        self._a.setDuration(self.SCROLL_MS)
        self._a.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._a.valueChanged.connect(lambda v: self.bar.setValue(int(v)))
        self._a.finished.connect(lambda: setattr(self, "target", None))
        area.viewport().installEventFilter(self)

    def eventFilter(self, _obj, e):
        if e.type() != QEvent.Type.Wheel or e.pixelDelta().y() or not e.angleDelta().y() or reduced_motion():
            return False
        start = self.bar.value() if self.target is None else self.target
        want = max(0, min(self.bar.maximum(), start - e.angleDelta().y() * self.WHEEL_PX // 120))
        if want == self.bar.value() and self.target is None:
            return False  # nothing left to scroll this way: Qt passes the wheel up to the page around
        self.target = want
        self._a.stop()
        self._a.setStartValue(self.bar.value())
        self._a.setEndValue(want)
        self._a.start()
        e.accept()
        return True


# -- controls --------------------------------------------------------------------------------------------------------------
class NavItem(_Keyed, QAbstractButton):
    """A sidebar entry: its outline icon and its name; lit when it is the page on show."""

    def __init__(self, icon_name: str, text: str, parent=None):
        super().__init__(parent)
        self.icon_name = icon_name
        self.setText(text)
        self.setAccessibleName(text)
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setFixedHeight(NAV_H)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.badge = ""  # a count the page reports (approvals waiting, notifications): shown only when real
        self._hover = Hover(self, 140)  # (Coucou's nav: .14s)

    def set_badge(self, text: str):
        if text != self.badge:
            self.badge = text
            self.update()

    def enterEvent(self, e):
        self._hover.go(True)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover.go(False)
        super().leaveEvent(e)

    def sizeHint(self):
        return QSize(RAIL_W - 24, NAV_H)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        on = self.isChecked()
        if on or self._hover.value:  # (the pointer's light is fainter than the lit row's)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(alpha("#ffffff", 0.09 if on else 0.05 * self._hover.value))
            p.drawRoundedRect(r, 9, 9)
        paint_icon(p, self.icon_name, QRectF(12, (r.height() - 17) / 2, 17, 17), TEXT if on else ICON, 1.7)
        p.setPen(QColor(TEXT if on else TEXT_NAV))
        p.setFont(font(13.5, 600 if on else 500))
        p.drawText(QRectF(40, 0, r.width() - 40, r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())
        if self.badge:
            p.setFont(font(11, 700))
            tw = QFontMetricsF(p.font()).horizontalAdvance(self.badge) + 12
            b = QRectF(r.right() - tw - 8, (r.height() - 18) / 2, tw, 18)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(ORANGE))
            p.drawRoundedRect(b, 9, 9)
            p.setPen(QColor(ON_ORANGE))
            p.drawText(b, Qt.AlignmentFlag.AlignCenter, self.badge)
        self._ring(p, r, 9)
        p.end()


def give(p: QPainter, w: QAbstractButton, r: QRectF, k: float = 0.96):
    """A button held down gives under the finger (Coucou's: .08 s, too short to need frames): the painter drawn smaller round r's middle.
    k: the window's size; the notch's buttons give more (Notch.PRESS)."""
    if w.isDown() and not reduced_motion():
        k = getattr(w.window(), "PRESS", k)
        p.translate(r.center())
        p.scale(k, k)
        p.translate(-r.center())


class Button(_Keyed, QAbstractButton):
    """The recording's buttons. kind: primary (orange, the one action a page leads with), secondary (charcoal), light (white pill:
    Install…, Save key), ghost (words only), danger (Clear history), save (charcoal pill beside a field), glass (the notch's quiet pill
    beside a light one: Deny, Later, OK). dot draws its leading dot (Record a call's)."""
    status = False  # its words say how something stands ("In use"): not to press, and read as clearly as any other words
    KINDS = {  # background, hover, text, pill
        "primary": (ORANGE, ORANGE_HOVER, ON_ORANGE, False),
        "secondary": (BUTTON, BUTTON_HOVER, TEXT, False),
        "light": ("#f4f4f5", "#ffffff", "#111214", True),
        "ghost": ("#00000000", BUTTON, TEXT_2, False),
        "danger": (RED_BG, "#45191f", RED_TEXT, False),
        "save": (BUTTON, BUTTON_HOVER, TEXT, True),
        "glass": ("#17ffffff", "#26ffffff", TEXT, True),      # (white 9 %, 15 % under the pointer: Coucou's secondary pill)
        "picked": ("#3822d3ee", "#4d22d3ee", "#67e8f9", True),  # (a question's option the owner picked, with its check: Coucou 0.9.1's cyan)
        "link": ("#00000000", "#00000000", BLUE, False),       # words that go somewhere (the recording's "Open Settings")
        "quiet": ("#00000000", "#00000000", TEXT_2, False),   # a link in the notch's grey ("Settings…")
        "plain": ("#00000000", "#00000000", TEXT, False),     # a link in white ("Open Visual Studio Code")
    }
    def __init__(self, text: str, kind: str = "secondary", icon_name: str | None = None, dot: bool = False, name: str | None = None,
                 height: int = 32, parent=None, size: float = 13, key: str = "", weight: int = 600):
        super().__init__(parent)
        self.kind, self.icon_name, self.dot, self.size, self.weight = kind, icon_name, dot, size, weight  # size: its words' px (the notch's
        #                                                                  links are 10.5); weight: theirs (its cards' pills 500)
        self.key = key  # its shortcut in a little outlined box after the words (the 2026-10-26 recording's "Deny [N]"), as this PC holds it
        self.setText(text)
        self.setAccessibleName(name or text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(height)
        self._hover = Hover(self)
        self._down = False
        self.pressed.connect(lambda: self._press(True))
        self.released.connect(lambda: self._press(False))

    def _press(self, down):
        self._down = down
        self.update()

    def setText(self, text):
        super().setText(text)
        self.updateGeometry()

    def enterEvent(self, e):
        self._hover.go(True)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover.go(False)
        super().leaveEvent(e)

    def sizeHint(self):
        fm = QFontMetricsF(font(self.size, self.weight))
        w = fm.horizontalAdvance(self.text()) + (6 if self.kind in ("link", "quiet", "plain") else 32 if self.KINDS[self.kind][3] else 28)
        if self.icon_name:
            w += 22 if self.text() else 4
        if self.dot:
            w += 16
        if self.key:
            w += self._key_w() + 8
        return QSize(int(math.ceil(w)), self.height())

    def _key_w(self):
        return QFontMetricsF(font(KEY_PX, 600)).horizontalAdvance(self.key) + 8

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, _e):
        bg, hover, fg, pill = self.KINDS[self.kind]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if not self.isEnabled() and not self.status:
            p.setOpacity(0.45)
        rad = r.height() / 2 if pill else 9
        fill = mix(bg, hover, self._hover.value) if self.isEnabled() else QColor(bg)
        p.save()  # (the focus ring stays where it is)
        if self._down:
            fill = fill.darker(112)
        give(p, self, r)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawRoundedRect(r, rad, rad)
        p.setFont(font(self.size, self.weight))
        fm = QFontMetricsF(p.font())
        lead = (16 if self.dot else 0) + ((22 if self.text() else 16) if self.icon_name else 0)
        # squeezed below its words (a layout that can't give it room): they end in "…", never cut on both sides (2026-10-20)
        kw = self._key_w() + 8 if self.key else 0.0
        room = r.width() - lead - kw - (4 if self.kind in ("link", "quiet", "plain") else 20)
        text = fm.elidedText(self.text(), Qt.TextElideMode.ElideRight, max(0.0, room))
        tw = fm.horizontalAdvance(text)
        x = r.center().x() - (tw + lead + kw) / 2
        if self.dot:
            p.setBrush(QColor(fg))
            p.drawEllipse(QPointF(x + 4, r.center().y()), 3.5, 3.5)
            x += 16
        if self.icon_name:
            paint_icon(p, self.icon_name, QRectF(x, r.center().y() - 8, 16, 16), fg, 2.0)
            x += 22 if self.text() else 16
        p.setPen(QColor(fg).lighter(100 + int(25 * self._hover.value)) if self.kind in ("link", "quiet", "plain") else QColor(fg))
        if self.kind == "quiet" and self._hover.value > 0.5:
            p.setPen(QColor(TEXT))
        p.drawText(QRectF(x, r.top(), tw + 2, r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
        if self.key:  # the key in its box, a shade of the words' own colour
            kr = QRectF(x + tw + 8, r.center().y() - 8, self._key_w(), 16)
            ink = QColor(fg)
            ink.setAlphaF(0.55)
            p.setPen(QPen(ink, 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(kr.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
            ink.setAlphaF(0.8)
            p.setPen(ink)
            p.setFont(font(KEY_PX, 600))
            p.drawText(kr, Qt.AlignmentFlag.AlignCenter, self.key)
        p.restore()
        self._ring(p, r, rad)
        p.end()


GUARD_S = 0.6  # a fresh approval takes no answer this long


class Guard:
    """A press meant for what was under the pointer must not answer a request that just came up there (the reference app's 600 ms, MIT; the owner's
    yes of 2026-12-02). show(key) says what is asked now: the same key never starts the time again, so a redraw of one request changes nothing.
    The press decides, not the release, and nothing is greyed, delayed or answered: the request goes on waiting.
    ponytail: a click stuck more than GUARD_S in a busy event loop still passes; use Windows' GetMessageTime if that is ever seen."""

    def __init__(self):
        self.key, self.at, self._ok = None, 0.0, True

    def show(self, key):
        if key != self.key:
            self.key, self.at = key, time.monotonic()

    def again(self):
        """The same request came into view anew."""
        self.at = time.monotonic()

    def early(self) -> bool:
        return time.monotonic() - self.at < GUARD_S

    def wire(self, b: QAbstractButton, fn):
        """b answers with fn, unless it was pressed too soon (a mouse's press, Space, Enter and click() all say `pressed` first)."""
        b.pressed.connect(lambda: setattr(self, "_ok", not self.early()))
        b.clicked.connect(lambda *_: fn() if self._ok else None)


class OptionRow(Button):
    """One of a question's options as Claude's own question cards show it (the owner, 2026-11-03: "along with the questions and answer,
    there is a small line"): its label, and under it its description in a small grey line, wrapped whole, on faint glass with a hairline.
    Picked: cyan and a check (2026-12-02, Coucou 0.9.1's, MIT). Its height follows its width; `measure` gives it before the card is laid out."""
    PAD_X, PAD_Y, GAP, SMALL, RADIUS = 10, 5, 1, 11, 9
    WRAP = (Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop).value | Qt.TextFlag.TextWordWrap.value

    def __init__(self, text: str, description: str = "", on: bool = False, name: str | None = None, size: float = 11.5, parent=None):
        super().__init__(text, "light" if on else "secondary", icon_name="check" if on else None, name=name, size=size, parent=parent)
        self.description = description
        self.setMinimumHeight(0)
        self.setMaximumHeight(16777215)  # (a Button's height is fixed; this one's isn't)
        policy = self.sizePolicy()
        policy.setHorizontalPolicy(policy.Policy.Preferred)  # (a button's own never goes below its sizeHint, here its width now: the page could only grow)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    @classmethod
    def measure(cls, description: str, width: float, size: float = 11.5) -> int:
        """Its height at this width, as paintEvent lays it out."""
        h = 2 * cls.PAD_Y + QFontMetricsF(font(size, 600)).height()
        if description:
            room = QRectF(0, 0, max(40.0, width - 2 * cls.PAD_X), 100000)
            h += cls.GAP + QFontMetricsF(font(cls.SMALL)).boundingRect(room, cls.WRAP, description).height()
        return int(math.ceil(h))

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return self.measure(self.description, w, self.size)

    def sizeHint(self):
        w = max(self.width(), 200)
        return QSize(w, self.heightForWidth(w))

    def minimumSizeHint(self):
        return QSize(120, self.heightForWidth(max(self.width(), 200)))

    def paintEvent(self, _e):
        on = self.kind == "light"
        bg, hover, fg = self.KINDS["picked"][:3] if on else ("#12ffffff", "#1fffffff", TEXT)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.save()
        give(p, self, r)
        p.setPen(QPen(QColor("#8c22d3ee" if on else "#1affffff"), 1))
        p.setBrush(mix(bg, hover, 0.0 if self._down else self._hover.value))
        p.drawRoundedRect(r, self.RADIUS, self.RADIUS)
        p.setFont(font(self.size, 600))
        fm = QFontMetricsF(p.font())
        x = self.PAD_X
        if self.icon_name:
            paint_icon(p, self.icon_name, QRectF(x, self.PAD_Y + (fm.height() - 14) / 2, 14, 14), fg, 2.0)
            x += 19
        room = self.width() - x - self.PAD_X
        p.setPen(QColor(fg))
        p.drawText(QRectF(x, self.PAD_Y, room, fm.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fm.elidedText(self.text(), Qt.TextElideMode.ElideRight, max(0.0, room)))
        if self.description:
            p.setFont(font(self.SMALL))
            p.setPen(QColor("#a9d3da" if on else TEXT_2))
            p.drawText(QRectF(self.PAD_X, self.PAD_Y + fm.height() + self.GAP, self.width() - 2 * self.PAD_X, self.height()), self.WRAP, self.description)
        p.restore()
        self._ring(p, r, self.RADIUS)
        p.end()


class IconButton(_Keyed, QAbstractButton):
    """A small round icon button (the notch's tabs, its gear and sound, a row's ×). lit draws it as the chosen tab. square: the window's
    rows' (Coucou 0.9.1's, MIT), on a faint rounded ground at rest too, so it reads as a button before the pointer finds it. The classic
    notch's header (the same): pill, a tab's capsule drawn (w, h) inside its button; bare, the pointer changes its colour only."""

    def __init__(self, icon_name: str, name: str, size: int = 28, lit: bool = False, parent=None, square: bool = False, pill=None,
                 bare: bool = False):
        super().__init__(parent)
        self.icon_name, self.lit, self.square, self.pill, self.bare = icon_name, lit, square, pill, bare
        self.faint = False  # a list row's: half there until its row is pointed at or the keyboard is on it (Home's history sets it)
        self.setAccessibleName(name)
        self.setToolTip(tip(name))
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._hover = Hover(self)

    def set_lit(self, lit: bool):
        if lit != self.lit:
            self.lit = lit
            self.update()

    def enterEvent(self, e):
        self._hover.go(True)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover.go(False)
        super().leaveEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if not self.isEnabled():
            p.setOpacity(0.45)
        elif self.faint and not self.hasFocus():
            p.setOpacity(0.55)
        if self.pill:
            r = QRectF(r.center().x() - self.pill[0] / 2, r.center().y() - self.pill[1] / 2, *self.pill)
        rad = 8 if self.square else r.height() / 2
        if self.lit or self.square or (self._hover.value and not self.bare):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#1d1f23" if self.pill else "#26292d") if self.lit else alpha("#ffffff", 0.07 * self._hover.value) if self.pill
                       else alpha("#ffffff", 0.06 + 0.06 * self._hover.value) if self.square else alpha("#26292d", self._hover.value * 0.8))
            p.drawRoundedRect(r, rad, rad)
        s = ICON_PX if self.pill or r.height() >= 24 else round(r.height() * 0.6)  # (one icon size in every row of buttons; smaller only in a
        rest = "#8e939c" if self.pill or self.bare else ICON                       # tiny one)
        paint_icon(p, self.icon_name, QRectF(round(r.center().x() - s / 2), round(r.center().y() - s / 2), s, s),
                   mix(rest, "#b0b5be" if self.pill and not self.lit else TEXT, max(self._hover.value, 1.0 if self.lit else 0.0)))
        self._ring(p, r, rad)
        p.end()


class UpButton(_Keyed, QAbstractButton):
    """The round white send button with its dark ↑ (the composer's, qtnotch.SendButton), for any box whose words are sent (the owner,
    2026-10-31: "in all the ui there should have the upward arrow"): beside a one-line field, Enter or a click sends."""

    def __init__(self, name: str = "Send", size: int = 28, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setAccessibleName(name)
        self.setToolTip(f"{name} (Enter)")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#f4f4f5" if self.isEnabled() else "#5a5b60"))
        p.save()
        give(p, self, r)
        p.drawEllipse(r)
        s = r.height() * 0.46
        paint_icon(p, "up", QRectF(r.center().x() - s / 2, r.center().y() - s / 2, s, s), "#111214", 2.6)
        p.restore()
        self._ring(p, r, r.height() / 2)
        p.end()


class Toggle(_Keyed, QAbstractButton):
    """The recording's switch: green with the knob right when on, grey with it left when off. A click, Space or Enter flips it;
    whoever owns it decides what that means (and puts it back with set_quiet when Core refuses)."""

    def __init__(self, name: str, on: bool = False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(on)
        self.setAccessibleName(name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedSize(TOGGLE[0] + 4, TOGGLE[1] + 4)
        self._pos = 1.0 if on else 0.0
        self._a = QVariantAnimation(self)
        self._a.setDuration(GLIDE_MS)
        self._a.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._a.valueChanged.connect(self._moved)
        self.toggled.connect(self._glide)

    def _glide(self, on):
        self._a.stop()
        if reduced_motion() or not self.isVisible():
            self._moved(1.0 if on else 0.0)
            return
        self._a.setStartValue(self._pos)
        self._a.setEndValue(1.0 if on else 0.0)
        self._a.start()

    def _moved(self, v):
        self._pos = float(v)
        self.update()

    def set_quiet(self, on: bool):
        """Show Core's value without it counting as the owner's click."""
        self.blockSignals(True)
        self.setChecked(bool(on))
        self.blockSignals(False)
        self._a.stop()
        self._moved(1.0 if on else 0.0)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            return
        super().keyPressEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = TOGGLE
        r = QRectF(2, 2, w, h)
        if not self.isEnabled():
            p.setOpacity(0.4)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(mix(OFF, GREEN, self._pos))
        p.drawRoundedRect(r, h / 2, h / 2)
        k = h - 4
        x = r.left() + 2 + (w - 4 - k) * self._pos
        p.setBrush(QColor(0, 0, 0, 70))
        p.drawEllipse(QRectF(x, r.top() + 2.6, k, k))
        p.setBrush(QColor(KNOB))
        p.drawEllipse(QRectF(x, r.top() + 2, k, k))
        self._ring(p, r, h / 2)
        p.end()


class Tick(_Keyed, QAbstractButton):
    """A tick box (a to-do's done): a rounded square, green with its check when ticked."""

    def __init__(self, name: str, on: bool = False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(on)
        self.setAccessibleName(name)
        self.setFixedSize(22, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def set_quiet(self, on: bool):
        self.blockSignals(True)
        self.setChecked(on)
        self.blockSignals(False)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        on = self.isChecked()
        p.setPen(QPen(QColor(GREEN if on else "#4a4f55"), 1.2))
        p.setBrush(QColor(GREEN if on else FIELD))
        p.drawRoundedRect(r, 4.5, 4.5)
        if on:
            paint_icon(p, "check", r.adjusted(2, 2, -2, -2), "#0b0b0c", 3.2)
        self._ring(p, r, 4.5)
        p.end()


class KeyChip(_Keyed, QAbstractButton):
    """A shortcut's keys in a soft key-cap (Coucou's). Off draws it dimmed; capturing draws it waiting for keys."""

    def __init__(self, keys: str, name: str, parent=None):
        super().__init__(parent)
        self.setText(keys)
        self.setAccessibleName(name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(26)
        self.off = False
        self.capturing = False
        self.failed = False  # Core or the OS refused it: drawn red

    def sizeHint(self):
        text = "Press keys…" if self.capturing else self.text()
        return QSize(max(34, math.ceil(QFontMetricsF(font(12.5, 600)).horizontalAdvance(text)) + 22), 26)

    def set_state(self, off=None, capturing=None, failed=None):
        if off is not None:
            self.off = off
        if capturing is not None:
            self.capturing = capturing
        if failed is not None:
            self.failed = failed
        self.updateGeometry()
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        edge = AMBER if self.capturing else RED if self.failed else None
        p.setPen(QPen(QColor(edge), 1) if edge else Qt.PenStyle.NoPen)
        p.setBrush(alpha("#ffffff", 0.04 if self.off else 0.08))
        p.drawRoundedRect(r, 7, 7)
        p.setFont(font(12.5, 600))
        p.setPen(QColor(AMBER if self.capturing else (TEXT_OFF if self.off else TEXT)))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, "Press keys…" if self.capturing else self.text())
        self._ring(p, r, 7)
        p.end()


class Chip(QLabel):
    """A small tag: PDF / Images (the drop zone's), a model, a provider (with its dot), or amber (Types "ă"). glass: the notch's, see-through,
    lighter under the pointer when it is one to click (its hand cursor). plan: the island header's (Coucou 0.9.1's plan pill, MIT), a button:
    a click, Enter or Space calls `clicked`."""
    clicked = None

    def __init__(self, text: str, tone: str = "plain", dot: str | None = None, parent=None, small: bool = False):
        super().__init__(text, parent)
        self.tone, self.dot_color, self.h = tone, dot, 19 if small else 22  # small: the recording's Types "ă" chip, 59 x 19
        self.setFont(font(10 if tone == "plan" else 11 if small or tone == "glass" else 12,
                          600 if tone in ("amber", "lit", "plan") else 500 if tone == "glass" else 400))
        if tone == "plan":
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(self.h)
        self.setAccessibleName(text)
        self._hover = Hover(self, 120)

    def mousePressEvent(self, e):
        if self.clicked and e.button() == Qt.MouseButton.LeftButton:
            return self.clicked()
        super().mousePressEvent(e)

    def keyPressEvent(self, e):
        if self.clicked and e.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            return self.clicked()
        super().keyPressEvent(e)

    def enterEvent(self, e):
        self._hover.go(self.tone in ("glass", "plan") and self.cursor().shape() == Qt.CursorShape.PointingHandCursor)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover.go(False)
        super().leaveEvent(e)

    def sizeHint(self):
        w = QFontMetricsF(self.font()).horizontalAdvance(self.text()) + (14 if self.h < 22 else 16 if self.tone == "plan" else 20) + (12 if self.dot_color else 0)
        return QSize(int(math.ceil(w)), self.h)

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        bg, fg, edge = {"amber": (AMBER_BG, AMBER, None), "lit": ("#2a1d1d", TEXT, "#7a3a40"),
                        "plain": ("#1f2226", "#c4c7cc", None), "dark": ("#1c1c20", TEXT_2, None),  # (dark: the recording's chips, no edge)
                        "glass": (alpha("#ffffff", 0.07 + 0.05 * self._hover.value), "#b9bdc4", None),  # (the notch's: Coucou 0.9.1's)
                        "plan": ("#0e0f11", TEXT_3, None)}[self.tone]
        if self.tone == "plan":  # (its colour at its edge, 14 %; under the pointer or the focus 55 %, its ground 18 % and its words in it too)
            k, c = 1.0 if self.hasFocus() else self._hover.value, self.dot_color
            bg, fg, edge = mix(bg, c, 0.18 * k), mix(fg, mix(c, "#ffffff", 0.3), k), alpha(c, 0.14 + 0.41 * k)
        if self.tone == "lit" and self.dot_color:  # the chosen one tinted in its own dot's colour (the recording's chosen provider)
            bg, edge = mix("#16181b", self.dot_color, 0.16).name(), mix("#16181b", self.dot_color, 0.55).name()
        p.setPen(QPen(QColor(edge), 1) if edge else Qt.PenStyle.NoPen)
        p.setBrush(QColor(bg))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        x = r.left() + (7 if self.h < 22 else 8 if self.tone == "plan" else 10)
        if self.dot_color:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(self.dot_color))
            p.drawEllipse(QPointF(x + 3, r.center().y()), 3, 3)
            x += 12
        p.setPen(QColor(fg))
        p.setFont(self.font())
        p.drawText(QRectF(x, r.top(), r.right() - x, r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())
        p.end()


class Dot(QWidget):
    """A status dot: green (works, checked), red (not set or failed), amber (waiting), grey (off / unknown)."""
    COLORS = {"ok": GREEN_TEXT, "bad": RED, "wait": AMBER, "off": "#6b6f75", "info": BLUE}

    def __init__(self, state: str = "off", size: int = 8, tip: str = "", parent=None):
        super().__init__(parent)
        self.state = state
        self.setFixedSize(size + 4, size + 4)
        self.setToolTip(tip)

    def set(self, state: str, tip: str | None = None):
        self.state = state if state in self.COLORS else state
        if tip is not None:
            self.setToolTip(tip)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self.COLORS.get(self.state, self.state)))
        s = self.width() - 4
        p.drawEllipse(QRectF(2, 2, s, s))
        p.end()


def label(text: str = "", px: float = 13, weight: int = 400, color: str = TEXT, wrap: bool = False, mono: bool = False,
          select: bool = False) -> QLabel:
    lb = QLabel(text)
    lb.setTextFormat(Qt.TextFormat.PlainText)  # (words from anywhere are never markup; the one who draws its own HTML says RichText)
    lb.setFont(font(px, weight, mono))
    lb.setStyleSheet(f"color: {color}; background: transparent;")
    lb.setWordWrap(wrap)
    if select:
        lb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return lb


class IconLabel(QWidget):
    """A word with a Lucide outline before it ("Done" with a check, "3.9k" with a star) where a typed sign (✓ ★ ↻) stood (2026-11-03: one
    icon family, no glyphs from the text font). `text()` is the word alone; the icon is drawn, never read out."""

    def __init__(self, icon_name: str | None = None, text: str = "", px: float = 13, weight: int = 600, color: str = TEXT, parent=None):
        super().__init__(parent)
        self.icon_name, self._text, self.px, self.weight, self.color = icon_name, text, px, weight, color
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._fit()

    def set(self, icon_name: str | None, text: str, color: str | None = None):
        self.icon_name, self._text = icon_name if text else None, str(text or "")
        if color:
            self.color = color
        self.setAccessibleName(self._text)
        self._fit()
        self.update()

    def setText(self, text: str):
        self.set(self.icon_name, text)

    def text(self) -> str:
        return self._text

    def _icon_px(self) -> int:
        return int(round(self.px * 1.15))

    def _fit(self):
        fm = QFontMetricsF(font(self.px, self.weight))
        s = self._icon_px()
        w = fm.horizontalAdvance(self._text) + (s + 4 if self.icon_name else 0) + 2
        self.setFixedSize(int(math.ceil(w)), int(math.ceil(max(fm.height(), s))) + 2)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        x, s = 1.0, self._icon_px()
        if self.icon_name:
            paint_icon(p, self.icon_name, QRectF(x, (self.height() - s) / 2, s, s), self.color)
            x += s + 4
        p.setPen(QColor(self.color))
        p.setFont(font(self.px, self.weight))
        p.drawText(QRectF(x, 0, self.width() - x, self.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._text)
        p.end()


def tip(text: str) -> str:
    """Words for a tooltip, shown as they are: Qt would read a tag in them as markup."""
    from PySide6.QtGui import Qt as Gui  # (its text half is there, not in QtCore's)
    return html.escape(text) if Gui.mightBeRichText(text) else text


class Elided(QLabel):
    """One line that ends in … when it doesn't fit (its whole text in the tooltip and for a screen reader)."""

    def __init__(self, text: str = "", px: float = 13, weight: int = 400, color: str = TEXT):
        super().__init__()
        self.setFont(font(px, weight))
        self.setStyleSheet(f"color: {color}; background: transparent;")
        self.setMinimumWidth(20)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self._full = self._tip = ""
        self.set(text)

    def set(self, text: str):
        self._full, self._tip = " ".join(str(text or "").split()), self.toolTip()
        self.setAccessibleName(self._full)
        self._fit()

    def resizeEvent(self, e):
        self._fit()
        super().resizeEvent(e)

    def _fit(self):
        cut = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, max(20, self.width()))
        super().setText(cut)
        if self.toolTip() == self._tip:  # (its page gave it none of its own)
            self._tip = tip(self._full) if cut != self._full or len(self._full) > 40 else ""
            self.setToolTip(self._tip)

    def sizeHint(self):
        return QSize(min(600, self.fontMetrics().horizontalAdvance(self._full) + 4), super().sizeHint().height())

    def minimumSizeHint(self):  # (QLabel's own keeps a wider minimum set for the words before: "Monday" then held 130 px and what is beside it was cut)
        return QSize(self.minimumWidth(), super().sizeHint().height())


def reveal(path: str) -> str | None:
    """Show a file or folder in this OS's file manager; None, or why it couldn't."""
    path = os.path.abspath(path)
    try:
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select," + path] if os.path.isfile(path) else ["explorer", path])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path] if os.path.isfile(path) else ["open", path])
        else:
            subprocess.Popen(["xdg-open", path if os.path.isdir(path) else os.path.dirname(path)])
        return None
    except OSError as e:
        return f"Couldn't open the folder: {e.strerror or e}"


def _section(text: str) -> QLabel:
    lb = QLabel(text.upper())
    lb.setFont(font(11, 700, spacing=1.3))
    lb.setStyleSheet(f"color: {TEXT_3}; background: transparent;")
    return lb


class Card(QFrame):
    """A charcoal card on a hairline. Rows go in with row() (a setting: words left, its control right, hairlines between) or
    field() (a label column and its control, the General page's form). out: its title stands over it in small capitals, as Page.section's
    (Coucou's pages), and comes and goes with it."""

    def __init__(self, title: str | None = None, words: str | None = None, dot: str | None = None, up: bool = False,
                 pad: int = 18, parent=None, out: bool = False):
        super().__init__(parent)
        self.up = up
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.body = None  # out: the part on the card's ground
        if out:
            whole, self.body = QVBoxLayout(self), QWidget()
            whole.setContentsMargins(0, 8, 0, 0)
            whole.setSpacing(18)
            over = QVBoxLayout()
            over.setContentsMargins(2, 0, 2, 0)
            over.setSpacing(6)
            whole.addLayout(over)
            whole.addWidget(self.body, 1)
        self.lay = QVBoxLayout(self.body or self)
        self.lay.setContentsMargins(pad, pad, pad, pad)
        self.lay.setSpacing(12)
        self._rows: list[QWidget] = []
        self.parts: list[tuple[QLabel, QWidget]] = []  # (a row's name, the row), for the window's search
        self.under = ""  # an untitled card's name: the small capitals over it (Page.add)
        self.title_label = self.words_label = self.title_dot = None
        if title:
            head = QHBoxLayout()
            head.setSpacing(8)
            if dot:
                self.title_dot = Dot(dot, 8)
                head.addWidget(self.title_dot)
            if out:  # (capitals by the font: its text stays as written)
                self.title_label = _section("")
                f = self.title_label.font()
                f.setCapitalization(QFont.Capitalization.AllUppercase)
                self.title_label.setFont(f)
                self.title_label.setText(title)
            else:
                self.title_label = label(title, 13.5, 700)
            head.addWidget(self.title_label)
            head.addStretch(1)
            self.head = head
            (over if out else self.lay).addLayout(head)
        if words:
            self.words_label = label(words, 12, 400, TEXT_HINT if out else TEXT_2, wrap=True)
            (over if out else self.lay).addWidget(self.words_label)

    def row(self, title: str, control: QWidget | None = None, words: str | None = None, extra: QWidget | None = None) -> QWidget:
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(14)
        left = QVBoxLayout()
        left.setSpacing(3)
        left.addStretch(1)  # (title and hint together in the row's middle, beside a taller control too)
        t = label(title, 13.5, 600, wrap=True)
        left.addWidget(t)
        hint = label(words or "", 12, 400, TEXT_HINT, wrap=True)
        hint.setVisible(bool(words))
        left.addWidget(hint)
        left.addStretch(1)
        h.addLayout(left, 1)
        if extra is not None:
            h.addWidget(extra, 0, Qt.AlignmentFlag.AlignVCenter)
        if control is not None:
            if isinstance(control, Dropdown):
                control.setFixedHeight(26)  # (a row's pill, as low as its segmented choice; 32 beside a text field)
            h.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        row.setMinimumHeight(ROW_H)
        if self._rows:  # the hairline and its row as one, as far from the row over it as from its own (Coucou's divider: the card's gap on both sides)
            box = QWidget()
            bl = QVBoxLayout(box)
            bl.setContentsMargins(0, 0, 0, 0)
            bl.setSpacing(self.lay.spacing())
            bl.addWidget(_Hairline())
            bl.addWidget(row)
            row.box = box
            self.lay.addWidget(box)
        else:
            self.lay.addWidget(row)
        self._rows.append(row)
        self.parts.append((t, row))
        row.title, row.hint = t, hint
        return row

    def field(self, name: str, control: QWidget, words: str | None = None, width: int = 132) -> QWidget:
        # (the label column: the recording's controls start 144 after it)
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 2, 0, 2)
        h.setSpacing(12)
        lb = label(name, 13, 400, TEXT_2)
        lb.setFixedWidth(width)
        h.addWidget(lb, 0, Qt.AlignmentFlag.AlignVCenter)
        h.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        if words:
            h.addWidget(label(words, 12, 400, TEXT_2, wrap=True), 1)
        else:
            h.addStretch(1)
        self.lay.addWidget(row)
        self.parts.append((lb, row))
        return row

    def paintEvent(self, _e):
        if self.body and self.body.isHidden():  # (nothing in it now: no empty slab)
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.body.geometry() if self.body else self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(EDGE), 1))
        p.setBrush(QColor(CARD_UP if self.up else CARD))
        p.drawRoundedRect(r, RADIUS_CARD, RADIUS_CARD)
        p.end()


class Glow(QWidget):
    """The orange light round what a search found (the reference app's, MIT): in after .25 s, out from 1.9 s. Laid over it, through it goes every
    click, and it leaves by itself, or with its page."""
    MS = 2500

    def __init__(self, over: QWidget):
        super().__init__(over)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.still, self.value = reduced_motion(), 0.0
        self._a = QVariantAnimation(self)
        self._a.setDuration(self.MS)
        self._a.setStartValue(0.0)
        self._a.setEndValue(0.0)
        for at, v in ((0.1, 0.0), (0.2, 1.0), (0.76, 1.0)):
            self._a.setKeyValueAt(at, v)
        self._a.valueChanged.connect(self._step)
        self._a.finished.connect(self.deleteLater)
        self.setGeometry(over.rect())
        self.raise_()
        self.show()
        self._a.start()

    def _step(self, v):
        self.value = 1.0 if self.still else float(v)
        if self.geometry() != self.parentWidget().rect():
            self.setGeometry(self.parentWidget().rect())
        if not self.still:
            self.update()

    def hideEvent(self, e):
        if not e.spontaneous():
            self._a.stop()
            self.deleteLater()
        super().hideEvent(e)

    def paintEvent(self, _e):
        p, host = QPainter(self), self.parentWidget()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(1.0 if self.still else self.value)
        body = getattr(host, "body", None)  # (a card whose title stands over it: the light goes round its ground)
        r = QRectF(body.geometry() if body else self.rect())
        rad = RADIUS_CARD if isinstance(host, (Card, GlowCard)) else 9
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(alpha(ORANGE, 0.22), 6))
        p.drawRoundedRect(r.adjusted(5, 5, -5, -5), max(2, rad - 5), max(2, rad - 5))
        p.setPen(QPen(QColor(ORANGE), 2))
        p.drawRoundedRect(r.adjusted(1, 1, -1, -1), rad, rad)
        p.end()


class _Hairline(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(1)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(DIVIDER))
        p.end()


class Segmented(_Keyed, QWidget):
    """Bottom / Left / Right, Week / Month / All: one choice of a few, the chosen one lit. changed(value) when the owner picks."""
    changed = Signal(str)
    PX, WEIGHT, GAP = 12.5, 500, 2  # its words; the room round and between its parts

    def __init__(self, options: list[tuple[str, str]], value: str, name: str, parent=None):
        super().__init__(parent)
        self.options, self.value, self._over = options, value, -1  # _over: the part under the pointer
        self.setAccessibleName(name)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.setFixedHeight(30)
        f = QFontMetricsF(font(self.PX, self.WEIGHT))
        self._widths = [f.horizontalAdvance(t) + 28 for _v, t in options]
        self.setFixedWidth(int(math.ceil(sum(self._widths))) + self.GAP * (len(options) + 1))

    def squeeze(self, pad=12):
        """It may give up room in a small window: each part's 28 px round its words, down to `pad`."""
        self.setMinimumWidth(self.maximumWidth() - (28 - pad) * len(self.options))

    def _parts(self):
        """Each part's left edge and width."""
        x, less = float(self.GAP), (self.maximumWidth() - self.width()) / len(self.options)
        for w in self._widths:
            yield x, w - less
            x += w - less + self.GAP

    def _hit(self, x) -> int:
        return next((i for i, (left, w) in enumerate(self._parts()) if left <= x < left + w), -1)

    def mouseMoveEvent(self, e):
        i = self._hit(e.position().x())
        if i != self._over:
            self._over = i
            self.update()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        self._over = -1
        self.update()
        super().leaveEvent(e)

    def set_value(self, value: str):
        if value != self.value:
            self.value = value
            self.update()

    def _pick(self, i: int):
        v = self.options[i][0]
        if v != self.value:
            self.value = v
            self.update()
            self.changed.emit(v)

    def mousePressEvent(self, e):
        i = self._hit(e.position().x())
        if i >= 0:
            self._pick(i)

    def keyPressEvent(self, e):
        i = [v for v, _t in self.options].index(self.value) if self.value in [v for v, _t in self.options] else 0
        if e.key() in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            self._pick(max(0, i - 1))
        elif e.key() in (Qt.Key.Key_Right, Qt.Key.Key_Down):
            self._pick(min(len(self.options) - 1, i + 1))
        else:
            super().keyPressEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(SEG))
        p.drawRoundedRect(r, 9, 9)
        p.setFont(font(self.PX, self.WEIGHT))
        for i, ((v, t), (x, w)) in enumerate(zip(self.options, self._parts())):
            seg = QRectF(x, self.GAP, w, self.height() - 2 * self.GAP)
            if v == self.value:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(SEG_ON))
                p.drawRoundedRect(seg, 7, 7)
            p.setPen(QColor(TEXT if v == self.value or i == self._over else TEXT_NAV))
            p.drawText(seg, Qt.AlignmentFlag.AlignCenter, t)
        self._ring(p, r, 9)
        p.end()


def field(placeholder: str = "", name: str | None = None, secret: bool = False, width: int | None = None) -> QLineEdit:
    """A text field (Qt's own, in the style sheet's colours). secret hides what is typed; a saved secret is never put back in it."""
    f = QLineEdit()
    f.setPlaceholderText(placeholder)
    f.setAccessibleName(name or placeholder)
    f.setFixedHeight(32)  # (as tall as a button and a dropdown beside it)
    if secret:
        f.setEchoMode(QLineEdit.EchoMode.Password)
    if width:
        f.setFixedWidth(width)
    return f


class Dropdown(QComboBox):
    """Qt's own dropdown as a lighter pill with a chevron up and one down at its right (Coucou's; a style sheet draws none without an image
    file)."""

    def sizeHint(self):  # Qt's fits its longest choice to the pixel, and the label is drawn 1 px in on each side: "Each turn its o…" (2026-12-24)
        return super().sizeHint() + QSize(2, 0)

    def paintEvent(self, _e):
        p, o = QStylePainter(self), QStyleOptionComboBox()
        self.initStyleOption(o)
        p.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, o)
        if self.currentIndex() < 0 and self.placeholderText():  # (as Qt's own does)
            o.palette.setBrush(QPalette.ColorRole.ButtonText, o.palette.placeholderText())
            o.currentText = self.placeholderText()
        room = self.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, o, QStyle.SubControl.SC_ComboBoxEditField, self).width()
        o.currentText = self.fontMetrics().elidedText(o.currentText, Qt.TextElideMode.ElideRight, room - 1)  # (a style sheet's cuts a letter in two)
        p.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, o)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for name, dy in (("chevron_up", -8.5), ("down", -1.5)):
            paint_icon(p, name, QRectF(self.width() - 21, self.height() / 2 + dy, 10, 10), TEXT if self.isEnabled() else TEXT_OFF, 3.0)
        p.end()


def dropdown(options: list[tuple[str, str]], value: str | None, name: str, width: int | None = None) -> QComboBox:
    """A dropdown (Qt's own): options are (value, words); value() is currentData()."""
    c = Dropdown()
    c.setAccessibleName(name)
    for v, t in options:
        c.addItem(t, v)
    if value is not None:
        i = c.findData(value)
        if i >= 0:
            c.setCurrentIndex(i)
    c.setFixedHeight(32)
    if width:
        c.setFixedWidth(width)
    else:  # as wide as its longest choice, also when Core fills it later (the recording's compact "Right Ctrl ⌄")
        c.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        c.setMinimumWidth(DROPDOWN_W[0])
        c.setMaximumWidth(DROPDOWN_W[1])
    c.setCursor(Qt.CursorShape.PointingHandCursor)
    return c


def slider(value: int, name: str, width: int = 176) -> QSlider:
    s = QSlider(Qt.Orientation.Horizontal)
    s.setRange(0, 100)
    s.setValue(value)
    s.setAccessibleName(name)
    s.setFixedWidth(width)
    s.setCursor(Qt.CursorShape.PointingHandCursor)
    return s


class Notice(QFrame):
    """A line set apart: amber (something to know before it works), red (it failed: what and how to recover), green (done)."""
    TONES = {"amber": ("#1af7b32b", "#38f7b32b", "#f5d28a"), "red": ("#24f4505e", None, "#ff8d97"), "green": ("#1f22c55e", None, "#86efac"),
             "plain": ("#0dffffff", EDGE, TEXT_2)}  # ground (see-through: a card's or the panel's under it), edge, words

    def __init__(self, text: str = "", tone: str = "amber", parent=None):
        super().__init__(parent)
        self.tone = tone
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        self.text_label = label(text, 12.5, 400, self.TONES[tone][2], wrap=True, select=True)
        lay.addWidget(self.text_label)
        self.setVisible(bool(text))

    def say(self, text: str, tone: str | None = None):
        if tone:
            self.tone = tone
            self.text_label.setStyleSheet(f"color: {self.TONES[tone][2]}; background: transparent;")
        self.text_label.setText(text)
        self.setVisible(bool(text))
        self.update()

    def paintEvent(self, _e):
        bg, edge, _fg = self.TONES[self.tone]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(edge), 1) if edge else Qt.PenStyle.NoPen)
        p.setBrush(QColor(bg))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)
        p.end()


class Empty(QWidget):
    """An honest empty state: Monday's pet asleep and what will show here, and how to make it."""

    def __init__(self, text: str, mood: str = "sleepy", parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 24, 0, 24)
        lay.setSpacing(10)
        self.pet = Pet(64, pal("white", idle="breathe"), mood=mood, live=True, name="Monday, resting", ms=66)
        self.pet.decor = True
        lay.addWidget(self.pet, 0, Qt.AlignmentFlag.AlignHCenter)
        self.text_label = label(text, 13.5, 400, TEXT_2, wrap=True)
        self.text_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self.text_label)

    def say(self, text: str, mood: str = "sleepy"):
        self.text_label.setText(text)
        self.pet.mood(mood)


class Backdrop:
    """The ground of a banner or a glowing card (Coucou 0.9.1's, MIT): near-black, its colour faint from the top right corner and glowing
    round a point just above it, small particles drifting up, some white and the rest in that colour. The ground and the glow are pictures,
    drawn once per size (the glow breathes by its opacity); `step` moves the rest, and whoever owns one calls it only while it shows and may
    move. One never stepped is the same still picture every time (its seed)."""
    PUSH, NEAR = 140.0, 200.0  # the pointer pushes particles away this close to it, and brightens them this close

    def __init__(self, tint, seed: int, radius: float, edge: float = 0.16, stars: float = 1.0):
        self.tint, self.seed, self.radius, self.edge, self.stars = QColor(tint), seed, radius, edge, stars
        self.w = self.h = self.ratio = 0
        self.t, self.pointer, self.pull = 0.0, None, 0.0  # its clock; the pointer over it (x, y) or None, and how far it is felt (0..1)
        self.goal = self.voice = 0.0  # how loud the owner is now (0..1, measured: Hero.heard), and how far it is drawn
        self.motes: list[list] = []

    def fit(self, size: QSize, ratio: float):
        """The two pictures and the particles, for this size."""
        if (size.width(), size.height(), ratio) == (self.w, self.h, self.ratio):
            return
        w, h = self.w, self.h = size.width(), size.height()
        self.ratio = ratio
        r = QRectF(0, 0, w, h).adjusted(0.5, 0.5, -0.5, -0.5)
        self.shape = QPainterPath()
        self.shape.addRoundedRect(r, self.radius, self.radius)
        line = QLinearGradient(QPointF(w, 0), QPointF(w * 0.35, h))
        line.setColorAt(0.0, alpha(self.tint, 0.10))
        line.setColorAt(1.0, alpha(self.tint, 0.0))
        light = QRadialGradient(QPointF(w * 0.92, -h * 0.15), max(w, h) * 0.55)
        self.glow_x = max(0, int(w * 0.92 - max(w, h) * 0.55)) // 8 * 8  # (nothing of it left of here: a smaller picture to blend each frame; a whole pixel at 125 % too)
        for at, a in ((0.0, 0.30), (0.5, 0.08), (1.0, 0.0)):
            light.setColorAt(at, alpha(self.tint, a))
        pics = []
        for x0, fills in ((0, (QColor("#020203"), line)), (self.glow_x, (light,))):
            pix = QPixmap(math.ceil((w - x0) * ratio), math.ceil(h * ratio))
            pix.setDevicePixelRatio(ratio)
            pix.fill(Qt.GlobalColor.transparent)
            p = QPainter(pix)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.translate(-x0, 0)
            for f in fills:
                p.fillPath(self.shape, QBrush(f))
            if not pics:
                p.setPen(QPen(alpha(self.tint, self.edge), 1))
                p.drawPath(self.shape)
            p.end()
            pics.append(pix)
        self.ground, self.glow = pics
        rnd = random.Random(self.seed)
        self.motes = [[rnd.uniform(0, w), rnd.uniform(0, h), rnd.uniform(-3, 3), rnd.uniform(-8, -2), rnd.uniform(0.5, 1.9), rnd.uniform(0.35, 1.0),
                       rnd.uniform(0, 6.28), QColor("#ffffff") if rnd.random() < 0.35 else QColor(self.tint)]  # x, y, their speeds, radius, depth, phase, colour
                      for _ in range(round(min(90, max(24, w * h / 2600))))]

    def step(self, dt: float):
        self.t += dt
        self.pull += ((1.0 if self.pointer else 0.0) - self.pull) * min(1.0, dt * 4)
        self.voice += (self.goal - self.voice) * min(1.0, dt * (14 if self.goal > self.voice else 4))
        if self.voice < 0.001:
            self.voice = 0.0
        for m in self.motes:
            m[0] += m[2] * m[5] * dt
            m[1] += m[3] * m[5] * dt * (1 + 5 * self.voice)
            if self.pointer and self.pull > 0.01:
                dx, dy = m[0] - self.pointer[0], m[1] - self.pointer[1]
                d = math.hypot(dx, dy)
                if 0.1 < d < self.PUSH:
                    k = (1 - d / self.PUSH) * 90 * self.pull * dt / d
                    m[0] += dx * k
                    m[1] += dy * k
            m[0] = self.w + 4 if m[0] < -4 else -4 if m[0] > self.w + 4 else m[0]
            m[1] = self.h + 4 if m[1] < -4 else -4 if m[1] > self.h + 4 else m[1]

    def paint(self, p: QPainter, size: QSize, ratio: float):
        self.fit(size, ratio)
        p.save()
        p.drawPixmap(0, 0, self.ground)
        light = 0.85 + 0.15 * math.sin(self.t * 0.9) + 0.55 * self.voice
        p.setOpacity(min(1.0, light))
        p.drawPixmap(self.glow_x, 0, self.glow)
        if light > 1:  # (brighter than its picture: the rest of it once more)
            p.setOpacity(min(1.0, light - 1))
            p.drawPixmap(self.glow_x, 0, self.glow)
        p.setOpacity(self.stars)
        p.setClipPath(self.shape)
        p.setPen(Qt.PenStyle.NoPen)
        for x, y, _vx, _vy, r, depth, phase, color in self.motes:
            a = (0.22 + 0.5 * (0.5 + 0.5 * math.sin(self.t * (1.2 + depth) + phase))) * depth
            if self.voice:
                a, r = min(1.0, a + 0.35 * self.voice), r * (1 + 0.6 * self.voice)
            if self.pointer and self.pull > 0.01:
                near = max(0.0, 1 - math.hypot(x - self.pointer[0], y - self.pointer[1]) / self.NEAR) * self.pull
                a, r = min(1.0, a + near * 0.6), r * (1 + near * 0.8)
            if r > 1.1:  # (a larger one has a faint halo)
                color.setAlphaF(a * 0.12)
                p.setBrush(color)
                p.drawEllipse(QPointF(x, y), r * 2.6, r * 2.6)
            color.setAlphaF(a)
            p.setBrush(color)
            p.drawEllipse(QPointF(x, y), r, r)
        p.restore()


class GlowCard(QFrame):
    """A card on the banner's ground (Home's: the recording's "Dictate anywhere" and "The Notetaker" glow warm with stars). Still.
    ponytail: the banner above it moves; step its Backdrop on a timer if the cards should too."""

    def __init__(self, tint: str = "warm", pad: int = 22, parent=None):
        super().__init__(parent)
        self.tint, self._bg = TINTS.get(tint, tint), None
        self.title_label, self.parts, self.under = None, [], ""  # (as a Card's, for the window's search: the page that makes one fills them)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(pad, pad - 2, pad, pad - 2)
        self.lay.setSpacing(6)

    def paintEvent(self, _e):
        if self._bg is None:
            self._bg = Backdrop(self.tint, self.width() * 7 + self.height(), RADIUS_CARD, 0.18, 0.5)  # (its stars fainter: small words stand on them)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._bg.paint(p, self.size(), self.devicePixelRatioF())
        p.end()


class Hero(QWidget):
    """A page's banner: its title and words on black, its colour glowing in the corner over drifting particles (Backdrop), and Monday's
    pals on its floor: they walk a little, rest, look at the pointer while it is over the banner and jump when clicked (Coucou 0.9.1's
    motion, MIT; Monday's own pals). It moves only while it shows, its window is in front, motion is allowed and the owner's pet isn't set
    to Still (PAL_MOTION). compact: the short banner, every page's but Home's (2026-12-23): its action beside the title, taller only for words of two lines."""
    ZONE, EDGE, FLOOR = 340, 18, 8    # the pals' strip, its distance from the right edge, their floor from the bottom
    SIZES, STARTS = (66, 52, 44), ((), (0.5,), (0.25, 0.8), (0.2, 0.65, 0.95))  # one to three pals' boxes and places; more: all the last size, spread
    SMALL = (38, 32, 28)  # their boxes in the short banner
    WALK, REST, NEXT = 28.0, (1.5, 5.0), (4.0, 10.0)  # px a second; s between two walks, and between the things one does by itself
    JUMP, HOP, STEP, GRAVITY = 260.0, 200.0, 70.0, 900.0  # upwards, px a second: a clicked pal's, one hopping by itself, a walk's little bounces

    def __init__(self, title: str, words: str, tint: str = "warm", pals=("white", "orange", "pink"), action: QWidget | None = None,
                 seed: int | None = None, parent=None, compact: bool = True):
        super().__init__(parent)
        self.setFixedHeight(HERO_SMALL_H if compact else HERO_H)
        self.setMinimumWidth(480)
        self.setMouseTracking(True)
        self._seed, self.zone, self.compact = seed if seed is not None else sum(map(ord, title)), 280 if compact else self.ZONE, compact
        self.ground = Backdrop(TINTS.get(tint, tint), self._seed, RADIUS_HERO)
        self.title_label = label(title, 30, 700)
        self.title_label.setFont(font(24 if compact else 30, 700, spacing=-0.6))
        self.words_label = label(words, 14, 400, "#b7bbc2", wrap=True)
        if not compact:  # (Coucou's 420 left one word alone on a second line on three pages; with an action under them they keep to two lines)
            self.words_label.setMaximumWidth(460 if action is None else 620)
        self.title_label.setAccessibleName(title)
        for w in (self.title_label, self.words_label):  # (the pointer over them is over the banner)
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay = QVBoxLayout(self)
        pad = 16 if compact else 26
        lay.setContentsMargins(pad, pad - 3, pad, pad)  # (3 less: a line of Segoe UI stands taller than Coucou's 1.1)
        lay.setSpacing(0)
        self.action_row = QHBoxLayout()
        if action is not None:
            self.action_row.addWidget(action)
        head = QHBoxLayout()
        head.addWidget(self.title_label)
        head.addStretch(1)
        lay.addLayout(head)
        lay.addSpacing(5)
        lay.addWidget(self.words_label)
        lay.addStretch(1)
        if compact:
            head.addLayout(self.action_row)
        else:
            self.action_row.addStretch(1)
            lay.addLayout(self.action_row)
        self.pals: list[dict] = []
        self.heard = None  # () -> how loud the owner is now, 0..1 as Windows' own meter says, or None: Home's banner answers their voice
        self.set_pals(pals)
        self._t = QTimer(self)
        self._t.setInterval(int(1000 / PAL_FPS))
        self._t.timeout.connect(self._step)
        self._last = time.monotonic()

    def set_pals(self, pals):
        """The pals on the floor: colours (PALS names or #hex). A page whose pals stand for real things (an agent each, an integration
        each) sets them from Core; the same ones stay where they are."""
        colours = [QColor(PALS.get(c, c)).name().upper() for c in list(pals)[:6]]
        if colours == [p["color"] for p in self.pals]:
            return
        old, n, sizes = {p["color"]: p for p in self.pals}, len(colours), self.SMALL if self.compact else self.SIZES
        rnd = random.Random(self._seed + n)
        out = []
        for i, color in enumerate(colours):
            p_ = old.pop(color, None)
            if p_ is None:  # (one that was there keeps its own blink)
                p_ = {"color": color, "art": pal(color, idle="bob", intensity=0.8), "dir": 1.0, "next": rnd.uniform(2.0, 6.0), "up": 0.0, "v": 0.0}
                p_["art"].blink_at = time.monotonic() + rnd.uniform(0.5, 4.0)
            p_.update(size=sizes[i] if n <= 3 else sizes[-1], x=self.STARTS[n][i] if n <= 3 else 0.05 + 0.95 * i / (n - 1),
                      to=None, rest=rnd.uniform(*self.REST))  # x: 0..1 of what the strip leaves it
            out.append(p_)
        self.pals = out
        self.update()

    def _allowed(self) -> bool:
        return PAL_MOTION and not reduced_motion()

    def _moving(self) -> bool:
        return self._allowed() and self.isVisible() and self.window().isActiveWindow()

    def _go(self):
        self._last = time.monotonic()
        if self._moving():
            self._t.start()

    def event(self, e):
        if e.type() == QEvent.Type.WindowActivate:  # (behind another window it stands still, as it is: _step stops)
            self._go()
        elif e.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest) and not self.compact:  # (the pals' strip ends before the banner's buttons)
            self.zone = max(120, min(self.ZONE, self.width() - self.EDGE - 38 - self.action_row.sizeHint().width()))
        elif e.type() == QEvent.Type.LayoutRequest:  # (its words changed)
            self._fit()
        return super().event(e)

    def showEvent(self, e):
        self._go()
        super().showEvent(e)

    def _quiet(self):
        """It stands still now: the voice is not felt, and nothing of it stays drawn."""
        self._t.stop()
        self.ground.goal = self.ground.voice = 0.0
        self.update()

    def hideEvent(self, e):
        self._quiet()
        super().hideEvent(e)

    def resizeEvent(self, e):
        """The short banner's words end before its pals, which stand beside them; too narrow for both, the words have it alone."""
        if self.compact:
            self.words_label.setContentsMargins(0, 0, self.zone if self._room() else 0, 0)
            self._fit()
        super().resizeEvent(e)

    def _fit(self):
        """The short banner as tall as its words need: one line stands in HERO_SMALL_H."""
        room = max(80, self.width() - 32 - (self.zone if self._room() else 0))
        words = self.words_label.fontMetrics().boundingRect(0, 0, room, 999, int(Qt.TextFlag.TextWordWrap), self.words_label.text()).height()
        tall = max(HERO_SMALL_H, 57 + words + 12)  # (57: the title and what stands over and under it)
        if tall != self.height():
            self.setFixedHeight(tall)

    def _room(self) -> bool:
        return not self.compact or self.width() >= 800

    def _middle(self, p_) -> float:
        return self.width() - self.EDGE - self.zone + p_["size"] / 2 + p_["x"] * (self.zone - p_["size"])

    def mouseMoveEvent(self, e):
        self.ground.pointer = (e.position().x(), e.position().y())
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        self.ground.pointer = None
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        for p_ in self.pals if self._moving() and self._room() else ():
            s = p_["size"]
            if abs(e.position().x() - self._middle(p_)) < s * 0.4 and e.position().y() > self.height() - self.FLOOR - s * 0.8 - p_["up"]:
                p_["art"].poke()
                p_["v"] = self.JUMP
                return
        super().mousePressEvent(e)

    def _step(self):
        if not self._moving():
            return self._quiet()
        if rests(self._t, self, int(1000 / PAL_FPS)):
            return
        self.ground.goal = min(1.0, max(0.0, self.heard() or 0.0)) if self.heard else 0.0
        now = time.monotonic()
        dt, self._last = min(0.1, now - self._last), now
        self._move(dt)
        self.update()

    def _move(self, dt: float):
        """One frame: the particles drift, each pal walks, hops or rests and looks where it goes, or at the pointer."""
        self.ground.step(dt)
        for p_ in self.pals:
            if p_["to"] is None:
                p_["rest"] -= dt
                if p_["rest"] <= 0:
                    p_["to"] = random.random()
            else:
                gap, step = p_["to"] - p_["x"], self.WALK * dt / (self.zone - p_["size"])
                if abs(gap) <= step:
                    p_.update(x=p_["to"], to=None, rest=random.uniform(*self.REST))
                else:
                    p_["x"] += math.copysign(step, gap)
                    p_["dir"] = math.copysign(1.0, gap)
                    if not p_["up"] and not p_["v"]:
                        p_["v"] = self.STEP
            p_["next"] -= dt
            if p_["next"] <= 0:
                p_["next"], roll = random.uniform(*self.NEXT), random.random()
                if roll < 0.35:
                    p_["v"] = self.HOP
                elif roll < 0.75:
                    p_["art"].reaction, p_["art"].react_at = random.choice(("wave", "bounce")), self._last
            if p_["v"] or p_["up"]:
                p_["v"] -= self.GRAVITY * dt
                p_["up"] = max(0.0, p_["up"] + p_["v"] * dt)
                if not p_["up"]:
                    p_["v"] = 0.0
            if self.ground.pointer:
                p_["art"].look_at(self.ground.pointer[0] - self._middle(p_), self.ground.pointer[1] - self.height() + self.FLOOR + p_["size"] * 0.4)
            else:
                p_["art"].look = (p_["dir"] * 1.3, 0.18 + 0.18 * math.sin(self.ground.t + p_["size"]))  # (half way, where it last walked)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.ground.paint(p, self.size(), self.devicePixelRatioF())
        moves, floor = self._allowed(), self.height() - self.FLOOR
        for p_ in sorted(self.pals if self._room() else (), key=lambda q: q["size"]):  # (the small ones behind)
            s, x = p_["size"], self._middle(p_)
            lift = p_["up"]
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, int(255 * 0.35 * (1 - min(1.0, lift / 60)))))
            p.drawEllipse(QPointF(x, floor - 1), s * 0.3, s * 0.05)
            p_["art"].motion = moves
            p_["art"].draw(p, QRectF(x - s / 2, floor - s * 0.84 - lift, s, s), self._last if moves else 1.0, "idle")  # (its feet: .84 of its box)
        p.end()


class Page(QWidget):
    """One page of the window: its banner, then its cards, scrolled by the window."""

    def __init__(self, hero: Hero | None = None, parent=None):
        super().__init__(parent)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 24)
        self.lay.setSpacing(18)
        self.hero, self.head_text = hero, ""
        if hero is not None:
            self.lay.addWidget(hero)

    def add(self, w: QWidget, stretch: int = 0) -> QWidget:
        if isinstance(w, (Card, GlowCard)):
            w.under = self.head_text
        self.lay.addWidget(w, stretch)
        return w

    def section(self, text: str, right: QWidget | None = None, words: str = ""):
        """The small capitals over a card (Coucou's: outside it), what the card is about under them."""
        self.head_text = text
        box, row = QVBoxLayout(), QHBoxLayout()
        box.setContentsMargins(2, 8, 2, 0)
        box.setSpacing(6)
        row.addWidget(_section(text))
        row.addStretch(1)
        if right is not None:
            row.addWidget(right)
        box.addLayout(row)
        if words:
            box.addWidget(label(words, 12, 400, TEXT_HINT, wrap=True))
        self.lay.addLayout(box)


def confirm(parent: QWidget | None, title: str, text: str, action: str = "OK", danger: bool = False) -> bool:
    """Ask before something that can't be undone (Monday's own confirm: Cancel is the default)."""
    return confirm_dialog(parent, title, text, action, danger).exec() == QDialog.DialogCode.Accepted


def confirm_dialog(parent: QWidget | None, title: str, text: str, action: str = "OK", danger: bool = False) -> QDialog:
    """confirm's question, made and placed: asked from a window that stays over the others (the notch's Quit Monday?), it stays over them
    too and opens just under that window's edge; it opened under the notch, hidden by it (the owner, 2026-10-26)."""
    d = QDialog(parent)
    d.setWindowTitle(title)
    d.setModal(True)
    d.setMinimumWidth(380)
    d.setStyleSheet(f"QDialog {{ background: {CARD}; }}")
    lay = QVBoxLayout(d)
    lay.setContentsMargins(22, 20, 22, 18)
    lay.setSpacing(10)
    lay.addWidget(label(title, 15, 700))
    lay.addWidget(label(text, 13, 400, TEXT_2, wrap=True))
    row = QHBoxLayout()
    row.addStretch(1)
    no = Button("Cancel", "secondary")
    yes = Button(action, "danger" if danger else "primary")
    no.clicked.connect(d.reject)
    yes.clicked.connect(d.accept)
    row.addWidget(no)
    row.addWidget(yes)
    lay.addLayout(row)
    no.setFocus()
    host = parent.window() if parent is not None else None
    if host is not None and host.windowFlags() & Qt.WindowType.WindowStaysOnTopHint:
        d.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        d.adjustSize()
        g, scr = host.frameGeometry(), (host.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        d.move(max(scr.left(), min(g.center().x() - d.width() // 2, scr.right() - d.width())), min(g.bottom() + 12, scr.bottom() - d.height()))
    return d


# -- the application -------------------------------------------------------------------------------------------------------
STYLE = f"""
QToolTip {{ background: #000000; color: #ffffff; border: 1px solid #242424; padding: 1px 5px; border-radius: 6px; font-size: 12.5px; font-weight: 500; }}
QPlainTextEdit, QTextEdit {{ background: {FIELD}; color: {TEXT}; border: 1px solid {FIELD_EDGE}; border-radius: 9px;
    padding: 5px 10px; selection-background-color: {ORANGE}; selection-color: {ON_ORANGE}; }}
QLineEdit {{ background: {INPUT}; color: {TEXT}; border: 1px solid {FIELD_EDGE}; border-radius: 9px;
    padding: 3px 10px; selection-background-color: {ORANGE}; selection-color: {ON_ORANGE}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus {{ border: 1px solid rgba(251, 146, 60, 153); }}
QLineEdit:disabled {{ color: {TEXT_OFF}; }}
QComboBox {{ background: {PILL}; color: {TEXT}; border: 1px solid {PILL}; border-radius: 7px; padding: 3px 3px 3px 11px; }}
QComboBox:hover {{ background: {PILL_HOVER}; border-color: {PILL_HOVER}; }}
QComboBox:disabled {{ background: {BUTTON}; border-color: {BUTTON}; color: {TEXT_OFF}; }}
QComboBox:focus {{ border-color: rgba(251, 146, 60, 153); }}
QComboBox::drop-down {{ border: none; width: 26px; }}
QComboBox QAbstractItemView {{ background: #171a1d; color: {TEXT}; border: 1px solid {FIELD_EDGE}; outline: 0; padding: 4px;
    selection-background-color: #2b2f34; selection-color: {TEXT}; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 4px 0; }}
QScrollBar::handle:vertical {{ background: rgba(255, 255, 255, 41); margin: 0 3px; border-radius: 2px; min-height: 36px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0 4px; }}
QScrollBar::handle:horizontal {{ background: rgba(255, 255, 255, 41); margin: 3px 0; border-radius: 2px; min-width: 36px; }}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{ background: rgba(255, 255, 255, 77); }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QMenu {{ background: #15181b; color: {TEXT}; border: 1px solid {FIELD_EDGE}; padding: 4px; border-radius: 8px; }}
QMenu::item {{ padding: 6px 18px 6px 12px; border-radius: 6px; }}
QMenu::item:selected {{ background: {BUTTON}; }}
QMenu::item:disabled {{ color: {TEXT_OFF}; }}
QMenu::separator {{ height: 1px; background: {DIVIDER}; margin: 4px 6px; }}
QSlider::groove:horizontal {{ height: 4px; background: #3a3d41; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: #d9dadc; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: #ffffff; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
"""


def palette() -> QPalette:
    pal = QPalette()
    for role, c in ((QPalette.ColorRole.Window, PANEL), (QPalette.ColorRole.WindowText, TEXT), (QPalette.ColorRole.Base, FIELD),
                    (QPalette.ColorRole.AlternateBase, CARD), (QPalette.ColorRole.Text, TEXT), (QPalette.ColorRole.Button, BUTTON),
                    (QPalette.ColorRole.ButtonText, TEXT), (QPalette.ColorRole.Highlight, ORANGE),
                    (QPalette.ColorRole.HighlightedText, ON_ORANGE), (QPalette.ColorRole.PlaceholderText, TEXT_3),
                    (QPalette.ColorRole.ToolTipBase, FIELD), (QPalette.ColorRole.ToolTipText, TEXT), (QPalette.ColorRole.Link, BLUE)):
        pal.setColor(role, QColor(c))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(TEXT_OFF))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(TEXT_OFF))
    return pal


def own_clipboard():
    """A check's own clipboard (2026-12-23), in its process only: until then every check left "x" on the owner's, for their next Ctrl+V and in their
    kept copies, and one run from inside the Claude app's package, which can't open Windows' clipboard, failed for that alone."""
    from PySide6.QtCore import QMimeData

    class Clip(QObject):
        dataChanged = Signal()
        kept = QMimeData()

        def mimeData(self):
            return self.kept

        def setMimeData(self, md):
            self.kept = md
            self.dataChanged.emit()

        def text(self):
            return self.kept.text()

        def setText(self, text):
            md = QMimeData()
            md.setText(text)
            self.setMimeData(md)
    clip = Clip()
    QGuiApplication.clipboard = staticmethod(lambda: clip)


def clean_copy(cb):
    """What was just copied out of Monday, without the zero-width spaces that let a long path or link fold on the screen (notch.breakable)."""
    if cb.ownsClipboard() and "\u200b" in cb.text():
        cb.setText(cb.text().replace("\u200b", ""))


GC_EVERY_MS = 1000  # the young generation, on the UI thread
GC_FULL_EVERY = 60  # ticks: a full collection once a minute (3.14's collect(1) never reaches the old generation)


def collect_on_ui_thread(app):
    """Python's cycle collector, on the UI thread only (2026-12-01): run automatically it fires on whichever thread is allocating, a
    core-call worker or the event reader, while the UI thread is inside Qt's painting with the GIL released, and frees PySide-wrapped Qt
    objects there: all 5 of the window's access violations (desktop.log, desktop-faults.log) were "Garbage-collecting" on a worker, and on
    11-30 Monday was gone ~1.5 h. make_app calls it, so a self-check has it too (2026-12-24: one fell in 7 full checks). -> the timer (kept by the app)."""
    import gc
    gc.disable()  # ponytail: a timer, not a lock: a worker can still free a cycle by refcount, never by a collection; a full pass a minute
    t, ticks = QTimer(app), [0]

    def tick():
        ticks[0] += 1
        gc.collect(2 if ticks[0] % GC_FULL_EVERY == 0 else 1)
    t.timeout.connect(tick)
    t.start(GC_EVERY_MS)
    return t


def out_of_sight():
    """A self-check's (or a picture run's) windows on a desktop of their own, before this thread has any window. (2026-12-26: on the owner's they took the
    focus from what the owner was typing in, read the owner's own pointer, and Windows took seconds to show each one: 3.7 s of work in 294 s, where the same
    check aside ended green in 69.) -> moved, or None: nothing to move, or not Windows."""
    if sys.platform != "win32" or not {"--check", "--shot"} & set(sys.argv) or QApplication.instance() is not None:
        return None
    import ctypes
    from ctypes import wintypes as w
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.CreateDesktopW.restype, u.CreateDesktopW.argtypes = w.HANDLE, (w.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.c_void_p)
    u.SetThreadDesktop.argtypes = (w.HANDLE,)
    d = u.CreateDesktopW(f"monday-check-{os.getpid()}", None, None, 0, 0x1FF, None)  # (its own for each check: two at once don't meet either)
    ok = bool(d and u.SetThreadDesktop(d))
    if not ok:
        print(f"this check's windows stay on the owner's desktop (Windows' error {ctypes.get_last_error()})", file=sys.stderr)
    return ok


def make_app(argv=None) -> QApplication:
    """The one QApplication: Fusion (the same controls on every OS), dark (Windows and macOS draw dark title bars for it), the
    platform's UI face, the style sheet above, Monday's icon."""
    app = QApplication.instance()
    if app is not None:
        return app
    out_of_sight()
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(list(argv) if argv else sys.argv[:1])
    app.setApplicationName("Monday")
    app.setApplicationDisplayName("Monday")
    app.setOrganizationName("Monday")
    app.setDesktopFileName("monday")
    app.setStyle("Fusion")
    try:
        app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    except AttributeError:  # Qt before 6.8
        pass
    app.setPalette(palette())
    app.setFont(font(13))
    app.setStyleSheet(STYLE)
    png = os.path.join(APP, "static", "monday-256.png")
    if os.path.isfile(png):
        app.setWindowIcon(QIcon(png))
    collect_on_ui_thread(app)
    cb = QGuiApplication.clipboard()
    cb.dataChanged.connect(lambda: clean_copy(cb))
    return app


class NoFetch:
    """Before a text box's class: a picture named in its words (a page's, a copy's, a model's) is not fetched, for its address may be a file or another
    computer (2026-12-23). One clear dot stands in for it: for an empty picture Qt opens the name itself."""

    def loadResource(self, kind, url):
        dot = QImage(1, 1, QImage.Format.Format_ARGB32)
        dot.fill(0)
        return dot


class Words(NoFetch, QTextBrowser):
    """Words to read that Monday didn't write itself."""


def open_link(href):
    """A link in the owner's notes or copies, opened: a web or a mail address only, never a file or a program."""
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    from .chat import web_link
    href = str(href or "").strip()
    if web_link(href) or re.fullmatch(r"mailto:[^\s\"'<>]+", href, re.I):
        QDesktopServices.openUrl(QUrl(href))


def named(root: QWidget) -> list[str]:
    """Every control under root that a screen reader couldn't name (Monday's rule: each control has one)."""
    from PySide6.QtWidgets import QAbstractSlider, QAbstractSpinBox, QScrollBar
    kinds = (QAbstractButton, QLineEdit, QComboBox, QAbstractSlider, QPlainTextEdit, QAbstractSpinBox, Segmented)
    bad = []
    for w in root.findChildren(QWidget):  # a scroll area's own bars are part of it, not controls of their own
        if isinstance(w, kinds) and not isinstance(w, QScrollBar) and not (w.accessibleName() or getattr(w, "text", lambda: "")()):
            bad.append(f"{type(w).__name__} {w.objectName() or hex(id(w))}")
    return bad


def render(widget: QWidget, path: str, size: QSize | None = None) -> QPixmap:
    """The widget drawn into a PNG without it showing on screen (the real platform's fonts; it is shown off-screen)."""
    if size is not None:
        widget.resize(size)
    widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    widget.show()
    for _ in range(3):
        QApplication.processEvents()
    pix = widget.grab()
    if path:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        if not pix.save(path):
            raise OSError(f"couldn't write {path}")
    return pix


# -- self-check ------------------------------------------------------------------------------------------------------------
PET_MOODS = ("thinking", "surprised", "shy", "idle", "working", "listening", "hearing", "speaking", "waiting", "happy", "eating", "flat", "sad", "sleepy", "dizzy",
             "offline", *cursorface.ELSEWHERE) + QO.MOODS


def filled(w: QWidget, color: str) -> QWidget:
    """A plain widget painted one colour (a palette fill, so it doesn't cascade into its children as a style sheet would)."""
    w.setAutoFillBackground(True)
    pal_ = w.palette()
    pal_.setColor(QPalette.ColorRole.Window, QColor(color))
    w.setPalette(pal_)
    return w


def _sheet() -> QWidget:
    root = filled(QWidget(), PANEL)
    v = QVBoxLayout(root)
    v.setContentsMargins(24, 24, 24, 24)
    v.setSpacing(16)
    v.addWidget(Hero("Hello", "Say what you want; Monday does it on this computer.", "warm", compact=False,
                     action=Button("Ask Monday", "primary", dot=True)))
    rail = filled(QWidget(), RAIL)
    rail.setFixedWidth(RAIL_W)
    rv = QVBoxLayout(rail)
    rv.setContentsMargins(12, 16, 12, 16)
    rv.setSpacing(3)
    rv.addWidget(_section("Monday"))
    for ic, t in (("home", "Home"), ("chat", "Chat"), ("stats", "Statistics"), ("keyboard", "Shortcuts")):
        n = NavItem(ic, t)
        rv.addWidget(n)
        if t == "Home":
            n.setChecked(True)
        if t == "Chat":
            n.set_badge("2")
    rv.addStretch(1)
    row = QHBoxLayout()
    row.addWidget(rail)
    card = Card("Shortcuts", "Work from any app. Click a shortcut to change it, then press the new keys.")
    card.row("Open the chat", KeyChip("Ctrl+Alt+Space", "Open the chat shortcut"), extra=Chip('Types "ă"', "amber"))
    t1, t2 = Toggle("A switch, on", True), Toggle("A switch, off", False)
    card.row("Hold a key to dictate anywhere", t1, "Hold Right Ctrl in any app, speak, let go.")
    card.row("Where the notch is", Segmented([("bottom", "Bottom"), ("left", "Left"), ("right", "Right")], "bottom", "Where"))
    card.row("Microphone", dropdown([("", "System default")], "", "Microphone", 220))
    card.field("API key", field("sk-ant-…", "API key", secret=True))
    card.field("Sound", slider(60, "Volume"))
    btns = QHBoxLayout()
    for k in ("primary", "secondary", "light", "ghost", "danger", "save"):
        btns.addWidget(Button(k.title(), k))
    btns.addWidget(IconButton("gear", "Settings"))
    btns.addWidget(IconButton("home", "Home", lit=True))
    btns.addWidget(t2)
    card.lay.addLayout(btns)
    chips = QHBoxLayout()
    for t in ("PDF", "Images", "Code", "Docs"):
        chips.addWidget(Chip(t))
    chips.addWidget(Chip("Anthropic", "lit", dot=RED))
    chips.addWidget(Chip("Google", "plain", dot=BLUE))
    for s in ("ok", "bad", "wait", "off"):
        chips.addWidget(Dot(s))
    chips.addStretch(1)
    card.lay.addLayout(chips)
    card.lay.addWidget(Notice("The clean-up uses your Claude key. Add it in Chat.", "amber"))
    card.lay.addWidget(Notice("Failed: Core refused the key (403). Open Monday's own window and try again.", "red"))
    row.addWidget(card, 1)
    v.addLayout(row)
    pets = QHBoxLayout()  # the owner's witch in every mood, then every other kind at rest
    for mood in PET_MOODS:
        pets.addWidget(Pet(72, PetArt({"kind": "witch"}), mood=mood, name=mood))
    v.addLayout(pets)
    kinds = QHBoxLayout()
    for kind in ("blob", "bot", "cat", "fox", "gem", "maus", "blu", "hop", "sunny", "lovi", "muse", "grok", "nova", "byte", "webby", *PX.load()):
        kinds.addWidget(Pet(72, PetArt({"kind": kind}), name=kind))
    v.addLayout(kinds)
    v.addWidget(Empty("Your conversations will show here. Say something to Monday."))
    return root


def _check():
    app = make_app(["qtkit"])
    ok = True

    def check(name, cond, detail=""):
        nonlocal ok
        print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail else ""))
        ok = ok and bool(cond)

    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes as w
        u, at = ctypes.WinDLL("user32"), ctypes.create_unicode_buffer(80)
        u.GetThreadDesktop.restype, u.GetUserObjectInformationW.argtypes = w.HANDLE, (w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.c_void_p)
        u.GetUserObjectInformationW(u.GetThreadDesktop(ctypes.windll.kernel32.GetCurrentThreadId()), 2, at, ctypes.sizeof(at), None)
        check("a check's windows open out of the owner's sight, on a desktop of their own", at.value == f"monday-check-{os.getpid()}", at.value)

    for fg, bg, need, what in ((TEXT, CARD, 4.5, "text on a card"), (TEXT_2, CARD, 4.5, "descriptions on a card"),
                               (TEXT_3, PANEL, 4.5, "section labels on the panel"), (TEXT_3, FIELD, 4.5, "hints in a field"), (TEXT_2, CARD_UP, 4.5, "words on a stat card"),
                               (ON_ORANGE, ORANGE, 4.5, "words on the orange button"), (TEXT_NAV, RAIL, 4.5, "nav on the rail"),
                               (RED_TEXT, RED_BG, 4.5, "red words on red"), (AMBER, AMBER_BG, 4.5, "amber chip"),
                               (GREEN_TEXT, CARD_UP, 4.5, "green words"),
                               *((fg, mix(CARD, QColor(bg).name(), QColor(bg).alphaF()), 4.5, f"{tone} notice")
                                 for tone, (bg, _edge, fg) in Notice.TONES.items())):
        check(f"contrast: {what}", contrast(fg, bg) >= need, f"{contrast(fg, bg):.1f}:1")
    sheet = _sheet()
    check("every control named", not named(sheet), ", ".join(named(sheet)))
    pix = render(sheet, "", QSize(1200, 900))
    check("the sheet draws", not pix.isNull() and pix.width() >= 1200, f"{pix.width()}x{pix.height()}")
    t = Toggle("t")
    seen = []
    t.toggled.connect(seen.append)
    t.click()
    t.set_quiet(False)
    check("a switch: a click says so, Core's value doesn't", seen == [True] and not t.isChecked())
    d, o = dropdown([("a", "Each turn its own"), ("b", "English")], "a", "d"), QStyleOptionComboBox()
    d.resize(d.sizeHint())
    d.initStyleOption(o)
    room = d.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, o, QStyle.SubControl.SC_ComboBoxEditField, d).width()
    check("a dropdown shows its longest choice whole", d.fontMetrics().horizontalAdvance("Each turn its own") <= room - 1, f"{room} px")
    s = Segmented([("a", "A"), ("b", "B")], "a", "s")
    got = []
    s.changed.connect(got.append)
    s._pick(1)
    s._pick(1)
    check("segmented: one change per new choice", got == ["b"])
    b = Button("Install…", "light")
    check("a button sizes to its words", b.sizeHint().width() > 60)
    check("words from anywhere are never markup: a label's, a cut line's, a tooltip's", all(
        w.textFormat() == Qt.TextFormat.PlainText for w in (label("<b>x</b>"), Elided("<b>x</b>"))) and tip("<b>x</b>") == "&lt;b&gt;x&lt;/b&gt;"
        and IconButton("copy", "Copy: <b>x</b>").toolTip() == "Copy: &lt;b&gt;x&lt;/b&gt;" and tip("a & b") == "a & b")
    global GUARD_S
    guard_s, GUARD_S = GUARD_S, 0.6
    g, got, yes = Guard(), [], Button("Allow")
    g.wire(yes, lambda: got.append(1))
    g.show("one")
    yes.click()                  # just came up
    at, g.at = g.at, g.at - 0.65
    old = g.at
    g.show("one")                # the same request drawn again: its time goes on
    same = g.at == old
    yes.click()                  # a deliberate one
    g.show("two")
    yes.pressed.emit()           # pressed early, let go late: the press decides
    g.at -= 0.65
    yes.clicked.emit()
    late = list(got)
    yes.click()
    g.again()
    yes.click()
    check("a fresh approval takes no press for its first 0.6 s, a redraw of it changes nothing, and the press decides, not the release",
          GUARD_S == guard_s == 0.6 and same and late == [1] and got == [1, 1], str((same, late, got)))
    GUARD_S = guard_s
    c = Card("T", out=True)
    c.resize(200, 120)
    drawn = [c.grab().toImage().pixelColor(100, 100).name() == CARD, c.body.hide(), c.grab().toImage().pixelColor(100, 100).name() == CARD]
    check("a card with nothing in it is no empty slab", drawn == [True, None, False], str(drawn))
    global PAL_MOTION
    logo, was, PAL_MOTION = Pet(30, live=True, watch=True), PAL_MOTION, True
    logo.art.motion = True
    logo.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    logo.show()
    runs, PAL_MOTION = [logo._t.isActive()], False
    logo._tick()
    runs.append(logo._t.isActive())
    PAL_MOTION = True
    logo._go()
    runs.append(logo._t.isActive())
    logo.hide()
    PAL_MOTION = was
    check("a decorating pet's clock stops at Still and when hidden", runs == [True, False, True] and not logo._t.isActive(), str(runs))
    from . import fullscreen
    was, PAL_MOTION, real, hid, seen = PAL_MOTION, True, getattr(fullscreen, "behind", None), [True], []
    fullscreen.behind = lambda _h: hid[0]
    banner = Hero("H", "Words", pals=("white",))
    banner._moving = lambda: True
    for w in (logo, banner):
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        w.show()
        w._t.start()
        w.update, step, drew = (lambda: drew.append(1)), getattr(w, "_tick", None) or w._step, []
        for hid[0] in (True, False):
            w.window()._behind = None  # (as if BEHIND_MS had passed)
            drew.clear()
            step()
            seen.append((len(drew), w._t.isActive(), w._t.interval()))
        w.hide()
        del w.update
    fullscreen.behind, PAL_MOTION = real, was
    check("behind another app's window the logo and a banner aren't drawn, only looked at now and then; in sight again they move at their own pace",
          seen == [(0, True, 250), (1, True, 33), (0, True, 250), (1, True, 33)], str(seen))
    acts = QWidget()
    acts.setFixedSize(374, 32)
    tight = Hero("H", "Words", action=acts, compact=False)
    tight.resize(602, HERO_H)
    QApplication.sendEvent(tight, QEvent(QEvent.Type.LayoutRequest))
    check("a narrow banner's pals keep clear of its buttons", tight.width() - tight.EDGE - tight.zone >= 26 + 374, str(tight.zone))
    short = Hero("H", "Words of one line.", pals=("white", "orange"))
    short.resize(1100, HERO_SMALL_H)
    short.grab()  # (its places as shown)
    one_line = short.height()
    short.words_label.setText("Words that go on for more than one line. " * 4)
    short.resize(620, HERO_SMALL_H)
    short.grab()
    check("the short banner is 88 px, taller only for words of two lines or more; its pals are small",
          one_line == HERO_SMALL_H and short.height() > HERO_SMALL_H and [q["size"] for q in short.pals] == [38, 32], f"{one_line} {short.height()}")
    hero = Hero("H", "Words", pals=("white", "orange", "pink"), compact=False)
    hero.resize(1100, HERO_H)
    hero.ground.fit(hero.size(), 1.0)
    kept = hero.pals
    hero.set_pals(("white", "orange", "pink"))
    hero.pals[0]["v"], hero.ground.pointer, top = hero.JUMP, (900.0, 60.0), 0.0
    for _ in range(1800):  # a minute of it
        hero._move(1 / PAL_FPS)
        top = max(top, hero.pals[0]["up"])
    for q in hero.pals:  # (no more walks and hops of their own: they land)
        q.update(to=None, rest=99.0, next=99.0)
    for _ in range(30):
        hero._move(1 / PAL_FPS)
    check("a banner's pals keep to their strip, one clicked jumps and lands, its particles stay on it; the same pals set again stay put",
          all(0 <= q["x"] <= 1 and q["up"] == 0 for q in hero.pals) and 20 < top < 45 and hero.pals is kept and len(hero.ground.motes) == 72
          and all(-4 <= m[0] <= 1104 and -4 <= m[1] <= HERO_H + 4 for m in hero.ground.motes), f"jump {top:.0f} px, {len(hero.ground.motes)} particles")
    felt, loud, moves = [], [1.0], [True]
    hero._moving, hero.heard = (lambda: moves[0]), (lambda: loud[0])
    for _ in range(6):  # (.2 s of a loud voice; _step's own clock would need real time)
        hero._last = time.monotonic() - 1 / PAL_FPS
        hero._step()
    felt.append(hero.ground.voice > 0.8)
    loud[0] = None
    for _ in range(60):
        hero._last = time.monotonic() - 1 / PAL_FPS
        hero._step()
    felt.append(hero.ground.voice == 0)
    loud[0] = 1.0
    hero._last = time.monotonic() - 0.1
    hero._step()
    felt.append(hero.ground.voice > 0)
    moves[0] = False
    hero._step()
    felt.append(hero.ground.voice == 0)
    check("a banner answers a measured voice only: up at once, down again without one, nothing while it may not move", all(felt), str(felt))
    page = Page()
    page.section("Voice")
    c = page.add(Card())
    row = c.row("Spoken replies", Toggle("s"))
    page.resize(400, 200)
    page.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    page.show()
    glow = Glow(row)
    glow._a.setCurrentTime(1000)
    lit = glow.value, glow.geometry() == row.rect()
    glow._a.setCurrentTime(Glow.MS)
    check("a search can name a card and its rows, and lights the one found", c.under == "Voice" and [t.text() for t, _w in c.parts] == ["Spoken replies"]
          and lit == (1.0, True) and glow._a.state() == QVariantAnimation.State.Stopped, str((lit, glow._a.state())))
    page.hide()
    host = QWidget(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)  # (as the notch)
    host.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    host.setGeometry(400, 0, 640, 200)
    host.show()
    q = confirm_dialog(host, "Quit Monday?", "Monday Core stops.", "Quit Monday", danger=True)
    check("a question asked from the notch (it stays over every window) stays over it too, just under its edge (Quit Monday? opened under the "
          "notch, 2026-10-26)", bool(q.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) and q.pos().y() > host.frameGeometry().bottom(),
          f"{q.pos().y()} / {host.frameGeometry().bottom()}")
    page = QWidget()  # (Monday's own window: an ordinary one)
    plain = confirm_dialog(page, "Delete it?", "For good.")
    check("…a question from Monday's own window stays as it was", not plain.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
    for w in (q, host, plain, page):
        w.deleteLater()
    check("every icon renders", all(icon_renderer(n).isValid() for n in ICONS), ", ".join(n for n in ICONS if not icon_renderer(n).isValid()))
    # every icon reads on the dark card and on a white ground (2026-11-03): its strokes leave marks on both, at the notch's 16 px
    from PySide6.QtGui import QImage as _Img
    faint = []
    for ground, ink in ((CARD, ICON), ("#FFFFFF", "#111214")):
        for n in ICONS:
            im = _Img(16, 16, _Img.Format.Format_ARGB32)
            im.fill(QColor(ground))
            pp = QPainter(im)
            pp.setRenderHint(QPainter.RenderHint.Antialiasing)
            paint_icon(pp, n, QRectF(0, 0, 16, 16), ink)
            pp.end()
            marked = sum(1 for x in range(16) for y in range(16) if im.pixelColor(x, y) != QColor(ground))
            if marked < 12:
                faint.append(f"{n} on {ground} ({marked} px)")
    check("every icon reads at 16 px on the dark card and on white", not faint, ", ".join(faint))
    check("no two icons share one outline (each name is its own shape)", len(set(ICONS.values())) == len(ICONS),
          ", ".join(sorted({k for k, v in ICONS.items() if list(ICONS.values()).count(v) > 1})))
    # genuine icons (2026-10-30): a program's own icon only when it has one; Claude Code's own mascot; else an outline, never a pal or a letter
    import tempfile as _tf
    with _tf.NamedTemporaryFile(suffix=".exe", delete=False) as _f:
        _f.write(b"MZ not a real program")
    blank = _f.name
    try:
        check("a file with no icon of its own gets none (Windows' generic program icon is no brand)",
              program_icon(blank) is None and program_icon(None) is None and not own_icon(blank))
    finally:
        os.unlink(blank)
    check("a program with its own icon: that icon", program_icon(sys.executable) is not None and own_icon(sys.executable))
    want = lambda k: Clawd if k == "claude_code" else LogoPal if program_icon(app_program(k)) is not None else GlyphMark  # noqa: E731
    check("Claude Code's mark is its own mascot; an app's own icon when it is on this PC, else its outline on its colour",
          isinstance(app_mark("nothing-here", color="#3FB38A", glyph="bot"), GlyphMark) and all(isinstance(app_mark(k), want(k)) for k in APP_MARKS),
          ", ".join(f"{k}: {type(app_mark(k)).__name__}" for k in APP_MARKS))
    from PySide6.QtGui import QImage
    img = QImage(40, 40, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    gp = QPainter(img)
    GlyphMark("bot", "#3FB38A").draw(gp, QRectF(0, 0, 40, 40))
    gp.end()
    check("an outline mark draws: its colour, the glyph on it", img.pixelColor(20, 6).alpha() > 200 and img.pixelColor(1, 1).alpha() == 0)
    # pixel pets (core/pets.py; the owner's 2026-11-02 recording): every one draws in every mood, crisp at a whole scale, smooth when tiny
    pxs = PX.load()
    check("pixel pets: Monday's own are in static/pets, each a PETS kind with its name and colours", len(pxs) >= 10
          and all(pet_prefs({"kind": k})["kind"] == k for k in pxs) and pet_prefs({"kind": "beep"})["name"] == "Beep")
    art = PetArt({"kind": "beep"})
    art.motion = False
    big = QImage(96, 128, QImage.Format.Format_ARGB32_Premultiplied)  # 4 device pixels a sprite pixel (Beep is 24 x 32)
    seen = set()
    for mood in PET_MOODS + ("hearing", "speaking", "listening", "eating", "offline", "flat"):
        big.fill(Qt.GlobalColor.transparent)
        bp = QPainter(big)
        art.draw(bp, QRectF(0, 0, 96, 128), 1.0, mood, scale=1.0)
        bp.end()
        seen.add(big.pixelColor(48, 64).name())
    check("pixel pets: every mood draws (under Beep's eyes its screen is blue, its mouth near-black)",
          seen and all(c in ("#2f8dff", "#0b1020") for c in seen), str(seen))
    big.fill(Qt.GlobalColor.transparent)
    bp = QPainter(big)
    art.draw(bp, QRectF(0, 0, 96, 128), 1.0, "idle", scale=1.0)
    bp.end()
    beep = pxs["beep"]
    exact = all(big.pixelColor(x * 4 + 1, y * 4 + 1).name() == QColor(*beep.rgba("base")[y][x]).name() for y, x in ((10, 4), (13, 9), (29, 9)))
    check("pixel pets: at a whole scale each sprite pixel is 4 x 4 device pixels of its own colour (crisp, no blur)", exact)
    small = QImage(30, 30, QImage.Format.Format_ARGB32_Premultiplied)
    small.fill(Qt.GlobalColor.transparent)
    sp = QPainter(small)
    art.draw(sp, QRectF(0, 0, 30, 30), 1.0, "idle")
    sp.end()
    check("pixel pets: a box smaller than the sprite (the rail's logo) still shows it", any(small.pixelColor(15, y).alpha() > 0 for y in range(30)))
    art.hover = True
    check("pixel pets: the pointer on it at rest shows its hover frames, a click its click frames, dizzy its dizzy ones",
          art.pixel_state(1.0, "idle") == "hover" and art.pixel_state(1.0, "working") == "working"
          and (art.poke(5.0) or art.pixel_state(5.1, "idle") == "click") and art.pixel_state(5.1, "dizzy") == "dizzy")
    art.hover = False
    check("pixel pets: a state a pet lacks falls back to one it has (core/pets.py FALLBACK)",
          beep.state("notify") == "waiting" and pxs["drip"].state("offline") == "sad")
    # pal life (2026-12-20, Phase 9): moves, what it does by itself, the new faces
    def shot(a, t, mood="idle"):
        im = QImage(100, 100, QImage.Format.Format_ARGB32_Premultiplied)
        im.fill(Qt.GlobalColor.transparent)
        ip = QPainter(im)
        a.draw(ip, QRectF(0, 0, 100, 100), t, mood)
        ip.end()
        return im
    check("pals: every move starts and ends at rest, keyframes in order", all(
        move_at(n, 0) == (0, 0, 0, 1, 1, 0) or n == "hello" for n in MOVES) and all(move_at(n, 1) == (0, 0, 0, 1, 1, 0) for n in MOVES)
        and all([k[0] for k in m[2]] == sorted({k[0] for k in m[2]}) for m in MOVES.values()))
    from .notch import INTERACT
    check("pals: every choice of move is one it can do", all(k in MOVES or k in ("wave", "bounce", "spin", "own", "none") for k in INTERACT)
          and all(v in MOVES or v in ("wave", "bounce", "spin") for v in TAPS.values()))
    a = PetArt({"kind": "webby", "interact": "own"})
    a.motion = True
    a.poke(50.0)
    own = a.reacting(50.6)
    b = PetArt({"kind": "blob", "interact": "love"})
    b.motion = True
    b.poke(50.0)
    check("pals: “its own move” is the character's (Webby drops); Love throws hearts and shows them in its eyes", own[0] == "drop" and 0.4 < own[1] < 0.5
          and len(b.thrown) == 3 and b.lively(50.5) and shot(b, 50.3) != shot(PetArt({"kind": "blob"}), 50.3) and not b.lively(53.0))
    a = PetArt({"kind": "blob"})
    a.motion = True
    shot(a, 10.0, "working")
    quiet_ = not a.thrown and a.reaction is None
    shot(a, 99.0, "working")
    early_ = len(a.thrown)
    for t in (100.5, 101.0, 107.0):
        shot(a, t, "working")
    _a = PetArt({"kind": "blob", "interact": "wave"})
    _a.motion = True
    _a.poke(10.0)
    _eyes = [_a.eyes_]
    shot(_a, 20.0, "working"), shot(_a, 21.0, "happy")
    check("pals: a poke narrows its eyes, work done puts stars in them", _eyes + [_a.eyes_] == ["squint", "star"], _eyes + [_a.eyes_])
    _b = PetArt({"kind": "blob"})
    _b.motion, _b.reaction = True, None
    _b.set({"kind": "blob", "body": "#123456"})
    _same = _b.reaction
    _b.set({"kind": "maus"})
    check("pals: another pet comes in with a hello; a new colour alone doesn't", (_same, _b.reaction) == (None, "hello"), (_same, _b.reaction))
    check("pals: ninety seconds of work before it sweats, then a drop now and then", quiet_ and early_ == 0 and [x[:2] for x in a.thrown] == [("sweat", 107.0)]
          and a.drops == 2, (early_, a.thrown, a.drops))
    shot(a, 108.0, "happy")
    beat_ = a.reacting(108.1)[0]
    shot(a, 108.2, "sad"), shot(a, 108.3, "happy"), shot(a, 108.4, "sad")
    check("pals: its work done, it hops, with stars; a face drawn in two states at once never starts one move after another", beat_ == "hop"
          and [x[0] for x in a.thrown][-3:] == ["star"] * 3 and a.react_at == 108.0, (beat_, a.react_at))
    a = PetArt({"kind": "blob"})
    a.motion = True
    a.hover = True
    shot(a, 200.0), shot(a, 201.5)
    soon_ = len(a.thrown)
    shot(a, 202.1)
    loved_ = [x[0] for x in a.thrown]
    shot(a, 210.0)
    a.hover = False
    still = PetArt({"kind": "blob"})
    still.motion, still.hover = False, True
    shot(still, 200.0), shot(still, 203.0, "happy"), shot(still, 205.0)
    check("pals: the pointer staying two seconds: hearts, not again for a while; a pet kept still does none of it", soon_ == 0 and loved_ == ["heart"] * 3
          and a.loved_at == 202.1 and not still.thrown and still.reaction is None)
    a = PetArt({"kind": "cat"})
    a.motion = False
    looks_ = {m: shot(a, 1.0, m) for m in ("idle", "thinking", "surprised", "shy", "sad", "waiting")}
    check("pals: thinking, surprised and shy are faces of their own", all(looks_[x] != looks_[y] for x in looks_ for y in looks_ if x < y))
    a = PetArt({"kind": "blob"})
    a.motion = True
    a.look_at(400, 0)
    lean_ = shot(a, 1.0)
    a.look_at(0, 0)
    check("pals: it leans a little towards the pointer", lean_ != shot(a, 1.0))
    px_ = PetArt({"kind": next(iter(pxs))})
    px_.motion = True
    px_.throw("heart", 3, 5.0)
    check("pals: a pixel pet throws too, and its picture changes while they fly", shot(px_, 5.3) != shot(px_, 9.0) and px_.frame_key(5.3, "idle") != px_.frame_key(5.4, "idle")
          and px_.pixel_state(5.0, "thinking") == "thinking" and px_.px.frame_at("thinking", 0.0) is not None)
    fam, mono = _families()
    class Board:
        def __init__(self, ours, words):
            self.ours, self.words, self.sets = ours, words, 0

        def ownsClipboard(self):
            return self.ours

        def text(self):
            return self.words

        def setText(self, words):
            self.words, self.sets = words, self.sets + 1
    boards = [Board(True, "E:\\a\u200bb.txt"), Board(True, "plain"), Board(False, "another\u200bapp's")]
    for b in boards:
        clean_copy(b)
    check("text copied out of Monday carries none of the marks that fold a long path (2026-12-25: Windows found no such file); another app's copy isn't touched",
          [(b.words, b.sets) for b in boards] == [("E:\\ab.txt", 1), ("plain", 0), ("another\u200bapp's", 0)], [ascii(b.words) for b in boards])
    check("fonts resolved", bool(fam and mono), f"{fam} / {mono}")
    app.processEvents()
    return ok


if __name__ == "__main__":
    if "--shot" in sys.argv:
        make_app(["qtkit"])
        out = sys.argv[sys.argv.index("--shot") + 1]
        render(_sheet(), out, QSize(1200, 900))
        print(out)
    elif "--check" in sys.argv:
        sys.exit(0 if _check() else 1)
    else:
        print(__doc__)
