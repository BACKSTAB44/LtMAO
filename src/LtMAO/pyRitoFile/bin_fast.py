"""Faster BIN reading and writing for Bumpath.

read() returns the same objects as BIN.read(skip_ambiguous_entries=True,
fast_hash_width=True), and write() produces the same bytes as BIN.write().
Anything unusual (patch files, legacy or damaged BINs) is handed back to
those two, so this module only has to be fast on ordinary files.

Keep this in step with bin.py when the BIN format changes.
"""
from struct import Struct

from .bin import BIN, BINEntry, BINField, BINHasher, BINType
from .hash_width import resolve_object_body_hash_widths
from .helper import FNV1a
from .structs import Matrix4, Vector
from .wad import WADHasher


class _Unusual(Exception):
    """This BIN needs the full reader or writer."""


_U16 = Struct('<H')
_U32 = Struct('<I')
_U64 = Struct('<Q')
_F32 = Struct('<f')
_VEC2 = Struct('<2f')
_VEC3 = Struct('<3f')
_VEC4 = Struct('<4f')
_MTX4 = Struct('<16f')
_RGBA = Struct('<4B')
_ENTRY_HEADER = Struct('<IH')   # hash, field count
_FIELD_HEADER = Struct('<IB')   # hash, type

_TYPES = [None] * 256
for _type in BINType:
    _TYPES[_type.value] = _type

_HASH = BINType.HASH.value
_LINK = BINType.LINK.value
_LIST = BINType.LIST.value
_MAP = BINType.MAP.value
_OPTION = BINType.OPTION.value
_POINTER = BINType.POINTER.value
_EMBED = BINType.EMBED.value
_CONTAINERS = (_LIST, BINType.LIST2.value, _MAP, _OPTION)


# ------------------------------------------------------------------ reading
#
# Every reader takes (data, position, state) and returns (value, position).
# state is [strict, wide_offsets, saw_hash]. A strict read also checks all the
# declared sizes. When those agree with 4-byte hashes there is nothing for the
# hash width search to find, so it can be skipped.

def _scalar(compiled):
    unpack = compiled.unpack_from
    size = compiled.size

    def read(data, pos, state):
        return unpack(data, pos)[0], pos + size

    return read


def _read_bool(data, pos, state):
    return data[pos] != 0, pos + 1


def _read_u8(data, pos, state):
    return data[pos], pos + 1


def _read_vector(compiled):
    unpack = compiled.unpack_from
    size = compiled.size

    def read(data, pos, state):
        return Vector(*unpack(data, pos)), pos + size

    return read


def _read_mtx4(data, pos, state):
    return Matrix4(*_MTX4.unpack_from(data, pos)), pos + 64


def _read_rgba(data, pos, state):
    return _RGBA.unpack_from(data, pos), pos + 4


def _read_string(data, pos, state):
    start = pos + 2
    end = start + _U16.unpack_from(data, pos)[0]
    if end > len(data):
        raise _Unusual
    return data[start:end].decode('utf-8'), end


def _read_hash(data, pos, state):
    state[2] = True
    if pos in state[1]:
        return '%016x' % _U64.unpack_from(data, pos)[0], pos + 8
    return '%08x' % _U32.unpack_from(data, pos)[0], pos + 4


def _read_file(data, pos, state):
    return '%016x' % _U64.unpack_from(data, pos)[0], pos + 8


def _read_link(data, pos, state):
    return '%08x' % _U32.unpack_from(data, pos)[0], pos + 4


def _fill_list(field, data, pos, state):
    code = data[pos]
    field.value_type = _TYPES[code]
    reader = _READERS[code]
    if reader is None or (state[0] and code in _CONTAINERS):
        raise _Unusual
    size = _U32.unpack_from(data, pos + 1)[0]
    count = _U32.unpack_from(data, pos + 5)[0]
    pos += 9
    end = pos - 4 + size
    # Never trust a count that cannot fit in the file.
    if count > len(data):
        raise _Unusual
    items = []
    append = items.append
    for _ in range(count):
        item, pos = reader(data, pos, state)
        append(item)
    if state[0] and pos != end:
        raise _Unusual
    field.data = items
    return pos


def _fill_struct(field, data, pos, state):
    class_hash = _U32.unpack_from(data, pos)[0]
    field.hash_type = '%08x' % class_hash
    pos += 4
    if not class_hash:
        field.data = None
        return pos
    size = _U32.unpack_from(data, pos)[0]
    count = _U16.unpack_from(data, pos + 4)[0]
    pos += 4
    end = pos + size
    pos += 2
    field.data, pos = _read_fields(data, pos, count, state)
    if state[0] and pos != end:
        raise _Unusual
    return pos


def _fill_option(field, data, pos, state):
    code = data[pos]
    field.value_type = _TYPES[code]
    if field.value_type is None or (state[0] and code in _CONTAINERS):
        raise _Unusual
    present = data[pos + 1]
    pos += 2
    if present:
        reader = _READERS[code]
        if reader is None:
            raise _Unusual
        field.data, pos = reader(data, pos, state)
    else:
        field.data = None
    return pos


def _fill_map(field, data, pos, state):
    key_code = data[pos]
    value_code = data[pos + 1]
    field.key_type = _TYPES[key_code]
    field.value_type = _TYPES[value_code]
    read_key = _READERS[key_code]
    read_value = _READERS[value_code]
    if field.key_type is None or field.value_type is None:
        raise _Unusual
    if state[0] and (key_code > 18 or value_code in _CONTAINERS):
        raise _Unusual
    size = _U32.unpack_from(data, pos + 2)[0]
    count = _U32.unpack_from(data, pos + 6)[0]
    pos += 10
    end = pos - 4 + size
    if count > len(data) or (count and (read_key is None or read_value is None)):
        raise _Unusual
    items = {}
    for _ in range(count):
        key, pos = read_key(data, pos, state)
        items[key], pos = read_value(data, pos, state)
    if state[0] and pos != end:
        raise _Unusual
    field.data = items
    return pos


def _complex(fill, bin_type):
    def read(data, pos, state):
        field = BINField(None, bin_type)
        pos = fill(field, data, pos, state)
        return field, pos

    return read


_FILLERS = [None] * 256
_READERS = [None] * 256
for _type, _reader in (
    (BINType.BOOL, _read_bool),
    (BINType.I8, _scalar(Struct('<b'))),
    (BINType.U8, _read_u8),
    (BINType.I16, _scalar(Struct('<h'))),
    (BINType.U16, _scalar(_U16)),
    (BINType.I32, _scalar(Struct('<i'))),
    (BINType.U32, _scalar(_U32)),
    (BINType.I64, _scalar(Struct('<q'))),
    (BINType.U64, _scalar(_U64)),
    (BINType.F32, _scalar(_F32)),
    (BINType.VEC2, _read_vector(_VEC2)),
    (BINType.VEC3, _read_vector(_VEC3)),
    (BINType.VEC4, _read_vector(_VEC4)),
    (BINType.MTX44, _read_mtx4),
    (BINType.RGBA, _read_rgba),
    (BINType.STRING, _read_string),
    (BINType.HASH, _read_hash),
    (BINType.FILE, _read_file),
    (BINType.LINK, _read_link),
    (BINType.FLAG, _read_u8),
):
    _READERS[_type.value] = _reader
for _type, _fill in (
    (BINType.LIST, _fill_list),
    (BINType.LIST2, _fill_list),
    (BINType.POINTER, _fill_struct),
    (BINType.EMBED, _fill_struct),
    (BINType.OPTION, _fill_option),
    (BINType.MAP, _fill_map),
):
    _FILLERS[_type.value] = _fill
    _READERS[_type.value] = _complex(_fill, _type)


def _read_fields(data, pos, count, state):
    fields = []
    append = fields.append
    header = _FIELD_HEADER.unpack_from
    for _ in range(count):
        name, code = header(data, pos)
        pos += 5
        fill = _FILLERS[code]
        if fill is None:
            reader = _READERS[code]
            if reader is None:
                raise _Unusual
            value, pos = reader(data, pos, state)
            append(BINField(
                '%08x' % name, _TYPES[code], None, None, None, value
            ))
        else:
            field = BINField('%08x' % name, _TYPES[code])
            pos = fill(field, data, pos, state)
            append(field)
    return fields, pos


def _read_object(entry, data, start, end, state):
    name, count = _ENTRY_HEADER.unpack_from(data, start)
    entry.hash = '%08x' % name
    entry.data, pos = _read_fields(data, start + 6, count, state)
    if pos != end:
        raise _Unusual


def _read_entry(entry, data, start, end):
    """Parse one object's body, finding 8-byte hashes only when needed."""
    try:
        _read_object(entry, data, start, end, [True, (), False])
        return
    except Exception:
        pass

    # Same steps as BIN.read in its fast_hash_width mode. Offsets returned by
    # the width search count from the 4-byte size in front of the body.
    def wide_offsets():
        record = start - 4
        return {
            record + offset
            for offset in resolve_object_body_hash_widths(
                memoryview(data)[start:end]
            )
        }

    state = [False, (), False]
    try:
        _read_object(entry, data, start, end, state)
    except Exception:
        _read_object(entry, data, start, end, [False, wide_offsets(), False])
    else:
        if state[2]:
            wide = wide_offsets()
            if wide:
                _read_object(entry, data, start, end, [False, wide, False])


def _parse(data):
    if data[:4] != b'PROP':
        raise _Unusual
    version = _U32.unpack_from(data, 4)[0]
    if version not in (1, 2, 3):
        raise _Unusual
    pos = 8

    links = None
    if version >= 2:
        count = _U32.unpack_from(data, pos)[0]
        pos += 4
        if count > len(data):
            raise _Unusual
        links = []
        for _ in range(count):
            link, pos = _read_string(data, pos, None)
            links.append(link)

    count = _U32.unpack_from(data, pos)[0]
    pos += 4
    if count > len(data) // 4:
        raise _Unusual
    types = Struct('<%dI' % count).unpack_from(data, pos)
    pos += 4 * count

    entries = []
    for entry_type in types:
        size = _U32.unpack_from(data, pos)[0]
        start = pos + 4
        pos = start + size
        if size < 6 or pos > len(data):
            raise _Unusual
        entry = BINEntry(None, '%08x' % entry_type)
        _read_entry(entry, data, start, pos)
        entries.append(entry)

    return BIN('PROP', version, False, links, entries)


def parse(data):
    """Parse the bytes of an ordinary BIN, raising on anything unusual.

    Unlike read(), this never skips an object it cannot read.
    """
    return _parse(data)


def read(path):
    """BIN.read(path, skip_ambiguous_entries=True, fast_hash_width=True)."""
    with open(path, 'rb') as source:
        data = source.read()
    try:
        return _parse(data)
    except Exception:
        return BIN().read(
            path, skip_ambiguous_entries=True, fast_hash_width=True
        )


# ------------------------------------------------------------------ writing
#
# Every writer appends one value to the output buffer. Sizes that come before
# their content are reserved and filled in afterwards.

def _name_hash(value):
    if isinstance(value, str) and len(value) == 8:
        try:
            return int(value, 16)
        except ValueError:
            pass
    return FNV1a(value)


def _packer(compiled):
    pack = compiled.pack

    def write(out, value):
        out += pack(value)

    return write


def _vector_packer(compiled):
    pack = compiled.pack

    def write(out, value):
        out += pack(*value)

    return write


def _write_string(out, value):
    encoded = value.encode('utf-8')
    out += _U16.pack(len(encoded))
    out += encoded


def _write_hash(out, value):
    if isinstance(value, str) and len(value) == 16:
        try:
            out += _U64.pack(int(value, 16))
            return
        except ValueError:
            pass
    out += _U32.pack(_name_hash(value))


def _write_file(out, value):
    out += _U64.pack(WADHasher.raw_or_hex_to_hash(value))


def _write_link(out, value):
    out += _U32.pack(_name_hash(value))


def _fill_size(out, offset):
    _U32.pack_into(out, offset, len(out) - offset - 4)


def _check_hash_widths(values):
    if len({BINHasher.hash_width(value) for value in values}) > 1:
        raise _Unusual


def _write_list(out, field):
    code = field.value_type.value
    if code == _HASH:
        _check_hash_widths(field.data)
    out.append(code)
    offset = len(out)
    out += b'\0\0\0\0'
    out += _U32.pack(len(field.data))
    writer = _WRITERS[code]
    for value in field.data:
        writer(out, value)
    _fill_size(out, offset)


def _write_struct(out, field):
    if field.hash_type == '00000000':
        out += b'\0\0\0\0'
        return
    out += _U32.pack(_name_hash(field.hash_type))
    offset = len(out)
    out += b'\0\0\0\0'
    out += _U16.pack(len(field.data))
    for value in field.data:
        _write_field(out, value)
    _fill_size(out, offset)


def _write_option(out, field):
    code = field.value_type.value
    out.append(code)
    if field.data is None:
        out.append(0)
    else:
        out.append(1)
        _WRITERS[code](out, field.data)


def _write_map(out, field):
    key_code = field.key_type.value
    value_code = field.value_type.value
    if key_code == _HASH:
        _check_hash_widths(field.data.keys())
    if value_code == _HASH:
        _check_hash_widths(field.data.values())
    out.append(key_code)
    out.append(value_code)
    offset = len(out)
    out += b'\0\0\0\0'
    out += _U32.pack(len(field.data))
    write_key = _WRITERS[key_code]
    write_value = _WRITERS[value_code]
    for key, value in field.data.items():
        write_key(out, key)
        write_value(out, value)
    _fill_size(out, offset)


def _unwritable(out, value):
    raise _Unusual


_WRITERS = [_unwritable] * 256
for _type, _writer in (
    (BINType.BOOL, _packer(Struct('<?'))),
    (BINType.I8, _packer(Struct('<b'))),
    (BINType.U8, _packer(Struct('<B'))),
    (BINType.I16, _packer(Struct('<h'))),
    (BINType.U16, _packer(_U16)),
    (BINType.I32, _packer(Struct('<i'))),
    (BINType.U32, _packer(_U32)),
    (BINType.I64, _packer(Struct('<q'))),
    (BINType.U64, _packer(_U64)),
    (BINType.F32, _packer(_F32)),
    (BINType.VEC2, _vector_packer(_VEC2)),
    (BINType.VEC3, _vector_packer(_VEC3)),
    (BINType.VEC4, _vector_packer(_VEC4)),
    (BINType.MTX44, _vector_packer(_MTX4)),
    (BINType.RGBA, _vector_packer(_RGBA)),
    (BINType.STRING, _write_string),
    (BINType.HASH, _write_hash),
    (BINType.FILE, _write_file),
    (BINType.LIST, _write_list),
    (BINType.LIST2, _write_list),
    (BINType.POINTER, _write_struct),
    (BINType.EMBED, _write_struct),
    (BINType.LINK, _write_link),
    (BINType.OPTION, _write_option),
    (BINType.MAP, _write_map),
    (BINType.FLAG, _packer(Struct('<B'))),
):
    _WRITERS[_type.value] = _writer

_COMPLEX_CODES = frozenset((
    _LIST, BINType.LIST2.value, _POINTER, _EMBED, _OPTION, _MAP
))


def _write_field(out, field):
    code = field.type.value
    out += _FIELD_HEADER.pack(_name_hash(field.hash), code)
    # Complex values are described by the field itself, others by its data.
    _WRITERS[code](out, field if code in _COMPLEX_CODES else field.data)


def _serialize(bin_file):
    if bin_file.is_patch:
        raise _Unusual
    out = bytearray(b'PROP')
    out += _U32.pack(3)
    out += _U32.pack(len(bin_file.links))
    for link in bin_file.links:
        _write_string(out, link)
    entries = bin_file.entries
    out += _U32.pack(len(entries))
    for entry in entries:
        out += _U32.pack(_name_hash(entry.type))
    for entry in entries:
        offset = len(out)
        out += b'\0\0\0\0'
        out += _ENTRY_HEADER.pack(_name_hash(entry.hash), len(entry.data))
        for field in entry.data:
            _write_field(out, field)
        _fill_size(out, offset)
    return out


def write(bin_file, path):
    """BIN.write(path)."""
    try:
        data = _serialize(bin_file)
    except Exception:
        bin_file.write(path)
        return
    with open(path, 'wb') as target:
        target.write(data)
