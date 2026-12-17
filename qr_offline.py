"""
Pure-Python, zero-dependency QR Code SVG generator (Byte mode, ECC Level L, Versions 1-6).
Supports URLs up to 134 UTF-8 bytes — ideal for local LAN URLs like http://192.168.137.1:8080/?code=482910
"""

# GF(256) with primitive polynomial 0x11D
_EXP = [0] * 512
_LOG = [0] * 256
_v = 1
for _i in range(255):
    _EXP[_i] = _v
    _LOG[_v] = _i
    _v <<= 1
    if _v & 0x100:
        _v ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_gen_poly(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        factor = _EXP[i]
        for j, c in enumerate(poly):
            nxt[j] ^= c
            nxt[j + 1] ^= _gf_mul(c, factor)
        poly = nxt
    return poly


def _rs_encode(data: list[int], ecc_len: int) -> list[int]:
    gen = _rs_gen_poly(ecc_len)
    rem = [0] * ecc_len
    for b in data:
        factor = b ^ rem[0]
        rem = rem[1:] + [0]
        if factor != 0:
            for i in range(ecc_len):
                rem[i] ^= _gf_mul(gen[i + 1], factor)
    return rem


# Version -> (total_codewords, ecc_per_block, num_blocks, align_centers)
# All Level L (1 block for v1-v5, 2 blocks for v6)
_VERSION_INFO = {
    1: (26, 7, 1, []),
    2: (44, 10, 1, [6, 18]),
    3: (70, 15, 1, [6, 22]),
    4: (100, 20, 1, [6, 26]),
    5: (134, 26, 1, [6, 30]),
    6: (172, 18, 2, [6, 34]),
}


def _select_version(byte_len: int) -> int:
    # Byte mode overhead: 4 bits mode + 8 bits len = 12 bits (+ 4 bits terminator -> 2 bytes)
    for ver, (total_cw, ecc_per_blk, n_blk, _) in _VERSION_INFO.items():
        data_cw = total_cw - ecc_per_blk * n_blk
        # max bytes = data_cw - 2 (mode+len takes 12 bits + 4 bits padding/terminator = 2 bytes)
        if byte_len <= data_cw - 2:
            return ver
    raise ValueError("Payload too long for offline QR (max 134 bytes)")


def _encode_data(payload: bytes, version: int) -> list[int]:
    total_cw, ecc_per_blk, n_blk, _ = _VERSION_INFO[version]
    data_cw = total_cw - ecc_per_blk * n_blk

    bits: list[int] = []

    def push(val: int, count: int) -> None:
        for i in range(count - 1, -1, -1):
            bits.append((val >> i) & 1)

    push(0b0100, 4)  # Byte mode
    push(len(payload), 8)  # Character count (versions 1-9)
    for b in payload:
        push(b, 8)

    # Terminator up to 4 zeros
    max_bits = data_cw * 8
    term = min(4, max_bits - len(bits))
    push(0, term)
    # Pad to byte boundary
    while len(bits) % 8 != 0:
        bits.append(0)

    cw = []
    for i in range(0, len(bits), 8):
        byte = 0
        for b in bits[i : i + 8]:
            byte = (byte << 1) | b
        cw.append(byte)

    pad_bytes = [0xEC, 0x11]
    p_idx = 0
    while len(cw) < data_cw:
        cw.append(pad_bytes[p_idx % 2])
        p_idx += 1

    # Split into blocks and interleave
    blk_size = data_cw // n_blk
    data_blocks = [cw[i * blk_size : (i + 1) * blk_size] for i in range(n_blk)]
    ecc_blocks = [_rs_encode(blk, ecc_per_blk) for blk in data_blocks]

    result: list[int] = []
    for i in range(blk_size):
        for blk in data_blocks:
            result.append(blk[i])
    for i in range(ecc_per_blk):
        for eblk in ecc_blocks:
            result.append(eblk[i])
    return result


def _format_bits(ecc_bits: int, mask: int) -> int:
    data = (ecc_bits << 3) | mask
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    return ((data << 10) | rem) ^ 0x5412


def _build_matrix(text: str) -> list[list[bool]]:
    payload = text.encode("utf-8")
    ver = _select_version(len(payload))
    codewords = _encode_data(payload, ver)
    size = ver * 4 + 17
    _, _, _, align = _VERSION_INFO[ver]

    modules = [[False] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: bool) -> None:
        modules[r][c] = val
        is_func[r][c] = True

    # Finder patterns + separators
    def draw_finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if 0 <= r < size and 0 <= c < size:
                    dark = (
                        0 <= dr <= 6
                        and 0 <= dc <= 6
                        and (
                            dr in (0, 6)
                            or dc in (0, 6)
                            or (2 <= dr <= 4 and 2 <= dc <= 4)
                        )
                    )
                    set_func(r, c, dark)

    draw_finder(0, 0)
    draw_finder(0, size - 7)
    draw_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        set_func(6, i, i % 2 == 0)
        set_func(i, 6, i % 2 == 0)

    # Alignment patterns
    for r0 in align:
        for c0 in align:
            if (r0 == 6 and c0 == 6) or (r0 == 6 and c0 == size - 7) or (r0 == size - 7 and c0 == 6):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) != 1
                    set_func(r0 + dr, c0 + dc, dark)

    # Reserve format info areas + dark module
    for i in range(9):
        if i != 6:
            set_func(8, i, False)
            set_func(i, 8, False)
    for i in range(8):
        set_func(8, size - 1 - i, False)
        set_func(size - 1 - i, 8, False)
    set_func(size - 8, 8, True)

    # Place data bits
    bit_stream = []
    for cw in codewords:
        for i in range(7, -1, -1):
            bit_stream.append(bool((cw >> i) & 1))

    bit_idx = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not is_func[r][c]:
                    val = bit_stream[bit_idx] if bit_idx < len(bit_stream) else False
                    bit_idx += 1
                    modules[r][c] = val
        col -= 2
        upward = not upward

    # Apply mask 0 ((r + c) % 2 == 0) — simple, deterministic, valid for all versions
    mask = 0
    for r in range(size):
        for c in range(size):
            if not is_func[r][c] and (r + c) % 2 == 0:
                modules[r][c] = not modules[r][c]

    # Write format info (ECC Level L = 0b01)
    fmt = _format_bits(0b01, mask)
    for i in range(6):
        bit = bool((fmt >> i) & 1)
        modules[i][8] = bit
    modules[7][8] = bool((fmt >> 6) & 1)
    modules[8][8] = bool((fmt >> 7) & 1)
    modules[8][7] = bool((fmt >> 8) & 1)
    for i in range(9, 15):
        modules[8][14 - i] = bool((fmt >> i) & 1)

    for i in range(8):
        modules[8][size - 1 - i] = bool((fmt >> i) & 1)
    for i in range(8, 15):
        modules[size - 15 + i][8] = bool((fmt >> i) & 1)

    return modules


def generate_qr_svg(text: str, box_size: int = 8, border: int = 3) -> str:
    matrix = _build_matrix(text)
    n = len(matrix)
    dim = (n + border * 2) * box_size
    rects = []
    for r, row in enumerate(matrix):
        for c, dark in enumerate(row):
            if dark:
                x = (c + border) * box_size
                y = (r + border) * box_size
                rects.append(f'<rect x="{x}" y="{y}" width="{box_size}" height="{box_size}"/>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" '
        f'width="{dim}" height="{dim}" shape-rendering="crispEdges">'
        f'<rect width="100%" height="100%" fill="#ffffff"/>'
        f'<g fill="#0b1220">{"".join(rects)}</g></svg>'
    )
