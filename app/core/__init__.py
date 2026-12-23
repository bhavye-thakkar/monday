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

# What Monday's large folders sit in (voice, models, its browser's profile): E:\monday here, else where it was installed. MONDAY_PLACE: a copy under test uses these
PLACE = os.environ.get("MONDAY_PLACE") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BUNDLED = os.path.normcase(sys.base_exec_prefix) == os.path.normcase(os.path.join(PLACE, "python"))  # it runs on the Python its setup brought
for _d in ("lib", "parts"):
    _d = os.path.join(PLACE, _d)
    if os.path.isdir(_d):
        import site
        site.addsitedir(_d)  # (after the PC's own: theirs first, if it has them; its .pth files too, pywin32's)
