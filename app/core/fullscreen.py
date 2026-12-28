"""Has a full-screen app the screen this window is on? A film, a borderless game or a browser's F11 on the NOTCH'S monitor (the owner, 2026-12-23:
the closed notch leaves that screen, core/qtnotch.py `_full_look`); one on another monitor leaves it alone. Windows only, ctypes; False elsewhere
and after any error: the notch stays, it is never lost.

The rule (decide): the windows from the top, Monday's own, hidden, minimised, click-through, tool and shell ones left out (counts). The first that
covers the whole monitor and has no title bar is a full-screen app; the first ordinary window that doesn't ends the search. A maximised window keeps
its title bar's style, so it never counts, an auto-hidden taskbar included; a small always-on-top one (picture in picture) is looked past.

    python -m core.fullscreen --check     self-check: the rule on made-up windows; the real reading once (it only reads)
"""
import ctypes
import os
import sys

WS_CAPTION, WS_EX_TOPMOST = 0x00C00000, 0x8
EX_TRANSPARENT, EX_TOOL, EX_NOACTIVATE, EX_LAYERED = 0x20, 0x80, 0x08000000, 0x80000
# the desktop, the taskbars, Alt+Tab and Task View; a CoreWindow of its own is Start, Search or the volume (a Store app's is inside its frame)
SHELL = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "XamlExplorerHostIslandWindow", "MultitaskingViewFrame",
         "ForegroundStaging", "Windows.UI.Core.CoreWindow"}
MOST = 400                 # windows looked at (the order can change under the walk)
BUSY, PRESENTING = (2, 3), 4   # SHQueryUserNotificationState: a full-screen app or game has the screen; the owner is presenting
by = ""                    # the class of the window that decided the last True: for the log, never its title


def covers(rect, mon, style=0):
    """Does a window's rect cover the whole monitor (l, t, r, b), with no title bar?"""
    return rect[0] <= mon[0] and rect[1] <= mon[1] and rect[2] >= mon[2] and rect[3] >= mon[3] and (style & WS_CAPTION) != WS_CAPTION


def counts(cls, ex, visible=True, iconic=False, cloaked=False, own=False):
    """May this window be the full-screen app at all?"""
    return visible and not (iconic or cloaked or own or cls in SHELL or ex & (EX_TRANSPARENT | EX_TOOL | EX_NOACTIVATE))


def decide(windows, mon, quiet=0, front_here=False):
    """windows: (rect, style, topmost) of this monitor's, topmost first, each one `counts` let through. quiet: Windows' own answer for the whole
    PC; it decides only while the window in front covers this monitor (front_here: an exclusive game, a Store app that keeps its style)."""
    if quiet == PRESENTING:
        return True
    for rect, style, topmost in windows:
        if covers(rect, mon, style):
            return True
        if not topmost:
            break
    return quiet in BUSY and front_here


def solid(ex, style, alpha):
    """Does what is under this window not show through it? alpha: of a layered one (Claude's own window is), None when Windows can't say."""
    return not ex & EX_LAYERED or (style & WS_CAPTION == WS_CAPTION and alpha == 255)


_api = None


def _win32():
    """This module's own user32 (its argtypes are its own, not computer.py's); every handle a pointer: as an int a 64-bit one overflows."""
    global _api
    if _api is None:
        from ctypes import wintypes as w

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", w.DWORD), ("rcMonitor", w.RECT), ("rcWork", w.RECT), ("dwFlags", w.DWORD)]
        u, d, s, H = ctypes.WinDLL("user32"), ctypes.WinDLL("dwmapi"), ctypes.WinDLL("shell32"), ctypes.c_void_p
        for fn, res, args in ((u.MonitorFromWindow, H, (H, w.DWORD)), (u.GetMonitorInfoW, w.BOOL, (H, ctypes.POINTER(MONITORINFO))),
                              (u.GetForegroundWindow, H, ()), (u.GetTopWindow, H, (H,)), (u.GetWindow, H, (H, w.UINT)),
                              (u.IsWindowVisible, w.BOOL, (H,)), (u.IsIconic, w.BOOL, (H,)), (u.GetWindowRect, w.BOOL, (H, ctypes.POINTER(w.RECT))),
                              (u.GetWindowThreadProcessId, w.DWORD, (H, ctypes.POINTER(w.DWORD))), (u.GetClassNameW, ctypes.c_int, (H, w.LPWSTR, ctypes.c_int)),
                              (u.GetLayeredWindowAttributes, w.BOOL, (H, H, ctypes.POINTER(ctypes.c_ubyte), H)),
                              (u.GetWindowLongW, w.LONG, (H, ctypes.c_int)), (u.GetAsyncKeyState, ctypes.c_short, (ctypes.c_int,)),
                              (d.DwmGetWindowAttribute, ctypes.c_long, (H, w.DWORD, H, w.DWORD)),
                              (s.SHQueryUserNotificationState, ctypes.c_long, (ctypes.POINTER(ctypes.c_int),))):
            fn.restype, fn.argtypes = res, args
        _api = u, d, s, MONITORINFO, w
    return _api


def over(hwnd):
    """Is a full-screen app on the monitor of the window `hwnd` (hidden or not)? A few dozen cheap reads."""
    global by
    if sys.platform != "win32":
        return False
    try:
        u, dwm, shell, MONITORINFO, w = _win32()

        def rect(h):
            r = w.RECT()
            u.GetWindowRect(h, ctypes.byref(r))
            return r.left, r.top, r.right, r.bottom

        def words(h):
            b = ctypes.create_unicode_buffer(256)
            u.GetClassNameW(h, b, 256)
            return b.value

        def own(h):
            pid = w.DWORD()
            u.GetWindowThreadProcessId(h, ctypes.byref(pid))
            return pid.value == os.getpid()
        here, info = u.MonitorFromWindow(hwnd, 2), MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
        if not here or not u.GetMonitorInfoW(here, ctypes.byref(info)):
            return False
        m = info.rcMonitor
        mon, seen = (m.left, m.top, m.right, m.bottom), ""

        def windows():
            nonlocal seen
            h = u.GetTopWindow(None)
            for _ in range(MOST):
                if not h:
                    return
                if u.IsWindowVisible(h) and not u.IsIconic(h) and u.MonitorFromWindow(h, 0) == here:
                    ex, cloaked = u.GetWindowLongW(h, -20), ctypes.c_int()
                    dwm.DwmGetWindowAttribute(h, 14, ctypes.byref(cloaked), 4)
                    cls = words(h)
                    if counts(cls, ex, cloaked=bool(cloaked.value), own=own(h)):
                        seen = cls
                        yield rect(h), u.GetWindowLongW(h, -16), bool(ex & WS_EX_TOPMOST)
                h = u.GetWindow(h, 2)
        quiet, front = ctypes.c_int(), u.GetForegroundWindow()
        if shell.SHQueryUserNotificationState(ctypes.byref(quiet)):
            quiet.value = 0
        front_here = bool(quiet.value in BUSY and front and not own(front) and words(front) not in SHELL and u.MonitorFromWindow(front, 0) == here
                          and covers(rect(front), mon))
        full = decide(windows(), mon, quiet.value, front_here)
        if full:
            by = "presentation mode" if quiet.value == PRESENTING else seen
        return full
    except Exception:  # noqa: BLE001 - (a window gone under the walk, a Windows without one of these): the notch stays
        return False


def behind(hwnd):
    """Is one ordinary window of another app over ALL of the window `hwnd`, so nobody sees what moves in it (core/qtkit.py `behind`)? Several that hide
    it only together don't count, nor does anything see-through; in doubt it is in sight. On a locked PC every window is."""
    if sys.platform != "win32":
        return False
    try:
        u, dwm, _shell, _info, w = _win32()

        def frame(h):  # (as drawn, without the shadow a window's rect has around it)
            r = w.RECT()
            if dwm.DwmGetWindowAttribute(h, 9, ctypes.byref(r), ctypes.sizeof(r)):
                u.GetWindowRect(h, ctypes.byref(r))
            return r.left, r.top, r.right, r.bottom
        if not u.IsWindowVisible(hwnd):
            return False
        from . import computer
        if computer.locked():  # (the lock screen is over everything: the window's banner went on painting under it, 20-30 % of a core, 2026-12-26)
            return True
        mine, h = frame(hwnd), u.GetWindow(hwnd, 3)
        for _ in range(MOST):
            if not h:
                break
            if u.IsWindowVisible(h) and not u.IsIconic(h) and covers(frame(h), mine):
                ex, cloaked, pid, alpha, cls = u.GetWindowLongW(h, -20), ctypes.c_int(), w.DWORD(), ctypes.c_ubyte(), ctypes.create_unicode_buffer(256)
                dwm.DwmGetWindowAttribute(h, 14, ctypes.byref(cloaked), 4)
                u.GetWindowThreadProcessId(h, ctypes.byref(pid))
                u.GetClassNameW(h, cls, 256)
                told = u.GetLayeredWindowAttributes(h, None, ctypes.byref(alpha), None)
                if counts(cls.value, ex, cloaked=bool(cloaked.value), own=pid.value == os.getpid()) and \
                        solid(ex, u.GetWindowLongW(h, -16), alpha.value if told else None):
                    return True
            h = u.GetWindow(h, 3)
    except Exception:  # noqa: BLE001 - (a window gone under the walk): in sight
        pass
    return False


def button_down():
    """Is a mouse button held anywhere on the screen (a drag that passes over the notch)? False where Windows can't be asked."""
    if sys.platform != "win32":
        return False
    try:
        u = _win32()[0]
        return any(u.GetAsyncKeyState(k) & 0x8000 for k in (1, 2, 4))
    except Exception:  # noqa: BLE001
        return False


if __name__ == "__main__":
    import time
    mon, work, bare, titled = (0, 0, 1920, 1080), (0, 0, 1920, 1032), 0x14000000, 0x14CF0000
    assert decide([(mon, bare, False)], mon) and decide([((-8, -8, 1928, 1088), bare, False)], mon), "F11, a borderless game: the whole monitor, no title bar"
    assert not decide([(mon, titled, False)], mon), "a maximised window is not full screen, an auto-hidden taskbar included"
    assert not decide([(work, bare, False)], mon) and not decide([], mon), "one on the work area only, or no window at all"
    pip = ((1500, 700, 1900, 1000), bare, True)
    assert decide([pip, (mon, bare, False)], mon), "a small always-on-top window (picture in picture) is looked past"
    assert not decide([((100, 100, 900, 700), titled, False), (mon, bare, False)], mon), "an ordinary window in front of the film: the owner is working"
    assert decide([], mon, quiet=4) and not decide([], mon, quiet=2) and decide([], mon, 2, True) and decide([(mon, titled, False)], mon, 3, True), \
        "presenting counts anywhere; a game Windows knows of, only where it is in front"
    left = (-2560, -200, 0, 1240)
    assert decide([(left, bare, False)], left) and not decide([(mon, bare, False)], left), "a monitor on the left: its own numbers"
    assert counts("Chrome_WidgetWin_1", 0) and not any((counts("Progman", 0), counts("Windows.UI.Core.CoreWindow", 0), counts("x", EX_TOOL), counts("x", EX_TRANSPARENT),
                                                        counts("x", EX_NOACTIVATE), counts("x", 0, visible=False), counts("x", 0, iconic=True),
                                                        counts("x", 0, cloaked=True), counts("x", 0, own=True))), "what can never be the full-screen app"
    claude, flow, nvidia = (0x280100, 0x15C70000), (0x82800A8, 0x14000000), (0x8080080, 0x94000000)  # (this PC's own windows, 2026-12-24)
    assert solid(*claude, 255) and solid(0x100, 0x15CF0000, None) and not solid(*claude, 200) and not solid(*claude, None) and not solid(*nvidia, 255), \
        "what hides a window under it: an ordinary one, never a see-through one"
    assert not counts("Chrome_WidgetWin_1", flow[0]) and not counts("CEF-OSC-WIDGET", nvidia[0]), "an overlay hides nothing"
    assert behind(0) is False and behind(123456789) is False, "a window that isn't there is behind nothing"
    monday, second = (300, 100, 1594, 922), (2100, 100, 3394, 922)
    assert covers(work, monday) and covers(monday, monday) and not covers((0, 0, 1593, 1032), monday) and not covers((300, 101, 1920, 1032), monday) \
        and not covers(work, second), "all of it must be covered: one pixel in sight, or on a second screen, and it goes on moving"
    assert over(0) in (True, False) and over(123456789) in (True, False) and button_down() in (True, False), "the real reading: a bool, whatever it is asked about"
    if sys.platform == "win32":
        hwnd = ctypes.windll.user32.GetDesktopWindow()
        from . import computer
        real, seen = computer.locked, []
        for computer.locked in (lambda: True, lambda: False):
            seen.append(behind(hwnd))
        computer.locked = real
        assert seen == [True, False], f"locked: nobody sees it; unlocked: in sight: {seen}"
        over(hwnd)
        t0 = time.perf_counter()
        for _ in range(20):
            now = over(hwnd)
        print(f"ok: full screen now: {now}{f' ({by})' if now else ''}; one look takes {(time.perf_counter() - t0) / 20 * 1000:.2f} ms")
    else:
        print("ok: the rule; nothing to read on this OS")
