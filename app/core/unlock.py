"""The owner's locked PC, unlocked for them (docs/adr/0072; the owner, 2026-12-28: "we can open the locked pc too and the password will come from .env").

Windows' lock screen is a desktop of its own that no ordinary program can see or type into, Monday included. A program of Windows' own account can: that is how remote help programs
do it. So this file is two things:
- for Core: is it set up, set it up (Windows asks the owner), ask for the unlocking and say how it went. Core reads the line only to see that something stands there and to blot it out
  of whatever Monday keeps; it hands on the file's path, never the password.
- the helper: a copy of this very file in Program Files, where only an administrator may write, run by a task of Windows' own account. It reads the one line MONDAY_PC_PASSWORD of the
  .env it was set up with and types it on the lock screen, once, and only there.
Standard library only: the helper runs without anything of Monday's (python -I -S)."""
import ctypes
import hashlib
import os
import re
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path
from xml.sax.saxutils import escape

NAME = "MONDAY_PC_PASSWORD"
TASK = "Monday unlock"
DONE, READY, NO_LINE, NO_SCREEN, NOT_TAKEN, NO_SESSION, NO_PYTHON, NOT_MADE, INTERRUPTED, AGAIN, CHANGED, OPEN_ENV, SLOW = 0, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21
TRY_S = 45  # the longest one try takes, Python's start and Windows' own animation in it
TRIES = 3   # refused passwords in an hour, whatever changed in .env meanwhile: Windows locks the account after ten
SOURCE = globals().get("BYTES") or Path(__file__).read_bytes()  # this file as this process began: what the owner's yes installs, whatever is written into it later

WIN = sys.platform == "win32"
if WIN:
    kernel32, user32 = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("user32", use_last_error=True)
    advapi32, wts, shell32 = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("wtsapi32", use_last_error=True), ctypes.WinDLL("shell32", use_last_error=True)
    for f, args, res in ((kernel32.GetCurrentProcess, (), wintypes.HANDLE), (kernel32.CloseHandle, (wintypes.HANDLE,), wintypes.BOOL), (kernel32.LocalFree, (ctypes.c_void_p,), ctypes.c_void_p),
                         (kernel32.WTSGetActiveConsoleSessionId, (), wintypes.DWORD), (kernel32.WaitForSingleObject, (wintypes.HANDLE, wintypes.DWORD), wintypes.DWORD),
                         (kernel32.GetExitCodeProcess, (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)), wintypes.BOOL), (kernel32.TerminateProcess, (wintypes.HANDLE, wintypes.UINT), wintypes.BOOL),
                         (advapi32.OpenProcessToken, (wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)), wintypes.BOOL),
                         (advapi32.DuplicateTokenEx, (wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.POINTER(wintypes.HANDLE)), wintypes.BOOL),
                         (advapi32.SetTokenInformation, (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD), wintypes.BOOL),
                         (advapi32.GetTokenInformation, (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)), wintypes.BOOL),
                         (advapi32.ConvertSidToStringSidW, (ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)), wintypes.BOOL),
                         (advapi32.LookupPrivilegeValueW, (wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p), wintypes.BOOL),
                         (advapi32.AdjustTokenPrivileges, (wintypes.HANDLE, wintypes.BOOL, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p), wintypes.BOOL),
                         (advapi32.CreateProcessAsUserW, (wintypes.HANDLE, wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p,
                                                          wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p), wintypes.BOOL),
                         (advapi32.GetFileSecurityW, (wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)), wintypes.BOOL),
                         (advapi32.SetFileSecurityW, (wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p), wintypes.BOOL),
                         (advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW, (ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p), wintypes.BOOL),
                         (advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW, (wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p), wintypes.BOOL),
                         (wts.WTSQuerySessionInformationW, (wintypes.HANDLE, wintypes.DWORD, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD)), wintypes.BOOL),
                         (wts.WTSFreeMemory, (ctypes.c_void_p,), None), (user32.OpenDesktopW, (wintypes.LPCWSTR, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD), wintypes.HANDLE),
                         (user32.OpenInputDesktop, (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD), wintypes.HANDLE), (user32.SetThreadDesktop, (wintypes.HANDLE,), wintypes.BOOL),
                         (user32.GetUserObjectInformationW, (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p), wintypes.BOOL),
                         (user32.CloseDesktop, (wintypes.HANDLE,), wintypes.BOOL), (user32.SendInput, (wintypes.UINT, ctypes.c_void_p, ctypes.c_int), wintypes.UINT),
                         (shell32.ShellExecuteExW, (ctypes.c_void_p,), wintypes.BOOL),
                         (shell32.SHGetFolderPathW, (wintypes.HWND, ctypes.c_int, wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR), ctypes.c_long)):
        f.argtypes, f.restype = args, res


class _Info(ctypes.Structure):  # WTSINFOEXW, level 1
    _fields_ = [("level", wintypes.DWORD), ("id", wintypes.ULONG), ("state", ctypes.c_int), ("flags", wintypes.LONG), ("station", wintypes.WCHAR * 33), ("user", wintypes.WCHAR * 21), ("domain", wintypes.WCHAR * 18),
                ("times", wintypes.LARGE_INTEGER * 5), ("counts", wintypes.DWORD * 6)]


class _Info8(ctypes.Structure):  # (the part after `level` begins at 8: it holds eight-byte numbers)
    _fields_ = [("level", wintypes.DWORD), ("pad", wintypes.DWORD)] + _Info._fields_[1:]


class _Input(ctypes.Structure):
    class _U(ctypes.Union):
        class _K(ctypes.Structure):
            _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]

        class _M(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]
        _fields_ = [("k", _K), ("m", _M)]
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


class _Startup(ctypes.Structure):  # STARTUPINFOW
    _fields_ = [("cb", wintypes.DWORD), ("r1", wintypes.LPWSTR), ("desktop", wintypes.LPWSTR), ("title", wintypes.LPWSTR), ("nums", wintypes.DWORD * 8), ("show", wintypes.WORD), ("r2", wintypes.WORD),
                ("r3", ctypes.c_void_p), ("std", wintypes.HANDLE * 3)]


class _Execute(ctypes.Structure):  # SHELLEXECUTEINFOW
    _fields_ = [("cb", wintypes.DWORD), ("mask", wintypes.ULONG), ("hwnd", wintypes.HWND), ("verb", wintypes.LPCWSTR), ("file", wintypes.LPCWSTR), ("args", wintypes.LPCWSTR), ("folder", wintypes.LPCWSTR),
                ("show", ctypes.c_int), ("inst", ctypes.c_void_p), ("idlist", ctypes.c_void_p), ("cls", wintypes.LPCWSTR), ("key", ctypes.c_void_p), ("hot", wintypes.DWORD), ("icon", ctypes.c_void_p),
                ("process", wintypes.HANDLE)]


class _Process(ctypes.Structure):
    _fields_ = [("process", wintypes.HANDLE), ("thread", wintypes.HANDLE), ("pid", wintypes.DWORD), ("tid", wintypes.DWORD)]


# -- both ----------------------------------------------------------------------------------------------------------------------------------------
def password(env):
    """The line's value as it stands (one pair of quotes round it taken off), None: no such line, or nothing after the =."""
    got = None
    try:
        for line in Path(env).read_text("utf-8-sig").splitlines():
            if m := re.match(rf"\s*(?:export\s+)?{NAME}\s*=(.*)$", line):
                v = m[1].strip()
                got = (v[1:-1] if len(v) > 1 and v[0] == v[-1] and v[0] in "\"'" else v) or got
    except (OSError, UnicodeDecodeError):
        return None
    return got


def state(session=0xFFFFFFFF):
    """(locked: True, False, None when Windows doesn't say; whose session it is). The lock itself, not a window that asks for an administrator's yes."""
    buf, n = ctypes.c_void_p(), wintypes.DWORD()
    if not WIN or not wts.WTSQuerySessionInformationW(None, session, 25, ctypes.byref(buf), ctypes.byref(n)):
        return None, ""
    try:
        i = ctypes.cast(buf, ctypes.POINTER(_Info8)).contents
        return {0: True, 1: False}.get(i.flags), i.user
    finally:
        wts.WTSFreeMemory(buf)


# -- the helper, as Windows' own account ---------------------------------------------------------------------------------------------------------
def _token(rights):
    t = wintypes.HANDLE()
    advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), rights, ctypes.byref(t))
    return t


def serve(env, who):
    """In Windows' own session: the console's session must be the owner's; the typing is done by a second process in that session, on the lock screen's desktop."""
    if not password(env):
        return NO_LINE
    s = wintypes.DWORD(kernel32.WTSGetActiveConsoleSessionId())
    locked, user = state(s.value)
    if locked is None or user.lower() != who.lower()[:20]:
        return NO_SESSION
    mine, theirs = _token(0xF01FF), wintypes.HANDLE()
    for name in ("SeTcbPrivilege", "SeAssignPrimaryTokenPrivilege", "SeIncreaseQuotaPrivilege"):
        p = (wintypes.DWORD * 4)(1, 0, 0, 2)  # (one privilege, its number, on)
        if advapi32.LookupPrivilegeValueW(None, name, ctypes.byref(p, 4)):
            advapi32.AdjustTokenPrivileges(mine, False, p, 0, None, None)
    if not advapi32.DuplicateTokenEx(mine, 0x02000000, None, 2, 1, ctypes.byref(theirs)) or not advapi32.SetTokenInformation(theirs, 12, ctypes.byref(s), 4):
        return NO_SCREEN
    si, pi = _Startup(cb=ctypes.sizeof(_Startup), desktop="winsta0\\Winlogon"), _Process()
    line = ctypes.create_unicode_buffer(subprocess.list2cmdline([sys.executable, "-I", "-S", str(Path(__file__).resolve()), "type", env]))
    if not advapi32.CreateProcessAsUserW(theirs, None, line, None, None, False, 0x08000000, None, None, ctypes.byref(si), ctypes.byref(pi)):
        return NO_SCREEN
    code = wintypes.DWORD(NO_SCREEN)
    if kernel32.WaitForSingleObject(pi.process, (TRY_S - 3) * 1000):
        kernel32.TerminateProcess(pi.process, SLOW)
        kernel32.WaitForSingleObject(pi.process, 2000)
    kernel32.GetExitCodeProcess(pi.process, ctypes.byref(code))
    return code.value


def _on_input():
    """This thread put on the desktop that gets the keys now -> its name ("Winlogon": the lock screen), ""."""
    h = user32.OpenInputDesktop(0, False, 0x10000000)
    if not h or not user32.SetThreadDesktop(h):
        return ""
    name = ctypes.create_unicode_buffer(64)
    user32.GetUserObjectInformationW(h, 2, name, ctypes.sizeof(name), None)
    return name.value


def _press(vk=0, char=0, hold=0):
    """One key, or one character whatever the keyboard's language; `hold`: a key held meanwhile."""
    keys = [(hold, 0, 0)] * bool(hold) + [(vk, char, 4 if char else 0), (vk, char, 6 if char else 2)] + [(hold, 0, 2)] * bool(hold)
    row = (_Input * len(keys))(*[_Input(1, _Input._U(k=_Input._U._K(v, c, f, 0, 0))) for v, c, f in keys])
    return user32.SendInput(len(keys), row, ctypes.sizeof(_Input)) == len(keys)


def strokes(pw):
    """The password as key strokes: digits as the keys they are (a PIN's box counts them), everything else as characters (no Caps Lock, no keyboard language in between)."""
    units = pw.encode("utf-16-le")
    return [{"vk": ord(c)} if c in "0123456789" else {"char": ord(c)} for c in map(chr, (int.from_bytes(units[i:i + 2], "little") for i in range(0, len(units), 2)))]


def _keep(kept, rows):
    kept.write_text("".join(f"{at} {stamp}\n" for at, stamp in rows[-TRIES:]), "ascii")


def type_it(env, on=_on_input, press=_press, locked=lambda: state()[0], wait=time.sleep, kept=None):
    """On the owner's screen: the lock screen's picture is lifted, its box emptied, the password typed, Enter. Before every key: is it still the lock screen, and locked? Else no Enter:
    half a password is a wrong one. One that was typed and didn't open the PC isn't typed again until .env changes (`kept`, beside the helper, where only it can write), and TRIES an
    hour at most: Windows locks the account after some wrong ones, whoever starts this."""
    kept = kept or Path(__file__).resolve().parent / "tried"
    if locked() is False:  # (asked while it is open: could it be done?)
        kept.unlink(missing_ok=True)
        return READY
    pw = password(env)
    if not pw:
        return NO_LINE
    now, stamp, past = int(time.time()), os.stat(env).st_mtime_ns, [tuple(map(int, x.split())) for x in kept.read_text("ascii").splitlines()] if kept.exists() else []
    if any(s == stamp for _at, s in past) or sum(now - at < 3600 for at, _s in past) >= TRIES:
        return AGAIN
    for pause in (0.8, 1.2):  # (the first key wakes the screen, the second lifts the picture; a space typed into the box is taken out below)
        on()
        press(vk=0x20)
        wait(pause)
    for _ in range(9):
        if on() == "Winlogon":  # (while its picture is up, the lock screen is an app on the ordinary desktop)
            break
        wait(0.5)
    else:
        return NO_SCREEN
    wait(1.0)  # (the box comes, and takes the keys, a moment after the desktop: a first letter lost is a wrong password)
    there = lambda: on() == "Winlogon" and locked() is True  # noqa: E731  (Windows asks an administrator's yes on that desktop too)
    empty = lambda: press(vk=0x41, hold=0x11) and press(vk=0x08)  # noqa: E731
    if not there():
        return DONE if locked() is False else NO_SCREEN
    _keep(kept, [*past, (now, stamp)])  # (before the first key: whatever ends this program, it counts)
    empty()
    for k in strokes(pw):
        if not there() or not press(**k):
            break
        wait(0.02)
    else:
        if there():  # (a PIN goes in with its last digit: no Enter into what is open by then)
            press(vk=0x0D)
        for _ in range(60):
            if locked() is False:
                kept.unlink(missing_ok=True)
                return DONE
            wait(0.25)
        return NOT_TAKEN
    for _ in range(4):  # stopped in the middle: nothing was sent, and nothing is left in the box
        if locked() is False:
            break
        if there():
            empty()
            break
        wait(0.5)
    _keep(kept, past)
    return DONE if locked() is False else INTERRUPTED


# -- setting it up, as an administrator (Windows asks the owner) ---------------------------------------------------------------------------------
def _folder(which=0x26):  # (Program Files as Windows says it, not as a variable does)
    buf = ctypes.create_unicode_buffer(260)
    shell32.SHGetFolderPathW(None, which, None, 0, buf)
    return Path(buf.value)


def home():
    return _folder() / "Monday unlock"


def python():
    """The Python the helper runs with: only one in Program Files, where no ordinary program can put its own words into what then runs as Windows itself."""
    p = Path(sys.base_prefix) / "pythonw.exe"
    return p if p.is_file() and _folder() in p.resolve().parents else None


def task(py, script, env, who):
    """The task as Windows writes it: only when asked, on battery too, one at a time, a minute at most."""
    say = escape(subprocess.list2cmdline(["-I", "-S", str(script), "serve", str(env), who]))
    return ('<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task"><RegistrationInfo><Description>Types the owner\'s password on the lock screen when they ask Monday '
            'to unlock this PC. Say “turn off unlocking” to Monday to take it away.</Description></RegistrationInfo><Principals><Principal id="A"><UserId>S-1-5-18</UserId><RunLevel>HighestAvailable'
            '</RunLevel></Principal></Principals><Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>'
            '<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries><AllowStartOnDemand>true</AllowStartOnDemand><ExecutionTimeLimit>PT1M</ExecutionTimeLimit><Priority>4</Priority></Settings>'
            f'<Actions Context="A"><Exec><Command>{escape(str(py))}</Command><Arguments>{say}</Arguments></Exec></Actions></Task>')


def rights(sid):
    """Who may do what with the task: Windows and administrators everything, the owner's own account look at it and start it, nobody else anything."""
    return f"O:BAG:SYD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;GRGX;;;{sid})"


def _powershell(words):
    """Windows' own PowerShell with Windows' own modules: left to itself it looks in the owner's Documents first, where any program of theirs could have put a `New-Object` of its own."""
    ps = _folder(0x25) / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command", words], capture_output=True, creationflags=0x08000000, timeout=60,
                          env={"SystemRoot": str(_folder(0x24)), "PSModulePath": str(ps.parent / "Modules")}).returncode


def others(path, sid):
    """The accounts beside the owner's, Windows' own and the administrators' that may do anything with a file."""
    n, s = wintypes.DWORD(), ctypes.c_void_p()
    advapi32.GetFileSecurityW(str(path), 4, None, 0, ctypes.byref(n))
    buf = ctypes.create_string_buffer(max(n.value, 1))
    if not advapi32.GetFileSecurityW(str(path), 4, buf, n, ctypes.byref(n)) or not advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(buf, 1, 4, ctypes.byref(s), None):
        raise OSError(f"Windows didn't say who may read {path}")
    try:
        said = ctypes.wstring_at(s)
    finally:
        kernel32.LocalFree(s)
    return ["everyone"] if "NO_ACCESS_CONTROL" in said else [w for kind, w in re.findall(r"\((\w+);[^;]*;[^;]*;[^;]*;[^;]*;([^;)]+)", said) if kind == "A" and w not in ("SY", "BA", "OW", sid)]


def close(path, sid):
    """A file only the owner, Windows and administrators may read or change from now on -> is it so?"""
    s = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(f"D:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;{sid})", 1, ctypes.byref(s), None):
        return False
    try:
        return bool(advapi32.SetFileSecurityW(str(path), 0x80000004, s)) and not others(path, sid)
    finally:
        kernel32.LocalFree(s)


def _register(xml, sid, flag=2):
    """The task handed to Windows, made anew: one of that name which somebody else made first goes (flag 1: only looked at)."""
    q = lambda s: "'" + str(s).replace("'", "''") + "'"  # noqa: E731
    return _powershell(f"$ErrorActionPreference='Stop'; $s=New-Object -ComObject Schedule.Service; $s.Connect(); $x=[IO.File]::ReadAllText({q(xml)}); $f=$s.GetFolder('\\'); "
                       + (f"try{{$f.DeleteTask({q(TASK)},0)}}catch{{}}; " if flag != 1 else "") +
                       f"[void]$f.RegisterTask({q(TASK)},$x,{flag},$null,$null,5,{q(rights(sid))})")


def install(env, who, sid):
    if not (py := python()):
        return NO_PYTHON
    if not close(env, sid):  # (a drive's root lets every account of the PC in, another program's helper accounts too)
        return OPEN_ENV
    here = home()
    here.mkdir(exist_ok=True)
    (here / "unlock.py").write_bytes(SOURCE)
    (here / "task.xml").write_text(task(py, here / "unlock.py", env, who), "utf-8")
    return DONE if _register(here / "task.xml", sid) == 0 else NOT_MADE


def remove():
    subprocess.run([str(_folder(0x25) / "schtasks.exe"), "/Delete", "/TN", TASK, "/F"], capture_output=True, creationflags=0x08000000, timeout=30)
    for f in ("unlock.py", "task.xml", "tried"):
        (home() / f).unlink(missing_ok=True)
    if home().is_dir():
        home().rmdir()
    return DONE


# -- Core's side ---------------------------------------------------------------------------------------------------------------------------------
def set_up():
    """True: ready to be asked. False: it isn't the one this Monday brings. None: not there."""
    try:
        return (home() / "unlock.py").read_bytes() == SOURCE
    except OSError:
        return None


def _me():
    """The owner's account as Windows writes it (its SID)."""
    n, t = wintypes.DWORD(), _token(8)
    advapi32.GetTokenInformation(t, 1, None, 0, ctypes.byref(n))
    buf, out = ctypes.create_string_buffer(n.value), ctypes.c_void_p()
    if not advapi32.GetTokenInformation(t, 1, buf, n, ctypes.byref(n)) or not advapi32.ConvertSidToStringSidW(ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.byref(out)):
        raise OSError("Windows didn't say whose account this is")
    kernel32.CloseHandle(t)
    try:
        return ctypes.wstring_at(out)
    finally:
        kernel32.LocalFree(out)


# What runs with the owner's yes: this file read once, and only if it is still the one Monday began with (any program of the owner's, and other accounts, can write into its folder)
FIRST = ("import hashlib,sys;b=open(sys.argv[1],'rb').read();sys.argv[0]=sys.argv.pop(1);hashlib.sha256(b).hexdigest()==sys.argv.pop(1) or sys.exit(%d);"
         "exec(compile(b,sys.argv[0],'exec'),{'__name__':'__main__','__file__':sys.argv[0],'BYTES':b})" % CHANGED)


def _first(*args):
    return ["-I", "-S", "-c", FIRST, str(Path(__file__).resolve()), hashlib.sha256(SOURCE).hexdigest(), *args]


def ask_windows(what, env=None, wait=90, verb="runas"):
    """Set up, or taken away: Windows' own window asks the owner, and only their yes there does it -> how it went (one of the numbers above), None: they said no."""
    if what == "install" and not python():
        return NO_PYTHON
    line = subprocess.list2cmdline(_first(what, *([str(env), state()[1], _me()] if what == "install" else [])))
    x = _Execute(cb=ctypes.sizeof(_Execute), mask=0x40, verb=verb, file=str(python() or Path(sys.base_prefix) / "pythonw.exe"), args=line)  # (0x40: its process, to wait for it)
    if not shell32.ShellExecuteExW(ctypes.byref(x)):
        return None
    if not x.process:
        return SLOW
    try:
        code = wintypes.DWORD(SLOW)
        if not kernel32.WaitForSingleObject(x.process, wait * 1000):
            kernel32.GetExitCodeProcess(x.process, ctypes.byref(code))
        return code.value
    finally:
        kernel32.CloseHandle(x.process)


def _task():
    """The task as Windows holds it, None: not there."""
    import pythoncom
    from win32com.client import Dispatch
    pythoncom.CoInitialize()
    s = Dispatch("Schedule.Service")
    s.Connect()
    try:
        return s.GetFolder("\\").GetTask(TASK)
    except pythoncom.com_error:
        return None


def run():
    """The helper asked once -> how it went (one of the numbers above). While the PC is open it types nothing: READY says that it could."""
    t = _task()
    if t is None:
        return NOT_MADE
    before = t.LastRunTime
    t.Run("")
    end = time.monotonic() + TRY_S + 5
    while time.monotonic() < end:
        time.sleep(0.2)
        t = _task()
        if t is not None and t.State != 4 and t.LastRunTime != before and t.LastTaskResult not in (267009, 267011):
            return t.LastTaskResult
    return SLOW


def _check():
    import tempfile
    d = Path(tempfile.mkdtemp(prefix="monday-unlock-"))
    env = d / ".env"
    for text, want in ((f"A=1\n{NAME}=Kite7-Lamp3\nB=2", "Kite7-Lamp3"), (f"{NAME} = \"Kite 7 # Lamp\" \n", "Kite 7 # Lamp"), (f"# {NAME}=no\n{NAME}=\n", None), (f"export {NAME}='4821'", "4821"),
                       (f"{NAME}='\n", "'"), (f"{NAME}_OLD=no\n", None), ("", None), (f"\ufeff{NAME}=é☃", "é☃")):
        env.write_text(text, "utf-8")
        assert password(env) == want, (text, password(env))
    assert password(d / "none") is None
    assert strokes("4a!") == [{"vk": 52}, {"char": 97}, {"char": 33}] and len(strokes("😀")) == 2
    assert ctypes.sizeof(_Input) == (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28) and _Info8.flags.offset == 16 and _Info8.user.offset == 86

    env.write_text(f"{NAME}=4821", "utf-8")

    kept = d / "tried"

    def screen(names=("Winlogon",), opens=None, dead=False, lock=()):
        """A stand-in for the lock screen: what is typed on it, and when it opens. lock: what Windows says of the lock, first of all."""
        typed, now, first = [], iter(names), iter(lock)
        box = {"name": "", "locked": True}

        def on():
            box["name"] = next(now, names[-1])
            return box["name"]

        def press(vk=0, char=0, hold=0):
            typed.append((box["name"], hold, chr(char) if char else vk))
            if opens and typed and len([1 for _n, h, k in typed if not h and k in range(48, 58)]) >= opens:
                box["locked"] = False
            return not dead
        return typed, dict(on=on, press=press, locked=lambda: next(first, box["locked"]), wait=lambda s: None, kept=kept)
    typed, k = screen(opens=4)
    assert type_it(env, **k) == DONE and [x[2] for x in typed] == [32, 32, 0x41, 8, 52, 56, 50, 49], ("a PIN: in with its last digit, no Enter after it", typed)
    assert not kept.exists(), "it opened: nothing is held against the next time"
    typed, k = screen()
    assert type_it(env, **k) == NOT_TAKEN and [x[2] for x in typed][-1] == 0x0D and [x[2] for x in typed].count(52) == 1, "typed once, never again"
    typed, k = screen()
    assert type_it(env, **k) == AGAIN and not typed, "whoever starts it, a refused one isn't typed again"
    for n in (1, 2, 3):
        os.utime(env, (n, n))
        typed, k = screen()
        assert (type_it(env, **k), bool(typed)) == ((NOT_TAKEN, True) if n < TRIES else (AGAIN, False)), ("changed: tried again, three in an hour at most", n)
    assert type_it(env, **screen(lock=(False,))[1]) == READY and not kept.exists(), "asked while the PC is open: it may try again"
    typed, k = screen(names=("Default",))
    assert type_it(env, **k) == NO_SCREEN and [x[2] for x in typed] == [32, 32], ("nothing but the waking key where it isn't the lock screen", typed)
    w = ("Winlogon",) * 6
    for names, lock, after in (((*w, "Default"), (), []), ((*w, "Default", "Winlogon"), (), [0x41, 8]), (("Winlogon",), (True, True, True, True, None), [0x41, 8])):
        typed, k = screen(names=names, lock=lock)
        assert type_it(env, **k) == INTERRUPTED and [x[2] for x in typed][4:] == [52, 56, *after], ("half of it is never sent: no Enter, and the box is emptied once it is back", names, typed)
        assert not kept.read_text("ascii"), "nothing was sent: no try"
    typed, k = screen(dead=True)
    assert type_it(env, **k) == INTERRUPTED and 0x0D not in [x[2] for x in typed]
    typed, k = screen(lock=(None,) * 9)
    assert type_it(env, **k) == NO_SCREEN and [x[2] for x in typed] == [32, 32], "Windows doesn't say whether it is locked: an administrator's yes is asked on such a desktop too"
    env.write_text("", "utf-8")
    assert type_it(env, **screen()[1]) == NO_LINE and type_it(env, locked=lambda: False, press=None, kept=kept) == READY
    if WIN:
        locked, who = state()
        assert locked in (True, False) and who, (locked, who)
        assert serve(env, who) == NO_LINE and _me().startswith("S-1-5-21-") and _folder().is_dir() and home().name == "Monday unlock"
        (d / "task.xml").write_text(task(python() or "C:\\Program Files\\Python\\pythonw.exe", home() / "unlock.py", 'E:\\a "b" & c\\.env', who), "utf-8")
        import xml.etree.ElementTree as ET
        assert "serve" in ET.parse(d / "task.xml").getroot().find(".//{*}Arguments").text
        assert set_up() in (True, False, None)
        assert close(env, _me()) and not others(env, _me()) and others(env, "S-1-0-0") == [_me()], "the .env: its owner's alone"
        env.write_text("A=1", "utf-8")
        assert env.read_text("utf-8") == "A=1" and not others(env, _me()), "written again, it stays so"
        py = lambda a: subprocess.run([sys.executable, *a], capture_output=True, timeout=30, creationflags=0x08000000).returncode  # noqa: E731
        assert py(_first("type", str(env))) in (READY, NO_LINE), "this very file: it runs"  # (no line in that .env: not a key, locked or not)
        a = _first("type", str(env))
        assert py([*a[:5], "0" * 64, *a[6:]]) == CHANGED, "another one than Monday began with: nothing of it runs"
        globals()["_first"], real = lambda *a: ["-I", "-S", "-c", "import sys;sys.exit(10)"], _first
        try:
            assert ask_windows("remove", verb="open") == 10
        finally:
            globals()["_first"] = real
        assert _powershell("if($env:PSModulePath -like '*Documents*'){exit 3}; [void](New-Object -ComObject Schedule.Service).Connect(); exit 7") == 7, "Windows' own modules only"
    print("unlock self-check: OK (the line of .env, one try, only on the lock screen, the task's words)")


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["serve"]:
        sys.exit(serve(*a[1:3]))
    elif a[:1] == ["type"]:
        sys.exit(type_it(a[1]))
    elif a[:1] == ["install"]:
        sys.exit(install(*a[1:4]))
    elif a[:1] == ["remove"]:
        sys.exit(remove())
    else:
        _check()
