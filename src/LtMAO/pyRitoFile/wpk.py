from .stream import BytesStream


class WPKWem:
    __slots__ = (
        'id', 'offset', 'size'
    )

    def __init__(self, id=None, offset=None, size=None):
        self.id = id
        self.offset = offset
        self.size = size

    def __json__(self):
        return {key: getattr(self, key) for key in self.__slots__}
    

class WPK:
    __slots__ = ('signature', 'version', 'wems')

    def __init__(self, signature=None, version=None, wems=None):
        self.signature = signature
        self.version = version
        self.wems = wems

    def __json__(self):
        return {key: getattr(self, key) for key in self.__slots__}

    def read(self, path, raw=False):
        with BytesStream.reader(path, raw) as bs:
            self.signature, = bs.read_s(4)
            if self.signature != 'r3d2':
                raise Exception(
                    f'pyRitoFile: Error: Read WPK {path}: Wrong signature file: {hex(self.signature)}')
            self.version, = bs.read_u32()
            # read wems offset in wpk
            wem_count, = bs.read_u32()
            wem_offsets = bs.read_u32(wem_count)
            # A zero table entry represents an unused WEM slot. Filter in one
            # pass so adjacent empty slots cannot be skipped by list mutation.
            self.wems = [
                WPKWem(offset=offset)
                for offset in wem_offsets
                if offset != 0
            ]

            # Resolve each metadata record and replace its table offset with
            # the absolute WEM data offset used by bnk_tool.
            for wem in self.wems:
                bs.seek(wem.offset)
                wem.offset, wem.size = bs.read_u32(2)
                wem.id, = bs.read_c_sep_0(bs.read_u32()[0])
                wem.id = int(wem.id.replace('.wem', ''))
            
            return self

    def write(self, path, wem_datas, raw=False):
        if len(self.wems) != len(wem_datas):
            raise ValueError(
                f'pyRitoFile: Error: Write WPK {path}: '
                f'{len(self.wems)} WEM entries but {len(wem_datas)} payloads.'
            )

        with BytesStream.writer(path, raw) as bs:
            # Header: preserve metadata from an imported WPK. New WPKs use
            # the format's existing defaults.
            bs.write_s(self.signature or 'r3d2')
            bs.write_u32(self.version if self.version is not None else 1)

            wem_count = len(self.wems)
            bs.write_u32(wem_count)

            # Reserve the metadata-record offset table.
            bs.pad(wem_count * 4)

            wem_offsets = []
            wem_data_offsets = []

            # WPK metadata records are individually aligned to 8 bytes.
            # Each record stores an absolute data offset, size, and UTF-16LE
            # style ASCII WEM filename.
            for wem, wem_data in zip(self.wems, wem_datas):
                bs.pad((-bs.tell()) % 8)
                wem_offsets.append(bs.tell())

                wem.size = len(wem_data)
                wem_data_offsets.append(bs.tell())
                bs.pad(4)  # Absolute WEM data offset; filled after metadata.

                bs.write_u32(wem.size)
                wem_id = str(wem.id) + '.wem'
                bs.write_u32(len(wem_id))
                bs.write_c_sep_0(wem_id)

                # The next metadata record (or the data section) starts on
                # an 8-byte boundary.
                bs.pad((-bs.tell()) % 8)

            # WEM payloads also start on 8-byte boundaries. Padding belongs
            # between payloads, never after the final payload.
            for index, (wem, wem_data) in enumerate(zip(self.wems, wem_datas)):
                if index:
                    bs.pad((-bs.tell()) % 8)

                data_offset = bs.tell()
                bs.seek(wem_data_offsets[index])
                bs.write_u32(data_offset)
                bs.seek(data_offset)
                bs.write(wem_data)

                wem.offset = data_offset
                wem.size = len(wem_data)

            # Fill the table with offsets to the metadata records.
            bs.seek(12)
            for wem_offset in wem_offsets:
                bs.write_u32(wem_offset)

            return bs.raw() if raw else None 

        
