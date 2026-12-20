import gzip
import json
import mmap
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO import file_inspector
from LtMAO.pyRitoFile import blnd as blnd_format
from LtMAO.pyRitoFile import wad as wad_format


class FileInspectorTests(unittest.TestCase):
    def test_json_writer_preserves_existing_format_and_bytes(self):
        class Root:
            def __json__(self):
                return {
                    "name": "Rengar",
                    "payload": b"\x01\xab",
                }

        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "inspection.json"
            file_inspector.write_json(str(output), Root())
            content = output.read_text(encoding="utf-8")

        self.assertEqual(
            content,
            json.dumps(
                {"name": "Rengar", "payload": "01 AB"},
                indent=4,
                ensure_ascii=False,
            ),
        )

    def test_non_model_object_is_not_written(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "inspection.json"
            file_inspector.write_json(str(output), object())
            self.assertFalse(output.exists())


    def test_json_writer_accepts_blnd_dictionary(self):
        obj = {
            "format": "r3d2blnd",
            "clips": [{"name": "Idle", "weight": 0.2}],
            "label": "Rengar",
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "inspection.json"
            file_inspector.write_json(str(output), obj)
            content = output.read_text(encoding="utf-8")

        self.assertTrue(content.startswith("{\n    "))
        self.assertEqual(json.loads(content), obj)

    def test_blnd_signature_is_detected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "rengar.blnd"
            source.write_bytes(b"r3d2blnd" + bytes(24))
            self.assertEqual(file_inspector.get_file_type(str(source)), "blnd")

    def test_blnd_inspection_uses_decoder_and_writes_json(self):
        parsed = {
            "file": r"C:\\Users\\Win 10\\Desktop\\BLND-DECODER SCRIPT\\rengarSkin02.blnd",
            "format_evidence": {"legacy_corpus": "decoder research metadata"},
            "header": {"clip_count": 48},
            "clips": [{"name": "Idle"}],
            "resources": [],
            "event_bundles": [],
            "resource_runtime_slots": [0, 0],
            "annotation_comment": "explanatory-only",
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "rengar.blnd"
            source.write_bytes(b"r3d2blnd" + bytes(24))

            with patch.object(
                blnd_format,
                "parse_blnd",
                return_value=parsed,
            ) as parse_blnd:
                file_inspector.inspect(str(source))

            output = json.loads(
                Path(str(source) + ".json").read_text(encoding="utf-8")
            )

        parse_blnd.assert_called_once_with(str(source))
        self.assertEqual(output["format"], "r3d2blnd")
        self.assertEqual(output["schema_version"], 1)
        self.assertEqual(output["file"], "rengarSkin02.blnd")
        self.assertNotIn("format_evidence", output)
        self.assertEqual(output["header"]["clip_count"], 48)
        self.assertEqual(output["clips"], [{"name": "Idle"}])
        self.assertEqual(output["resource_runtime_slots"], [0, 0])
        self.assertNotIn("annotation_comment", output)

    def test_binary_inspection_parses_from_memory_mapped_input(self):
        # A minimal v1 BIN with no entries is enough to exercise the reader.
        payload = b"PROP" + struct.pack("<II", 1, 0)
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "empty.bin"
            source.write_bytes(payload)
            mapped_inputs = []
            original_read = file_inspector._read_parser

            def capture_mapped_input(path, parser, method, mapped):
                mapped_inputs.append(mapped)
                return original_read(path, parser, method, mapped)

            with patch.object(
                file_inspector,
                "_read_parser",
                side_effect=capture_mapped_input,
            ):
                file_inspector.inspect(
                    str(source),
                    hashtables={},
                    file_type="bin",
                )

            output = json.loads(
                Path(str(source) + ".json").read_text(encoding="utf-8")
            )

        self.assertEqual(len(mapped_inputs), 1)
        self.assertIsInstance(mapped_inputs[0], mmap.mmap)
        self.assertEqual(output["signature"], "PROP")
        self.assertEqual(output["entries"], [])

    def test_wad_prefix_sniffing_accepts_memory_mapped_input(self):
        signature = b"PreLoadBuildingBlocks = {"
        compressed = gzip.compress(signature)

        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "archive.wad"
            source.write_bytes(compressed)
            chunk = wad_format.WADChunk(
                offset=0,
                compressed_size=len(compressed),
                compression_type=wad_format.WADCompressionType.Gzip,
            )
            wad = SimpleNamespace(chunks=[chunk])

            with file_inspector._mapped_file(str(source)) as mapped:
                self.assertIsInstance(mapped, mmap.mmap)
                file_inspector._read_wad_chunk_extensions(
                    str(source),
                    wad,
                    mapped,
                )

        self.assertEqual(chunk.extension, "preload")
        self.assertIsNone(chunk.data)

    def test_wad_extension_detection_uses_bounded_prefix_and_caches_duplicates(self):
        class PrefixChunk:
            def __init__(self):
                self.offset = 0
                self.compressed_size = 4096
                self.compression_type = wad_format.WADCompressionType.Gzip
                self.extension = None
                self.read_prefix = Mock(return_value=b"PROP")
                self.read_data = Mock(side_effect=AssertionError(
                    "Full chunk decompression should not be used for sniffing."
                ))

        first = PrefixChunk()
        duplicate = PrefixChunk()

        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "archive.wad"
            source.write_bytes(b"placeholder")
            wad = SimpleNamespace(chunks=[first, duplicate])
            file_inspector._read_wad_chunk_extensions(str(source), wad)

        self.assertEqual(first.extension, "bin")
        self.assertEqual(duplicate.extension, "bin")
        first.read_prefix.assert_called_once()
        duplicate.read_prefix.assert_not_called()
        kwargs = first.read_prefix.call_args.kwargs
        self.assertEqual(kwargs["size"], max(
            8,
            max(len(signature) for signature in wad_format.WADExtensioner.signature_to_extension),
        ))
        self.assertEqual(kwargs["read_size"], 1024)
        first.read_data.assert_not_called()
        duplicate.read_data.assert_not_called()

    def test_wad_prefix_sniffing_handles_compressed_long_signatures(self):
        signature = b"PreLoadBuildingBlocks = {"
        compressed = gzip.compress(signature)

        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "archive.wad"
            source.write_bytes(compressed)
            chunk = wad_format.WADChunk(
                offset=0,
                compressed_size=len(compressed),
                compression_type=wad_format.WADCompressionType.Gzip,
            )
            wad = SimpleNamespace(chunks=[chunk])
            file_inspector._read_wad_chunk_extensions(str(source), wad)

        self.assertEqual(chunk.extension, "preload")
        self.assertIsNone(chunk.data)

    def test_satellite_redirect_is_preserved_in_wad_metadata(self):
        redirect = "assets/repath/example.bin"
        encoded = redirect.encode("utf-8")
        payload = len(encoded).to_bytes(4, "little") + encoded

        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "archive.wad"
            source.write_bytes(payload)
            chunk = wad_format.WADChunk(
                offset=0,
                compressed_size=len(payload),
                compression_type=wad_format.WADCompressionType.Satellite,
            )
            wad = SimpleNamespace(chunks=[chunk])
            file_inspector._read_wad_chunk_extensions(str(source), wad)

        self.assertEqual(chunk.redirect, redirect)
        self.assertIsNone(chunk.data)


if __name__ == "__main__":
    unittest.main()
