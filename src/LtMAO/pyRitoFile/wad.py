from .stream import BytesStream
from enum import Enum
from struct import Struct
import gzip
import zlib


_WAD_CHUNK_V1 = Struct('<QIIIB?H')
_WAD_CHUNK_V2 = Struct('<QIIIB?HQ')

# not safe because external modules
try:
    from xxhash import xxh64, xxh3_64
except Exception:
    print('Warning: pyRitoFile.wad failed to import xxhash.')


def _compress_zstd(data):
    # Defer importing pyzstd and its runtime backend until WAD I/O is requested.
    import pyzstd
    return pyzstd.compress(data)


def _decompress_zstd(data):
    import pyzstd
    return pyzstd.decompress(data)


def _new_zstd_decompressor():
    import pyzstd
    return pyzstd.ZstdDecompressor()


class WADExtensioner:
    signature_to_extension = {
        b'OggS': 'ogg',
        bytes.fromhex('00 01 00 00'): 'ttf',
        bytes.fromhex('1A 45 DF A3'): 'webm',
        b'true': 'ttf',
        b'OTTO\0': 'otf',
        b'"use strict";': 'min.js',
        b'<template ': 'template.html',
        b'<!-- Elements -->': 'template.html',
        b'DDS ': 'dds',
        b'<svg': 'svg',
        b'PROP': 'bin',
        b'PTCH': 'bin',
        b'BKHD': 'bnk',
        b'r3d2blnd': 'blnd',
        b'r3d2Mesh': 'scb',
        b'r3d2anmd': 'anm',
        b'r3d2canm': 'anm',
        b'r3d2sklt': 'skl',
        b'r3d2': 'wpk',
        bytes.fromhex('33 22 11 00'): 'skn',
        b'PreLoadBuildingBlocks = {': 'preload',
        b'\x1bLuaQ\x00\x01\x04\x04': 'luabin',
        b'\x1bLuaQ\x00\x01\x04\x08': 'luabin64',
        bytes.fromhex('02 3D 00 28'): 'troybin',
        b'[ObjectBegin]': 'sco',
        b'OEGM': 'mapgeo',
        b'TEX\0': 'tex',
        b'RW': 'wad',
        bytes.fromhex('89 50 4E 47 0D 0A 1A 0A'): 'png',
        bytes.fromhex('FF D8 FF'): 'jpg',
        b'gimp xcf': 'xcf',
        b'8BPS': 'psd',
        b'BLENDER': 'blend',
        b'Kaydara FBX Binary': 'fbx', 
        b'FOR4': 'mb',
        b'FOR8': 'mb',
        b'#MayaIcons': 'swatches',
        b'#PROP_text': 'py',
        bytes.fromhex('5B 0A 20 20'): 'json',
        bytes.fromhex('7B 0A 20 20'): 'json',
    }

    @staticmethod
    def guess_extension(data):
        if data[4:8] == bytes.fromhex('C3 4F FD 22'):
            return 'skl'
        else:
            for signature, extension in WADExtensioner.signature_to_extension.items():
                if data.startswith(signature):
                    return extension

    @staticmethod
    def guess_asset_extension(data):
        """Fast signature check for the only asset types hash extraction parses."""
        if data[4:8] == b'\xc3\x4f\xfd\x22':
            return 'skl'
        if data.startswith((b'PROP', b'PTCH')):
            return 'bin'
        if data.startswith(b'\x33\x22\x11\x00'):
            return 'skn'

    # Keep these explicit: class-scope comprehensions cannot resolve
    # earlier class attributes on Python 3.
    _SIMPLE_EXTENSIONS = frozenset({
        'ogg', 'ttf', 'webm', 'otf', 'dds', 'svg', 'bin', 'bnk',
        'blnd', 'scb', 'anm', 'skl', 'wpk', 'skn', 'preload',
        'luabin', 'luabin64', 'troybin', 'sco', 'mapgeo', 'tex',
        'wad', 'png', 'jpg', 'xcf', 'psd', 'blend', 'fbx', 'mb',
        'swatches', 'py', 'json',
    })
    _COMPOUND_EXTENSIONS = ('template.html', 'min.js')

    @staticmethod
    def get_extension(path):
        if path.endswith('.wad.client'):
            return 'wad'

        # Most WAD paths use a conventional final suffix. Resolve those with
        # one split/set lookup instead of testing every signature extension
        # for every chunk in a large archive.
        suffix = path.rsplit('.', 1)[-1]
        if suffix in WADExtensioner._SIMPLE_EXTENSIONS:
            return suffix

        for extension in WADExtensioner._COMPOUND_EXTENSIONS:
            if path.endswith(extension):
                return extension

        # Keep the legacy suffix matching for unusual extensionless names.
        for extension in WADExtensioner.signature_to_extension.values():
            if path.endswith(extension):
                return extension
            

class WADHasher:
    HASHTABLE_NAMES = (
        'hashes.game.txt',
        'hashes.lcu.txt',
    )
    @staticmethod
    def hex_to_raw(hashtables, hex):
        for table_name in reversed(WADHasher.HASHTABLE_NAMES):
            if table_name in hashtables and hex in hashtables[table_name]:
                return hashtables[table_name][hex]
        return hex
    
    @staticmethod
    def raw_to_hex(raw):
        return f'{xxh64(raw.lower().encode("utf-8")).intdigest():016x}'

    @staticmethod
    def normalized_path_to_hex(path):
        """Hash a path already normalized to lowercase by the caller."""
        return f'{xxh64(path.encode("utf-8")).intdigest():016x}'

    @staticmethod
    def hash_to_hex(hash):
        return f'{hash:016x}'
    
    @staticmethod
    def is_hash(raw):
        if len(raw) != 16: return False
        try: 
            int(raw, 16)
            return True
        except:
            return False

    @staticmethod
    def raw_or_hex_to_hash(raw_or_hex):
        if len(raw_or_hex) != 16: return xxh64(raw_or_hex.lower().encode("utf-8")).intdigest()
        try:
            return int(raw_or_hex, 16)
        except:
            return xxh64(raw_or_hex.lower().encode("utf-8")).intdigest()
        

class WADCompressionType(Enum):
    Raw = 0
    Gzip = 1
    Satellite = 2
    Zstd = 3
    ZstdChunked = 4

    def __json__(self):
        return self.name


class WADChunk:
    __slots__ = (
        'id', 'hash', 'offset',
        'compressed_size', 'decompressed_size', 'compression_type',
        'duplicated', 'subchunk_start', 'subchunk_count',
        'checksum', 'data', 'extension', 'redirect'
    )

    def __init__(self, id=None, hash=None, offset=None, compressed_size=None, decompressed_size=None, compression_type=None, duplicated=None, subchunk_start=None, subchunk_count=None, checksum=None, data=None, extension=None, redirect=None):
        self.id = id
        self.hash = hash
        self.offset = offset
        self.compressed_size = compressed_size
        self.decompressed_size = decompressed_size
        self.compression_type = compression_type
        self.duplicated = duplicated
        self.subchunk_start = subchunk_start
        self.subchunk_count = subchunk_count
        self.checksum = checksum
        self.data = data
        self.extension = extension
        self.redirect = redirect

    def __json__(self):
        return {key: getattr(self, key) for key in self.__slots__ if key != 'data'}

    @staticmethod
    def default(*, id=0, hash='', offset=0, compressed_size=0, decompressed_size=0, compression_type=WADCompressionType.Raw, duplicated=False, subchunk_start=0, subchunk_count=0, checksum=0):
        chunk = WADChunk()
        chunk.id = id
        chunk.hash = hash
        chunk.offset = offset
        chunk.compressed_size = compressed_size
        chunk.decompressed_size = decompressed_size
        chunk.compression_type = compression_type
        chunk.duplicated = duplicated
        chunk.subchunk_start = subchunk_start
        chunk.subchunk_count = subchunk_count
        chunk.checksum = checksum
        return chunk

    def free_data(self):
        self.data = None

    def read_prefix(self, bs, size=8, read_size=65536):
        """Read only a small decompressed prefix for extension sniffing.

        Unknown WAD entries only need their file signature checked to decide
        whether they are BIN, SKN, or SKL assets. Streaming a bounded prefix
        avoids allocating and decompressing the entire payload for unrelated
        entries.
        """
        if size <= 0 or self.compressed_size <= 0:
            return b''

        bs.seek(self.offset)

        if self.compression_type == WADCompressionType.Raw:
            return bs.read(min(size, self.compressed_size))

        if self.compression_type == WADCompressionType.Satellite:
            return b''

        remaining = self.compressed_size
        initial_input = b''

        if self.compression_type == WADCompressionType.ZstdChunked:
            magic = bs.read(4)
            remaining -= len(magic)
            if magic != b'\x28\xb5\x2f\xfd':
                return magic + bs.read(min(size - len(magic), remaining))
            initial_input = magic
        elif self.compression_type not in (
            WADCompressionType.Gzip,
            WADCompressionType.Zstd,
        ):
            return b''

        output = bytearray()

        if self.compression_type == WADCompressionType.Gzip:
            decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
            pending_input = initial_input
            while len(output) < size:
                if pending_input:
                    compressed = pending_input
                    pending_input = b''
                elif remaining > 0:
                    compressed = bs.read(min(read_size, remaining))
                    if not compressed:
                        break
                    remaining -= len(compressed)
                else:
                    break

                output.extend(
                    decompressor.decompress(compressed, size - len(output))
                )
                pending_input = decompressor.unconsumed_tail
                if decompressor.eof:
                    break
            return bytes(output)

        decompressor = _new_zstd_decompressor()
        pending_input = initial_input
        while len(output) < size:
            if decompressor.needs_input:
                if pending_input:
                    compressed = pending_input
                    pending_input = b''
                elif remaining > 0:
                    compressed = bs.read(min(read_size, remaining))
                    if not compressed:
                        break
                    remaining -= len(compressed)
                else:
                    break
            else:
                compressed = b''

            output.extend(
                decompressor.decompress(compressed, max_length=size - len(output))
            )
            if decompressor.eof:
                break

        return bytes(output)

    def read_data(self, bs):
        # Read the chunk payload. Satellite entries are file redirects rather
        # than compressed assets: u32 byte length followed by a UTF-8 path.
        bs.seek(self.offset)
        raw = bs.read(self.compressed_size)
        self.redirect = None
        if self.compression_type == WADCompressionType.Raw:
            self.data = raw
        elif self.compression_type == WADCompressionType.Gzip:
            self.data = gzip.decompress(raw)
        elif self.compression_type == WADCompressionType.Satellite:
            if len(raw) < 4:
                raise ValueError('Truncated WAD Satellite redirect header.')
            redirect_length = int.from_bytes(raw[:4], 'little')
            redirect_end = 4 + redirect_length
            if redirect_length == 0 or redirect_end > len(raw):
                raise ValueError('Invalid WAD Satellite redirect length.')
            try:
                self.redirect = raw[4:redirect_end].rstrip(bytes([0])).decode('utf-8')
            except UnicodeDecodeError as error:
                raise ValueError('WAD Satellite redirect path is not valid UTF-8.') from error
            if not self.redirect:
                raise ValueError('WAD Satellite redirect path is empty.')
            self.data = None
        elif self.compression_type == WADCompressionType.Zstd:
            self.data = _decompress_zstd(raw)
        elif self.compression_type == WADCompressionType.ZstdChunked:
            if raw[:4] == bytes.fromhex('28 b5 2f fd'):
                self.data = _decompress_zstd(raw)
            else:
                self.data = raw
        if self.extension is None and self.data is not None:
            self.extension = WADExtensioner.guess_extension(self.data)

    def write_data(
        self,
        bs,
        chunk_id,
        chunk_hash,
        chunk_data,
        *,
        previous_chunks=None,
        previous_chunks_index=None,
        compression_type=None
    ):
        self.hash = chunk_hash

        if compression_type is not None:
            # Explicit passthrough is used for Satellite redirect payloads.
            self.data = chunk_data
            self.compression_type = compression_type
        elif self.extension in ('bnk', 'wpk'):
            self.data = chunk_data
            self.compression_type = WADCompressionType.Raw
        else:
            self.data = _compress_zstd(chunk_data)
            self.compression_type = WADCompressionType.Zstd

        self.compressed_size = len(self.data)
        self.decompressed_size = len(chunk_data)
        self.checksum = xxh3_64(self.data).intdigest()

        # Use a fingerprint index for large rebuilds; retain the original
        # iterable fallback for existing callers.
        fingerprint = (
            self.checksum,
            self.compressed_size,
            self.decompressed_size
        )
        duplicate = None
        if previous_chunks_index is not None:
            duplicate = previous_chunks_index.get(fingerprint)
        elif previous_chunks:
            for previous_id, previous_chunk in enumerate(previous_chunks):
                if (
                    previous_chunk.checksum == self.checksum
                    and previous_chunk.compressed_size == self.compressed_size
                    and previous_chunk.decompressed_size == self.decompressed_size
                ):
                    duplicate = (previous_id, previous_chunk)
                    break

        if duplicate is not None:
            duped_id, duped_chunk = duplicate
            if not duped_chunk.duplicated:
                duped_chunk.duplicated = True
                bs.seek(272 + duped_id * 32 + 21)
                bs.write_b(duped_chunk.duplicated)
            self.duplicated = True
            self.offset = duped_chunk.offset

        if not self.duplicated:
            bs.seek(0, 2)
            self.offset = bs.tell()
            bs.write(self.data)

        self.id = chunk_id
        chunk_offset = 272 + chunk_id * 32
        bs.seek(chunk_offset)
        bs.write_u64(WADHasher.raw_or_hex_to_hash(chunk_hash))
        bs.write_u32(
            self.offset,
            self.compressed_size,
            self.decompressed_size
        )
        bs.write_u8(self.compression_type.value)
        bs.write_b(self.duplicated)
        bs.write_u16(0)
        bs.write_u64(self.checksum)


def write_full(chunk_buffers, path=None, progress_callback=None):
    """Write a complete WAD in one payload pass and one final chunk-table write.

    Each item is (chunk_hash, source) or (chunk_hash, source, compression_type).
    A source may be a file path or an in-memory bytes-like object. An explicit
    compression type means the supplied bytes are already in that format and
    must be copied without recompression.
    """
    if not isinstance(chunk_buffers, (list, tuple)):
        chunk_buffers = list(chunk_buffers)

    chunk_count = len(chunk_buffers)
    if chunk_count > 0xFFFFFFFF:
        raise ValueError('WAD has too many chunks for its 32-bit chunk count.')

    # Validate records before opening/truncating the destination.
    for chunk_id, item in enumerate(chunk_buffers):
        if not isinstance(item, (list, tuple)) or len(item) not in (2, 3):
            raise ValueError(
                f'WAD chunk {chunk_id} must contain (hash, source) or '
                '(hash, source, compression_type).'
            )

    previous_chunks = {}
    chunk_table = bytearray()

    with BytesStream.writer(path, raw=path is None) as bs:
        # RW 3.3 header: 256 reserved bytes, 64-bit checksum, 32-bit TOC count.
        bs.write(
            b'RW\x03\x03'
            + b'\x00' * 256
            + b'\x00' * 8
            + chunk_count.to_bytes(4, 'little')
        )
        bs.write(b'\x00' * (chunk_count * _WAD_CHUNK_V2.size))

        for chunk_id, item in enumerate(chunk_buffers):
            chunk_hash, source = item[:2]
            explicit_compression = item[2] if len(item) == 3 else None

            if isinstance(source, (bytes, bytearray, memoryview)):
                raw_data = bytes(source)
            else:
                with open(source, 'rb') as f:
                    raw_data = f.read()

            if explicit_compression is not None:
                try:
                    compression_type = (
                        explicit_compression
                        if isinstance(explicit_compression, WADCompressionType)
                        else WADCompressionType(explicit_compression)
                    )
                except (TypeError, ValueError) as error:
                    raise ValueError(
                        f'WAD chunk {chunk_id} has an invalid compression type: '
                        f'{explicit_compression!r}.'
                    ) from error
                stored_data = raw_data
            else:
                extension = WADExtensioner.guess_extension(raw_data[:20])
                if extension in ('bnk', 'wpk'):
                    stored_data = raw_data
                    compression_type = WADCompressionType.Raw
                else:
                    stored_data = _compress_zstd(raw_data)
                    compression_type = WADCompressionType.Zstd

            compressed_size = len(stored_data)
            decompressed_size = len(raw_data)
            if compressed_size > 0xFFFFFFFF or decompressed_size > 0xFFFFFFFF:
                raise ValueError(
                    f'WAD chunk {chunk_id} is too large for the 32-bit WAD chunk sizes.'
                )

            checksum = xxh3_64(stored_data).intdigest()
            fingerprint = (checksum, compressed_size, decompressed_size)
            duplicate = previous_chunks.get(fingerprint)

            if duplicate is None:
                offset = bs.tell()
                if offset > 0xFFFFFFFF:
                    raise ValueError(
                        f'WAD payload offset for chunk {chunk_id} exceeds the 32-bit WAD limit.'
                    )
                previous_chunks[fingerprint] = (offset, chunk_id)
                bs.write(stored_data)
                duplicated = False
            else:
                offset, original_chunk_id = duplicate
                # Preserve NXT's existing WADChunk.write_data semantics: mark
                # both the first instance and every later reference as duplicated.
                original_flag = original_chunk_id * _WAD_CHUNK_V2.size + 21
                chunk_table[original_flag] = 1
                duplicated = True

            chunk_table.extend(_WAD_CHUNK_V2.pack(
                WADHasher.raw_or_hex_to_hash(chunk_hash),
                offset,
                compressed_size,
                decompressed_size,
                compression_type.value,
                duplicated,
                0,  # subchunk start
                checksum,
            ))

            if progress_callback is not None:
                progress_callback(chunk_id + 1, chunk_count)

        # Publish the completed TOC in one contiguous write.
        bs.seek(272)
        bs.write(chunk_table)

        if path is None:
            return bs.raw()

    return None


class WAD:
    __slots__ = ('signature', 'version', 'chunks')

    def __init__(self, signature=None, version=None, chunks=None):
        self.signature = signature
        self.version = version
        self.chunks = chunks

    def __json__(self):
        return {key: getattr(self, key) for key in self.__slots__ if key != 'IO'}

    def read(self, path, raw=False):
        with BytesStream.reader(path, raw) as bs:
            # read header
            self.signature, = bs.read_s(2)
            if self.signature != 'RW':
                raise Exception(
                    f'pyRitoFile: Error: Read WAD {path}: Wrong file signature: {self.signature}')
            major, minor = bs.read_u8(2)
            self.version = float(f'{major}.{minor}')
            if major > 3:
                raise Exception(
                    f'pyRitoFile: Error: Read WAD {path}: Unsupported file version: {self.version}')
            wad_checksum = 0
            if major == 2:
                ecdsa_len = bs.read_u8()
                bs.pad(83)
                wad_checksum, = bs.read_u64()
            elif major == 3:
                bs.pad(256)
                wad_checksum, = bs.read_u64()
            if major == 1 or major == 2:
                toc_start_offset, toc_file_entry_size = bs.read_u16(
                    2)
            # Read the fixed-width TOC in one operation. The old reader issued
            # six separate buffered reads per chunk; large WADs can contain tens
            # of thousands of records, so bulk unpacking avoids that call overhead.
            chunk_count, = bs.read_u32()
            chunk_struct = _WAD_CHUNK_V2 if major >= 2 else _WAD_CHUNK_V1
            table_offset = bs.tell()
            remaining_bytes = bs.end() - table_offset
            if chunk_count > remaining_bytes // chunk_struct.size:
                raise ValueError('Truncated WAD chunk table.')
            table_size = chunk_count * chunk_struct.size
            chunk_table = bs.read(table_size)
            if len(chunk_table) != table_size:
                raise ValueError('Truncated WAD chunk table.')

            chunks = []
            if major >= 2:
                for chunk_id, values in enumerate(chunk_struct.iter_unpack(chunk_table)):
                    (
                        chunk_hash,
                        chunk_offset,
                        compressed_size,
                        decompressed_size,
                        raw_compression_type,
                        duplicated,
                        subchunk_start,
                        checksum,
                    ) = values
                    compression_type = WADCompressionType(raw_compression_type & 15)
                    chunks.append(WADChunk(
                        id=chunk_id,
                        hash=WADHasher.hash_to_hex(chunk_hash),
                        offset=chunk_offset,
                        compressed_size=compressed_size,
                        decompressed_size=decompressed_size,
                        compression_type=compression_type,
                        duplicated=duplicated,
                        subchunk_start=subchunk_start,
                        subchunk_count=compression_type.value >> 4,
                        checksum=checksum,
                    ))
            else:
                for chunk_id, values in enumerate(chunk_struct.iter_unpack(chunk_table)):
                    (
                        chunk_hash,
                        chunk_offset,
                        compressed_size,
                        decompressed_size,
                        raw_compression_type,
                        duplicated,
                        subchunk_start,
                    ) = values
                    compression_type = WADCompressionType(raw_compression_type & 15)
                    chunks.append(WADChunk(
                        id=chunk_id,
                        hash=WADHasher.hash_to_hex(chunk_hash),
                        offset=chunk_offset,
                        compressed_size=compressed_size,
                        decompressed_size=decompressed_size,
                        compression_type=compression_type,
                        duplicated=duplicated,
                        subchunk_start=subchunk_start,
                        subchunk_count=compression_type.value >> 4,
                        checksum=0,
                    ))

            self.chunks = chunks
            return self

    def write(self, path, raw=False):
        with BytesStream.writer(path, raw) as bs:
            # write header
            bs.write_s('RW')  # signature
            bs.write_u8(3, 3)  # version
            bs.write(b'\x00' * 256)  # pad 256 bytes
            bs.write_u64(0)  # wad checksum
            bs.write_u32(len(self.chunks))
            # write chunks
            for chunk in self.chunks:
                bs.write_u64(WADHasher.raw_or_hex_to_hash(chunk.hash))
                bs.write_u32(
                    chunk.offset,
                    chunk.compressed_size,
                    chunk.decompressed_size
                )
                bs.write_u8(chunk.compression_type.value)
                bs.write_b(chunk.duplicated)
                bs.write_u16(chunk.subchunk_start)
                bs.write_u64(chunk.checksum)
            return bs.raw() if raw else None

    def un_hash(self, hashtables=None):
        if hashtables is None:
            return

        # Resolve the two WAD path tables directly instead of calling
        # WADHasher.hex_to_raw (and looping over table names) for every chunk.
        lcu_hashes = hashtables.get('hashes.lcu.txt', {})
        game_hashes = hashtables.get('hashes.game.txt', {})
        missing = object()

        for chunk in self.chunks:
            path = lcu_hashes.get(chunk.hash, missing)
            if path is missing:
                path = game_hashes.get(chunk.hash, missing)
            if path is missing:
                # Preserve the original behavior for chunks that already hold
                # a readable path instead of a hash-table key.
                path = chunk.hash

            chunk.hash = path
            if (
                chunk.extension is None
                and isinstance(path, str)
                and '.' in path
            ):
                chunk.extension = WADExtensioner.get_extension(path)

    def get_items(self, compare_func):
        res = []
        for item in self.chunks:
            if compare_func(item):
                res.append(item)
        return res
