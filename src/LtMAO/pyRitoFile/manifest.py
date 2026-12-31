"""Riot RMAN release manifests: the list of files of one game patch.

A manifest is a short header followed by a zstd compressed FlatBuffers table.
The files are cut into chunks, and the chunks are stored compressed, one after
another, inside bundles on Riot's CDN. Layout as read by Morilli's
ManifestDownloader (rman.c).

Only what is asked for is decoded: read() lists the files, and the far bigger
chunk tables are read when something is downloaded. That keeps a manifest of a
whole game quick to open and small in memory.
"""
import hashlib
from struct import Struct

import pyzstd

_u16 = Struct('<H').unpack_from
_i32 = Struct('<i').unpack_from
_u32 = Struct('<I').unpack_from
_u64 = Struct('<Q').unpack_from

HASH_SHA512 = 1
HASH_SHA256 = 2
HASH_HKDF = 3
HASH_BLAKE3 = 4


class File:
    __slots__ = ('path', 'size', 'flags', 'hash_type', '_chunks')

    def __init__(self, path, size, flags, hash_type, chunks):
        self.path = path
        self.size = size
        self.flags = flags            # language / platform tags, e.g. ('en_US',)
        self.hash_type = hash_type
        self._chunks = chunks         # position of the chunk id list


class Manifest:
    def __init__(self, manifest_id, files):
        self.manifest_id = manifest_id
        self.files = files


def _body(data):
    """

# RMAN parsing references Moritz Bender's ManifestDownloader (rman.c).
# See ../mandown-LICENSE-MIT.txt for the upstream MIT license.
The decompressed FlatBuffers part of a manifest file."""
    if len(data) < 28 or data[:4] != b'RMAN':
        raise ValueError('Not a Riot manifest.')
    if data[4] != 2:
        raise ValueError(f'Unsupported manifest version {data[4]}.{data[5]}.')
    offset, = _u32(data, 8)
    size, = _u32(data, 12)
    return pyzstd.decompress(data[offset:offset + size])


def _table_reader(body):
    """field(table, index) -> position of that field, or 0 if it is absent."""
    vtables = {}

    def field(table, index):
        vtable = table - _i32(body, table)[0]
        offsets = vtables.get(vtable)
        if offsets is None:
            count = (_u16(body, vtable)[0] - 4) // 2
            offsets = vtables[vtable] = Struct(f'<{count}H').unpack_from(body, vtable + 4)
        if index < len(offsets) and offsets[index]:
            return table + offsets[index]
        return 0

    return field


def _tables(body, position):
    """Positions of the tables in the table vector referenced at `position`."""
    if not position:
        return
    vector = position + _u32(body, position)[0]
    for element in range(vector + 4, vector + 4 + 4 * _u32(body, vector)[0], 4):
        yield element + _u32(body, element)[0]


def _string(body, position):
    if not position:
        return ''
    start = position + _u32(body, position)[0]
    return body[start + 4:start + 4 + _u32(body, start)[0]].decode('utf-8', 'replace')


def _value(body, position, unpack=_u64):
    return unpack(body, position)[0] if position else 0


def read(data):
    """Parse a manifest given as bytes."""
    body = _body(data)
    manifest_id, = _u64(data, 16)
    field = _table_reader(body)
    root = _u32(body, 0)[0]

    languages = {}
    for table in _tables(body, field(root, 1)):
        position = field(table, 0)
        if position:
            languages[body[position]] = _string(body, field(table, 1))

    hash_types = []
    for table in _tables(body, field(root, 5)):
        position = field(table, 1)
        hash_types.append(body[position] if position else 0)

    directories = {}
    for table in _tables(body, field(root, 3)):
        directories[_value(body, field(table, 0))] = (
            _value(body, field(table, 1)), _string(body, field(table, 2)))

    paths = {0: ''}

    def directory_path(directory_id):
        path = paths.get(directory_id)
        if path is None:
            paths[directory_id] = ''    # a loop in the data ends here
            parent, name = directories.get(directory_id, (0, ''))
            prefix = directory_path(parent)
            path = paths[directory_id] = f'{prefix}{name}/' if name else prefix
        return path

    flag_cache = {0: ()}
    files = []
    for table in _tables(body, field(root, 2)):
        mask = _value(body, field(table, 4))
        flags = flag_cache.get(mask)
        if flags is None:
            flags = flag_cache[mask] = tuple(
                languages[bit + 1] for bit in range(64)
                if mask >> bit & 1 and bit + 1 in languages)
        parameter = field(table, 11)
        parameter = body[parameter] if parameter else 0
        files.append(File(
            directory_path(_value(body, field(table, 1))) + _string(body, field(table, 3)),
            _value(body, field(table, 2)),
            flags,
            hash_types[parameter] if parameter < len(hash_types) else 0,
            field(table, 7),
        ))
    return Manifest(manifest_id, files)


def read_chunks(data, files):
    """Where the chunks of `files` (from read() of the same data) are.

    Returns (chunk ids of each file, {chunk id: (bundle id, offset in bundle,
    compressed size, size)}).
    """
    body = _body(data)
    file_chunks = []
    wanted = set()
    for file in files:
        position = file._chunks
        if position:
            vector = position + _u32(body, position)[0]
            ids = Struct(f'<{_u32(body, vector)[0]}Q').unpack_from(body, vector + 4)
        else:
            ids = ()
        file_chunks.append(ids)
        wanted.update(ids)

    # A whole game has around a million chunk tables, so this loop reads them
    # directly instead of going through the helpers above.
    locations = {}
    layouts = {}
    field = _table_reader(body)
    root = _u32(body, 0)[0]
    i32, u32, u64 = _i32, _u32, _u64
    for bundle in _tables(body, field(root, 0)):
        bundle_id = _value(body, field(bundle, 0))
        offset = 0
        for chunk in _tables(body, field(bundle, 1)):
            vtable = chunk - i32(body, chunk)[0]
            layout = layouts.get(vtable)
            if layout is None:
                size = _u16(body, vtable)[0]
                layout = layouts[vtable] = tuple(
                    _u16(body, vtable + at)[0] if at < size else 0 for at in (4, 6, 8))
            id_at, compressed_at, size_at = layout
            compressed = u32(body, chunk + compressed_at)[0] if compressed_at else 0
            chunk_id = u64(body, chunk + id_at)[0] if id_at else 0
            if chunk_id in wanted and chunk_id not in locations:
                locations[chunk_id] = (
                    bundle_id, offset, compressed,
                    u32(body, chunk + size_at)[0] if size_at else 0)
            offset += compressed
    return file_chunks, locations


def chunk_matches(data, chunk_id, hash_type):
    """Is `data` the chunk `chunk_id`? None if that cannot be checked here."""
    if not hash_type:    # not stated: try the known ones
        return any(chunk_matches(data, chunk_id, known)
                   for known in (HASH_HKDF, HASH_SHA256, HASH_SHA512))
    if hash_type == HASH_HKDF:
        digest = hashlib.pbkdf2_hmac('sha256', hashlib.sha256(data).digest(), b'', 32, 8)
    elif hash_type == HASH_SHA256:
        digest = hashlib.sha256(data).digest()
    elif hash_type == HASH_SHA512:
        digest = hashlib.sha512(data).digest()
    else:
        # BLAKE3 (4) is not part of Python.
        return None
    return int.from_bytes(digest[:8], 'little') == chunk_id
