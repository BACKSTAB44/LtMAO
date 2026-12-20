"""Low-allocation BIN walker used only by hash extraction.

The normal BIN reader builds a complete object graph. Hash harvesting only
needs path strings, links, and two named top-level entry properties, so this
walker skips unrelated values directly from the input buffer.

Any layout it cannot prove safe is reported to the caller as unsupported; the
caller then uses the full, compatibility-tested BIN reader and recovery scan.
"""
from struct import Struct

from .hash_width import (
    resolve_object_body_hash_widths,
    HashWidthResolutionError,
    AmbiguousHashWidthError,
)
from .wad import WADHasher


_U16 = Struct('<H')
_U32 = Struct('<I')

# Property kinds whose payload size does not depend on its contents.
_FIXED_WIDTHS = {
    0: 0,    # NONE
    1: 1,    # BOOL
    2: 1,    # I8
    3: 1,    # U8
    4: 2,    # I16
    5: 2,    # U16
    6: 4,    # I32
    7: 4,    # U32
    8: 8,    # I64
    9: 8,    # U64
    10: 4,   # F32
    11: 8,   # VEC2
    12: 12,  # VEC3
    13: 16,  # VEC4
    14: 64,  # MTX44
    15: 4,   # RGBA
    18: 8,   # FILE
    132: 4,  # LINK
    135: 1,  # FLAG
}

_VALID_KINDS = set(range(19)) | set(range(128, 136))
_STRING = 16
_HASH = 17
_LIST = 128
_LIST2 = 129
_POINTER = 130
_EMBED = 131
_OPTION = 133
_MAP = 134

_PATH_PREFIXES = (
    b'assets/',
    b'clientstates/',
    b'data/',
    b'levels/',
    b'maps/',
    b'uiautoatlas/',
    b'ux/',
)
_PATH_FIRST_BYTES = frozenset(b'acdlmu')
_EMPTY_HASH_OFFSETS = frozenset()


class _LayoutError(ValueError):
    """The fast reader cannot safely interpret this BIN layout."""


class _NeedsFallback(Exception):
    """A compatibility-sensitive entry needs the normal BIN reader."""


def _require(position, size, end):
    if position < 0 or size < 0 or position + size > end:
        raise _LayoutError('Truncated BIN value.')


def _u16(data, position, end):
    _require(position, 2, end)
    return _U16.unpack_from(data, position)[0]


def _u32(data, position, end):
    _require(position, 4, end)
    return _U32.unpack_from(data, position)[0]


def _kind(raw_kind, legacy):
    kind = raw_kind + 1 if legacy and raw_kind >= 129 else raw_kind
    if kind not in _VALID_KINDS:
        raise _LayoutError('Unsupported BIN property kind.')
    return kind


def _is_path_prefix(raw, prefixes, max_prefix_length):
    if not raw:
        return False
    first = raw[0]
    if 65 <= first <= 90:
        first += 32
    if first not in _PATH_FIRST_BYTES:
        return False
    sample = raw[:max_prefix_length].tobytes().lower()
    return any(sample.startswith(prefix) for prefix in prefixes)


def _add_game_path(path, game_paths, start_game_path):
    if not path.startswith(start_game_path):
        return

    game_paths[WADHasher.normalized_path_to_hex(path)] = path

    if path.endswith('.dds'):
        slash = path.rfind('/')
        if slash >= 0:
            directory, basename = path[:slash + 1], path[slash + 1:]
        else:
            directory, basename = '', path
        path_2x = f'{directory}2x_{basename}'
        path_4x = f'{directory}4x_{basename}'
        game_paths[WADHasher.normalized_path_to_hex(path_2x)] = path_2x
        game_paths[WADHasher.normalized_path_to_hex(path_4x)] = path_4x

    if path.endswith('.bin'):
        path_py = path[:-4] + '.py'
        game_paths[WADHasher.normalized_path_to_hex(path_py)] = path_py


def _scan_string(
    data, position, end, *, capture, collect, prefixes, max_prefix_length,
    game_paths, start_game_path
):
    length = _u16(data, position, end)
    value_start = position + 2
    value_end = value_start + length
    _require(value_start, length, end)

    raw = data[value_start:value_end]
    candidate = collect and _is_path_prefix(raw, prefixes, max_prefix_length)
    if not candidate and not capture:
        return value_end, None

    value = raw.tobytes().decode('utf-8')
    if candidate:
        _add_game_path(value.lower(), game_paths, start_game_path)
    return value_end, value if capture else None


def _scan_field(
    data, position, end, *, legacy, wide_hashes, prefixes,
    max_prefix_length, game_paths, start_game_path, mapping=None,
    collect=True, depth=0
):
    if depth > 200:
        raise _LayoutError('BIN nesting is too deep.')

    field_hash = _u32(data, position, end)
    raw_kind = data[position + 4] if position + 5 <= end else None
    if raw_kind is None:
        raise _LayoutError('Truncated BIN field header.')
    kind = _kind(raw_kind, legacy)
    value_position = position + 5

    capture = False
    if mapping is not None and not mapping['seen'] and field_hash == mapping['field_hash']:
        mapping['seen'] = True
        capture = kind == _STRING

    next_position, value = _scan_value(
        data, value_position, end, kind,
        legacy=legacy,
        wide_hashes=wide_hashes,
        prefixes=prefixes,
        max_prefix_length=max_prefix_length,
        game_paths=game_paths,
        start_game_path=start_game_path,
        capture=capture,
        mode='field' if collect else 'none',
        depth=depth + 1,
    )

    if capture:
        mapping['found'] = True
        mapping['value'] = value

    return next_position


def _scan_value(
    data, position, end, kind, *, legacy, wide_hashes, prefixes,
    max_prefix_length, game_paths, start_game_path, capture=False,
    mode='none', depth=0
):
    if depth > 200:
        raise _LayoutError('BIN nesting is too deep.')

    if kind == _STRING:
        return _scan_string(
            data, position, end,
            capture=capture,
            collect=mode != 'none',
            prefixes=prefixes,
            max_prefix_length=max_prefix_length,
            game_paths=game_paths,
            start_game_path=start_game_path,
        )

    if kind == _HASH:
        width = 8 if position in wide_hashes else 4
        _require(position, width, end)
        return position + width, None

    width = _FIXED_WIDTHS.get(kind)
    if width is not None:
        _require(position, width, end)
        return position + width, None

    if kind in (_LIST, _LIST2):
        item_kind = _kind(data[position], legacy) if position < end else None
        if item_kind is None:
            raise _LayoutError('Truncated BIN list header.')
        size = _u32(data, position + 1, end)
        region_start = position + 5
        region_end = region_start + size
        _require(region_start, size, end)
        count = _u32(data, region_start, region_end)
        item_position = region_start + 4

        # Fixed-width arrays contain no path strings; skip them without
        # allocating a Python list or iterating over every scalar value.
        item_width = _FIXED_WIDTHS.get(item_kind)
        if item_kind == _HASH:
            remaining = region_end - item_position
            valid_sizes = (count * 4,) if legacy else (count * 4, count * 8)
            if remaining not in valid_sizes:
                raise _LayoutError('BIN Hash-list size does not match its count.')
            item_position = region_end
        elif item_width is not None:
            item_position += count * item_width
            _require(region_start, item_position - region_start, region_end)
        else:
            child_mode = 'value' if mode != 'none' else 'none'
            for _ in range(count):
                item_position, _ = _scan_value(
                    data, item_position, region_end, item_kind,
                    legacy=legacy,
                    wide_hashes=wide_hashes,
                    prefixes=prefixes,
                    max_prefix_length=max_prefix_length,
                    game_paths=game_paths,
                    start_game_path=start_game_path,
                    mode=child_mode,
                    depth=depth + 1,
                )

        if item_position != region_end:
            raise _LayoutError('BIN list size does not match its contents.')
        return region_end, None

    if kind in (_POINTER, _EMBED):
        class_hash = _u32(data, position, end)
        if class_hash == 0:
            return position + 4, None

        size = _u32(data, position + 4, end)
        region_start = position + 8
        region_end = region_start + size
        _require(region_start, size, end)
        field_count = _u16(data, region_start, region_end)
        field_position = region_start + 2
        collect_nested = mode != 'none'

        for _ in range(field_count):
            field_position = _scan_field(
                data, field_position, region_end,
                legacy=legacy,
                wide_hashes=wide_hashes,
                prefixes=prefixes,
                max_prefix_length=max_prefix_length,
                game_paths=game_paths,
                start_game_path=start_game_path,
                collect=collect_nested,
                depth=depth + 1,
            )

        if field_position != region_end:
            raise _LayoutError('BIN embedded object size does not match its contents.')
        return region_end, None

    if kind == _OPTION:
        item_kind = _kind(data[position], legacy) if position < end else None
        if item_kind is None:
            raise _LayoutError('Truncated BIN option header.')
        present = data[position + 1] if position + 2 <= end else None
        if present is None:
            raise _LayoutError('Truncated BIN option header.')
        value_position = position + 2
        if not present:
            return value_position, None
        child_mode = 'value' if mode == 'field' and item_kind == _STRING else 'none'
        return _scan_value(
            data, value_position, end, item_kind,
            legacy=legacy,
            wide_hashes=wide_hashes,
            prefixes=prefixes,
            max_prefix_length=max_prefix_length,
            game_paths=game_paths,
            start_game_path=start_game_path,
            mode=child_mode,
            depth=depth + 1,
        )

    if kind == _MAP:
        key_raw = data[position] if position < end else None
        value_raw = data[position + 1] if position + 1 < end else None
        if key_raw is None or value_raw is None:
            raise _LayoutError('Truncated BIN map header.')
        key_kind = _kind(key_raw, legacy)
        value_kind = _kind(value_raw, legacy)

        size = _u32(data, position + 2, end)
        region_start = position + 6
        region_end = region_start + size
        _require(region_start, size, end)
        count = _u32(data, region_start, region_end)
        item_position = region_start + 4
        child_mode = 'value' if mode == 'field' else 'none'

        # Numeric maps cannot contain path strings; skip their payload in one
        # bounds-checked step instead of iterating through every key/value pair.
        key_width = _FIXED_WIDTHS.get(key_kind)
        value_width = _FIXED_WIDTHS.get(value_kind)
        if key_width is not None and value_width is not None:
            expected_size = count * (key_width + value_width)
            if item_position + expected_size != region_end:
                raise _LayoutError('Fixed-width BIN map size does not match its count.')
            return region_end, None

        for _ in range(count):
            item_position, _ = _scan_value(
                data, item_position, region_end, key_kind,
                legacy=legacy,
                wide_hashes=wide_hashes,
                prefixes=prefixes,
                max_prefix_length=max_prefix_length,
                game_paths=game_paths,
                start_game_path=start_game_path,
                mode=child_mode,
                depth=depth + 1,
            )
            item_position, _ = _scan_value(
                data, item_position, region_end, value_kind,
                legacy=legacy,
                wide_hashes=wide_hashes,
                prefixes=prefixes,
                max_prefix_length=max_prefix_length,
                game_paths=game_paths,
                start_game_path=start_game_path,
                mode=child_mode,
                depth=depth + 1,
            )

        if item_position != region_end:
            raise _LayoutError('BIN map size does not match its contents.')
        return region_end, None

    raise _LayoutError('Unsupported BIN property kind.')

def _scan_mode(data, bin_hashes, start_game_path, *, legacy):
    total = len(data)
    signature = data[:4].tobytes()

    if signature == b'PTCH':
        _require(0, 20, total)
        if data[12:16].tobytes() != b'PROP':
            raise _LayoutError('PTCH BIN is missing its PROP header.')
        position = 16
    elif signature == b'PROP':
        position = 4
    else:
        raise _LayoutError('Invalid BIN signature.')

    version = _u32(data, position, total)
    position += 4
    if version not in (1, 2, 3):
        raise _LayoutError('Unsupported BIN version.')

    prefixes = tuple(prefix.encode('ascii') for prefix in start_game_path)
    max_prefix_length = max((len(prefix) for prefix in prefixes), default=0)
    game_paths = {}
    bin_entries = {}

    if version >= 2:
        link_count = _u32(data, position, total)
        position += 4
        if link_count > (total - position) // 2:
            raise _LayoutError('Invalid BIN link count.')

        for _ in range(link_count):
            link_length = _u16(data, position, total)
            position += 2
            _require(position, link_length, total)
            raw_link = data[position:position + link_length]
            if _is_path_prefix(raw_link, prefixes, max_prefix_length):
                link = raw_link.tobytes().decode('utf-8').lower()
                _add_game_path(link, game_paths, start_game_path)
            position += link_length

    entry_count = _u32(data, position, total)
    position += 4
    if entry_count > (total - position) // 4:
        raise _LayoutError('Invalid BIN entry count.')

    entry_types_position = position
    position += entry_count * 4

    vfx_type = int(bin_hashes['VfxSystemDefinitionData'], 16)
    static_material_type = int(bin_hashes['StaticMaterialDef'], 16)
    particle_path_hash = int(bin_hashes['particlePath'], 16)
    name_hash = int(bin_hashes['name'], 16)

    for entry_index in range(entry_count):
        entry_type = _u32(data, entry_types_position + entry_index * 4, total)
        record_start = position
        object_size = _u32(data, position, total)
        body_start = position + 4
        body_end = body_start + object_size
        _require(body_start, object_size, total)
        if object_size < 6:
            raise _LayoutError('BIN object is smaller than its header.')

        entry_hash = f'{_u32(data, body_start, body_end):08x}'
        field_count = _u16(data, body_start + 4, body_end)

        def scan_fields(wide_hashes):
            # Keep mapping state and discovered paths local to each attempt.
            # A failed narrow scan must not leak paths found at misaligned bytes.
            mapping = None
            entry_game_paths = {}
            if entry_type == vfx_type:
                mapping = {
                    'field_hash': particle_path_hash,
                    'seen': False,
                    'found': False,
                    'value': None,
                }
            elif entry_type == static_material_type:
                mapping = {
                    'field_hash': name_hash,
                    'seen': False,
                    'found': False,
                    'value': None,
                }

            field_position = body_start + 6
            for _ in range(field_count):
                field_position = _scan_field(
                    data, field_position, body_end,
                    legacy=legacy,
                    wide_hashes=wide_hashes,
                    prefixes=prefixes,
                    max_prefix_length=max_prefix_length,
                    game_paths=entry_game_paths,
                    start_game_path=start_game_path,
                    mapping=mapping,
                )

            if field_position != body_end:
                raise _LayoutError('BIN object size does not match its fields.')
            return mapping, entry_game_paths

        # Four-byte Hash values are the normal/cheapest case. Try that layout
        # first and invoke the recursive width resolver only when it fails.
        # The resolver also prefers four-byte values whenever that layout fits,
        # so a successful first pass is equivalent to resolving every object.
        try:
            mapping, entry_game_paths = scan_fields(_EMPTY_HASH_OFFSETS)
        except _LayoutError:
            if legacy:
                raise
            body = data[body_start:body_end]
            relative_wide_hashes = resolve_object_body_hash_widths(body)
            wide_hashes = {
                record_start + offset for offset in relative_wide_hashes
            }
            mapping, entry_game_paths = scan_fields(wide_hashes)
        game_paths.update(entry_game_paths)

        if mapping is not None:
            if not mapping['found']:
                # The old extraction path has a raw-record recovery pass for
                # these unusual entries. Preserve it rather than guessing.
                raise _NeedsFallback()
            value = mapping['value']
            if entry_type == vfx_type:
                bin_entries[entry_hash] = value
            elif value is not None:
                is_wide_hash = False
                if len(value) == 16:
                    try:
                        int(value, 16)
                        is_wide_hash = True
                    except ValueError:
                        pass
                if not is_wide_hash:
                    bin_entries[entry_hash] = value

        position = body_end

    return {
        'hashes.binentries.txt': bin_entries,
        'hashes.game.txt': game_paths,
    }


def extract_bin_hashes(data, *, bin_hashes, start_game_path):
    """Return extracted hash mappings, or None when the full reader is safer.

    Current-format object layouts are resolved first, including 8-byte Hash
    payloads. A ValueError follows the same legacy-format retry used by
    BIN.read. Ambiguous or malformed inputs are left to the existing reader
    and its raw recovery path.
    """
    try:
        return _scan_mode(
            memoryview(data), bin_hashes, start_game_path, legacy=False
        )
    except AmbiguousHashWidthError:
        return None
    except (HashWidthResolutionError, _LayoutError):
        try:
            return _scan_mode(
                memoryview(data), bin_hashes, start_game_path, legacy=True
            )
        except Exception:
            return None
    except Exception:
        return None
