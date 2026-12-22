import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from LtMAO import bumpath, bumpath_worker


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
                return_value=file_hash,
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


    def test_combine_linked_reuses_parsed_bin_objects(self):
        with tempfile.TemporaryDirectory() as output:
            main_path = os.path.join(output, "main.bin")
            linked_path = os.path.join(output, "linked.bin")
            for path in (main_path, linked_path):
                with open(path, "wb") as handle:
                    handle.write(b"placeholder")

            main_entry = SimpleNamespace(hash="11111111")
            linked_new_entry = SimpleNamespace(hash="22222222")
            linked_duplicate_entry = SimpleNamespace(hash="11111111")
            main = SimpleNamespace(
                entries=[main_entry],
                links=[
                    "data/characters/rengar/skins/skin1.bin",
                    "characters/Rengar/Rengar.bin",
                ],
            )
            linked = SimpleNamespace(
                entries=[linked_new_entry, linked_duplicate_entry],
                links=[],
            )
            self.engine.source_files = {
                "linked": (
                    "source/skin1.bin",
                    "data/characters/rengar/skins/skin1.bin",
                )
            }

            with (
                patch.object(
                    bumpath, "_read_bin",
                    side_effect=AssertionError("output BIN should not be reread"),
                ),
                patch.object(bumpath, "_write_bin") as write_bin,
            ):
                merged = self.engine._combine_linked(
                    "main",
                    {"main": ["linked"], "linked": []},
                    {"main": main_path, "linked": linked_path},
                    parsed_bins={"main": main, "linked": linked},
                )

            self.assertEqual(merged, 1)
            self.assertEqual(
                [entry.hash for entry in main.entries],
                ["11111111", "22222222"],
            )
            self.assertEqual(main.links, ["characters/Rengar/Rengar.bin"])
            self.assertFalse(os.path.exists(linked_path))
            write_bin.assert_called_once()

    def test_split_vfx_reuses_parsed_bin_object(self):
        with tempfile.TemporaryDirectory() as output:
            bin_path = os.path.join(
                output, "data", "characters", "rengar", "skins", "skin0.bin"
            )
            os.makedirs(os.path.dirname(bin_path), exist_ok=True)
            with open(bin_path, "wb") as handle:
                handle.write(b"placeholder")

            vfx_entry = SimpleNamespace(type="vfx-class")
            regular_entry = SimpleNamespace(type="regular-class")
            parsed = SimpleNamespace(
                entries=[vfx_entry, regular_entry],
                links=[],
            )
            captured = []

            def fake_write(bin_file, path):
                captured.append((bin_file, path))

            with (
                patch.object(
                    bumpath.BINHasher, "raw_to_hex",
                    return_value="vfx-class",
                ),
                patch.object(
                    bumpath.pyRitoFile.bin, "BIN",
                    side_effect=lambda **kwargs: SimpleNamespace(**kwargs),
                ),
                patch.object(
                    bumpath, "_read_bin",
                    side_effect=AssertionError("input BIN should not be reread"),
                ),
                patch.object(bumpath, "_write_bin", side_effect=fake_write),
            ):
                result = self.engine._split_vfx_bin(
                    bin_path, output, bin_file=parsed
                )

            self.assertTrue(result.endswith("rengar_vfx_skin0.bin"))
            self.assertEqual(parsed.entries, [regular_entry])
            self.assertEqual(parsed.links, ["DATA/Rengar_vfx_skin0.bin"])
            self.assertEqual(len(captured), 2)
            self.assertEqual(captured[0][0].entries, [vfx_entry])

    def test_split_vfx_does_not_split_in_memory_bin_after_output_was_removed(self):
        with tempfile.TemporaryDirectory() as output:
            bin_path = os.path.join(
                output, "data", "characters", "rengar", "skins", "skin0.bin"
            )
            parsed = SimpleNamespace(entries=[SimpleNamespace(type="vfx")], links=[])
            with patch.object(bumpath, "_read_bin") as read_bin, patch.object(
                bumpath, "_write_bin"
            ) as write_bin:
                result = self.engine._split_vfx_bin(
                    bin_path, output, bin_file=parsed
                )
            self.assertIsNone(result)
            read_bin.assert_not_called()
            write_bin.assert_not_called()


    def test_fast_copyable_path_walker_matches_existing_walker(self):
        BINField = bumpath.pyRitoFile.bin.BINField
        BINType = bumpath.BINType
        custom_paths = {
            "0123456789abcdef": "assets/characters/rengar/skins/rengar.skn",
        }
        fields = [
            BINField(
                type=BINType.STRING,
                data="Assets/Characters/Rengar/Skins/Rengar.skn",
            ),
            BINField(
                type=BINType.LIST,
                value_type=BINType.STRING,
                data=[
                    "assets/characters/rengar/skins/rengar.skn",
                    "assets/characters/rengar/particles/rengar.dds",
                    "data/characters/rengar/skins/skin1.bin",
                    "unrelated/readme.txt",
                ],
            ),
            BINField(
                type=BINType.EMBED,
                hash_type="12345678",
                data=[
                    BINField(
                        type=BINType.FILE,
                        data="0123456789abcdef",
                    ),
                    BINField(
                        type=BINType.OPTION,
                        value_type=BINType.STRING,
                        data="data/characters/rengar/skins/skin1.bin",
                    ),
                ],
            ),
            BINField(
                type=BINType.MAP,
                key_type=BINType.STRING,
                value_type=BINType.STRING,
                data={
                    "assets/characters/rengar/materials/body.bin":
                        "assets/characters/rengar/materials/body.bin",
                    "assets/characters/rengar/textures/body.tex":
                        "assets/characters/rengar/textures/body.tex",
                },
            ),
        ]

        expected = []
        expected_seen = set()
        for field in fields:
            found = []
            bumpath._walk_field_paths(
                field, {}, found, 0, custom_paths, {}
            )
            for path, _kind in found:
                if bumpath._is_copyable_asset(path):
                    key = bumpath._relative_path(path)
                    if key not in expected_seen:
                        expected_seen.add(key)
                        expected.append(path)

        actual = []
        actual_seen = set()
        for field in fields:
            bumpath._walk_copyable_paths(
                field, field.type, {}, actual, 0,
                custom_paths, {}, actual_seen
            )

        self.assertEqual(actual, expected)

    def test_source_lookup_caches_positive_and_negative_hash_lookups(self):
        self.engine._source_resolution_cache = {}
        path = "Assets/Characters/Rengar/Skins/Missing.skn"
        with patch.object(
            bumpath, "unify_path", return_value="0123456789abcdef"
        ) as hasher:
            first = self.engine._source_lookup(path)
            second = self.engine._source_lookup(path)

        self.assertEqual(first, (None, "0123456789abcdef"))
        self.assertEqual(second, first)
        hasher.assert_called_once_with(
            "assets/characters/rengar/skins/missing.skn"
        )

    def test_typed_hash_resolution_cache_reuses_successful_and_missing_results(self):
        path = "assets/characters/rengar/animations/run.anm"
        cache = {}
        raw_hash = "0123456789abcdef"
        with patch.object(
            bumpath.WADHasher, "hex_to_raw", return_value=path
        ) as resolver:
            first = bumpath._resolve_hashed_path(
                raw_hash, bumpath.BINType.FILE, {}, {}, cache
            )
            second = bumpath._resolve_hashed_path(
                raw_hash, bumpath.BINType.FILE, {}, {}, cache
            )
        self.assertEqual(first, path)
        self.assertEqual(second, path)
        resolver.assert_called_once()

        missing_hash = "fedcba9876543210"
        with patch.object(
            bumpath.WADHasher, "hex_to_raw", return_value=missing_hash
        ) as resolver:
            first = bumpath._resolve_hashed_path(
                missing_hash, bumpath.BINType.FILE, {}, {}, cache
            )
            second = bumpath._resolve_hashed_path(
                missing_hash, bumpath.BINType.FILE, {}, {}, cache
            )
        self.assertIsNone(first)
        self.assertIsNone(second)
        resolver.assert_called_once()


    def test_worker_refreshes_hash_configuration_and_invalidates_cached_scan_metadata(self):
        class FakeSetting:
            def __init__(self):
                self.refreshes = 0

            def init(self):
                self.refreshes += 1

        class FakeStorage:
            def __init__(self):
                self.free_count = 0

            def free_all_hashes(self):
                self.free_count += 1

        class FakeCustomHashes:
            local_dir = "custom-new"

            @staticmethod
            def _file_signature(paths):
                return tuple(paths)

        class FakeHashHelper:
            ALL_HASHES = ("hashes.binentries.txt",)

            def __init__(self):
                self.CDTBHashes = type("CDTB", (), {"local_dir": "cdtb-new"})()
                self.ExtractedHashes = type("Extracted", (), {"local_dir": "extracted-new"})()
                self.CustomHashes = FakeCustomHashes
                self.Storage = FakeStorage()
                self.init_count = 0

            def init(self):
                self.init_count += 1

        class FakeEngine:
            def __init__(self):
                self._scan_cache = {"stale": object()}
                self.entry_name = {"stale": "old name"}
                self.scanned_tree = {"stale": {}}
                self.linked_bins = {"stale": []}
                self._resolved_path_cache = {"stale": "old path"}

        setting = FakeSetting()
        hashes = FakeHashHelper()
        engine = FakeEngine()
        previous_state = {
            "directories": ("cdtb-old", "extracted-old", "custom-old"),
            "tables": (("old",),),
        }

        bumpath_worker._refresh_hash_configuration(
            engine, setting, hashes, previous_state
        )

        self.assertEqual(setting.refreshes, 1)
        self.assertEqual(hashes.init_count, 1)
        self.assertEqual(hashes.Storage.free_count, 1)
        self.assertEqual(engine._scan_cache, {})
        self.assertEqual(engine.entry_name, {})
        self.assertEqual(engine.scanned_tree, {})
        self.assertEqual(engine.linked_bins, {})
        self.assertIsNone(engine._resolved_path_cache)
        self.assertEqual(
            previous_state["directories"],
            tuple(
                os.path.normcase(os.path.abspath(path))
                for path in ("cdtb-new", "extracted-new", "custom-new")
            ),
        )


if __name__ == "__main__":
    unittest.main()
