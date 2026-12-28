"""Monday Core. An installed Monday (installer/build.py) brings its own Python (python\\) and packages (lib\\) beside its app folder, and fetches its large
parts there on the owner's click (parts\\, core/parts.py): on the path for every part of it (python -m core, core.desktop, the self-checks self-repair runs).
The repo has neither folder, and this does nothing there."""
import os
import sys

# numpy's OpenBLAS sets aside a buffer for every CPU thread when it loads: +492 MB of private memory in each process that imports numpy on this
# 16-thread PC (measured 2026-12-08: Core held 909 MB); capped at one thread, 10 MB. Monday's own numpy work is small, and its heavy work runs on
# threads of its own (OpenCV, ONNX Runtime, CTranslate2). The owner's own value wins; probes.worker_env keeps Monday's cap out of their agents.
if "OPENBLAS_NUM_THREADS" not in os.environ:
    os.environ["OPENBLAS_NUM_THREADS"] = os.environ["MONDAY_BLAS_CAP"] = "1"

# Windows 11 keeps a program without a window in front on the slow economy cores, however idle the fast ones are, and Monday's Core, ear and voice have none: the same
# work took them four times as long (12th-gen i7, 2026-12-27: 5,511 rounds against 22,119). This asks for the full speed; priorities stay as they are, so what the
# owner has in front still goes first. MONDAY_ECO=1 leaves it to Windows; one that doesn't know the call says no, and nothing changes.
if sys.platform == "win32" and os.environ.get("MONDAY_ECO") != "1":
    import ctypes
    _k = ctypes.WinDLL("kernel32")
    _k.GetCurrentProcess.restype = ctypes.c_void_p
    _k.SetProcessInformation(ctypes.c_void_p(_k.GetCurrentProcess()), 4, (ctypes.c_ulong * 3)(1, 1, 0), 12)  # (ProcessPowerThrottling: version 1, execution speed, off)

# What Monday's large folders sit in (voice, models, its browser's profile): E:\monday here, else where it was installed. MONDAY_PLACE: a copy under test uses these
PLACE = os.environ.get("MONDAY_PLACE") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BUNDLED = os.path.normcase(sys.base_exec_prefix) == os.path.normcase(os.path.join(PLACE, "python"))  # it runs on the Python its setup brought
for _d in ("lib", "parts"):
    _d = os.path.join(PLACE, _d)
    if os.path.isdir(_d):
        import site
        site.addsitedir(_d)  # (after the PC's own: theirs first, if it has them; its .pth files too, pywin32's)


def port_free(port):
    """Does nobody on this PC hold this port? Asked by taking it for a moment, 0.6 ms: a knock at a closed one lasts 2 s on Windows (it tries three times), and every start
    of Monday knocked at its own twice, 2.5 s for nothing (2026-12-27). Only for a start: a Core about to take the port could meet it held. "No" may be a connection
    still ending there: knock then."""
    import socket
    with socket.socket() as s:
        if sys.platform == "win32":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)  # (else a port held on every address would look free)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False
