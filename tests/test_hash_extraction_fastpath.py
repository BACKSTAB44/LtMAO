import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO.hash_helper import (
    _merge_ordered_batch_results,
    _unique_wad_payloads,
)
from LtMAO.pyRitoFile.bin import BIN, BINEntry, BINField, BINType
from LtMAO.pyRitoFile.bin_hash_extract import extract_bin_hashes
from LtMAO.pyRitoFile.wad import WADHasher


BIN_HASHES = {
    "VfxSystemDefinitionData": "a0000001",
    "particlePath": "a0000002",
    "StaticMaterialDef": "a0000003",
    "name": "a0000004",
}
GAME_PATH_PREFIXES = (
    "assets/",
    "clientstates/",
    "data/",
    "levels/",
    "maps/",
    "uiautoatlas/",
    "ux/",
)


def make_bin(fields):
    source = BIN(
        signature="PROP",
        version=3,
        is_patch=False,
        links=[],
        entries=[
            BINEntry(
                hash="12345678",
                type="87654321",
                data=fields,
            )
        ],
        patches=[],
    )
    return source.write(None, raw=True)


class BinHashFastPathTests(unittest.TestCase):
    def test_common_narrow_objects_skip_hash_width_resolution(self):
        path = "assets/characters/rengar/test.bin"
        data = make_bin([
            BINField(
                hash="11111111",
                type=BINType.STRING,
                data=path,
            )
        ])

        with patch(
            "LtMAO.pyRitoFile.bin_hash_extract.resolve_object_body_hash_widths",
            wraps=__import__(
                "LtMAO.pyRitoFile.bin_hash_extract",
                fromlist=["resolve_object_body_hash_widths"],
            ).resolve_object_body_hash_widths,
        ) as resolver:
            result = extract_bin_hashes(
                data,
                bin_hashes=BIN_HASHES,
                start_game_path=GAME_PATH_PREFIXES,
            )

        self.assertIsNotNone(result)
        self.assertEqual(
            result["hashes.game.txt"][WADHasher.normalized_path_to_hex(path)],
            path,
        )
        resolver.assert_not_called()

    def test_wide_hash_object_resolves_width_after_narrow_scan_fails(self):
        path = "assets/characters/rengar/wide_hash_test.bin"
        data = make_bin([
            BINField(
                hash="11111111",
                type=BINType.HASH,
                data="0123456789abcdef",
            ),
            BINField(
                hash="22222222",
                type=BINType.STRING,
                data=path,
            ),
        ])

        with patch(
            "LtMAO.pyRitoFile.bin_hash_extract.resolve_object_body_hash_widths",
            wraps=__import__(
                "LtMAO.pyRitoFile.bin_hash_extract",
                fromlist=["resolve_object_body_hash_widths"],
            ).resolve_object_body_hash_widths,
        ) as resolver:
            result = extract_bin_hashes(
                data,
                bin_hashes=BIN_HASHES,
                start_game_path=GAME_PATH_PREFIXES,
            )

        self.assertIsNotNone(result)
        self.assertEqual(
            result["hashes.game.txt"][WADHasher.normalized_path_to_hex(path)],
            path,
        )
        resolver.assert_called_once()


class OrderedBatchMergeTests(unittest.TestCase):
    def test_out_of_order_completion_preserves_input_merge_order(self):
        completed = {
            1: {"same-hash": "second batch"},
            2: {"same-hash": "third batch"},
        }
        merged = {}

        def merge(batch):
            merged.update(batch)

        next_index = _merge_ordered_batch_results(completed, 0, merge)
        self.assertEqual(next_index, 0)
        self.assertEqual(merged, {})

        completed[0] = {"same-hash": "first batch"}
        next_index = _merge_ordered_batch_results(completed, next_index, merge)

        self.assertEqual(next_index, 3)
        self.assertEqual(merged, {"same-hash": "third batch"})
        self.assertEqual(completed, {})


class WADPayloadDeduplicationTests(unittest.TestCase):
    def test_only_exact_payload_duplicates_with_same_extension_are_skipped(self):
        first = SimpleNamespace(
            offset=100,
            compressed_size=50,
            decompressed_size=200,
            compression_type=1,
            extension=None,
        )
        duplicate = SimpleNamespace(
            offset=100,
            compressed_size=50,
            decompressed_size=200,
            compression_type=1,
            extension=None,
        )
        other_extension = SimpleNamespace(
            offset=100,
            compressed_size=50,
            decompressed_size=200,
            compression_type=1,
            extension="bin",
        )
        other_payload = SimpleNamespace(
            offset=300,
            compressed_size=50,
            decompressed_size=200,
            compression_type=1,
            extension=None,
        )

        unique, duplicate_count = _unique_wad_payloads([
            first, duplicate, other_extension, other_payload
        ])

        self.assertEqual(unique, [first, other_extension, other_payload])
        self.assertEqual(duplicate_count, 1)


if __name__ == "__main__":
    unittest.main()
