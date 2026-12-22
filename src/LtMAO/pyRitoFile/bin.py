from .stream import BytesStream
from .helper import FNV1a
from .wad import WADHasher
from enum import Enum
from .hash_width import (
    resolve_object_body_hash_widths, resolve_value_hash_widths,
    HashWidthResolutionError, AmbiguousHashWidthError,
)

class BINType(Enum):
    # basic
    NONE = 0
    BOOL = 1
    I8 = 2
    U8 = 3
    I16 = 4
    U16 = 5
    I32 = 6
    U32 = 7
    I64 = 8
    U64 = 9
    F32 = 10
    VEC2 = 11
    VEC3 = 12
    VEC4 = 13
    MTX44 = 14
    RGBA = 15
    STRING = 16
    HASH = 17
    FILE = 18
    # complex
    LIST = 128
    LIST2 = 129
    POINTER = 130
    EMBED = 131
    LINK = 132
    OPTION = 133
    MAP = 134
    FLAG = 135

    def __json__(self):
        return self.name
    
    @staticmethod
    def fix(bs, bin_type):
        if bs.legacy_read:
            if bin_type >= 129:
                bin_type += 1
        return BINType(bin_type)


class BINHasher:
    HASHTABLE_NAMES = (
        'hashes.binentries.txt',
        'hashes.binhashes.txt',
        'hashes.bintypes.txt',
        'hashes.binfields.txt',
        'hashes.game.txt',
        'hashes.lcu.txt'
    )

    @staticmethod
    def hex_to_raw(hashtables, hex, allow_wide=False):
        # Ordinary BIN identifiers and HASH property values remain restricted
        # to 32-bit name lookup. FILE values are 64-bit WAD hashes and may be
        # resolved against the 16-digit hashes.game/hash.lcu tables.
        if isinstance(hex, str):
            if len(hex) == 8:
                table_names = reversed(BINHasher.HASHTABLE_NAMES[:4])
            elif allow_wide and len(hex) == 16:
                table_names = reversed(BINHasher.HASHTABLE_NAMES[4:])
            else:
                return hex
            for table_name in table_names:
                table = hashtables.get(table_name)
                if table is not None:
                    value = table.get(hex)
                    if value is not None:
                        return value
        return hex
    
    @staticmethod
    def raw_to_hex(raw):
        return f'{FNV1a(raw):08x}'

    @staticmethod
    def hash_to_hex(hash, width=4):
        return f'{hash:0{width * 2}x}'
    
    @staticmethod
    def is_hash(raw):
        if not isinstance(raw, str) or len(raw) not in (8, 16):
            return False
        try:
            int(raw, 16)
            return True
        except (TypeError, ValueError):
            return False

    @staticmethod
    def hash_width(raw_or_hex):
        return 8 if BINHasher.is_hash(raw_or_hex) and len(raw_or_hex) == 16 else 4

    @staticmethod
    def raw_or_hex_to_hash(raw_or_hex):
        # This converter is for fixed-width 32-bit BIN identifiers only.
        # A 64-bit property Hash is handled separately by BINWriter.write_hash_value.
        if isinstance(raw_or_hex, str) and len(raw_or_hex) == 8:
            try:
                return int(raw_or_hex, 16)
            except ValueError:
                pass
        return FNV1a(raw_or_hex)
        
    @staticmethod
    def un_hash_value(hashtables, value, value_type):
        if value_type == BINType.HASH:
            # A 64-bit Hash is a value hash, not a file-path lookup key.
            return BINHasher.hex_to_raw(hashtables, value)
        elif value_type == BINType.FILE:
            # FILE stores a 64-bit WAD hash and remains resolvable in game tables.
            return BINHasher.hex_to_raw(hashtables, value, allow_wide=True)
        elif value_type == BINType.LINK:
            return BINHasher.hex_to_raw(hashtables, value)
        elif value_type in (BINType.LIST, BINType.LIST2):
            value.data = [BINHasher.un_hash_value(hashtables, v, value_type) for v in value.data]
        elif value_type in (BINType.EMBED, BINType.POINTER):
            if value.hash_type != '00000000':
                value.hash_type = BINHasher.hex_to_raw(hashtables, value.hash_type)
                for f in value.data:
                    BINHasher.un_hash_field(hashtables, f)
        return value

    @staticmethod
    def un_hash_field(hashtables, field):
        field.hash = BINHasher.hex_to_raw(hashtables, field.hash)
        field.type = BINHasher.hex_to_raw(hashtables, field.type)
        if field.type in (BINType.LIST, BINType.LIST2):
            field.data = [BINHasher.un_hash_value(hashtables, v, field.value_type)
                            for v in field.data]
        elif field.type in (BINType.EMBED, BINType.POINTER):
            if field.hash_type != '00000000':
                field.hash_type = BINHasher.hex_to_raw(hashtables, field.hash_type)
                for f in field.data:
                    BINHasher.un_hash_field(hashtables, f)
        elif field.type == BINType.MAP:
            field.data = {
                BINHasher.un_hash_value(hashtables, key, field.key_type): BINHasher.un_hash_value(hashtables, value, field.value_type) for key, value in field.data.items()
            }
        elif field.type == BINType.OPTION and field.data is not None:
            field.data = BINHasher.un_hash_value(hashtables, field.data, field.value_type)
        else:
            field.data = BINHasher.un_hash_value(hashtables, field.data, field.type)

    @staticmethod
    def un_hash_patch(hashtables, patch):
        patch.hash = BINHasher.hex_to_raw(hashtables, patch.hash)
        if patch.type in (BINType.LIST, BINType.LIST2, BINType.OPTION, BINType.MAP):
            BINHasher.un_hash_field(hashtables, patch.data)
        elif patch.type in (BINType.EMBED, BINType.POINTER):
            field = patch.data
            if field.hash_type != '00000000':
                field.hash_type = BINHasher.hex_to_raw(hashtables, field.hash_type)
                for f in field.data:
                    BINHasher.un_hash_field(hashtables, f)
        else:
            patch.data = BINHasher.un_hash_value(hashtables, patch.data, patch.type)


class BINReader:
    @staticmethod
    def read_hash_value(bs):
        # The resolver records absolute stream offsets for 8-byte Hash payloads.
        # Class hashes, property hashes and LINK values remain 32-bit.
        bs.hash_value_seen = True
        offset = bs.tell()
        if offset in getattr(bs, 'wide_hash_offsets', ()):
            return BINHasher.hash_to_hex(bs.read_u64()[0], width=8)
        return BINHasher.hash_to_hex(bs.read_u32()[0])

    read_value_dict = {
        BINType.NONE:       lambda: None,
        BINType.BOOL:       lambda bs: bs.read_b()[0],
        BINType.I8:         lambda bs: bs.read_i8()[0],
        BINType.U8:         lambda bs: bs.read_u8()[0],
        BINType.I16:        lambda bs: bs.read_i16()[0],
        BINType.U16:        lambda bs: bs.read_u16()[0],
        BINType.I32:        lambda bs: bs.read_i32()[0],
        BINType.U32:        lambda bs: bs.read_u32()[0],
        BINType.I64:        lambda bs: bs.read_i64()[0],
        BINType.U64:        lambda bs: bs.read_u64()[0],
        BINType.F32:        lambda bs: bs.read_f32()[0],
        BINType.VEC2:       lambda bs: bs.read_vec2()[0],
        BINType.VEC3:       lambda bs: bs.read_vec3()[0],
        BINType.VEC4:       lambda bs: bs.read_vec4()[0],
        BINType.MTX44:      lambda bs: bs.read_mtx4()[0],
        BINType.RGBA:       lambda bs: bs.read_u8(4),
        BINType.STRING:     lambda bs: bs.read_s_sized16(encoding='utf-8')[0],
        BINType.HASH:       lambda bs: BINReader.read_hash_value(bs),
        BINType.FILE:       lambda bs: WADHasher.hash_to_hex(bs.read_u64()[0]),
        BINType.LIST:       lambda bs: BINReader.read_list_or_list2(bs, BINField(type=BINType.LIST)),
        BINType.LIST2:      lambda bs: BINReader.read_list_or_list2(bs, BINField(type=BINType.LIST2)),
        BINType.POINTER:    lambda bs: BINReader.read_pointer_or_embed(bs, BINField(type=BINType.POINTER)),
        BINType.EMBED:      lambda bs: BINReader.read_pointer_or_embed(bs, BINField(type=BINType.EMBED)),
        BINType.OPTION:     lambda bs: BINReader.read_option(bs, BINField(type=BINType.OPTION)),
        BINType.MAP:        lambda bs: BINReader.read_map(bs, BINField(type=BINType.MAP)),
        BINType.LINK:       lambda bs: BINHasher.hash_to_hex(bs.read_u32()[0]),
        BINType.FLAG:       lambda bs: bs.read_u8()[0],
    }

    @staticmethod
    def read_value(bs, value_type):
        return BINReader.read_value_dict[value_type](bs)

    @staticmethod
    def read_basic(bs, field):
        field.data = BINReader.read_value(bs, field.type)
        return field

    @staticmethod
    def read_list_or_list2(bs, field):
        field.value_type = BINType.fix(bs, bs.read_u8()[0])
        bs.pad(4)  # size
        count, = bs.read_u32()
        field.data = [
            BINReader.read_value(bs, field.value_type)
            for i in range(count)
        ]
        return field
        
    @staticmethod
    def read_pointer_or_embed(bs, field):
        field.hash_type = BINHasher.hash_to_hex(bs.read_u32()[0])
        if field.hash_type != '00000000':
            bs.pad(4)  # size
            count, = bs.read_u16()
            field.data = [
                BINReader.read_field(bs)
                for i in range(count)
            ]
        else:
            field.data = None
        return field
    
    @staticmethod
    def read_option(bs, field):
        field.value_type = BINType.fix(bs, bs.read_u8()[0])
        count, = bs.read_u8()
        field.data = BINReader.read_value(bs, field.value_type) if count != 0 else None
        return field

    @staticmethod
    def read_map(bs, field):
        field.key_type = BINType.fix(bs, bs.read_u8()[0])
        field.value_type = BINType.fix(bs, bs.read_u8()[0])
        bs.pad(4)  # size
        count, = bs.read_u32()
        field.data = {
            BINReader.read_value(bs, field.key_type): BINReader.read_value(bs, field.value_type)
            for i in range(count)
        }
        return field
    
    read_field_dict = {
        field_type:         lambda bs, field: BINReader.read_basic(bs, field) 
        for field_type in read_value_dict
    }
    read_field_dict.update({
        BINType.LIST:       lambda bs, field: BINReader.read_list_or_list2(bs, field),
        BINType.LIST2:      lambda bs, field: BINReader.read_list_or_list2(bs, field),
        BINType.POINTER:    lambda bs, field: BINReader.read_pointer_or_embed(bs, field),
        BINType.EMBED:      lambda bs, field: BINReader.read_pointer_or_embed(bs, field),
        BINType.OPTION:     lambda bs, field: BINReader.read_option(bs, field),
        BINType.MAP:        lambda bs, field: BINReader.read_map(bs, field)
    })

    @staticmethod
    def read_field(bs):
        field = BINField(
            hash=BINHasher.hash_to_hex(bs.read_u32()[0]),
            type=BINType.fix(bs, bs.read_u8()[0])
        )
        return BINReader.read_field_dict[field.type](bs, field)


class BINWriter:
    @staticmethod
    def validate_hash_widths(values, label):
        widths = {
            8 if BINHasher.is_hash(value) and len(value) == 16 else 4
            for value in values
        }
        if len(widths) > 1:
            raise ValueError(f'{label} cannot mix 4-byte and 8-byte Hash values.')

    @staticmethod
    def write_hash_value(bs, value):
        if BINHasher.is_hash(value) and len(value) == 16:
            bs.write_u64(int(value, 16))
            return None, 8
        bs.write_u32(BINHasher.raw_or_hex_to_hash(value))
        return None, 4

    write_value_dict = {
        BINType.NONE:           lambda: (None, 0),
        BINType.BOOL:           lambda bs, value: (bs.write_b(value), 1),
        BINType.I8:             lambda bs, value: (bs.write_i8(value), 1),
        BINType.U8:             lambda bs, value: (bs.write_u8(value), 1),
        BINType.I16:            lambda bs, value: (bs.write_i16(value), 2),
        BINType.U16:            lambda bs, value: (bs.write_u16(value), 2),
        BINType.I32:            lambda bs, value: (bs.write_i32(value), 4),
        BINType.U32:            lambda bs, value: (bs.write_u32(value), 4),
        BINType.I64:            lambda bs, value: (bs.write_i64(value), 8),
        BINType.U64:            lambda bs, value: (bs.write_u64(value), 8),
        BINType.F32:            lambda bs, value: (bs.write_f32(value), 4),
        BINType.VEC2:           lambda bs, value: (bs.write_vec2(value), 8),
        BINType.VEC3:           lambda bs, value: (bs.write_vec3(value), 12),
        BINType.VEC4:           lambda bs, value: (bs.write_vec4(value), 16),
        BINType.MTX44:          lambda bs, value: (bs.write_mtx4(value), 64),
        BINType.RGBA:           lambda bs, value: (bs.write_u8(*value), 4),
        BINType.STRING:         lambda bs, value: (bs.write_s_sized16(value, encoding='utf-8'), len(value.encode('utf-8'))+2),
        BINType.HASH:           lambda bs, value: BINWriter.write_hash_value(bs, value),
        BINType.FILE:           lambda bs, value: (bs.write_u64(WADHasher.raw_or_hex_to_hash(value)), 8),
        BINType.LIST:           lambda bs, value: BINWriter.write_list_or_list2(bs, value),
        BINType.LIST2:          lambda bs, value: BINWriter.write_list_or_list2(bs, value),
        BINType.POINTER:        lambda bs, value: BINWriter.write_pointer_or_embed(bs, value),
        BINType.EMBED:          lambda bs, value: BINWriter.write_pointer_or_embed(bs, value),
        BINType.OPTION:         lambda bs, value: BINWriter.write_option(bs, value),
        BINType.MAP:            lambda bs, value: BINWriter.write_map(bs, value),
        BINType.LINK:           lambda bs, value: (bs.write_u32(BINHasher.raw_or_hex_to_hash(value)), 4),
        BINType.FLAG:           lambda bs, value: (bs.write_u8(value), 1),
    }

    @staticmethod
    def write_value(bs, value, value_type, header_size):
        size = BINWriter.write_value_dict[value_type](bs, value)[1]
        return size+5 if header_size else size
    
    @staticmethod
    def write_basic(bs, field):
        return None, BINWriter.write_value(bs, field.data, field.type, header_size=False)

    @staticmethod
    def write_list_or_list2(bs, field):
        if field.value_type == BINType.HASH:
            BINWriter.validate_hash_widths(field.data, 'A BIN hash container')
        size = 0
        bs.write_u8(field.value_type.value)

        return_offset = bs.tell()
        bs.write_u32(0)  # values size
        size += 1 + 4

        content_size = 4
        bs.write_u32(len(field.data))
        for value in field.data:
            content_size += BINWriter.write_value(bs,
                                                    value, field.value_type, header_size=False)
        bs.size_offsets.append((return_offset, content_size))

        size += content_size
        return None, size

    @staticmethod
    def write_pointer_or_embed(bs, field):
        size = 0
        if field.hash_type == '00000000':
            bs.write_u32(0)
            size += 4
        else:
            bs.write_u32(BINHasher.raw_or_hex_to_hash(field.hash_type))
            size += 4

            return_offset = bs.tell()
            bs.write_u32(0)  # size
            size += 4

            content_size = 2
            bs.write_u16(len(field.data))
            for value in field.data:
                content_size += BINWriter.write_field(
                    bs, value, header_size=True)
            bs.size_offsets.append((return_offset, content_size))

            size += content_size
        return None, size
    
    @staticmethod
    def write_option(bs, field):
        size = 0
        bs.write_u8(field.value_type.value)
        count = 0 if field.data == None else 1
        bs.write_u8(count)
        size += 1 + 1
        if count != 0:
            size += BINWriter.write_value(bs, field.data, field.value_type, header_size=False)
        return None, size
    
    @staticmethod
    def write_map(bs, field):
        if field.key_type == BINType.HASH:
            BINWriter.validate_hash_widths(field.data.keys(), 'BIN map keys')
        if field.value_type == BINType.HASH:
            BINWriter.validate_hash_widths(field.data.values(), 'BIN map values')
        size = 0
        bs.write_u8(
            field.key_type.value,
            field.value_type.value
        )

        return_offset = bs.tell()
        bs.write_u32(0)  # size
        size += 1+1+4

        content_size = 4
        bs.write_u32(len(field.data))
        for key, value in field.data.items():
            content_size += BINWriter.write_value(bs,
                                                    key, field.key_type, header_size=False)
            content_size += BINWriter.write_value(bs,
                                                    value, field.value_type, header_size=False)
        bs.size_offsets.append((return_offset, content_size))

        size += content_size
        return None, size
    
    write_field_dict = {
        field_type:         lambda bs, field: BINWriter.write_basic(bs, field) 
        for field_type in write_value_dict
    }
    write_field_dict.update({
        BINType.LIST:       lambda bs, field: BINWriter.write_list_or_list2(bs, field),
        BINType.LIST2:      lambda bs, field: BINWriter.write_list_or_list2(bs, field),
        BINType.POINTER:    lambda bs, field: BINWriter.write_pointer_or_embed(bs, field),
        BINType.EMBED:      lambda bs, field: BINWriter.write_pointer_or_embed(bs, field),
        BINType.OPTION:     lambda bs, field: BINWriter.write_option(bs, field),
        BINType.MAP:        lambda bs, field: BINWriter.write_map(bs, field)
    })

    @staticmethod
    def write_field(bs, field, header_size):
        bs.write_u32(BINHasher.raw_or_hex_to_hash(field.hash))
        bs.write_u8(field.type.value)
        size = BINWriter.write_field_dict[field.type](bs, field)[1]
        return size+5 if header_size else size


class BINField:
    __slots__ = ('hash', 'type', 'hash_type', 'key_type', 'value_type', 'data')

    def __init__(self, hash=None, type=None, hash_type=None, key_type=None, value_type=None, data=None):
        self.hash = hash
        self.type = type
        self.hash_type = hash_type
        self.key_type = key_type
        self.value_type = value_type
        self.data = data

    def __json__(self):
        dic = {key: getattr(self, key) for key in self.__slots__}
        if self.type == BINType.LIST or self.type == BINType.LIST2:
            dic.pop('key_type')
            dic.pop('hash_type')
        elif self.type == BINType.POINTER or self.type == BINType.EMBED:
            dic.pop('key_type')
            dic.pop('value_type')
        elif self.type == BINType.MAP:
            dic.pop('hash_type')
        else:
            dic.pop('key_type')
            dic.pop('hash_type')
            dic.pop('value_type')
        return dic
    
    def get_items(self, compare_func):
        res = []
        for item in self.data:
            if compare_func(item):
                res.append(item)
        return res
    

class BINPatch:
    __slots__ = ('hash', 'path', 'type', 'data')

    def __init__(self, hash=None, path=None, type=None, data=None):
        self.hash = hash
        self.path = path
        self.type = type
        self.data = data

    def __json__(self):
        return {key: getattr(self, key) for key in self.__slots__}


class BINEntry:
    __slots__ = ('hash', 'type', 'data')

    def __init__(self, hash=None, type=None, data=None):
        self.hash = hash
        self.type = type
        self.data = data

    def __json__(self):
        return {key: getattr(self, key) for key in self.__slots__}

    def get_items(self, compare_func):
        res = []
        for item in self.data:
            if compare_func(item):
                res.append(item)
        return res

class BIN:
    __slots__ = (
        'signature', 'version', 'is_patch',
        'links', 'entries', 'patches'
    )

    def __init__(self, signature=None, version=None, is_patch=False, links=None, entries=None, patches=None):
        self.signature = signature
        self.version = version
        self.is_patch = is_patch
        self.links = links
        self.entries = entries
        self.patches = patches

    def __json__(self):
        return {key: getattr(self, key) for key in self.__slots__}

    def read(self, path, raw=False, skip_ambiguous_entries=False,
             fast_hash_width=False):
        with BytesStream.reader(path, raw) as bs:
            # header
            self.signature, = bs.read_s(4, encoding='utf-8')
            if self.signature not in ('PROP', 'PTCH'):
                raise Exception(
                    f'pyRitoFile: Error: Read BIN {path}: Wrong file signature: {self.signature}')
            if self.signature == 'PTCH':
                self.is_patch = True
                bs.pad(8)  # patch header
                magic, = bs.read_s(4, encoding='utf-8')
                if magic != 'PROP':
                    raise Exception(
                        f'pyRitoFile: Error: Read BIN {path}: Missing PROP after PTCH signature.')
            self.version, = bs.read_u32()
            if self.version not in (1, 2, 3):
                raise Exception(
                    f'pyRitoFile: Error: Read BIN {path}: Unsupported file version: {self.version}')
            # links
            if self.version >= 2:
                link_count, = bs.read_u32()
                self.links = [bs.read_s_sized16(encoding='utf-8')[0] for _ in range(link_count)]
            # entry_types + entries
            entry_count, = bs.read_u32()
            entry_types = bs.read_u32(entry_count)
            entry_offset = bs.tell()

            def parse_object(entry, object_body, wide_offsets, legacy):
                # The object body has already been read from the source stream.
                # Parse that in-memory view directly instead of seeking back into
                # the file and reading the same bytes a second time.
                with BytesStream.reader(object_body, raw=True) as object_bs:
                    object_bs.legacy_read = legacy
                    object_bs.wide_hash_offsets = {
                        offset - 4 for offset in wide_offsets
                    }
                    object_bs.hash_value_seen = False
                    entry.hash = BINHasher.hash_to_hex(
                        object_bs.read_u32()[0]
                    )
                    field_count, = object_bs.read_u16()
                    entry.data = [
                        BINReader.read_field(object_bs)
                        for _ in range(field_count)
                    ]
                    if object_bs.tell() != len(object_body):
                        raise ValueError(
                            'BIN object parser did not consume its declared size.'
                        )
                    return object_bs.hash_value_seen

            def read_entries(legacy, recover_errors=False):
                bs.seek(entry_offset)
                bs.legacy_read = legacy
                self.entries = [BINEntry() for _ in range(entry_count)]
                for entry_id, entry in enumerate(self.entries):
                    entry.type = BINHasher.hash_to_hex(entry_types[entry_id])
                    object_size, = bs.read_u32()
                    record_start = bs.tell() - 4
                    record_end = record_start + 4 + object_size
                    object_body = bs.read_view(object_size)
                    if len(object_body) != object_size:
                        raise ValueError('Truncated BIN object record.')

                    def skip_entry():
                        # A declared object boundary lets extraction continue
                        # without trusting the malformed property's contents.
                        entry.hash = (
                            BINHasher.hash_to_hex(int.from_bytes(object_body[:4], 'little'))
                            if len(object_body) >= 4 else None
                        )
                        entry.data = []
                        bs.wide_hash_offsets = set()
                        bs.seek(record_end)

                    try:
                        if object_size < 6:
                            raise ValueError('BIN object is smaller than its header.')

                        if legacy:
                            parse_object(entry, object_body, (), True)
                        elif fast_hash_width:
                            # Most objects have no variable-width HASH values.
                            # Parse narrow first, then infer widths only when a
                            # HASH value is present or the narrow parse fails.
                            try:
                                hash_value_seen = parse_object(
                                    entry, object_body, (), False
                                )
                            except Exception:
                                wide_offsets = resolve_object_body_hash_widths(
                                    object_body
                                )
                                parse_object(
                                    entry, object_body, wide_offsets, False
                                )
                            else:
                                if hash_value_seen:
                                    wide_offsets = resolve_object_body_hash_widths(
                                        object_body
                                    )
                                    if wide_offsets:
                                        parse_object(
                                            entry, object_body, wide_offsets, False
                                        )
                        else:
                            wide_offsets = resolve_object_body_hash_widths(
                                object_body
                            )
                            parse_object(
                                entry, object_body, wide_offsets, False
                            )
                    except AmbiguousHashWidthError:
                        if not skip_ambiguous_entries:
                            raise
                        skip_entry()
                    except Exception:
                        if not recover_errors:
                            raise
                        skip_entry()

            try:
                read_entries(False)
            except AmbiguousHashWidthError:
                # Never reinterpret an ambiguous current-format object as legacy.
                if not skip_ambiguous_entries:
                    raise
                read_entries(False, recover_errors=True)
            except ValueError:
                # The legacy property-kind numbering predates WadChunkLink and
                # cannot contain 8-byte Hash values. Try it before salvage.
                try:
                    read_entries(True)
                except Exception:
                    if not skip_ambiguous_entries:
                        raise
                    read_entries(True, recover_errors=True)
            except Exception:
                if not skip_ambiguous_entries:
                    raise
                read_entries(False, recover_errors=True)

            # Patch records are not needed by hash harvesting. Preserve strict
            # behavior for normal callers, but do not let one malformed patch
            # discard otherwise recoverable entry hashes.
            if self.is_patch and self.version >= 3:
                try:
                    patch_count, = bs.read_u32()
                    self.patches = [BINPatch() for i in range(patch_count)]
                    for patch in self.patches:
                        patch.hash = BINHasher.hash_to_hex(bs.read_u32()[0])
                        patch_size, = bs.read_u32()
                        payload_start = bs.tell()
                        payload_end = payload_start + patch_size
                        if payload_end > bs.end():
                            raise ValueError('Truncated PTCH record.')
                        patch.type = BINType.fix(bs, bs.read_u8()[0])
                        patch.path, = bs.read_s_sized16(encoding='utf-8')
                        value_start = bs.tell()
                        value_size = payload_end - value_start
                        if value_size < 0:
                            raise ValueError('Invalid PTCH record size.')
                        value_bytes = bs.read(value_size)
                        if bs.legacy_read:
                            wide_offsets = set()
                        else:
                            wide_offsets = resolve_value_hash_widths(
                                value_bytes, patch.type.value
                            )
                        bs.wide_hash_offsets = {
                            value_start + offset for offset in wide_offsets
                        }
                        bs.seek(value_start)
                        patch.data = BINReader.read_value(bs, patch.type)
                        if bs.tell() != payload_end:
                            raise ValueError(
                                'PTCH value parser did not consume its declared size.'
                            )
                except Exception:
                    if not skip_ambiguous_entries:
                        raise
                    self.patches = []

            return self

    def read_scan_metadata(self, path, raw=False, skip_ambiguous_entries=True):
        """Read only the information required by Bumpath's skin-selection scan.

        Unlike read(), this avoids allocating BINEntry/BINField objects and
        nested Python containers for values that Bumpath never displays. The
        regular reader remains the fallback for unusual or malformed records.
        """
        if not raw:
            # One sequential read is substantially cheaper than issuing a
            # separate filesystem read for every object in a large BIN.
            with open(path, 'rb') as source:
                return self.read_scan_metadata(
                    source.read(),
                    raw=True,
                    skip_ambiguous_entries=skip_ambiguous_entries,
                )
        def candidate_path(value):
            if not isinstance(value, str):
                return False
            normalized = value.replace('\\', '/').lower()
            return 'assets/' in normalized or 'data/' in normalized

        fixed_widths = {
            BINType.NONE: 0,
            BINType.BOOL: 1,
            BINType.I8: 1,
            BINType.U8: 1,
            BINType.I16: 2,
            BINType.U16: 2,
            BINType.I32: 4,
            BINType.U32: 4,
            BINType.I64: 8,
            BINType.U64: 8,
            BINType.F32: 4,
            BINType.VEC2: 8,
            BINType.VEC3: 12,
            BINType.VEC4: 16,
            BINType.MTX44: 64,
            BINType.RGBA: 4,
            BINType.FLAG: 1,
        }

        def scan_value(stream, value_type, output, depth=0):
            if depth >= 64:
                raise ValueError('Bumpath metadata scan exceeded maximum BIN nesting depth.')

            if value_type == BINType.STRING:
                value, = stream.read_s_sized16(encoding='utf-8')
                if candidate_path(value):
                    output.append((value, value_type))
                return

            if value_type == BINType.HASH:
                output.append((BINReader.read_hash_value(stream), value_type))
                return

            if value_type == BINType.FILE:
                output.append((
                    WADHasher.hash_to_hex(stream.read_u64()[0]),
                    value_type,
                ))
                return

            if value_type == BINType.LINK:
                output.append((
                    BINHasher.hash_to_hex(stream.read_u32()[0]),
                    value_type,
                ))
                return

            if value_type in (BINType.LIST, BINType.LIST2):
                item_type = BINType.fix(stream, stream.read_u8()[0])
                stream.pad(4)
                count, = stream.read_u32()
                for _ in range(count):
                    scan_value(stream, item_type, output, depth + 1)
                return

            if value_type in (BINType.POINTER, BINType.EMBED):
                class_hash = BINHasher.hash_to_hex(stream.read_u32()[0])
                if class_hash != '00000000':
                    stream.pad(4)
                    count, = stream.read_u16()
                    for _ in range(count):
                        scan_field(stream, output, depth + 1)
                return

            if value_type == BINType.OPTION:
                item_type = BINType.fix(stream, stream.read_u8()[0])
                present, = stream.read_u8()
                if present:
                    scan_value(stream, item_type, output, depth + 1)
                return

            if value_type == BINType.MAP:
                key_type = BINType.fix(stream, stream.read_u8()[0])
                value_type = BINType.fix(stream, stream.read_u8()[0])
                stream.pad(4)
                count, = stream.read_u32()
                for _ in range(count):
                    scan_value(stream, key_type, output, depth + 1)
                    scan_value(stream, value_type, output, depth + 1)
                return

            width = fixed_widths.get(value_type)
            if width is None:
                raise ValueError(f'Unsupported BIN value type in metadata scan: {value_type}')
            if width:
                stream.pad(width)

        def scan_field(stream, output, depth=0):
            stream.read_u32()  # field hash; not needed for Bumpath display
            field_type = BINType.fix(stream, stream.read_u8()[0])
            scan_value(stream, field_type, output, depth)

        with BytesStream.reader(path, raw) as stream:
            signature, = stream.read_s(4, encoding='utf-8')
            if signature not in ('PROP', 'PTCH'):
                raise ValueError(f'Wrong BIN signature: {signature}')
            if signature == 'PTCH':
                stream.pad(8)
                magic, = stream.read_s(4, encoding='utf-8')
                if magic != 'PROP':
                    raise ValueError('Missing PROP after PTCH signature.')

            version, = stream.read_u32()
            if version not in (1, 2, 3):
                raise ValueError(f'Unsupported BIN version: {version}')

            links = []
            if version >= 2:
                link_count, = stream.read_u32()
                links = [
                    stream.read_s_sized16(encoding='utf-8')[0]
                    for _ in range(link_count)
                ]

            entry_count, = stream.read_u32()
            # Entry type hashes are irrelevant to the reference tree; skip
            # their contiguous table instead of allocating a large tuple.
            stream.pad(entry_count * 4)
            entries = []

            def parse_body(body, legacy, wide_offsets=()):
                with BytesStream.reader(body, raw=True) as object_stream:
                    object_stream.legacy_read = legacy
                    object_stream.wide_hash_offsets = {
                        offset - 4 for offset in wide_offsets
                    }
                    object_stream.hash_value_seen = False
                    entry_hash = BINHasher.hash_to_hex(
                        object_stream.read_u32()[0]
                    )
                    field_count, = object_stream.read_u16()
                    values = []
                    for _ in range(field_count):
                        scan_field(object_stream, values)
                    if object_stream.tell() != len(body):
                        raise ValueError(
                            'BIN object parser did not consume its declared size.'
                        )
                    return entry_hash, values, object_stream.hash_value_seen

            for entry_id in range(entry_count):
                object_size, = stream.read_u32()
                body = stream.read_view(object_size)
                if len(body) != object_size:
                    raise ValueError('Truncated BIN object record.')

                parsed = None
                try:
                    parsed = parse_body(body, False)
                except Exception:
                    try:
                        wide_offsets = resolve_object_body_hash_widths(body)
                        parsed = parse_body(body, False, wide_offsets)
                    except AmbiguousHashWidthError:
                        if not skip_ambiguous_entries:
                            raise
                    except Exception:
                        try:
                            parsed = parse_body(body, True)
                        except Exception:
                            if not skip_ambiguous_entries:
                                raise
                else:
                    if parsed[2]:
                        try:
                            wide_offsets = resolve_object_body_hash_widths(body)
                            if wide_offsets:
                                parsed = parse_body(body, False, wide_offsets)
                        except AmbiguousHashWidthError:
                            if not skip_ambiguous_entries:
                                raise
                            parsed = None

                if parsed is None:
                    entry_hash = (
                        BINHasher.hash_to_hex(
                            int.from_bytes(body[:4], 'little')
                        ) if len(body) >= 4 else None
                    )
                    entries.append({
                        'hash': entry_hash,
                        'values': [],
                    })
                else:
                    entries.append({
                        'hash': parsed[0],
                        'values': parsed[1],
                    })

            patch_values = []
            if signature == 'PTCH' and version >= 3:
                try:
                    patch_count, = stream.read_u32()
                    for _ in range(patch_count):
                        stream.read_u32()  # patch hash
                        patch_size, = stream.read_u32()
                        patch_body = stream.read_view(patch_size)
                        if len(patch_body) != patch_size:
                            raise ValueError('Truncated PTCH record.')

                        with BytesStream.reader(patch_body, raw=True) as patch_stream:
                            patch_stream.legacy_read = False
                            patch_type = BINType.fix(
                                patch_stream, patch_stream.read_u8()[0]
                            )
                            patch_stream.read_s_sized16(encoding='utf-8')
                            value_body = patch_stream.read_view(
                                len(patch_body) - patch_stream.tell()
                            )
                            wide_offsets = resolve_value_hash_widths(
                                value_body, patch_type.value
                            )
                            with BytesStream.reader(value_body, raw=True) as value_stream:
                                value_stream.legacy_read = False
                                value_stream.wide_hash_offsets = set(wide_offsets)
                                scan_value(value_stream, patch_type, patch_values)
                                if value_stream.tell() != len(value_body):
                                    raise ValueError(
                                        'PTCH value parser did not consume its declared size.'
                                    )
                except Exception:
                    if not skip_ambiguous_entries:
                        raise
                    patch_values = []

            return {
                'links': links,
                'entries': entries,
                'patch_values': patch_values,
            }

    def write(self, path, raw=False):
        with BytesStream.writer(path, raw) as bs:
            # header
            if self.is_patch:
                bs.write_s('PTCH', encoding='utf-8')
                bs.write_u32(1, 0)  # patch header
            bs.write_s('PROP', encoding='utf-8')
            bs.write_u32(3)  # version
            # links
            bs.write_u32(len(self.links))
            for link in self.links:
                bs.write_s_sized16(link, encoding='utf-8')
            # entry_types + entries
            bs.write_u32(len(self.entries))
            for entry in self.entries:
                bs.write_u32(BINHasher.raw_or_hex_to_hash(entry.type))
            bs.size_offsets = []  # this help to write sizes
            for entry in self.entries:
                return_offset = bs.tell()

                bs.write_u32(0)  # size
                entry_size = 4+2

                bs.write_u32(BINHasher.raw_or_hex_to_hash(entry.hash))
                bs.write_u16(len(entry.data))
                for field in entry.data:
                    entry_size += BINWriter.write_field(
                        bs, field, header_size=True)
                bs.size_offsets.append((return_offset, entry_size))
            # patches
            if self.is_patch:
                bs.write_u32(len(self.patches))
                for patch in self.patches:
                    bs.write_u32(BINHasher.raw_or_hex_to_hash(patch.hash))

                    return_offset = bs.tell()
                    bs.write_u32(0)  # size
                    patch_size = 1 + 2 + len(patch.path.encode('utf-8'))

                    bs.write_u8(patch.type.value)
                    bs.write_s_sized16(patch.path, encoding='utf-8')
                    patch_size += BINWriter.write_value(
                        bs, patch.data, patch.type, header_size=False)
                    bs.size_offsets.append(
                        (return_offset, patch_size))
            # jump around and write size
            for offset, size in bs.size_offsets:
                bs.seek(offset)
                bs.write_u32(size)
            return bs.raw() if raw else None

    def un_hash(self, hashtables=None):
        if hashtables == None:
            return
        for entry in self.entries:
            entry.hash = BINHasher.hex_to_raw(hashtables, entry.hash)
            entry.type = BINHasher.hex_to_raw(hashtables, entry.type)
            for field in entry.data:
                BINHasher.un_hash_field(hashtables, field)
        if self.is_patch:
            for patch in self.patches:
                BINHasher.un_hash_patch(hashtables, patch)

    def get_items(self, compare_func):
        res = []
        for item in self.entries:
            if compare_func(item):
                res.append(item)
        return res
    