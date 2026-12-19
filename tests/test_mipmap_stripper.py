import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO import mipmap_stripper


def make_tex(width, height, format_code, levels, resource_type=0, unknown1=7, flag=1):
    header = bytearray(12)
    header[:4] = b"TEX" + bytes([0])
    struct.pack_into("<HH", header, 4, width, height)
    header[8] = unknown1
    header[9] = format_code
    header[10] = resource_type
    header[11] = flag
    return bytes(header) + b"".join(levels)


def tex_level_sizes(width, height, format_code):
    mip_count = max(width, height).bit_length()
    return [
        mipmap_stripper._tex_level_size(
            max(width >> shift, 1), max(height >> shift, 1), format_code
        )
        for shift in reversed(range(mip_count))
    ]


def make_dds(width, height, fourcc=bytes(4), mip_count=2, caps2=0, depth=0,
             flags=0x00021007, rgb_bit_count=0, payload=None):
    header = bytearray(128)
    header[:4] = b"TEX" + bytes([0])
    struct.pack_into("<I", header, 4, 124)
    struct.pack_into("<I", header, 0x08, flags)
    struct.pack_into("<I", header, 0x0C, height)
    struct.pack_into("<I", header, 0x10, width)
    struct.pack_into("<I", header, 0x18, depth)
    struct.pack_into("<I", header, 0x1C, mip_count)
    struct.pack_into("<I", header, 0x4C, 32)
    header[0x54:0x58] = fourcc
    struct.pack_into("<I", header, 0x58, rgb_bit_count)
    struct.pack_into("<I", header, 0x6C, 0x00401008)
    struct.pack_into("<I", header, 0x70, caps2)
    if payload is None:
        block_bytes = mipmap_stripper._DDS_BLOCK_BYTES.get(fourcc, 0)
        if block_bytes:
            base_size = ((width + 3) // 4) * ((height + 3) // 4) * block_bytes
        else:
            base_size = width * height * max(rgb_bit_count // 8, 1)
        payload = bytes([0xA5]) * (base_size + 128)
    return bytes(header) + payload


class DdsStripTests(unittest.TestCase):
    def test_strips_mips_and_updates_header(self):
        original = make_dds(8, 8, b"DXT1", mip_count=4, payload=b"A" * 32 + b"B" * 24)
        result = mipmap_stripper.strip_dds_mipmaps(original)
        self.assertIsNotNone(result)
        self.assertEqual(len(result), 128 + 32)
        self.assertEqual(result[128:], b"A" * 32)
        self.assertEqual(struct.unpack_from("<I", result, 0x1C)[0], 1)
        self.assertEqual(
            struct.unpack_from("<I", result, 0x08)[0] & mipmap_stripper.DDSD_MIPMAPCOUNT,
            0,
        )
        caps = struct.unpack_from("<I", result, 0x6C)[0]
        self.assertEqual(caps & (mipmap_stripper.DDSCAPS_MIPMAP | mipmap_stripper.DDSCAPS_COMPLEX), 0)

    def test_uncompressed_uses_declared_row_pitch(self):
        payload = b"P" * (12 * 3) + b"MIPS"
        original = make_dds(
            3, 3, fourcc=bytes(4), mip_count=2,
            flags=0x0002100F, rgb_bit_count=24, payload=payload,
        )
        header = bytearray(original[:128])
        struct.pack_into("<I", header, 0x14, 12)
        original = bytes(header) + payload
        result = mipmap_stripper.strip_dds_mipmaps(original)
        self.assertIsNotNone(result)
        self.assertEqual(result[128:], b"P" * 36)

    def test_no_mips_returns_none(self):
        original = make_dds(8, 8, b"DXT1", mip_count=1)
        self.assertIsNone(mipmap_stripper.strip_dds_mipmaps(original))

    def test_dx10_is_left_untouched(self):
        original = make_dds(8, 8, b"DX10", mip_count=4)
        self.assertIsNone(mipmap_stripper.strip_dds_mipmaps(original))

    def test_cubemap_and_volume_are_left_untouched(self):
        cubemap = make_dds(8, 8, b"DXT1", mip_count=4, caps2=mipmap_stripper.DDSCAPS2_CUBEMAP)
        volume = make_dds(8, 8, b"DXT1", mip_count=4, caps2=mipmap_stripper.DDSCAPS2_VOLUME, depth=4)
        self.assertIsNone(mipmap_stripper.strip_dds_mipmaps(cubemap))
        self.assertIsNone(mipmap_stripper.strip_dds_mipmaps(volume))

    def test_truncated_base_payload_is_left_untouched(self):
        original = make_dds(8, 8, b"DXT1", mip_count=4, payload=b"short")
        self.assertIsNone(mipmap_stripper.strip_dds_mipmaps(original))


class TexStripTests(unittest.TestCase):
    def test_dxt1_keeps_largest_level_and_preserves_unknown_header(self):
        width, height, format_code = 7, 5, 10
        sizes = tex_level_sizes(width, height, format_code)
        levels = [
            bytes([0x10 + index]) * size
            for index, size in enumerate(sizes)
        ]
        original = make_tex(width, height, format_code, levels, unknown1=0x5A)

        result = mipmap_stripper.strip_tex_mipmaps(original)

        self.assertIsNotNone(result)
        self.assertEqual(len(result), 12 + sizes[-1])
        self.assertEqual(result[:11], original[:11])
        self.assertEqual(result[11], 0)
        self.assertEqual(result[12:], levels[-1])

    def test_dxt5_and_bgra8_base_level_sizes(self):
        for format_code, width, height in ((12, 8, 8), (20, 4, 4)):
            sizes = tex_level_sizes(width, height, format_code)
            levels = [bytes([index + 1]) * size for index, size in enumerate(sizes)]
            result = mipmap_stripper.strip_tex_mipmaps(
                make_tex(width, height, format_code, levels)
            )
            self.assertIsNotNone(result)
            self.assertEqual(result[12:], levels[-1])

    def test_no_mips_returns_none(self):
        original = make_tex(8, 8, 10, [b"A" * 32], flag=0)
        self.assertIsNone(mipmap_stripper.strip_tex_mipmaps(original))

    def test_non_2d_or_unsupported_formats_are_left_untouched(self):
        sizes = tex_level_sizes(8, 8, 10)
        levels = [bytes(size) for size in sizes]
        self.assertIsNone(
            mipmap_stripper.strip_tex_mipmaps(
                make_tex(8, 8, 10, levels, resource_type=1)
            )
        )
        self.assertIsNone(
            mipmap_stripper.strip_tex_mipmaps(make_tex(8, 8, 1, [b"X" * sum(sizes)]))
        )

    def test_truncated_chain_is_left_untouched(self):
        sizes = tex_level_sizes(8, 8, 10)
        payload = b"X" * (sum(sizes) - 1)
        self.assertIsNone(
            mipmap_stripper.strip_tex_mipmaps(make_tex(8, 8, 10, [payload]))
        )

    def test_non_power_of_two_dimensions(self):
        width, height, format_code = 11, 6, 12
        sizes = tex_level_sizes(width, height, format_code)
        levels = [bytes([i + 1]) * size for i, size in enumerate(sizes)]
        result = mipmap_stripper.strip_tex_mipmaps(
            make_tex(width, height, format_code, levels)
        )
        self.assertIsNotNone(result)
        self.assertEqual(result[12:], levels[-1])


class FileAndFolderTests(unittest.TestCase):
    def test_file_is_replaced_only_when_mips_are_removed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.tex"
            sizes = tex_level_sizes(8, 8, 10)
            levels = [bytes([i + 1]) * size for i, size in enumerate(sizes)]
            path.write_bytes(make_tex(8, 8, 10, levels))

            report = mipmap_stripper.strip_path(path)

            self.assertEqual(report["tex_stripped"], 1)
            self.assertEqual(report["errors"], [])
            stripped = path.read_bytes()
            self.assertEqual(stripped[11], 0)
            self.assertEqual(stripped[12:], levels[-1])

    def test_folder_recursively_processes_dds_and_tex_case_insensitively(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            nested = root / "nested"
            nested.mkdir()
            sizes = tex_level_sizes(4, 4, 10)
            tex_levels = [bytes([i + 1]) * size for i, size in enumerate(sizes)]
            (root / "test.TEX").write_bytes(make_tex(4, 4, 10, tex_levels))
            dds = make_dds(8, 8, b"DXT1", mip_count=4, payload=b"A" * 32 + b"B" * 24)
            (nested / "test.DDS").write_bytes(dds)
            (nested / "not_a_texture.bin").write_bytes(b"ignore")

            report = mipmap_stripper.strip_path(root)

            self.assertEqual(report["tex_stripped"], 1)
            self.assertEqual(report["dds_stripped"], 1)
            self.assertEqual(report["errors"], [])
            self.assertEqual((root / "test.TEX").read_bytes()[11], 0)

    def test_unchanged_texture_is_bit_identical(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixed.dds"
            original = make_dds(8, 8, b"DXT1", mip_count=1)
            path.write_bytes(original)
            report = mipmap_stripper.strip_path(path)
            self.assertEqual(report["unchanged"], 1)
            self.assertEqual(path.read_bytes(), original)

    def test_invalid_file_is_reported_without_overwriting(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.tex"
            original = b"TEX" + bytes([0]) + b"bad data"
            path.write_bytes(original)
            report = mipmap_stripper.strip_path(path)
            self.assertEqual(len(report["errors"]), 0)
            self.assertEqual(report["unchanged"], 1)
            self.assertEqual(path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
