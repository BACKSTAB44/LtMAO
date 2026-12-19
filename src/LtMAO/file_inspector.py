from . import pyRitoFile
import json


class FIEncoder(json.JSONEncoder):
    def default(self, obj):
        if hasattr(obj, '__json__'):
            return obj.__json__()
        elif isinstance(obj, bytes):
            return str(obj.hex(' ').upper())
        else:
            return json.JSONEncoder.default(self, obj)


def write_json(path, obj):
    # Every supported root object exposes __json__. Checking this avoids
    # importing every format reader just to build an isinstance tuple.
    if not callable(getattr(obj, '__json__', None)):
        return

    # Use the accelerated encoder while still writing incrementally. Building
    # one giant JSON string first would duplicate large inspection results in RAM.
    encoder = FIEncoder(indent=4, ensure_ascii=False)
    with open(path, 'w', encoding='utf-8', buffering=1024 * 1024) as f:
        for chunk in encoder.iterencode(obj, _one_shot=True):
            f.write(chunk)


def get_file_type(path):
    with open(path, 'rb') as f:
        data = f.read(20)
    return pyRitoFile.wad.WADExtensioner.guess_extension(data)


def _read_wad_chunk_extensions(path, wad):
    """Infer missing WAD entry extensions without loading whole chunk payloads.

    WAD JSON contains chunk metadata, not the raw data. A short decompressed
    prefix is sufficient for signature detection; Satellite entries retain
    their redirect path, which is part of the existing JSON output.
    """
    extensioner = pyRitoFile.wad.WADExtensioner
    compression = pyRitoFile.wad.WADCompressionType
    sniff_size = max(
        8,
        max((len(signature) for signature in extensioner.signature_to_extension), default=0),
    )
    prefix_cache = {}

    with pyRitoFile.stream.BytesStream.reader(path) as bs:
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
                prefix_cache[cache_key] = extensioner.guess_extension(prefix)

            chunk.extension = prefix_cache[cache_key]


def inspect(path, hashtables=None, file_type=None):
    if file_type is None:
        file_type = get_file_type(path)

    if file_type == 'skl':
        obj = pyRitoFile.skl.SKL().read(path)
        print(f'file_inspector: Finish: Read SKL: {path}')
    elif file_type == 'skn':
        obj = pyRitoFile.skn.SKN().read(path)
        print(f'file_inspector: Finish: Read SKN: {path}')
    elif file_type == 'sco':
        obj = pyRitoFile.so.SO().read_sco(path)
        print(f'file_inspector: Finish: Read SCO: {path}')
    elif file_type == 'scb':
        obj = pyRitoFile.so.SO().read_scb(path)
        print(f'file_inspector: Finish: Read SCB: {path}')
    elif file_type == 'anm':
        obj = pyRitoFile.anm.ANM().read(path)
        print(f'file_inspector: Finish: Read ANM: {path}')
    elif file_type == 'mapgeo':
        obj = pyRitoFile.mapgeo.MAPGEO().read(path)
        print(f'file_inspector: Finish: Read MAPGEO: {path}')
    elif file_type == 'bin':
        obj = pyRitoFile.bin.BIN().read(path)
        obj.un_hash(hashtables)
        print(f'file_inspector: Finish: Read BIN: {path}')
    elif file_type == 'bnk':
        obj = pyRitoFile.bnk.BNK().read(path)
        print(f'file_inspector: Finish: Read BNK: {path}')
    elif file_type == 'wpk':
        obj = pyRitoFile.wpk.WPK().read(path)
        print(f'file_inspector: Finish: Read WPK: {path}')
    elif file_type == 'tex':
        obj = pyRitoFile.tex.TEX().read(path)
        print(f'file_inspector: Finish: Read TEX: {path}')
    elif file_type == 'wad':
        obj = pyRitoFile.wad.WAD().read(path)
        obj.un_hash(hashtables)
        _read_wad_chunk_extensions(path, obj)
        print(f'file_inspector: Finish: Read WAD: {path}')
    else:
        raise Exception(f'file_inspector: Error: Read: {path}: Unknown file type')

    json_file = path + '.json'
    write_json(json_file, obj)
    print(f'file_inspector: Finish: Write Json: {json_file}')
