"""Multisim .ms14 容器编解码。

格式：36 字节魔数 + u64 原始总长 + 若干分段（u32 原长、u32 压缩长、PKWare DCL Implode 数据），
每段原长 900000。Multisim 自己用 ASCII 字面量编码、4 KB 字典（头两字节 1, 6），这里也一样。
码表取自 PKWare DCL 格式（与 StormLib / node-pkware 相同）。
"""
import struct

MAGIC = b"MSMCompressedElectronicsWorkbenchXML"
SECTION = 900_000
WINDOW = 4096          # 字典 6 位低位 → 最远距离 4096
MAX_LEN = 518          # 519 是结束码

CH_BITS_ASC = (
    11, 12, 12, 12, 12, 12, 12, 12, 12, 8, 7, 12, 12, 7, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12,
    12, 12, 13, 12, 12, 12, 12, 12, 4, 10, 8, 12, 10, 12, 10, 8, 7, 7, 8, 9, 7, 6, 7, 8, 7, 6,
    7, 7, 7, 7, 8, 7, 7, 8, 8, 12, 11, 7, 9, 11, 12, 6, 7, 6, 6, 5, 7, 8, 8, 6, 11, 9, 6, 7, 6,
    6, 7, 11, 6, 6, 6, 7, 9, 8, 9, 9, 11, 8, 11, 9, 12, 8, 12, 5, 6, 6, 6, 5, 6, 6, 6, 5, 11, 7,
    5, 6, 5, 5, 6, 10, 5, 5, 5, 5, 8, 7, 8, 8, 10, 11, 11, 12, 12, 12, 13, 13, 13, 13, 13, 13,
    13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13,
    13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 12, 12, 12, 12,
    12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12,
    12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 13, 12,
    13, 13, 13, 12, 13, 13, 13, 12, 13, 13, 13, 13, 12, 13, 13, 13, 12, 12, 12, 13, 13, 13, 13,
    13, 13, 13, 13, 13, 13, 13,
)
CH_CODE_ASC = (
    1168, 4064, 2016, 3040, 992, 3552, 1504, 2528, 480, 184, 98, 3808, 1760, 34, 2784, 736,
    3296, 1248, 2272, 224, 3936, 1888, 2912, 864, 3424, 1376, 4672, 2400, 352, 3680, 1632, 2656,
    15, 592, 56, 608, 80, 3168, 912, 216, 66, 2, 88, 432, 124, 41, 60, 152, 92, 9, 28, 108, 44,
    76, 24, 12, 116, 232, 104, 1120, 144, 52, 176, 1808, 2144, 49, 84, 17, 33, 23, 20, 168, 40,
    1, 784, 304, 62, 100, 30, 46, 36, 1296, 14, 54, 22, 68, 48, 200, 464, 208, 272, 72, 1552,
    336, 96, 136, 4000, 7, 38, 6, 58, 27, 26, 42, 10, 11, 528, 4, 19, 50, 3, 29, 18, 400, 13,
    21, 5, 25, 8, 120, 240, 112, 656, 1040, 16, 1952, 2976, 928, 576, 7232, 3136, 5184, 1088,
    6208, 2112, 4160, 64, 8064, 3968, 6016, 1920, 7040, 2944, 4992, 896, 7552, 3456, 5504, 1408,
    6528, 2432, 4480, 384, 7808, 3712, 5760, 1664, 6784, 2688, 4736, 640, 7296, 3200, 5248,
    1152, 6272, 2176, 4224, 128, 7936, 3840, 5888, 1792, 6912, 2816, 4864, 3488, 1440, 2464,
    416, 3744, 1696, 2720, 672, 3232, 1184, 2208, 160, 3872, 1824, 2848, 800, 3360, 1312, 2336,
    288, 3616, 1568, 2592, 544, 3104, 1056, 2080, 32, 4032, 1984, 3008, 960, 3520, 1472, 2496,
    448, 3776, 1728, 2752, 704, 3264, 1216, 2240, 192, 3904, 1856, 2880, 832, 768, 3392, 7424,
    3328, 5376, 1344, 1280, 6400, 2304, 2368, 4352, 256, 7680, 3584, 320, 5632, 1536, 6656,
    3648, 1600, 2624, 2560, 4608, 512, 7168, 3072, 5120, 1024, 6144, 2048, 4096, 0,
)
LEN_BITS = (3, 2, 3, 3, 4, 4, 4, 5, 5, 5, 5, 6, 6, 6, 7, 7)
LEN_CODE = (5, 3, 1, 6, 10, 2, 12, 20, 4, 24, 8, 48, 16, 32, 64, 0)
EX_LEN_BITS = (0, 0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8)
LEN_BASE = (0, 1, 2, 3, 4, 5, 6, 7, 8, 10, 14, 22, 38, 70, 134, 262)
DIST_BITS = (
    2, 4, 4, 5, 5, 5, 5, 6, 6, 6, 6, 6, 6, 6, 6, 6, 6, 6, 6, 6, 6, 6, 7, 7, 7, 7, 7, 7, 7, 7, 7,
    7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8,
    8, 8,
)
DIST_CODE = (
    3, 13, 5, 25, 9, 17, 1, 62, 30, 46, 14, 54, 22, 38, 6, 58, 26, 42, 10, 50, 18, 34, 66, 2,
    124, 60, 92, 28, 108, 44, 76, 12, 116, 52, 84, 20, 100, 36, 68, 4, 120, 56, 88, 24, 104, 40,
    72, 8, 240, 112, 176, 48, 208, 80, 144, 16, 224, 96, 160, 32, 192, 64, 128, 0,
)


def _lut(codes, bits, width):
    """码字按低位先出的顺序排列，用 width 位窗口直接查表得到 (符号, 码长)。"""
    table = [None] * (1 << width)
    for sym, (code, n) in enumerate(zip(codes, bits)):
        for fill in range(1 << (width - n)):
            table[code | (fill << n)] = (sym, n)
    return table


_LIT = _lut(CH_CODE_ASC, CH_BITS_ASC, 13)
_DIST = _lut(DIST_CODE, DIST_BITS, 8)

# 长度 2..519 → (码字, 位数)：1 位标志 + 长度码 + 额外位
_LEN_TOKEN = {}
for _i in range(16):
    for _extra in range(1 << EX_LEN_BITS[_i]):
        _LEN_TOKEN[LEN_BASE[_i] + _extra + 2] = (
            (_extra << (LEN_BITS[_i] + 1)) | (LEN_CODE[_i] << 1) | 1, LEN_BITS[_i] + EX_LEN_BITS[_i] + 1)
# 低 16 位直接查出完整长度记号，避免解码时再做一次前缀码和额外位拼接
_LEN_FULL = [None] * 65536
for _length, (_code, _bits) in _LEN_TOKEN.items():
    for _fill in range(1 << (16 - _bits)):
        _LEN_FULL[_code | (_fill << _bits)] = (_length, _bits)
_LIT_TOKEN = [(CH_CODE_ASC[b] << 1, CH_BITS_ASC[b] + 1) for b in range(256)]
# 距离 0..4095 → (高位码 + 6 位低位, 总位数)；长度 2 的低位只有 2 位，本编码器不发长度 2
_DIST_TOKEN = [(DIST_CODE[d >> 6] | ((d & 0x3F) << DIST_BITS[d >> 6]), DIST_BITS[d >> 6] + 6)
               for d in range(WINDOW)]


def explode(block: bytes) -> bytes:
    """解压一个 DCL Implode 数据块。"""
    if len(block) < 2:
        raise ValueError("不是 DCL Implode 数据")
    ascii_lit, dict_bits = block[0], block[1]
    if ascii_lit > 1 or not 4 <= dict_bits <= 6:
        raise ValueError("不是 DCL Implode 数据")
    buf = bytes(block[2:]) + b"\0" * 8
    out = bytearray()
    acc = nbits = bp = 0                         # 位流累加器：低位先出，acc 的末 nbits 位有效
    lit, leng, dist = _LIT, _LEN_FULL, _DIST
    append = out.append
    # 一个记号最长 30 位（长度 16 位 + 距离 14 位）；不足 32 位时一次向 64 位补齐，减少读入次数
    while True:
        if nbits < 32:
            chunk = buf[bp:bp + ((64 - nbits + 7) >> 3)]
            if not chunk:
                raise ValueError("压缩数据损坏：位流耗尽")
            acc |= int.from_bytes(chunk, "little") << nbits
            nbits += len(chunk) * 8
            bp += len(chunk)
        v = acc
        if not v & 1:                                   # 字面量
            if ascii_lit:
                sym, n = lit[(v >> 1) & 0x1FFF]
            else:
                sym, n = (v >> 1) & 0xFF, 8
            n += 1
            acc >>= n
            nbits -= n
            append(sym)
            continue
        length, bits = leng[v & 0xFFFF]
        acc >>= bits
        nbits -= bits
        if length == 519:
            break
        hi, n = dist[acc & 0xFF]
        low_bits = 2 if length == 2 else dict_bits
        d = ((hi << low_bits) | ((acc >> n) & ((1 << low_bits) - 1))) + 1
        bits = n + low_bits
        acc >>= bits
        nbits -= bits
        start = len(out) - d
        if start < 0:
            raise ValueError("压缩数据损坏：距离越界")
        if d >= length:
            out += out[start:start + length]
        else:                                           # 重叠复制的内容就是最后 d 个字节的重复
            piece = bytes(out[start:])
            times, rest = divmod(length, d)
            out += piece * times
            if rest:
                out += piece[:rest]
    return bytes(out)


def _match_len(data, a, b, limit):
    """data[a:] 与 data[b:] 的公共前缀长度（不超过 limit）。"""
    length = 0
    while length < limit:
        step = min(32, limit - length)      # 32 字节切块走 memcmp；实测比逐字节或倍增二分都快
        if data[a + length:a + length + step] == data[b + length:b + length + step]:
            length += step
            continue
        while length < limit and data[a + length] == data[b + length]:
            length += 1
        break
    return length


def implode(data: bytes) -> bytes:
    """贪心 LZ77 压缩成 DCL Implode（ASCII 字面量、4 KB 字典）。"""
    out = bytearray(b"\x01\x06")
    acc = nacc = 0
    # 三个分支内联同一段 32 位冲刷；函数调用本身在大 XML 上能测出约一成开销

    last_pos: dict[bytes, int] = {}
    n = len(data)
    i = 0
    while i < n:
        length = 0
        if i + 3 <= n:
            key = data[i:i + 3]
            c = last_pos.get(key)
            last_pos[key] = i
            if c is not None and i - c <= WINDOW:
                length = _match_len(data, c, i, min(MAX_LEN, n - i))
        if length >= 3:
            length_code, length_bits = _LEN_TOKEN[length]
            dist_code, dist_bits = _DIST_TOKEN[i - c - 1]
            acc |= (length_code | (dist_code << length_bits)) << nacc
            nacc += length_bits + dist_bits
            if nacc >= 32:
                out.extend((acc & 0xFFFFFFFF).to_bytes(4, "little"))
                acc >>= 32
                nacc -= 32
            for j in range(i + 1, min(i + length, n - 2)):
                last_pos[data[j:j + 3]] = j
            i += length
        else:
            code, bits = _LIT_TOKEN[data[i]]
            acc |= code << nacc
            nacc += bits
            if nacc >= 32:
                out.extend((acc & 0xFFFFFFFF).to_bytes(4, "little"))
                acc >>= 32
                nacc -= 32
            i += 1
    code, bits = _LEN_TOKEN[519]
    acc |= code << nacc
    nacc += bits
    if nacc >= 32:
        out.extend((acc & 0xFFFFFFFF).to_bytes(4, "little"))
        acc >>= 32
        nacc -= 32
    if nacc:
        out += acc.to_bytes((nacc + 7) // 8, "little")
    return bytes(out)


def decode(data: bytes) -> bytes:
    """.ms14 文件内容 → XML 字节。"""
    if not data.startswith(MAGIC):
        raise ValueError("不是 Multisim 压缩文件（缺少 MSMCompressedElectronicsWorkbenchXML 头）")
    if len(data) < len(MAGIC) + 8:
        raise ValueError("Multisim 压缩文件截断：缺少长度字段")
    total = struct.unpack_from("<Q", data, len(MAGIC))[0]
    pos = len(MAGIC) + 8
    parts, size = [], 0
    while size < total:
        if pos + 8 > len(data):
            raise ValueError("Multisim 压缩文件截断：分段头不完整")
        raw_len, comp_len = struct.unpack_from("<II", data, pos)
        pos += 8
        if raw_len == 0 or comp_len == 0 or size + raw_len > total:
            raise ValueError(f"分段长度无效：原长 {raw_len}、压缩长 {comp_len}、总长 {total}")
        if pos + comp_len > len(data):
            raise ValueError("Multisim 压缩文件截断：分段数据不完整")
        part = explode(data[pos:pos + comp_len])
        if len(part) != raw_len:
            raise ValueError(f"分段长度不符：应为 {raw_len}，得到 {len(part)}")
        parts.append(part)
        size += raw_len
        pos += comp_len
    if pos != len(data):
        raise ValueError(f"Multisim 压缩文件末尾多出 {len(data) - pos} 字节")
    return b"".join(parts)


def encode(xml: bytes) -> bytes:
    """XML 字节 → .ms14 文件内容。"""
    chunks = [MAGIC, struct.pack("<Q", len(xml))]
    for k in range(0, len(xml), SECTION):
        part = xml[k:k + SECTION]
        comp = implode(part)
        chunks += [struct.pack("<II", len(part), len(comp)), comp]
    return b"".join(chunks)
