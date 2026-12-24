from . import pyRitoFile
import json
import mmap
import os
from contextlib import contextmanager


class FIEncoder(json.JSONEncoder):
    def default(self, obj):
        if hasattr(obj, '__json__'):
            return obj.__json__()
        elif isinstance(obj, bytes):
            return str(obj.hex(' ').upper())
        else:
            return json.JSONEncoder.default(self, obj)


def write_json(path, obj):
    # Reader objects expose __json__; the BLND decoder returns a plain dict.
    # Keep unsupported root objects out of the file inspector output path.
    if not isinstance(obj, dict) and not callable(getattr(obj, '__json__', None)):
        return

    # Use the accelerated encoder while still writing incrementally. Building
    # one giant JSON string first would duplicate large inspection results in RAM.
    encoder = FIEncoder(indent=4, ensure_ascii=False)
    with open(path, 'w', encoding='utf-8', buffering=1024 * 1024) as f:
        for chunk in encoder.iterencode(obj, _one_shot=True):
            f.write(chunk)


def write_wad_json(path, wad, batch_size=2048):
    """Write WAD JSON through the C encoder in bounded batches.

    Keep the exact WAD.__json__/WADChunk.__json__ schema and four-space
    formatting, but avoid a Python default() callback for every chunk and
    avoid constructing one enormous encoded JSON string.
    """
    chunk_fields = tuple(
        name for name in pyRitoFile.wad.WADChunk.__slots__
        if name != 'data'
    )
    chunks = wad.chunks or []

    with open(path, 'w', encoding='utf-8', buffering=1024 * 1024) as output:
        output.write('{\n    "signature": ')
        output.write(json.dumps(wad.signature, ensure_ascii=False))
        output.write(',\n    "version": ')
        output.write(json.dumps(wad.version, ensure_ascii=False))
        output.write(',\n    "chunks": [')

        if chunks:
            output.write('\n')
            for start in range(0, len(chunks), batch_size):
                stop = min(start + batch_size, len(chunks))
                batch = []

                for chunk in chunks[start:stop]:
                    record = {}
                    for name in chunk_fields:
                        value = getattr(chunk, name)
                        if name == 'compression_type' and value is not None:
                            value = getattr(value, 'name', value)
                        record[name] = value
                    batch.append(record)

                # json.dumps uses the C encoder for these plain dictionaries.
                # The batch is bounded, so both the temporary records and
                # encoded text stay small even for very large WADs.
                encoded = json.dumps(
                    batch, indent=4, ensure_ascii=False
                )
                body = encoded[1:-1].strip('\n')

                if start:
                    output.write(',\n')
                output.write('\n'.join(
                    '    ' + line for line in body.splitlines()
                ))

            output.write('\n    ]')
        else:
            output.write(']')

        output.write('\n}')


def get_file_type(path):
    with open(path, 'rb') as f:
        data = f.read(32)
    return pyRitoFile.wad.WADExtensioner.guess_extension(data)


@contextmanager
def _mapped_file(path):
    """Expose file bytes through a read-only mmap without copying the file."""
    with open(path, 'rb') as source:
        if os.fstat(source.fileno()).st_size == 0:
            yield None
            return

        try:
            mapped = mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ)
        except (OSError, ValueError):
            # Retain support for filesystems/platforms that cannot map a file.
            yield None
            return

        try:
            yield mapped
        finally:
            mapped.close()


def _read_parser(path, parser, method, mapped, **kwargs):
    """Use the memory-mapped buffer for binary parsers, with file fallback."""
    reader = getattr(parser, method)
    if mapped is None:
        return reader(path, **kwargs)
    return reader(mapped, raw=True, **kwargs)


_WAD_SIGNATURES_BY_FIRST_BYTE = {}
for _signature, _extension in pyRitoFile.wad.WADExtensioner.signature_to_extension.items():
    _WAD_SIGNATURES_BY_FIRST_BYTE.setdefault(
        _signature[:1], []
    ).append((_signature, _extension))

_WAD_SNIFF_SIZE = max(
    8,
    max(
        (len(signature) for signature in pyRitoFile.wad.WADExtensioner.signature_to_extension),
        default=0,
    ),
)


def _guess_wad_chunk_extension(data):
    """Same signature priority as WADExtensioner, with first-byte dispatch."""
    if data[4:8] == b'\xc3\x4f\xfd\x22':
        return 'skl'

    for signature, extension in _WAD_SIGNATURES_BY_FIRST_BYTE.get(
        data[:1], ()
    ):
        if data.startswith(signature):
            return extension


def _read_wad_chunk_extensions(path, wad, mapped=None):
    """Infer missing WAD entry extensions without loading whole chunk payloads.

    WAD JSON contains chunk metadata, not the raw data. A short decompressed
    prefix is sufficient for signature detection; Satellite entries retain
    their redirect path, which is part of the existing JSON output.
    """
    compression = pyRitoFile.wad.WADCompressionType
    sniff_size = _WAD_SNIFF_SIZE
    guess_extension = _guess_wad_chunk_extension
    prefix_cache = {}

    if mapped is None:
        reader = pyRitoFile.stream.BytesStream.reader(path)
    else:
        reader = pyRitoFile.stream.BytesStream.reader(mapped, raw=True)

    with reader as bs:
        for chunk in wad.chunks:
            if chunk.compression_type == compression.Satellite:
                # Satellite data is a short redirect record, not a compressed
                # asset. Preserve the redirect field in the generated JSON.
                chunk.read_data(bs)
                continue

            # Paths already resolved by the WAD hash table need no disk I/O.
            if chunk.extension is not None:
                continue

            # Reused WAD payloads share offsets. Avoid sniffing duplicate data.
            cache_key = (
                chunk.offset,
                chunk.compressed_size,
                chunk.compression_type,
            )
            if cache_key not in prefix_cache:
                prefix = chunk.read_prefix(
                    bs,
                    size=sniff_size,
                    read_size=1024,
                )
                prefix_cache[cache_key] = guess_extension(prefix)

            chunk.extension = prefix_cache[cache_key]


def inspect(path, hashtables=None, file_type=None, hash_loader=None):
    if file_type is None:
        file_type = get_file_type(path)

    if file_type == 'blnd':
        # BLND uses the standalone legacy decoder but shares file_inspector's JSON output.
        obj = pyRitoFile.blnd.parse_blnd(path)
        obj = pyRitoFile.blnd.prepare_json_export(obj)
        print(f'file_inspector: Finish: Read BLND: {path}')
    elif file_type == 'sco':
        # SCO is text, so it continues to use the text reader.
        obj = pyRitoFile.so.SO().read_sco(path)
        print(f'file_inspector: Finish: Read SCO: {path}')
    elif file_type in (
        'skl', 'skn', 'scb', 'anm', 'mapgeo',
        'bin', 'bnk', 'wpk', 'tex', 'wad'
    ):
        # Binary readers otherwise issue many small reads against a file stream.
        # A read-only mmap lets BytesStream unpack directly from the mapped
        # buffer and avoids allocating/copying bytes for each primitive value.
        with _mapped_file(path) as mapped:
            if file_type == 'skl':
                obj = _read_parser(path, pyRitoFile.skl.SKL(), 'read', mapped)
                label = 'SKL'
            elif file_type == 'skn':
                obj = _read_parser(path, pyRitoFile.skn.SKN(), 'read', mapped)
                label = 'SKN'
            elif file_type == 'scb':
                obj = _read_parser(path, pyRitoFile.so.SO(), 'read_scb', mapped)
                label = 'SCB'
            elif file_type == 'anm':
                obj = _read_parser(path, pyRitoFile.anm.ANM(), 'read', mapped)
                label = 'ANM'
            elif file_type == 'mapgeo':
                obj = _read_parser(path, pyRitoFile.mapgeo.MAPGEO(), 'read', mapped)
                label = 'MAPGEO'
            elif file_type == 'bin':
                obj = _read_parser(
                    path, pyRitoFile.bin.BIN(), 'read', mapped,
                    fast_hash_width=True,
                )
                if hash_loader is not None:
                    hashtables = hash_loader(obj)
                obj.un_hash(hashtables)
                label = 'BIN'
            elif file_type == 'bnk':
                obj = _read_parser(path, pyRitoFile.bnk.BNK(), 'read', mapped)
                label = 'BNK'
            elif file_type == 'wpk':
                obj = _read_parser(path, pyRitoFile.wpk.WPK(), 'read', mapped)
                label = 'WPK'
            elif file_type == 'tex':
                obj = _read_parser(path, pyRitoFile.tex.TEX(), 'read', mapped)
                label = 'TEX'
            else:
                obj = _read_parser(path, pyRitoFile.wad.WAD(), 'read', mapped)
                if hash_loader is not None:
                    hashtables = hash_loader(obj)
                obj.un_hash(hashtables)
                _read_wad_chunk_extensions(path, obj, mapped)
                label = 'WAD'

        print(f'file_inspector: Finish: Read {label}: {path}')
    else:
        raise Exception(f'file_inspector: Error: Read: {path}: Unknown file type')

    json_file = path + '.json'
    if file_type == 'wad':
        write_wad_json(json_file, obj)
    else:
        write_json(json_file, obj)
    print(f'file_inspector: Finish: Write Json: {json_file}')
