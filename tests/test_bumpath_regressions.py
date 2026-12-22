import unittest
from unittest.mock import patch

from LtMAO import bumpath


class BumpathRegressionTests(unittest.TestCase):
    def setUp(self):
        self.engine = bumpath.Bum()

    def test_skip_audio_preserves_bnk_and_wpk_string_references(self):
        for extension in (".bnk", ".wpk"):
            with self.subTest(extension=extension):
                path = (
                    "Assets/Characters/Rengar/Audio/"
                    + "Rengar_VO"
                    + extension
                )
                self.assertTrue(
                    self.engine._skip_audio_reference(path, skip_audio_files=True)
                )
                result = self.engine._repath_typed_value(
                    path,
                    bumpath.BINType.STRING,
                    "custom",
                    {},
                    {},
                    skip_audio_files=True,
                )
                self.assertEqual(result, path)

    def test_skip_audio_preserves_hashed_bnk_and_wpk_references(self):
        for extension in (".bnk", ".wpk"):
            with self.subTest(extension=extension):
                path = (
                    "Assets/Characters/Rengar/Audio/"
                    + "Rengar_VO"
                    + extension
                )
                raw_hash = "0123456789abcdef"
                file_hash_paths = {}
                with patch.object(self.engine, "_resolve_path", return_value=path):
                    result = self.engine._repath_typed_value(
                        raw_hash,
                        bumpath.BINType.FILE,
                        "custom",
                        {},
                        file_hash_paths,
                        skip_audio_files=True,
                    )
                self.assertEqual(result, raw_hash)
                self.assertEqual(file_hash_paths, {})

    def test_custom_prefix_lookup_normalizes_bin_entry_hash(self):
        self.engine.entry_prefix["12345678"] = "rengar"
        self.assertEqual(self.engine._prefix_for_entry(12345678), "rengar")

    def test_patch_reference_group_accepts_custom_prefix(self):
        self.engine.entry_prefix["__patches__"] = "rengar"
        self.assertEqual(
            self.engine._prefix_for_entry("__patches__"),
            "rengar",
        )

    def test_shared_asset_uses_one_custom_prefix_and_keeps_original_hierarchy(self):
        path = (
            "Assets/Characters/Rengar/Skins/Base/Particles/"
            "Rengar_Base_Z_WeaponTrail"
        )
        # This is the engine state after the user presses Apply Prefix.
        self.engine.default_prefix = "rengar"
        prefix_map = self.engine._build_asset_prefix_map({
            (path, "bum"),
            (path, "rengar"),
        })
        self.engine._asset_prefixes = prefix_map
        destination = bumpath.bum_path(
            path,
            prefix_map[bumpath._relative_path(path)],
        )
        rewritten = self.engine._repath_typed_value(
            path,
            bumpath.BINType.STRING,
            "bum",
            {},
            {},
        )
        self.assertEqual(rewritten, destination)
        self.assertEqual(
            destination,
            "Assets/rengar/Characters/Rengar/Skins/Base/Particles/"
            "Rengar_Base_Z_WeaponTrail",
        )
        self.assertNotIn("skin2_particles", destination.lower())

    def test_vfx_consolidation_no_longer_moves_assets_into_skin_folders(self):
        self.assertFalse(hasattr(self.engine, "_consolidate_vfx_bin"))


if __name__ == "__main__":
    unittest.main()
