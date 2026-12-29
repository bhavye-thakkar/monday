"""The clipboard's copies (2026-11-03, the owner's brief "Clipboard: proper images, videos and rich content"): what a copy made on this PC
is kept as, beside the notch's clips.json (core/island.py clip_add / clips_load / clips_save keep the list; this module makes the
entries). A copy's kind: `text`, `link` (one web address), `html` (formatted words from a browser or an app, their plain words beside),
`image` (the picture itself as a PNG file under data/clips: the source's own PNG bytes when it put them on the clipboard, else a
lossless PNG of the bitmap; never recompressed), `files` (what Explorer's Copy puts there: the paths, each with its kind: a video, a
picture, a document, a folder; the first one's thumbnail from Windows' shell, the same picture Explorer shows). The same content twice
is one copy (a hash); a copy that looks like a secret (computer._SECRETISH's patterns) is never kept, nor is one a password manager
marks private (island.clip_private). Nothing here needs Qt: the notch reads the clipboard (QMimeData) and hands this module bytes and
paths, and asks it for Ctrl+V (paste_keys) to the window that was in front. Self-check: python -m core.clips (files of its own only).
"""
import hashlib
import os
import re
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLIPS_DIR = ROOT / "data" / "clips"          # the pictures and thumbnails (a copy's `image` / `thumb` name their files here)
ID_CHARS = 12
KINDS = ("text", "link", "html", "image", "files")
MAX_IMAGE_BYTES = 64 << 20   # a picture kept at most this big (a 4K screenshot is ~5 MB; a bigger one isn't kept)
THUMB_PX = 192               # a thumbnail's longer side (drawn at 96 logical px in the notch: crisp at 200 %)
TEXT_CHARS = 1_000_000       # words kept of a copy: all of any real one (4,000 until 2026-12-23: a long text came back cut when it was pasted again)
HTML_CHARS = 200_000         # formatted words kept at most (a whole page copied from a browser can be megabytes)
FILES_MAX = 50               # paths kept of one copy
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".heic", ".avif", ".ico", ".svg"}
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv", ".m4v", ".mpg", ".mpeg", ".flv", ".3gp"}
AUDIO_EXT = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".wma", ".opus"}
DOC_EXT = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".md", ".rtf", ".odt", ".csv", ".json"}
_URL = re.compile(r"^(?:https?|ftp)://\S+$", re.I)
# computer._SECRETISH's patterns (core/computer.py): card numbers, API keys, tokens, private keys; and one long mixed word with nothing else
_SECRETISH = re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}|\bAKIA[0-9A-Z]{16}\b|\bgh[pousr]_[A-Za-z0-9]{20,}|"
                        r"\bxox[abprs]-[A-Za-z0-9-]{10,}|\bAIza[0-9A-Za-z_-]{30,}|\bAQ\.[0-9A-Za-z_-]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY-----", re.I)
_CARD = re.compile(r"\b[2-6](?:[ -]?\d){12,18}\b")  # (its last digit is a check on the others: `_luhn`; two dates or an order's number fail it)
_MIXED = re.compile(r"^\S{8,128}$")
_CALL = re.compile(r"^[A-Za-z_]\w*(?:\.\w+)*\([^()\s]*\)$")  # getUserById(42): code
_WORDS = re.compile(r"^(?:[A-Za-z]+|\d+)(?:[-._:,](?:[A-Za-z]+|\d+))*[.,:;!?]?$")  # Covid-19, iPhone-15: plain words and numbers, joined
# ...and what has such a mix and is none: a web address, an e-mail address, an id, a date (a path, and a file by its ending, are told in looks_secret)
_PLAIN = re.compile(r"^(?:[a-z][a-z0-9+.-]*://\S+|www\.\S+|(?-i:(?:[a-z0-9-]+\.)+[a-z]{2,})(?::\d+)?(?:[/?#]\S*)?|(?:mailto:)?[\w.+-]+@[\w-]+(?:\.[\w-]+)+|"
                    r"\{?[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\}?|\d{4}-\d\d-\d\d(?:[T_]\S*)?)$", re.I)
_TOKEN = re.compile(r"^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)[A-Za-z0-9+/]{32,}={0,2}$")  # (base64: its "/" is no path's)


def new_id():
    return uuid.uuid4().hex[:ID_CHARS]


def _luhn(digits):
    d = [int(c) for c in digits if c.isdigit()][::-1]
    return sum(d[0::2]) % 10 == -sum(sum(divmod(2 * x, 10)) for x in d[1::2]) % 10


_TOLD_SECRET = re.compile(r"\b(?:pass\s?(?:word|code|phrase)|pwd|passwort|otp|pin(?:\s?(?:code|number))?|cvv|secret(?:\s+key)?|api[\s_-]?key)\b[\w ]{0,20}?(?:\s+(?:is|was)\s+|\s*[:=]\s*)[\"'“]?(?P<v>[^\s\"'”]{3,})", re.I)


def tells_secret(text):
    """Does a text hold a password or a key anywhere: looks_secret, on a line of its own too, or named in a sentence ("my wifi password is …") with a value no plain word is."""
    t = str(text or "")
    return looks_secret(t) or any(looks_secret(line) for line in t.splitlines()) or any(
        re.search(r"\d", v) and not re.search(r"[()\[\]{}]", v) and (len(v) >= 4 or not v.isdigit()) for v in (m["v"].rstrip(".,;!?") for m in _TOLD_SECRET.finditer(t)))


def looks_secret(text):
    """A key, a card number, a token, a private key, or one long word of mixed classes with nothing else (a pasted password; a short one,
    8 to 11 characters, when it has all four classes): never kept."""
    t = str(text or "").strip()
    if not t:
        return False
    if _SECRETISH.search(t) or any(_luhn(m.group()) for m in _CARD.finditer(t)):
        return True
    if _PLAIN.match(t) or _CALL.match(t) or ("/" in t or "\\" in t) and not _TOKEN.match(t) or Path(t).suffix.lower() in IMAGE_EXT | VIDEO_EXT | AUDIO_EXT | DOC_EXT:
        return False  # (a path, a file or an address copied is no password)
    if " " not in t and "\n" not in t and _MIXED.match(t):
        classes = sum(bool(re.search(p, t)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
        return classes >= 3 if len(t) >= 12 else classes == 4 and not _WORDS.match(t)
    return False


def file_kind(path):
    p = Path(str(path))
    if p.is_dir():
        return "folder"
    ext = p.suffix.lower()
    return "video" if ext in VIDEO_EXT else "image" if ext in IMAGE_EXT else "audio" if ext in AUDIO_EXT else "document" if ext in DOC_EXT else "file"


def size_of(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def size_words(n):
    """"1.2 MB", "840 KB", "12 B" (core/notch.size_words' shape)."""
    if n is None:
        return "?"
    for unit, k in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if n >= k:
            v = n / k
            return f"{v:.1f} {unit}" if v < 10 else f"{v:.0f} {unit}"
    return f"{n} B"


def content_hash(kind, text=None, data=None, paths=None):
    h = hashlib.sha1(kind.encode())
    if text:
        h.update(str(text).encode("utf-8", "replace"))
    if data:
        h.update(data if isinstance(data, (bytes, bytearray)) else bytes(data))
    for p in paths or ():
        h.update(str(p).lower().encode("utf-8", "replace"))
    return h.hexdigest()[:20]


# -- entries ------------------------------------------------------------------------------------------------------------------------
def text_entry(text, html=None, at=None):
    """A copy of words: `text`, `link` (one address) or `html` (formatted, its plain words beside). None for blank or secret words."""
    text = str(text or "")
    if not text.strip() or looks_secret(text):
        return None
    html = str(html or "")
    kind = "html" if html.strip() and html.strip() != text.strip() else "link" if _URL.match(text.strip()) else "text"
    e = {"id": new_id(), "kind": kind, "at": time.time() if at is None else at, "text": text[:TEXT_CHARS], "pinned": False,
         "hash": content_hash(kind, text)}
    if kind == "html":
        e["html"] = html[:HTML_CHARS]
    return e


def image_entry(png, width, height, dir_=None, at=None):
    """A copy of a picture: its PNG bytes written under data/clips as they are (the source's own, or a lossless encoding of the bitmap),
    a thumbnail beside it. None when the bytes are empty or too big to keep."""
    if not png or len(png) > MAX_IMAGE_BYTES:
        return None
    d = Path(dir_) if dir_ else CLIPS_DIR
    d.mkdir(parents=True, exist_ok=True)
    cid = new_id()
    name = f"{cid}.png"
    (d / name).write_bytes(png)
    thumb = thumb_of(d / name, d / f"{cid}-thumb.png")
    return {"id": cid, "kind": "image", "at": time.time() if at is None else at, "image": name, "thumb": thumb.name if thumb else None,
            "w": int(width or 0), "h": int(height or 0), "size": len(png), "pinned": False, "hash": content_hash("image", data=png[:1 << 20] + len(png).to_bytes(8, "little"))}


def files_entry(paths, dir_=None, at=None):
    """A copy of files or folders (Explorer's Copy: CF_HDROP): their paths, each with its kind and size; the first one's thumbnail from the
    shell when it has one (a video's frame, a picture's reduction). None for no paths."""
    paths = [str(p) for p in (paths or []) if str(p).strip()][:FILES_MAX]
    if not paths:
        return None
    items = [{"path": p, "name": Path(p).name, "kind": file_kind(p), "size": size_of(p)} for p in paths]
    d = Path(dir_) if dir_ else CLIPS_DIR
    cid = new_id()
    thumb = None
    first = items[0]
    if first["kind"] in ("video", "image") and Path(first["path"]).is_file():
        png = shell_thumbnail(first["path"], THUMB_PX)
        if png:
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{cid}-thumb.png").write_bytes(png)
            thumb = f"{cid}-thumb.png"
    return {"id": cid, "kind": "files", "at": time.time() if at is None else at, "files": items, "text": "\n".join(paths), "thumb": thumb,
            "pinned": False, "hash": content_hash("files", paths=paths)}


def words_of(e, n=80):
    """One line for a copy: its first words, a link, a picture's size, the files' names."""
    k = e.get("kind", "text")
    if k == "image":
        return f"Picture · {e.get('w')} × {e.get('h')} · {size_words(e.get('size'))}"
    if k == "files":
        fs = e.get("files") or []
        if len(fs) == 1:
            f = fs[0]
            return f"{f['name']} · {f['kind'].capitalize()}" + (f" · {size_words(f['size'])}" if f.get("size") is not None else "")
        return f"{len(fs)} files · " + ", ".join(f["name"] for f in fs[:3]) + ("…" if len(fs) > 3 else "")
    line = next((ln for ln in str(e.get("text") or "").splitlines() if ln.strip()), "")
    line = re.sub(r"\s+", " ", line).strip()
    return line if len(line) <= n else line[:n - 1].rstrip() + "…"


def prune(entries, dir_=None):
    """Picture and thumbnail files no copy names any more are deleted (a forgotten copy, another boot's)."""
    d = Path(dir_) if dir_ else CLIPS_DIR
    if not d.is_dir():
        return 0
    keep = {e.get("image") for e in entries} | {e.get("thumb") for e in entries}
    gone = 0
    for p in d.glob("*.png"):
        if p.name not in keep:
            try:
                p.unlink()
                gone += 1
            except OSError:
                pass
    return gone


# -- pictures (Pillow) ---------------------------------------------------------------------------------------------------------------
def thumb_of(src, dst, side=THUMB_PX):
    """A PNG thumbnail of a picture file (its longer side `side`), or None when Pillow can't read it."""
    try:
        from PIL import Image
        with Image.open(src) as im:
            im = im.convert("RGBA") if im.mode not in ("RGB", "RGBA") else im
            im.thumbnail((side, side))
            im.save(dst, "PNG")
        return Path(dst)
    except Exception:
        return None


def png_of_bgra(buf, width, height):
    """Raw BGRA rows (a Windows DIB, top-down) as PNG bytes; rows whose alpha is all 0 are read as opaque (a shell thumbnail's)."""
    from io import BytesIO
    from PIL import Image
    raw = bytes(buf)
    opaque = not any(raw[3::4])
    im = Image.frombuffer("RGB" if opaque else "RGBA", (width, height), raw, "raw", "BGRX" if opaque else "BGRA", 0, 1)
    out = BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


# -- Windows: the shell's thumbnail of a file, and Ctrl+V -------------------------------------------------------------------------------
def shell_thumbnail(path, side=THUMB_PX):
    """The picture Explorer shows for a file (IShellItemImageFactory::GetImage: a video's frame, a picture's reduction, a document's first
    page when its app gives one), as PNG bytes, or None (another OS, no thumbnail, a file that is gone)."""
    if sys.platform != "win32" or not Path(path).exists():
        return None
    import ctypes
    from ctypes import POINTER, Structure, byref, c_int, c_long, c_ubyte, c_ulong, c_ushort, c_void_p, sizeof, wintypes

    class GUID(Structure):
        _fields_ = [("Data1", c_ulong), ("Data2", c_ushort), ("Data3", c_ushort), ("Data4", c_ubyte * 8)]

    class SIZE(Structure):
        _fields_ = [("cx", c_int), ("cy", c_int)]

    class BITMAP(Structure):
        _fields_ = [("bmType", c_long), ("bmWidth", c_long), ("bmHeight", c_long), ("bmWidthBytes", c_long), ("bmPlanes", c_ushort),
                    ("bmBitsPixel", c_ushort), ("bmBits", c_void_p)]

    class BITMAPINFOHEADER(Structure):
        _fields_ = [("biSize", c_ulong), ("biWidth", c_long), ("biHeight", c_long), ("biPlanes", c_ushort), ("biBitCount", c_ushort),
                    ("biCompression", c_ulong), ("biSizeImage", c_ulong), ("biXPelsPerMeter", c_long), ("biYPelsPerMeter", c_long),
                    ("biClrUsed", c_ulong), ("biClrImportant", c_ulong)]

    ole32, shell32, gdi32, user32 = ctypes.windll.ole32, ctypes.windll.shell32, ctypes.windll.gdi32, ctypes.windll.user32
    iid = GUID(0xBCC18B79, 0xBA16, 0x442F, (c_ubyte * 8)(0x80, 0xC4, 0x8A, 0x59, 0xC3, 0x0C, 0x46, 0x3B))
    ole32.CoInitializeEx(None, 0x2)  # (COINIT_APARTMENTTHREADED; S_FALSE when the thread has it already: fine)
    item = c_void_p()
    shell32.SHCreateItemFromParsingName.argtypes = [wintypes.LPCWSTR, c_void_p, POINTER(GUID), POINTER(c_void_p)]
    if shell32.SHCreateItemFromParsingName(str(path), None, byref(iid), byref(item)) != 0 or not item:
        return None
    vtbl = ctypes.cast(item, POINTER(POINTER(c_void_p)))[0]
    release = ctypes.WINFUNCTYPE(c_ulong, c_void_p)(vtbl[2])
    get_image = ctypes.WINFUNCTYPE(ctypes.HRESULT, c_void_p, SIZE, c_int, POINTER(wintypes.HBITMAP))(vtbl[3])
    hbm = wintypes.HBITMAP()
    try:
        hr = get_image(item, SIZE(side, side), 0x8 | 0x1, byref(hbm))  # SIIGBF_THUMBNAILONLY | SIIGBF_BIGGERSIZEOK (never an icon)
    except OSError:
        hr = -1
    release(item)
    if hr != 0 or not hbm:
        return None
    try:
        bm = BITMAP()
        gdi32.GetObjectW(hbm, sizeof(BITMAP), byref(bm))
        w, h = int(bm.bmWidth), int(bm.bmHeight)
        if w <= 0 or h <= 0:
            return None
        bi = BITMAPINFOHEADER(biSize=sizeof(BITMAPINFOHEADER), biWidth=w, biHeight=-h, biPlanes=1, biBitCount=32, biCompression=0)
        buf = (c_ubyte * (w * h * 4))()
        hdc = user32.GetDC(None)
        try:
            got = gdi32.GetDIBits(hdc, hbm, 0, h, buf, byref(bi), 0)
        finally:
            user32.ReleaseDC(None, hdc)
        if got != h:
            return None
        return png_of_bgra(buf, w, h)
    finally:
        gdi32.DeleteObject(hbm)


def foreground_window():
    if sys.platform != "win32":
        return None
    import ctypes
    return ctypes.windll.user32.GetForegroundWindow() or None


def paste_keys(hwnd=None):
    """Ctrl+V to the window in front (hwnd brought forward first when given): what Paste in the clipboard history does after the copy is
    on the clipboard again. True when the keys were sent."""
    if sys.platform != "win32":
        return False
    import ctypes
    user32 = ctypes.windll.user32
    if hwnd:
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.05)
    VK_CONTROL, VK_V, KEYUP = 0x11, 0x56, 0x2
    user32.keybd_event(VK_CONTROL, 0, 0, 0)
    user32.keybd_event(VK_V, 0, 0, 0)
    user32.keybd_event(VK_V, 0, KEYUP, 0)
    user32.keybd_event(VK_CONTROL, 0, KEYUP, 0)
    return True


if __name__ == "__main__":  # python -m core.clips: entries of each kind on files of its own (nothing of the owner's clipboard is read)
    import tempfile
    from io import BytesIO
    assert looks_secret("sk-abcdefghijklmnopqrstuvwxyz") and looks_secret("4111 1111 1111 1111") and looks_secret("Xy9#kLm2pQ7vR4tW")
    assert looks_secret("this is the key " + "AQ." + "Kite7Lamp3-Moss9_" * 3 + " for the file"), "Google's new kind of key, inside a sentence"
    assert not looks_secret("hello world") and not looks_secret("https://example.com/a/b") and not looks_secret("buy milk")
    assert all(tells_secret(x) for x in ("password: moss7tern", "My wifi password is Kite7Lamp3Moss9!", "asha\nKite7Lamp3Moss9!", "The PIN is 4821.", "pwd = 'moss7tern'", "Your OTP for the bank is 482913"))
    assert not any(tells_secret(x) for x in ("The password is wrong.", "password: str = None", "int pin = 13;", "password = getpass(prompt1)", "Photosynthesis turns light into sugar.", "Reset your password within 24 hours.", "The secret is to rest."))
    assert not looks_secret("C:\\Users\\bhavy\\Videos\\clip-2026.mp4") and not looks_secret("E:/monday/app/core/qtnotch.py")
    # (2026-12-23: a copied YouTube link was "a password", so "what's on my clipboard" refused to read it)
    for _t in ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtu.be/dQw4w9WgXcQ", "www.Example.com/Page1", "Bhavya.T2024@example.com", "3f2504e0-4f89-41d3-9a0c-0305e82c3301",
               "2026-12-23T18:30:00", "Report-2026.pdf", "IMG_20261223.jpg", "~/notes/Plan2.md", "docs.example.com"):
        assert not looks_secret(_t), (_t, "is an address, a file, a date or an id")
    for _t in ("P@ssw0rd2026!", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "Tr0ub4dor&3xyz", "https://x.com/?key=sk-abcdefghijklmnopqrstuvwxyz", "Hunter2.Hunter2"):
        assert looks_secret(_t), (_t, "is a password or a key")
    for _t in ("2026-12-23 2026-12-24", "Order 1234567890123", "4111 1111 1111 1112", "getUserById(42)", "Covid-19", "iPhone-15", "Dec-23-26"):
        assert not looks_secret(_t), (_t, "is dates, an order's number, code or plain words (2026-12-23: never kept)")
    for _t in ("P@ssw0rd", "Hunt3r!x9", "card: 4111-1111-1111-1111", "5555555555554444"):
        assert looks_secret(_t), (_t, "is a short password of all four kinds, or a card's number")
    assert text_entry("  ") is None and text_entry("sk-abcdefghijklmnopqrstuvwxyz") is None
    t = text_entry("buy milk\nand eggs")
    assert t["kind"] == "text" and t["text"] == "buy milk\nand eggs" and len(t["id"]) == ID_CHARS and words_of(t) == "buy milk"
    assert text_entry("https://example.com/x")["kind"] == "link"
    h = text_entry("Hello bold", "<p>Hello <b>bold</b></p>")
    assert h["kind"] == "html" and h["html"].startswith("<p>") and h["text"] == "Hello bold"
    assert text_entry("same", "same")["kind"] == "text", "HTML that is only the words is words"
    assert text_entry("a", at=1)["hash"] == text_entry("a", at=2)["hash"] != text_entry("b")["hash"], "the same words: one hash"
    with tempfile.TemporaryDirectory() as d:
        from PIL import Image
        im = Image.new("RGBA", (300, 120), (10, 200, 30, 128))
        out = BytesIO()
        im.save(out, "PNG")
        png = out.getvalue()
        e = image_entry(png, 300, 120, d)
        assert e["kind"] == "image" and (Path(d) / e["image"]).read_bytes() == png, "the picture kept byte for byte"
        with Image.open(Path(d) / e["thumb"]) as th:
            assert max(th.size) == THUMB_PX and th.mode == "RGBA" and th.getpixel((10, 10))[3] == 128, "a thumbnail with its transparency"
        assert words_of(e).startswith("Picture · 300 × 120 ·") and image_entry(b"", 1, 1, d) is None
        assert image_entry(png, 300, 120, d)["hash"] == e["hash"], "the same picture twice: one hash"
        vid = Path(d) / "clip.mp4"
        vid.write_bytes(b"\0" * 1234)
        pic = Path(d) / "shot.png"
        im.convert("RGB").save(pic, "PNG")
        f = files_entry([str(vid), str(pic)], d)
        assert f["kind"] == "files" and [x["kind"] for x in f["files"]] == ["video", "image"] and f["files"][0]["size"] == 1234 and f["text"] == f"{vid}\n{pic}"
        assert words_of(f) == "2 files · clip.mp4, shot.png", words_of(f)
        one = files_entry([str(pic)], d)
        assert words_of(one).startswith("shot.png · Image ·") and (one["thumb"] is None or (Path(d) / one["thumb"]).stat().st_size > 0)
        if sys.platform == "win32":
            th = shell_thumbnail(str(pic), 64)
            assert th and th[:8] == b"\x89PNG\r\n\x1a\n", "the shell's thumbnail of a picture file is a PNG"
            with Image.open(BytesIO(th)) as ti:
                assert max(ti.size) <= 64 * 2, ti.size
        assert files_entry([], d) is None
        files_before = len(list(Path(d).glob("*.png")))
        gone = prune([e], d)
        assert gone == files_before - 2 and (Path(d) / e["image"]).exists(), (gone, files_before)
        assert png_of_bgra(bytes([1, 2, 3, 0] * 4), 2, 2)[:4] == b"\x89PNG"
    assert size_words(1234) == "1.2 KB" and size_words(12 << 20) == "12 MB" and size_words(5) == "5 B" and size_words(None) == "?"
    assert file_kind("a.MKV") == "video" and file_kind("b.jpg") == "image" and file_kind("c.pdf") == "document" and file_kind("d.xyz") == "file"
    print("clips self-check: OK")
