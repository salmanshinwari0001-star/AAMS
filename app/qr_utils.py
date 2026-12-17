"""Pure-Python ISO/IEC 18004 QR Code encoder (Byte mode, ECC Level M, Versions 1-4).

Generates opaque-token QR codes with zero external QR dependency and renders
them as crisp PNG bytes (via Pillow), inline SVG, or a matrix of booleans.
"""
from __future__ import annotations

from io import BytesIO

# GF(256) with primitive polynomial 0x11D (x^8 + x^4 + x^3 + x^2 + 1).
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        root = _EXP[i]
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, root)
        poly = nxt
    return poly


def _rs_remainder(data: list[int], degree: int) -> list[int]:
    gen = _rs_generator(degree)
    buf = list(data) + [0] * degree
    for i in range(len(data)):
        factor = buf[i]
        if factor != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], factor)
    return buf[len(data):]


# (version, size, total_data_bytes, ec_bytes_per_block, num_blocks, alignment_centers)
# All values for ECC Level M (15% recovery), single-block for V1-V3 and 2 blocks for V4.
_VERSIONS: tuple[tuple[int, int, int, int, int, tuple[int, ...]], ...] = (
    (1, 21, 16, 10, 1, ()),
    (2, 25, 28, 16, 1, (6, 18)),
    (3, 29, 44, 26, 1, (6, 22)),
    (4, 33, 64, 18, 2, (6, 26)),
)

# Precomputed 15-bit BCH(15,5) format strings for ECC Level M (indicator 00) and masks 0..7.
_FORMAT_BITS_M = (
    0x5412, 0x5125, 0x5E7C, 0x5B4B, 0x45F9, 0x40CE, 0x4F97, 0x4AA0,
)


def _select_version(byte_len: int) -> tuple[int, int, int, int, int, tuple[int, ...]]:
    for spec in _VERSIONS:
        _ver, _sz, data_cap, _ec, _blocks, _align = spec
        # Byte mode indicator (4 bits) + length (8 bits for V1-V9) + payload + min 4-bit terminator.
        if byte_len + 2 <= data_cap:
            return spec
    raise ValueError(f"QR payload too long ({byte_len} bytes; max 62 bytes for Version 4-M).")


def _encode_codewords(payload: bytes, data_cap: int, ec_len: int, num_blocks: int) -> list[int]:
    bits: list[int] = [0, 1, 0, 0]  # Byte mode indicator
    length = len(payload)
    for shift in range(7, -1, -1):
        bits.append((length >> shift) & 1)
    for byte in payload:
        for shift in range(7, -1, -1):
            bits.append((byte >> shift) & 1)
    max_bits = data_cap * 8
    term = min(4, max_bits - len(bits))
    bits.extend([0] * term)
    while len(bits) % 8 != 0:
        bits.append(0)
    data: list[int] = []
    for i in range(0, len(bits), 8):
        val = 0
        for b in bits[i:i + 8]:
            val = (val << 1) | b
        data.append(val)
    pad_bytes = (0xEC, 0x11)
    p_idx = 0
    while len(data) < data_cap:
        data.append(pad_bytes[p_idx % 2])
        p_idx += 1

    block_size = data_cap // num_blocks
    data_blocks = [data[i * block_size:(i + 1) * block_size] for i in range(num_blocks)]
    ec_blocks = [_rs_remainder(blk, ec_len) for blk in data_blocks]
    out: list[int] = []
    for i in range(block_size):
        for blk in data_blocks:
            out.append(blk[i])
    for i in range(ec_len):
        for blk in ec_blocks:
            out.append(blk[i])
    return out


def _place_function_patterns(size: int, align: tuple[int, ...]) -> tuple[list[list[bool]], list[list[bool]]]:
    modules = [[False] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def set_mod(r: int, c: int, val: bool) -> None:
        modules[r][c] = val
        reserved[r][c] = True

    def place_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                if 0 <= dr <= 6 and 0 <= dc <= 6:
                    dark = dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4)
                    set_mod(r, c, dark)
                else:
                    set_mod(r, c, False)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    # Alignment patterns
    for ar in align:
        for ac in align:
            if reserved[ar][ac]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) in (0, 2)
                    set_mod(ar + dr, ac + dc, dark)

    # Timing patterns
    for i in range(8, size - 8):
        dark = (i % 2) == 0
        if not reserved[6][i]:
            set_mod(6, i, dark)
        if not reserved[i][6]:
            set_mod(i, 6, dark)

    # Dark module
    set_mod(size - 8, 8, True)

    # Reserve format info strips
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(8):
        reserved[8][size - 1 - i] = True
    for i in range(7):
        reserved[size - 1 - i][8] = True
    return modules, reserved


def _apply_format_bits(modules: list[list[bool]], size: int, mask_idx: int) -> None:
    fmt = _FORMAT_BITS_M[mask_idx]
    for i in range(6):
        modules[8][i] = bool((fmt >> (14 - i)) & 1)
    modules[8][7] = bool((fmt >> 8) & 1)
    modules[8][8] = bool((fmt >> 7) & 1)
    modules[7][8] = bool((fmt >> 6) & 1)
    for i in range(6):
        modules[5 - i][8] = bool((fmt >> (5 - i)) & 1)

    for i in range(7):
        modules[size - 1 - i][8] = bool((fmt >> (14 - i)) & 1)
    for i in range(8):
        modules[8][size - 8 + i] = bool((fmt >> (7 - i)) & 1)


def _mask_bit(mask_idx: int, r: int, c: int) -> bool:
    if mask_idx == 0:
        return (r + c) % 2 == 0
    if mask_idx == 1:
        return r % 2 == 0
    if mask_idx == 2:
        return c % 3 == 0
    if mask_idx == 3:
        return (r + c) % 3 == 0
    if mask_idx == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask_idx == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask_idx == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _penalty(modules: list[list[bool]], size: int) -> int:
    score = 0
    # Rule 1: runs of 5+ same-color modules
    for line in modules:
        run = 1
        for i in range(1, size):
            if line[i] == line[i - 1]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2
    for c in range(size):
        run = 1
        for r in range(1, size):
            if modules[r][c] == modules[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2
    # Rule 2: 2x2 blocks
    for r in range(size - 1):
        for c in range(size - 1):
            v = modules[r][c]
            if v == modules[r][c + 1] == modules[r + 1][c] == modules[r + 1][c + 1]:
                score += 3
    # Rule 4: dark/light balance
    dark = sum(sum(row) for row in modules)
    total = size * size
    pct = (dark * 100) // total
    score += (abs(pct - 50) // 5) * 10
    return score


def encode_qr_matrix(text: str) -> list[list[bool]]:
    """Return a square boolean matrix (True = dark module) for `text`."""
    payload = text.encode("utf-8")
    _ver, size, data_cap, ec_len, num_blocks, align = _select_version(len(payload))
    codewords = _encode_codewords(payload, data_cap, ec_len, num_blocks)
    bits: list[bool] = []
    for cw in codewords:
        for shift in range(7, -1, -1):
            bits.append(bool((cw >> shift) & 1))

    base, reserved = _place_function_patterns(size, align)
    bit_idx = 0
    up = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if up else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not reserved[r][c]:
                    base[r][c] = bits[bit_idx] if bit_idx < len(bits) else False
                    bit_idx += 1
        up = not up
        col -= 2

    best_score: int | None = None
    best_matrix: list[list[bool]] = base
    for mask_idx in range(8):
        cand = [row[:] for row in base]
        for r in range(size):
            for c in range(size):
                if not reserved[r][c] and _mask_bit(mask_idx, r, c):
                    cand[r][c] = not cand[r][c]
        _apply_format_bits(cand, size, mask_idx)
        score = _penalty(cand, size)
        if best_score is None or score < best_score:
            best_score = score
            best_matrix = cand
    return best_matrix


def render_qr_svg(text: str, *, scale: int = 6, border: int = 4) -> str:
    """Render `text` as a standalone SVG QR code string."""
    matrix = encode_qr_matrix(text)
    size = len(matrix)
    dim = (size + 2 * border) * scale
    rects = []
    for r, row in enumerate(matrix):
        for c, dark in enumerate(row):
            if dark:
                rects.append(
                    f'<rect x="{(c + border) * scale}" y="{(r + border) * scale}" '
                    f'width="{scale}" height="{scale}" fill="#000"/>'
                )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{dim}" height="{dim}" '
        f'viewBox="0 0 {dim} {dim}"><rect width="100%" height="100%" fill="#fff"/>'
        f'{"".join(rects)}</svg>'
    )


def render_qr_png_bytes(text: str, *, scale: int = 8, border: int = 4) -> bytes:
    """Render `text` as crisp PNG bytes using Pillow (grayscale RGB)."""
    from PIL import Image, ImageDraw

    matrix = encode_qr_matrix(text)
    size = len(matrix)
    dim = (size + 2 * border) * scale
    img = Image.new("RGB", (dim, dim), "white")
    draw = ImageDraw.Draw(img)
    for r, row in enumerate(matrix):
        for c, dark in enumerate(row):
            if dark:
                x0 = (c + border) * scale
                y0 = (r + border) * scale
                draw.rectangle((x0, y0, x0 + scale - 1, y0 + scale - 1), fill="black")
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
