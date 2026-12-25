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
_FILE = 18
_LIST = 128
_LIST2 = 129
_POINTER = 130
_EMBED = 131
_LINK = 132
_OPTION = 133
_MAP = 134

# Kinds that a name/path field can have when it holds a hash instead of text.
_HASH_KINDS = frozenset((_HASH, _FILE, _LINK))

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
    sample = bytes(raw[:max_prefix_length]).lower()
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


class _Scanner:
    """Closure-based BIN walker.

    Behaviourally identical to the previous recursive helpers, but the shared
    parameters live in closure cells instead of being re-passed as keyword
    arguments on every call, bounds checks are inlined, and path detection is a
    single bytes.startswith(tuple). That removes most of the interpreter
    overhead, which dominated extraction time (the walker is pure Python).
    """

    __slots__ = ('scan_field', 'reset')

    def __init__(self, data, legacy, prefixes, max_prefix_length, start_game_path):
        unpack_u32 = _U32.unpack_from
        unpack_u16 = _U16.unpack_from
        fixed_widths = _FIXED_WIDTHS
        valid_kinds = _VALID_KINDS
        first_bytes = _PATH_FIRST_BYTES
        prefixes_lower = prefixes
        add_game_path = _add_game_path
        layout_error = _LayoutError

        # Per-attempt state, replaced through reset().
        wide_hashes = _EMPTY_HASH_OFFSETS
        game_paths = {}
        mapping = None
        captured = None

        def reset(new_wide, new_paths, new_mapping):
            nonlocal wide_hashes, game_paths, mapping
            wide_hashes = new_wide
            game_paths = new_paths
            mapping = new_mapping

        def kind_of(raw_kind):
            kind = raw_kind + 1 if legacy and raw_kind >= 129 else raw_kind
            if kind not in valid_kinds:
                raise layout_error('Unsupported BIN property kind.')
            return kind

        # raw kind byte -> payload width, for kinds whose size is fixed.
        fixed_by_raw = {}
        for raw in range(256):
            kind = raw + 1 if legacy and raw >= 129 else raw
            if kind in valid_kinds and kind in fixed_widths:
                fixed_by_raw[raw] = fixed_widths[kind]
        fixed_by_raw_get = fixed_by_raw.get

        def hex_value(position, width):
            return data[position:position + width][::-1].hex()

        def scan_string(position, end, capture, collect):
            nonlocal captured
            if position + 2 > end:
                raise layout_error('Truncated BIN value.')
            length = unpack_u16(data, position)[0]
            value_start = position + 2
            value_end = value_start + length
            if value_end > end:
                raise layout_error('Truncated BIN value.')

            candidate = False
            if collect and length:
                first = data[value_start]
                if 65 <= first <= 90:
                    first += 32
                if first in first_bytes:
                    sample_end = value_start + max_prefix_length
                    if sample_end > value_end:
                        sample_end = value_end
                    candidate = data[value_start:sample_end].lower().startswith(prefixes_lower)

            if not candidate and not capture:
                return value_end

            value = data[value_start:value_end].decode('utf-8')
            if candidate:
                add_game_path(value.lower(), game_paths, start_game_path)
            if capture:
                captured = value
            return value_end

        def scan_field(position, end, collect, depth, capture_mapping=False):
            # Only immediate fields of the current BIN entry may set its
            # particlePath/name mapping. Nested fields still collect asset paths.
            nonlocal captured
            if depth > 200:
                raise layout_error('BIN nesting is too deep.')
            if position + 4 > end:
                raise layout_error('Truncated BIN value.')
            field_hash = unpack_u32(data, position)[0]
            if position + 5 > end:
                raise layout_error('Truncated BIN field header.')
            raw_kind = data[position + 4]

            # Fast path: scalar fields (floats, ints, vectors, links...) are
            # by far the most common and need no recursion.
            width = fixed_by_raw_get(raw_kind)
            if width is not None:
                if (
                    capture_mapping and mapping is not None
                    and not mapping['seen']
                    and field_hash == mapping['field_hash']
                ):
                    mapping['seen'] = True  # kind != STRING, so no capture
                    kind = kind_of(raw_kind)
                    if kind in _HASH_KINDS and position + 5 + width <= end:
                        mapping['hash'] = hex_value(position + 5, width)
                if depth >= 200:
                    raise layout_error('BIN nesting is too deep.')
                value_position = position + 5
                if value_position + width > end:
                    raise layout_error('Truncated BIN value.')
                return value_position + width

            kind = kind_of(raw_kind)

            capture = False
            if capture_mapping and mapping is not None and not mapping['seen'] and field_hash == mapping['field_hash']:
                mapping['seen'] = True
                capture = kind == _STRING

            next_position = scan_value(
                position + 5, end, kind, capture,
                'field' if collect else 'none', depth + 1,
            )

            if capture:
                mapping['found'] = True
                mapping['value'] = captured
            elif (
                kind == _HASH and capture_mapping and mapping is not None
                and field_hash == mapping['field_hash'] and mapping['hash'] is None
            ):
                mapping['hash'] = hex_value(position + 5, next_position - position - 5)
            return next_position

        def scan_value(position, end, kind, capture, mode, depth):
            if depth > 200:
                raise layout_error('BIN nesting is too deep.')

            if kind == _STRING:
                return scan_string(position, end, capture, mode != 'none')

            if kind == _HASH:
                width = 8 if position in wide_hashes else 4
                if position + width > end:
                    raise layout_error('Truncated BIN value.')
                return position + width

            width = fixed_widths.get(kind)
            if width is not None:
                if position + width > end:
                    raise layout_error('Truncated BIN value.')
                return position + width

            if kind == _LIST or kind == _LIST2:
                if position >= end:
                    raise layout_error('Truncated BIN list header.')
                item_kind = kind_of(data[position])
                if position + 5 > end:
                    raise layout_error('Truncated BIN value.')
                size = unpack_u32(data, position + 1)[0]
                region_start = position + 5
                region_end = region_start + size
                if region_end > end:
                    raise layout_error('Truncated BIN value.')
                if region_start + 4 > region_end:
                    raise layout_error('Truncated BIN value.')
                count = unpack_u32(data, region_start)[0]
                item_position = region_start + 4

                item_width = fixed_widths.get(item_kind)
                if item_kind == _HASH:
                    remaining = region_end - item_position
                    valid_sizes = (count * 4,) if legacy else (count * 4, count * 8)
                    if remaining not in valid_sizes:
                        raise layout_error('BIN Hash-list size does not match its count.')
                    item_position = region_end
                elif item_width is not None:
                    item_position += count * item_width
                    if item_position > region_end:
                        raise layout_error('Truncated BIN value.')
                else:
                    child_mode = 'value' if mode != 'none' else 'none'
                    child_depth = depth + 1
                    for _ in range(count):
                        item_position = scan_value(
                            item_position, region_end, item_kind, False,
                            child_mode, child_depth,
                        )

                if item_position != region_end:
                    raise layout_error('BIN list size does not match its contents.')
                return region_end

            if kind == _POINTER or kind == _EMBED:
                if position + 4 > end:
                    raise layout_error('Truncated BIN value.')
                class_hash = unpack_u32(data, position)[0]
                if class_hash == 0:
                    return position + 4

                if position + 8 > end:
                    raise layout_error('Truncated BIN value.')
                size = unpack_u32(data, position + 4)[0]
                region_start = position + 8
                region_end = region_start + size
                if region_end > end:
                    raise layout_error('Truncated BIN value.')
                if region_start + 2 > region_end:
                    raise layout_error('Truncated BIN value.')
                field_count = unpack_u16(data, region_start)[0]
                field_position = region_start + 2
                collect_nested = mode != 'none'
                child_depth = depth + 1

                for _ in range(field_count):
                    # Leave capture_mapping false: this is a nested object,
                    # not a direct field of the BIN entry.
                    field_position = scan_field(
                        field_position, region_end, collect_nested, child_depth
                    )

                if field_position != region_end:
                    raise layout_error('BIN embedded object size does not match its contents.')
                return region_end

            if kind == _OPTION:
                if position >= end:
                    raise layout_error('Truncated BIN option header.')
                item_kind = kind_of(data[position])
                if position + 2 > end:
                    raise layout_error('Truncated BIN option header.')
                present = data[position + 1]
                value_position = position + 2
                if not present:
                    return value_position
                child_mode = 'value' if mode == 'field' and item_kind == _STRING else 'none'
                return scan_value(
                    value_position, end, item_kind, False, child_mode, depth + 1
                )

            if kind == _MAP:
                if position >= end or position + 1 >= end:
                    raise layout_error('Truncated BIN map header.')
                key_kind = kind_of(data[position])
                value_kind = kind_of(data[position + 1])

                if position + 6 > end:
                    raise layout_error('Truncated BIN value.')
                size = unpack_u32(data, position + 2)[0]
                region_start = position + 6
                region_end = region_start + size
                if region_end > end:
                    raise layout_error('Truncated BIN value.')
                if region_start + 4 > region_end:
                    raise layout_error('Truncated BIN value.')
                count = unpack_u32(data, region_start)[0]
                item_position = region_start + 4
                child_mode = 'value' if mode == 'field' else 'none'

                key_width = fixed_widths.get(key_kind)
                value_width = fixed_widths.get(value_kind)
                if key_width is not None and value_width is not None:
                    expected_size = count * (key_width + value_width)
                    if item_position + expected_size != region_end:
                        raise layout_error('Fixed-width BIN map size does not match its count.')
                    return region_end

                child_depth = depth + 1
                for _ in range(count):
                    item_position = scan_value(
                        item_position, region_end, key_kind, False,
                        child_mode, child_depth,
                    )
                    item_position = scan_value(
                        item_position, region_end, value_kind, False,
                        child_mode, child_depth,
                    )

                if item_position != region_end:
                    raise layout_error('BIN map size does not match its contents.')
                return region_end

            raise layout_error('Unsupported BIN property kind.')

        self.scan_field = scan_field
        self.reset = reset


def _scan_mode(data, bin_hashes, start_game_path, *, legacy):
    total = len(data)
    signature = bytes(data[:4])

    if signature == b'PTCH':
        _require(0, 20, total)
        if bytes(data[12:16]) != b'PROP':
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
    scanner = _Scanner(data, legacy, prefixes, max_prefix_length, start_game_path)
    scan_field = scanner.scan_field
    reset_scanner = scanner.reset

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
                link = bytes(raw_link).decode('utf-8').lower()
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
                    'hash': None,
                }
            elif entry_type == static_material_type:
                mapping = {
                    'field_hash': name_hash,
                    'seen': False,
                    'found': False,
                    'value': None,
                    'hash': None,
                }

            reset_scanner(wide_hashes, entry_game_paths, mapping)
            field_position = body_start + 6
            for _ in range(field_count):
                field_position = scan_field(
                    field_position, body_end, True, 0, capture_mapping=True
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
        except (_LayoutError, UnicodeError, IndexError):
            if legacy:
                raise
            body = data[body_start:body_end]
            relative_wide_hashes = resolve_object_body_hash_widths(body)
            wide_hashes = {
                record_start + offset for offset in relative_wide_hashes
            }
            mapping, entry_game_paths = scan_fields(wide_hashes)
        game_paths.update(entry_game_paths)

        # An entry without the field has nothing to map, and nothing that the
        # full reader could recover either.
        if mapping is not None and mapping['seen']:
            if mapping['found']:
                value = mapping['value']
            elif mapping['hash'] is not None:
                # Current game files store StaticMaterialDef names as hashes.
                # This is what the full reader makes of them, without the cost.
                value = mapping['hash']
            else:
                # The old extraction path has a raw-record recovery pass for
                # these unusual entries. Preserve it rather than guessing.
                raise _NeedsFallback()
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
    if not isinstance(data, bytes):
        data = bytes(data)
    try:
        return _scan_mode(
            data, bin_hashes, start_game_path, legacy=False
        )
    except AmbiguousHashWidthError:
        return None
    except (HashWidthResolutionError, _LayoutError):
        try:
            return _scan_mode(
                data, bin_hashes, start_game_path, legacy=True
            )
        except Exception:
            return None
    except Exception:
        return None


def extract_bin_entry_mapping(body, *, entry_type, bin_hashes):
    """Safely recover one entry's name/path from its direct BIN fields.

    This follows declared field boundaries and never treats nested
    EMBED/POINTER fields as entry fields. If the full object is malformed, a
    candidate found before the malformed region is accepted only after its
    exact prefix can be structurally validated.
    """
    if not isinstance(body, bytes):
        body = bytes(body)
    if len(body) < 6:
        return None

    vfx_type = int(bin_hashes['VfxSystemDefinitionData'], 16)
    static_material_type = int(bin_hashes['StaticMaterialDef'], 16)
    if entry_type == vfx_type:
        field_hash = int(bin_hashes['particlePath'], 16)
    elif entry_type == static_material_type:
        field_hash = int(bin_hashes['name'], 16)
    else:
        return None

    entry_hash = f'{_u32(body, 0, len(body)):08x}'

    def scan(source, wide_hashes, legacy):
        mapping = {
            'field_hash': field_hash,
            'seen': False,
            'found': False,
            'value': None,
            'hash': None,
        }
        scanner = _Scanner(source, legacy, (), 0, ())
        scanner.reset(wide_hashes, {}, mapping)
        position = 6
        field_count = _u16(source, 4, len(source))
        try:
            for index in range(field_count):
                position = scanner.scan_field(
                    position, len(source), False, 0, capture_mapping=True
                )
                if mapping['found']:
                    return 'mapped', mapping['value'], position, index + 1
        except (_LayoutError, UnicodeError, IndexError, OverflowError):
            return 'invalid', None, position, 0
        if position == len(source):
            return 'complete', None, position, field_count
        return 'invalid', None, position, 0

    def scan_mode(legacy):
        if not legacy:
            # Full resolution validates all nested size/count boundaries.
            full_layout_ambiguous = False
            try:
                resolved = resolve_object_body_hash_widths(body)
            except AmbiguousHashWidthError:
                # The ambiguity may be in a later field. Still attempt a
                # bounded prefix scan so an earlier direct mapping survives.
                full_layout_ambiguous = True
                resolved = None
            except HashWidthResolutionError:
                resolved = None
            else:
                status, value, _, _ = scan(
                    body, {offset - 4 for offset in resolved}, False
                )
                if status == 'mapped':
                    return status, value
                if status == 'complete':
                    return status, None
                return 'invalid', None

        # If the full object is malformed, only recover a candidate if its
        # prefix up to the target field is independently valid.
        status, value, end_position, parsed_count = scan(
            body, _EMPTY_HASH_OFFSETS, legacy
        )
        if status != 'mapped':
            if not legacy and full_layout_ambiguous:
                return 'ambiguous', None
            return status, None

        prefix = bytearray(body[:end_position])
        prefix[4:6] = parsed_count.to_bytes(2, 'little')
        if legacy:
            # Legacy BIN Hash payloads are 32-bit; the legacy walker validates
            # their field boundaries without the current-format width resolver.
            verified = scan(bytes(prefix), _EMPTY_HASH_OFFSETS, True)
        else:
            try:
                prefix_wide = resolve_object_body_hash_widths(prefix)
            except AmbiguousHashWidthError:
                return 'ambiguous', None
            except HashWidthResolutionError:
                return 'invalid', None
            verified = scan(
                bytes(prefix), {offset - 4 for offset in prefix_wide}, False
            )

        verified_status, verified_value, verified_end, verified_count = verified
        if (
            verified_status != 'mapped'
            or verified_value != value
            or verified_end != len(prefix)
            or verified_count != parsed_count
        ):
            return 'invalid', None
        return 'mapped', value

    status, value = scan_mode(False)
    if status == 'mapped':
        return entry_hash, value
    if status in ('complete', 'ambiguous'):
        # A complete current-layout parse takes precedence over a speculative
        # legacy interpretation. Ambiguous current layouts are deliberately
        # not reinterpreted as legacy, matching BIN.read's salvage behavior.
        return None

    status, value = scan_mode(True)
    return (entry_hash, value) if status == 'mapped' else None



# ---------------------------------------------------------------------------
# Process-pool workers
#
# Hash extraction is pure-Python CPU work, so threads cannot speed it up (the
# GIL serialises them, and contention can even make it slower). Large inputs
# are therefore split across processes. These functions live at module level
# so they can be pickled by name under the Windows "spawn" start method.
#
# A worker only handles the common, well-understood case: BIN assets that the
# fast walker can fully resolve. Anything else (SKN/SKL, BINs the walker
# declines, any exception) is reported as 'defer' and handled by the caller
# with the original in-process code, so results are identical to a sequential
# run and are merged in input order.
# ---------------------------------------------------------------------------
_BIN_EXTENSIONS = ('bin', 'skn', 'skl')


def extract_bin_tables(data, bin_hashes, start_game_path):
    """Everything one BIN contributes: (tables, read in full, recovery scan).

    The walker handles nearly every BIN. The rest are read with the full BIN
    reader, here, so that worker processes can do it too.
    """
    fast_result = extract_bin_hashes(
        data, bin_hashes=bin_hashes, start_game_path=start_game_path
    )
    if fast_result is not None:
        return fast_result, False, False

    from .bin import BIN, BINHasher, BINType

    tables = {'hashes.binentries.txt': {}, 'hashes.game.txt': {}}
    recovery_scan = False

    def extract_file_value(value, value_type):
        if value_type == BINType.STRING:
            if not isinstance(value, str):
                return
            value = value.lower()
            if value.startswith(start_game_path):
                game_hashes = tables['hashes.game.txt']
                game_hashes[WADHasher.normalized_path_to_hex(value)] = value

                # Texture scale variants are implicit WAD lookups.
                if value.endswith('.dds'):
                    dirname, basename = value.rsplit('/', 1) if '/' in value else ('', value)
                    prefix = f'{dirname}/' if dirname else ''
                    value2x = f'{prefix}2x_{basename}'
                    value4x = f'{prefix}4x_{basename}'
                    game_hashes[WADHasher.normalized_path_to_hex(value2x)] = value2x
                    game_hashes[WADHasher.normalized_path_to_hex(value4x)] = value4x
                # A BIN reference is useful to modders in both forms:
                # the compiled .bin asset and its editable .py companion.
                # Each hash is filtered independently against CDTB/custom.
                if value.endswith('.bin'):
                    valuepy = value[:-4] + '.py'
                    game_hashes[WADHasher.normalized_path_to_hex(valuepy)] = valuepy
        elif value_type in (BINType.LIST, BINType.LIST2):
            for item in value.data:
                extract_file_value(item, value_type)
        elif value_type in (BINType.EMBED, BINType.POINTER):
            if value.data is not None:
                for nested_field in value.data:
                    extract_file_field(nested_field)

    def extract_file_field(field):
        if field.type in (BINType.LIST, BINType.LIST2):
            for item in field.data:
                extract_file_value(item, field.value_type)
        elif field.type in (BINType.EMBED, BINType.POINTER):
            if field.data is not None:
                for nested_field in field.data:
                    extract_file_field(nested_field)
        elif field.type == BINType.MAP:
            for key, value in field.data.items():
                extract_file_value(key, field.key_type)
                extract_file_value(value, field.value_type)
        elif field.type == BINType.OPTION and field.value_type == BINType.STRING:
            if field.data is not None:
                extract_file_value(field.data, field.value_type)
        else:
            extract_file_value(field.data, field.type)

    binentries = tables['hashes.binentries.txt']

    def recover_raw_mappings():
        # This scan is intentionally a fallback. A successful full parse
        # already extracts BIN links and VFX/material entry names, so
        # scanning every BIN a second time only wastes CPU and memory.
        nonlocal recovery_scan
        recovery_scan = True

        def read_u16(offset):
            if offset < 0 or offset + 2 > len(data):
                return None
            return int.from_bytes(data[offset:offset + 2], 'little')

        def read_u32(offset):
            if offset < 0 or offset + 4 > len(data):
                return None
            return int.from_bytes(data[offset:offset + 4], 'little')

        # Extract links and top-level VFX/StaticMaterialDef names from
        # their raw records when the full parser cannot recover them.
        try:
            offset = 16 if data[:4] == b'PTCH' else 4
            if data[offset - 4:offset] != b'PROP':
                raise ValueError('Not a PROP/PTCH BIN')
            version = read_u32(offset)
            offset += 4
            if version not in (1, 2, 3):
                raise ValueError('Unsupported BIN version')

            if version >= 2:
                link_count = read_u32(offset)
                offset += 4
                if link_count is None or link_count > (len(data) - offset) // 2:
                    raise ValueError('Invalid BIN link count')
                for _ in range(link_count):
                    link_length = read_u16(offset)
                    offset += 2
                    if link_length is None or offset + link_length > len(data):
                        raise ValueError('Invalid BIN link')
                    try:
                        link = data[offset:offset + link_length].decode('utf-8')
                        extract_file_value(link, BINType.STRING)
                    except Exception:
                        pass
                    offset += link_length

            entry_count = read_u32(offset)
            offset += 4
            if entry_count is None or entry_count > (len(data) - offset) // 4:
                raise ValueError('Invalid BIN entry count')
            entry_types = [
                read_u32(offset + index * 4)
                for index in range(entry_count)
            ]
            offset += entry_count * 4

            vfx_type = int(bin_hashes['VfxSystemDefinitionData'], 16)
            static_material_type = int(bin_hashes['StaticMaterialDef'], 16)
            for entry_type in entry_types:
                object_size = read_u32(offset)
                offset += 4
                if object_size is None:
                    break
                body_start = offset
                body_end = body_start + object_size
                if body_end > len(data) or object_size < 6:
                    break

                if entry_type in (vfx_type, static_material_type):
                    recovered = extract_bin_entry_mapping(
                        data[body_start:body_end],
                        entry_type=entry_type,
                        bin_hashes=bin_hashes,
                    )
                    if recovered is not None:
                        entry_hash, value = recovered
                        if entry_type == vfx_type:
                            binentries[entry_hash] = value
                        else:
                            is_wide_hash = (
                                BINHasher.is_hash(value)
                                and len(value) == 16
                            )
                            if not is_wide_hash:
                                binentries[entry_hash] = value

                offset = body_end
        except Exception:
            # Keep every mapping recovered before the malformed region.
            pass

    try:
        bin_file = BIN().read(
            data, True, skip_ambiguous_entries=True, fast_hash_width=True
        )
    except Exception:
        recover_raw_mappings()
        return tables, True, recovery_scan

    # A single malformed field should not prevent extraction from
    # other entries in this BIN. The raw scanner is only needed if a
    # relevant top-level record was skipped or lacked its key field.
    needs_raw_recovery = False
    for entry in bin_file.entries or []:
        relevant_entry = entry.type in (
            bin_hashes['VfxSystemDefinitionData'],
            bin_hashes['StaticMaterialDef'],
        )
        mapping_found = False
        try:
            if entry.type == bin_hashes['VfxSystemDefinitionData']:
                for field in entry.data or []:
                    if field.hash == bin_hashes['particlePath']:
                        binentries[entry.hash] = field.data
                        mapping_found = (
                            field.type == BINType.STRING
                            and isinstance(field.data, str)
                        )
                        break
            elif entry.type == bin_hashes['StaticMaterialDef']:
                for field in entry.data or []:
                    if field.hash == bin_hashes['name']:
                        material_name = field.data
                        is_wide_hash = (
                            isinstance(material_name, str)
                            and BINHasher.is_hash(material_name)
                            and len(material_name) == 16
                        )
                        if material_name is not None and not is_wide_hash:
                            binentries[entry.hash] = material_name
                        mapping_found = (
                            field.type == BINType.STRING
                            and isinstance(material_name, str)
                        )
                        break
        except Exception:
            pass

        if relevant_entry and not mapping_found:
            needs_raw_recovery = True

        for field in entry.data or []:
            try:
                extract_file_field(field)
            except Exception:
                pass

    for link in bin_file.links or []:
        try:
            extract_file_value(link, BINType.STRING)
        except Exception:
            pass

    if needs_raw_recovery:
        recover_raw_mappings()
    return tables, True, recovery_scan


def read_mesh_names(source, extension, raw=False):
    """{bin hash: name} of the submeshes of an SKN or the joints of an SKL.

    Only the names are read. The SKN and SKL readers also decode every vertex
    and transform, which is most of their time and of no use here.
    """
    from .helper import FNV1a
    from .stream import BytesStream

    names = []
    with BytesStream.reader(source, raw) as bs:
        if extension == 'skn':
            signature, = bs.read_u32()
            major, minor = bs.read_u16(2)
            if signature != 0x00112233 or (major not in (0, 2, 4) and minor != 1):
                raise ValueError('Not a supported SKN')
            if major == 0:
                names = ['Base']    # no submesh data
            else:
                count, = bs.read_u32()
                for _ in range(count):
                    name, = bs.read_s_padded(64)
                    names.append(name)
                    bs.read_u32(4)    # vertex and index ranges
        else:
            bs.pad(4)
            signature, = bs.read_u32()
            bs.seek(0)
            if signature == 0x22FD4FC3:
                _, _, version = bs.read_u32(3)
                if version != 0:
                    raise ValueError('Unsupported SKL version')
                bs.read_u16()
                joint_count, = bs.read_u16()
                bs.read_u32()
                joints_offset = bs.read_i32(6)[0]
                if joints_offset > 0:
                    for index in range(joint_count):
                        # The last field of each 100 byte joint: where its
                        # name is, relative to the field itself.
                        field = joints_offset + index * 100 + 96
                        bs.seek(field)
                        name_offset, = bs.read_i32()
                        bs.seek(field + name_offset)
                        name, = bs.read_c_until0()
                        names.append(name)
            else:
                magic, = bs.read_s(8)
                version, = bs.read_u32()
                if magic != 'r3d2sklt' or version not in (1, 2):
                    raise ValueError('Not a supported SKL')
                bs.read_u32()    # skeleton id
                joint_count, = bs.read_u32()
                for _ in range(joint_count):
                    name, = bs.read_s_padded(32)
                    names.append(name)
                    bs.pad(56)    # parent, radius, matrix
    return {f'{FNV1a(name):08x}': name for name in names}


def _mesh_tables(source, extension, raw):
    try:
        return {'hashes.binhashes.txt': read_mesh_names(source, extension, raw)}
    except Exception:
        return {}    # a malformed asset should not stop the scan


def scan_wad_chunk_batch(wad_path, chunks, bin_hashes, start_game_path):
    """Process one batch of WAD chunks. Returns one record per chunk:

    ('done', tables, full_read, recovery, unknown, bytes, extension) - done
    ('skip', unknown)                              - unknown chunk, not BIN/SKN/SKL
    ('defer',)                                     - caller must process it
    """
    from .stream import BytesStream
    from .wad import WADExtensioner

    records = []
    stream = BytesStream.reader(wad_path)
    try:
        for chunk in chunks:
            try:
                unknown = 0
                if chunk.extension is None:
                    unknown = 1
                    prefix = chunk.read_prefix(stream, size=8)
                    extension = WADExtensioner.guess_asset_extension(prefix)
                    if extension not in _BIN_EXTENSIONS:
                        records.append(('skip', unknown))
                        continue
                    chunk.extension = extension
                chunk.read_data(stream)
                if chunk.extension != 'bin':
                    records.append((
                        'done', _mesh_tables(chunk.data, chunk.extension, True),
                        False, False, unknown, chunk.decompressed_size or 0, chunk.extension,
                    ))
                    continue
                tables, full_read, recovery = extract_bin_tables(
                    chunk.data, bin_hashes, start_game_path,
                )
                records.append((
                    'done', tables, full_read, recovery, unknown,
                    chunk.decompressed_size or 0, 'bin',
                ))
            except Exception:
                records.append(('defer',))
            finally:
                chunk.data = None
    finally:
        try:
            stream.close()
        except Exception:
            pass
    return records


def scan_bin_file_batch(paths, bin_hashes, start_game_path):
    """Process one batch of .bin, .skn and .skl files from disk. Records are
    ('done', tables, full_read, recovery) or ('defer',)."""
    records = []
    for path in paths:
        try:
            extension = path.lower()[-3:]
            if extension in ('skn', 'skl'):
                records.append(('done', _mesh_tables(path, extension, False), False, False))
                continue
            if extension != 'bin':
                records.append(('defer',))
                continue
            with open(path, 'rb') as source:
                data = source.read()
            tables, full_read, recovery = extract_bin_tables(
                data, bin_hashes, start_game_path,
            )
            records.append(('done', tables, full_read, recovery))
        except Exception:
            records.append(('defer',))
    return records
