"""Strip mipmap chains from loose League DDS and TEX textures.

The TEX format stores mip levels smallest-to-largest and has a mipmap-present
flag rather than an explicit mip count. The full chain size is therefore
computed from the dimensions before any bytes are changed.
"""

import os
import stat
import struct
import tempfile


DDS_MAGIC = b"DDS "
DDS_HEADER_SIZE = 128
DDSD_MIPMAPCOUNT = 0x00020000
DDSD_PITCH = 0x00000008
DDSCAPS_COMPLEX = 0x00000008
DDSCAPS_MIPMAP = 0x00400000
DDSCAPS2_CUBEMAP = 0x00000200
DDSCAPS2_VOLUME = 0x00200000

TEX_MAGIC = b"TEX" + bytes([0])
TEX_HEADER_SIZE = 12

# FourCC values supported by the original MipMap-Stripper format handling.
_DDS_BLOCK_BYTES = {
    b"DXT1": 8,
    b"BC1U": 8,
    b"BC4U": 8,
    b"ATI1": 8,
    b"DXT3": 16,
    b"DXT5": 16,
    b"BC3U": 16,
    b"BC5U": 16,
    b"ATI2": 16,
    b"BC7U": 16,
}

# TEX formats whose mip-level byte sizes are defined here.
_TEX_FORMATS = {
    10: ("DXT1", 4, 8),
    12: ("DXT5", 4, 16),
    20: ("BGRA8", 1, 4),
}


def _dds_base_level_size(width, height, fourcc, rgb_bit_count, flags, pitch):
    """Return the byte size of a supported DDS base level, or None."""
    block_bytes = _DDS_BLOCK_BYTES.get(fourcc)
    if block_bytes is not None:
        blocks_w = (width + 3) // 4
        blocks_h = (height + 3) // 4
        return blocks_w * blocks_h * block_bytes

    # Only treat a texture as uncompressed when the FourCC is actually empty.
    if fourcc != bytes(4):
        return None
    if rgb_bit_count <= 0 or rgb_bit_count % 8:
        return None

    minimum_pitch = width * (rgb_bit_count // 8)
    row_pitch = pitch if flags & DDSD_PITCH and pitch >= minimum_pitch else minimum_pitch
    return row_pitch * height


def strip_dds_mipmaps(data):
    """Return a DDS with only mip 0, or None when it should be left untouched."""
    if len(data) < DDS_HEADER_SIZE or data[:4] != DDS_MAGIC:
        return None

    header_size = struct.unpack_from("<I", data, 4)[0]
    if header_size != 124:
        return None

    flags = struct.unpack_from("<I", data, 0x08)[0]
    height = struct.unpack_from("<I", data, 0x0C)[0]
    width = struct.unpack_from("<I", data, 0x10)[0]
    pitch_or_linear_size = struct.unpack_from("<I", data, 0x14)[0]
    depth = struct.unpack_from("<I", data, 0x18)[0]
    mip_count = struct.unpack_from("<I", data, 0x1C)[0]

    if mip_count <= 1 or width == 0 or height == 0:
        return None
    if mip_count > max(width, height).bit_length():
        return None

    # DX10 textures, cubemaps and volumes need different subresource sizing.
    # Leave them intact rather than treating their payload as one 2D surface.
    fourcc = data[0x54:0x58]
    if fourcc == b"DX10":
        return None

    caps2 = struct.unpack_from("<I", data, 0x70)[0]
    if caps2 & (DDSCAPS2_CUBEMAP | DDSCAPS2_VOLUME) or depth > 1:
        return None

    rgb_bit_count = struct.unpack_from("<I", data, 0x58)[0]
    base_size = _dds_base_level_size(
        width, height, fourcc, rgb_bit_count, flags, pitch_or_linear_size
    )
    if base_size is None:
        return None

    end = DDS_HEADER_SIZE + base_size
    if end > len(data):
        return None

    output = bytearray(data[:end])
    flags &= ~DDSD_MIPMAPCOUNT
    struct.pack_into("<I", output, 0x08, flags)
    struct.pack_into("<I", output, 0x1C, 1)

    caps = struct.unpack_from("<I", output, 0x6C)[0]
    caps &= ~(DDSCAPS_MIPMAP | DDSCAPS_COMPLEX)
    struct.pack_into("<I", output, 0x6C, caps)

    return bytes(output)


def _tex_level_size(width, height, format_code):
    """Return the byte size of one TEX mip level for a supported 2D format."""
    format_info = _TEX_FORMATS.get(format_code)
    if format_info is None:
        return None

    _, block_size, bytes_per_block = format_info
    blocks_w = (width + block_size - 1) // block_size
    blocks_h = (height + block_size - 1) // block_size
    return blocks_w * blocks_h * bytes_per_block


def strip_tex_mipmaps(data):
    """Return a TEX containing only its base level, or None if unsupported.

    Riot TEX 2D mip data is stored smallest-to-largest. The final mip segment
    is the original-resolution image. Validate the entire expected chain first:
    pyRitoFile's general TEX reader accepts short stream reads, which otherwise
    could silently turn a truncated file into a TEX with incomplete base data.
    """
    if len(data) < TEX_HEADER_SIZE or data[:4] != TEX_MAGIC:
        return None

    width, height = struct.unpack_from("<HH", data, 4)
    format_code = data[9]
    resource_type = data[10]
    has_mipmaps = bool(data[11] & 0x01)

    if not has_mipmaps or width == 0 or height == 0:
        return None

    # Resource type 0 is a standard 2D texture. Cubemaps, surfaces and volumes
    # have different storage layouts and must not be sliced with 2D mip math.
    if resource_type != 0:
        return None

    if format_code not in _TEX_FORMATS:
        return None

    mip_count = max(width, height).bit_length()
    level_sizes = []
    for shift in reversed(range(mip_count)):
        level_width = max(width >> shift, 1)
        level_height = max(height >> shift, 1)
        level_size = _tex_level_size(level_width, level_height, format_code)
        if level_size is None:
            return None
        level_sizes.append(level_size)

    expected_payload_size = sum(level_sizes)
    if len(data) < TEX_HEADER_SIZE + expected_payload_size:
        return None

    # Levels are ordered from smallest to largest in TEX. Keep only level 0.
    base_size = level_sizes[-1]
    base_offset = TEX_HEADER_SIZE + expected_payload_size - base_size

    # Preserve all unknown header bytes; only clear the mipmap-present flag.
    header = bytearray(data[:TEX_HEADER_SIZE])
    header[11] &= 0xFE
    return bytes(header) + data[base_offset:base_offset + base_size]


def _atomic_replace(path, data):
    """Replace a texture only after the complete output has been written."""
    directory = os.path.dirname(os.path.abspath(path))
    original_mode = stat.S_IMODE(os.stat(path).st_mode)
    descriptor, temporary_path = tempfile.mkstemp(
        prefix=".mipmap-strip-",
        suffix=".tmp",
        dir=directory,
    )
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        try:
            os.chmod(temporary_path, original_mode)
        except OSError:
            pass
        os.replace(temporary_path, path)
    except Exception:
        try:
            os.close(descriptor)
        except OSError:
            pass
        try:
            os.remove(temporary_path)
        except OSError:
            pass
        raise


def strip_file(path):
    """Strip one .dds or .tex file in place.

    Returns "dds" or "tex" when changed, otherwise None.
    """
    extension = os.path.splitext(os.fspath(path))[1].lower()
    if extension not in (".dds", ".tex"):
        raise ValueError(f"Expected a DDS or TEX file: {path}")

    with open(path, "rb") as source:
        original = source.read()

    stripped = (
        strip_dds_mipmaps(original)
        if extension == ".dds"
        else strip_tex_mipmaps(original)
    )
    if stripped is None or stripped == original:
        return None

    _atomic_replace(path, stripped)
    return extension[1:]


def _new_summary():
    return {
        "dds_stripped": 0,
        "tex_stripped": 0,
        "unchanged": 0,
        "errors": [],
        "files_seen": 0,
    }


def _merge_summary(target, source):
    target["dds_stripped"] += source["dds_stripped"]
    target["tex_stripped"] += source["tex_stripped"]
    target["unchanged"] += source["unchanged"]
    target["files_seen"] += source["files_seen"]
    target["errors"].extend(source["errors"])


def strip_path(path):
    """Strip one texture or recursively process DDS/TEX files in a folder."""
    path = os.fspath(path)
    summary = _new_summary()

    if not os.path.exists(path):
        summary["errors"].append((path, "Path does not exist."))
        return summary

    def process_one(file_path):
        summary["files_seen"] += 1
        try:
            result = strip_file(file_path)
            if result == "dds":
                summary["dds_stripped"] += 1
                print(f"Ritoddstex: Stripped DDS MipMaps: {file_path}")
            elif result == "tex":
                summary["tex_stripped"] += 1
                print(f"Ritoddstex: Stripped TEX MipMaps: {file_path}")
            else:
                summary["unchanged"] += 1
        except Exception as error:
            summary["errors"].append((file_path, str(error)))

    if os.path.isdir(path):
        def walk_error(error):
            summary["errors"].append((getattr(error, "filename", path) or path, str(error)))

        for root, directories, filenames in os.walk(
            path, topdown=True, followlinks=False, onerror=walk_error
        ):
            directories.sort(key=str.casefold)
            for filename in sorted(filenames, key=str.casefold):
                if os.path.splitext(filename)[1].lower() in (".dds", ".tex"):
                    process_one(os.path.join(root, filename))
    else:
        process_one(path)

    return summary


def strip_paths(paths):
    """Process several file/folder inputs and combine their results."""
    summary = _new_summary()
    seen = set()

    for path in paths:
        normalized = os.path.normcase(os.path.abspath(os.fspath(path)))
        if normalized in seen:
            continue
        seen.add(normalized)
        _merge_summary(summary, strip_path(path))

    return summary


def format_summary(summary):
    result = (
        f"DDS stripped: {summary['dds_stripped']}, "
        f"TEX stripped: {summary['tex_stripped']}, "
        f"unchanged: {summary['unchanged']}, "
        f"errors: {len(summary['errors'])}"
    )
    for path, error in summary["errors"]:
        result += f"\\n  ERROR: {path}: {error}"
    return result
