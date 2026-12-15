"""Monday Core. An installed Monday (installer/build.py) brings its own Python packages in lib\\, beside its app folder: on the path for every
part of it (python -m core, core.desktop, the self-checks self-repair runs). The repo has none, and this does nothing there."""
import os

# numpy's OpenBLAS sets aside a buffer for every CPU thread when it loads: +492 MB of private memory in each process that imports numpy on this
# 16-thread PC (measured 2026-12-08: Core held 909 MB); capped at one thread, 10 MB. Monday's own numpy work is small, and its heavy work runs on
# threads of its own (OpenCV, ONNX Runtime, CTranslate2). The owner's own value wins; probes.worker_env keeps Monday's cap out of their agents.
if "OPENBLAS_NUM_THREADS" not in os.environ:
    os.environ["OPENBLAS_NUM_THREADS"] = os.environ["MONDAY_BLAS_CAP"] = "1"

_LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "lib")
if os.path.isdir(_LIB):
    import site
    site.addsitedir(_LIB)  # (after the PC's own: theirs first, if it has them; its .pth files too, pywin32's)
