import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO import pyntex
from LtMAO.pyRitoFile import bin as bin_format


class PyntexMissingFileHashTests(unittest.TestCase):
    FILE_HASH = "94b2f3a9aa809846"
    FILE_PATH = (
        "assets/repath/characters/rengar/skins/base/animations/"
        "rengar_attack2.anm"
    )

    @staticmethod
    def make_animation_bin(file_value):
        file_field = bin_format.BINField(
            hash="mAnimationFilePath",
            type=bin_format.BINType.FILE,
            data=file_value,
        )
        resource_embed = bin_format.BINField(
            hash="mAnimationResourceData",
            type=bin_format.BINType.EMBED,
            hash_type="AnimationResourceData",
            data=[file_field],
        )
        entry = bin_format.BINEntry(
            hash="Characters/Rengar/Animations/Skin0",
            type="animationGraphData",
            data=[resource_embed],
        )
        return bin_format.BIN(entries=[entry])

    def test_unresolved_custom_file_hash_is_reported_under_owning_bin_entry(self):
        # Custom hash for Rengar's repath animation. No CDTB mapping is needed
        # for Pyntex to report the unresolved hash as a missing dependency.
        animation_bin = self.make_animation_bin(self.FILE_HASH)
        animation_bin.un_hash({})
        existing_files = {
            "data/characters/rengar/animations/skin0.bin": True,
        }
        unresolved = set()

        result = pyntex.parse_bin(
            animation_bin,
            existing_files=existing_files,
            hashtables={},
            path_index={},
            unresolved_file_hashes=unresolved,
        )

        # This is the same ownership structure written to the .pyntex.json:
        # BIN path -> entry hash/type -> mentioned_files/missing_files.
        report = {
            "data/characters/rengar/animations/skin0.bin": result,
        }

        self.assertEqual(unresolved, {self.FILE_HASH})
        self.assertEqual(
            report["data/characters/rengar/animations/skin0.bin"][0]["hash"],
            "Characters/Rengar/Animations/Skin0",
        )
        self.assertEqual(
            report["data/characters/rengar/animations/skin0.bin"][0]["types"],
            "animationGraphData",
        )
        self.assertEqual(
            report["data/characters/rengar/animations/skin0.bin"][0]["mentioned_files"],
            [self.FILE_HASH],
        )
        self.assertEqual(
            report["data/characters/rengar/animations/skin0.bin"][0]["missing_files"],
            [self.FILE_HASH],
        )

    def test_custom_hash_mapping_reports_readable_path_when_file_is_missing(self):
        # A user-authored hashes.game.txt mapping can restore the readable path
        # even though that file is not present in the directory being scanned.
        animation_bin = self.make_animation_bin(self.FILE_HASH)
        animation_bin.un_hash({
            "hashes.game.txt": {
                self.FILE_HASH: self.FILE_PATH,
            },
        })

        result = pyntex.parse_bin(
            animation_bin,
            existing_files={
                "data/characters/rengar/animations/skin0.bin": True,
            },
            hashtables={
                "hashes.game.txt": {
                    self.FILE_HASH: self.FILE_PATH,
                },
            },
            path_index={},
        )

        self.assertEqual(result[0]["mentioned_files"], [self.FILE_PATH])
        self.assertEqual(result[0]["missing_files"], [self.FILE_PATH])

    def test_present_custom_animation_path_is_not_reported_as_missing(self):
        animation_bin = self.make_animation_bin(self.FILE_PATH)
        animation_bin.un_hash({})

        existing_files = {self.FILE_PATH: True}
        path_index = {pyntex.unify_path(self.FILE_PATH): self.FILE_PATH}
        result = pyntex.parse_bin(
            animation_bin,
            existing_files=existing_files,
            hashtables={},
            path_index=path_index,
        )

        self.assertEqual(result[0]["mentioned_files"], [self.FILE_PATH])
        self.assertNotIn("missing_files", result[0])
        self.assertFalse(existing_files[self.FILE_PATH])

    def test_normalized_path_hash_matches_regular_path_hash(self):
        path = self.FILE_PATH
        self.assertEqual(
            pyntex.pyRitoFile.wad.WADHasher.normalized_path_to_hex(path),
            pyntex.pyRitoFile.wad.WADHasher.raw_to_hex(path),
        )

    def test_non_file_hash_is_not_reported_as_a_file_dependency(self):
        field = bin_format.BINField(
            hash="mAnimationFilePath",
            type=bin_format.BINType.HASH,
            data=self.FILE_HASH,
        )
        entry = bin_format.BINEntry(
            hash="Characters/Rengar/Animations/Skin0",
            type="animationGraphData",
            data=[field],
        )

        result = pyntex.parse_bin(
            bin_format.BIN(entries=[entry]),
            existing_files={},
            hashtables={},
            path_index={},
        )

        self.assertEqual(result, [])


if __name__ == "__main__":
    unittest.main()
