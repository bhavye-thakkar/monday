"""What Monday's setup leaves out because it is large (docs/adr/0063): its ear, meeting notes, its natural voice and the camera's names. Each is fetched once, on the
owner's click (the welcome, or Settings > Voice), from an address written here with its size and its SHA-256: nothing that doesn't match is ever used. Files wait in
data/tmp/parts and a fetch that was stopped or cut goes on from there. Models go beside the app (voice, models), Python packages into parts, which
core/__init__.py puts on the path. A PC with its own voice environment (E:\\monday\\voice\\env here) has those packages already.

    python -m core.parts        its self-check (a local server, no internet)
"""
import asyncio
import hashlib
import importlib
import importlib.util
import os
import shutil
import site
import sys
import time
import zipfile
from pathlib import Path

import httpx

from . import PLACE

HOME, PARTS_DIR = Path(PLACE), Path(PLACE) / "parts"
TMP = Path(__file__).resolve().parent.parent / "data" / "tmp" / "parts"
TRIES, SPARE, UNPACK = 5, 500_000_000, 4  # tries a file (1, 2, 4, 8 s between); room left free on the disk; what a package takes unpacked, in its own sizes
PY, HF, GH = "https://files.pythonhosted.org/packages/", "https://huggingface.co/", "https://github.com/"
WHEELS = {  # name: (address, bytes, SHA-256). av is 18.1.1: PyPI withdrew 18.1.0 for memory corruption
    "faster_whisper": (PY + "05/99/49ee85903dee060d9f08297b4a342e5e0bcfca2f027a07b4ee0a38ab13f9/faster_whisper-1.2.1-py3-none-any.whl", 1118909,
        "79a66ad50688c0b794dd501dc340a736992a6342f7f95e5811be60b5224a26a7"),
    "ctranslate2": (PY + "15/99/7c3e8d0b8527acc4ed18ddc97f96d70928a672faba37d60cea1fe7bc831e/ctranslate2-4.8.3-cp314-cp314-win_amd64.whl", 19485275,
        "03b0ad8c6325f142341a7a7431b5ab693b51f43918be1c116b80ebb6e3c1f85e"),
    "av": (PY + "a7/7a/0fbac30a189599d32a9cb8439b38b95521c091e041c3736d2a0c947c7f10/av-18.1.1-cp311-abi3-win_amd64.whl", 28970805,
        "2f93f859e0705abe2958889ef08699db44a3ff11964e1bbe2a6beb95a680e248"),
    "soxr": (PY + "b0/4d/621e4150e4815246ad552d215a8a294a90143fedd19ee442cf82d3b3abc8/soxr-1.1.0-cp312-abi3-win_amd64.whl", 174357,
        "6ae2a174bffea94e8ead857dad85999d3f49f091774dbad5b046c0417d7092f4"),
    "soundfile": (PY + "ed/97/b39c18ac1df45e755ca22b8b00e872929da5d107998a207a5e4ac831bfda/soundfile-0.14.0-py2.py3-none-win_amd64.whl", 1021480,
        "299491d3499460fb1b74bb4bd78b57ffc2d243a5fafa7b6ec1b264875c78453e"),
    "onnxruntime": (PY + "6a/66/0bf4fdb9f58efa69cf4eddde24c72aebcc628d6ff1d67c9546145c6b9922/onnxruntime-1.31.0-cp314-cp314-win_amd64.whl", 15268709,
        "83e3dbcf6abc6189c4bdf7d329c07ba1133c88172134c266d84b4409aa3b9dbf"),
    "numpy": (PY + "df/ac/46de6dda46478f7942f839e094970be2d4a861e005c4b3bf07c92e291a09/numpy-2.4.6-cp314-cp314-win_amd64.whl", 12450334,
        "b507f5c4c1d508876d1819b6bf9a49d365b96320b5d4993426b33a23ca4b8261"),
    "scipy": (PY + "4b/39/f0e8ea762a764a9dc52aa7dabcfad51a354819de1f0d4652b6a1122424d6/scipy-1.17.1-cp314-cp314-win_amd64.whl", 37290984,
        "3877ac408e14da24a6196de0ddcace62092bfc12a83823e92e49e40747e52c19"),
    "tokenizers": (PY + "d1/6c/24f074c9a0efb98e61b20aafe6b2641922d5db24e447d5d6daffd9e17555/tokenizers-0.23.3-cp310-abi3-win_amd64.whl", 2872101,
        "1f0823bb00c5fdc98e487354d54dd55a03848d61a1a0bf29a68c77f24f3b26c3"),
    "huggingface_hub": (PY + "fc/16/963096d224b80909432dc16561a615fd33d2d13beef3ce4c63fa25e40867/huggingface_hub-1.33.0-py3-none-any.whl", 846435,
        "04e434b06e100eddbce9a6e817d72693a7884b10a79bd67ab48080d5c07eb899"),
    "fsspec": (PY + "fd/3c/6a2bf344106328fd04963664a60b9bb6496fc25df8e962fcdc1367285fb9/fsspec-2026.7.0-py3-none-any.whl", 206583,
        "b57ddbafedfaef7018c1ecab32aa200a9d7ca26b77965f64e48b70061249d279"),
    "filelock": (PY + "15/df/31098c5aeb4d966b553641472bd55fcf5fdfac953549894b8a765ba44e91/filelock-3.32.7-py3-none-any.whl", 100157,
        "65ff0d0190ea42038b32bda4b77834fb05be2cad4c5b9b01aa4dfb3614536e52"),
    "tqdm": (PY + "a7/03/921a3d3c75785aca9ebfbfcabfbc3a1be12e2ab5265deb026d55a5a3f83e/tqdm-4.70.1-py3-none-any.whl", 80199,
        "c293e525e6fef9c20e8728fd4612df02a0aa31bb5fe91ecd93e123b1b7bffa73"),
    "flatbuffers": (PY + "e8/2d/d2a548598be01649e2d46231d151a6c56d10b964d94043a335ae56ea2d92/flatbuffers-25.12.19-py2.py3-none-any.whl", 26661,
        "7634f50c427838bb021c2d66a3d1168e9d199b0607e6329399f04846d42e20b4"),
    "protobuf": (PY + "8a/55/b77bda4e5e5f5971fb51b07663694690e9afdb9402136c16a522bd621cad/protobuf-7.36.2-cp310-abi3-win_amd64.whl", 456514,
        "a300819d441e078a5608c0d3c709796bb548136058fda017ae51d425b44fd353"),
    "piper_tts": (PY + "12/9c/c736d1961cf9ce0655278731b9430df41892ca2ded7b09dabcb340612158/piper_tts-1.8.0-cp39-abi3-win_amd64.whl", 34119688,
        "5da9bfdb05dfe15da3536859d422e605483ffa6d2b3ec2c5b9593bae6b5aa6a4"),
    "opencv": (PY + "4a/90/b338326131ccb2aaa3c2c85d00f41822c0050139a4bfe723cfd95455bd2d/opencv_python_headless-4.13.0.92-cp37-abi3-win_amd64.whl", 40070414,
        "77a82fe35ddcec0f62c15f2ba8a12ecc2ed4207c17b0902c7a3151ae29f37fb6"),
}
FILES = {  # part: [(where under the install folder, address, bytes, SHA-256)]
    "ear": [
        ("voice/whisper-base.en/model.bin", HF + "Systran/faster-whisper-base.en/resolve/3d3d5dee26484f91867d81cb899cfcf72b96be6c/model.bin", 145216508,
         "2a166925539a16005f14ff328359f9b9adb9dc4fb631bb3b227526862e93e2ef"),
        ("voice/whisper-base.en/tokenizer.json", HF + "Systran/faster-whisper-base.en/resolve/3d3d5dee26484f91867d81cb899cfcf72b96be6c/tokenizer.json", 2128466,
         "929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df"),
        ("voice/whisper-base.en/vocabulary.txt", HF + "Systran/faster-whisper-base.en/resolve/3d3d5dee26484f91867d81cb899cfcf72b96be6c/vocabulary.txt", 422309,
         "ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf"),
        ("voice/whisper-base.en/config.json", HF + "Systran/faster-whisper-base.en/resolve/3d3d5dee26484f91867d81cb899cfcf72b96be6c/config.json", 2227,
         "f3bc3821e9fc76a27bae538e11ae5b677dcdd352b4600429ce7951d398569aeb"),
    ],
    "meetings": [
        ("voice/whisper-small/model.bin", HF + "Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120/model.bin", 483546902,
         "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671"),
        ("voice/whisper-small/tokenizer.json", HF + "Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120/tokenizer.json", 2203239,
         "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab"),
        ("voice/whisper-small/vocabulary.txt", HF + "Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120/vocabulary.txt", 459861,
         "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913"),
        ("voice/whisper-small/config.json", HF + "Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120/config.json", 2370,
         "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828"),
        ("models/speaker/embedding.onnx", GH + "k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx", 29596979,
         "98daf9bcf1c8abf3db374fec4c27a5eda7c58705bb3f180d057b085a72a88bb5"),
    ],
    "natural": [
        ("voice/kokoro/kokoro-v1.0.fp16.onnx", GH + "thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.fp16.onnx", 177464787,
         "c1610a859f3bdea01107e73e50100685af38fff88f5cd8e5c56df109ec880204"),
        ("voice/kokoro/voices-v1.0.bin", GH + "thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin", 28214398,
         "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"),
        ("voice/kokoro/config.json", HF + "hexgrad/Kokoro-82M/resolve/f3ff3571791e39611d31c381e3a41a3af07b4987/config.json", 2351,
         "5abb01e2403b072bf03d04fde160443e209d7a0dad49a423be15196b9b43c17f"),
    ],
    "camera": [
        ("models/object_detection_yolox_2022nov.onnx", HF + "opencv/object_detection_yolox/resolve/78c368f74ce73ee28fc7a1be418a598c71b58b52/object_detection_yolox_2022nov.onnx", 35858002,
         "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063"),
        ("models/image_classification_mobilenetv2_2022apr.onnx", HF + "opencv/image_classification_mobilenet/resolve/5fc61f53c3aa055314c5def85b9c3bc24fe61108/image_classification_mobilenetv2_2022apr.onnx", 13964571,
         "c0c3f76d93fa3fd6580652a45618618a220fced18babf65774ed169de0432ad5"),
        ("models/labelsimagenet1k.h", HF + "opencv/image_classification_mobilenet/resolve/5fc61f53c3aa055314c5def85b9c3bc24fe61108/labelsimagenet1k.h", 32830,
         "1352312acbeeddd1df9533d63babd34173a6d65f80c649d7635c00d8c2f69148"),
    ],
}
_EAR = ("faster_whisper", "ctranslate2", "av", "soxr", "soundfile", "onnxruntime", "numpy", "scipy", "tokenizers", "huggingface_hub", "fsspec", "filelock", "tqdm",
        "flatbuffers", "protobuf")
PARTS = {
    "ear": {"name": "Monday's ear", "what": "Hears you on this PC: your words and its name.", "wheels": _EAR, "needs": ()},
    "meetings": {"name": "Meeting notes", "what": "Reads meetings in every language and tells voices apart.", "wheels": (), "needs": ("ear",)},
    "natural": {"name": "Natural voice", "what": "Until then Monday speaks with Windows' own voices.",
                "wheels": ("piper_tts", "onnxruntime", "numpy", "flatbuffers", "protobuf"), "needs": ()},
    "camera": {"name": "Camera", "what": "Names what you hold up.", "wheels": ("opencv", "numpy"), "needs": ()},
}
_MODULE = {"opencv": "cv2", "numpy": "numpy"}  # the camera runs in Core itself: a package Core finds anywhere will do


def mb(n):
    return f"{n / 1e6:.0f} MB"


def _info(url):
    """The .dist-info folder a package's file brings: the mark that it is here."""
    return "-".join(url.rsplit("/", 1)[1].split("-")[:2]) + ".dist-info"


def _env():
    """This PC has a voice environment of its own: the ear's, the meetings' and the voice's packages are in it."""
    return bool(os.environ.get("MONDAY_VOICE_PYTHON")) or (HOME / "voice" / "env" / "python.exe").exists()


def _wheel_here(name, camera=False):
    if (PARTS_DIR / _info(WHEELS[name][0])).is_dir():
        return True
    return importlib.util.find_spec(_MODULE[name]) is not None if camera else _env()


def absent(key):
    """What this part still needs, the parts it builds on first: [(where, or None for a package, address, bytes, SHA-256)]. Only looks at names and sizes: a model
    within a hundredth of its size counts (this PC's speaker model is one byte shorter than the published one); what is fetched is checked by its SHA-256."""
    out = [x for k in PARTS[key]["needs"] for x in absent(k)]
    out += [(None, *WHEELS[n]) for n in PARTS[key]["wheels"] if not _wheel_here(n, key == "camera")]
    for where, url, size, sha in FILES[key]:
        try:
            if (HOME / where).stat().st_size >= size * .99:
                continue
        except OSError:
            pass
        out.append((where, url, size, sha))
    return out


def missing(key):
    """Why what this part does can't work here yet, in words; None when all of it is here."""
    left = absent(key)
    return f"{PARTS[key]['name']} isn't on this PC yet ({mb(sum(x[2] for x in left))}): get it in Settings, Voice, under Extra parts." if left else None


def also():
    """What Monday uses but never fetches, as rows: its browser, and the agent that works through any screen."""
    from . import chrome, probes
    ch = chrome.channel()
    try:
        agent = bool(probes.cua_driver())
    except Exception:
        agent = False
    return [{"name": "Browser", "ok": bool(ch), "detail": {"chrome": "Google Chrome", "msedge": "Microsoft Edge (Chrome isn't here)"}.get(ch, "No Chrome or Edge here, so Monday can't browse.")},
            {"name": "Screen agent", "ok": agent, "detail": "Here" if agent else "Not part of the setup. Monday opens apps, types and clicks by its own rules; working through any "
                                                                                "screen needs cua-driver and an AI."}]


def _have(sha):
    try:
        return (TMP / f"{sha}.part").stat().st_size
    except OSError:
        return 0


def unpack(whl, info, dest=None):
    """A package's files into parts, its .dist-info last: a move that stops halfway leaves it not here, and it is fetched again.
    ponytail: a folder two packages share would be replaced whole; of these only protobuf brings google/."""
    dest = Path(dest or PARTS_DIR)
    new = dest / f".new-{info}"
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir(parents=True)
    try:
        with zipfile.ZipFile(whl) as z:
            z.extractall(new)  # (it strips drives and "..": nothing lands outside)
        if any(p.name.endswith(".data") for p in new.iterdir()) or not (new / info).is_dir():
            raise ValueError(f"{info} isn't built the way Monday expects.")
        shutil.rmtree(dest / info, ignore_errors=True)
        for p in sorted(new.iterdir(), key=lambda p: p.name == info):
            old = dest / p.name
            shutil.rmtree(old) if old.is_dir() else old.unlink(missing_ok=True)
            os.replace(p, old)
    finally:
        shutil.rmtree(new, ignore_errors=True)


class Parts:
    """The one fetch at a time, and what each part's row says (GET /api/parts)."""

    def __init__(self, log=lambda text: None, receipt=lambda ok, words: None, on_done=lambda key: None, wait=1.0):
        self.log, self.receipt, self.on_done, self.wait = log, receipt, on_done, wait
        self.now, self.task, self.checking, self.stopping = None, None, False, False
        self.said, self.total = {}, {}  # part -> (its last state, its words); -> the bytes its fetch began with

    def _row(self, key):
        left, p = absent(key), PARTS[key]
        rest = sum(x[2] for x in left)
        size = max(self.total.get(key, 0), rest)
        done = size - rest + sum(min(_have(x[3]), x[2]) for x in left)
        state, words = self.said.get(key, ("absent", ""))
        if not left:
            state, words = "here", "Here"
        elif self.now == key:
            state, words = ("checking", "Checking what came") if self.checking else ("getting", f"{done / 1e6:.0f} of {mb(size)}")
        elif state != "failed":
            state, words = ("stopped", f"Stopped at {done / 1e6:.0f} of {mb(size)}. Get goes on from there.") if done else ("absent", mb(size))
        return {"key": key, "name": p["name"], "what": p["what"], "size": size, "done": done, "state": state, "detail": words, "here": not left}

    def state(self):
        return [self._row(k) for k in PARTS]

    async def get(self, key):
        """Starts fetching what a part still needs. KeyError: no such part. ValueError, in words: why not now."""
        if key not in PARTS:
            raise KeyError(key)
        left = await asyncio.to_thread(absent, key)
        if not left:
            raise ValueError(f"{PARTS[key]['name']} is already here.")
        if self.now:
            raise ValueError(f"{PARTS[self.now]['name']} is being fetched. One part at a time.")
        need = sum(x[2] - min(_have(x[3]), x[2]) + (0 if x[0] else UNPACK * x[2]) for x in left) + SPARE
        free = shutil.disk_usage(HOME).free
        if free < need:
            raise ValueError(f"It needs {need / 1e9:.1f} GB free on {HOME.drive or HOME}, and {free / 1e9:.1f} GB is.")
        self.now, self.stopping, self.checking = key, False, False
        self.total[key] = sum(x[2] for x in left)
        self.said.pop(key, None)
        self.task = asyncio.ensure_future(self._fetch(key, left))

    def stop(self, key):
        """What came so far stays; Get goes on from there."""
        if key not in PARTS:
            raise KeyError(key)
        if self.now == key:
            self.stopping = True
            if not self.checking:  # (what is being put in place is finished first)
                self.task.cancel()

    async def _fetch(self, key, left):
        from .probes import tls
        name = PARTS[key]["name"]
        self.receipt(True, f"Fetching {name} ({mb(self.total[key])})")
        try:
            TMP.mkdir(parents=True, exist_ok=True)
            async with httpx.AsyncClient(verify=tls(), follow_redirects=True, timeout=httpx.Timeout(30, read=60), headers={"User-Agent": "Monday", "Accept-Encoding": "identity"}) as c:
                for item in left:
                    if self.stopping:
                        raise asyncio.CancelledError
                    part = await self._file(c, *item[1:])
                    self.checking = True
                    await asyncio.to_thread(self._place, item, part)
                    self.checking = False
            importlib.invalidate_caches()
            if PARTS_DIR.is_dir() and str(PARTS_DIR) not in sys.path:
                site.addsitedir(str(PARTS_DIR))
            self.receipt(True, f"{name} is here")
            self.log(f"parts: {name} is here")
            self.now = None
            self.on_done(key)
        except asyncio.CancelledError:
            self.receipt(True, f"{name}: stopped")
        except Exception as e:
            words = str(e) if isinstance(e, ValueError) else f"{type(e).__name__}: {e}"
            self.said[key] = ("failed", words)
            self.receipt(False, f"{name}: {words}")
            self.log(f"parts: {name}: {words}")
        finally:
            self.now, self.checking = None, False

    async def _file(self, client, url, size, sha):
        """One file, whole and checked, from where it stopped -> its .part. ValueError in words when it can't be had, or isn't the one expected."""
        part, what, why = TMP / f"{sha}.part", url.rsplit("/", 1)[1], ""
        for n in range(TRIES):
            if n:
                await asyncio.sleep(self.wait * 2 ** (n - 1))
            have = _have(sha)
            try:
                if have < size:
                    async with client.stream("GET", url, headers={"Range": f"bytes={have}-"} if have else {}) as r:
                        r.raise_for_status()
                        if have and not (r.status_code == 206 and r.headers.get("content-range", "").startswith(f"bytes {have}-")):
                            have = 0  # (it sends the file from its start)
                        with part.open("ab" if have else "wb") as f:
                            async for b in r.aiter_raw(1 << 20):
                                have += len(b)
                                if have > size:
                                    break
                                f.write(b)
            except httpx.HTTPError as e:
                why = f"{what}: {e.response.status_code} from {e.response.url.host}" if isinstance(e, httpx.HTTPStatusError) else ""
                continue
            if have < size:
                continue
            self.checking = True
            good = have == size and await asyncio.to_thread(_sha, part) == sha
            self.checking = False
            if not good:
                part.unlink(missing_ok=True)
                raise ValueError(f"{what} isn't the file Monday expects (its size or SHA-256 differs), so it was deleted.")
            return part
        row = self._row(self.now) if self.now else {"done": 0, "size": size}
        raise ValueError(f"{why or 'The connection broke'} at {row['done'] / 1e6:.0f} of {mb(row['size'])}. Get goes on from there.")

    @staticmethod
    def _place(item, part):
        where, url = item[0], item[1]
        if where is None:
            unpack(part, _info(url))
            part.unlink()
        else:
            (HOME / where).parent.mkdir(parents=True, exist_ok=True)
            os.replace(part, HOME / where)


def _sha(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _selfcheck():
    import io
    import re
    import tempfile
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import urlparse
    g = globals()
    # the table: what a stranger's PC will fetch
    every = [*WHEELS.values(), *(x[1:] for v in FILES.values() for x in v)]
    for url, size, sha in every:
        u = urlparse(url)
        assert u.scheme == "https" and u.hostname in ("files.pythonhosted.org", "huggingface.co", "github.com") and re.fullmatch("[0-9a-f]{64}", sha) and size > 0, url
        assert u.hostname != "huggingface.co" or re.search(r"/resolve/[0-9a-f]{40}/", url), f"not pinned to a version: {url}"
        assert not url.endswith(".whl") or re.search(r"-(cp314-cp314|cp3\d+-abi3|py3-none|py2\.py3-none)-(win_amd64|any)\.whl$", url), url
    assert len({x[2] for x in every}) == len(every) and "av-18.1.0" not in WHEELS["av"][0] and all(set(p["wheels"]) <= set(WHEELS) for p in PARTS.values())
    if os.path.normcase(PLACE) == os.path.normcase(r"E:\monday") and _env():  # the owner's own PC: everything is here, and every folder is where it was
        assert not any(map(missing, PARTS)), [missing(k) for k in PARTS]
    was = {k: g[k] for k in ("HOME", "PARTS_DIR", "TMP", "WHEELS", "FILES", "PARTS", "_env")}
    with tempfile.TemporaryDirectory(prefix="monday-parts-") as d:
        def wheel(evil=False):
            b = io.BytesIO()
            with zipfile.ZipFile(b, "w") as z:
                z.writestr("toy_pkg/__init__.py", "x = 1\n")
                z.writestr("toy_pkg-1.0.dist-info/METADATA", "Name: toy_pkg\n")
                if evil:
                    z.writestr("../evil.txt", "no")
            return b.getvalue()
        model, whl, asked = os.urandom(3_000_000), wheel(), []
        serve = {"/model.bin": model, "/toy_pkg-1.0-py3-none-any.whl": whl}
        how = {"cut": 0, "ranges": True, "extra": b"", "slow": 0.0}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                body, rng = serve[self.path] + (how["extra"] if self.path == "/model.bin" else b""), self.headers.get("Range")
                asked.append((self.path, rng))
                at = int(rng[6:-1]) if rng and how["ranges"] else 0
                self.send_response(206 if at else 200)
                if at:
                    self.send_header("Content-Range", f"bytes {at}-{len(body) - 1}/{len(body)}")
                self.send_header("Content-Length", str(len(body) - at))
                self.end_headers()
                out = body[at:]
                if how["cut"] and self.path == "/model.bin":
                    out, how["cut"] = out[:how["cut"]], 0
                try:
                    for i in range(0, len(out), 200_000):
                        self.wfile.write(out[i:i + 200_000])
                        time.sleep(how["slow"])
                except OSError:
                    pass
                self.close_connection = True
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base, sha = f"http://127.0.0.1:{srv.server_port}", lambda b: hashlib.sha256(b).hexdigest()
        try:
            g.update(HOME=Path(d), PARTS_DIR=Path(d) / "parts", TMP=Path(d) / "tmp", _env=lambda: False,
                     WHEELS={"toy": (f"{base}/toy_pkg-1.0-py3-none-any.whl", len(whl), sha(whl))},
                     FILES={"a": [("voice/m/model.bin", f"{base}/model.bin", len(model), sha(model))]},
                     PARTS={"a": {"name": "A part", "what": "x", "wheels": ("toy",), "needs": ()}})
            said, done, at = [], [], Path(d) / "voice" / "m" / "model.bin"

            def fresh():
                for p in ("voice", "parts", "tmp"):
                    shutil.rmtree(Path(d) / p, ignore_errors=True)
                asked.clear()
                return Parts(receipt=lambda ok, words: said.append(words), on_done=done.append, wait=.01)

            async def run():
                p = fresh()
                assert p.state()[0]["state"] == "absent" and missing("a").startswith("A part isn't on this PC yet (3 MB)"), p.state()
                how["cut"] = 1_200_000  # the connection breaks: it goes on from there
                await p.get("a")
                try:
                    await p.get("a")
                    raise AssertionError("two fetches at once")
                except ValueError as e:
                    assert "One part at a time" in str(e)
                await p.task
                again = [r for path, r in asked if path == "/model.bin"]
                assert at.read_bytes() == model and len(again) == 2 and again[0] is None and re.fullmatch(r"bytes=[1-9]\d*-", again[1]), (again, p.state())
                assert (Path(d) / "parts" / "toy_pkg" / "__init__.py").exists() and p.state()[0]["here"] and missing("a") is None and done == ["a"] and not list(TMP.iterdir())
                try:
                    await p.get("a")
                    raise AssertionError("fetched twice")
                except ValueError as e:
                    assert "already here" in str(e)
                p = fresh()  # a server that can't go on from the middle: the file starts over, and is right
                how.update(cut=1_200_000, ranges=False)
                await p.get("a")
                await p.task
                assert at.read_bytes() == model, p.state()
                how["ranges"] = True
                p = fresh()  # a wrong byte: refused, deleted, nothing in place
                serve["/model.bin"] = b"\0" + model[1:] if model[:1] != b"\0" else b"\1" + model[1:]
                await p.get("a")
                await p.task
                row = p.state()[0]
                assert row["state"] == "failed" and "SHA-256" in row["detail"] and not at.exists() and not list(TMP.iterdir()), row
                serve["/model.bin"] = model
                p = fresh()  # more than was promised: refused too
                how["extra"] = b"more"
                await p.get("a")
                await p.task
                assert p.state()[0]["state"] == "failed" and not at.exists(), p.state()
                how.update(extra=b"", slow=.02)
                p = fresh()  # stopped by the owner, and gone on with by the next Core
                await p.get("a")
                while p.state()[0]["done"] < 1_000_000:
                    await asyncio.sleep(.01)
                assert p.state()[0]["state"] == "getting" and " of 3 MB" in p.state()[0]["detail"], p.state()
                p.stop("a")
                await p.task
                row = Parts().state()[0]
                assert row["state"] == "stopped" and row["done"] > 0 and "Get goes on from there" in row["detail"], row
                how["slow"] = 0.0
                p = Parts(wait=.01)
                await p.get("a")
                await p.task
                assert at.read_bytes() == model and asked[-1][1], (asked, p.state())
                p, usage = fresh(), shutil.disk_usage  # no room: said before anything is asked for
                shutil.disk_usage = lambda _p: type("U", (), {"free": 1000})
                try:
                    await p.get("a")
                    raise AssertionError("it needs room")
                except ValueError as e:
                    assert "GB free on" in str(e) and not asked, e
                finally:
                    shutil.disk_usage = usage
                try:
                    await p.get("nope")
                    raise AssertionError("no such part")
                except KeyError:
                    pass
            asyncio.run(run())
            evil = Path(d) / "evil.whl"
            evil.write_bytes(wheel(evil=True))
            unpack(evil, "toy_pkg-1.0.dist-info")
            assert not (Path(d) / "evil.txt").exists() and _wheel_here("toy")
            real, moved = os.replace, []

            def halfway(a, b):
                moved.append(Path(b).name)
                raise OSError("the PC went off") if len(moved) == 1 else None
            os.replace = halfway
            try:
                unpack(evil, "toy_pkg-1.0.dist-info")
                raise AssertionError("it should have stopped")
            except OSError:
                assert not _wheel_here("toy") and not moved[0].endswith(".dist-info"), "its .dist-info arrives last"
            finally:
                os.replace = real
            assert any("Fetching A part" in x for x in said) and "A part is here" in said and "A part: stopped" in said, said
        finally:
            g.update(was)
            srv.shutdown()
    print("parts self-check ok")


if __name__ == "__main__":
    _selfcheck()
