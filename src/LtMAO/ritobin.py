from LtMAO import lepath, pyRitoFile


def f32_str(num):
    """Return the shortest round-trip-safe f32 as ordinary decimal notation.

    Find the shortest significant-digit representation that converts back to
    the same IEEE-754 binary32 value. Then expand any exponent with Decimal so
    the emitted Ritobin text uses ordinary decimal notation (for example,
    1.2e+02 becomes 120). This keeps the original Writer's compact formatting
    without rounding values to four decimal places or emitting scientific
    notation that the older LtMAO parser may not accept consistently.
    """
    import math
    import struct
    from decimal import Decimal

    value = float(num)
    if math.isnan(value):
        return 'nan'
    if math.isinf(value):
        return '-inf' if value < 0 else 'inf'

    target = struct.pack('<f', value)
    for precision in range(1, 10):
        candidate = format(value, f'.{precision}g')
        try:
            if struct.pack('<f', float(candidate)) == target:
                decimal_text = format(Decimal(candidate), 'f')
                if '.' in decimal_text:
                    decimal_text = decimal_text.rstrip('0').rstrip('.')
                return decimal_text
        except (OverflowError, ValueError):
            continue

    # Nine significant decimal digits are sufficient to round-trip any f32.
    decimal_text = format(Decimal(format(value, '.9g')), 'f')
    if '.' in decimal_text:
        decimal_text = decimal_text.rstrip('0').rstrip('.')
    return decimal_text

def make_escapes(text):
    """Escape a BIN string for Ritobin text, matching Moonshadow's writer."""
    escape_chars = {
        '\\': '\\\\',
        '\n': '\\n',
        '\t': '\\t',
        '\r': '\\r',
        '\a': '\\a',
        '\b': '\\b',
        '\f': '\\f',
        "'": "\\'",
        '"': '\\"',
    }
    escaped = []
    for char in text:
        if char in escape_chars:
            escaped.append(escape_chars[char])
        elif ord(char) < 0x20:
            escaped.append(f'\\x{ord(char):02x}')
        else:
            escaped.append(char)
    return ''.join(escaped)


def add_indent(indent):
    return indent * 4 * ' '

def _hash_widths(value):
    if isinstance(value, str) and pyRitoFile.bin.BINHasher.is_hash(value):
        return {8 if len(value) == 16 else 4}
    if isinstance(value, dict):
        widths = set()
        for key, item in value.items():
            widths.update(_hash_widths(key))
            widths.update(_hash_widths(item))
        return widths
    if isinstance(value, (list, tuple)):
        widths = set()
        for item in value:
            widths.update(_hash_widths(item))
        return widths
    return set()


def clean_type(bin_type, value=None):
    if bin_type == pyRitoFile.bin.BINType.HASH:
        widths = _hash_widths(value)
        if len(widths) > 1:
            raise ValueError('Ritobin cannot represent mixed Hash widths in one container/map side.')
        if widths == {8}:
            return 'hash[u64]'
    return bin_type.name.lower()

def hash_or_raw(name, quote=True):
    if pyRitoFile.bin.BINHasher.is_hash(name):
        return f'0x{name.lower()}'
    return f'"{make_escapes(str(name))}"' if quote else name


class Writer:  
    def __init__(self, bin):
        self.bin = bin

    def write_header(self, indent):
        text = f'{add_indent(indent)}#{self.bin.signature}_text\n'
        text += f'{add_indent(indent)}type: string = "{self.bin.signature}"\n'
        text += f'{add_indent(indent)}version: u32 = {self.bin.version}\n'
        return text
    
    def write_links(self, indent):
        text = f'{add_indent(indent)}linked: list[string] = {{'
        if len(self.bin.links) > 0:
            text += '\n'
            for link in self.bin.links:
                text += f'{add_indent(indent+1)}"{make_escapes(link)}"\n'
            text += f'{add_indent(indent)}}}\n'
        else:
            text += '}\n'
        return text
    
    def write_value(self, value, value_type, indent, inline=True):
        # complex
        if value_type in (pyRitoFile.bin.BINType.LIST, pyRitoFile.bin.BINType.LIST2):
            text = ''
            for v in value.data:
                text += self.write_value(v, value_type, indent, inline=False)
            return text
        elif value_type in (pyRitoFile.bin.BINType.EMBED, pyRitoFile.bin.BINType.POINTER):
            if value.hash_type == '00000000':
                text = f'{add_indent(0 if inline else indent)}0x0 {{}}'
            else:
                text = f'{add_indent(0 if inline else indent)}{hash_or_raw(value.hash_type, quote=False)} {{'
                if value.data != None and len(value.data) > 0:
                    text += '\n'
                    for f in value.data:
                        text += self.write_field(f, indent+1)
                    text += f'{add_indent(indent)}}}'
                else:
                    text += '}'
            return text
        # basic
        elif value_type == pyRitoFile.bin.BINType.STRING:
            return f'{add_indent(0 if inline else indent)}"{make_escapes(value)}"'
        elif value_type in (pyRitoFile.bin.BINType.HASH, pyRitoFile.bin.BINType.LINK, pyRitoFile.bin.BINType.FILE):
            return f'{add_indent(0 if inline else indent)}{hash_or_raw(value)}'
        elif value_type == pyRitoFile.bin.BINType.BOOL:
            return f'{add_indent(0 if inline else indent)}{value}'.lower()
        elif value_type == pyRitoFile.bin.BINType.FLAG:
            return f'{add_indent(0 if inline else indent)}{value != 0}'.lower()
        elif value_type == pyRitoFile.bin.BINType.F32:
            return f'{add_indent(0 if inline else indent)}{f32_str(value)}'
        elif value_type in (pyRitoFile.bin.BINType.VEC2, pyRitoFile.bin.BINType.VEC3, pyRitoFile.bin.BINType.VEC4, pyRitoFile.bin.BINType.RGBA):
            values = ', '.join(f'{f32_str(v)}' for v in value)
            return f'{add_indent(0 if inline else indent)}{{ {values} }}'
        elif value_type in (pyRitoFile.bin.BINType.I8, pyRitoFile.bin.BINType.U8,pyRitoFile.bin.BINType.I16,pyRitoFile.bin.BINType.U16,pyRitoFile.bin.BINType.I32,pyRitoFile.bin.BINType.U32,pyRitoFile.bin.BINType.I64,pyRitoFile.bin.BINType.U64):
            return f'{add_indent(0 if inline else indent)}{value}'
        else:
            print(value_type + ' is not sp yet')
    
    def write_list_or_list2(self, field, indent):
        text = f'{add_indent(indent)}{hash_or_raw(field.hash, quote=False)}: {clean_type(field.type)}[{clean_type(field.value_type, field.data)}] = {{'
        if len(field.data) > 0:
            text += '\n'
            for value in field.data:
                text += f'{self.write_value(value, field.value_type, indent+1, inline=False)}\n'
            text += f'{add_indent(indent)}}}\n'
        else:
            text += '}\n'
        return text
    
    def write_pointer_or_embed(self, field, indent):
        if field.hash_type == '00000000':
            text = f'{add_indent(indent)}{hash_or_raw(field.hash, quote=False)}: {clean_type(field.type)} = 0x0 {{}}\n'
        else:
            text = f'{add_indent(indent)}{hash_or_raw(field.hash, quote=False)}: {clean_type(field.type)} = {hash_or_raw(field.hash_type, quote=False)} {{'
            if field.data != None and len(field.data) > 0:
                text += '\n'
                for field in field.data:
                    text += self.write_field(field, indent+1)
                text += f'{add_indent(indent)}}}\n'
            else:
                text += '}\n'
        return text

    def write_option(self, field, indent):
        text = f'{add_indent(indent)}{hash_or_raw(field.hash, quote=False)}: {clean_type(field.type)}[{clean_type(field.value_type, field.data)}] = {{'
        if field.data != None:
            text += '\n'
            text += f'{self.write_value(field.data, field.value_type, indent+1, inline=False)}\n'
            text += f'{add_indent(indent)}}}\n'
        else:
            text += '}\n'
        return text

    def write_map(self, field, indent):
        text = f'{add_indent(indent)}{hash_or_raw(field.hash, quote=False)}: {clean_type(field.type)}[{clean_type(field.key_type, list(field.data.keys()))},{clean_type(field.value_type, list(field.data.values()))}] = {{'
        if len(field.data) > 0:
            text += '\n'
            for key, value in field.data.items():
                text += f'{self.write_value(key, field.key_type, indent+1, inline=False)} = {self.write_value(value, field.value_type, indent+1, inline=True)}\n'
            text += f'{add_indent(indent)}}}\n'
        else:
            text += '}\n'
        return text

    def write_matrix(self, field, indent):
        matrix = field.data
        text = f'{add_indent(indent)}{hash_or_raw(field.hash, quote=False)}: {clean_type(field.type)} = {{\n'
        text += f'{add_indent(indent+1)}{f32_str(matrix.a)}, {f32_str(matrix.b)}, {f32_str(matrix.c)}, {f32_str(matrix.d)}\n'
        text += f'{add_indent(indent+1)}{f32_str(matrix.e)}, {f32_str(matrix.f)}, {f32_str(matrix.g)}, {f32_str(matrix.h)}\n'
        text += f'{add_indent(indent+1)}{f32_str(matrix.i)}, {f32_str(matrix.j)}, {f32_str(matrix.k)}, {f32_str(matrix.l)}\n'
        text += f'{add_indent(indent+1)}{f32_str(matrix.m)}, {f32_str(matrix.n)}, {f32_str(matrix.o)}, {f32_str(matrix.p)}\n'
        text += f'{add_indent(indent)}}}\n'
        return text
    
    def write_field(self, field, indent):
        if field.type in (pyRitoFile.bin.BINType.LIST, pyRitoFile.bin.BINType.LIST2):
            text = self.write_list_or_list2(field, indent)
        elif field.type in (pyRitoFile.bin.BINType.POINTER, pyRitoFile.bin.BINType.EMBED):
            text = self.write_pointer_or_embed(field, indent)
        elif field.type == pyRitoFile.bin.BINType.OPTION:
            text = self.write_option(field, indent)
        elif field.type == pyRitoFile.bin.BINType.MAP:
            text = self.write_map(field, indent)
        elif field.type == pyRitoFile.bin.BINType.MTX44:
            text = self.write_matrix(field, indent)
        else:
            text = f'{add_indent(indent)}{hash_or_raw(field.hash, quote=False)}: {clean_type(field.type, field.data)} = {self.write_value(field.data, field.type, indent)}\n'
        return text
    
    def write_entry(self, entry, indent):
        text = f'{add_indent(indent)}{hash_or_raw(entry.hash)} = {hash_or_raw(entry.type, quote=False)} {{'
        if len(entry.data) > 0:
            text += '\n'
            for field in entry.data:
                text += self.write_field(field, indent+1)
            text += f'{add_indent(indent)}}}\n'
        else:
            text += '}\n'
        return text

    def write_entries(self, indent):
        text = f'{add_indent(indent)}entries: map[hash,embed] = {{'
        if len(self.bin.entries) > 0:
            text += '\n'
            for entry in self.bin.entries:
                text += self.write_entry(entry, indent+1)
            text += f'{add_indent(indent)}}}\n'
        else:
            text += '}\n'
        return text
    
    def write_patches(self, indent):
        text = f'{add_indent(indent)}patches: map[hash,embed] = {{'
        if len(self.bin.patches) > 0:
            text += '\n'
            for entry in self.bin.patches:
                text += self.write_patch(entry, indent+1)
            text += f'{add_indent(indent)}}}\n'
        else:
            text += '}\n'
        return text
    
    def write_patch(self, patch, indent):
        text = f'{add_indent(indent)}{hash_or_raw(patch.hash)} = patch {{\n'
        text += f'{add_indent(indent+1)}path: string = "{make_escapes(patch.path)}"\n'
        text += f'{add_indent(indent+1)}value: '
        if patch.type in (pyRitoFile.bin.BINType.LIST, pyRitoFile.bin.BINType.LIST2):
            field = patch.data
            text += f'{add_indent(0)}{clean_type(field.type)}[{clean_type(field.value_type, field.data)}] = {{'
            if len(field.data) > 0:
                text += '\n'
                for value in field.data:
                    text += f'{self.write_value(value, field.value_type, indent+2, inline=False)}\n'
                text += f'{add_indent(indent+1)}}}\n'
            else:
                text += '}\n'
        elif patch.type == pyRitoFile.bin.BINType.OPTION:
            field = patch.data
            text += f'{add_indent(0)}option[{clean_type(field.value_type, field.data)}] = {{'
            if field.data is not None:
                text += '\n'
                text += f'{self.write_value(field.data, field.value_type, indent+2, inline=False)}\n'
                text += f'{add_indent(indent+1)}}}\n'
            else:
                text += '}\n'
        elif patch.type == pyRitoFile.bin.BINType.MAP:
            field = patch.data
            key_type = clean_type(field.key_type, list(field.data.keys()))
            value_type = clean_type(field.value_type, list(field.data.values()))
            text += f'{add_indent(0)}map[{key_type},{value_type}] = {{'
            if field.data:
                text += '\n'
                for key, value in field.data.items():
                    text += f'{self.write_value(key, field.key_type, indent+2, inline=False)} = {self.write_value(value, field.value_type, indent+2, inline=True)}\n'
                text += f'{add_indent(indent+1)}}}\n'
            else:
                text += '}\n'
        elif patch.type in (pyRitoFile.bin.BINType.POINTER, pyRitoFile.bin.BINType.EMBED):
            field = patch.data
            if field.hash_type == '00000000':
                text += f'{add_indent(0)}{clean_type(patch.type)} = 0x0 {{}}\n'
            else:
                text += f'{add_indent(0)}{clean_type(patch.type)} = {hash_or_raw(field.hash_type, quote=False)} {{'
                if field.data != None and len(field.data) > 0:
                    text += '\n'
                    for f in field.data:
                        text += self.write_field(f, indent+2)
                    text += f'{add_indent(indent+1)}}}\n'
                else:
                    text += '}\n'
        elif patch.type == pyRitoFile.bin.BINType.MTX44:
            matrix = patch.data
            text += f'{add_indent(0)}{clean_type(patch.type)} = {{\n'
            text += f'{add_indent(indent+2)}{f32_str(matrix.a)}, {f32_str(matrix.b)}, {f32_str(matrix.c)}, {f32_str(matrix.d)}\n'
            text += f'{add_indent(indent+2)}{f32_str(matrix.e)}, {f32_str(matrix.f)}, {f32_str(matrix.g)}, {f32_str(matrix.h)}\n'
            text += f'{add_indent(indent+2)}{f32_str(matrix.i)}, {f32_str(matrix.j)}, {f32_str(matrix.k)}, {f32_str(matrix.l)}\n'
            text += f'{add_indent(indent+2)}{f32_str(matrix.m)}, {f32_str(matrix.n)}, {f32_str(matrix.o)}, {f32_str(matrix.p)}\n'
            text += f'{add_indent(indent+1)}}}\n'
        else:
            text += f'{clean_type(patch.type, patch.data)} = {self.write_value(patch.data, patch.type, indent)}\n'
        text += f'{add_indent(indent)}}}\n'
        return text

    def write_bin(self, indent):
        text = self.write_header(indent)
        text += self.write_links(indent)
        text += self.write_entries(indent)
        if self.bin.is_patch:
            text += self.write_patches(indent)
        return text


def bin_to_text(bin_path, text_path=None, hashtables=None):
    if text_path == None:
        text_path = lepath.ext(bin_path, '.bin', '.py')
    bin = pyRitoFile.bin.BIN().read(bin_path)
    if hashtables != None:
        bin.un_hash(hashtables)
    with open(text_path, 'w', encoding='utf-8', newline='\n') as ss:
        ss.write(Writer(bin).write_bin(0))