import os
import tempfile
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
                with (
                    patch.object(self.engine, "_resolve_path", return_value=path),
                    patch.object(self.engine, "_source_key", return_value="present"),
                ):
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

    def test_custom_file_hash_resolves_from_current_source_folder(self):
        path = "Assets/Characters/Rengar/Animations/Run.anm"
        file_hash = "1234567890abcdef"
        # Pyntex builds this local XXH64 index before consulting global tables.
        with (
            patch.object(
                bumpath.WADHasher,
                "raw_to_hex",
                return_value="11223344",
            ),
            patch.object(
                bumpath.WADHasher,
                "normalized_path_to_hex",
                return_value=file_hash,
            ),
        ):
            self.engine._index_source_file(
                "source/Assets/Characters/Rengar/Animations/Run.anm",
                path,
            )

        self.assertEqual(
            self.engine._resolve_path(file_hash, bumpath.BINType.FILE, {}),
            "assets/characters/rengar/animations/run.anm",
        )
        found = []
        bumpath._walk_typed_paths(
            file_hash,
            bumpath.BINType.FILE,
            {},
            found,
            custom_file_paths=self.engine._custom_file_paths,
        )
        self.assertEqual(
            found,
            [("assets/characters/rengar/animations/run.anm", "file")],
        )

    def test_unresolved_file_hash_is_left_unchanged(self):
        raw_hash = "fedcba9876543210"
        file_hash_paths = {}
        result = self.engine._repath_typed_value(
            raw_hash,
            bumpath.BINType.FILE,
            "custom",
            {},
            file_hash_paths,
        )
        self.assertEqual(result, raw_hash)
        self.assertEqual(file_hash_paths, {})

    def test_resolved_file_hash_without_local_payload_is_left_unchanged(self):
        raw_hash = "fedcba9876543210"
        file_hash_paths = {}
        with patch.object(
            self.engine,
            "_resolve_path",
            return_value="assets/characters/rengar/animations/run.anm",
        ), patch.object(self.engine, "_source_key", return_value=None):
            result = self.engine._repath_typed_value(
                raw_hash,
                bumpath.BINType.FILE,
                "custom",
                {},
                file_hash_paths,
            )
        self.assertEqual(result, raw_hash)
        self.assertEqual(file_hash_paths, {})

    def test_skip_audio_copies_bnk_and_wpk_unchanged_to_original_paths(self):
        with tempfile.TemporaryDirectory() as source, tempfile.TemporaryDirectory() as output:
            source_files = {}
            expected = {}
            for relative_path, data in (
                ("assets/characters/rengar/audio/rengar.bnk", b"BNK DATA"),
                ("assets/characters/rengar/audio/rengar.wpk", b"WPK DATA"),
            ):
                full_path = os.path.join(source, *relative_path.split("/"))
                os.makedirs(os.path.dirname(full_path), exist_ok=True)
                with open(full_path, "wb") as handle:
                    handle.write(data)
                source_files[relative_path] = (full_path, relative_path)
                expected[relative_path] = data

            self.engine.source_files = source_files
            copied = self.engine._copy_unchanged_audio_files(output)

            self.assertEqual(copied, 2)
            for relative_path, data in expected.items():
                output_path = os.path.join(output, *relative_path.split("/"))
                with open(output_path, "rb") as handle:
                    self.assertEqual(handle.read(), data)

    def test_files_txt_contains_every_asset_and_data_path(self):
        with tempfile.TemporaryDirectory() as output:
            expected_paths = {
                "assets/bum/characters/rengar/animations/run.anm",
                "assets/bum/loadscreen/rengar.dds",
                "assets/bum/characters/rengar/audio/rengar.bnk",
                "data/characters/rengar/skins/skin2.bin",
                "other/readme.txt",
            }
            for relative_path in expected_paths:
                full_path = os.path.join(output, *relative_path.split("/"))
                os.makedirs(os.path.dirname(full_path), exist_ok=True)
                with open(full_path, "wb") as handle:
                    handle.write(b"test")

            count = self.engine._write_files_manifest(output)
            manifest_path = os.path.join(output, "files.txt")
            with open(manifest_path, "r", encoding="utf-8") as handle:
                manifest_paths = set(handle.read().splitlines())

            self.assertEqual(count, len(expected_paths))
            self.assertEqual(manifest_paths, expected_paths)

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
