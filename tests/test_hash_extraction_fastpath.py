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
from LtMAO.pyRitoFile.bin_hash_extract import (
    extract_bin_entry_mapping,
    extract_bin_hashes,
)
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



def make_named_entry_bin(entry_type, property_hash, nested_kind, nested_value, correct_value):
    nested_field = BINField(
        hash=property_hash,
        type=BINType.STRING,
        data=nested_value,
    )
    nested_container = BINField(
        hash="a00000ff",
        type=nested_kind,
        hash_type="b00000ff",
        data=[nested_field],
    )
    direct_field = BINField(
        hash=property_hash,
        type=BINType.STRING,
        data=correct_value,
    )
    source = BIN(
        signature="PROP",
        version=3,
        is_patch=False,
        links=[],
        entries=[
            BINEntry(
                hash="12345678",
                type=entry_type,
                data=[nested_container, direct_field],
            )
        ],
        patches=[],
    )
    return source.write(None, raw=True)


def full_parser_entry_value(data, entry_type, property_hash):
    parsed = BIN().read(data, True)
    entry = next(entry for entry in parsed.entries if entry.type == entry_type)
    return next(field.data for field in entry.data if field.hash == property_hash)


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

    def test_nested_embed_name_does_not_override_static_material_name(self):
        entry_type = BIN_HASHES["StaticMaterialDef"]
        property_hash = BIN_HASHES["name"]
        data = make_named_entry_bin(
            entry_type,
            property_hash,
            BINType.EMBED,
            "modelHeight",
            "correct-material-name",
        )

        expected = full_parser_entry_value(data, entry_type, property_hash)
        result = extract_bin_hashes(
            data,
            bin_hashes=BIN_HASHES,
            start_game_path=GAME_PATH_PREFIXES,
        )

        self.assertEqual(expected, "correct-material-name")
        self.assertIsNotNone(result)
        self.assertEqual(result["hashes.binentries.txt"]["12345678"], expected)

    def test_nested_pointer_particle_path_does_not_override_vfx_path(self):
        entry_type = BIN_HASHES["VfxSystemDefinitionData"]
        property_hash = BIN_HASHES["particlePath"]
        data = make_named_entry_bin(
            entry_type,
            property_hash,
            BINType.POINTER,
            "modelHeight",
            "Particles/CorrectParticle",
        )

        expected = full_parser_entry_value(data, entry_type, property_hash)
        result = extract_bin_hashes(
            data,
            bin_hashes=BIN_HASHES,
            start_game_path=GAME_PATH_PREFIXES,
        )

        self.assertEqual(expected, "Particles/CorrectParticle")
        self.assertIsNotNone(result)
        self.assertEqual(result["hashes.binentries.txt"]["12345678"], expected)

    def test_raw_recovery_uses_direct_fields_and_ignores_nested_embed_collision(self):
        entry_type = BIN_HASHES["StaticMaterialDef"]
        data = make_named_entry_bin(
            entry_type, BIN_HASHES["name"], BINType.EMBED,
            "modelHeight", "correct-material-name",
        )
        record_start = 20  # PROP header, version, empty links, entry count/type
        object_size = int.from_bytes(data[record_start:record_start + 4], "little")
        body = bytearray(data[record_start + 4:record_start + 4 + object_size])

        # Add an unsupported direct field after the valid name. The fallback
        # must validate and recover the preceding prefix without scanning the
        # nested "name" string or rejecting the already-proven direct field.
        field_count = int.from_bytes(body[4:6], "little")
        body[4:6] = (field_count + 1).to_bytes(2, "little")
        body.extend(b"\xff\xff\xff\xff\xff")

        recovered = extract_bin_entry_mapping(
            body, entry_type=entry_type, bin_hashes=BIN_HASHES,
        )
        self.assertEqual(recovered, ("12345678", "correct-material-name"))

    def test_raw_recovery_uses_direct_fields_for_vfx_pointer_collision(self):
        entry_type = BIN_HASHES["VfxSystemDefinitionData"]
        data = make_named_entry_bin(
            entry_type, BIN_HASHES["particlePath"], BINType.POINTER,
            "modelHeight", "Particles/CorrectParticle",
        )
        record_start = 20
        object_size = int.from_bytes(data[record_start:record_start + 4], "little")
        body = data[record_start + 4:record_start + 4 + object_size]

        recovered = extract_bin_entry_mapping(
            body, entry_type=entry_type, bin_hashes=BIN_HASHES,
        )
        self.assertEqual(recovered, ("12345678", "Particles/CorrectParticle"))

    def test_raw_recovery_keeps_valid_mapping_before_later_ambiguous_field(self):
        entry_type = BIN_HASHES["StaticMaterialDef"]
        data = make_named_entry_bin(
            entry_type, BIN_HASHES["name"], BINType.EMBED,
            "modelHeight", "correct-material-name",
        )
        record_start = 20
        object_size = int.from_bytes(data[record_start:record_start + 4], "little")
        body = data[record_start + 4:record_start + 4 + object_size]

        # Simulate ambiguity in a later field. The target is an earlier direct
        # field, and its prefix is unambiguous, so it remains safe to recover.
        def resolve_with_late_ambiguity(candidate):
            if candidate == body:
                from LtMAO.pyRitoFile.bin_hash_extract import AmbiguousHashWidthError
                raise AmbiguousHashWidthError("later field is ambiguous")
            return set()

        with patch(
            "LtMAO.pyRitoFile.bin_hash_extract.resolve_object_body_hash_widths",
            side_effect=resolve_with_late_ambiguity,
        ):
            recovered = extract_bin_entry_mapping(
                body, entry_type=entry_type, bin_hashes=BIN_HASHES,
            )
        self.assertEqual(recovered, ("12345678", "correct-material-name"))

    def test_raw_recovery_preserves_legacy_nested_field_layout(self):
        entry_type = BIN_HASHES["StaticMaterialDef"]
        data = make_named_entry_bin(
            entry_type, BIN_HASHES["name"], BINType.POINTER,
            "modelHeight", "correct-material-name",
        )
        record_start = 20
        object_size = int.from_bytes(data[record_start:record_start + 4], "little")
        body = bytearray(data[record_start + 4:record_start + 4 + object_size])

        # Legacy BINs encode POINTER as raw kind 129 rather than current 130.
        body[6 + 4] = 129
        recovered = extract_bin_entry_mapping(
            body, entry_type=entry_type, bin_hashes=BIN_HASHES,
        )
        self.assertEqual(recovered, ("12345678", "correct-material-name"))

    def test_raw_recovery_diagnostic(self):
        from LtMAO.pyRitoFile.bin_hash_extract import (
            _EMPTY_HASH_OFFSETS, _Scanner, resolve_object_body_hash_widths,
        )

        entry_type = BIN_HASHES["StaticMaterialDef"]
        data = make_named_entry_bin(
            entry_type, BIN_HASHES["name"], BINType.EMBED,
            "modelHeight", "correct-material-name",
        )
        record_start = 20
        object_size = int.from_bytes(data[record_start:record_start + 4], "little")
        body = data[record_start + 4:record_start + 4 + object_size]

        for legacy in (False, True):
            mapping = {
                "field_hash": int(BIN_HASHES["name"], 16),
                "seen": False, "found": False, "value": None,
            }
            scanner = _Scanner(body, legacy, (), 0, ())
            scanner.reset(_EMPTY_HASH_OFFSETS, {}, mapping)
            position = 6
            count = int.from_bytes(body[4:6], "little")
            try:
                for index in range(count):
                    position = scanner.scan_field(
                        position, len(body), False, 0, capture_mapping=True,
                    )
                    print(
                        "RAW_DIAG", legacy, index, position, mapping,
                        "body_len", len(body),
                    )
                print("RAW_DIAG_END", legacy, position, len(body), mapping)
            except Exception as error:
                print("RAW_DIAG_ERROR", legacy, type(error).__name__, str(error), position, mapping)

        try:
            print("RAW_DIAG_RESOLVE_BODY", resolve_object_body_hash_widths(body))
        except Exception as error:
            print("RAW_DIAG_RESOLVE_ERROR", type(error).__name__, str(error))

    def test_raw_recovery_skips_mapping_when_nested_boundaries_are_invalid(self):
        entry_type = BIN_HASHES["StaticMaterialDef"]
        data = make_named_entry_bin(
            entry_type, BIN_HASHES["name"], BINType.EMBED,
            "modelHeight", "correct-material-name",
        )
        record_start = 20
        object_size = int.from_bytes(data[record_start:record_start + 4], "little")
        body = bytearray(data[record_start + 4:record_start + 4 + object_size])

        # Corrupt the nested EMBED's declared payload size. Its apparent
        # "name" bytes must not be accepted, and the later direct field must
        # not be guessed across an unparseable boundary.
        nested_size_offset = 6 + 5 + 4
        body[nested_size_offset:nested_size_offset + 4] = (
            (len(body) * 10).to_bytes(4, "little")
        )
        recovered = extract_bin_entry_mapping(
            body, entry_type=entry_type, bin_hashes=BIN_HASHES,
        )
        self.assertIsNone(recovered)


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
