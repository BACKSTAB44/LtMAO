import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO import pyntex
from LtMAO.pyRitoFile import bin as bin_format


class PyntexMissingFileHashTests(unittest.TestCase):
    def make_bin(self, field_type, value):
        field = bin_format.BINField(
            hash="12345678",
            type=field_type,
            data=value,
        )
        entry = bin_format.BINEntry(
            hash="87654321",
            type="AnimationResourceData",
            data=[field],
        )
        return bin_format.BIN(entries=[entry])

    def test_unresolved_custom_file_hash_is_reported_as_missing(self):
        # Rengar's custom repath mapping from Old-Rengar-Rebirth:
        # assets/repath/characters/rengar/skins/base/animations/
        # rengar_attack1.anm
        file_hash = "e91e1dec8e97722d"
        existing_files = {"data/characters/rengar/animations/skin0.bin": True}
        unresolved = set()

        result = pyntex.parse_bin(
            self.make_bin(bin_format.BINType.FILE, file_hash),
            existing_files=existing_files,
            hashtables={},
            path_index={},
            unresolved_file_hashes=unresolved,
        )

        self.assertEqual(unresolved, {file_hash})
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["mentioned_files"], [file_hash])
        self.assertEqual(result[0]["missing_files"], [file_hash])

    def test_resolved_file_path_is_matched_to_local_file(self):
        file_path = (
            "assets/repath/characters/rengar/skins/base/animations/"
            "rengar_attack1.anm"
        )
        existing_files = {file_path: True}
        path_index = {pyntex.unify_path(file_path): file_path}

        result = pyntex.parse_bin(
            self.make_bin(bin_format.BINType.FILE, file_path),
            existing_files=existing_files,
            hashtables={},
            path_index=path_index,
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["mentioned_files"], [file_path])
        self.assertNotIn("missing_files", result[0])
        self.assertFalse(existing_files[file_path])

    def test_non_file_hash_is_not_reported_as_a_file_dependency(self):
        result = pyntex.parse_bin(
            self.make_bin(bin_format.BINType.HASH, "e91e1dec8e97722d"),
            existing_files={},
            hashtables={},
            path_index={},
        )

        self.assertEqual(result, [])


if __name__ == "__main__":
    unittest.main()
