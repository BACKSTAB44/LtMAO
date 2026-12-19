from io import BytesIO, StringIO
from struct import Struct
from functools import lru_cache
from .structs import Vector, Quaternion, Matrix4


@lru_cache(maxsize=128)
def _get_struct(fmt):
    return Struct(fmt)

class _BytesViewReader:
    """Small read/seek adapter over an existing buffer without copying it."""

    __slots__ = ('_view', '_position', '_closed')

    def __init__(self, data):
        self._view = memoryview(data)
        self._position = 0
        self._closed = False

    def _check_open(self):
        if self._closed:
            raise ValueError('I/O operation on closed file.')

    def read(self, size=-1):
        self._check_open()
        start = self._position
        if start >= len(self._view):
            return b''
        if size is None or size < 0:
            end = len(self._view)
        else:
            end = min(len(self._view), start + size)
        result = self._view[start:end].tobytes()
        self._position = end
        return result

    def read_view(self, size=-1):
        """Return a view over the next bytes without materializing a copy."""
        self._check_open()
        start = self._position
        if start >= len(self._view):
            return self._view[0:0]
        end = len(self._view) if size is None or size < 0 else min(
            len(self._view), start + size
        )
        self._position = end
        return self._view[start:end]

    def unpack(self, compiled):
        """Unpack directly from the backing buffer without allocating bytes."""
        self._check_open()
        if self._position + compiled.size > len(self._view):
            # Preserve read-then-unpack behavior for truncated input: consume
            # the remaining bytes before Struct raises its normal size error.
            return compiled.unpack(self.read(compiled.size))
        result = compiled.unpack_from(self._view, self._position)
        self._position += compiled.size
        return result

    def seek(self, offset, whence=0):
        self._check_open()
        if whence == 0:
            position = offset
        elif whence == 1:
            position = self._position + offset
        elif whence == 2:
            position = len(self._view) + offset
        else:
            raise ValueError(f'Invalid whence value: {whence}')
        if position < 0:
            raise ValueError('Negative seek position.')
        self._position = position
        return self._position

    def tell(self):
        self._check_open()
        return self._position

    def close(self):
        if not self._closed:
            self._view.release()
            self._closed = True


class StringStream:
    @staticmethod
    def reader(path, raw=False):
        return StringIO(path.decode('utf-8')) if raw else open(path, 'r', encoding='utf-8')
        
    @staticmethod
    def writer(path, raw=False):
        return StringIO() if raw else open(path, 'w', encoding='utf-8')
        
    @staticmethod
    def updater(path, raw=False):
        return StringIO(path.decode('utf-8')) if raw else open(path, 'r+', encoding='utf-8')

class BytesStream:
    @staticmethod
    def reader(path, raw=False):
        return BytesStream(_BytesViewReader(path)) if raw else BytesStream(open(path, 'rb'))
        
    @staticmethod
    def writer(path, raw=False):
        return BytesStream(BytesIO()) if raw else BytesStream(open(path, 'wb'))
        
    @staticmethod
    def updater(path, raw=False):
        return BytesStream(BytesIO(path)) if raw else BytesStream(open(path, 'rb+'))
        
    def __init__(self, f):
        self.stream = f

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    # stream
    def tell(self):
        return self.stream.tell()

    def seek(self, pos, mode=0):
        self.stream.seek(pos, mode)

    def pad(self, length):
        self.stream.seek(length, 1)

    def end(self):
        return_offset = self.stream.tell()
        self.stream.seek(0, 2)
        e = self.stream.tell()
        self.stream.seek(return_offset)
        return e

    def close(self):
        self.stream.close()

    def raw(self):
        self.seek(0)
        return self.stream.read()

    # read

    def read_fmt(self, fmt, fmt_size):
        compiled = _get_struct(fmt)
        if fmt_size == compiled.size:
            unpacker = getattr(self.stream, 'unpack', None)
            if unpacker is not None:
                return unpacker(compiled)
        return compiled.unpack(self.stream.read(fmt_size))

    def read(self, length):
        return self.stream.read(length)

    def read_view(self, length):
        reader = getattr(self.stream, 'read_view', None)
        if reader is not None:
            return reader(length)
        return memoryview(self.stream.read(length))

    def _unpack(self, fmt):
        compiled = _get_struct(fmt)
        unpacker = getattr(self.stream, 'unpack', None)
        if unpacker is not None:
            return unpacker(compiled)
        return compiled.unpack(self.stream.read(compiled.size))

    def read_b(self, count=1):
        return self._unpack(f'<{count}?')

    def read_i8(self, count=1):
        return self._unpack(f'<{count}b')

    def read_u8(self, count=1):
        return self._unpack(f'<{count}B')

    def read_i16(self, count=1):
        return self._unpack(f'<{count}h')

    def read_u16(self, count=1):
        return self._unpack(f'<{count}H')

    def read_i32(self, count=1):
        return self._unpack(f'<{count}i')

    def read_u32(self, count=1):
        return self._unpack(f'<{count}I')

    def read_i64(self, count=1):
        return self._unpack(f'<{count}q')

    def read_u64(self, count=1):
        return self._unpack(f'<{count}Q')

    def read_f32(self, count=1):
        return self._unpack(f'<{count}f')

    def read_f64(self, count=1):
        return self._unpack(f'<{count}d')

    def read_vec2(self, count=1):
        floats = self._unpack(f'<{count*2}f')
        return [Vector(floats[i], floats[i+1]) for i in range(0, len(floats), 2)]

    def read_vec3(self, count=1):
        floats = self._unpack(f'<{count*3}f')
        return [Vector(floats[i], floats[i+1], floats[i+2]) for i in range(0, len(floats), 3)]

    def read_vec4(self, count=1):
        floats = self._unpack(f'<{count*4}f')
        return [Vector(floats[i], floats[i+1], floats[i+2], floats[i+3]) for i in range(0, len(floats), 4)]

    def read_quat(self, count=1):
        floats = self._unpack(f'<{count*4}f')
        return [Quaternion(floats[i], floats[i+1], floats[i+2], floats[i+3]) for i in range(0, len(floats), 4)]

    def read_mtx4(self):
        return Matrix4(*self._unpack('16f')),
        
    def read_s(self, length, encoding='ascii'):
        return self.stream.read(length).decode(encoding),

    def read_s_padded(self, length, encoding='ascii'):
        return bytes(b for b in self.stream.read(length) if b != 0).decode(encoding),

    def read_s_sized16(self, encoding='ascii'):
        return self.stream.read(self._unpack('H')[0]).decode(encoding),

    def read_s_sized32(self, encoding='ascii'):
        return self.stream.read(self._unpack('I')[0]).decode(encoding),

    def read_c_until0(self):
        s = ''
        while True:
            c = self.stream.read(1)[0]
            if c == 0:
                break
            s += chr(c)
        return s,

    def read_c_sep_0(self, length):
        s = ''
        for i in range(length):
            s += chr(self.stream.read(1)[0])
            self.pad(1)
        return s,

    # write

    def write_fmt(self, fmt, *values):
        self.stream.write(_get_struct(fmt).pack(*values))

    def write(self, values):
        self.stream.write(values)

    def write_b(self, *values):
        self.stream.write(_get_struct(f'<{len(values)}?').pack(*values))

    def write_i8(self, *values):
        self.stream.write(_get_struct(f'<{len(values)}b').pack(*values))

    def write_u8(self, *values):
        self.stream.write(_get_struct(f'<{len(values)}B').pack(*values))

    def write_i16(self, *values):
        self.stream.write(_get_struct(f'<{len(values)}h').pack(*values))

    def write_u16(self, *values):
        self.stream.write(_get_struct(f'<{len(values)}H').pack(*values))

    def write_i32(self, *values):
        self.stream.write(_get_struct(f'<{len(values)}i').pack(*values))

    def write_u32(self, *values):
        self.stream.write(_get_struct(f'<{len(values)}I').pack(*values))

    def write_i64(self, *values):
        self.stream.write(_get_struct(f'<{len(values)}q').pack(*values))

    def write_u64(self, *values):
        self.stream.write(_get_struct(f'<{len(values)}Q').pack(*values))

    def write_f32(self, *values):
        self.stream.write(_get_struct(f'<{len(values)}f').pack(*values))

    def write_vec2(self, *values):
        floats = [f for vec in values for f in vec]
        self.stream.write(_get_struct(f'<{len(floats)}f').pack(*floats))

    def write_vec3(self, *values):
        floats = [f for vec in values for f in vec]
        self.stream.write(_get_struct(f'<{len(floats)}f').pack(*floats))

    def write_vec4(self, *values):
        floats = [f for vec in values for f in vec]
        self.stream.write(_get_struct(f'<{len(floats)}f').pack(*floats))

    def write_quat(self, *values):
        floats = [f for quat in values for f in quat]
        self.stream.write(_get_struct(f'<{len(floats)}f').pack(*floats))

    def write_mtx4(self, mtx4):
        floats = [f for f in mtx4]
        self.stream.write(_get_struct('16f').pack(*floats))
    
    def write_s(self, value, encoding='ascii'):
        self.stream.write(value.encode(encoding))

    def write_s_padded(self, value, length, encoding='ascii'):
        if len(value) > length:
            value = value[:length]
        v = value.encode(encoding)
        self.stream.write(v + b'\x00'*(length-len(v)))

    def write_s_sized16(self, value, encoding='ascii'):
        v = value.encode(encoding)
        self.stream.write(_get_struct('H').pack(len(v)))
        self.stream.write(v)

    def write_s_sized32(self, value, encoding='ascii'):
        v = value.encode(encoding)
        self.stream.write(_get_struct('I').pack(len(v)))
        self.stream.write(v)

    def write_c_sep_0(self, value):
        s = b''
        for c in value.encode('ascii'):
            s += bytes([c])
            s += b'\x00'
        self.stream.write(s)
