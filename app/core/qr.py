"""A QR code from words (2026-12-23, docs/adr/0058): what Settings → Phone draws beside the pairing code, so the phone's camera reads it
instead of the owner typing twelve digits. No QR package is part of Monday, and this much of the standard (ISO/IEC 18004) is small: bytes,
error correction level M (15 % of the code may be dirty or cut), versions 1 to 10 (up to 213 bytes; a pairing link is 90 to 190).

matrix(text) -> rows of bools, True = black, with no quiet border: whoever draws it leaves 4 cells of white around it.

    python -m core.qr    self-check: sizes, finders, check bytes, and codes read back with OpenCV's reader where it is installed
"""

# version: (error-correction bytes of each block, data bytes of each block), level M
BLOCKS = {1: (10, [16]), 2: (16, [28]), 3: (26, [44]), 4: (18, [32] * 2), 5: (24, [43] * 2), 6: (16, [27] * 4), 7: (18, [31] * 4),
          8: (22, [38] * 2 + [39] * 2), 9: (22, [36] * 3 + [37] * 2), 10: (26, [43] * 4 + [44])}
ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50]}
MASKS = (lambda r, c: (r + c) % 2, lambda r, c: r % 2, lambda r, c: c % 3, lambda r, c: (r + c) % 3, lambda r, c: (r // 2 + c // 3) % 2,
         lambda r, c: r * c % 2 + r * c % 3, lambda r, c: (r * c % 2 + r * c % 3) % 2, lambda r, c: ((r + c) % 2 + r * c % 3) % 2)  # a cell flips where 0
EXP, LOG = [1] * 512, [0] * 256  # GF(256) with 0x11D
for _i in range(1, 512):
    _x = EXP[_i - 1] << 1
    EXP[_i] = _x ^ 0x11D if _x > 255 else _x
for _i in range(255):
    LOG[EXP[_i]] = _i


def _mul(a, b):
    return EXP[LOG[a] + LOG[b]] if a and b else 0


def _ecc(data, n):
    """The `n` Reed-Solomon check bytes of one block."""
    gen = [1]
    for i in range(n):
        gen = [a ^ _mul(b, EXP[i]) for a, b in zip(gen + [0], [0] + gen)]
    rest = list(data) + [0] * n
    for i in range(len(data)):
        k = rest[i]
        for j, g in enumerate(gen):
            rest[i + j] ^= _mul(g, k)
    return rest[-n:]


def _bch(v, poly):
    n = poly.bit_length() - 1
    d = v << n
    while d.bit_length() > n:
        d ^= poly << (d.bit_length() - n - 1)
    return v << n | d


def _version(size):
    """The smallest version that holds `size` bytes."""
    for v, (_n, blocks) in BLOCKS.items():
        if 4 + (8 if v < 10 else 16) + 8 * size <= 8 * sum(blocks):
            return v
    raise ValueError(f"{size} bytes are too many for a pairing code (213 at most).")


def _words(raw, v):
    """The bytes as the code carries them: length, data, padding, then each block's check bytes, interleaved."""
    n, blocks = BLOCKS[v]
    total = sum(blocks)
    bits = "0100" + format(len(raw), "08b" if v < 10 else "016b") + "".join(format(b, "08b") for b in raw)
    bits += "0" * min(4, total * 8 - len(bits))
    bits += "0" * (-len(bits) % 8)
    data = ([int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)] + [0xEC, 0x11] * total)[:total]
    split, at = [], 0
    for size in blocks:
        split.append(data[at:at + size])
        at += size
    checks = [_ecc(b, n) for b in split]
    return [b[i] for i in range(max(blocks)) for b in split if i < len(b)] + [c[i] for i in range(n) for c in checks]


def _format(m, mask):
    n, bits = len(m), _bch(mask, 0x537) ^ 0x5412  # (level M is 00, so the five bits are the mask alone)
    for i in range(15):
        on = bool(bits >> i & 1)
        m[i if i < 6 else i + 1 if i < 8 else n - 15 + i][8] = on
        m[8][n - i - 1 if i < 8 else 7 if i == 8 else 14 - i] = on
    m[n - 8][8] = True


def _frame(v):
    """The grid with everything that isn't data: finders, alignment, timing, room for the format, the version. None: a data cell."""
    n = 17 + 4 * v
    m = [[None] * n for _ in range(n)]
    for top, left in ((0, 0), (0, n - 7), (n - 7, 0)):
        for r in range(-1, 8):
            for c in range(-1, 8):
                if 0 <= top + r < n and 0 <= left + c < n:
                    m[top + r][left + c] = max(abs(r - 3), abs(c - 3)) in (0, 1, 3)
    for y in ALIGN[v]:
        for x in ALIGN[v]:
            if m[y][x] is None:
                for r in range(-2, 3):
                    for c in range(-2, 3):
                        m[y + r][x + c] = max(abs(r), abs(c)) != 1
    for i in range(8, n - 8):
        for r, c in ((6, i), (i, 6)):
            if m[r][c] is None:
                m[r][c] = i % 2 == 0
    _format(m, 0)
    if v >= 7:
        bits = _bch(v, 0x1F25)
        for i in range(18):
            m[i // 3][i % 3 + n - 11] = m[i % 3 + n - 11][i // 3] = bool(bits >> i & 1)
    return m


def _cells(m):
    """The data cells in the order they are filled: two columns at a time from the right, up and down in turn, past the timing column."""
    n, up, out = len(m), True, []
    for right in range(n - 1, 0, -2):
        right -= right <= 6
        for r in (range(n - 1, -1, -1) if up else range(n)):
            out += [(r, c) for c in (right, right - 1) if m[r][c] is None]
        up = not up
    return out


def _penalty(m):
    """How hard the pattern is on a reader (the standard's four rules): the mask with the lowest is used."""
    n, p = len(m), 0
    for lines in (m, list(zip(*m))):
        for line in lines:
            s = "".join("1" if x else "0" for x in line)
            run = 1
            for a, b in zip(s, s[1:] + "x"):
                if a == b:
                    run += 1
                    continue
                p += run - 2 if run >= 5 else 0
                run = 1
            p += 40 * sum(s.startswith(("10111010000", "00001011101"), i) for i in range(n - 10))
    p += 3 * sum(m[r][c] == m[r][c + 1] == m[r + 1][c] == m[r + 1][c + 1] for r in range(n - 1) for c in range(n - 1))
    return p + 10 * (abs(sum(map(sum, m)) * 20 - n * n * 10) // (n * n))


def matrix(text):
    raw = str(text).encode("utf-8")
    v = _version(len(raw))
    frame = _frame(v)
    bits = "".join(format(b, "08b") for b in _words(raw, v))
    cells, best = _cells(frame), None
    for k, flips in enumerate(MASKS):
        m = [row[:] for row in frame]
        _format(m, k)
        for i, (r, c) in enumerate(cells):
            m[r][c] = (bits[i:i + 1] == "1") ^ (flips(r, c) == 0)  # (the few cells past the last bit are 0)
        p = _penalty(m)
        if best is None or p < best[0]:
            best = (p, m)
    return best[1]


def _selfcheck():
    most = (14, 26, 42, 62, 84, 106, 122, 152, 180, 213)
    for v, size in enumerate(most, 1):
        m = matrix("a" * size)
        n = len(m)
        assert n == 17 + 4 * v and all(len(row) == n and None not in row for row in m), (v, n)
        ring = [[max(abs(r - 3), abs(c - 3)) != 2 for c in range(7)] for r in range(7)]
        for top, left in ((0, 0), (0, n - 7), (n - 7, 0)):
            assert [row[left:left + 7] for row in m[top:top + 7]] == ring, ("the three finders", v)
        assert [m[6][i] for i in range(8, n - 8)] == [i % 2 == 0 for i in range(8, n - 8)] == [m[i][6] for i in range(8, n - 8)], ("the timing lines", v)
        assert _version(size) == v and (v == 10 or _version(size + 1) == v + 1), ("each length in the smallest version that holds it", v)
        cells, words = _cells(_frame(v)), _words(b"a" * size, v)
        assert len(words) == sum(BLOCKS[v][1]) + BLOCKS[v][0] * len(BLOCKS[v][1]) and 0 <= len(cells) - 8 * len(words) < 8, ("every cell is used", v)
        n_ecc, blocks = BLOCKS[v]
        for b in range(len(set(blocks))):
            data = list(range(1, blocks[-1 if b else 0] + 1))
            whole = data + _ecc(data, n_ecc)
            for i in range(n_ecc):  # a block with its check bytes is 0 at every root of the generator
                s = 0
                for x in whole:
                    s = _mul(s, EXP[i]) ^ x
                assert s == 0, ("the check bytes", v, i)
    try:
        matrix("a" * 214)
        raise AssertionError("214 bytes were taken")
    except ValueError:
        pass
    # known codes: the format bits of level M with mask 0 and the version bits of 7, from the standard's own tables
    assert _bch(0, 0x537) ^ 0x5412 == 0b101010000010010 and _bch(5, 0x537) ^ 0x5412 == 0b100000011001110, "the format bits"
    assert _bch(7, 0x1F25) == 0b000111110010010100, "the version bits"
    assert _ecc([32, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236, 17, 236, 17], 10) == [196, 35, 39, 119, 235, 215, 231, 226, 93, 23], \
        "HELLO WORLD in 1-M: the worked example every tutorial has"
    link = "monday://pair?c=482109144352&f=" + "0123456789abcdef" * 2 + "&a=192.168.29.5:8790&a=100.101.102.103:8790&a=10.0.0.7:8790&a=quiet-otter-42.ngrok-free.app"
    try:
        import cv2
        import numpy as np
    except ImportError:
        print("qr self-check: OK (not read back here: no reader is installed)")
        return
    read, seen = cv2.QRCodeDetector(), 0
    for text in ("a", "https://monday.test/?q=ä€", link[:90], link, "x7:" * 71, *[("Q" * size) for size in most]):
        m = matrix(text)
        for px in (3, 4, 6, 9):
            img = np.full(((len(m) + 8) * px,) * 2, 255, np.uint8)
            for r, row in enumerate(m):
                for c, on in enumerate(row):
                    if on:
                        img[(r + 4) * px:(r + 5) * px, (c + 4) * px:(c + 5) * px] = 0
            got = read.detectAndDecode(img)[0]
            assert got == text, ("read back by OpenCV", len(text), px, got[:60])
            seen += 1
    print(f"qr self-check: OK ({seen} pictures read back by OpenCV)")


if __name__ == "__main__":
    _selfcheck()
