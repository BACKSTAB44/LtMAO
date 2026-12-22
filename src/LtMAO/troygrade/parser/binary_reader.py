"""
Stage 1: Troybin binary parser.
Reads .troybin files (version 1 old, version 2 new) into hash→value pairs.
Direct port of TroybinConverter readOld/readNew/read from _bundle.cjs lines 662-875.
"""

import struct
import re
import math


# ── Value sanitizer ──────────────────────────────────────────────────────────

RE_TRUE = re.compile(r"^true$")
RE_FALSE = re.compile(r"^false$")
RE_NAN = re.compile(r"^NaN$")
RE_INT = re.compile(r"^[-+]?\d+$")
RE_DECIMAL = re.compile(r"^[+-]?\d*\.?\d+(?:[Ee][+-]?\d+)?$")
RE_INT_VEC = re.compile(r"^(?:[-+]?\d+\s+)+(?:[-+]?\d+)*$")
RE_DECIMAL_VEC = re.compile(
    r"^(?:[+-]?(?:\d+\.\d*|\d*\.\d+|\d+)(?:[Ee][+-]?\d+)?\s+)"
    r"+([+-]?(?:\d+\.\d*|\d*\.\d+|\d+)(?:[Ee][+-]?\d+)?)$"
)


def sanitize_str(data):
    if RE_TRUE.match(data):
        return 1
    if RE_FALSE.match(data):
        return 0
    if RE_NAN.match(data):
        return float("nan")

    if RE_INT_VEC.match(data):
        parts = data.replace("\t", " ").split(" ")
        return [float(p) for p in parts if p]

    if RE_DECIMAL_VEC.match(data):
        parts = data.replace("\t", " ").split(" ")
        return [float(p) for p in parts if p]

    if RE_INT.match(data):
        return float(data)

    if RE_DECIMAL.match(data):
        return float(data)

    return data


# ── Binary stream reader ────────────────────────────────────────────────────

class BinaryStream:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def read_bytes(self, n):
        result = self.data[self.pos:self.pos + n]
        self.pos += n
        return result

    def skip(self, n):
        self.pos += n

    def read_u8(self):
        val = struct.unpack_from("<B", self.data, self.pos)[0]
        self.pos += 1
        return val

    def read_u16(self):
        val = struct.unpack_from("<H", self.data, self.pos)[0]
        self.pos += 2
        return val

    def read_i16(self):
        val = struct.unpack_from("<h", self.data, self.pos)[0]
        self.pos += 2
        return val

    def read_u32(self):
        val = struct.unpack_from("<I", self.data, self.pos)[0]
        self.pos += 4
        return val

    def read_i32(self):
        val = struct.unpack_from("<i", self.data, self.pos)[0]
        self.pos += 4
        return val

    def read_f32(self):
        val = struct.unpack_from("<f", self.data, self.pos)[0]
        self.pos += 4
        return val


# ── Format config for readNumbers ────────────────────────────────────────────

FMT_MAP = {
    "<i": ("read_i32", 4),
    "<f": ("read_f32", 4),
    "<B": ("read_u8", 1),
    "<h": ("read_i16", 2),
    "<H": ("read_u16", 2),
}


# ── Old format reader (version 1) ───────────────────────────────────────────

def read_old(stream: BinaryStream):
    stream.skip(3)
    entry_count = stream.read_u32()
    data_count = stream.read_u32()

    offsets = {}
    offset_indices = []
    for _ in range(entry_count):
        h = stream.read_u32()
        o = stream.read_u32()
        offsets[h] = o
        offset_indices.append(h)

    data = stream.read_bytes(data_count)
    result = []

    data_length = len(data)
    for idx in offset_indices:
        offset = offsets[idx]
        end = data.find(b"\\0", offset)
        if end == -1:
            end = data_length
        value = data[offset:end].decode("latin-1")
        result.append({"hash": idx, "value": sanitize_str(value)})

    return result


# ── New format reader (version 2) ───────────────────────────────────────────

def read_bools(stream: BinaryStream):
    num = stream.read_u16()
    keys = [stream.read_u32() for _ in range(num)]
    bytes_count = num // 8 + (1 if num % 8 > 0 else 0)
    bools_data = stream.read_bytes(bytes_count)
    result = []
    for j in range(num):
        bit = (bools_data[j // 8] >> (j % 8)) & 1
        result.append({"hash": keys[j], "value": int(bit)})
    return result


def read_numbers(stream: BinaryStream, fmt, count, mul):
    reader_name, size = FMT_MAP[fmt]
    num = stream.read_u16()
    keys = [stream.read_u32() for _ in range(num)]
    result = []

    read_value = getattr(stream, reader_name)
    for j in range(num):
        tmp = []
        for _ in range(count):
            raw = read_value()
            value = raw * mul
            if count != 1 or mul != 1:
                # JS toFixed(1) rounds to 1 decimal place
                tmp.append(round(value, 1))
            else:
                tmp.append(value)

        if count == 1:
            result.append({"hash": keys[j], "value": tmp[0]})
        else:
            result.append({"hash": keys[j], "value": tmp})

    return result


def read_strings(stream: BinaryStream, strings_length):
    offsets = read_numbers(stream, "<H", 1, 1)
    data = stream.read_bytes(strings_length)
    result = []

    data_length = len(data)
    for entry in offsets:
        offset = int(entry["value"])
        end = data.find(b"\\0", offset)
        if end == -1:
            end = data_length
        value = data[offset:end].decode("latin-1")
        result.append({"hash": entry["hash"], "value": sanitize_str(value)})

    return result


def read_new(stream: BinaryStream):
    strings_length = stream.read_u16()
    flags = stream.read_u16()
    if flags == 0:
        flags = stream.read_u16()

    read_conf = [
        ("<i", 1, 1),      # 0
        ("<f", 1, 1),      # 1
        ("<B", 1, 0.1),    # 2
        ("<h", 1, 1),      # 3
        ("<B", 1, 1),      # 4
        None,               # 5 = bools
        ("<B", 3, 0.1),    # 6
        ("<f", 3, 1),      # 7
        ("<B", 2, 0.1),    # 8
        ("<f", 2, 1),      # 9
        ("<B", 4, 0.1),    # 10
        ("<f", 4, 1),      # 11
        "strings",          # 12
        ("<i", 1, 1),      # 13
    ]

    target = []

    for i in range(16):
        if not (flags & (1 << i)):
            continue
        if i >= len(read_conf):
            continue

        conf = read_conf[i]

        if conf is None:
            # Bools (flag 5)
            target.extend(read_bools(stream))
        elif conf == "strings":
            # Strings (flag 12)
            target.extend(read_strings(stream, strings_length))
        else:
            fmt, count, mul = conf
            target.extend(read_numbers(stream, fmt, count, mul))

    return target


# ── Main read function ──────────────────────────────────────────────────────

def read_troybin_binary(data: bytes) -> list:
    """
    Parse a troybin binary file into a list of {hash: int, value: ...} entries.
    """
    if not data:
        raise ValueError("Empty troybin data")

    stream = BinaryStream(data)
    version = stream.read_u8()

    if version == 2:
        return read_new(stream)
    elif version == 1:
        return read_old(stream)
    else:
        raise ValueError(f"Unknown troybin version: {version}")
